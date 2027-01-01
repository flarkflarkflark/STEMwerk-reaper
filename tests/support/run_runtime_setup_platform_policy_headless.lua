local TARGET = "scripts/reaper/_internal/STEMwerk_Runtime_Setup.lua"

local function assertf(condition, message)
    if not condition then error(message, 2) end
end

local function contains(messages, needle)
    needle = needle:lower()
    for _, message in ipairs(messages) do
        if message:lower():find(needle, 1, true) then return true end
    end
    return false
end

local function loadRuntime(osName, filesExist, omitRuntimeOverride)
    local module = dofile(TARGET)
    local state = { state = "unknown", prompted = false }
    local evidence = { messages = {}, mutations = 0, execs = 0, state = state }
    module.configure({
        OS = osName,
        PATH_SEP = osName == "Windows" and "\\" or "/",
        script_path = "",
        getDepState = function() return state end,
        setDepState = function() evidence.mutations = evidence.mutations + 1 end,
        setBootstrapActive = function() evidence.mutations = evidence.mutations + 1 end,
        setPythonPath = function() evidence.mutations = evidence.mutations + 1 end,
        setSeparatorScript = function() evidence.mutations = evidence.mutations + 1 end,
        setExtStateValue = function() evidence.mutations = evidence.mutations + 1 end,
        persistPythonPathFallback = function() evidence.mutations = evidence.mutations + 1 end,
        getExtStateValue = function(key)
            if key == "runtimeBase" and not omitRuntimeOverride then
                return osName == "Windows" and "C:\\STEMwerk-runtime" or "/virtual/stemwerk-runtime"
            end
            return ""
        end,
        isAbsolutePath = function(path)
            return tostring(path):match("^/") ~= nil or tostring(path):match("^%a:[/\\]") ~= nil
        end,
        fileExists = function(path)
            if type(filesExist) == "function" then return filesExist(path) end
            return filesExist == true
        end,
        canRunPython = function() return filesExist == true end,
        canRunFfmpeg = function() return filesExist == true end,
        execProcess = function()
            evidence.execs = evidence.execs + 1
            return 1, ""
        end,
        quoteArg = function(value) return '"' .. tostring(value) .. '"' end,
        showMessageBox = function(a, b)
            evidence.messages[#evidence.messages + 1] = tostring(a or "") .. "\n" .. tostring(b or "")
            return 6
        end,
        logExecResult = function() end,
    })
    local ensureWritableDir = module.ensureWritableDir
    module.ensureWritableDir = function(path)
        evidence.mutations = evidence.mutations + 1
        return ensureWritableDir(path)
    end
    return module, evidence
end

local function assertWindowsBlocked(name, configureCase, filesExist, omitRuntimeOverride)
    local module, evidence = loadRuntime("Windows", filesExist == true, omitRuntimeOverride)
    if configureCase then configureCase(module, evidence) end
    local runSetupCalls = 0
    module.runSetup = function()
        runSetupCalls = runSetupCalls + 1
        return true
    end
    local ok = module.ensureDependenciesInteractive()
    assertf(ok == false, name .. ": dependency gate must remain closed")
    assertf(runSetupCalls == 0, name .. ": M.runSetup callcount must be exactly zero")
    assertf(evidence.mutations == 0, name .. ": Windows diagnosis must not mutate filesystem/bootstrap/runtime state")
    assertf(contains(evidence.messages, "stemwerk installer"), name .. ": external-installer guidance missing")
    for _, forbidden in ipairs({ "setup/repair", "run repair", "rebuild", "stemwerk-setup.lua" }) do
        assertf(not contains(evidence.messages, forbidden), name .. ": stale in-REAPER recovery copy: " .. forbidden)
    end
    print("PASS " .. name)
end

assertWindowsBlocked("windows-dependency-failure")
assertWindowsBlocked("windows-python-missing")
assertWindowsBlocked("windows-bootstrap-failure", function(_, evidence)
    evidence.state.state = "failed"
    evidence.state.detail = "bootstrap_guard:previous_bootstrap_failed"
end)

assertWindowsBlocked("windows-torch-torchaudio-onnx-failure", function(module)
    module.isPythonAvailable = function() return true end
    module.canImportAudioSeparator = function() return true end
    module.verifyRuntimeAfterBootstrap = function()
        return false, { "torch_too_new_for_demucs", "torchaudio_missing_for_demucs", "audio_separator_missing" }
    end
end, true)

assertWindowsBlocked("windows-interactive-confirmation-never-starts-setup")
assertWindowsBlocked("windows-diagnosis-without-runtime-root-stays-read-only", nil, false, true)

do
    local module, evidence = loadRuntime("Windows", true)
    local originalRunSetup = module.runSetup
    local ok = originalRunSetup()
    assertf(ok == false, "direct Windows M.runSetup must fail closed")
    assertf(evidence.mutations == 0, "direct Windows M.runSetup must not mutate state")
    assertf(contains(evidence.messages, "stemwerk installer"), "direct Windows M.runSetup needs installer guidance")
    print("PASS windows-direct-runsetup-fails-closed")
end

do
    local module, evidence = loadRuntime("Windows", false, true)
    module.resolveRuntimePythonPath()
    assertf(evidence.mutations == 0, "Windows runtime resolution without a configured root must stay read-only")
    print("PASS windows-runtime-resolution-without-root-stays-read-only")
end

for _, osName in ipairs({ "Linux", "macOS" }) do
    local module = loadRuntime(osName, false)
    local runSetupCalls = 0
    module.verifyRuntimeAfterBootstrap = function() return false, { "python_unavailable" } end
    module.runSetup = function()
        runSetupCalls = runSetupCalls + 1
        return false
    end
    module.ensureDependenciesInteractive()
    assertf(runSetupCalls == 1, osName .. " must preserve the existing confirmed in-REAPER setup route")
    print("PASS " .. osName:lower() .. "-interactive-setup-route-preserved")
end

do
    local module, evidence = loadRuntime(nil, false)
    local ok = module.runSetup()
    assertf(ok == false and evidence.mutations == 0, "unknown OS must fail closed without adopting another platform contract")
    print("PASS unknown-platform-does-not-default-to-windows-or-unix-setup")
end

-- Issue #137: a saved runtimeBase that belongs to another OS is refused (never used, never
-- re-saved, never silently replaced); valid and merely ambiguous locations are honored.
local function loadWithOverride(osName, override, extra)
    extra = extra or {}
    local module = dofile(TARGET)
    local state = { state = "unknown", prompted = false }
    local ev = { messages = {}, sets = {}, mkdirs = 0, runSetup = 0, state = state, logs = {} }
    local homeDir = extra.home or "/virtual/home/alice"
    module.configure({
        OS = osName,
        PATH_SEP = osName == "Windows" and "\\" or "/",
        script_path = "",
        getHome = function() return homeDir end,
        getDepState = function() return state end,
        setDepState = function(newState, detail) state.state = newState; state.detail = detail end,
        setBootstrapActive = function() end,
        setPythonPath = function() end,
        setSeparatorScript = function() end,
        setExtStateValue = function(key, value) ev.sets[#ev.sets + 1] = { key = key, value = value } end,
        persistPythonPathFallback = function() end,
        getExtStateValue = function(key) if key == "runtimeBase" then return override end return "" end,
        isAbsolutePath = function(path)
            return tostring(path):match("^/") ~= nil or tostring(path):match("^%a:[/\\]") ~= nil
        end,
        fileExists = function() return false end,
        canRunPython = function() return false end,
        canRunFfmpeg = function() return false end,
        execProcess = function() return 1, "" end,
        quoteArg = function(value) return '"' .. tostring(value) .. '"' end,
        showMessageBox = function(a, b, kind)
            ev.messages[#ev.messages + 1] = { text = tostring(b or ""), title = tostring(a or ""), kind = kind }
            return 7
        end,
        logExecResult = function(cmd) ev.logs[#ev.logs + 1] = tostring(cmd) end,
        debugLog = function(msg) ev.logs[#ev.logs + 1] = tostring(msg) end,
        T = extra.T,
    })
    local ensureWritableDir = module.ensureWritableDir
    module.ensureWritableDir = function(path)
        ev.mkdirs = ev.mkdirs + 1
        return ensureWritableDir(path)
    end
    local runSetup = module.runSetup
    module.runSetup = function() ev.runSetup = ev.runSetup + 1; return runSetup() end
    return module, ev
end

for _, case in ipairs({
    { "Linux", "/Users/alice/Library/Application Support/STEMwerk", "macOS", "/virtual/home/alice/.local/share/STEMwerk" },
    { "Linux", "C:\\Users\\alice\\AppData\\Local\\STEMwerk", "Windows", "/virtual/home/alice/.local/share/STEMwerk" },
    { "macOS", "/home/bob/.local/share/STEMwerk", "Linux", "/virtual/home/alice/Library/Application Support/STEMwerk" },
}) do
    local osName, override, origin, expectedDefault = case[1], case[2], case[3], case[4]
    for _, readOnly in ipairs({ false, true }) do
        local module, ev = loadWithOverride(osName, override)
        local paths = module.getRuntimePaths(readOnly)
        assertf(paths.rejectedOverride and paths.rejectedOverride.value == override and paths.rejectedOverride.origin == origin,
            osName .. ": the foreign saved value must be reported as refused (" .. origin .. ")")
        assertf(paths.base == expectedDefault, osName .. ": a refused value must never be used, got " .. tostring(paths.base))
        assertf(#ev.sets == 0, osName .. ": a refused value must never be re-saved or replaced (readOnly=" .. tostring(readOnly) .. ")")
        assertf(ev.mkdirs == 0, osName .. ": a refused value must not create any directory (readOnly=" .. tostring(readOnly) .. ")")
    end
    -- the interactive gate says so once, names the value, and never offers to create a runtime for it
    local module, ev = loadWithOverride(osName, override)
    module.verifyRuntimeAfterBootstrap = function() return false, { "python_unavailable" } end
    local ok = module.ensureDependenciesInteractive()
    assertf(ok == false, osName .. ": dependency gate must stay closed for a refused location")
    assertf(#ev.messages == 1, osName .. ": exactly one diagnostic expected, got " .. #ev.messages)
    assertf(ev.messages[1].kind == 0, osName .. ": the diagnostic is informational, not a setup offer")
    assertf(ev.messages[1].text:find(override, 1, true) and ev.messages[1].text:find(origin .. " location", 1, true)
        and ev.messages[1].text:find("STEMwerk-SETUP.lua", 1, true), osName .. ": diagnostic must name the value, its origin and the way forward:\n" .. ev.messages[1].text)
    assertf(ev.runSetup == 0, osName .. ": no setup may be started for a refused location")
    assertf(#ev.sets == 0 and ev.mkdirs == 0, osName .. ": the refusal path must not touch the saved value or the filesystem")
    assertf(module.ensureDependenciesInteractive() == false and #ev.messages == 1, osName .. ": the diagnostic must not repeat")
    print("PASS runtime-" .. osName:lower() .. "-refuses-" .. origin:lower() .. "-origin-runtime-base")
end

do
    -- translated diagnostic comes from the shared i18n keys; the English fallback stays usable
    local translated = {
        rtbase_foreign_body = "NL <os> <path> <origin>",
        rtbase_runtime_hint = "HINT",
    }
    local module, ev = loadWithOverride("Linux", "/Users/alice/Library/Application Support/STEMwerk",
        { T = function(key) return translated[key] or key end })
    module.verifyRuntimeAfterBootstrap = function() return false, { "python_unavailable" } end
    module.ensureDependenciesInteractive()
    assertf(ev.messages[1].text == "NL Linux /Users/alice/Library/Application Support/STEMwerk macOS\n\nHINT",
        "diagnostic must use the translator when it has the key: " .. tostring(ev.messages[1].text))
    print("PASS runtime-diagnostic-uses-translations")
end

for _, case in ipairs({
    { "Linux", "/virtual/stemwerk-runtime" },
    { "Linux", "/home/alice/.local/share/STEMwerk" },
    { "Linux", "/mnt/Audio Wërk/STEM werk ünïcode" },
    { "Linux", "/home/alice/Library/Application Support/STEMwerk" },
    { "Linux", "/opt/Application Support/stemwerk" },
    { "macOS", "/Users/alice/Library/Application Support/STEMwerk" },
    { "macOS", "/Volumes/Müzik Schijf/STEM werk" },
    { "Windows", "C:\\STEMwerk-runtime" },
    { "Windows", "D:\\Müzik\\STEMwerk runtime" },
}) do
    local module, ev = loadWithOverride(case[1], case[2])
    local paths = module.getRuntimePaths()
    assertf(paths.base == case[2] and paths.rejectedOverride == nil, case[1] .. ": valid override must be honored unchanged: " .. case[2])
    assertf(#ev.sets == 0 and ev.mkdirs == 0, case[1] .. ": honoring a valid override stays side-effect free")
end
print("PASS runtime-valid-and-ambiguous-overrides-are-honored-unchanged")

do
    -- No override: unchanged default resolution, including XDG_DATA_HOME, persisting the usable default once.
    local realGetenv = os.getenv
    local tmp = (os.getenv("TMPDIR") or "/tmp") .. "/stemwerk-h2-runtime-" .. tostring(os.time()) .. tostring(math.random(1, 999999))
    os.getenv = function(key) if key == "XDG_DATA_HOME" then return tmp .. "/xdg Wërk" end return realGetenv(key) end
    local module, ev = loadWithOverride("Linux", "")
    local paths = module.getRuntimePaths()
    os.getenv = realGetenv
    assertf(paths.base == tmp .. "/xdg Wërk/STEMwerk" and paths.rejectedOverride == nil, "XDG_DATA_HOME default must be used: " .. tostring(paths.base))
    assertf(#ev.sets == 1 and ev.sets[1].key == "runtimeBase" and ev.sets[1].value == paths.base, "the usable default is persisted exactly as before")
    os.execute("rm -rf '" .. tmp .. "'")
    print("PASS runtime-default-resolution-with-xdg-data-home-unchanged")
end

print("ALL PASS runtime-setup-platform-policy")
