-- test_dereverb_production_chain.lua
-- End-to-end test of the REAL processStemsResult completion handler loaded
-- from the real STEMwerk.lua, under a faithful mock reaper. Proves that the
-- dedicated DEREVERB_IMPORT.importDereverbStems runs and the generic importer
-- (createStemTracks / createStemTracksForSelection) is NEVER invoked.

local PASS = 0
local FAIL = 0
local function check(cond, name, extra)
    if cond then
        PASS = PASS + 1
        print("PASS " .. name)
    else
        FAIL = FAIL + 1
        print("FAIL " .. name .. (extra and (" -- " .. extra) or ""))
    end
end

-- ---------------------------------------------------------------------------
-- Faithful mock REAPER API (reproduces REAPER return-value shapes)
-- ---------------------------------------------------------------------------
local function makeReaper(failGetTrackAfter)
    local state = {
        tracks = {},          -- index 1 == top (most recently inserted)
        items = {},
        insertTrackCount = 0,
        addItemCount = 0,
        deleteTrackCount = 0,
        undoBegin = 0,
        undoEnd = 0,
        attachedSources = 0,
        sourceMutations = 0,
        failGetTrackAfter = failGetTrackAfter,
        failAddItemAfter = nil,
        sourceItem = { __fakeItem = true, pos = 10.0, len = 5.0 },
    }
    local methods = {}
    methods.GetExtState = function() return "" end
    methods.atexit = function() end
    methods.InsertTrackAtIndex = function(idx, wantDefaults)
        local tr = { __fakeTrack = true, items = {} }
        table.insert(state.tracks, idx + 1, tr)
        state.insertTrackCount = state.insertTrackCount + 1
    end
    methods.GetTrack = function(proj, idx)
        if state.failGetTrackAfter and state.insertTrackCount > state.failGetTrackAfter then
            return nil
        end
        return state.tracks[idx + 1]
    end
    methods.CountTracks = function() return #state.tracks end
    methods.GetSetMediaTrackInfo_String = function(track, key, name, set)
        if set then track.name = name end
        return true, track.name or ""
    end
    methods.AddMediaItemToTrack = function(tr)
        if state.failAddItemAfter and state.addItemCount >= state.failAddItemAfter then return nil end
        local it = { __fakeItem = true, pos = 0, len = 0 }
        table.insert(tr.items, it)
        table.insert(state.items, it)
        state.addItemCount = state.addItemCount + 1
        return it
    end
    methods.AddTakeToMediaItem = function(item)
        if state.failTakeAfter and state.insertTrackCount >= state.failTakeAfter then return nil end
        local take = {}; item.take = take; return take
    end
    methods.PCM_Source_CreateFromFile = function(path)
        if state.failSourceAfter and state.insertTrackCount >= state.failSourceAfter then return nil end
        return { path = path }
    end
    methods.SetMediaItemTake_Source = function(take, source)
        take.source = source; state.attachedSources = state.attachedSources + 1
    end
    methods.GetMediaItemTake_Source = function(take) return take.source end
    methods.GetMediaSourceFileName = function(source) return source.path end
    methods.GetMediaSourceLength = function() return 0.01, false end
    methods.GetMediaSourceSampleRate = function() return 44100 end
    methods.GetMediaSourceNumChannels = function() return 2 end
    methods.GetMediaItemTake = function(item, takeIdx) return item.take end
    -- REAPER packs native colors as 0x00BBGGRR on Linux/Windows.
    methods.ColorToNative = function(r, g, b) return r + g * 256 + b * 65536 end
    methods.GetMousePosition = function() return 0, 0 end
    methods.GetScreenWidth = function() return 1920 end
    methods.GetScreenHeight = function() return 1080 end
    methods.SetMediaItemInfo_Value = function(it, key, val)
        if key == "D_POSITION" then it.pos = val
        elseif key == "D_LENGTH" then it.len = val end
        return true
    end
    methods.GetMediaItemInfo_Value = function(it, key)
        if key == "D_POSITION" then return it.pos
        elseif key == "D_LENGTH" then return it.len end
        return 0
    end
    methods.ValidatePtr = function(ptr, t) return not not (ptr and (ptr.__fakeItem or ptr.__fakeTrack)) end
    methods.ValidatePtr2 = function(_, ptr, kind) return methods.ValidatePtr(ptr, kind) end
    methods.Undo_BeginBlock = function() state.undoBegin = state.undoBegin + 1; state.undoTrackCount = #state.tracks end
    methods.Undo_EndBlock = function(name, flags) state.undoEnd = state.undoEnd + 1 end
    methods.Undo_OnStateChangeEx2 = function() state.undoEnd = state.undoEnd + 1 end
    methods.Undo_DoUndo2 = function()
        while #state.tracks > (state.undoTrackCount or 0) do table.remove(state.tracks) end
    end
    methods.DeleteTrack = function(tr)
        state.deleteTrackCount = state.deleteTrackCount + 1
        for i, tt in ipairs(state.tracks) do
            if tt == tr then table.remove(state.tracks, i); break end
        end
        return true
    end
    methods.DeleteTrackMediaItem = function()
        state.sourceMutations = state.sourceMutations + 1
    end

    local reaper = setmetatable({}, {
        __index = function(_, k)
            local m = methods[k]
            if m then return m end
            return function() return nil end
        end,
    })
    return reaper, state
end

local mock, mockState = makeReaper()
reaper = mock
reaper = mock
gfx = { mouse_cap = 0, w = 640, h = 480, getchar = function() return 0 end, mouse_x = 0, mouse_y = 0 }
setmetatable(gfx, { __index = function() return function() return 0 end end })

-- ---------------------------------------------------------------------------
-- Load the REAL STEMwerk.lua (trailing main() stripped so the GUI never runs)
-- ---------------------------------------------------------------------------
local here = debug.getinfo(1, "S").source:match("@?(.*[/\\])") or ""
-- os.execute and io.popen use cmd.exe on Windows.
local WINDOWS = package.config:sub(1, 1) == "\\"
local function makeDir(dir)
    os.execute(WINDOWS and ('mkdir "' .. dir:gsub("/", "\\") .. '"') or ("mkdir -p '" .. dir .. "'"))
end
local function removeDir(dir)
    os.execute(WINDOWS and ('rmdir /s /q "' .. dir:gsub("/", "\\") .. '"') or ("rm -rf '" .. dir .. "'"))
end
local mainPath = here .. "../../scripts/reaper/STEMwerk.lua"
local f = io.open(mainPath, "r")
if not f then print("FATAL: cannot open " .. mainPath); os.exit(2) end
local text = f:read("*a"); f:close()
text = text:gsub("%s*main%(%)%s*$", "\n")
local chunk, lerr = load(text, "@" .. mainPath)
if not chunk then print("FATAL LOAD: " .. tostring(lerr)); os.exit(2) end
local ok, rerr = pcall(chunk)
if not ok then print("FATAL EXEC: " .. tostring(rerr)); os.exit(2) end
check(type(processStemsResult) == "function", "loaded real STEMwerk.lua processStemsResult")
check(type(DEREVERB_IMPORT) == "table", "loaded real DEREVERB_IMPORT")

-- Neutralise log/message side effects, and wrap the generic importers with
-- counters to prove they are never invoked for dereverb.
local genericTrackCalls = 0
local genericSelectionCalls = 0
if type(SW_LOG) == "table" then SW_LOG.logExecResult = function() end end
showMessage = function() end
local _origCreateStemTracks = createStemTracks
local _origCreateStemTracksForSelection = createStemTracksForSelection
createStemTracks = function(...) genericTrackCalls = genericTrackCalls + 1; return _origCreateStemTracks and _origCreateStemTracks(...) or 0 end
createStemTracksForSelection = function(...) genericSelectionCalls = genericSelectionCalls + 1; return _origCreateStemTracksForSelection and _origCreateStemTracksForSelection(...) or 0 end

-- ---------------------------------------------------------------------------
-- Helpers to reset per-case state
-- ---------------------------------------------------------------------------
local function resetCase(opts)
    opts = opts or {}
    mockState.tracks = {}
    mockState.items = {}
    mockState.insertTrackCount = 0
    mockState.addItemCount = 0
    mockState.deleteTrackCount = 0
    mockState.undoBegin = 0
    mockState.undoEnd = 0
    mockState.attachedSources = 0
    mockState.failAddItemAfter = nil
    mockState.failTakeAfter = nil
    mockState.failSourceAfter = nil
    genericTrackCalls = 0
    genericSelectionCalls = 0
    timeSelectionSourceItem = nil
    selectedItem = (not opts.noSource) and mockState.sourceItem or nil
    -- progressState is a chunk-local upvalue of the real STEMwerk.lua; the
    -- global setWorkflowContextForRun is the only safe way to set it.
    setWorkflowContextForRun({ workflowMode = "dereverb", workflowSource = "normal" })
    SETTINGS.createNewTracks = opts.createNewTracks ~= false
    SETTINGS.deleteOriginal = not not opts.deleteOriginal
    SETTINGS.deleteOriginalTrack = not not opts.deleteOriginalTrack
    SETTINGS.muteOriginal = not not opts.muteOriginal
    SETTINGS.muteSelection = not not opts.muteSelection
    SETTINGS.deleteSelection = not not opts.deleteSelection
    SETTINGS.stemFileDestination = opts.stemFileDestination or "temp"
end

local function fakeStems()
    local dry, reverb = "/run/dry.wav", "/run/reverb.wav"
    local receipt = "OK:" .. #dry .. ":" .. dry .. #reverb .. ":" .. reverb
    local ok, _, stems = DEREVERB_IMPORT.gateDereverbImport({
        outputDir="/run", stdoutFile="/run/stdout", exitCodeFile="/run/exit",
        doneFile="/run/done", inputFile="/run/input.wav", runId="mock-run",
        pythonPath="python", validatorScript="validator.py",
        quoteArg=function(x) return x end,
        execProcess=function() return 0, receipt end,
    })
    assert(ok)
    return stems
end

-- ---------------------------------------------------------------------------
-- Case 1: successful single-item dry/reverb import via the dedicated importer
-- ---------------------------------------------------------------------------
resetCase({})
local ok1, res1 = processStemsResult(fakeStems())
check(ok1 == true, "success returns true", "got " .. tostring(ok1))
check(res1 == 2, "success returns count 2", "got " .. tostring(res1))
check(mockState.insertTrackCount == 2, "2 tracks inserted", "got " .. tostring(mockState.insertTrackCount))
check(mockState.addItemCount == 2, "2 items added", "got " .. tostring(mockState.addItemCount))
check(mockState.attachedSources == 2, "two valid audio sources attached")
check(mockState.tracks[1].items[1].take.source.path == "/run/dry.wav" and
      mockState.tracks[2].items[1].take.source.path == "/run/reverb.wav", "Dry/Reverb sources attached to correct tracks")
check(#mockState.tracks == 2, "2 tracks remain", "got " .. tostring(#mockState.tracks))
check(mockState.tracks[1].items[1].pos == 10.0 and mockState.tracks[1].items[1].len == 5.0, "timeline position/length correct")
check(genericTrackCalls == 0 and genericSelectionCalls == 0, "generic importer NOT invoked", genericTrackCalls .. "/" .. genericSelectionCalls)
check(mockState.sourceMutations == 0, "original source preserved")

-- Case 2: in-place (createNewTracks=false) rejected, no import
resetCase({ createNewTracks = false })
local ok2, res2 = processStemsResult(fakeStems())
check(ok2 == false and res2 == "dereverb_new_tracks_required", "in-place rejected", tostring(res2))
check(mockState.insertTrackCount == 0, "no tracks on in-place reject")

-- Case 3: deleteOriginal rejected
resetCase({ deleteOriginal = true })
local ok3, res3 = processStemsResult(fakeStems())
check(ok3 == false and res3 == "dereverb_destructive_mode_rejected", "deleteOriginal rejected", tostring(res3))
check(mockState.insertTrackCount == 0, "no tracks on deleteOriginal reject")

-- Case 4: missing source item fails closed
resetCase({ noSource = true })
local ok4, res4 = processStemsResult(fakeStems())
check(ok4 == false and res4 == "dereverb_source_item_missing", "missing source item fails closed", tostring(res4))
check(mockState.insertTrackCount == 0, "no tracks on missing source")

-- Case 5: import exception after first track -> full rollback
resetCase({})
mockState.failAddItemAfter = 1  -- GetTrack returns nil after first insert
local ok5, res5 = processStemsResult(fakeStems())
check(ok5 == false, "partial-import failure returns false", tostring(ok5))
check(#mockState.tracks == 0, "rollback removed all tracks", "remaining " .. tostring(#mockState.tracks))
check(mockState.deleteTrackCount >= 1, "rollback deleted created track", tostring(mockState.deleteTrackCount))
check(genericTrackCalls == 0, "generic importer not used on failure")

-- Case 6: stem map missing reverb (dedicated importer contract invalid)
resetCase({})
local ok6, res6 = processStemsResult({ dry = "/run/dry.wav" })
check(ok6 == false, "incomplete stem map fails closed", tostring(ok6))
check(mockState.insertTrackCount == 0, "no tracks on incomplete contract")

-- The real entrypoint must reject a time selection before it creates a run
-- directory, extracts audio, or launches Python.
resetCase({})
local oldGetExtState = reaper.GetExtState
local oldGetTimeRange = reaper.GetSet_LoopTimeRange
local oldCountItems = reaper.CountSelectedMediaItems
local oldGetSelectedItem = reaper.GetSelectedMediaItem
local oldGetActiveTake = reaper.GetActiveTake
local oldTakeIsMIDI = reaper.TakeIsMIDI
local oldCountSelectedTracks = reaper.CountSelectedTracks
reaper.GetExtState = function(_, key)
    if key == "active_workflow_mode" then return "dereverb" end
    if key == "active_workflow_source" then return "normal" end
    return ""
end
reaper.GetSet_LoopTimeRange = function() return 0, 1 end
reaper.CountSelectedMediaItems = function() return 1 end
reaper.GetSelectedMediaItem = function() return mockState.sourceItem end
reaper.GetActiveTake = function() return {} end
reaper.TakeIsMIDI = function() return false end
reaper.CountSelectedTracks = function() return 0 end
local workerCalls = 0
local originalRunWithProgress = WORKFLOW.runSeparationWithProgress
WORKFLOW.runSeparationWithProgress = function() workerCalls = workerCalls + 1 end
isProcessingActive = false
local preflightOk = pcall(runSeparationWorkflow)
check(preflightOk and workerCalls == 0 and mockState.insertTrackCount == 0,
    "real workflow rejects time selection before worker launch")
WORKFLOW.runSeparationWithProgress = originalRunWithProgress
reaper.GetExtState = oldGetExtState
reaper.GetSet_LoopTimeRange = oldGetTimeRange
reaper.CountSelectedMediaItems = oldCountItems
reaper.GetSelectedMediaItem = oldGetSelectedItem
reaper.GetActiveTake = oldGetActiveTake
reaper.TakeIsMIDI = oldTakeIsMIDI
reaper.CountSelectedTracks = oldCountSelectedTracks

-- The REAL finishSeparationCallback must pass gateStems, never its generic
-- top-level probe map. Both sets exist on disk and deliberately disagree.
resetCase({})
STEMS = DEREVERB_STEMS
local runDir = os.tmpname() .. "_dereverb_callback"
makeDir(runDir)
for _, name in ipairs({"dry.wav", "reverb.wav", "stdout.txt", "exit_code.txt"}) do
    local fh = assert(io.open(runDir .. "/" .. name, "wb"))
    fh:write("generic-path-fixture")
    fh:close()
end
local verified = {dry="/validated/dry.wav", reverb="/validated/reverb.wav"}
local captured = nil
local gateCalled = false
local originalGate = DEREVERB_IMPORT.gateDereverbImport
local originalImporter = DEREVERB_IMPORT.importDereverbStems
DEREVERB_IMPORT.gateDereverbImport = function()
    gateCalled = true
    return true, "ok", verified
end
DEREVERB_IMPORT.importDereverbStems = function(_, stems)
    captured = stems
    return true, "ok", 2
end
SW_LOG.persistRunDiagnostics = function() end
SW_LOG.readExitCode = function() return 0 end
PROJECT_CONTEXT.validateOriginProjectContext = function() return true, "ok" end
PROJECT_CONTEXT.withProjectInstance = function(_, _, fn) return pcall(fn) end
local callbackState = {
    outputDir=runDir, stdoutFile=runDir .. "/stdout.txt",
    exitCodeFile=runDir .. "/exit_code.txt", logFile=runDir .. "/worker.log",
    workflowMode="dereverb", workflowSource="normal",
    runContext={run_id="callback-run", project={ref={}}},
}
WORKFLOW.configure({progressState=callbackState,
    cleanupTempWorkDir=function() end,
    showMessage=function() end})
WORKFLOW.finishSeparationCallback()
check(gateCalled, "real finish callback invokes gate")
check(captured == verified and captured.dry == "/validated/dry.wav",
    "real finish callback imports only validated map")
check(genericTrackCalls == 0 and genericSelectionCalls == 0,
    "real finish callback never invokes generic import")
removeDir(runDir)

-- Failure logging through the REAL finishSeparationCallback (Smoke 4.3).
-- A De-Reverb import that fails inside the dedicated importer (for example
-- PCM_Source_CreateFromFile returning nil -> pcm_source_missing) must be
-- reported once, with its own reason, and never as a Kit Split/DKS invariant
-- violation. Outputs must be preserved. Every other (DKS) failure keeps its
-- existing diagnostic.
local function runFinishCallback(opts)
    local tmpFile = os.tmpname()
    local dir = tmpFile .. "_failure_logging"
    makeDir(dir)
    for _, name in ipairs({"dry.wav", "reverb.wav", "drums.wav", "stdout.txt", "exit_code.txt"}) do
        local fh = assert(io.open(dir .. "/" .. name, "wb"))
        fh:write("fixture")
        fh:close()
    end
    local logs = {}
    local originalLog = SW_LOG.logExecResult
    SW_LOG.logExecResult = function(a, b, c)
        logs[#logs + 1] = tostring(a or "") .. " " .. tostring(b or "") .. " " .. tostring(c or "")
    end
    local cleanup = nil
    local messages = {}
    local state = {
        outputDir = dir, stdoutFile = dir .. "/stdout.txt",
        exitCodeFile = dir .. "/exit_code.txt", logFile = dir .. "/worker.log",
        workflowMode = opts.workflowMode, workflowSource = opts.workflowSource,
        runContext = {run_id = "failure-run", project = {ref = {}}},
    }
    WORKFLOW.configure({
        progressState = state,
        cleanupTempWorkDir = function(d, o) cleanup = { dir = d, opts = o } end,
        showMessage = function(title, text) messages[#messages + 1] = tostring(title) end,
    })
    opts.arrange(dir, state)
    local ran, runErr = pcall(WORKFLOW.finishSeparationCallback)
    SW_LOG.logExecResult = originalLog
    removeDir(dir)
    os.remove(tmpFile)
    if not ran then error(runErr, 0) end
    local function count(needle)
        local n = 0
        for _, line in ipairs(logs) do if line:find(needle, 1, true) then n = n + 1 end end
        return n
    end
    return logs, cleanup, messages, count
end

-- Approved stem map minted by the REAL gate (the importer only accepts these).
local function approvedStems()
    local dry, reverb = "/run/dry.wav", "/run/reverb.wav"
    local receipt = "OK:" .. #dry .. ":" .. dry .. #reverb .. ":" .. reverb
    local ok, _, stems = originalGate({
        outputDir="/run", stdoutFile="/run/stdout", exitCodeFile="/run/exit",
        doneFile="/run/done", inputFile="/run/input.wav", runId="mock-run",
        pythonPath="python", validatorScript="validator.py",
        quoteArg=function(x) return x end,
        execProcess=function() return 0, receipt end,
    })
    assert(ok)
    return stems
end

-- Case A: De-Reverb, real gate approval + real importer, source creation fails.
resetCase({})
STEMS = DEREVERB_STEMS
DEREVERB_IMPORT.importDereverbStems = originalImporter
local logsA, cleanupA, _, countA = runFinishCallback({
    workflowMode = "dereverb", workflowSource = "normal",
    arrange = function()
        DEREVERB_IMPORT.gateDereverbImport = function() return true, "ok", approvedStems() end
        mockState.failSourceAfter = 1
    end,
})
check(countA("pcm_source_missing") >= 1, "De-Reverb import failure keeps its real reason in the log",
    table.concat(logsA, " | "))
check(countA("workflow_failure_reason=") == 1, "De-Reverb import failure logs exactly one failure reason",
    table.concat(logsA, " | "))
check(countA("dks_import_invariant_violation") == 0, "De-Reverb failure is never labelled a DKS invariant violation",
    table.concat(logsA, " | "))
check(countA("workflow_failure_reason=dereverb_import_failed:") == 1,
    "De-Reverb reason is the importer's dereverb_import_failed reason", table.concat(logsA, " | "))
check(cleanupA and cleanupA.opts.success == false and cleanupA.opts.keepStemPaths ~= nil,
    "De-Reverb failure still preserves outputs (cleanup success=false)")
check(#mockState.tracks == 0 and mockState.deleteTrackCount >= 1, "De-Reverb failure rolled back created tracks")
mockState.failSourceAfter = nil

-- Case A2: same failure, but the live mode changes during the import (the real
-- failed import reloads settings and switches the stemset). The label decision
-- must use the mode captured when the probe started, not post-import state.
resetCase({})
STEMS = DEREVERB_STEMS
local logsA2, cleanupA2, _, countA2 = runFinishCallback({
    workflowMode = "dereverb", workflowSource = "normal",
    arrange = function(_, state)
        DEREVERB_IMPORT.gateDereverbImport = function() return true, "ok", approvedStems() end
        DEREVERB_IMPORT.importDereverbStems = function(...)
            state.workflowMode = "drumkit"
            return originalImporter(...)
        end
        mockState.failSourceAfter = 1
    end,
})
check(countA2("workflow_failure_reason=") == 1 and countA2("dks_import_invariant_violation") == 0,
    "De-Reverb label ignores workflow mode changed during import", table.concat(logsA2, " | "))
check(cleanupA2 and cleanupA2.opts.success == false, "De-Reverb failure preserves outputs when mode changes during import")
DEREVERB_IMPORT.importDereverbStems = originalImporter
mockState.failSourceAfter = nil

-- Case B: a Kit Split (DKS) failure still reports its existing diagnostic.
local originalProcessStemsResult = processStemsResult
resetCase({})
local selectedStemsBackup = STEMS
STEMS = { { name = "Drums", file = "drums.wav", selected = true } }
local logsB, cleanupB, _, countB = runFinishCallback({
    workflowMode = "drumkit", workflowSource = "dks_extract",
    arrange = function()
        processStemsResult = function() return false end
    end,
})
check(countB("workflow_failure_reason=dks_import_invariant_violation") == 1,
    "DKS import failure still logs dks_import_invariant_violation once", table.concat(logsB, " | "))
check(cleanupB and cleanupB.opts.success == false, "DKS import failure still preserves outputs")
processStemsResult = originalProcessStemsResult
STEMS = selectedStemsBackup

-- Case C: a De-Reverb run that imports successfully logs no failure at all.
resetCase({})
STEMS = DEREVERB_STEMS
local logsC, cleanupC, _, countC = runFinishCallback({
    workflowMode = "dereverb", workflowSource = "normal",
    arrange = function()
        DEREVERB_IMPORT.gateDereverbImport = function() return true, "ok", approvedStems() end
    end,
})
check(countC("workflow_failure_reason=") == 0 and countC("dks_import_invariant_violation") == 0,
    "successful De-Reverb import logs no failure reason", table.concat(logsC, " | "))
check(cleanupC and cleanupC.opts.success == true, "successful De-Reverb import cleans up normally")
DEREVERB_IMPORT.gateDereverbImport = originalGate
DEREVERB_IMPORT.importDereverbStems = originalImporter

-- ---------------------------------------------------------------------------
-- Stage H1: sequential Plus queue through the REAL completion handler.
-- Each job imports in its own transaction; only the last job shows a result;
-- a failure stops the queue and reports how many jobs already completed.
-- ---------------------------------------------------------------------------
do
    local function plusStems()
        local v, inst = "/run/vocals.wav", "/run/instrumental.wav"
        local receipt = "OK:" .. #v .. ":" .. v .. #inst .. ":" .. inst
        local okGate, _, stems = DEREVERB_IMPORT.gateDereverbImport({
            outputDir="/run", stdoutFile="/run/stdout", exitCodeFile="/run/exit",
            doneFile="/run/done", inputFile="/run/input.wav", runId="mock-plus",
            pythonPath="python", validatorScript="validator.py",
            quoteArg=function(x) return x end,
            execProcess=function() return 0, receipt end,
            plusRun={workflowMode="vocals_hq", entries={{id="vocals"}, {id="instrumental"}}},
        })
        assert(okGate)
        return stems
    end
    local function plusRun(item, jobIndex, jobCount, after)
        local stems = DEREVERB_WORKFLOW.plusStemSet("vocals_hq", function(key) return key end)
        local run = assert(DEREVERB_WORKFLOW.buildPlusRunOptions("vocals_hq", stems,
            {id="cpu", identity="cpu", name="CPU"}, item, item.pos, 0.01, function(key) return key end))
        run.jobIndex, run.jobCount, run.after = jobIndex, jobCount, after
        return run
    end
    local deferred, ext, summaries, msgs = {}, {}, {}, {}
    local saved = { defer = reaper.defer, SetExtState = reaper.SetExtState,
        showResultWindow = showResultWindow, showMessage = showMessage }
    reaper.defer = function(fn) deferred[#deferred + 1] = fn end
    reaper.SetExtState = function(_, key, value) ext[key] = value end
    showResultWindow = function(_, message)
        if type(message) == "table" then
            resultWindowState = resultWindowState or {}
            resultWindowState.selectedStems = {}
            resultWindowState.messageData = message
            local rendered = table.concat(buildResultMessageLines(), "\n")
            summaries[#summaries + 1] = { data = message, text = rendered }
        else
            summaries[#summaries + 1] = { data = nil, text = tostring(message or "") }
        end
    end
    showMessage = function(_, text) msgs[#msgs + 1] = text end

    resetCase({})
    local itemA = mockState.sourceItem
    local itemB = { __fakeItem = true, pos = 20, len = 0.01 }
    local queue = { mode = "vocals_hq", nextIndex = 1, origin = {}, completedJobs = 0, importedTracks = 0,
        contract = { muteItems = false, muteTrack = false, suppressed = { "deleteOriginal" } },
        jobs = { { item = itemA, start = itemA.pos, len = 0.01 }, { item = itemB, start = 20, len = 0.01 } } }
    PLUS_QUEUE = queue
    setWorkflowContextForRun(plusRun(itemA, 1, 2))
    local okA, countA = processStemsResult(plusStems())
    check(okA == true and countA == 2, "Plus queue job 1 imported", tostring(countA))
    check(#deferred == 1 and queue.nextIndex == 2 and queue.pendingMode == "vocals_hq",
        "Plus queue schedules exactly one continuation")
    check(ext.active_workflow_mode == "vocals_hq" and ext.active_workflow_source == "normal",
        "Plus continuation re-arms the same workflow")
    check(#summaries == 0 and #msgs == 0 and PLUS_QUEUE == queue, "no result window between queued jobs")
    check(isProcessingActive == true, "processor stays reserved until the queued continuation runs")
    isProcessingActive = false

    queue.pendingMode = nil
    setWorkflowContextForRun(plusRun(itemB, 2, 2))
    local okB, countB = processStemsResult(plusStems())
    check(okB == true and countB == 4, "last queued job reports all imported tracks", tostring(countB))
    check(#summaries == 1 and PLUS_QUEUE == nil and #deferred == 1, "single final result after the queue")
    check(summaries[1] and summaries[1].data
        and summaries[1].data.sourceJobsTotal == 2
        and summaries[1].data.sourceJobsSucceeded == 2
        and summaries[1].text:find("Jobs: 2/2", 1, true)
        and summaries[1].text:find(T("plus_destructive_options_skipped"), 1, true),
        "final result reports item count and kept originals", summaries[1] and summaries[1].text or "nil")
    check(mockState.tracks[1].items[1].pos == 10.0 and mockState.tracks[3].items[1].pos == 20,
        "each queued job imports at its own source position")

    -- Failure in job 2 stops the queue and reports completed jobs.
    resetCase({})
    deferred, summaries, msgs = {}, {}, {}
    queue = { mode = "vocals_hq", nextIndex = 2, origin = {}, completedJobs = 1, importedTracks = 2,
        contract = { muteItems = false, muteTrack = false, suppressed = {} },
        jobs = { { item = itemA, start = 10, len = 0.01 }, { item = itemB, start = 20, len = 0.01 } } }
    PLUS_QUEUE = queue
    mockState.failSourceAfter = 1
    local failingRun = plusRun(itemB, 2, 2)
    setWorkflowContextForRun(failingRun)
    -- As at runtime, the workflow module finishes the same active Plus run.
    WORKFLOW.configure({ progressState = { plusRun = failingRun } })
    local okF, whyF = processStemsResult(plusStems())
    check(okF == false and tostring(whyF):find("pcm_source_missing", 1, true), "queued job failure is reported",
        tostring(whyF))
    check(PLUS_QUEUE == nil and queue.pendingMode == nil and queue.nextIndex == 2 and #summaries == 0,
        "failed queued job stops the queue without a continuation")
    check(type(T("plus_queue_partial")) == "string" and string.format(T("plus_queue_partial"), 1, 2):find("1", 1, true),
        "partial-queue message is localized and formattable")
    check(#mockState.tracks == 0, "failed queued job rolled back its own tracks")
    mockState.failSourceAfter = nil

    -- Mute original is applied through the importer for the job's own item.
    resetCase({})
    deferred, summaries, msgs = {}, {}, {}
    local muteWrites = {}
    local oldSet = reaper.SetMediaItemInfo_Value
    reaper.SetMediaItemInfo_Value = function(it, key, val)
        if key == "B_MUTE" then muteWrites[#muteWrites + 1] = { it, val } end
        return oldSet(it, key, val)
    end
    PLUS_QUEUE = { mode = "vocals_hq", nextIndex = 1, origin = {}, completedJobs = 0, importedTracks = 0,
        contract = { muteItems = true, muteTrack = false, suppressed = {} },
        jobs = { { item = itemA, start = 10, len = 0.01 } } }
    setWorkflowContextForRun(plusRun(itemA, 1, 1, { muteItem = itemA }))
    local okM = processStemsResult(plusStems())
    check(okM == true and #muteWrites == 1 and muteWrites[1][1] == itemA and muteWrites[1][2] == 1,
        "Mute original mutes exactly the processed source item")
    check(mockState.sourceMutations == 0, "Mute original never deletes or moves the source")
    reaper.SetMediaItemInfo_Value = oldSet

    reaper.defer, reaper.SetExtState = saved.defer, saved.SetExtState
    showResultWindow, showMessage = saved.showResultWindow, saved.showMessage
    PLUS_QUEUE = nil
end

-- Optional real-disk integration, invoked by the Python fixture suite.
-- Drives this same REAL callback through the REAL Python validator and REAL
-- dedicated importer, with a REAPER-faithful API mock.
if arg and arg[1] and arg[2] then
    resetCase({})
    mockState.sourceItem.len = 0.1
    DEREVERB_IMPORT.gateDereverbImport = originalGate
    DEREVERB_IMPORT.importDereverbStems = originalImporter
    PYTHON_PATH = arg[2]
    WORKFLOW_TEMP_INPUT = arg[1] .. "/input.wav"
    local plusMode = arg[4]
    local plusRun
    if plusMode then
        local stems = DEREVERB_WORKFLOW.plusStemSet(plusMode, function(key) return key end)
        if arg[3] ~= "rollback" then stems[2].selected = false end
        plusRun = assert(DEREVERB_WORKFLOW.buildPlusRunOptions(
            plusMode, stems, {id="cpu", identity="cpu", name="CPU"}, mockState.sourceItem,
            10, 0.01, function(key) return key end))
        setWorkflowContextForRun(plusRun)
        -- Changes to the live selection and labels cannot affect the import.
        stems[1].selected = false
        stems[2].selected = true
        STEMS = {}
        SETTINGS.workflowMode = "stems"
        SETTINGS.deleteOriginal = true
        SW_LOG.writeCurrentProcessingState = function() end
        SW_TIMING = {mark=function() end, endJob=function() end, endRun=function() end}
        if arg[3] == "rollback" then mockState.failSourceAfter = 2 end
    end
    local realState = {
        outputDir=arg[1], stdoutFile=arg[1] .. "/stdout.txt",
        exitCodeFile=arg[1] .. "/exit_code.txt", logFile=arg[1] .. "/worker.log",
        workflowMode=plusMode or "dereverb", workflowSource="normal", plusRun=plusRun,
        runContext={run_id=plusMode and "run-br1" or "run-123", project={ref={}}},
    }
    local messages, summary = {}, nil
    showResultWindow = function(stems, message) summary = {stems=stems, message=message} end
    local function executeValidator(cmd)
        -- cmd.exe removes one outer pair of quotes from a command that starts with one.
        local pipe = assert(io.popen(WINDOWS and ('"' .. cmd .. ' 2>&1"') or (cmd .. " 2>&1"), "r"))
        local output = pipe:read("*a") or ""
        local okClose, _, code = pipe:close()
        return okClose and 0 or (tonumber(code) or 1), output
    end
    WORKFLOW.configure({progressState=realState, T=function(key) return key end,
        execProcess=executeValidator,
        directExecProcess=executeValidator,
        cleanupTempWorkDir=function() end,
        showMessage=function(_, text) messages[#messages+1]=text end})
    local validatorResult
    if plusRun then
        validatorResult = {DEREVERB_IMPORT.gateDereverbImport({
            outputDir=realState.outputDir, stdoutFile=realState.stdoutFile,
            exitCodeFile=realState.exitCodeFile, doneFile=realState.outputDir .. "/done.txt",
            inputFile=WORKFLOW_TEMP_INPUT, runId=realState.runContext.run_id,
            pythonPath=PYTHON_PATH, validatorScript=here .. "../../scripts/reaper/_internal/stemwerk_wav_validation.py",
            plusRun=plusRun, execProcess=executeValidator,
            quoteArg=function(arg)
                if WINDOWS then return '"' .. tostring(arg) .. '"' end
                return "'" .. tostring(arg):gsub("'", "'\\''") .. "'"
            end,
        })}
    end
    WORKFLOW.finishSeparationCallback(validatorResult)
    if plusRun then
        if arg[3] == "reject" then
            check(#mockState.tracks == 0 and mockState.insertTrackCount == 0 and #messages == 1,
                "Plus completion rejected the output before import")
        elseif arg[3] == "selfcheck" then
            check(#mockState.tracks == 0 and mockState.insertTrackCount == 0 and mockState.attachedSources == 0
                and summary == nil, "Plus imported nothing after the adapter comparison failed")
            check(#messages == 1 and messages[1] == "plus_gpu_selfcheck_failed",
                "Plus showed the adapter comparison message", tostring(messages[1]))
        elseif arg[3] == "rollback" then
            check(#mockState.tracks == 0 and mockState.insertTrackCount == 2 and summary == nil,
                "Plus rolled back after a PCM source failure")
        else
            local expected = plusMode == "vocals_hq" and 1 or 2
            check(#mockState.tracks == expected and #messages == 0 and summary and #summary.stems == expected,
                "Plus imported the selected snapshot")
            check(mockState.tracks[1].name == plusRun.entries[1].name
                and mockState.tracks[1].items[1].pos == plusRun.itemPos
                and mockState.tracks[1].items[1].len == plusRun.itemLen,
                "Plus used snapshot labels and timeline")
            check(plusMode ~= "vocal_dereverb" or mockState.tracks[2].items[1].take.source.path:gsub("\\", "/"):find("/instrumental.wav",1,true),
                "Plus used the canonical instrumental path")
        end
        check(genericTrackCalls == 0 and genericSelectionCalls == 0 and mockState.sourceMutations == 0,
            "Plus bypassed the generic importer and preserved the source")
    elseif arg[3] == "reject" then
        check(#mockState.tracks==0 and #messages>0,
            "real WAV callback rejected invalid run before media creation")
        check(genericTrackCalls==0 and genericSelectionCalls==0 and mockState.sourceMutations==0,
            "rejected run preserved source and bypassed generic import")
    else
        check(#mockState.tracks==2 and mockState.attachedSources==2,
            "real WAV callback created two attached sources")
        check(mockState.tracks[1].items[1].take.source.path:gsub("\\", "/"):find("/dry.wav",1,true) ~= nil and
              mockState.tracks[2].items[1].take.source.path:gsub("\\", "/"):find("/reverb.wav",1,true) ~= nil,
              "real WAV callback used validated paths")
        check(genericTrackCalls==0 and genericSelectionCalls==0 and mockState.sourceMutations==0,
            "real WAV callback bypassed generic import and preserved source")
        check(#messages==0, "real WAV callback reported no failure")
    end
end

print(string.format("DEREREVERB PRODUCTION CHAIN: %d passed, %d failed", PASS, FAIL))
if FAIL > 0 then os.exit(1) end
