-- Headless behavioural tests for H3: the Linux "Delete models" / "Delete runtime" background
-- delete in STEMwerk_Setup_Internal.lua.
--
-- Drives the REAL production script (dofile, like the other tests/support/run_*_headless.lua
-- harnesses). Only the outside world is stubbed: reaper.ShowMessageBox, gfx, reaper.defer and
-- reaper.ExecProcess. ExecProcess is a FAITHFUL model (tests/support/execprocess_model.py, run
-- as a real process): no shell, literal argv, quotes group, no escapes, stdout+stderr captured,
-- the process is terminated at the timeout (result -1005). Everything the production code
-- launches is really executed, against fake trees in a temp directory.
--
-- A slow `rm` shim (first on PATH while the flag file exists) makes "rm takes longer than the
-- 1 s timeout of the old call" deterministic on any machine: it deletes the folder entry by
-- entry with a pause between entries.
--
-- The whole suite runs twice, once as Linux and once as macOS (OSNAME). The model is
-- platform-faithful: Linux = PATH search; macOS = NO PATH search (a bare program name never
-- starts and returns "-999", proven by the maintainer on REAPER/macOS, M1 and Intel). macOS
-- paths live under HOME/Library/Application Support.
--
-- Environment (set by tests/test_h3_delete_launch.py): H3_TMP, H3_EXECPROC, H3_PYTHON.

local function assertf(condition, message)
    if not condition then error(message, 2) end
end

local function scriptDir()
    local info = debug.getinfo(1, "S")
    local source = (info and info.source) or ""
    local path = source:match("^@(.*)$") or source
    return path:match("^(.*)[/\\][^/\\]+$") or "."
end

local REPO_ROOT = scriptDir() .. "/../.."
local TMP = assert(os.getenv("H3_TMP"), "H3_TMP")
local EXEC_MODEL = assert(os.getenv("H3_EXECPROC"), "H3_EXECPROC")
local PYTHON = assert(os.getenv("H3_PYTHON"), "H3_PYTHON")
local SLOW_FLAG = TMP .. "/slow.flag"
local ARGV_LOG = TMP .. "/execproc-argv.log"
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

-- a fake tree of `top` folders with `per` small files each (top * per "grandchildren" for the slow rm)
local function makeTree(dir, top, per)
    realExecute("mkdir -p " .. q(dir))
    for t = 1, top do
        realExecute("mkdir -p " .. q(dir .. "/d" .. t))
        for i = 1, per do writeFile(dir .. "/d" .. t .. "/f" .. i .. ".bin", "payload " .. i) end
    end
end

local function setSlow(on)
    if on then writeFile(SLOW_FLAG, "1") else realExecute("/bin/rm -f " .. q(SLOW_FLAG)) end
end

-- --- the world the stubs record -------------------------------------------------
local world
local env = {}          -- os.getenv overrides (false = unset)
local extState = {}

os.getenv = function(name)
    local value = env[name]
    if value == false then return nil end
    if value ~= nil then return value end
    return realGetenv(name)
end

local OSNAME = "Other"          -- what reaper.GetOS() reports in the current run ("Other" = Linux, "OSX64" = macOS)
local PLATFORM = "linux"
local function report(name)
    print("PASS " .. name .. (PLATFORM == "macos" and " [macos]" or ""))
end

local function modelExec(cmd, timeout)
    local started = io.popen("EXECPROC_PLATFORM=" .. PLATFORM .. " EXECPROC_MODEL_LOG=" .. q(ARGV_LOG) .. " " .. q(PYTHON) .. " -I " .. q(EXEC_MODEL) .. " "
        .. tostring(timeout) .. " " .. q(cmd) .. " 2>&1")
    local out = started:read("*a")
    started:close()
    return out
end

local INSTALL = sandbox("install")
assertf(realExecute("cp -R " .. q(REPO_ROOT .. "/scripts/reaper/.") .. " " .. q(INSTALL) .. " && /bin/rm -rf " .. q(INSTALL .. "/vendor")),
    "could not stage the install copy")
local TARGET = INSTALL .. "/_internal/STEMwerk_Setup_Internal.lua"

local function installStubs(reportedOS, lang, opts)
    opts = opts or {}
    PLATFORM = tostring(reportedOS):find("OSX") and "macos" or "linux"
    world = { boxes = {}, execs = {}, timeouts = {}, rets = {}, resource = opts.resource or (TMP .. "/resource-" .. counter) }
    -- A real REAPER resource directory exists independently of its optional install.
    -- Materialize only this harness's synthetic resource and Scripts parent.
    assertf(world.resource:sub(1, #TMP + 1) == TMP .. "/", "resource must stay in the sandbox")
    realExecute("mkdir -p " .. q(world.resource .. "/Scripts"))
    OPTIONAL_MODEL_INSTALL = nil
    OptionalModels = nil
    STEMWERK_SETUP_HEADLESS_TEST = true
    STEMWERK_SETUP_TEST_HOOKS = {}
    reaper = {
        ShowMessageBox = function(text, title, kind)
            world.boxes[#world.boxes + 1] = { title = title, text = text, type = kind }
            return 6
        end,
        GetOS = function() return reportedOS end,
        GetExtState = function(_, key) return extState[key] or "" end,
        SetExtState = function() end,
        HasExtState = function() return false end,
        DeleteExtState = function() end,
        ShowConsoleMsg = function() end,
        defer = function() end,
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
        init = function() end, quit = function() end, update = function() end, set = function() end,
        rect = function() end, setfont = function() end, drawstr = function() end,
        measurestr = function(s) return #tostring(s) * 7 end, getchar = function() return 0 end,
        mouse_wheel = 0, mouse_cap = 0, mouse_x = 0, mouse_y = 0, x = 0, y = 0, w = 560, h = 220,
    }
    local ok, err = pcall(dofile, TARGET)
    assertf(ok, "failed to load " .. TARGET .. ": " .. tostring(err))
    assertf(type(STEMWERK_SETUP_TEST_HOOKS.deleteDownloadedModels) == "function"
        and type(STEMWERK_SETUP_TEST_HOOKS.deleteRuntimeBase) == "function", "delete test hooks missing")
    world.boxes, world.execs, world.timeouts, world.rets = {}, {}, {}, {}
    setLanguage(lang or "en")
end

-- a fake STEMwerk home (HOME / XDG_DATA_HOME overridden for the production code)
local function newHome(label, xdgLeaf)
    local root = sandbox(label)
    local home = root .. "/home"
    local xdg = root .. "/" .. (xdgLeaf or "xdg")
    if PLATFORM == "macos" then xdg = home .. "/Library/Application Support" end
    realExecute("mkdir -p " .. q(home) .. " " .. q(xdg))
    env.HOME, env.XDG_DATA_HOME = home, xdg
    extState = {}
    return { root = root, home = home, xdg = xdg, base = xdg .. "/STEMwerk", audit = home .. "/.stemwerk_setup_delete.log",
             modelTrash = xdg .. "/STEMwerk/state/model-trash", runtimeTrash = xdg .. "/.stemwerk-runtime-trash" }
end

local function runtimeFor(h)
    return { base = h.base, runtimeState = h.base .. "/state", runtimeLogs = h.base .. "/logs", venvDir = h.base .. "/.venv",
             venvPython = h.base .. "/.venv/bin/python" }
end

local function fillRuntime(h, top, per)
    realExecute("mkdir -p " .. q(h.base .. "/state") .. " " .. q(h.base .. "/logs") .. " " .. q(h.base .. "/models"))
    writeFile(h.base .. "/state/bootstrap.env", "STATUS=ok\n")
    makeTree(h.base .. "/.venv", top, per)
    writeFile(h.base .. "/models/m.onnx", "model")
end

local function deleteModels(h, opts)
    return STEMWERK_SETUP_TEST_HOOKS.deleteDownloadedModels(runtimeFor(h), { skipConfirm = true, noDialogs = true })
end
local function deleteRuntime(h)
    return STEMWERK_SETUP_TEST_HOOKS.deleteRuntimeBase(runtimeFor(h), { skipConfirm = true, noDialogs = true })
end
local function deleteKind(kind, h)
    if kind == "models" then return deleteModels(h) end
    return deleteRuntime(h)
end

-- nothing moved, nothing launched (the existing setup log may add a log file; that is not a move)
local function untouched(h, kind)
    local trashRoot = (kind == "models") and h.modelTrash or h.runtimeTrash
    if exists(trashRoot) and count(trashRoot) > 1 then return false, "something is in the trash" end
    if kind == "models" then
        if not exists(h.base .. "/models/d1/f1.bin") then return false, "models content moved" end
    else
        if not exists(h.base .. "/.venv/d1/f1.bin") or not exists(h.base .. "/models/m.onnx") then return false, "runtime content moved" end
    end
    return true
end
local function launchedShell()
    local found = {}
    for idx, cmd in ipairs(world.execs) do
        if cmd:find("^/bin/sh %-c ") and cmd:find("rm -rf --", 1, true) then found[#found + 1] = { cmd = cmd, timeout = world.timeouts[idx], ret = world.rets[idx] } end
    end
    return found
end
local function anyRmLaunch()
    for _, cmd in ipairs(world.execs) do
        if cmd:find("rm -rf", 1, true) then return true end
    end
    return false
end

-- ExecProcess line splitting (quotes group, nothing else), independent of the Python model
local function execProcessTokens(cmd)
    local tokens, i, n = {}, 1, #cmd
    while i <= n do
        while i <= n and cmd:sub(i, i):find("%s") do i = i + 1 end
        if i > n then break end
        local tok = ""
        while i <= n and not cmd:sub(i, i):find("%s") do
            local c = cmd:sub(i, i)
            if c == '"' or c == "'" then
                local j = cmd:find(c, i + 1, true)
                assertf(j ~= nil, "unterminated quote in: " .. cmd)
                tok = tok .. cmd:sub(i + 1, j - 1)
                i = j + 1
            else
                tok = tok .. c
                i = i + 1
            end
        end
        tokens[#tokens + 1] = tok
    end
    return tokens
end

local function claimsCompletion(text)
    for _, phrase in ipairs({ "were deleted", "was deleted", "have been deleted", "has been deleted", "is deleted",
                              "zijn verwijderd", "is verwijderd", "zijn gewist", "is gewist", "wurden gelöscht", "wurde gelöscht" }) do
        if contains(text, phrase) then return phrase end
    end
    return nil
end

-- ===========================================================================
-- 0) the faithful model itself (facts proven live in report 33)
-- ===========================================================================
local function testTheExecProcessModelIsFaithful()
    installStubs(OSNAME, "en")
    local out = modelExec('/bin/echo "a  b" \'c  d\' e$HOME f&g', 5000)
    assertf(out == "0\na  b c  d e$HOME f&g\n", "quotes group; $ and & stay literal: " .. out)
    local semi = modelExec("/bin/sleep 3;echo x", 5000)
    assertf(semi:match("^1\n") and contains(semi, "invalid time interval"), "';' is an argument, not an operator: " .. semi)
    local started = os.time()
    local cut = modelExec("/bin/sleep 4", 500)
    assertf(cut:match("^%-1005") and os.time() - started <= 2, "the foreground process is terminated at the timeout: " .. cut)
    if PLATFORM == "macos" then
        -- the maintainer's probes on REAPER/macOS (M1 and Intel)
        assertf(modelExec("echo hi", 5000) == "-999", "macOS: a bare program name never starts (-999)")
        assertf(modelExec("/bin/echo a;echo b", 5000) == "0\na;echo b\n", "macOS: no shell either")
        assertf(modelExec("/bin/sh -c 'echo a; echo b'", 5000) == "0\na\nb\n", "macOS: /bin/sh -c works")
        assertf(modelExec("sleep 1", 5000) == "-999", "macOS: no PATH search for any bare name")
        -- the maintainer's quote probe on REAPER/macOS: double quotes group (a path with a space), single quotes group
        assertf(modelExec([[/bin/sh -c 'printf "[%s]\n" "$@"' sh "a b" c]], 5000) == "0\n[a b]\n[c]\n", "macOS: double- and single-quote grouping")
    else
        assertf(modelExec("echo hi", 5000) == "0\nhi\n", "Linux: PATH search")
    end
    assertf(modelExec([[/bin/sh -c 'printf "[%s]\n" "$@"' sh "a b" c]], 5000) == "0\n[a b]\n[c]\n", "double- and single-quote grouping (both platforms)")
    assertf(modelExec([[/bin/sh -c 'printf "[%s]\n" "$@"' sh 'a "b" c' "d 'e'"]], 5000) == "0\n[a \"b\" c]\n[d 'e']\n", "the other quote kind stays literal inside a group")
    local tokens = execProcessTokens('/bin/echo "a  b" \'c  d\' e$HOME f&g')
    assertf(#tokens == 5 and tokens[2] == "a  b" and tokens[3] == "c  d" and tokens[4] == "e$HOME" and tokens[5] == "f&g", "Lua tokenizer agrees")
    report("execprocess-model-is-faithful-to-the-proven-facts")
end

-- ===========================================================================
-- 1) the defect, characterised: the OLD command shape under the faithful model
-- ===========================================================================
local function testTheOldShapeNeverDeletesAnything()
    installStubs(OSNAME, "en")
    local h = newHome("old-shape")
    local trash = h.xdg .. "/trash/models-20260101-000000"
    makeTree(trash, 6, 10)
    local before = count(trash)
    setSlow(true)
    local out = modelExec('rm -rf "' .. trash .. '" >/dev/null 2>&1 &', 1000)
    setSlow(false)
    local left = count(trash)
    if PLATFORM == "macos" then
        -- bare `rm`: no PATH search on macOS, the program never starts, 100 % stays behind
        assertf(out == "-999" and left == before, "macOS old shape: rm never starts, everything stays (" .. left .. " of " .. before .. "): " .. out)
        report("old-command-shape-never-starts-and-leaves-everything-behind")
    else
        assertf(out:match("^%-1005"), "old shape: rm runs in the foreground and is terminated at the 1 s timeout: " .. out)
        assertf(exists(trash) and left > 1 and left < before, "old shape: a half-deleted trash is left behind (" .. left .. " of " .. before .. ")")
        report("old-command-shape-is-cut-off-and-leaves-a-half-deleted-trash")
    end
end

-- ===========================================================================
-- 2) the fix: complete removal, honest message, real end signal
-- ===========================================================================
local function finishedLine(h, label) return contains(readAll(h.audit), "Delete-" .. label .. " background cleanup finished rc=0") end

local function testModelsAreFullyRemovedAndTheMessageIsTruthful()
    installStubs(OSNAME, "en")
    local h = newHome("models-large")
    makeTree(h.base .. "/models", 6, 10)
    realExecute("mkdir -p " .. q(h.base .. "/state"))
    local before = count(h.base .. "/models")
    setSlow(true)
    local started = os.time()
    local ok, msg = deleteModels(h)
    local took = os.time() - started
    assertf(ok == true, "returns ok: " .. tostring(msg))
    -- the call returned while the background delete is still running
    local trashDirs = sh("ls -1 " .. q(h.modelTrash)):gsub("%s+$", "")
    assertf(trashDirs:match("^models%-%d%d%d%d%d%d%d%d%-%d%d%d%d%d%d$"), "STEMwerk-pattern trash dir: " .. trashDirs)
    local trash = h.modelTrash .. "/" .. trashDirs
    assertf(exists(trash) and count(trash) > 1, "the delete is still running when the call returns")
    assertf(not finishedLine(h, "models"), "no 'finished' signal while it is running")
    assertf(took <= 2, "the UI thread is not held for the duration of the delete (" .. took .. " s)")
    -- truthful message: says removal continues in the background, never claims completion
    assertf(contains(msg, "still being deleted in the background"), "message says the removal continues: " .. msg)
    assertf(not claimsCompletion(msg), "message must not claim the files are deleted: " .. msg)
    assertf(contains(msg, h.base .. "/models"), "message names the path")
    assertf(exists(h.base .. "/models") and count(h.base .. "/models") == 1, "an empty models folder is back at once")
    -- the real terminal signal
    assertf(waitFor(function() return finishedLine(h, "models") end, 40), "audit log gets 'background cleanup finished rc=0'")
    assertf(not exists(trash), "when the signal appears the trash folder is already gone (signal is not early)")
    assertf(count(h.modelTrash) == 1, "nothing is left in the trash root (was " .. before .. " entries)")
    -- exactly one launch: /bin/sh -c <constant script> sh <trash> <audit> models, bounded wait, returned at once
    local launches = launchedShell()
    assertf(#launches == 1 and launches[1].ret == 0 and launches[1].timeout >= 5000, "one /bin/sh -c launch that returned 0")
    setSlow(false)
    report("models-are-fully-removed-and-the-message-is-truthful")
end

local function testRuntimeIsFullyRemovedAndTheMessageIsTruthful()
    installStubs(OSNAME, "en")
    local h = newHome("runtime-large")
    fillRuntime(h, 6, 10)
    setSlow(true)
    local started = os.time()
    local ok, msg = deleteRuntime(h)
    local took = os.time() - started
    assertf(ok == true, "returns ok: " .. tostring(msg))
    local trashDirs = sh("ls -1 " .. q(h.runtimeTrash)):gsub("%s+$", "")
    assertf(trashDirs:match("^runtime%-%d%d%d%d%d%d%d%d%-%d%d%d%d%d%d$"), "STEMwerk-pattern trash dir: " .. trashDirs)
    local trash = h.runtimeTrash .. "/" .. trashDirs
    assertf(exists(trash) and count(trash) > 1 and not exists(h.base), "runtime moved away, the delete still runs")
    assertf(not finishedLine(h, "runtime"), "no 'finished' signal while it runs")
    assertf(took <= 2, "not blocked (" .. took .. " s)")
    assertf(contains(msg, "still being deleted in the background") and not claimsCompletion(msg), "truthful runtime message: " .. msg)
    assertf(waitFor(function() return finishedLine(h, "runtime") end, 40), "real end signal")
    assertf(not exists(trash) and count(h.runtimeTrash) == 1, "runtime trash completely removed")
    setSlow(false)
    report("runtime-is-fully-removed-and-the-message-is-truthful")
end

local function testTheMessagesAreTranslated()
    local expect = { nl = "achtergrond", de = "Hintergrund" }
    for lang, word in pairs(expect) do
        installStubs(OSNAME, lang)
        local h = newHome("lang-" .. lang)
        makeTree(h.base .. "/models", 2, 3)
        realExecute("mkdir -p " .. q(h.base .. "/state"))
        local ok, msg = deleteModels(h)
        assertf(ok and contains(msg, word) and not contains(msg, "still being deleted"), lang .. " message is translated: " .. tostring(msg))
        assertf(not claimsCompletion(msg), lang .. " message does not claim completion: " .. msg)
        waitFor(function() return finishedLine(h, "models") end, 20)
        installStubs(OSNAME, lang)
        local h2 = newHome("lang2-" .. lang)
        fillRuntime(h2, 2, 3)
        local ok2, msg2 = deleteRuntime(h2)
        assertf(ok2 and contains(msg2, word) and not claimsCompletion(msg2), lang .. " runtime message: " .. tostring(msg2))
        waitFor(function() return finishedLine(h2, "runtime") end, 20)
    end
    report("messages-are-translated-and-never-claim-completion")
end

local function testALaunchFailureIsReportedTruthfully()
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("rm -rf --", 1, true) then return "127\nsh: not found\n" end
    end })
    local h = newHome("launch-failed")
    makeTree(h.base .. "/models", 2, 3)
    realExecute("mkdir -p " .. q(h.base .. "/state"))
    local ok, msg = deleteModels(h)
    local trash = h.modelTrash .. "/" .. sh("ls -1 " .. q(h.modelTrash)):gsub("%s+$", "")
    assertf(ok == true and contains(msg, "Launch outcome uncertain") and contains(msg, trash), "names the leftover folder: " .. tostring(msg))
    assertf(not contains(msg, "still being deleted") and not claimsCompletion(msg), "does not claim a running or finished delete")
    assertf(exists(trash) and count(trash) > 1, "the files are still there")
    assertf(contains(readAll(h.audit), "launch outcome unknown rc=127"), "audit log tells the truth")
    assertf(not contains(readAll(h.audit), "background cleanup started"), "and never says it started")
    installStubs(OSNAME, "en", { execOverride = function(cmd)
        if cmd:find("rm -rf --", 1, true) then return "127\nsh: not found\n" end
    end })
    local h2 = newHome("launch-failed-rt")
    fillRuntime(h2, 2, 3)
    local ok2, msg2 = deleteRuntime(h2)
    assertf(ok2 == true and contains(msg2, "Launch outcome uncertain") and contains(msg2, h2.runtimeTrash), "runtime: " .. tostring(msg2))
    report("a-launch-failure-is-reported-truthfully")
end

-- ===========================================================================
-- 3) the path guard
-- ===========================================================================
local function testTheGuardRefusesEverythingItShould()
    installStubs(OSNAME, "en")
    local h = newHome("guard")
    local resource = h.home .. "/.config/REAPER"
    world.resource = resource
    realExecute("mkdir -p " .. q(h.base .. "/models") .. " " .. q(resource))
    local rt = runtimeFor(h)
    local MT, RT = h.modelTrash, h.runtimeTrash
    local STAMP = "-20261113-120000"
    local function guard(kind, source, trash, runtime) return setupDeleteGuard(kind, source, trash, runtime or rt) end
    local function expectOk(label, kind, source, trash, runtime)
        local ok, why = guard(kind, source, trash, runtime)
        assertf(ok == true, label .. ": legitimate target must pass, got " .. tostring(why))
    end
    local function expectRefused(label, reason, kind, source, trash, runtime)
        local ok, why = guard(kind, source, trash, runtime)
        assertf(ok == false and why == reason, label .. ": expected refusal '" .. reason .. "', got " .. tostring(ok) .. " / " .. tostring(why))
    end
    -- legitimate targets still pass
    expectOk("models", "models", h.base .. "/models", MT .. "/models" .. STAMP)
    expectOk("models collision suffix", "models", h.base .. "/models", MT .. "/models" .. STAMP .. "-7")
    expectOk("runtime", "runtime", h.base, RT .. "/runtime" .. STAMP)
    -- empty / malformed
    expectRefused("empty trash", "empty_path", "models", h.base .. "/models", "")
    expectRefused("empty source", "empty_path", "models", "", MT .. "/models" .. STAMP)
    expectRefused("nil trash", "empty_path", "models", h.base .. "/models", nil)
    expectRefused("bad kind", "bad_kind", "venv", h.base .. "/models", MT .. "/models" .. STAMP)
    expectRefused("newline", "control_character", "models", h.base .. "/models", MT .. "/models" .. STAMP .. "\nx")
    expectRefused("control char in the source", "control_character", "models", h.base .. "/mo\1dels", MT .. "/models" .. STAMP)
    expectRefused("both quote kinds", "unquotable_path", "models", h.base .. "/models", h.xdg .. "/it's \"q\"/state/model-trash/models" .. STAMP)
    -- foreign operating systems
    expectRefused("windows path", "foreign_os_path", "models", h.base .. "/models", "C:\\Users\\a\\STEMwerk\\state\\model-trash\\models" .. STAMP)
    if PLATFORM == "macos" then
        expectRefused("Linux path on macOS", "foreign_os_path", "runtime", h.base, "/home/alice/.local/share/.stemwerk-runtime-trash/runtime" .. STAMP)
        expectRefused("Linux source on macOS", "foreign_os_path", "runtime", "/home/alice/.local/share/STEMwerk", RT .. "/runtime" .. STAMP)
    else
        expectRefused("macOS path on Linux", "foreign_os_path", "runtime", h.base,
            "/Users/alice/Library/Application Support/.stemwerk-runtime-trash/runtime" .. STAMP)
        expectRefused("macOS source on Linux", "foreign_os_path", "runtime", "/Users/alice/Library/Application Support/STEMwerk", RT .. "/runtime" .. STAMP)
    end
    -- the dangerous ones
    expectRefused("relative", "not_absolute", "models", h.base .. "/models", "state/model-trash/models" .. STAMP)
    expectRefused("dot dot", "not_absolute", "models", h.base .. "/models", h.base .. "/state/../state/model-trash/models" .. STAMP)
    expectRefused("root", "root_path", "models", h.base .. "/models", "/")
    expectRefused("root with slashes", "root_path", "models", h.base .. "/models", "///")
    expectRefused("HOME itself", "home_path", "models", h.base .. "/models", h.home)
    expectRefused("HOME with a trailing slash", "home_path", "models", h.base .. "/models", h.home .. "/")
    expectRefused("a parent of HOME", "home_path", "models", h.base .. "/models", h.root)
    expectRefused("the REAPER resource dir", "resource_path", "models", h.base .. "/models", resource)
    expectRefused("inside the REAPER resource dir", "resource_path", "models", h.base .. "/models", resource .. "/STEMwerk/state/model-trash/models" .. STAMP)
    expectRefused("a parent of the REAPER resource dir", "resource_path", "models", h.base .. "/models", h.home .. "/.config")
    -- the runtime base the H2 guard refused is never a delete target
    local rejected = runtimeFor(h)
    rejected.rejectedOverride = { value = "/Users/alice/Library/Application Support/STEMwerk", origin = "macOS", os = "Linux" }
    expectRefused("refused runtime base", "runtime_base_rejected", "runtime", h.base, RT .. "/runtime" .. STAMP, rejected)
    -- not the STEMwerk-owned folder
    extState.runtimeBase = h.xdg .. "/OtherApp"
    realExecute("mkdir -p " .. q(h.xdg .. "/OtherApp"))
    expectRefused("owned folder is not called STEMwerk", "not_stemwerk_base", "runtime", h.xdg .. "/OtherApp", RT .. "/runtime" .. STAMP)
    extState.runtimeBase = nil
    -- the trash name must match STEMwerk's own pattern
    for _, leaf in ipairs({ "models", "models-2026", "models" .. STAMP .. "x", "models" .. STAMP .. "-", "xmodels" .. STAMP,
                            "runtime" .. STAMP, "MODELS" .. STAMP, "models-2026111-120000" }) do
        expectRefused("trash name " .. leaf, "bad_trash_name", "models", h.base .. "/models", MT .. "/" .. leaf)
    end
    expectRefused("trash name of the wrong kind", "bad_trash_name", "runtime", h.base, RT .. "/models" .. STAMP)
    -- the trash must sit in the owned parent
    expectRefused("elsewhere", "outside_owned_parent", "models", h.base .. "/models", h.root .. "/other/models" .. STAMP)
    expectRefused("sibling folder name", "outside_owned_parent", "models", h.base .. "/models", h.base .. "/state/model-trash2/models" .. STAMP)
    expectRefused("one level too deep", "outside_owned_parent", "models", h.base .. "/models", MT .. "/x/models" .. STAMP)
    expectRefused("runtime trash inside the runtime itself", "outside_owned_parent", "runtime", h.base, h.base .. "/.stemwerk-runtime-trash/runtime" .. STAMP)
    -- the source must be the thing this kind of delete is about
    expectRefused("wrong source", "source_mismatch", "models", h.base .. "/other", MT .. "/models" .. STAMP)
    expectRefused("runtime source is not the base", "source_mismatch", "runtime", h.base .. "/models", RT .. "/runtime" .. STAMP)
    -- a symlink at the top level of the source
    local decoy = sandbox("guard-decoy")
    makeTree(decoy, 2, 2)
    realExecute("/bin/rm -rf " .. q(h.base .. "/models") .. " && ln -s " .. q(decoy) .. " " .. q(h.base .. "/models"))
    expectRefused("symlinked models folder", "source_is_symlink", "models", h.base .. "/models", MT .. "/models" .. STAMP)
    realExecute("/bin/rm -f " .. q(h.base .. "/models") .. " && mkdir -p " .. q(h.base .. "/models"))
    -- ... and when the check itself cannot be decided the guard refuses
    installStubs(OSNAME, "en", { resource = resource, execOverride = function(cmd)
        if cmd:find("[ -L", 1, true) then return "127\n" end
    end })
    local ok, why = setupDeleteGuard("models", h.base .. "/models", MT .. "/models" .. STAMP, rt)
    assertf(ok == false and why == "symlink_check_failed", "an undecidable symlink check refuses: " .. tostring(why))
    report("the-guard-refuses-every-unsafe-target-and-passes-the-legitimate-ones")
end

local function testASymlinkedFolderIsRefusedBeforeAnythingMoves()
    for _, kind in ipairs({ "models", "runtime" }) do
        installStubs(OSNAME, "en")
        local h = newHome("symlink-" .. kind)
        local decoy = sandbox("decoy-" .. kind)
        makeTree(decoy, 3, 3)
        realExecute("mkdir -p " .. q(h.base .. "/state"))
        if kind == "models" then
            realExecute("ln -s " .. q(decoy) .. " " .. q(h.base .. "/models"))
        else
            realExecute("/bin/rm -rf " .. q(h.base) .. " && ln -s " .. q(decoy) .. " " .. q(h.base))
        end
        local ok, msg = deleteKind(kind, h)
        assertf(ok == false, kind .. ": refused: " .. tostring(ok) .. " / " .. tostring(msg))
        -- (the existing setup log may add a log file next to them; none of the original files may go)
        for t = 1, 3 do for i = 1, 3 do assertf(exists(decoy .. "/d" .. t .. "/f" .. i .. ".bin"), kind .. ": decoy file survives") end end
        assertf(isLink(kind == "models" and (h.base .. "/models") or h.base), kind .. ": the link itself is untouched (nothing was moved)")
        assertf(not exists(h.modelTrash) or count(h.modelTrash) <= 1, kind .. ": nothing in the trash")
        assertf(not anyRmLaunch(), kind .. ": no delete was launched")
        assertf(contains(msg, "Nothing was deleted"), kind .. ": loud refusal: " .. tostring(msg))
    end
    report("a-symlinked-folder-is-refused-before-anything-moves")
end

local function testAForeignRuntimeBaseIsNeverADeleteTarget()
    installStubs(OSNAME, "en")
    local h = newHome("foreign")
    local FOREIGN = (PLATFORM == "macos") and "/home/alice/.local/share/STEMwerk" or "/Users/alice/Library/Application Support/STEMwerk"
    extState.runtimeBase = FOREIGN
    local runtime = STEMWERK_SETUP_TEST_HOOKS.getRuntimePaths()
    assertf(runtime.rejectedOverride ~= nil and runtime.base == h.base, "H2: the foreign override is refused, the default is reported")
    fillRuntime(h, 2, 2)
    makeTree(h.base .. "/models", 1, 2)
    for _, fn in ipairs({ STEMWERK_SETUP_TEST_HOOKS.deleteRuntimeBase, STEMWERK_SETUP_TEST_HOOKS.deleteDownloadedModels }) do
        local ok, msg = fn(runtime, { skipConfirm = true, noDialogs = true })
        assertf(ok == false and contains(msg, "runtime_base_rejected"), "refused loudly: " .. tostring(msg))
    end
    assertf(untouched(h, "runtime") and untouched(h, "models") and not anyRmLaunch(), "nothing moved, nothing launched")
    -- and when the foreign value reaches the delete as the runtime base itself
    local forged = runtimeFor(h)
    forged.base = FOREIGN
    forged.runtimeState = forged.base .. "/state"
    STEMWERK_SETUP_TEST_HOOKS.deleteRuntimeBase(forged, { skipConfirm = true, noDialogs = true })
    assertf(not anyRmLaunch() and untouched(h, "runtime"), "a foreign-OS runtime base is not deleted")
    report("a-foreign-runtime-base-is-never-a-delete-target")
end

local function testWeirdPathsAreHandledOrRefusedSafely()
    -- name, XDG folder name, expected: "deleted" = fully removed, "refused" = nothing moved, nothing launched, nothing deleted
    local cases = {
        { "space", "my data", "deleted" },
        { "unicode", "Müzik ☃ 音楽", "deleted" },
        { "single quote and space", "o'brien data", "deleted" },
        { "double quote and space", 'say "hi" data', "deleted" },
        { "single quote only", "o'brien", "deleted" },
        { "double quote only", 'say"hi', "deleted" },
        { "both quote kinds", "it's \"x\" data", "refused" },
        { "newline", "line\nbreak", "refused" },
    }
    for _, c in ipairs(cases) do
        for _, kind in ipairs({ "models", "runtime" }) do
            installStubs(OSNAME, "en")
            local h = newHome("weird", c[2])
            if kind == "models" then
                makeTree(h.base .. "/models", 2, 3)
                realExecute("mkdir -p " .. q(h.base .. "/state"))
            else
                fillRuntime(h, 2, 3)
                makeTree(h.base .. "/models", 1, 1)
            end
            local ok, msg = deleteKind(kind, h)
            local label = kind .. " / " .. c[1]
            print("INFO weird path " .. label .. " -> " .. tostring(ok) .. " / " .. (tostring(msg):match("^[^\n]*")))
            if c[3] == "deleted" then
                assertf(ok == true and contains(msg, "still being deleted in the background"), label .. ": handled: " .. tostring(msg))
                local trashRoot = (kind == "models") and h.modelTrash or h.runtimeTrash
                assertf(waitFor(function() return finishedLine(h, kind) end, 20), label .. ": completed")
                assertf(count(trashRoot) == 1, label .. ": trash fully removed")
            else
                -- Mixed quotes and newlines remain outside the guarded deletion argument contract.
                assertf(contains(msg, "Nothing was deleted"), label .. ": says nothing was deleted: " .. tostring(msg))
                local intact, why = untouched(h, kind)
                assertf(intact and not anyRmLaunch(), label .. ": nothing moved, nothing launched: " .. tostring(why))
            end
        end
    end
    report("paths-with-quotes-spaces-unicode-and-newlines-are-handled-or-refused-safely")
end

-- ===========================================================================
-- 4) the launch script itself
-- ===========================================================================
local function testTheScriptChecksTheTrashAtExecutionTime()
    installStubs(OSNAME, "en")
    local h = newHome("script-guards")
    local audit = h.audit
    local function run(trash) return modelExec(setupTrashDeleteCommand(trash, audit, "models"), 10000) end
    -- a folder that is not a STEMwerk trash name is never deleted, whatever the caller asked
    local decoy = h.xdg .. "/decoy"
    makeTree(decoy, 2, 2)
    local out = run(decoy)
    assertf(out:match("^2\n") and exists(decoy .. "/d1/f1.bin"), "wrong name: refused by the script (exit 2): " .. out)
    local wrongKind = h.xdg .. "/STEMwerk/state/model-trash2/models-20261113-120000"
    makeTree(wrongKind, 1, 1)
    assertf(run(wrongKind):match("^2\n") and exists(wrongKind .. "/d1/f1.bin"), "wrong parent: refused by the script")
    -- a symlink with a perfect name is never followed or deleted
    local link = h.modelTrash .. "/models-20261113-120001"
    realExecute("mkdir -p " .. q(h.modelTrash) .. " && ln -s " .. q(decoy) .. " " .. q(link))
    out = run(link)
    assertf(out:match("^3\n") and isLink(link) and exists(decoy .. "/d1/f1.bin"), "symlink: refused by the script (exit 3): " .. out)
    -- a missing folder and a plain file are refused as well
    assertf(run(h.modelTrash .. "/models-20261113-120002"):match("^3\n"), "missing: exit 3")
    writeFile(h.modelTrash .. "/models-20261113-120003", "file")
    assertf(run(h.modelTrash .. "/models-20261113-120003"):match("^3\n") and exists(h.modelTrash .. "/models-20261113-120003"), "plain file: exit 3")
    -- the legitimate one is deleted and signalled
    local good = h.modelTrash .. "/models-20261113-120004"
    makeTree(good, 2, 2)
    assertf(run(good):match("^0\n"), "legitimate: launched")
    assertf(waitFor(function() return not exists(good) end, 10) and waitFor(function() return finishedLine(h, "models") end, 10), "legitimate: deleted and signalled")
    report("the-launch-script-rechecks-name-and-symlink-when-it-runs")
end

local function testNoCallerStringIsEverPartOfTheScript()
    installStubs(OSNAME, "en")
    local h = newHome("injection")
    local hostile = { "$(touch HIT)", "`touch HIT`", "x; touch HIT; y", "$HOME", "a&b", "a|b", "a>b", "$IFS", "back\\slash", "%s%n" }
    local scripts = {}
    for i, name in ipairs(hostile) do
        local parent = h.xdg .. "/" .. name .. "/STEMwerk/state/model-trash"
        local trash = parent .. "/models-20261113-1200" .. string.format("%02d", i)
        makeTree(trash, 1, 2)
        local cmd = setupTrashDeleteCommand(trash, h.audit, "models")
        if cmd then
            local argv = execProcessTokens(cmd)
            assertf(#argv == 7 and argv[1] == "/bin/sh" and argv[2] == "-c" and argv[4] == "sh", "wrapped in /bin/sh -c: " .. cmd)
            scripts[argv[3]] = true
            assertf(argv[5] == trash and argv[6] == h.audit and argv[7] == "models", "path, audit log and label are positional arguments")
            assertf(not argv[3]:find(name, 1, true), "the hostile text is not in the script: " .. name)
            local out = modelExec(cmd, 10000)
            assertf(out:match("^0\n"), "launched: " .. out)
            assertf(waitFor(function() return not exists(trash) end, 10), "deleted: " .. name)
        else
            assertf(name:find("'") ~= nil and name:find('"') ~= nil, "only unrepresentable paths are refused")
        end
    end
    local distinct = 0
    for _ in pairs(scripts) do distinct = distinct + 1 end
    assertf(distinct == 1, "the script text is one constant for every path (" .. distinct .. " variants)")
    assertf(not exists(h.xdg .. "/HIT") and not exists("HIT") and not exists(h.home .. "/HIT"), "no hostile command ran")
    assertf(sh("find " .. q(h.root) .. " -name HIT | head -1") == "", "no HIT file anywhere")
    report("no-caller-string-is-ever-part-of-the-script-text")
end

-- ===========================================================================
-- 5) macOS and Windows behaviour is untouched
-- ===========================================================================
-- ===========================================================================
-- 6) the Setup menu loop after Delete models (H3 v3): the window must stay open
-- ===========================================================================
-- Drives the REAL existingRuntimeSetupMenuTick with a clicking gfx stub: the tile and button positions are the
-- positions at which the production code draws their labels.
local function setupMenu() return STEMWERK_SETUP_TEST_HOOKS.getSetupMenu() end

local function menuSession(h, extraRuntime, opts)
    installStubs(OSNAME, "en", opts)
    local deferred = {}
    reaper.defer = function(fn) deferred[#deferred + 1] = fn end
    local rec = { text = {}, quits = 0 }
    gfx.w, gfx.h, gfx.texth = 1260, 900, 14
    gfx.init = function(_title, w, h) gfx.w, gfx.h = w, h end
    gfx.setfont = function(_slot, _name, size) gfx.texth = tonumber(size) or 14 end
    gfx.quit = function() rec.quits = rec.quits + 1 end
    gfx.drawstr = function(t) rec.text[tostring(t)] = { x = gfx.x, y = gfx.y } end
    local verified = nil
    verifyExistingSetup = function(runtime) verified = runtime end
    local runtime = runtimeFor(h)
    for k, v in pairs(extraRuntime or {}) do runtime[k] = v end
    startExistingRuntimeSetupMenu(runtime, "x.py")
    local session = { rec = rec, runtime = runtime }
    function session.deferred() return deferred end
    function session.verified() return verified end
    function session.tick(cap, x, y)
        gfx.mouse_cap, gfx.mouse_x, gfx.mouse_y = cap, x or 0, y or 0
        deferred = {}
        existingRuntimeSetupMenuTick()
    end
    function session.click(label)
        session.tick(0)
        local pos = rec.text[label]
        assertf(pos ~= nil, "label is drawn: " .. label)
        session.tick(1, pos.x + 2, pos.y + 2)
        session.tick(0)
    end
    function session.reschedulesTheTick()
        for _, fn in ipairs(deferred) do if fn == existingRuntimeSetupMenuTick then return true end end
        return false
    end
    return session
end

local function testTheSetupWindowStaysOpenAfterDeleteModels()
    local outcomes = { "done", "refused", "launch-failed" }
    for _, outcome in ipairs(outcomes) do
        local h = newHome("menu-" .. outcome)
        makeTree(h.base .. "/models", 2, 3)
        realExecute("mkdir -p " .. q(h.base .. "/state"))
        local extra, opts, want, boxType = nil, nil, nil, 0
        if outcome == "done" then
            want = "still being deleted in the background"
        elseif outcome == "refused" then
            extra = { rejectedOverride = { value = "/x", origin = "Windows", os = "Linux" } }
            if PLATFORM == "macos" then extra.rejectedOverride.os = "macOS" end
            want, boxType = "Nothing was deleted", 16
        else
            opts = { execOverride = function(cmd)
                if cmd:find("rm -rf --", 1, true) then return "127\nsh: not found\n" end
            end }
            want = "Launch outcome uncertain"
        end
        local session = menuSession(h, extra, opts)
        local label = outcome
        session.click(setupText("setup_choice_delete_models_label", "Delete models..."))
        assertf(setupMenu().confirmModal ~= nil and setupMenu().confirmModal.step == 1, label .. ": the first confirmation opens")
        session.click(setupText("yes", "Yes"))
        assertf(setupMenu().confirmModal ~= nil and setupMenu().confirmModal.step == 2, label .. ": the final confirmation opens")
        world.boxes = {}
        -- the click on the final "Delete" button runs the delete inside the tick
        session.tick(0)
        local pos = session.rec.text[setupText("setup_delete_button_label", "Delete")]
        assertf(pos ~= nil, label .. ": the Delete button is drawn")
        session.tick(1, pos.x + 2, pos.y + 2)
        -- 1) the menu loop continues (the tick re-schedules itself) and nothing closes the window
        assertf(session.reschedulesTheTick(), label .. ": the menu tick is re-scheduled (the window must not close by itself)")
        assertf(setupMenu() ~= nil and session.rec.quits == 0 and setupMenu().confirmModal ~= nil, label .. ": window and menu state are kept")
        -- U1b keeps the truthful result in the originating, scrollable window.
        local resultModal = setupMenu().confirmModal
        assertf(#world.boxes == 0 and contains(resultModal.body, want), label .. ": in-window result: " .. resultModal.body)
        assertf(outcome == "refused" or not claimsCompletion(resultModal.body), label .. ": dispatch is not completion")
        -- A held mouse cannot click through the result into another destructive action.
        local underlying = session.rec.text[setupText("setup_choice_delete_runtime_label", "Delete runtime...")]
        assertf(underlying ~= nil, "underlying runtime card position is known")
        session.tick(1, underlying.x + 2, underlying.y + 2)
        assertf(setupMenu().confirmModal == resultModal, label .. ": held mouse preserves result")
        session.tick(0)
        session.click(setupText("close", "Close"))
        assertf(setupMenu().confirmModal == nil, label .. ": Close returns to same menu")
        session.tick(0)
        assertf(session.reschedulesTheTick() and session.rec.quits == 0, label .. ": the loop keeps running")
        if outcome == "done" then
            assertf(waitFor(function() return finishedLine(h, "models") end, 20), label .. ": and the delete really finishes")
        end
    end
    report("the-setup-window-stays-open-and-shows-the-result-after-delete-models")
end

local function testDeleteRuntimeStillHandsOverToTheVerifyFlow()
    local h = newHome("menu-runtime")
    fillRuntime(h, 2, 3)
    local session = menuSession(h)
    session.click(setupText("setup_choice_delete_runtime_label", "Delete runtime..."))
    session.click(setupText("yes", "Yes"))
    world.boxes = {}
    session.tick(0)
    local pos = session.rec.text[setupText("setup_delete_button_label", "Delete")]
    session.tick(1, pos.x + 2, pos.y + 2)
    assertf(#world.boxes == 0 and setupMenu().confirmModal and contains(setupMenu().confirmModal.body, "still being deleted in the background"), "runtime: result in originating window")
    session.tick(0)
    session.click(setupText("close", "Close"))
    assertf(session.rec.quits == 1 and setupMenu() == nil and session.verified() ~= nil and not session.reschedulesTheTick(),
        "runtime: the intended hand-over (gfx.quit, verify flow, no more menu ticks)")
    waitFor(function() return finishedLine(h, "runtime") end, 20)
    report("delete-runtime-still-hands-over-to-the-verify-flow")
end

local function testWindowsStillRefusesBothActions()
    installStubs("Win64", "en")
    local h = newHome("windows")
    local runtime = runtimeFor(h)
    local okW, msgW = STEMWERK_SETUP_TEST_HOOKS.deleteDownloadedModels(runtime, { skipConfirm = true, noDialogs = true })
    assertf(okW == false and msgW == "Delete models is currently available only on Linux/macOS in this setup flow.", "Windows: unchanged refusal")
    local okR, msgR = STEMWERK_SETUP_TEST_HOOKS.deleteRuntimeBase(runtime, { skipConfirm = true, noDialogs = true })
    assertf(okR == false and msgR == "Delete runtime is currently available only on Linux/macOS in this setup flow.", "Windows: unchanged refusal")
    assertf(not anyRmLaunch() and #launchedShell() == 0, "Windows: nothing launched")
    report("windows-still-refuses-both-actions")
end

-- every scenario once as Linux and once as macOS (the platform-faithful model)
for _, platform in ipairs({ "Other", "OSX64" }) do
    OSNAME = platform
    PLATFORM = (platform == "OSX64") and "macos" or "linux"
    testTheExecProcessModelIsFaithful()
    testTheOldShapeNeverDeletesAnything()
    testModelsAreFullyRemovedAndTheMessageIsTruthful()
    testRuntimeIsFullyRemovedAndTheMessageIsTruthful()
    testTheMessagesAreTranslated()
    testALaunchFailureIsReportedTruthfully()
    testTheGuardRefusesEverythingItShould()
    testASymlinkedFolderIsRefusedBeforeAnythingMoves()
    testAForeignRuntimeBaseIsNeverADeleteTarget()
    if platform == "Other" then testWeirdPathsAreHandledOrRefusedSafely() end   -- the macOS folder is fixed (Application Support, with a space)
    testTheScriptChecksTheTrashAtExecutionTime()
    testNoCallerStringIsEverPartOfTheScript()
    testTheSetupWindowStaysOpenAfterDeleteModels()
    testDeleteRuntimeStillHandsOverToTheVerifyFlow()
end
OSNAME, PLATFORM = "Other", "linux"
testWindowsStillRefusesBothActions()
setSlow(false)
print("ALL PASS run_delete_launch_h3_headless")
