-- Headless behavioural tests for H3b: detection of leftover delete trash at Setup start and the one
-- consent question that may lead to the guarded background cleanup (STEMwerk_Setup_Internal.lua).
--
-- Drives the REAL production script (dofile, like the other tests/support/run_*_headless.lua
-- harnesses). Only the outside world is stubbed: reaper.ShowMessageBox, reaper ExtState, gfx,
-- reaper.defer and reaper.ExecProcess. ExecProcess is the FAITHFUL model of tests/support/
-- execprocess_model.py (run as a real process: no shell, literal argv, quotes group, no escapes,
-- stdout+stderr captured, terminated at the timeout with -1005; macOS: no PATH search). Everything
-- the production code launches (the listing, du, the guarded rm launch) really runs, against
-- disposable fake trees under H3B_TMP. A slow `rm` shim (first on PATH while the flag file exists)
-- makes "the delete takes longer than the UI call" deterministic.
--
-- The suite runs once as Linux and once as macOS. Environment (set by tests/test_h3b_leftover_trash.py):
-- H3B_TMP, H3B_EXECPROC, H3B_PYTHON; optional H3B_REPO_ROOT (another checkout, used only by the
-- entry-flow trace comparison against the baseline).

local function assertf(condition, message)
    if not condition then error(message, 2) end
end

local function scriptDir()
    local info = debug.getinfo(1, "S")
    local source = (info and info.source) or ""
    local path = source:match("^@(.*)$") or source
    return path:match("^(.*)[/\\][^/\\]+$") or "."
end

local REPO_ROOT = os.getenv("H3B_REPO_ROOT") or (scriptDir() .. "/../..")
local TMP = assert(os.getenv("H3B_TMP"), "H3B_TMP")
local EXEC_MODEL = assert(os.getenv("H3B_EXECPROC"), "H3B_EXECPROC")
local PYTHON = assert(os.getenv("H3B_PYTHON"), "H3B_PYTHON")
local SLOW_FLAG = TMP .. "/slow.flag"
local realExecute = os.execute
local realGetenv = os.getenv

local function q(s) return "'" .. (tostring(s):gsub("'", "'\\''")) .. "'" end
local function sh(cmd)
    local h = io.popen(cmd .. " 2>&1")
    local out = h:read("*a")
    h:close()
    return out
end
local function exists(path) return sh("test -e " .. q(path) .. " && echo Y || echo N"):match("^Y") ~= nil end
local function isLink(path) return sh("test -L " .. q(path) .. " && echo Y || echo N"):match("^Y") ~= nil end
local function readAll(path)
    local f = io.open(path, "rb")
    if not f then return "" end
    local c = f:read("*a")
    f:close()
    return c
end
local function writeFile(path, content)
    local f = assert(io.open(path, "wb"))
    f:write(content)
    f:close()
end
local function count(path)
    return tonumber((sh("find " .. q(path) .. " 2>/dev/null | wc -l"):match("%d+"))) or 0
end
local function contains(haystack, needle) return tostring(haystack):find(needle, 1, true) ~= nil end
local function sleep(seconds) realExecute("sleep " .. tostring(seconds)) end
local function waitFor(predicate, seconds)
    local waited = 0
    while waited < seconds do
        if predicate() then return true end
        sleep(0.2)
        waited = waited + 0.2
    end
    return predicate()
end

local counter = 0
local function sandbox(label)
    counter = counter + 1
    local dir = TMP .. "/" .. label .. "-" .. counter
    realExecute("/bin/rm -rf " .. q(dir) .. " && mkdir -p " .. q(dir))
    return dir
end

-- a fake tree of `top` folders with `per` small files each
local function makeTree(dir, top, per)
    realExecute("mkdir -p " .. q(dir))
    for t = 1, top do
        realExecute("mkdir -p " .. q(dir .. "/d" .. t))
        for i = 1, per do writeFile(dir .. "/d" .. t .. "/f" .. i .. ".bin", "payload " .. i .. string.rep("x", 600)) end
    end
end

local function setSlow(on)
    if on then writeFile(SLOW_FLAG, "1") else realExecute("/bin/rm -f " .. q(SLOW_FLAG)) end
end

-- --- the world the stubs record -------------------------------------------------
local world
local env = {}          -- os.getenv overrides (false = unset)
local EXT = { values = {}, persist = {}, writes = 0 }   -- REAPER's ExtState: survives a simulated restart (installStubs); writes counts Set/Delete calls

-- never let the production code see the real HOME / XDG_DATA_HOME, even before the first newHome()
do
    local safe = TMP .. "/home-default"
    realExecute("mkdir -p " .. q(safe .. "/home") .. " " .. q(safe .. "/xdg"))
    env.HOME, env.XDG_DATA_HOME = safe .. "/home", safe .. "/xdg"
end

os.getenv = function(name)
    local value = env[name]
    if value == false then return nil end
    if value ~= nil then return value end
    return realGetenv(name)
end

-- a controllable clock for the busy-flag lease (os.time(t) with an argument is untouched)
local CLOCK = nil
do
    local realTime = os.time
    os.time = function(arg) if arg ~= nil then return realTime(arg) end; return CLOCK or realTime() end
end

local OSNAME = "Other"          -- what reaper.GetOS() reports ("Other" = Linux, "OSX64" = macOS)
local PLATFORM = "linux"
local function report(name)
    print("PASS " .. name .. (PLATFORM == "macos" and " [macos]" or ""))
end

local function modelExec(cmd, timeout)
    local started = io.popen("EXECPROC_PLATFORM=" .. PLATFORM .. " " .. q(PYTHON) .. " -I " .. q(EXEC_MODEL) .. " "
        .. tostring(timeout) .. " " .. q(cmd) .. " 2>&1")
    local out = started:read("*a")
    started:close()
    return out
end

local INSTALL = sandbox("install")
assertf(realExecute("cp -R " .. q(REPO_ROOT .. "/scripts/reaper/.") .. " " .. q(INSTALL) .. " && /bin/rm -rf " .. q(INSTALL .. "/vendor")),
    "could not stage the install copy")
local TARGET = INSTALL .. "/_internal/STEMwerk_Setup_Internal.lua"

-- opts: execOverride(cmd, timeout) -> string | nil ; answer(box, index) -> number ; resource ; entry (run the real start-up chunk)
local function installStubs(reportedOS, lang, opts)
    opts = opts or {}
    PLATFORM = tostring(reportedOS):find("OSX") and "macos" or "linux"
    world = { boxes = {}, execs = {}, timeouts = {}, rets = {}, deferred = {}, gfxInit = 0, resource = opts.resource or (TMP .. "/resource-" .. counter),
              answer = opts.answer, onBox = nil }
    -- A real REAPER resource directory exists independently of its optional install.
    -- Materialize only this harness's synthetic resource and Scripts parent.
    assertf(world.resource:sub(1, #TMP + 1) == TMP .. "/", "resource must stay in the sandbox")
    realExecute("mkdir -p " .. q(world.resource .. "/Scripts"))
    OPTIONAL_MODEL_INSTALL = nil
    OptionalModels = nil
    STEMWERK_SETUP_HEADLESS_TEST = (not opts.entry) or nil
    STEMWERK_SETUP_TEST_HOOKS = {}
    reaper = {
        ShowMessageBox = function(text, title, kind)
            -- the install-location notice of a repo checkout (not REAPER's Scripts folder) is not part of any flow under test
            if kind == 0 and tostring(text):find("canonical REAPER Scripts path", 1, true) then return 1 end
            world.boxes[#world.boxes + 1] = { title = title, text = text, type = kind }
            local index = #world.boxes
            if world.onBox then
                local answer = world.onBox(world.boxes[index], index)
                if answer ~= nil then return answer end
            end
            if world.answer then return world.answer(world.boxes[index], index) end
            return (kind == 4) and 7 or 1
        end,
        GetOS = function() return reportedOS end,
        GetExtState = function(_, key) return EXT.values[key] or "" end,
        SetExtState = function(_, key, value, persist) EXT.writes = EXT.writes + 1; EXT.values[key] = value; EXT.persist[key] = persist and true or false end,
        HasExtState = function(_, key) return EXT.values[key] ~= nil end,
        DeleteExtState = function(_, key) EXT.writes = EXT.writes + 1; EXT.values[key] = nil; EXT.persist[key] = nil end,
        ShowConsoleMsg = function() end,
        defer = function(fn) world.deferred[#world.deferred + 1] = fn end,
        GetResourcePath = function() return world.resource end,
        get_action_context = function() return "", "" end,
        ExecProcess = function(cmd, timeout)
            world.execs[#world.execs + 1] = cmd
            world.timeouts[#world.execs] = timeout
            local out
            if opts.execOverride then out = opts.execOverride(cmd, timeout) end
            if out == nil then out = modelExec(cmd, timeout) end
            world.rets[#world.execs] = tonumber(out:match("^(-?%d+)"))
            return out
        end,
    }
    gfx = {
        init = function() world.gfxInit = world.gfxInit + 1 end, quit = function() end, update = function() end, set = function() end,
        rect = function() end, line = function() end, circle = function() end, roundrect = function() end,
        dock = function() return 0, 120, 80, gfx.w, gfx.h end,
        setfont = function(_, _, sz) gfx.texth = math.max(8, tonumber(sz) or 14) end, drawstr = function() end,
        measurestr = function(s) return #tostring(s) * 7 end, getchar = function() return 0 end,
        texth = 14, mouse_wheel = 0, mouse_cap = 0, mouse_x = 0, mouse_y = 0, x = 0, y = 0, w = 560, h = 220,
    }
    MAC_ARCH = "arm64"
    SETTINGS = nil          -- a fresh Setup process: no language left over from an earlier scenario
    local ok, err = pcall(dofile, TARGET)
    assertf(ok, "failed to load " .. TARGET .. ": " .. tostring(err))
    if not opts.entry then
        assertf(type(setupLeftoverTrashOffer) == "function" and type(setupLeftoverTrashDiscover) == "function", "H3b functions missing")
        world.boxes, world.execs, world.timeouts, world.rets = {}, {}, {}, {}
    end
    setLanguage = setLanguage or function() end
    if not opts.entry then setLanguage(lang or "en") end
end

-- a fake STEMwerk home (HOME / XDG_DATA_HOME overridden for the production code)
local function newHome(label, xdgLeaf)
    local root = sandbox(label)
    local home = root .. "/home"
    local xdg = root .. "/" .. (xdgLeaf or "xdg")
    if PLATFORM == "macos" then xdg = home .. "/Library/Application Support" end
    realExecute("mkdir -p " .. q(home) .. " " .. q(xdg))
    env.HOME, env.XDG_DATA_HOME = home, xdg
    EXT.values, EXT.persist, EXT.writes = {}, {}, 0
    return { root = root, home = home, xdg = xdg, base = xdg .. "/STEMwerk", audit = home .. "/.stemwerk_setup_delete.log",
             modelTrash = xdg .. "/STEMwerk/state/model-trash", runtimeTrash = xdg .. "/.stemwerk-runtime-trash" }
end

local function runtimeFor(h)
    return { base = h.base, runtimeState = h.base .. "/state", runtimeLogs = h.base .. "/logs", venvDir = h.base .. "/.venv",
             venvPython = h.base .. "/.venv/bin/python" }
end

-- a live (active) installation that must never be touched
local function fillLive(h)
    realExecute("mkdir -p " .. q(h.base .. "/state") .. " " .. q(h.base .. "/logs") .. " " .. q(h.base .. "/models") .. " " .. q(h.base .. "/.venv/bin"))
    writeFile(h.base .. "/state/bootstrap.env", "STATUS=ok\n")
    writeFile(h.base .. "/models/live.onnx", "live model")
    writeFile(h.base .. "/.venv/bin/python", "#!/bin/sh\ncase \"$*\" in *STEMWERK_SETUP_WORKER_V2*) exec \"${U1A_PYTHON:-${H3B_PYTHON:-$H3_PYTHON}}\" \"$@\";; esac\nexit 0\n")
    realExecute("chmod 755 " .. q(h.base .. "/.venv/bin/python"))
end
local function liveIntact(h)
    return exists(h.base .. "/models/live.onnx") and exists(h.base .. "/state/bootstrap.env") and exists(h.base .. "/.venv/bin/python")
end

-- a leftover as the released delete would have left it
local function mkTrash(h, kind, stamp, top, per)
    local parent = (kind == "models") and h.modelTrash or h.runtimeTrash
    local path = parent .. "/" .. kind .. "-" .. stamp
    makeTree(path, top or 2, per or 3)
    return path
end

local function rmLaunches()
    local found = {}
    for idx, cmd in ipairs(world.execs) do
        if cmd:find("^/bin/sh %-c ") and cmd:find("rm -rf --", 1, true) then found[#found + 1] = { cmd = cmd, timeout = world.timeouts[idx], ret = world.rets[idx] } end
    end
    return found
end
local function anyRm()
    for _, cmd in ipairs(world.execs) do if cmd:find("rm -rf", 1, true) then return true end end
    return false
end
local function execsMatching(needle)
    local n = 0
    for _, cmd in ipairs(world.execs) do if cmd:find(needle, 1, true) then n = n + 1 end end
    return n
end
local function finishedLines(h)
    local n = 0
    for _ in readAll(h.audit):gmatch("background cleanup finished rc=0") do n = n + 1 end
    return n
end
local function paths(set)
    local out = {}
    for i, item in ipairs(set) do out[i] = item.path end
    return out
end
local function listEq(a, b)
    if #a ~= #b then return false end
    for i = 1, #a do if a[i] ~= b[i] then return false end end
    return true
end
local function claimsCompletion(text)
    for _, phrase in ipairs({ "were deleted", "was deleted", "have been deleted", "has been deleted", "is deleted", "was removed.", "were removed.",
                              "zijn verwijderd", "is verwijderd", "zijn gewist", "is gewist", "wurden gelöscht", "wurde gelöscht" }) do
        if contains(text, phrase) then return phrase end
    end
    return nil
end
local function boxTypes()
    local t = {}
    for i, b in ipairs(world.boxes) do t[i] = b.type end
    return table.concat(t, ",")
end
local function duKb(path)
    return tonumber(sh("du -sk -- " .. q(path)):match("^(%d+)")) or -1
end
-- REAPER restart: the non-persistent ExtState is gone, the persistent one stays, the script is loaded afresh
local function restartReaper(lang, opts)
    for key in pairs(EXT.values) do
        if not EXT.persist[key] then EXT.values[key] = nil; EXT.persist[key] = nil end
    end
    installStubs(OSNAME, lang or "en", opts)
end
-- hard-kill every process of an H3 job for this folder (wrapper subshell, rm, shim): the machine went away
local function killJob(path)
    local pattern = path:gsub("^/", "[/]")
    realExecute("pkill -9 -f -- " .. q(pattern) .. " >/dev/null 2>&1")
    sleep(0.3)
end
local function isRoot() return sh("id -u"):match("^0") ~= nil end
local function answerSeq(...)
    local seq = { ... }
    return function(_, index) return seq[index] or 7 end
end

-- ===========================================================================
-- 1) nothing to do: no prompt, existing behaviour preserved
-- ===========================================================================
local function testNoLeftoversMeansNoPromptAndNoSideEffects()
    installStubs(OSNAME, "en")
    local h = newHome("none")
    fillLive(h)
    -- (a) no trash folders at all
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "none", "no trash parents: nothing found")
    -- (b) empty trash parents, and a trash root holding only unrelated things
    realExecute("mkdir -p " .. q(h.modelTrash) .. " " .. q(h.runtimeTrash))
    writeFile(h.modelTrash .. "/notes.txt", "x")
    realExecute("mkdir -p " .. q(h.runtimeTrash .. "/something-else"))
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "none", "empty / unrelated trash parents: nothing found")
    assertf(#world.boxes == 0, "no prompt of any kind (" .. boxTypes() .. ")")
    assertf(not anyRm(), "nothing is launched")
    assertf(execsMatching("du -sk") == 0 and execsMatching("ps -A") == 0, "no size is measured and no process list is read when there is nothing to measure")
    assertf(EXT.writes == 0 and next(EXT.values) == nil, "without leftovers the offer touches no ExtState at all (" .. EXT.writes .. " writes)")
    assertf(liveIntact(h) and exists(h.modelTrash .. "/notes.txt"), "the live installation and unrelated files are untouched")
    report("no-leftovers-means-no-prompt-and-no-side-effects")
end

-- ===========================================================================
-- 2) one leftover: one prompt, and No keeps everything
-- ===========================================================================
local function testOneLeftoverAsksExactlyOnceAndNoKeepsEverything()
    installStubs(OSNAME, "en")
    local h = newHome("one")
    fillLive(h)
    local trash = mkTrash(h, "models", "20260101-000000", 3, 4)
    local before = count(trash)
    local r = setupLeftoverTrashOffer(runtimeFor(h))
    assertf(r == "declined", "default answer No: " .. tostring(r))
    assertf(#world.boxes == 1 and world.boxes[1].type == 4, "exactly one Yes/No prompt (" .. boxTypes() .. ")")
    local text = world.boxes[1].text
    assertf(contains(text, "Folders: 1"), "count shown: " .. text)
    assertf(text:match("Disk space used: %d[%d%.]* [KMG]B"), "size shown: " .. text)
    assertf(contains(text, h.modelTrash) and not contains(text, trash), "the parent folder is named: " .. text)
    assertf(contains(text, "optional") and contains(text, "Nothing is removed unless you answer Yes"), "cleanup is explained as optional: " .. text)
    assertf(exists(trash) and count(trash) == before and liveIntact(h), "No keeps every file")
    assertf(not anyRm(), "No launches nothing")
    assertf(EXT.persist.leftoverTrashRefused == true and EXT.values.leftoverTrashRefused ~= "", "the refusal is remembered (persistent ExtState)")
    -- the same set never asks again, in this session ...
    world.boxes = {}
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "same set: no repeat prompt")
    -- ... and a closed dialog (neither Yes nor No) counts as No
    local h2 = newHome("one-closed")
    mkTrash(h2, "runtime", "20260101-000000")
    world.answer = answerSeq(2)
    assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "declined" and not anyRm(), "a dialog closed without Yes is a No")
    report("one-leftover-asks-exactly-once-and-no-keeps-everything")
end

-- ===========================================================================
-- 3) several leftovers: correct count and size, formatted
-- ===========================================================================
local function testSeveralLeftoversHaveTheRightCountAndSize()
    installStubs(OSNAME, "en")
    local h = newHome("several")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000", 2, 20)
    local b = mkTrash(h, "models", "20260101-000000-1", 2, 5)
    local c = mkTrash(h, "runtime", "20260102-101010", 3, 30)
    local d = mkTrash(h, "runtime", "20260102-101010-2", 1, 2)
    local expectedKb = duKb(a) + duKb(b) + duKb(c) + duKb(d)
    assertf(expectedKb > 0, "fixture has a size")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined", "declined")
    assertf(#world.boxes == 1, "ONE prompt for four folders (" .. boxTypes() .. ")")
    local text = world.boxes[1].text
    assertf(contains(text, "Folders: 4"), "count 4: " .. text)
    assertf(contains(text, "Disk space used: " .. setupLeftoverTrashFormatKb(expectedKb)), "combined size " .. expectedKb .. " KB shown as " .. setupLeftoverTrashFormatKb(expectedKb) .. ": " .. text)
    assertf(contains(text, h.modelTrash) and contains(text, h.runtimeTrash), "both trash parents are named")
    assertf(execsMatching("du -sk") == 1, "one bounded du for the whole set")
    local found = setupLeftoverTrashDiscover(runtimeFor(h))
    assertf(listEq(paths(found), { a, b, c, d }) or listEq(paths(found), (function() local t = { a, b, c, d }; table.sort(t); return t end)()), "the four, sorted")
    assertf(setupLeftoverTrashMeasureKb(found) == expectedKb, "measured total equals the independent du sum")
    -- the formatter
    assertf(setupLeftoverTrashFormatKb(0) == "0 KB" and setupLeftoverTrashFormatKb(512) == "512 KB" and setupLeftoverTrashFormatKb(2048) == "2.0 MB"
        and setupLeftoverTrashFormatKb(5 * 1024 * 1024) == "5.0 GB" and setupLeftoverTrashFormatKb(1536 * 1024) == "1.5 GB", "size formatting")
    report("several-leftovers-have-the-right-count-and-size")
end

-- ===========================================================================
-- 4) Yes: the guarded cleanup, once per folder, in the background, truthfully reported
-- ===========================================================================
local function testYesLaunchesTheGuardedCleanupOncePerFolder()
    installStubs(OSNAME, "en")
    local h = newHome("yes")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000", 3, 20)
    local c = mkTrash(h, "runtime", "20260102-101010", 3, 20)
    world.answer = answerSeq(6, 1)
    setSlow(true)
    local started = os.time()
    local r = setupLeftoverTrashOffer(runtimeFor(h))
    local took = os.time() - started
    assertf(r == "started", "outcome: " .. tostring(r))
    assertf(took <= 3, "the UI call does not wait for the deletion (" .. took .. " s)")
    assertf(#world.boxes == 2 and world.boxes[1].type == 4 and world.boxes[2].type == 0, "prompt, then one report (" .. boxTypes() .. ")")
    -- the H3 mechanism, byte for byte: one launch per folder, exactly what setupTrashDeleteCommand builds
    local launches = rmLaunches()
    assertf(#launches == 2, "exactly one guarded launch per folder, got " .. #launches)
    local want = { [setupTrashDeleteCommand(a, h.audit, "models")] = true, [setupTrashDeleteCommand(c, h.audit, "runtime")] = true }
    for _, l in ipairs(launches) do
        assertf(want[l.cmd], "the launch is the unchanged H3 command: " .. l.cmd)
        assertf(l.ret == 0 and l.timeout >= 5000 and l.cmd:find("^/bin/sh %-c '"), "absolute /bin/sh -c, returned 0")
    end
    -- the report never claims completion; the delete is still running
    local report1 = world.boxes[2].text
    assertf(contains(report1, "was started") and contains(report1, "freed when it has finished") and not claimsCompletion(report1), "truthful start report: " .. report1)
    assertf(exists(a) and exists(c) and count(a) > 1 and count(c) > 1 and finishedLines(h) == 0, "the folders are still being removed when the call returns")
    assertf(liveIntact(h), "the live installation is untouched")
    -- a second Setup start while the cleanup is still running: no second prompt, no second job
    world.boxes = {}
    local before = #rmLaunches()
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "active" and #world.boxes == 0 and #rmLaunches() == before, "no reentrant prompt or duplicate job while it runs")
    assertf(EXT.values.leftoverTrashRefused == nil, "a Yes is never stored")
    -- the real end signal, one per folder, only after the folder is gone
    assertf(waitFor(function() return finishedLines(h) == 2 end, 60), "audit log gets two 'finished rc=0' lines")
    assertf(not exists(a) and not exists(c), "both folders are gone when the signals appear")
    setSlow(false)
    local audit = readAll(h.audit)
    assertf(contains(audit, "Leftover-trash cleanup consent given count=2") and contains(audit, "Leftover-trash background cleanup started path=" .. a), "audit trail")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "none", "nothing left to offer")
    report("yes-launches-the-guarded-cleanup-once-per-folder")
end

-- ===========================================================================
-- 5) restart: the same set stays quiet, a changed set asks again
-- ===========================================================================
local function testTheAnswerSurvivesARestartAndAChangedSetAsksAgain()
    installStubs(OSNAME, "en")
    local h = newHome("restart")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and #world.boxes == 1, "first start asks")
    -- REAPER restart: a fresh Lua state, only the persistent ExtState survives
    restartReaper()
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "same set after restart: no prompt")
    assertf(execsMatching("du -sk") == 0, "a refused set is not even measured")
    -- a new leftover: fresh consent for the whole current set
    local b = mkTrash(h, "runtime", "20260105-090000")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and #world.boxes == 1 and contains(world.boxes[1].text, "Folders: 2"),
        "a changed set asks again, now about both")
    world.boxes = {}
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "and that refusal is remembered too")
    -- folders removed by hand shrink the set silently
    realExecute("/bin/rm -rf " .. q(a))
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "a shrunk set does not ask")
    -- ordinary size fluctuation of a refused folder (files added / removed inside) never re-asks
    writeFile(b .. "/d1/new-file.bin", string.rep("y", 5000))
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "a growing folder does not re-ask")
    realExecute("/bin/rm -f " .. q(b .. "/d1/f1.bin") .. " " .. q(b .. "/d1/new-file.bin"))
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "a shrinking folder does not re-ask")
    assertf(exists(b), "and nothing was deleted by any of this")
    report("the-answer-survives-a-restart-and-a-changed-set-asks-again")
end

-- ===========================================================================
-- 6) races between discovery, consent and the actual launch fail closed
-- ===========================================================================
local function raceCase(label, mutate, afterChecks)
    installStubs(OSNAME, "en")
    local h = newHome("race-" .. label)
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000", 2, 4)
    local b = mkTrash(h, "runtime", "20260102-101010", 2, 4)
    local ctx = { h = h, a = a, b = b }
    world.onBox = function(box)
        if box.type == 4 then
            mutate(ctx)
            return 6
        end
        return 1
    end
    local r = setupLeftoverTrashOffer(runtimeFor(h))
    assertf(r == "changed", label .. ": fails closed, got " .. tostring(r))
    assertf(not anyRm(), label .. ": nothing was launched")
    assertf(#world.boxes == 2 and world.boxes[2].type == 16 and contains(world.boxes[2].text, "nothing was removed"), label .. ": truthful report (" .. boxTypes() .. ")")
    assertf(liveIntact(h), label .. ": live installation intact")
    assertf(EXT.values.leftoverTrashRefused == nil, label .. ": a failed-closed consent is not remembered as an answer")
    if afterChecks then afterChecks(ctx) end
    -- the next start asks afresh (consent is never carried over to a different set)
    world.onBox, world.boxes = nil, {}
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) ~= "refused", label .. ": consent is not silently reused")
end

local function testAChangedMissingOrUnsafeTargetAfterConsentFailsClosed()
    raceCase("one-missing", function(c) realExecute("/bin/rm -rf " .. q(c.a)) end, function(c)
        assertf(exists(c.b), "the other folder was not deleted in its place")
    end)
    raceCase("new-folder", function(c) c.n = mkTrash(c.h, "models", "20260909-090909") end, function(c)
        assertf(exists(c.n) and exists(c.a) and exists(c.b), "the new folder was not substituted into the cleanup, nothing was deleted")
    end)
    raceCase("symlink-substituted", function(c)
        c.decoy = sandbox("race-decoy")
        makeTree(c.decoy, 2, 2)
        realExecute("/bin/rm -rf " .. q(c.a) .. " && ln -s " .. q(c.decoy) .. " " .. q(c.a))
    end, function(c)
        assertf(isLink(c.a) and exists(c.decoy .. "/d1/f1.bin") and exists(c.b), "the symlink and its target are untouched")
    end)
    raceCase("same-name-replaced", function(c)
        -- a different directory under the same name: build it first, swap with the old one still alive (a new inode)
        makeTree(c.a .. ".new", 1, 1)
        realExecute("mv " .. q(c.a) .. " " .. q(c.a .. ".old") .. " && mv " .. q(c.a .. ".new") .. " " .. q(c.a) .. " && /bin/rm -rf " .. q(c.a .. ".old"))
    end, function(c)
        assertf(exists(c.a .. "/d1/f1.bin") and exists(c.b), "the replacement and the other folder were not deleted")
    end)
    raceCase("trash-parent-becomes-a-symlink", function(c)
        c.decoy = sandbox("race-parent-decoy")
        realExecute("cp -R " .. q(c.h.modelTrash .. "/.") .. " " .. q(c.decoy) .. " && /bin/rm -rf " .. q(c.h.modelTrash) .. " && ln -s " .. q(c.decoy) .. " " .. q(c.h.modelTrash))
    end, function(c)
        assertf(isLink(c.h.modelTrash) and exists(c.decoy .. "/models-20260101-000000/d1/f1.bin") and exists(c.b), "symlinked parent and its content untouched")
    end)
    raceCase("runtime-base-becomes-foreign", function(c)
        EXT.values.runtimeBase = (PLATFORM == "macos") and "/home/alice/.local/share/STEMwerk" or "/Users/alice/Library/Application Support/STEMwerk"
    end, function(c)
        assertf(exists(c.a) and exists(c.b), "nothing deleted under a refused runtime base")
        EXT.values.runtimeBase = nil
    end)
    raceCase("all-gone", function(c) realExecute("/bin/rm -rf " .. q(c.a) .. " " .. q(c.b)) end)
    -- an unsafe runtime table handed to the cleanup directly (H2 rejectedOverride) never deletes
    installStubs(OSNAME, "en")
    local h = newHome("race-direct")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000")
    local set = setupLeftoverTrashDiscover(runtimeFor(h))
    local rejected = runtimeFor(h)
    rejected.rejectedOverride = { value = "/x", origin = "Windows", os = "Linux" }
    world.boxes = {}
    assertf(setupLeftoverTrashCleanup(rejected, set) == "changed" and not anyRm() and exists(a), "a runtime with a rejected override: closed")
    assertf(setupLeftoverTrashCleanup(runtimeFor(h), {}) == "changed" and not anyRm(), "an empty consented set never launches")
    local hEmpty = newHome("race-empty")
    fillLive(hEmpty)
    assertf(setupLeftoverTrashCleanup(runtimeFor(hEmpty), {}) == "changed" and not anyRm(), "nothing consented and nothing found is not a cleanup either")
    report("a-changed-missing-or-unsafe-target-after-consent-fails-closed")
end

-- ===========================================================================
-- 7) eligibility: only exact STEMwerk trash shapes
-- ===========================================================================
local function testOnlyExactTrashShapesAreEligible()
    installStubs(OSNAME, "en")
    local h = newHome("shapes")
    fillLive(h)
    local mt, rt = h.modelTrash, h.runtimeTrash
    local want = {
        mkTrash(h, "models", "20260101-000000"), mkTrash(h, "models", "20260101-000000-3"),
        mkTrash(h, "runtime", "20260202-120000"), mkTrash(h, "runtime", "20260202-120000-12"),
    }
    table.sort(want)
    -- lookalikes inside the right parents
    for _, name in ipairs({ "models-2026", "models-20260101-000000.bak", "models-20260101-0000000", "Models-20260101-000000", "models_20260101-000000",
                            "xmodels-20260101-000000", "models-20260101-000000-", "models-20260101-000000-x", "models", "models-", "runtime-20260101-000000" }) do
        realExecute("mkdir -p " .. q(mt .. "/" .. name))
        writeFile(mt .. "/" .. name .. "/keep.txt", "x")
    end
    for _, name in ipairs({ "runtime-2026", "runtime-20260101-000000.bak", "runtime-20260101-0000000", "Runtime-20260101-000000", "runtime", "models-20260101-000000" }) do
        realExecute("mkdir -p " .. q(rt .. "/" .. name))
        writeFile(rt .. "/" .. name .. "/keep.txt", "x")
    end
    -- the right name but not a plain directory
    writeFile(mt .. "/models-20260303-000000", "a file")
    writeFile(rt .. "/runtime-20260303-000000", "a file")
    local decoy = sandbox("shapes-decoy")
    makeTree(decoy, 2, 2)
    realExecute("ln -s " .. q(decoy) .. " " .. q(mt .. "/models-20260404-000000"))
    realExecute("ln -s " .. q(decoy) .. " " .. q(rt .. "/runtime-20260404-000000"))
    realExecute("ln -s " .. q(decoy .. "/d1/f1.bin") .. " " .. q(rt .. "/runtime-20260505-000000"))
    realExecute("ln -s /nonexistent-h3b-target " .. q(mt .. "/models-20260606-000000"))
    -- deeper than one level, and the active folders / right names in the WRONG place
    realExecute("mkdir -p " .. q(mt .. "/models-20260707-000000/models-20260707-000001") .. " " .. q(rt .. "/runtime-20260707-000000/runtime-20260707-000001"))
    realExecute("mkdir -p " .. q(h.base .. "/models-20260101-000000") .. " " .. q(h.xdg .. "/runtime-20260101-000000") .. " " .. q(h.home .. "/models-20260101-000000"))
    realExecute("mkdir -p " .. q(h.xdg .. "/.stemwerk-runtime-trash2/runtime-20260101-000000") .. " " .. q(h.xdg .. "/stemwerk-runtime-trash/runtime-20260101-000000")
        .. " " .. q(h.base .. "/state/model-trash2/models-20260101-000000") .. " " .. q(h.base .. "/model-trash/models-20260101-000000"))
    -- (the two "deeper" folders above are real leftovers by name, so they are expected too)
    want[#want + 1] = mt .. "/models-20260707-000000"
    want[#want + 1] = rt .. "/runtime-20260707-000000"
    table.sort(want)
    -- names with control characters (tab, \1, newline): the listing script must not even propose them
    realExecute("mkdir -p " .. q(mt .. "/models-20260808-000000\1x") .. " " .. q(mt .. "/models-20260909-000000\tx") .. " " .. q(rt .. "/runtime-20260808-000000\nfoo"))
    realExecute("mkdir -p " .. q(mt .. "/models-20260909-000001\nfoo"))
    local found, rejected = setupLeftoverTrashDiscover(runtimeFor(h))
    for _, rj in ipairs(rejected) do
        assertf(not rj.path:find("%c"), "the shell never proposes a name with a control character: " .. rj.path)
        assertf(rj.reason ~= "missing", "and no half-name of a split line reaches Lua: " .. rj.path)
    end
    assertf(listEq(paths(found), want), "exactly the exact-shape plain directories: got\n" .. table.concat(paths(found), "\n") .. "\nwanted\n" .. table.concat(want, "\n"))
    for _, item in ipairs(found) do
        assertf(item.path ~= h.base and item.path ~= h.base .. "/models" and not contains(item.path, "/.venv") and item.path ~= h.home and item.path ~= "/", "never an active folder")
    end
    -- everything it did NOT take is still on disk after a full offer cycle (No, then Yes with the fakes below)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined", "declined")
    for _, p in ipairs({ mt .. "/models-2026/keep.txt", mt .. "/models/keep.txt", rt .. "/runtime/keep.txt", decoy .. "/d1/f1.bin", h.base .. "/models-20260101-000000",
                         h.xdg .. "/.stemwerk-runtime-trash2/runtime-20260101-000000" }) do
        assertf(exists(p), "untouched: " .. p)
    end
    assertf(isLink(mt .. "/models-20260404-000000") and isLink(rt .. "/runtime-20260404-000000"), "symlinks untouched")
    -- a symlinked trash PARENT is never listed
    local h2 = newHome("shapes-parent-link")
    fillLive(h2)
    local real = sandbox("shapes-real-parent")
    makeTree(real .. "/models-20260101-000000", 1, 1)
    makeTree(real .. "/runtime-20260101-000000", 1, 1)
    realExecute("mkdir -p " .. q(h2.base .. "/state") .. " && ln -s " .. q(real) .. " " .. q(h2.modelTrash) .. " && ln -s " .. q(real) .. " " .. q(h2.runtimeTrash))
    assertf(#setupLeftoverTrashDiscover(runtimeFor(h2)) == 0, "a symlinked trash parent yields nothing")
    -- when the shell is hostile (it is only a proposer): Lua and the H3 guard refuse every non-STEMwerk name
    local hh
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("ls -di", 1, true) and hh then
            local m, r = hh.modelTrash, hh.runtimeTrash
            return "0\n" .. table.concat({
                "11 " .. m .. "/models-20260101-000000/../../../etc",
                "12 " .. m .. "/models-20260101-000000/sub", "13 " .. m .. "/models-2026", "14 " .. m .. "/runtime-20260101-000000",
                "15 " .. m .. "/", "16 " .. m .. "/models-20260101-000000.bak", "17 " .. r .. "/runtime-20260101-000000/../../x",
                "18 " .. r .. "/models-20260101-000000", "19 " .. r .. "/runtime-20260101-000000/runtime-20260101-000001",
                "20 " .. hh.base .. "/models", "21 " .. hh.base, "22 " .. hh.home, "23 /", "24 " .. hh.xdg,
                "25 /tmp/other/.stemwerk-runtime-trash/runtime-20260101-000000", "26 relative/models-20260101-000000",
                "27 " .. m .. "/models-20260101-000000\n28 /etc/passwd", "no digits " .. m .. "/models-20260101-000000", "9999",
            }, "\n") .. "\n"
        end
    end })
    hh = newHome("shapes-hostile-shell")
    fillLive(hh)
    local set3, rejected3 = setupLeftoverTrashDiscover(runtimeFor(hh))
    assertf(#set3 == 0, "a hostile shell cannot make anything eligible, got " .. #set3 .. ": " .. table.concat(paths(set3), ", "))
    local reasons = {}
    for _, rj in ipairs(rejected3) do reasons[rj.reason] = (reasons[rj.reason] or 0) + 1 end
    assertf((reasons.not_absolute or 0) >= 2 and (reasons.bad_trash_name or 0) >= 6, "the H3 guard (not the shell) refused the in-parent lookalikes: not_absolute="
        .. tostring(reasons.not_absolute) .. " bad_trash_name=" .. tostring(reasons.bad_trash_name))
    assertf(reasons.missing == 1, "a well-shaped name that does not exist is not eligible either (missing=" .. tostring(reasons.missing) .. ")")
    assertf(#world.boxes == 0 and not anyRm(), "no prompt, no launch")
    report("only-exact-trash-shapes-are-eligible")
end

local function testTheShellListingIsOnlyAProposal()
    local mode
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("ls -di", 1, true) and mode then
            if cmd:find("model-trash", 1, true) then return mode.out end
            return "0\n"
        end
    end })
    local h = newHome("proposal")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000")
    mode = { out = "0\n11 " .. a .. "\n12 " .. a .. "\n" }
    local found = setupLeftoverTrashDiscover(runtimeFor(h))
    assertf(#found == 1 and found[1].path == a, "a path proposed twice is one folder (" .. #found .. ")")
    mode = { out = "1\n11 " .. a .. "\n" }
    assertf(#setupLeftoverTrashDiscover(runtimeFor(h)) == 0, "a listing that failed (rc 1) proposes nothing, even with output")
    mode = { out = "-1005\n11 " .. a .. "\n" }
    assertf(#setupLeftoverTrashDiscover(runtimeFor(h)) == 0, "a listing that timed out proposes nothing")
    mode = nil
    assertf(#setupLeftoverTrashDiscover(runtimeFor(h)) == 1, "the real listing finds it")
    report("the-shell-listing-is-only-a-proposal")
end

-- ===========================================================================
-- 8) unsafe runtime bases and foreign-OS paths
-- ===========================================================================
local function testUnsafeAndForeignRuntimeBasesAreRejected()
    local foreign = (PLATFORM == "macos")
        and { "/home/alice/.local/share/STEMwerk", "D:\\Music\\STEMwerk", "\\\\nas\\share\\STEMwerk" }
        or { "/Users/alice/Library/Application Support/STEMwerk", "D:\\Music\\STEMwerk", "\\\\nas\\share\\STEMwerk" }
    for i, value in ipairs(foreign) do
        installStubs(OSNAME, "en")
        local h = newHome("foreign-" .. i)
        fillLive(h)
        mkTrash(h, "models", "20260101-000000")
        mkTrash(h, "runtime", "20260101-000000")
        EXT.values.runtimeBase = value
        -- the real start-up path: the H2 classification of the saved override
        local runtime = STEMWERK_SETUP_TEST_HOOKS.getRuntimePaths()
        assertf(runtime.rejectedOverride ~= nil, "H2 refuses the foreign override " .. value)
        world.execs = {}
        assertf(setupLeftoverTrashOffer(runtime) == "none" and #world.boxes == 0 and not anyRm(), "a refused runtime base: no prompt, no launch: " .. value)
        assertf(execsMatching("ls -di") == 0, "not even listed")
        -- a stale runtime table without the flag, but a getRuntimeBase that now refuses: also closed
        assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "none" and #world.boxes == 0, "a stale runtime table does not bypass the refusal")
        EXT.values.runtimeBase = nil
    end
    -- the rejectedOverride flag alone is enough
    installStubs(OSNAME, "en")
    local h = newHome("rejected-flag")
    fillLive(h)
    mkTrash(h, "models", "20260101-000000")
    local rt = runtimeFor(h)
    rt.rejectedOverride = { value = "/x", origin = "Windows", os = "Linux" }
    assertf(setupLeftoverTrashOffer(rt) == "none" and #world.boxes == 0, "rejectedOverride closes detection")
    -- a custom base that is not called STEMwerk: its runtime trash is refused by the guard (reason reported)
    installStubs(OSNAME, "en")
    local h2 = newHome("custom-base")
    fillLive(h2)
    local custom = h2.root .. "/data/stem"
    realExecute("mkdir -p " .. q(custom))
    EXT.values.runtimeBase = custom
    local bad = custom:match("^(.*)/[^/]+$") .. "/.stemwerk-runtime-trash/runtime-20260101-000000"
    makeTree(bad, 1, 1)
    local found, rejected = setupLeftoverTrashDiscover({ base = custom })
    assertf(#found == 0 and #rejected == 1 and rejected[1].reason == "not_stemwerk_base", "base not named STEMwerk: refused by the guard (" .. tostring(rejected[1] and rejected[1].reason) .. ")")
    -- a custom base named STEMwerk elsewhere is honoured (the shapes the released delete created there)
    local good = h2.root .. "/data2/STEMwerk"
    realExecute("mkdir -p " .. q(good))
    EXT.values.runtimeBase = good
    local keep = good:match("^(.*)/[^/]+$") .. "/.stemwerk-runtime-trash/runtime-20260101-000000"
    makeTree(keep, 1, 1)
    local found2 = setupLeftoverTrashDiscover({ base = good })
    assertf(#found2 == 1 and found2[1].path == keep, "a custom base named STEMwerk is honoured")
    -- a base inside the REAPER resource directory: refused (resource_path)
    local res = world.resource
    local inRes = res .. "/STEMwerk"
    realExecute("mkdir -p " .. q(inRes))
    EXT.values.runtimeBase = inRes
    makeTree(res .. "/.stemwerk-runtime-trash/runtime-20260101-000000", 1, 1)
    local found3, rejected3 = setupLeftoverTrashDiscover({ base = inRes })
    assertf(#found3 == 0 and rejected3[1] and rejected3[1].reason == "resource_path", "the REAPER resource dir is never a target: " .. tostring(rejected3[1] and rejected3[1].reason))
    EXT.values.runtimeBase = nil
    -- Windows: not offered at all
    installStubs("Win64", "en")
    local hw = newHome("windows")
    mkTrash(hw, "models", "20260101-000000")
    assertf(setupLeftoverTrashOffer(runtimeFor(hw)) == "unsupported" and #world.boxes == 0 and #world.execs == 0, "Windows: no detection, no prompt, no process")
    assertf(#setupLeftoverTrashDiscover(runtimeFor(hw)) == 0 and #world.execs == 0, "Windows: discovery itself is closed too")
    PLATFORM = (OSNAME == "OSX64") and "macos" or "linux"
    report("unsafe-and-foreign-runtime-bases-are-rejected")
end

-- ===========================================================================
-- 9) launch failures are reported truthfully and never retried
-- ===========================================================================
local function testALaunchFailureIsReportedTruthfullyAndNeverRetried()
    -- every launch fails
    local counterFail = 0
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("rm -rf --", 1, true) then counterFail = counterFail + 1; return "127\nsh: not found\n" end
    end })
    local h = newHome("fail-all")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000")
    local b = mkTrash(h, "runtime", "20260101-000000")
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "unknown", "first failed acknowledgement is uncertain")
    assertf(counterFail == 1, "only first folder attempted, no retry (" .. counterFail .. ")")
    local text = world.boxes[2].text
    assertf(world.boxes[2].type == 16 and contains(text, "0 of 2") and contains(text, a) and contains(text, b) and contains(text, "does not retry") and contains(text, "checks running jobs and remaining folders the next time Setup starts"), "names uncertain and unattempted folders: " .. text)
    assertf(not contains(text, "was started") and not claimsCompletion(text), "never claims a started or finished cleanup")
    assertf(exists(a) and exists(b), "the files are still there")
    assertf(contains(readAll(h.audit), "launch outcome unknown: 127 path=" .. b), "audit log tells the truth")
    assertf(not contains(readAll(h.audit), "Leftover-trash background cleanup started"), "and never says started")
    -- the failure is not an automatic retry: nothing is launched until the user says Yes again at a later start
    world.boxes = {}
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and counterFail == 1 and #world.boxes == 1, "the next start asks afresh and launches nothing by itself")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and counterFail == 1, "a No stops the question for that set")
    -- one of two fails
    local n = 0
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("rm -rf --", 1, true) then n = n + 1; if n == 2 then return "127\nboom\n" end end
    end })
    local h2 = newHome("fail-partial")
    fillLive(h2)
    local c = mkTrash(h2, "models", "20260101-000000")
    local d = mkTrash(h2, "models", "20260101-000001")
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "unknown", "confirmed earlier start followed by uncertain acknowledgement")
    assertf(contains(world.boxes[2].text, "1 of 2") and contains(world.boxes[2].text, d) and not contains(world.boxes[2].text, c .. "\n"), "only the failed folder is listed: " .. world.boxes[2].text)
    waitFor(function() return not exists(c) end, 20)
    assertf(not exists(c) and exists(d), "the started one is removed, the failed one stays")
    -- the launch script's own run-time check: the folder turns into a symlink between our revalidation and the script (exit 3)
    local e, decoy3
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("rm -rf --", 1, true) and e and not decoy3 then
            decoy3 = sandbox("exit3-decoy")
            makeTree(decoy3, 1, 1)
            realExecute("/bin/rm -rf " .. q(e) .. " && ln -s " .. q(decoy3) .. " " .. q(e))
        end
    end })
    local h3 = newHome("fail-exit3")
    fillLive(h3)
    e = mkTrash(h3, "models", "20260101-000000")
    world.answer = answerSeq(6, 1)
    local r = setupLeftoverTrashOffer(runtimeFor(h3))
    assertf(decoy3 and r == "unknown", "the launch script's run-time check refuses a symlink (exit 3): " .. tostring(r))
    assertf(isLink(e) and exists(decoy3 .. "/d1/f1.bin"), "symlink and target untouched")
    assertf(#world.boxes == 2 and world.boxes[2].type == 16 and contains(world.boxes[2].text, "0 of 1"), "reported as uncertain without inferring the shell exit provenance")
    assertf(world.rets[#world.rets] == 3, "the script exited 3")
    report("a-launch-failure-is-reported-truthfully-and-never-retried")
end

-- ===========================================================================
-- 10) big trees: the UI is not held by the deletion; du is bounded
-- ===========================================================================
local function testLargeTreesDoNotBlockTheUiAndTheSizeIsBounded()
    installStubs(OSNAME, "en")
    local h = newHome("large")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000", 6, 15)
    local b = mkTrash(h, "runtime", "20260101-000000", 6, 15)
    world.answer = answerSeq(6, 1)
    setSlow(true)
    local started = os.time()
    local r = setupLeftoverTrashOffer(runtimeFor(h))
    local took = os.time() - started
    assertf(r == "started" and took <= 3, "offer + launch of two big trees returns quickly (" .. took .. " s)")
    assertf(count(a) > 20 and count(b) > 20 and finishedLines(h) == 0, "the deletion is still going on, in the background")
    assertf(waitFor(function() return finishedLines(h) == 2 end, 90) and not exists(a) and not exists(b), "and it completes")
    setSlow(false)
    -- du that does not answer in time: the prompt still appears, the size is honestly unknown, nothing is deleted
    installStubs(OSNAME, "en", { execOverride = function(cmd) if cmd:find("du -sk", 1, true) then return "-1005\n" end end })
    local h2 = newHome("large-du-timeout")
    fillLive(h2)
    local c = mkTrash(h2, "models", "20260101-000000")
    assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "declined" and #world.boxes == 1, "prompt still shown")
    assertf(contains(world.boxes[1].text, "Disk space used: unknown (could not be measured quickly)"), "size honestly unknown: " .. world.boxes[1].text)
    assertf(exists(c) and not anyRm(), "nothing deleted")
    assertf(world.timeouts[#world.execs] ~= nil, "bounded")
    local bounded = false
    for idx, cmd in ipairs(world.execs) do if cmd:find("du -sk", 1, true) and world.timeouts[idx] > 0 and world.timeouts[idx] <= 10000 then bounded = true end end
    assertf(bounded, "du runs with a finite timeout")
    -- partial / mismatching du output is never summed into a wrong total
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("du -sk", 1, true) then return "0\n123\t/some/other/path\n" end
    end })
    local h3 = newHome("large-du-garbage")
    fillLive(h3)
    mkTrash(h3, "models", "20260101-000000")
    setupLeftoverTrashOffer(runtimeFor(h3))
    assertf(contains(world.boxes[1].text, "unknown (could not be measured quickly)"), "an answer about other paths is ignored")
    -- discovery itself never deletes or recurses: only the listing script, du and guard checks run
    for _, cmd in ipairs(world.execs) do
        assertf(not cmd:find("rm ", 1, true) and not cmd:find("find ", 1, true), "discovery launches no rm and no recursive find: " .. cmd)
    end
    report("large-trees-do-not-block-the-ui-and-the-size-is-bounded")
end

-- ===========================================================================
-- 11) shell safety: hostile and awkward folder names
-- ===========================================================================
local function testAwkwardNamesAreHandledOrRefusedSafely()
    installStubs(OSNAME, "en")
    local function try(label, xdgLeaf, expectFound)
        world.boxes, world.execs, world.timeouts, world.rets = {}, {}, {}, {}
        local h = newHome("awkward", xdgLeaf)
        fillLive(h)
        local t = mkTrash(h, "models", "20260101-000000")
        local found = setupLeftoverTrashDiscover(runtimeFor(h))
        assertf(#found == expectFound, label .. ": found " .. #found .. " expected " .. expectFound)
        if expectFound == 1 then
            world.answer = answerSeq(6, 1)
            assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "started", label .. ": started")
            assertf(waitFor(function() return not exists(t) end, 20), label .. ": removed")
            world.answer = nil
        else
            assertf(exists(t), label .. ": left alone")
        end
    end
    if PLATFORM == "linux" then
        try("spaces", "my xdg dir", 1)
        try("unicode", "Müzik Wërk", 1)
        try("single quote and space", "it's mine", 1)
        try("double quote", 'say "hi"', 1)
        try("semicolon, pipe and spaces", "x; touch HIT; y|z", 1)
        try("both quote kinds", "it's \"x\"", 0)
        try("newline", "line1\nline2", 0)
    else
        try("macOS default (a space in Application Support)", nil, 1)
    end
    -- shell metacharacters in the (saved) runtime base: the listing, du, guard and launch pass them as positional parameters only
    installStubs(OSNAME, "en")
    local h = newHome("hostile-base")
    fillLive(h)
    local evil = h.root .. "/evil $(touch HIT) `touch HIT` ; touch HIT ; & | > * ? [ab] $HOME %s %n \\x"
    local base = evil .. "/STEMwerk"
    local trash = evil .. "/.stemwerk-runtime-trash/runtime-20260101-000000"
    makeTree(trash, 2, 2)
    EXT.values.runtimeBase = base
    local found = setupLeftoverTrashDiscover({ base = base })
    assertf(#found == 1 and found[1].path == trash, "a hostile runtime base is found as plain text")
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer({ base = base }) == "started", "and cleaned")
    assertf(waitFor(function() return not exists(trash) end, 20), "removed")
    local plain = (os.getenv("PWD") or ".")
    for _, spot in ipairs({ "HIT", h.root .. "/HIT", evil .. "/HIT", plain .. "/HIT", "/tmp/HIT" }) do
        assertf(not exists(spot), "no injected command ran: " .. spot)
    end
    EXT.values.runtimeBase = nil
    report("awkward-names-are-handled-or-refused-safely")
end

-- ===========================================================================
-- 12) H3's Delete models / Delete runtime are unchanged and independent
-- ===========================================================================
local function testH3DeleteIsUnchangedAndIndependent()
    installStubs(OSNAME, "en")
    local h = newHome("h3")
    fillLive(h)
    makeTree(h.base .. "/models", 2, 3)
    setSlow(true)
    local ok, msg = STEMWERK_SETUP_TEST_HOOKS.deleteDownloadedModels(runtimeFor(h), { skipConfirm = true, noDialogs = true })
    assertf(ok == true and contains(msg, "still being deleted in the background"), "H3 Delete models text unchanged: " .. tostring(msg))
    local leaf = sh("ls -1 " .. q(h.modelTrash)):gsub("%s+$", "")
    local trash = h.modelTrash .. "/" .. leaf
    local launches = rmLaunches()
    assertf(#launches == 1 and launches[1].cmd == setupTrashDeleteCommand(trash, h.audit, "models"), "the H3 launch is exactly one guarded command: "
        .. tostring(launches[1] and launches[1].cmd) .. " VS " .. tostring(setupTrashDeleteCommand(trash, h.audit, "models")))
    assertf(execsMatching("ls -di") == 0 and execsMatching("du -sk") == 0 and #world.boxes == 0, "Delete models neither lists leftovers nor asks")
    waitFor(function() return finishedLines(h) == 1 end, 40)
    setSlow(false)
    -- Delete runtime on the same installation
    fillLive(h)
    world.execs, world.timeouts, world.rets = {}, {}, {}
    local ok2, msg2 = STEMWERK_SETUP_TEST_HOOKS.deleteRuntimeBase(runtimeFor(h), { skipConfirm = true, noDialogs = true })
    assertf(ok2 == true and contains(msg2, "still being deleted in the background") and #rmLaunches() == 1, "H3 Delete runtime text and launch unchanged")
    assertf(execsMatching("ls -di") == 0 and execsMatching("du -sk") == 0, "Delete runtime does not touch the leftover logic")
    waitFor(function() return finishedLines(h) == 2 end, 30)
    report("h3-delete-models-and-runtime-are-unchanged-and-independent")
end

-- ===========================================================================
-- 12b) the prompt and the reports in NL and DE
-- ===========================================================================
local function testThePromptAndTheReportsAreTranslated()
    local expect = { nl = { "Mappen: 2", "Gebruikte schijfruimte:", "gestart" }, de = { "Ordner: 2", "Belegter Speicherplatz:", "gestartet" } }
    for lang, words in pairs(expect) do
        installStubs(OSNAME, lang)
        local h = newHome("lang-" .. lang)
        fillLive(h)
        local a = mkTrash(h, "models", "20260101-000000")
        local b = mkTrash(h, "runtime", "20260101-000000")
        world.answer = answerSeq(6, 1)
        assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "started", lang .. ": started")
        local prompt, done = world.boxes[1].text, world.boxes[2].text
        assertf(contains(prompt, words[1]) and contains(prompt, words[2]) and not contains(prompt, "Folders:") and not prompt:find("<%a+>"), lang .. " prompt is translated and filled: " .. prompt)
        assertf(contains(done, words[3]) and not done:find("<%a+>") and not contains(done, "was started"), lang .. " report is translated and filled: " .. done)
        waitFor(function() return not exists(a) and not exists(b) end, 20)
        -- the unknown-size wording is translated as well
        installStubs(OSNAME, lang, { execOverride = function(cmd) if cmd:find("du -sk", 1, true) then return "-1005\n" end end })
        local h2 = newHome("lang2-" .. lang)
        fillLive(h2)
        mkTrash(h2, "models", "20260101-000000")
        setupLeftoverTrashOffer(runtimeFor(h2))
        assertf(not contains(world.boxes[1].text, "could not be measured") and not world.boxes[1].text:find("<%a+>"), lang .. " unknown size is translated: " .. world.boxes[1].text)
    end
    report("the-prompt-and-the-reports-are-translated")
end

-- ===========================================================================
-- 8b) v2: consent lifecycle. A Yes is never stored; failed, partial and interrupted cleanups are offered again at a
--     LATER start (fresh consent, nothing retried by itself); a running cleanup is neither offered nor launched twice
-- ===========================================================================
local function testConsentIsFreshAfterAFailedPartialOrInterruptedCleanup()
    -- (a) launch failure, then Setup restart: asked again, nothing launched by itself, a later Yes works
    local failing = true
    local fails = 0
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if failing and cmd:find("rm -rf --", 1, true) then fails = fails + 1; return "127\nsh: not found\n" end
    end })
    local h = newHome("fresh-launch-failed")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000")
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "unknown" and fails == 1, "the launch failed once")
    assertf(EXT.values.leftoverTrashRefused == nil, "the Yes was not stored")
    local launchesBefore = #rmLaunches()
    restartReaper("en", { execOverride = function(cmd)
        if failing and cmd:find("rm -rf --", 1, true) then fails = fails + 1; return "127\nsh: not found\n" end
    end })
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined", "after the restart the leftover is offered again (fresh consent)")
    assertf(#world.boxes == 1 and fails == 1 and not anyRm(), "...and nothing was launched or retried by itself")
    EXT.values.leftoverTrashRefused = nil          -- the user changed their mind at yet another start
    failing = false
    restartReaper("en")
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "started" and waitFor(function() return not exists(a) end, 20), "a fresh Yes cleans it now")
    -- (b) successful cleanup: nothing left, nothing asked, a NEW folder is a new question (the old Yes authorizes nothing)
    restartReaper("en")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "none" and #world.boxes == 0, "a successful cleanup leaves nothing to ask about")
    local fresh = mkTrash(h, "models", "20260202-000000")
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and #world.boxes == 1 and exists(fresh) and not anyRm(),
        "a newly discovered folder is a new question; the earlier Yes deleted nothing here")
    -- the old path recreated after the cleanup is also just a new leftover, never auto-deleted
    restartReaper("en")
    makeTree(a, 1, 2)
    EXT.values.leftoverTrashRefused = nil
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and exists(a) and not anyRm(), "a recreated path is not covered by an earlier Yes")

    -- (c) a background failure: the job runs, rm fails (rc != 0), the folder stays -> offered again, not retried
    if isRoot() then
        print("INFO root: permission-based background failure not constructible, part (c) skipped")
    else
        restartReaper("en")
        local h2 = newHome("fresh-bg-fail")
        fillLive(h2)
        local c = mkTrash(h2, "runtime", "20260101-000000", 2, 3)
        realExecute("mkdir -p " .. q(c .. "/lock") .. " && echo x > " .. q(c .. "/lock/stuck.bin") .. " && chmod 555 " .. q(c .. "/lock"))
        world.answer = answerSeq(6, 1)
        assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "started", "the job starts (it reports nothing about the future)")
        assertf(waitFor(function() return contains(readAll(h2.audit), "Delete-runtime background cleanup finished rc=1") end, 20), "H3 audit: the job ended with rc=1")
        assertf(exists(c .. "/lock/stuck.bin") and not exists(c .. "/d1"), "an incomplete cleanup: part of the folder is gone, part is stuck")
        local launches = #rmLaunches()
        restartReaper("en")
        world.answer = answerSeq(7)
        assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "declined" and #world.boxes == 1 and contains(world.boxes[1].text, "Folders: 1"),
            "the incomplete leftover is offered again at the next start")
        assertf(not anyRm(), "...and nothing was retried by itself")
        realExecute("chmod 755 " .. q(c .. "/lock"))
        EXT.values.leftoverTrashRefused = nil
        restartReaper("en")
        world.answer = answerSeq(6, 1)
        assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "started" and waitFor(function() return not exists(c) end, 20), "a fresh Yes removes the rest")
    end

    -- (d) partial: one folder starts, the other cannot be launched -> only the other is offered at the next start
    local second = 0
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("rm -rf --", 1, true) then second = second + 1; if second == 2 then return "127\nboom\n" end end
    end })
    local h3 = newHome("fresh-partial")
    fillLive(h3)
    local p1 = mkTrash(h3, "models", "20260101-000000")
    local p2 = mkTrash(h3, "models", "20260101-000001")
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h3)) == "unknown", "confirmed earlier start followed by uncertain acknowledgement")
    assertf(waitFor(function() return not exists(p1) end, 20) and exists(p2), "the started folder is gone, the other stays")
    restartReaper("en")
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h3)) == "declined" and contains(world.boxes[1].text, "Folders: 1"), "only the folder that was not cleaned is offered again")

    -- (e) an interrupted job (the machine went away mid-delete): partial folder, no process, no finished line
    installStubs(OSNAME, "en")
    local h4 = newHome("fresh-killed")
    fillLive(h4)
    local k = mkTrash(h4, "models", "20260101-000000", 3, 20)
    setSlow(true)
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h4)) == "started", "started")
    assertf(setupLeftoverTrashActive(setupLeftoverTrashDiscover(runtimeFor(h4)))[k] == true, "while the job runs the folder is active")
    killJob(k)
    setSlow(false)
    assertf(exists(k) and finishedLines(h4) == 0, "killed: a partial folder, no 'finished' line")
    restartReaper("en")
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h4)) == "declined" and #world.boxes == 1 and contains(world.boxes[1].text, "Folders: 1"),
        "an interrupted cleanup is offered again after a REAPER restart")
    assertf(not anyRm() or #rmLaunches() == 0, "and not retried by itself")
    report("consent-is-fresh-after-a-failed-partial-or-interrupted-cleanup")
end

local function testAReopenedSetupDuringAnActiveCleanupIsSilentAndStartsNoSecondJob()
    installStubs(OSNAME, "en")
    local h = newHome("active")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000", 3, 20)
    setSlow(true)
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "started", "started")
    local launches = #rmLaunches()
    -- the same process, a REAPER restart, and the real start-up chunk: all silent, none launches
    local boxesBefore = #world.boxes
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "active" and #world.boxes == boxesBefore and #rmLaunches() == launches, "same session: silent")
    restartReaper("en")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "active" and #world.boxes == 0 and #rmLaunches() == 0, "after a REAPER restart: silent, no second job")
    installStubs(OSNAME, "en", { entry = true, resource = h.root .. "/resource" })
    assertf(#world.boxes == 0 and execsMatching("rm -rf --") == 0 and world.gfxInit == 1 and #world.deferred == 1, "the real Setup start: no question, no job, the menu starts once")
    assertf(contains(readAll(h.audit), "still running for 1 folder"), "logged")
    -- a NEW leftover while the first is still being removed: only the new one is asked about (and launched on Yes)
    restartReaper("en")
    local b = mkTrash(h, "runtime", "20260303-000000", 1, 2)
    world.answer = answerSeq(6, 1)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "started", "the new folder is cleaned")
    assertf(contains(world.boxes[1].text, "Folders: 1") and not contains(world.boxes[1].text, a), "the question names only the new folder")
    local mine = rmLaunches()
    assertf(#mine == 1 and mine[1].cmd == setupTrashDeleteCommand(b, h.audit, "runtime"), "exactly one launch, for the new folder only")
    assertf(waitFor(function() return not exists(a) and not exists(b) end, 60), "both end up removed")
    setSlow(false)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "none", "nothing left")
    -- another Setup instance launched the cleanup between this instance's question and its Yes: no second job
    installStubs(OSNAME, "en")
    local hd = newHome("active-dup")
    fillLive(hd)
    local d = mkTrash(hd, "models", "20260101-000000", 3, 20)
    setSlow(true)
    world.onBox = function(box)
        if box.type == 4 then setupStartTrashDelete("models", d); return 6 end
        return 1
    end
    assertf(setupLeftoverTrashOffer(runtimeFor(hd)) == "changed", "a folder that became active after the question is not launched again")
    assertf(#rmLaunches() == 1 and world.boxes[2].type == 16, "only the other instance's launch exists")
    assertf(waitFor(function() return not exists(d) end, 60), "and its job completes")
    setSlow(false)
    -- the liveness evidence itself
    local ps
    installStubs(OSNAME, "en", { execOverride = function(cmd) if cmd:find("ps -A -o args=", 1, true) and ps then return ps end end })
    local h2 = newHome("active-ps")
    fillLive(h2)
    local p = h2.modelTrash .. "/models-20260101-000000"
    local item = { { kind = "models", path = p, inode = "1" } }
    local audit = h2.audit
    local function active(out) ps = out; return setupLeftoverTrashActive(item) end
    assertf(active("0\nrm -rf -- " .. p .. "\n")[p], "rm -rf -- <folder>")
    assertf(active("0\n/bin/sh /shim/rm -rf -- " .. p .. "\n")[p], "an rm run through a wrapper")
    assertf(active("0\n  rm -rf -- " .. p .. "\n")[p], "ps indentation")
    assertf(active("0\n/bin/sh -c t=$1; ... background cleanup finished rc=%s ... &' sh " .. p .. " " .. audit .. " models\n")[p], "the H3 job's own subshell")
    for _, lookalike in ipairs({ "rm -rf -- " .. p .. "2", "rm -rf -- " .. p .. "/sub", "xrm -rf -- " .. p, "rm -rf " .. p, "rm -r -- " .. p, "tail -f " .. p,
                                  "/bin/sh -c background cleanup finished sh " .. p .. "x " .. audit .. " models",
                                  "/bin/sh -c something else sh " .. p .. " " .. audit .. " models", "vim " .. p }) do
        assertf(not active("0\n" .. lookalike .. "\n")[p], "not evidence of a running job: " .. lookalike)
    end
    assertf(active("0\nbash\n/usr/bin/foo\n")[p] == nil and type(active("0\nbash\n")) == "table", "a clean process list: nothing active")
    assertf(active("1\nps: boom\n") == nil, "ps failed: undecidable")
    assertf(active("0\n") == nil and active("0\n   \n") == nil, "an empty answer: undecidable")
    assertf(active("-1005\n") == nil and active("-999") == nil, "timeout / no such program: undecidable")
    -- undecidable job state: no question, no launch (fail closed), logged
    ps = "1\nps: boom\n"
    mkTrash(h2, "models", "20260101-000000")
    assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "unknown" and #world.boxes == 0 and not anyRm(), "ps broken: no question, nothing launched")
    assertf(contains(readAll(h2.audit), "job state could not be determined"), "logged")
    -- ... and when ps breaks only AFTER the Yes, the cleanup fails closed
    ps = nil
    local broke = false
    world.onBox = function(box) if box.type == 4 then ps = "1\nps: boom\n"; return 6 end return 1 end
    assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "changed" and not anyRm(), "job state unverifiable after consent: fail closed")
    report("a-reopened-setup-during-an-active-cleanup-is-silent-and-starts-no-second-job")
end

local function testAStaleBusyStateNeverSuppressesTheQuestionForLong()
    installStubs(OSNAME, "en")
    local h = newHome("busy")
    fillLive(h)
    mkTrash(h, "models", "20260101-000000")
    local now = 1800000000
    CLOCK = now
    -- a fresh flag (another Setup instance is asking right now): silent
    EXT.values.leftoverTrashBusy, EXT.persist.leftoverTrashBusy = tostring(now - 5), false
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "busy" and #world.boxes == 0, "a fresh busy flag: silent")
    -- stale (older than the lease), legacy "1", garbage: ignored, the question is asked
    for _, value in ipairs({ tostring(now - 3600), "1", "garbage", "" }) do
        world.boxes = {}
        EXT.values.leftoverTrashBusy, EXT.persist.leftoverTrashBusy = value, false
        EXT.values.leftoverTrashRefused = nil
        assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and #world.boxes == 1, "a stale / invalid busy flag (" .. value .. ") does not suppress the question")
    end
    -- the flag holds the time while asking, and is released afterwards
    EXT.values.leftoverTrashRefused, EXT.values.leftoverTrashBusy = nil, nil
    local seen
    world.onBox = function(box) if box.type == 4 then seen = EXT.values.leftoverTrashBusy end end
    setupLeftoverTrashOffer(runtimeFor(h))
    world.onBox = nil
    assertf(setupLeftoverTrashParseLease(seen).since == now and setupLeftoverTrashParseLease(seen).serial > 0 and (EXT.values.leftoverTrashBusy or "") == "", "unique identity plus timestamp while asking, released with an empty value after")
    assertf(EXT.persist.leftoverTrashBusy == false, "never persisted")
    -- a script hard-killed mid-question leaves the flag set; a REAPER restart clears it (non-persistent ExtState)
    EXT.values.leftoverTrashRefused = nil
    EXT.values.leftoverTrashBusy, EXT.persist.leftoverTrashBusy = tostring(now), false
    restartReaper("en")
    assertf(EXT.values.leftoverTrashBusy == nil, "the restart dropped the non-persistent flag")
    world.answer = answerSeq(7)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and #world.boxes == 1, "after a REAPER restart the question is asked")
    -- within one session the lease ends: busy at +599 s, free at +601 s
    EXT.values.leftoverTrashRefused = nil
    EXT.values.leftoverTrashBusy, EXT.persist.leftoverTrashBusy = tostring(now), false
    CLOCK = now + 599
    world.boxes = {}
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "busy" and #world.boxes == 0, "still inside the lease")
    CLOCK = now + 601
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and #world.boxes == 1, "the lease ran out: asked")
    CLOCK = nil
    report("a-stale-busy-state-never-suppresses-the-question-for-long")
end

local function testTheRefusalIsBoundToTheFolderIdentity()
    installStubs(OSNAME, "en")
    local h = newHome("identity")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000", 2, 3)
    local b = mkTrash(h, "runtime", "20260101-000000", 2, 3)
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined", "No for the pair")
    local function inode(path) return sh("ls -di " .. q(path)):match("^%s*(%d+)") end
    local before = inode(a)
    -- a different directory under the SAME path (built first, swapped with the old one still alive: a new inode)
    makeTree(a .. ".new", 1, 1)
    realExecute("mv " .. q(a) .. " " .. q(a .. ".old") .. " && mv " .. q(a .. ".new") .. " " .. q(a) .. " && /bin/rm -rf " .. q(a .. ".old"))
    assertf(inode(a) ~= before, "fixture: the replacement has another identity")
    world.boxes = {}
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and #world.boxes == 1 and contains(world.boxes[1].text, "Folders: 2"),
        "a directory recreated at the same path does not inherit the refusal: asked afresh")
    assertf(exists(a) and exists(b) and not anyRm(), "and nothing was deleted")
    world.boxes = {}
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "the new identity is remembered from then on")
    -- the same holds after a REAPER restart
    restartReaper("en")
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "refused" and #world.boxes == 0, "...across a restart")
    -- a refusal never authorizes a deletion: a Yes later still re-validates the identity it was asked about
    EXT.values.leftoverTrashRefused = nil
    world.onBox = function(box)
        if box.type == 4 then
            makeTree(b .. ".new", 1, 1)
            realExecute("mv " .. q(b) .. " " .. q(b .. ".old") .. " && mv " .. q(b .. ".new") .. " " .. q(b) .. " && /bin/rm -rf " .. q(b .. ".old"))
            return 6
        end
        return 1
    end
    assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "changed" and not anyRm() and exists(a) and exists(b), "a swap between the question and the Yes: fail closed")
    report("the-refusal-is-bound-to-the-folder-identity")
end

local function testTheDiskUsageIsOnlyShownWhenItIsCompleteAndExact()
    installStubs(OSNAME, "en")
    local h = newHome("du")
    fillLive(h)
    local a = mkTrash(h, "models", "20260101-000000", 2, 3)
    local b = mkTrash(h, "runtime", "20260101-000000", 2, 3)
    local set = setupLeftoverTrashDiscover(runtimeFor(h))
    assertf(#set == 2, "fixture")
    local reply
    installStubs(OSNAME, "en", { execOverride = function(cmd) if cmd:find("du -sk", 1, true) and reply then return reply end end })
    local h2 = newHome("du2")
    fillLive(h2)
    local p1 = mkTrash(h2, "models", "20260101-000000", 1, 1)
    local p2 = mkTrash(h2, "runtime", "20260101-000000", 1, 1)
    local pair = setupLeftoverTrashDiscover(runtimeFor(h2))
    local function line(kb, path) return kb .. "\t" .. path .. "\n" end
    local good = line(100, pair[1].path) .. line(200, pair[2].path)
    reply = "0\n" .. good
    assertf(setupLeftoverTrashMeasureKb(pair) == 300, "a complete, exact answer is summed")
    local cases = {
        { "non-zero exit with plausible, complete-looking numbers", "1\n" .. good },
        { "exit 2", "2\n" .. good },
        { "timeout", "-1005\n" .. good },
        { "no such program (macOS-style)", "-999" },
        { "empty output", "0\n" },
        { "a missing line", "0\n" .. line(100, pair[1].path) },
        { "an extra line for a path outside the set", "0\n" .. good .. line(5, "/somewhere/else") },
        { "a duplicate line", "0\n" .. good .. line(100, pair[1].path) },
        { "the right number of lines but one names a path outside the set", "0\n" .. line(100, pair[1].path) .. line(5, "/somewhere/else") },
        { "a garbage line", "0\n" .. good .. "du: something odd\n" },
        { "a non-numeric size", "0\n" .. line("12x", pair[1].path) .. line(200, pair[2].path) },
        { "a negative size", "0\n" .. line("-5", pair[1].path) .. line(200, pair[2].path) },
        { "a size without a path", "0\n100\n200\n" },
        { "a relative path", "0\n" .. line(100, "relative/x") .. line(200, pair[2].path) },
    }
    for _, c in ipairs(cases) do
        reply = c[2]
        assertf(setupLeftoverTrashMeasureKb(pair) == nil, "unknown for: " .. c[1])
    end
    -- and the prompt says so, never a number
    reply = "1\n" .. good
    world.boxes = {}
    setupLeftoverTrashOffer(runtimeFor(h2))
    assertf(contains(world.boxes[1].text, "Disk space used: unknown (could not be measured quickly)") and not world.boxes[1].text:find("Disk space used: %d"),
        "an unreliable measurement is shown as unknown: " .. world.boxes[1].text)
    EXT.values.leftoverTrashRefused = nil
    reply = "0\n" .. good
    world.boxes = {}
    setupLeftoverTrashOffer(runtimeFor(h2))
    assertf(contains(world.boxes[1].text, "Disk space used: 300 KB"), "an exact one is shown: " .. world.boxes[1].text)
    -- the REAL du: a partly unreadable tree exits non-zero with a smaller, plausible total -> unknown, not that total
    if isRoot() then
        print("INFO root: unreadable-directory du case skipped")
    else
        installStubs(OSNAME, "en")
        local h3 = newHome("du-real")
        fillLive(h3)
        local c = mkTrash(h3, "models", "20260101-000000", 2, 40)
        realExecute("mkdir -p " .. q(c .. "/secret") .. " && echo data > " .. q(c .. "/secret/f.bin") .. " && chmod 000 " .. q(c .. "/secret"))
        local real = setupLeftoverTrashDiscover(runtimeFor(h3))
        local raw = sh("du -sk -- " .. q(c) .. " 2>/dev/null; echo rc=$?")
        assertf(raw:match("^%d+") and raw:match("rc=([1-9])"), "fixture: the real du prints a total AND exits non-zero: " .. raw)
        assertf(setupLeftoverTrashMeasureKb(real) == nil, "the real du with an unreadable subtree: unknown, not the partial total")
        realExecute("chmod 755 " .. q(c .. "/secret"))
        assertf(setupLeftoverTrashMeasureKb(real) ~= nil, "readable again: measured")
    end
    report("the-disk-usage-is-only-shown-when-it-is-complete-and-exact")
end

-- ===========================================================================
-- 13) the real Setup start-up path: one prompt, then the normal flow exactly once
-- ===========================================================================
local function entryTrace(w)
    local tickDeferred = 0
    for _, fn in ipairs(w.deferred) do if fn == existingRuntimeSetupMenuTick then tickDeferred = tickDeferred + 1 end end
    local types = {}
    for i, b in ipairs(w.boxes) do types[i] = tostring(b.type) end
    return string.format("boxes=[%s] defers=%d menuTickDefers=%d gfxInit=%d extWrites=%d", table.concat(types, ","), #w.deferred, tickDeferred, w.gfxInit, EXT.writes)
end

-- newHome FIRST (it points HOME / XDG_DATA_HOME at a sandbox), then the real start-up chunk runs inside installStubs
local function startup(label, prep, answers)
    local h = newHome("entry-" .. label)
    if prep then prep(h) end
    installStubs(OSNAME, "en", { entry = true, answer = answers and answerSeq((table.unpack or unpack)(answers)) or nil, resource = h.root .. "/resource" })
    return h
end

local function testTheSetupStartupPathAsksOnceAndKeepsTheNormalFlow()
    -- (a) runtime present, no leftovers: the normal menu starts, no prompt (this trace is compared with the baseline's)
    do
        startup("none", fillLive)
        local t = entryTrace(world)
        assertf(#world.boxes == 0 and world.gfxInit == 1 and #world.deferred == 1 and world.deferred[1] == existingRuntimeSetupMenuTick, "no leftovers: no prompt, the menu starts once: " .. t)
        assertf(execsMatching("rm -rf") == 0, "no deletion")
        print("TRACE entry-none " .. t)
    end
    local function getMenu()
        return STEMWERK_SETUP_TEST_HOOKS and STEMWERK_SETUP_TEST_HOOKS.getSetupMenu and STEMWERK_SETUP_TEST_HOOKS.getSetupMenu() or nil
    end

    -- Drive one modal tick to render button positions and click the requested button id ("yes", "no", "close").
    local function consumeSingleMenuTick()
        assertf(#world.deferred == 1 and world.deferred[1] == existingRuntimeSetupMenuTick,
            "expected exactly one pending menu tick before frame, got " .. tostring(#world.deferred))
        local tick = table.remove(world.deferred, 1)
        tick()
        assertf(#world.deferred == 1 and world.deferred[1] == existingRuntimeSetupMenuTick,
            "expected menu tick to schedule exactly one successor, got " .. tostring(#world.deferred))
    end

    local function awaitMeasurement()
        for _=1,250 do
            local m=getMenu()
            if not m or not m.confirmModal or m.confirmModal.id~="leftover-trash-measure" then return end
            realExecute("sleep 0.02")
            consumeSingleMenuTick()
        end
        error("measurement did not settle")
    end

    local function clickModalButton(buttonId)
        local m = getMenu()
        assertf(m ~= nil and m.confirmModal ~= nil, "expected an open SETUP_MENU modal")
        gfx.mouse_cap, gfx.mouse_x, gfx.mouse_y = 0, 0, 0
        consumeSingleMenuTick()
        m = getMenu()
        local rects = m and m.confirmModal and m.confirmModal.rendered and m.confirmModal.rendered.buttons or {}
        local target = nil
        for _, rect in ipairs(rects) do
            if rect.id == buttonId then target = rect break end
        end
        assertf(target ~= nil, "modal button not rendered: " .. tostring(buttonId))
        gfx.mouse_cap, gfx.mouse_x, gfx.mouse_y = 1, target.x + 2, target.y + 2
        consumeSingleMenuTick()
        gfx.mouse_cap, gfx.mouse_x, gfx.mouse_y = 0, 0, 0
    end

    -- (b) leftovers, No: opens in-window leftover-trash modal, menu starts once, nothing deleted; next start is quiet
    do
        local trash
        local h = startup("no", function(hh) fillLive(hh); trash = mkTrash(hh, "models", "20260101-000000") end)
        awaitMeasurement()
        local m = getMenu()
        assertf(#world.boxes == 0 and m and m.confirmModal and m.confirmModal.id == "leftover-trash",
            "existing runtime presents leftover-trash consent inside SETUP_MENU without blocking msgBox")
        assertf(contains(m.confirmModal.body, "Folders: 1"), "modal body names leftover count")
        assertf(m.confirmModal.buttons[m.confirmModal.focusedIndex].id == "no", "default focus is No")
        clickModalButton("no")
        local t = entryTrace(world)
        assertf(getMenu().confirmModal == nil, "modal closed after No")
        assertf(world.gfxInit == 1 and #world.deferred == 1 and world.deferred[1] == existingRuntimeSetupMenuTick, "the menu starts once and keeps ticking: " .. t)
        assertf(exists(trash) and #rmLaunches() == 0, "No keeps the folder")
        installStubs(OSNAME, "en", { entry = true, resource = h.root .. "/resource" })
        local m2 = getMenu()
        assertf(#world.boxes == 0 and m2 and m2.confirmModal == nil and world.gfxInit == 1 and #world.deferred == 1,
            "the second start does not ask again: " .. entryTrace(world))
        print("TRACE entry-no " .. t)
    end
    -- (c) leftovers, Yes: opens in-window leftover-trash modal -> Yes runs guarded cleanup -> in-window result modal
    do
        local trash
        local h = startup("yes", function(hh) fillLive(hh); trash = mkTrash(hh, "runtime", "20260101-000000") end)
        awaitMeasurement()
        local m = getMenu()
        assertf(#world.boxes == 0 and m and m.confirmModal and m.confirmModal.id == "leftover-trash",
            "existing runtime presents leftover-trash modal")
        clickModalButton("yes")
        assertf(getMenu().confirmModal ~= nil and getMenu().confirmModal.id == "leftover-trash-result",
            "cleanup started result shown in-window")
        clickModalButton("close")
        local t = entryTrace(world)
        assertf(#world.boxes == 0 and getMenu().confirmModal == nil, "no blocking OS boxes used; result modal dismissed: " .. t)
        assertf(world.gfxInit == 1 and #world.deferred == 1 and world.deferred[1] == existingRuntimeSetupMenuTick, "the menu still started once: " .. t)
        assertf(#rmLaunches() == 1 and rmLaunches()[1].cmd == setupTrashDeleteCommand(trash, h.audit, "runtime", h.home, SetupOperations.python(runtimeFor(h)), SetupOperations.workerCode()), "one guarded launch")
        assertf(waitFor(function() return not exists(trash) end, 20) and liveIntact(h), "removed, live installation intact")
        print("TRACE entry-yes " .. t)
    end
    -- (d) first run (no runtime): the leftover question first, then the ordinary first-run question
    do
        local trash
        startup("first", function(hh) trash = mkTrash(hh, "runtime", "20260101-000000") end, { 7, 7 })
        assertf(#world.boxes == 2 and contains(world.boxes[1].text, "Folders: 1") and contains(world.boxes[2].text, "Run this setup once"),
            "first run: leftover prompt, then the first-run question: " .. entryTrace(world))
        assertf(#world.deferred == 0 and world.gfxInit == 0 and exists(trash), "declined first run starts nothing")
    end
    -- (e) the foreign-OS runtime base flow (H2) stays first and stops Setup before any leftover logic
    do
        startup("h2", function(hh)
            fillLive(hh)
            mkTrash(hh, "models", "20260101-000000")
            EXT.values.runtimeBase = (PLATFORM == "macos") and "/home/alice/.local/share/STEMwerk" or "/Users/alice/Library/Application Support/STEMwerk"
        end, { 7 })
        assertf(#world.boxes == 1 and contains(world.boxes[1].text, "belongs to another operating system"), "H2 prompt only: " .. entryTrace(world))
        assertf(execsMatching("ls -di") == 0 and #world.deferred == 0, "no leftover detection under a refused base")
    end
    -- (f) a second Setup instance asking while the first one is asking stays silent; an internal error never stops Setup
    do
        installStubs(OSNAME, "en")
        local h = newHome("entry-busy")
        fillLive(h)
        mkTrash(h, "models", "20260101-000000")
        EXT.values.leftoverTrashBusy = tostring(os.time())
        assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "busy" and #world.boxes == 0, "busy flag: no second prompt")
        EXT.values.leftoverTrashBusy = nil
        world.answer = answerSeq(7)
        assertf(setupLeftoverTrashOffer(runtimeFor(h)) == "declined" and (EXT.values.leftoverTrashBusy or "") == "", "the flag is released after the question")
        assertf(EXT.persist.leftoverTrashBusy ~= true, "the busy flag is never persisted")
        installStubs(OSNAME, "en")
        local h2 = newHome("entry-error")
        fillLive(h2)
        mkTrash(h2, "models", "20260101-000000")
        setupLeftoverTrashDiscover = function() error("boom") end
        assertf(setupLeftoverTrashOffer(runtimeFor(h2)) == "error", "an internal error before the question is contained")
        assertf(contains(readAll(h2.audit), "Leftover-trash check failed"), "and logged")
        assertf(not anyRm() and #world.boxes == 0, "no deletion, no prompt after an error")
        -- an error INSIDE the question (flag already set) still releases the flag and stops nothing
        installStubs(OSNAME, "en")
        local h4 = newHome("entry-error-inside")
        fillLive(h4)
        mkTrash(h4, "models", "20260101-000000")
        setupLeftoverTrashMeasureKb = function() error("boom inside") end
        assertf(setupLeftoverTrashOffer(runtimeFor(h4)) == "error" and (EXT.values.leftoverTrashBusy or "") == "", "an error inside the question releases the busy flag")
        assertf(not anyRm() and #world.boxes == 0 and EXT.values.leftoverTrashRefused == nil, "nothing deleted, nothing remembered")
        installStubs(OSNAME, "en")
        world.answer = answerSeq(7)
        assertf(setupLeftoverTrashOffer(runtimeFor(h4)) == "declined", "and the next start simply asks (no automatic retry happened in between)")
    end
    report("the-setup-startup-path-asks-once-and-keeps-the-normal-flow")
end

-- Trace-only mode: the start-up path with a present runtime, with and without leftover folders, answering No.
-- Used to compare the baseline script (no H3b) with the patched one; prints TRACE lines only.
if os.getenv("H3B_TRACE_ONLY") then
    for _, platform in ipairs({ "Other", "OSX64" }) do
        OSNAME = platform
        PLATFORM = (platform == "OSX64") and "macos" or "linux"
        local h = newHome("trace-none-" .. platform)
        fillLive(h)
        installStubs(OSNAME, "en", { entry = true, resource = h.root .. "/resource" })
        print("TRACE " .. PLATFORM .. " no-leftovers " .. entryTrace(world))
        local h2 = newHome("trace-leftovers-" .. platform)
        fillLive(h2)
        mkTrash(h2, "models", "20260101-000000")
        mkTrash(h2, "runtime", "20260101-000000")
        installStubs(OSNAME, "en", { entry = true, resource = h2.root .. "/resource" })
        print("TRACE " .. PLATFORM .. " leftovers-present " .. entryTrace(world))
        local h3 = newHome("trace-first-" .. platform)
        installStubs(OSNAME, "en", { entry = true, resource = h3.root .. "/resource" })
        print("TRACE " .. PLATFORM .. " first-run-declined " .. entryTrace(world))
    end
    os.exit(0)
end

for _, platform in ipairs({ "Other", "OSX64" }) do
    OSNAME = platform
    PLATFORM = (platform == "OSX64") and "macos" or "linux"
    testNoLeftoversMeansNoPromptAndNoSideEffects()
    testOneLeftoverAsksExactlyOnceAndNoKeepsEverything()
    testSeveralLeftoversHaveTheRightCountAndSize()
    testYesLaunchesTheGuardedCleanupOncePerFolder()
    testTheAnswerSurvivesARestartAndAChangedSetAsksAgain()
    testAChangedMissingOrUnsafeTargetAfterConsentFailsClosed()
    testOnlyExactTrashShapesAreEligible()
    testTheShellListingIsOnlyAProposal()
    testUnsafeAndForeignRuntimeBasesAreRejected()
    testALaunchFailureIsReportedTruthfullyAndNeverRetried()
    testLargeTreesDoNotBlockTheUiAndTheSizeIsBounded()
    testAwkwardNamesAreHandledOrRefusedSafely()
    testH3DeleteIsUnchangedAndIndependent()
    testConsentIsFreshAfterAFailedPartialOrInterruptedCleanup()
    testAReopenedSetupDuringAnActiveCleanupIsSilentAndStartsNoSecondJob()
    testAStaleBusyStateNeverSuppressesTheQuestionForLong()
    testTheRefusalIsBoundToTheFolderIdentity()
    testTheDiskUsageIsOnlyShownWhenItIsCompleteAndExact()
    testThePromptAndTheReportsAreTranslated()
    testTheSetupStartupPathAsksOnceAndKeepsTheNormalFlow()
end
setSlow(false)
print("ALL PASS run_leftover_trash_h3b_headless")
