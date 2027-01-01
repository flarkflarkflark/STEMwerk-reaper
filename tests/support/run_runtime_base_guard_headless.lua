-- Issue #137 regression harness: a saved REAPER ExtState `runtimeBase` that
-- belongs to another operating system must be refused clearly and early, never
-- re-saved, never silently replaced, while every valid location keeps working.
--
-- Runs the REAL, unmodified scripts (no re-implementation):
--   * STEMwerk_Setup_Internal.lua is dofile()d WITHOUT the headless seam, so its
--     real startup flow (resolver -> refusal dialog -> consent -> persist) runs
--     against a mock `reaper`; the Windows resolver case uses the pre-existing
--     seam plus the getRuntimePaths test hook.
--   * STEMwerk_Runtime_Setup.lua's classifier is checked against the Setup
--     classifier on one shared case table (the two copies must never drift).
--
-- Usage: lua tests/support/run_runtime_base_guard_headless.lua [setup-script]
-- (the optional argument lets a reviewer replay the same cases on another
-- revision of the script, e.g. the pre-patch baseline).

local function scriptDir()
    local source = (debug.getinfo(1, "S") or {}).source or ""
    local path = source:match("^@(.*)$") or source
    return path:match("^(.*)[/\\][^/\\]+$") or "."
end

local REPO_ROOT = scriptDir() .. "/../.."
local TARGET = arg and arg[1] or (REPO_ROOT .. "/scripts/reaper/_internal/STEMwerk_Setup_Internal.lua")
local RUNTIME_TARGET = REPO_ROOT .. "/scripts/reaper/_internal/STEMwerk_Runtime_Setup.lua"

local function assertf(condition, message)
    if not condition then error(message, 2) end
end

local function mkTempDir(tag)
    local base = os.getenv("TMPDIR") or "/tmp"
    local dir = base .. "/stemwerk-h2-guard-" .. tag .. "-" .. tostring(os.time()) .. tostring(math.random(1, 999999))
    os.execute("mkdir -p '" .. dir .. "'")
    return dir
end

local function exists(path)
    local f = io.open(path, "r")
    if f then f:close() return true end
    -- directories: opening a directory for reading succeeds on Linux; fall back to a test(1) probe
    return os.execute("test -e '" .. path:gsub("'", "'\\''") .. "'") == true
        or os.execute("test -e '" .. path:gsub("'", "'\\''") .. "'") == 0
end

-- ---------------------------------------------------------------------------
-- 1. Shared classifier matrix (Setup copy == Runtime copy == expectation)
-- ---------------------------------------------------------------------------
-- { os, path, expected foreign origin or false }
local MATRIX = {
    -- macOS-origin value that travelled to Linux / Windows (the #137 shape)
    { "Linux", "/Users/alice/Library/Application Support/STEMwerk", "macOS" },
    { "Linux", "/Users/alice/Library/Application Support/STEMwerk/", "macOS" },
    { "Linux", "/Users/alice/Library/Application Support", "macOS" },
    { "Linux", "/Users/Müller Jörg/Library/Application Support/STEMwerk", "macOS" },
    { "Windows", "/Users/alice/Library/Application Support/STEMwerk", "macOS" },
    -- Windows-origin value that travelled to Linux / macOS
    { "Linux", "C:\\Users\\alice\\AppData\\Local\\STEMwerk", "Windows" },
    { "Linux", "C:/STEMwerk", "Windows" },
    { "macOS", "D:\\Müzik\\STEMwerk", "Windows" },
    { "Linux", "\\\\nas\\share\\STEMwerk", "Windows" },
    -- Linux-origin value that travelled to macOS / Windows
    { "macOS", "/home/alice/.local/share/STEMwerk", "Linux" },
    { "Windows", "/home/alice/.local/share/STEMwerk", "Linux" },
    -- valid and merely ambiguous locations are honored
    { "Linux", "/home/alice/.local/share/STEMwerk", false },
    { "Linux", "/mnt/Audio Wërk/STEMwerk runtime", false },
    { "Linux", "/home/alice/Library/Application Support/STEMwerk", false },
    { "Linux", "/opt/Application Support/stemwerk", false },
    { "Linux", "/Users/alice/stemwerk", false },
    { "Linux", "/Users/alice/Library/Caches/STEMwerk", false },
    { "Linux", "/data/Users/alice/Library/Application Support/STEMwerk", false },
    { "Linux", "relative/Application Support/STEMwerk", false },
    { "macOS", "/Users/alice/Library/Application Support/STEMwerk", false },
    { "macOS", "/Users/alice/Library/Application Support", false },
    { "macOS", "/Users/Müller Jörg/Music/STEM werk", false },
    { "macOS", "/Volumes/Audio/STEMwerk", false },
    { "Windows", "C:\\STEMwerk-runtime", false },
    { "Windows", "D:\\Müzik\\STEMwerk runtime", false },
    { "Windows", "\\\\nas\\share\\STEMwerk", false },
    { "Windows", "C:/Users/alice/STEMwerk", false },
    -- an unidentified host OS has no basis for a verdict
    { "FreeBSD", "/Users/alice/Library/Application Support/STEMwerk", false },
    { "Linux", "", false },
}

local function loadSetup(reportedOS, seam, env, hooks)
    STEMWERK_SETUP_HEADLESS_TEST = seam and true or nil
    STEMWERK_SETUP_TEST_HOOKS = hooks
    MAC_ARCH = "arm64"
    local realGetenv = os.getenv
    local envTable = env or {}
    os.getenv = function(key)
        local v = envTable[key]
        if v == nil then return realGetenv(key) end
        if v == false then return nil end
        return v
    end
    local calls = { boxes = {}, set = {}, del = {} }
    local store = {}
    if envTable.__ext ~= nil then store.runtimeBase = envTable.__ext end
    local answers = envTable.__answers or {}
    reaper = {
        GetOS = function() return reportedOS end,
        GetExtState = function(_, key) return store[key] or "" end,
        SetExtState = function(_, key, value) calls.set[#calls.set + 1] = { key = key, value = value, boxes = #calls.boxes }; store[key] = value end,
        HasExtState = function(_, key) return store[key] ~= nil end,
        DeleteExtState = function(_, key) calls.del[#calls.del + 1] = key; if not envTable.__noclear then store[key] = nil end end,
        ShowMessageBox = function(text, title, kind)
            -- Unrelated install-location notice (the harness runs from a repo checkout, not REAPER's Scripts folder).
            if kind == 0 and tostring(text):find("canonical REAPER Scripts path", 1, true) then return 1 end
            calls.boxes[#calls.boxes + 1] = { text = text, title = title, kind = kind }
            return answers[#calls.boxes] or 7
        end,
        ShowConsoleMsg = function() end,
        defer = function() end,
        GetResourcePath = function() return "/tmp" end,
        get_action_context = function() return "", "" end,
    }
    gfx = { init = function() end, mouse_wheel = 0, mouse_cap = 0, w = 1000, h = 700 }
    local ok, err = pcall(dofile, TARGET)
    os.getenv = realGetenv
    return ok, err, calls, store
end

do
    local runtime = dofile(RUNTIME_TARGET)
    local setupLoaded = loadSetup("Linux", true, {}, {})
    assertf(setupLoaded, "Setup script failed to load under the headless seam")
    assertf(type(setupForeignRuntimeBaseOrigin) == "function", "Setup classifier missing")
    assertf(type(runtime.foreignRuntimeBaseOrigin) == "function", "Runtime classifier missing")
    for _, row in ipairs(MATRIX) do
        local osName, path, expected = row[1], row[2], row[3]
        local fromSetup = setupForeignRuntimeBaseOrigin(osName, path) or false
        local fromRuntime = runtime.foreignRuntimeBaseOrigin(osName, path) or false
        local label = osName .. " " .. string.format("%q", path)
        assertf(fromSetup == expected, "Setup classifier: " .. label .. " expected " .. tostring(expected) .. " got " .. tostring(fromSetup))
        assertf(fromRuntime == expected, "Runtime classifier: " .. label .. " expected " .. tostring(expected) .. " got " .. tostring(fromRuntime))
    end
    print("PASS classifier-matrix-setup-and-runtime-agree (" .. #MATRIX .. " cases)")
end

-- ---------------------------------------------------------------------------
-- 2. Real Setup startup flow
-- ---------------------------------------------------------------------------
local function runEntry(c)
    local home = mkTempDir("home")
    local env = {
        HOME = home,
        XDG_DATA_HOME = c.xdg or false,
        LOCALAPPDATA = false,
        __ext = c.ext,
        __answers = c.answers,
        __noclear = c.noclear,
    }
    if type(c.xdg) == "function" then env.XDG_DATA_HOME = c.xdg(home) end
    local ext = c.ext
    if type(ext) == "function" then env.__ext = ext(home) end
    local ok, err, calls, store = loadSetup(c.os or "Other", false, env, nil)
    assertf(ok, (c.name or "?") .. ": Setup startup raised: " .. tostring(err))
    return { home = home, calls = calls, store = store, env = env }
end

local function runtimeBaseWrites(calls)
    local out = {}
    for _, call in ipairs(calls.set) do
        if call.key == "runtimeBase" then out[#out + 1] = call.value end
    end
    return out
end

local function writesAfterDialog(calls)
    local out = {}
    for _, call in ipairs(calls.set) do
        if call.boxes >= 1 then out[#out + 1] = call end
    end
    return out
end

local function cleanup(res)
    os.execute("rm -rf '" .. res.home .. "'")
    if res.env.XDG_DATA_HOME and tostring(res.env.XDG_DATA_HOME):find(res.home, 1, true) == nil
        and tostring(res.env.XDG_DATA_HOME):find("stemwerk%-h2%-guard") then
        os.execute("rm -rf '" .. res.env.XDG_DATA_HOME .. "'")
    end
end

local REFUSED = {
    {
        name = "linux-with-macos-origin-extstate",
        os = "Other",
        ext = "/Users/alice/Library/Application Support/STEMwerk",
        expectOrigin = "macOS", expectHost = "Linux",
    },
    {
        name = "linux-with-windows-origin-extstate",
        os = "Other",
        ext = "C:\\Users\\alice\\AppData\\Local\\STEMwerk",
        expectOrigin = "Windows", expectHost = "Linux",
    },
    {
        name = "macos-with-linux-origin-extstate",
        os = "OSX64",
        ext = "/home/bob/.local/share/STEMwerk",
        expectOrigin = "Linux", expectHost = "macOS",
    },
}

for _, case in ipairs(REFUSED) do
    for _, answer in ipairs({ 7, 0, 2 }) do
        case.answers = { answer }
        local res = runEntry(case)
        local c = res.calls
        local label = case.name .. " (answer " .. answer .. ")"
        assertf(#c.boxes == 1, label .. ": exactly one dialog expected (no first-run prompt, nothing else), got " .. #c.boxes)
        assertf(c.boxes[1].kind == 4, label .. ": the refusal must be a Yes/No consent question")
        local text = c.boxes[1].text
        assertf(text:find(case.ext, 1, true), label .. ": the dialog must name the saved value")
        assertf(text:find(case.expectOrigin .. " location", 1, true), label .. ": the dialog must name the origin OS")
        assertf(text:find("used on " .. case.expectHost .. ":", 1, true), label .. ": the dialog must name this OS")
        assertf(text:find(res.home, 1, true), label .. ": the dialog must name the default that Yes would use")
        assertf(#runtimeBaseWrites(c) == 0, label .. ": the refused value (or any other) must not be saved as runtimeBase")
        assertf(#writesAfterDialog(c) == 0, label .. ": nothing may be saved once the refusal question is up (saw " .. #writesAfterDialog(c) .. " SetExtState calls)")
        assertf(#c.del == 0, label .. ": a declined/closed refusal must not clear anything")
        assertf(res.store.runtimeBase == case.ext, label .. ": the saved override must be untouched")
        assertf(not exists(res.home .. "/.local/share/STEMwerk") and not exists(res.home .. "/Library/Application Support/STEMwerk"),
            label .. ": no runtime directory may be created before consent")
        cleanup(res)
    end
    print("PASS " .. case.name .. "-is-refused-and-left-untouched-unless-confirmed")
end

do
    -- Explicit consent: Yes clears the saved value (and only then continues with the default).
    local res = runEntry({
        name = "consent", os = "Other",
        ext = "/Users/alice/Library/Application Support/STEMwerk",
        answers = { 6, 7 },
    })
    local c = res.calls
    assertf(#c.del == 1 and c.del[1] == "runtimeBase", "Yes must clear exactly the runtimeBase key")
    assertf(#c.boxes == 2, "after the consent, Setup continues with its normal first-run dialog")
    local expectedBase = res.home .. "/.local/share/STEMwerk"
    assertf(c.boxes[2].text:find(expectedBase, 1, true), "after the consent the default Linux location is used")
    local writes = runtimeBaseWrites(c)
    assertf(#writes == 1 and writes[1] == expectedBase, "only the confirmed default may be saved, never the refused value")
    for _, w in ipairs(writes) do assertf(not w:find("Application Support", 1, true), "refused value re-saved") end
    cleanup(res)
    print("PASS yes-clears-the-saved-value-and-continues-with-the-default-only-after-consent")
end

do
    -- Consent given, but the host fails to clear the key: the refused value must still never be saved.
    local res = runEntry({
        name = "noclear", os = "Other",
        ext = "/Users/alice/Library/Application Support/STEMwerk",
        answers = { 6, 6 }, noclear = true,
    })
    local c = res.calls
    assertf(#c.del == 1, "the clear was attempted exactly once")
    assertf(#runtimeBaseWrites(c) == 0, "runtimeBase must not be saved when the saved value is still there after the consent")
    assertf(#c.boxes == 1, "Setup stops when the refused value is still saved after the consent")
    assertf(res.store.runtimeBase == "/Users/alice/Library/Application Support/STEMwerk", "the saved value is untouched")
    cleanup(res)
    print("PASS consent-with-a-failed-clear-saves-nothing-and-stops")
end

do
    -- If the key cannot be cleared the refused value must still never be saved.
    local res
    local ok, err = pcall(function()
        -- DeleteExtState missing in the host: consent is given but nothing can be cleared.
        local home = mkTempDir("nodel")
        local env = { HOME = home, XDG_DATA_HOME = false, LOCALAPPDATA = false,
            __ext = "/Users/alice/Library/Application Support/STEMwerk", __answers = { 6 } }
        local realGetenv = os.getenv
        os.getenv = function(key) local v = env[key]; if v == nil then return realGetenv(key) end; if v == false then return nil end; return v end
        local sets, boxes = 0, 0
        reaper = {
            GetOS = function() return "Other" end,
            GetExtState = function(_, key) return key == "runtimeBase" and env.__ext or "" end,
            SetExtState = function(_, key) if key == "runtimeBase" then sets = sets + 1 end end,
            ShowMessageBox = function(text, _, kind)
                if kind == 0 and tostring(text):find("canonical REAPER Scripts path", 1, true) then return 1 end
                boxes = boxes + 1
                return 6
            end,
            ShowConsoleMsg = function() end, defer = function() end,
            GetResourcePath = function() return "/tmp" end, get_action_context = function() return "", "" end,
        }
        STEMWERK_SETUP_HEADLESS_TEST = nil
        local loaded, lerr = pcall(dofile, TARGET)
        os.getenv = realGetenv
        res = { home = home, env = env }
        assertf(loaded, tostring(lerr))
        assertf(sets == 0, "runtimeBase must not be saved when the refused value cannot be cleared")
        assertf(boxes == 1, "Setup stops after the consent when it cannot clear the value")
    end)
    if res then cleanup(res) end
    assertf(ok, tostring(err))
    print("PASS refused-value-is-never-saved-even-when-clearing-is-impossible")
end

local function expectAccepted(case, expectedBase, opts)
    opts = opts or {}
    local res = runEntry(case)
    local c = res.calls
    local base = type(expectedBase) == "function" and expectedBase(res.home) or expectedBase
    assertf(#c.boxes == 1, case.name .. ": one ordinary first-run dialog expected, got " .. #c.boxes)
    assertf(c.boxes[1].kind == 4, case.name .. ": the ordinary first-run question expected")
    assertf(c.boxes[1].text:find("STEMwerk will prepare a runtime in:\n  " .. base, 1, true),
        case.name .. ": the runtime location shown must be " .. base .. ", got:\n" .. c.boxes[1].text)
    assertf(#c.del == 0, case.name .. ": a valid location must never be cleared")
    local writes = runtimeBaseWrites(c)
    if opts.persists == false then
        assertf(#writes == 0, case.name .. ": this platform does not persist the runtime base at startup")
    else
        assertf(#writes == 1 and writes[1] == base, case.name .. ": the unchanged startup persistence is expected (" .. tostring(writes[1]) .. ")")
    end
    if opts.exists then assertf(exists(opts.exists(res.home)), case.name .. ": expected directory missing") end
    cleanup(res)
    print("PASS " .. case.name)
end

expectAccepted({ name = "linux-default-xdg-unset-unchanged", os = "Other" },
    function(home) return home .. "/.local/share/STEMwerk" end,
    { exists = function(home) return home .. "/.local/share/STEMwerk" end })

expectAccepted({ name = "linux-normal-xdg-data-home-unchanged", os = "Other",
        xdg = function(home) return home .. "/xdg-data" end },
    function(home) return home .. "/xdg-data/STEMwerk" end,
    { exists = function(home) return home .. "/xdg-data/STEMwerk" end })

expectAccepted({ name = "linux-xdg-data-home-with-spaces-and-unicode-unchanged", os = "Other",
        xdg = function(home) return home .. "/Müzik Wërk/data" end },
    function(home) return home .. "/Müzik Wërk/data/STEMwerk" end,
    { exists = function(home) return home .. "/Müzik Wërk/data/STEMwerk" end })

expectAccepted({ name = "linux-xdg-data-home-ending-in-library-application-support-is-not-refused", os = "Other",
        xdg = function(home) return home .. "/Library/Application Support" end },
    function(home) return home .. "/Library/Application Support/STEMwerk" end,
    { exists = function(home) return home .. "/Library/Application Support/STEMwerk" end })

expectAccepted({ name = "linux-valid-custom-override-with-spaces-and-unicode", os = "Other",
        ext = "/mnt/Audio Wërk/STEM werk ünïcode runtime" },
    "/mnt/Audio Wërk/STEM werk ünïcode runtime")

expectAccepted({ name = "linux-ambiguous-library-application-support-override-is-honored", os = "Other",
        ext = function(home) return home .. "/Library/Application Support/STEMwerk" end },
    function(home) return home .. "/Library/Application Support/STEMwerk" end)

expectAccepted({ name = "macos-default-application-support-unchanged", os = "OSX64" },
    function(home) return home .. "/Library/Application Support/STEMwerk" end,
    { persists = false, exists = function(home) return home .. "/Library/Application Support/STEMwerk" end })

expectAccepted({ name = "macos-valid-application-support-override-is-honored", os = "OSX64",
        ext = "/Users/alice/Library/Application Support/STEMwerk" },
    "/Users/alice/Library/Application Support/STEMwerk", { persists = false })

expectAccepted({ name = "macos-valid-custom-override-with-spaces-and-unicode", os = "OSX64",
        ext = "/Volumes/Müzik Schijf/STEM werk" },
    "/Volumes/Müzik Schijf/STEM werk", { persists = false })

-- ---------------------------------------------------------------------------
-- 3. Windows resolver (the Windows startup menu is out of scope; resolver only)
-- ---------------------------------------------------------------------------
local function windowsPaths(ext)
    local hooks = {}
    local ok, err = loadSetup("Win64", true, { __ext = ext, LOCALAPPDATA = false }, hooks)
    assertf(ok, "Windows load failed: " .. tostring(err))
    assertf(type(hooks.getRuntimePaths) == "function", "getRuntimePaths test hook missing")
    return hooks.getRuntimePaths()
end

do
    local paths = windowsPaths("D:\\Müzik\\STEMwerk runtime")
    assertf(paths.base == "D:\\Müzik\\STEMwerk runtime", "Windows custom base must be honored, got " .. tostring(paths.base))
    assertf(paths.rejectedOverride == nil, "a valid Windows custom base must not be refused")
    local unc = windowsPaths("\\\\nas\\share\\STEMwerk")
    assertf(unc.rejectedOverride == nil and unc.base == "\\\\nas\\share\\STEMwerk", "Windows UNC base must be honored")
    print("PASS windows-valid-custom-runtime-base-is-honored")
    local refused = windowsPaths("/Users/alice/Library/Application Support/STEMwerk")
    assertf(refused.rejectedOverride and refused.rejectedOverride.origin == "macOS", "Windows must refuse a macOS-origin value")
    print("PASS windows-refuses-a-macos-origin-value")
end

print("ALL PASS run_runtime_base_guard_headless")
