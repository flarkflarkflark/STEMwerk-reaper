-- Exercise the production Plus startup path without a REAPER or Python worker.
local mainPath, scenario, mode = assert(arg[1]), assert(arg[2]), assert(arg[3])
local source = {}
local take = {}
local extState = {}
local pending = {}
local runNumber = 0
local clock = 0
local renderAttempts = 0
local launchAttempts = 0
local preflightAttempts = 0
local notices = {}

reaper = setmetatable({
    GetOS = function() return "Other" end,
    GetExtState = function(_, key) return extState[key] or "" end,
    SetExtState = function(_, key, value) extState[key] = value end,
    DeleteExtState = function(_, key) extState[key] = nil end,
    GetSet_LoopTimeRange = function() return 0, 0 end,
    GetSet_LoopTimeRange2 = function() return 0, 0 end,
    CountSelectedMediaItems = function() return 1 end,
    CountSelectedTracks = function() return 0 end,
    CountTracks = function() return 0 end,
    GetSelectedMediaItem = function() return source end,
    GetActiveTake = function() return take end,
    TakeIsMIDI = function() return false end,
    GetMediaItemInfo_Value = function(_, key)
        return ({D_POSITION = 10.0, D_LENGTH = 0.02})[key]
    end,
    GetPlayState = function() return 0 end,
    ValidatePtr = function(ptr, kind)
        return (ptr == source and kind == "MediaItem*") or (ptr == take and kind == "MediaItem_Take*")
    end,
    CreateTakeAudioAccessor = function()
        renderAttempts = renderAttempts + 1
        if scenario ~= "render" then return {} end
    end,
    DestroyAudioAccessor = function() end,
    GetAudioAccessorSamples = function() return 1 end,
    new_array = function() return {} end,
    genGuid = function()
        runNumber = runNumber + 1
        return "run-" .. runNumber
    end,
    time_precise = function()
        clock = clock + 0.001
        return clock
    end,
    defer = function(fn) pending[#pending + 1] = fn end,
}, {__index = function() return function() end end})

gfx = {mouse_cap = 0, getchar = function() return 0 end, quit = function() end}

local execute = os.execute
reaper.RecursiveCreateDirectory = function(path)
    local ok = execute("mkdir -p '" .. path:gsub("'", "'\\''") .. "'")
    return ok and 1 or 0
end

local original = assert(io.open(mainPath, "r"))
local main = original:read("*a")
original:close()
local boot, replacements = main:gsub("%s*main%(%)%s*$", "\n" .. [[
return {
    progress = progressState,
    activeConfig = function() return ACTIVE_RUN_CONFIG end,
    replaceMessage = function(fn) showMessage = fn end,
    setup = SW_SETUP,
}
]])
assert(replacements == 1, "the GUI entry point could not be removed")
local state = assert(load(boot, "@" .. mainPath))()

reaper.ExecProcess = function(command, timeout)
    preflightAttempts = preflightAttempts + 1
    assert(timeout == 120000)
    assert(command:find("--plus-preflight", 1, true) and command:find(mode, 1, true), command)
    assert(command:find("--expected-workflow-adapter", 1, true), command)
    if scenario == "preflight" then return "2\nMODEL:mismatched checkpoint pin" end
    if scenario == "preflight-no-response" then return nil end
    return "0\nSTEMWERK_PLUS_READY"
end

checkNumpyCompat = function() return true end
canRunFfmpeg = function() return scenario ~= "ffmpeg" end
local function noOp() end
refreshPythonPathFromExtState = noOp
ensureProcessingWindowOpen = function() state.progress.windowOpen = true end
local showMessage = function(_, text) notices[#notices + 1] = text end
state.replaceMessage(showMessage)
-- Since Stage I2 (patch 25) Plus requires a selected, installed and verified
-- component before any preflight. This hermetic startup test has no runtime
-- state on disk, so it declares the component ready; the readiness gate itself
-- is covered by tests/test_stage_i2_wysiwyi.py.
state.setup.componentAllowed = function() return true end
state.setup.getComponentReadiness = function()
    return { ready = true, selected = true, installed = true, verified = true, reason = "ready" }
end

WORKFLOW.configure({
    refreshPythonPathFromExtState = noOp,
    loadSettings = noOp,
    updateTheme = noOp,
    captureWindowGeometry = noOp,
    drawProgressWindow = noOp,
    handleArtAdvance = noOp,
    saveSettings = noOp,
    execProcess = function(command)
        assert(command:find("--plus-preimport", 1, true))
        return 2, "ERROR:exit_nonzero"
    end,
    GUI = {snapshotMainGeometry = noOp},
    showMessage = showMessage,
})

local separatorPath = SEPARATOR_SCRIPT
PYTHON_PATH = os.getenv("TMPDIR") .. "/test-python"
assert(io.open(PYTHON_PATH, "wb")):close()
SEPARATOR_SCRIPT = scenario == "missing-worker" and os.getenv("TMPDIR") .. "/missing-worker.py" or separatorPath
os.execute = function(command)
    assert(command:match("^/bin/sh ") and command:find("run_bg.sh", 1, true), command)
    launchAttempts = launchAttempts + 1
    if scenario == "dispatch" then return nil, "exit", 23 end
    return true, "exit", 0
end

SETTINGS.createNewTracks = true
SETTINGS.stemFileDestination = "temp"
SETTINGS.deleteOriginal = false
SETTINGS.deleteOriginalTrack = false
SETTINGS.deleteSelection = false
SETTINGS.muteOriginal = false
SETTINGS.muteSelection = false
RUNTIME_PLUS_DEVICES = {[mode] = {{id = "cpu", identity = "cpu", type = "cpu", name = "CPU"}}}

local function start()
    DEREVERB_WORKFLOW.selectPlusWorkflow(mode)
    runSeparationWorkflow({project = {}})
end

local function readFile(path)
    local file = io.open(path, "r")
    if not file then return "" end
    local contents = file:read("*a")
    file:close()
    return contents
end

local function status(runId)
    local record = readFile(SW_LOG.getCurrentProcessingDir() .. "/" .. runId .. ".json")
    return record:match('"status": "([^"]+)"')
end

local failures = {}
local function check(ok, reason)
    if not ok then failures[#failures + 1] = reason end
end

start()
if scenario == "worker-boot" then
    local output = state.progress.outputDir
    local log = assert(io.open(output .. "/separation_log.txt", "w"))
    log:write("worker boot fixture failed\n")
    log:close()
    SW_LOG.writeExitCode(output .. "/exit_code.txt", 17)
    local done = assert(io.open(output .. "/done.txt", "w"))
    done:write("ERROR\n")
    done:close()
    assert(#pending == 1, "worker start did not schedule a progress poll")
    table.remove(pending, 1)()
end
check(preflightAttempts == 1, "expected one readiness check, got " .. preflightAttempts)
if scenario == "success" then
    check(state.progress.running and isProcessingActive, "successful startup did not enter running state")
    check(status("run-1") == "running", "run is missing its running record")
    check(renderAttempts == 1 and launchAttempts == 1 and #pending == 1, "successful startup did not render and dispatch once")
else
    local expected = (scenario == "dispatch" or scenario == "worker-boot") and 1 or 0
    check(launchAttempts == expected, "failed startup dispatched an unexpected number of workers")
    if scenario == "preflight" or scenario == "preflight-no-response" then
        check(renderAttempts == 0, "render ran after readiness had rejected the model")
    end
    check(not state.progress.running and not isProcessingActive and #pending == 0, "failed startup is still running or queued")
    check(not state.progress.windowOpen, "failed startup left a progress window open")
    check(state.progress.runContext == nil and state.progress.plusRun == nil
        and state.progress.workflowMode == "" and state.progress.workflowSource == ""
        and state.activeConfig() == nil, "failed startup retained run or workflow context")
    check(status("run-1") == "failed", "expected a failed run record, got " .. tostring(status("run-1")))
    local run, job = SW_TIMING._run, SW_TIMING._jobs and SW_TIMING._jobs.single
    check((not run or (run.result == "failed" and run.t_end))
        and (not job or (job.result == "failed" and job.t_end)), "timing still has an active or nonfailed run or job")
    if scenario ~= "preflight" or run then
        local logDir = SW_LOG.getLogDir()
        local summary = readFile(logDir .. "/separation_timing_summary.txt")
        local jobs = readFile(logDir .. "/separation_timing_jobs.jsonl")
        check(summary:find("result: failed", 1, true) and jobs:find('"result":"failed"', 1, true),
            "terminal timing was not persisted for the run and job")
    end
    local diagnostics = table.concat(notices, "\n") .. "\n" .. readFile(SW_LOG.getLogPath())
    local detail = ({
        preflight = "mismatched checkpoint pin",
        ["preflight-no-response"] = "Readiness process did not return a status.",
        ffmpeg = "ffmpeg",
        render = "Failed to create take audio accessor",
        ["missing-worker"] = "missing-worker.py",
        dispatch = "launcher",
        ["worker-boot"] = "worker boot fixture failed",
    })[scenario]
    check(diagnostics:lower():find(detail:lower(), 1, true), "missing startup diagnostic: " .. detail)

    local previousPreflights, previousDispatches = preflightAttempts, launchAttempts
    scenario = "success"
    SEPARATOR_SCRIPT = separatorPath
    start()
    check(preflightAttempts == previousPreflights + 1, "retry did not perform its own single readiness check")
    check(launchAttempts == previousDispatches + 1, "retry did not dispatch a worker")
    check(status("run-1") == "failed" and status("run-2") == "running", "retry did not preserve the previous failed record")
end

assert(#failures == 0, "\n" .. table.concat(failures, "\n"))
