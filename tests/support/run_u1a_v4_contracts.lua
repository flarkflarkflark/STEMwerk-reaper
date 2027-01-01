-- Appended to the established headless harness prefix by test_u1a_v4_contracts.py.
-- Every event consumes an actual queued defer callback; stale callbacks are replayed explicitly.
local function v4frame(key, cap, x, y)
    assertf(#world.deferred == 1, "exactly one live queued callback before frame")
    local callback = table.remove(world.deferred, 1)
    world.draws = {}
    world.nextKey = key or 0
    gfx.mouse_cap = cap or 0
    gfx.mouse_x, gfx.mouse_y = x or 0, y or 0
    local ok, err = pcall(callback)
    assertf(ok, "queued callback escaped: " .. tostring(err))
    assertf(#world.deferred == 1, "exactly one live queued callback after frame")
    return callback
end

local function v4fresh(label, count)
    local h, rt = openMenu("Other", { label = "v4-" .. label })
    h.state = h.base .. "/state"
    rt.runtimeState = h.state
    realExecute("mkdir -p " .. q(h.state))
    local paths = {}
    for i = 1, count or 1 do
        paths[i] = mkTrash(h, "models", string.format("20261115-08%04d", i))
    end
    assertf(offerAndAwait(rt) == "modal", "fresh consent opened")
    v4frame()
    return h, rt, paths
end

local function v4yes()
    local button = modalBtn("yes")
    local stale = v4frame(0, 1, button.x + 2, button.y + 2)
    stale()
    assertf(#world.deferred == 1, "replaying consumed callback cannot add a chain")
    return menu().confirmModal and menu().confirmModal.body or menu().noticeText or ""
end

local function v4unknown(body, path)
    assertf(contains(body, "Launch outcome uncertain"), "unknown dispatch must be reported conservatively: " .. body)
    assertf(contains(body, path), "uncertain target must be named: " .. body)
    assertf(not contains(body, "Not started (still on disk"), "must not claim uncertain target remains on disk: " .. body)
end

local function v4instance(h)
    local e = setmetatable({}, { __index = _G })
    e._G = e
    e.STEMWERK_SETUP_TEST_HOOKS, e.STEMWERK_SETUP_HEADLESS_TEST = {}, true
    e.reaper, e.gfx = {}, {}
    for k, v in pairs(reaper) do e.reaper[k] = v end
    for k, v in pairs(gfx) do e.gfx[k] = v end
    e.gfx.init, e.gfx.quit, e.reaper.defer = function() end, function() end, function() end
    local chunk
    if setfenv then
        chunk = assert(loadfile(TARGET))
        setfenv(chunk, e)
    else
        chunk = assert(loadfile(TARGET, "t", e))
    end
    chunk()
    e.startExistingRuntimeSetupMenu(runtimeObj(h), "fake.py")
    return e
end

local v4cases = {}

function v4cases.false_after_dispatch()
    for _, lang in ipairs({ "en", "nl", "de" }) do
        local _, _, paths = v4fresh("real-dispatch-" .. lang)
        setLanguage(lang)
        local original, dispatched = reaper.ExecProcess, 0
        reaper.ExecProcess = function(cmd, timeout)
            if contains(cmd, "rm -rf --") then
                dispatched = dispatched + 1
                assertf(original(cmd, timeout):match("^0"), "real guarded job dispatched")
                return "-1005\n" -- Lost acknowledgement after dispatch is not evidence of no start.
            end
            return original(cmd, timeout)
        end
        local body = v4yes()
        reaper.ExecProcess = original
        assertf(dispatched == 1 and waitFor(function() return not exists(paths[1]) end, 5), "fake target actually deleted")
        local wrong = lang == "en" and "Not started (still on disk" or lang == "nl" and "Niet gestart (staan nog op schijf" or "Nicht gestartet (liegen noch"
        assertf(not contains(body, wrong), "timeout after real dispatch must not claim target is still on disk: " .. body)
        assertf(contains(body, paths[1]), "uncertain path shown in every language")
        if lang == "en" then v4unknown(body, paths[1]) end
    end
end

function v4cases.false_without_evidence()
    local _, _, paths = v4fresh("ordinary-false", 2)
    local calls = 0
    setupStartTrashDelete = function() calls = calls + 1; return false, -1005 end
    local body = v4yes()
    assertf(calls == 1, "ordinary false must stop before later targets")
    v4unknown(body, paths[1])
    assertf(contains(body, paths[2]), "unattempted target named")
end

function v4cases.exception_without_evidence()
    local _, _, paths = v4fresh("exception", 2)
    local calls = 0
    setupStartTrashDelete = function() calls = calls + 1; error("lost launch acknowledgement") end
    v4unknown(v4yes(), paths[1])
    assertf(calls == 1 and exists(paths[2]), "exception stops later targets")
end

function v4cases.known_predispatch()
    v4fresh("predispatch")
    local original, calls = reaper.ExecProcess, 0
    reaper.ExecProcess = function(...) calls = calls + 1; return original(...) end
    local ok, _, status = setupStartTrashDelete("models", "/unrepresentable\n/fake-target")
    assertf(ok == false and status == "not_started" and calls == 0, "known predispatch rejection requires explicit no-start evidence without ExecProcess")
    reaper.ExecProcess = original
    local _, _, paths = v4fresh("explicit-no-start", 2)
    calls = 0
    setupStartTrashDelete = function()
        calls = calls + 1
        if calls == 1 then return false, -1, "not_started" end
        return true, 0, "started"
    end
    local body = v4yes()
    assertf(calls == 2 and contains(body, "1 of 2") and contains(body, paths[1]), "known no-start can continue and retains truthful partial report")
    assertf(not contains(body, "Launch outcome uncertain"), "explicit predispatch rejection is not uncertain")
end

function v4cases.partial_unknown()
    local _, _, paths = v4fresh("partial", 3)
    local calls = 0
    setupStartTrashDelete = function()
        calls = calls + 1
        if calls == 1 then return true, 0, "started" end
        return false, -1005
    end
    local body = v4yes()
    assertf(calls == 2, "confirmed start then uncertainty stops third target")
    v4unknown(body, paths[2])
    assertf(contains(body, "1 of 3") and contains(body, paths[3]), "report retains confirmed start and unattempted target")
end

local function v4origin(failBoth)
    local _, rt = v4fresh(failBoth and "origin-fallback" or "origin-retry")
    local first, second, question = menu(), nil, nil
    setupStartTrashDelete = function() return true, 0, "started" end
    local original, calls = setupLeftoverTrashReport, 0
    setupLeftoverTrashReport = function(...)
        calls = calls + 1
        if calls == 1 then
            OptionalModels.reopenMenu(rt, "fake.py")
            second = menu()
            setupOpenConfirmModal(second, { id = "unrelated-consent", title = "B", body = "B original question" })
            question = second.confirmModal
            if failBoth then
                local originalOpen = io.open
                io.open = function(path, mode)
                    if mode == "a" then error("fallback audit logger failed") end
                    return originalOpen(path, mode)
                end
            end
            error("presenter changed origin then failed")
        end
        if failBoth then error("second presenter failure") end
        return original(...)
    end
    v4yes()
    assertf(first.closed and menu() == second and first.noticeText == nil, "replacement owns current menu; closed origin is untouched")
    assertf(second.confirmModal == question and not question.resolved, "old result cannot replace or clear successor consent")
    assertf(second.noticeText == nil, "old result cannot write successor notice")
    assertf(#world.deferred == 1, "successor retains sole queued callback")
end
function v4cases.origin_retry() v4origin(false) end
function v4cases.origin_fallback() v4origin(true) end

function v4cases.logging_failure()
    local h, _, paths = v4fresh("logger")
    local original, calls = io.open, 0
    io.open = function(path, mode)
        if path == h.audit and mode == "a" then
            return { write = function() error("audit write exception") end, close = function() end }
        end
        return original(path, mode)
    end
    setupLeftoverTrashReport = function() error("presenter exception") end
    setupStartTrashDelete = function() calls = calls + 1; return true, 0 end
    v4yes()
    assertf(calls == 0 and exists(paths[1]), "prelaunch consent-audit failure does not dispatch")
    assertf(contains(menu().noticeText, "audit log unavailable"), "fallback reports unavailable diagnostics")
end

local function v4lease(mode)
    local clock, now = os.time, os.time()
    os.time = function() return now end
    local h, rt, paths = v4fresh(mode)
    local lease = EXT.values.leftoverTrashBusy
    local calls = 0
    setupStartTrashDelete = function() calls = calls + 1; return true, 0, "started" end
    if mode == "lease_expired" then
        now = now + 601
    elseif mode == "lease_unique" or mode == "lease_replaced" then
        local b = v4instance(h)
        if mode == "lease_unique" then
            -- Simulate removal of A's record; a second independent chunk reacquires in the same second.
            EXT.values.leftoverTrashBusy = ""
        else
            now = now + 601
        end
        assertf(offerAndAwait(rt,b) == "modal", "second independent script owns fresh consent")
        assertf(EXT.values.leftoverTrashBusy ~= lease, "independent questions need unique identities even at identical timestamps")
        lease = EXT.values.leftoverTrashBusy
        assertf(EXT.persist.leftoverTrashBusy == false, "busy ownership is never persisted")
    elseif mode == "lease_release_failure" then
        local original = reaper.SetExtState
        reaper.SetExtState = function(section, key, value, persist)
            if key == "leftoverTrashBusy" and value == "" then error("lease release write failure") end
            return original(section, key, value, persist)
        end
    end
    v4yes()
    assertf(calls == 0 and exists(paths[1]), "expired, replaced, or unreleasable owner must not dispatch")
    assertf(EXT.values.leftoverTrashBusy == lease, "old owner cannot clear another record or conceal failed release")
    os.time = clock
end
for _, name in ipairs({ "lease_unique", "lease_expired", "lease_replaced", "lease_release_failure" }) do
    local case = name
    v4cases[case] = function() v4lease(case) end
end

function v4cases.lease_invalid()
    local clock, now = os.time, os.time()
    os.time = function() return now end
    for _, bad in ipairs({ "malformed-owner", tostring(now), "v4|nan|owner", "v4|-1|owner" }) do
        local _, _, paths = v4fresh("invalid")
        EXT.values.leftoverTrashBusy = bad
        local calls = 0
        setupStartTrashDelete = function() calls = calls + 1; return true, 0 end
        v4yes()
        assertf(calls == 0 and exists(paths[1]), "malformed or legacy state cannot authorize old consent")
        assertf(EXT.values.leftoverTrashBusy == bad, "old owner cannot clear malformed or legacy replacement")
    end
    os.time = clock
end

function v4cases.lease_during_launch()
    local _, _, paths = v4fresh("lease-during-launch", 3)
    local calls = 0
    setupStartTrashDelete = function()
        calls = calls + 1
        EXT.values.leftoverTrashBusy = "another-owner-acquired-after-first-start"
        return true, 0, "started"
    end
    local body = v4yes()
    assertf(calls == 1, "new owner after first launch blocks every later target")
    assertf(contains(body, "1 of 3") and contains(body, paths[2]) and contains(body, paths[3]), "interrupted batch preserves confirmed start and identifies unattempted targets")
    assertf(EXT.values.leftoverTrashBusy == "another-owner-acquired-after-first-start", "batch never clears replacement owner")
    v4frame(0, 0)
    v4frame(27)
    for _ = 1, 3 do v4frame() end
    assertf(calls == 1, "ownership interruption never retries automatically")
end

function v4cases.issuance_invalid()
    for _, invalid in ipairs({ "nan", "1.5", "-1", "9007199254740992", "1e2" }) do
        local h, rt = openMenu("Other", { label = "v4-invalid-issuance" })
        h.state = h.base .. "/state"
        rt.runtimeState = h.state
        realExecute("mkdir -p " .. q(h.state))
        local path = mkTrash(h, "models", "20261115-090002")
        EXT.values.leftoverTrashLeaseSerial = invalid
        local outcome = offerAndAwait(rt)
        assertf(outcome ~= "modal" and menu().confirmModal == nil, "malformed issuance counter cannot create consent ownership: " .. invalid)
        assertf(EXT.values.leftoverTrashLeaseSerial == invalid and (EXT.values.leftoverTrashBusy or "") == "", "invalid counter is not reset or converted into a lease")
        assertf(exists(path), "invalid counter never dispatches")
    end
end

function v4cases.legacy_lease()
    local h, rt = openMenu("Other", { label = "v4-legacy" })
    h.state = h.base .. "/state"
    rt.runtimeState = h.state
    realExecute("mkdir -p " .. q(h.state))
    local path = mkTrash(h, "models", "20261115-090001")
    local clock, now = os.time, os.time()
    os.time = function() return now end
    EXT.values.leftoverTrashBusy = tostring(now)
    local writes = EXT.writes
    assertf(offerAndAwait(rt) == "busy" and EXT.writes == writes, "fresh legacy lease stays busy without replacement writes")
    EXT.values.leftoverTrashBusy = tostring(now - 601)
    assertf(offerAndAwait(rt) == "modal", "expired legacy lease permits fresh consent")
    assertf(EXT.values.leftoverTrashBusy ~= tostring(now - 601) and EXT.persist.leftoverTrashBusy == false, "fresh question replaces expired legacy ownership transiently")
    assertf(exists(path), "legacy recovery does not launch without explicit consent")
    os.time = clock
end

function v4cases.no_leftover_writes()
    local _, rt = openMenu("Other", { label = "v4-no-leftovers" })
    local writes = EXT.writes
    assertf(offerAndAwait(rt) == "none", "no leftover outcome preserved")
    assertf(EXT.writes == writes, "no leftovers performs no ownership or persistence writes")
end

function v4cases.refusal_and_no_retry()
    local _, rt, paths = v4fresh("refusal")
    v4frame(27)
    assertf(EXT.persist.leftoverTrashRefused == true and EXT.values.leftoverTrashRefused ~= "", "No persists refusal")
    assertf(offerAndAwait(rt) == "refused" and exists(paths[1]), "same refused set stays untouched")
    local _, _, other = v4fresh("no-yes-memory")
    local persistedBefore = {}
    for key, persisted in pairs(EXT.persist) do
        if persisted then persistedBefore[key] = EXT.values[key] end
    end
    local calls = 0
    setupStartTrashDelete = function() calls = calls + 1; return false, -1005 end
    v4unknown(v4yes(), other[1])
    assertf((EXT.values.leftoverTrashRefused or "") == "", "Yes never stores refusal or future authorization")
    for key, persisted in pairs(EXT.persist) do
        assertf(not persisted or persistedBefore[key] == EXT.values[key], "Yes stores no new persistent state: " .. key)
    end
    v4frame(0, 0)
    v4frame(27)
    for _ = 1, 4 do v4frame() end
    assertf(calls == 1 and exists(other[1]), "no automatic retry on result dismissal or later menu frames")
end

-- A newer modal on the same menu has ownership too; a result may not replace it.
function v4cases.same_menu_new_modal()
    v4fresh("same-menu-new-modal")
    local owner, newer = menu(), nil
    setupStartTrashDelete = function()
        setupOpenConfirmModal(owner, { id = "newer-question", body = "Unrelated newer question" })
        newer = owner.confirmModal
        return true, 0, "started"
    end
    v4yes()
    assertf(owner.confirmModal == newer and not newer.resolved, "result cannot replace a newer modal on the same origin")
    assertf(owner.noticeText == nil, "result cannot write notice behind newer modal")
end

function v4cases.origin_changed_during_dispatch()
    local _, rt = v4fresh("origin-during-launch")
    local first, second, question = menu(), nil, nil
    setupStartTrashDelete = function()
        OptionalModels.reopenMenu(rt, "fake.py")
        second = menu()
        setupOpenConfirmModal(second, { id = "new-owner", body = "Keep B's consent" })
        question = second.confirmModal
        return true, 0, "started"
    end
    v4yes()
    assertf(first.closed and second.confirmModal == question and second.noticeText == nil, "completed old action cannot present into B")
end

function v4cases.origin_replacement_empty()
    local _, rt = v4fresh("empty-replacement")
    local first, second = menu(), nil
    setupStartTrashDelete = function()
        OptionalModels.reopenMenu(rt, "fake.py")
        second = menu()
        return true, 0, "started"
    end
    v4yes()
    assertf(first.closed and first.noticeText == nil and second.confirmModal == nil and second.noticeText == nil, "old result cannot use an empty replacement or mutate closed origin")
end

function v4cases.origin_changed_during_measurement()
    local h, rt = openMenu("Other", { label = "v4-measurement" })
    h.state, rt.runtimeState = h.base .. "/state", h.base .. "/state"
    realExecute("mkdir -p " .. q(h.state))
    local path = mkTrash(h, "models", "20261115-091000")
    local first, second, question = menu(), nil, nil
    SetupOperations.read = function()
        OptionalModels.reopenMenu(rt, "fake.py")
        second = menu()
        setupOpenConfirmModal(second, { id = "new-owner", body = "Keep B's consent" })
        question = second.confirmModal
        return 1
    end
    assertf(offerAndAwait(rt) == "modal", "async offer opened only on original UI")
    assertf(first.closed and second.confirmModal == question and second.noticeText == nil and exists(path), "measurement cannot move original question into B")
    -- The invalidated menu's already queued callback is harmless; only B can continue.
    local stale = table.remove(world.deferred, 1)
    stale()
    assertf(#world.deferred == 1, "only replacement menu has a live loop")
end

function v4cases.origin_owned_fallback()
    v4fresh("origin-owned-fallback")
    local calls, reports = 0, 0
    setupStartTrashDelete = function() calls = calls + 1; return true, 0, "started" end
    setupLeftoverTrashReport = function() reports = reports + 1; error("presentation unavailable") end
    v4yes()
    assertf(calls == 1 and reports == 2 and menu().confirmModal == nil, "presentation retries once and action never retries")
    assertf(contains(menu().noticeText, "background cleanup was started") and not contains(menu().noticeText, "nothing was removed"), "owned fallback preserves acknowledged outcome")
end

function v4cases.release_readback_replaced()
    local _, _, paths = v4fresh("release-readback")
    local original, calls = reaper.SetExtState, 0
    reaper.SetExtState = function(section, key, value, persist)
        original(section, key, value, persist)
        if key == "leftoverTrashBusy" and value == "" then EXT.values[key] = "newer-owner-during-release" end
    end
    setupStartTrashDelete = function() calls = calls + 1; return true, 0, "started" end
    v4yes()
    assertf(calls == 0 and exists(paths[1]) and EXT.values.leftoverTrashBusy == "newer-owner-during-release", "failed release readback refuses launch and retains replacement")
end

function v4cases.expired_lease_active_cleanup()
    local clock, now = os.time, os.time()
    os.time = function() return now end
    local _, rt, paths = v4fresh("expired-active")
    local original, calls, writes = reaper.ExecProcess, 0, EXT.writes
    now = now + 601
    reaper.ExecProcess = function(cmd, timeout)
        if contains(cmd, "ps -A -o args=") then return "0\nrm -rf -- " .. paths[1] .. "\n" end
        return original(cmd, timeout)
    end
    assertf(offerAndAwait(rt) == "active" and EXT.writes == writes, "live process suppresses reacquisition despite lease expiry")
    setupStartTrashDelete = function() calls = calls + 1; return true, 0 end
    v4yes()
    assertf(calls == 0 and exists(paths[1]), "expired old consent cannot dispatch even when no successor took its lease")
    os.time = clock
end

function v4cases.clock_rollback()
    local clock, now = os.time, os.time()
    os.time = function() return now end
    local _, _, paths = v4fresh("clock-rollback")
    local calls = 0
    now = now - 601
    setupStartTrashDelete = function() calls = calls + 1; return true, 0 end
    v4yes()
    assertf(calls == 0 and exists(paths[1]), "large backward clock change invalidates consent too")
    os.time = clock
end

function v4cases.refusal_release_fault()
    local _, rt, paths = v4fresh("refusal-release-fault")
    local original = reaper.SetExtState
    reaper.SetExtState = function(section, key, value, persist)
        if key == "leftoverTrashBusy" and value == "" then error("release failure") end
        return original(section, key, value, persist)
    end
    v4frame(27)
    assertf(EXT.persist.leftoverTrashRefused == true and offerAndAwait(rt) == "refused" and exists(paths[1]), "No persists even if lease release fails")
end

function v4cases.launcher_ack_contract()
    v4fresh("ack-contract")
    for _, raw in ipairs({ "0\n", "127\n", "2\n", "3\n", "-999\n", "-1005\n", "garbage", "" }) do
        local calls = 0
        reaper.ExecProcess = function() calls = calls + 1; return raw end
        local ack, rc, status = setupStartTrashDelete("models", "/fake/state/model-trash/models-20261115-091010")
        assertf(calls == 1, "one guarded command submission")
        assertf(status == (raw == "0\n" and "started" or "unknown"), "only acknowledged success proves started; shell exits alone prove no absence of dispatch")
        assertf(ack == (rc == 0), "existing acknowledgement and rc contract preserved")
    end
end

-- Report 45 P1.10 / R12: audit failure after an uncertain real dispatch.
function v4cases.unknown_dispatch_audit_fault()
    local _, _, paths = v4fresh("r12", 2)
    local original, realOpen, calls, failing = reaper.ExecProcess, io.open, 0, false
    io.open = function(path, mode)
        if failing and mode == "a" then error("audit write exception") end
        return realOpen(path, mode)
    end
    reaper.ExecProcess = function(cmd, timeout)
        if contains(cmd, "rm -rf --") then
            calls = calls + 1
            original(cmd, timeout)
            failing = true
            return "-1005\n"
        end
        return original(cmd, timeout)
    end
    local body = v4yes()
    reaper.ExecProcess, io.open = original, realOpen
    assertf(calls == 1 and waitFor(function() return not exists(paths[1]) end, 5) and exists(paths[2]), "one real dispatch; remainder untouched")
    v4unknown(body, paths[1])
    assertf(contains(body, "Not attempted:\n" .. paths[2]), "R12 preserves the unattempted remainder")
end

-- Report 45 P1.13 / R17: formatting failure cannot erase established outcomes.
function v4cases.dispatch_formatting_fault()
    local _, _, paths = v4fresh("r17", 2)
    local original = setupDeleteText
    setupDeleteText = function(key, fallback, vars)
        if key == "setup_leftover_trash_started" or key == "setup_leftover_trash_uncertain" or key == "setup_leftover_trash_partial" then error("translation failure") end
        return original(key, fallback, vars)
    end
    local body = v4yes()
    setupDeleteText = original
    assertf(waitFor(function() return not exists(paths[1]) and not exists(paths[2]) end, 5), "both real targets dispatched")
    assertf(contains(body, "background cleanup was started") and not contains(body, "nothing was removed"), "R17 preserves dispatch evidence: " .. body)
end

local v4case = assert(arg[1], "contract case required")
assertf(v4cases[v4case] ~= nil, "unknown contract case")
v4cases[v4case]()
print("PASS u1a-v4-" .. v4case)
