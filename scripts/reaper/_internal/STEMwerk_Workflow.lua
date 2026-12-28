local C = {}

local PROGRESS_IDLE_STALE_SECONDS = 5400 -- 90 minutes without any detectable activity

-- Helper: append a line to workflow_diag.log in outputDir with timestamp and job id
local function append_diag_log(msg)
    local dir = C.progressState and C.progressState.outputDir or nil
    if not dir or dir == "" then return end
    local path = dir .. PATH_SEP .. "workflow_diag.log"
    local job = (C.progressState and C.progressState.jobTag) or (C.jobTag) or ""
    local ts = os.date("%Y-%m-%d %H:%M:%S")
    local line = string.format("[%s] %s%s%s", ts, msg, job ~= "" and " job=" or "", job ~= "" and job or "")
    local f = io.open(path, "a")
    if f then f:write(line .. "\n"); f:close() end
end
-- STEMwerk_Workflow.lua
-- WORKFLOW module: separation process management, progress loop, in-place replace.
-- Loaded via dofile() from STEMwerk.lua; populates the global WORKFLOW table.
-- Globals (STEMS, SETTINGS, OS, PATH_SEP, PYTHON_PATH, SEPARATOR_SCRIPT, SW_LOG,
--   HELPERS, WINDOW_PROCESSING, UI_PACING, FFMPEG_PATH, isProcessingActive, uiNow,
--   pacingFrameInterval, processStemsResult, canRunFfmpeg, checkNumpyCompat,
--   refreshPythonPathFromExtState, getTrustedWindowsRuntimeState,
--   applyTrustedWindowsRuntimeState, normalizeRequestedDeviceForRuntime,
--   ensureProcessingWindowOpen, showProcessingPlaceholderWindow, closeProcessingWindow,
--   getItemDisplayNameForTakes, reaper, gfx, io, os, string, math) are accessed directly.
-- Locals from STEMwerk.lua are injected via WORKFLOW.configure(ctx).

WORKFLOW = WORKFLOW or {}

local C = {}

local function getFileSizeSafe(path)
    if not path or path == "" then return -1 end
    local f = io.open(path, "rb")
    if not f then return -1 end
    local sz = f:seek("end")
    f:close()
    return tonumber(sz) or -1
end

local function touchProgressActivity(reason)
    C.progressState.lastActivityAt = os.time()
    if reason and reason ~= "" then
        C.progressState.lastActivityReason = reason
    end
end

local function recordTimingEvent(eventName, fields)
    if C.recordTimingEvent and C.progressState and C.progressState.outputDir then
        C.recordTimingEvent(C.progressState.outputDir, eventName, "single", fields)
    end
end

local function normalizeStemOutputKey(rawKey)
    local key = tostring(rawKey or ""):lower():gsub("^%s+", ""):gsub("%s+$", "")
    if key == "" then return "" end
    key = key:gsub("_", "-")
    if key == "hihat" or key == "hihat" or key == "hh" then
        return "hi-hat"
    end
    return key
end

local function collectStemPathsFromStdoutJson(stdoutFile)
    if not stdoutFile or stdoutFile == "" then return {} end
    local f = io.open(stdoutFile, "r")
    if not f then return {} end
    local text = f:read("*a") or ""
    f:close()
    if text == "" then return {} end

    local lastJsonLine = nil
    for line in tostring(text):gmatch("[^\r\n]+") do
        local trimmed = tostring(line or ""):match("^%s*(.-)%s*$") or ""
        if trimmed:sub(1, 1) == "{" and trimmed:sub(-1) == "}" and trimmed:find('"%s*:%s*"', 1) then
            lastJsonLine = trimmed
        end
    end
    if not lastJsonLine then return {} end

    local stems = {}
    for rawKey, rawPath in lastJsonLine:gmatch('"([^"]+)"%s*:%s*"(.-)"') do
        local key = normalizeStemOutputKey(rawKey)
        local path = tostring(rawPath or ""):gsub('\\"', '"'):gsub("\\\\", "\\")
        if key ~= "" and path ~= "" then
            local probe = io.open(path, "rb")
            if probe then
                probe:close()
                stems[key] = path
            end
        end
    end
    return stems
end

local function buildTakeImportStemEntries(stemPaths)
    local sourcePaths = stemPaths or {}
    local stemSet = STEMS
    if type(C.resolveStemSetForPaths) == "function" then
        local resolved = C.resolveStemSetForPaths(sourcePaths)
        if type(resolved) == "table" then
            stemSet = resolved
        end
    end
    local entries = {}
    for _, stem in ipairs(stemSet or {}) do
        if stem.selected then
            local key = normalizeStemOutputKey(stem.name)
            local stemPath = sourcePaths[key] or sourcePaths[tostring(stem.name or ""):lower()]
            if stemPath then
                entries[#entries + 1] = { stem = stem, path = stemPath }
            end
        end
    end
    return entries
end

local function markSingleProgressMilestones(pct, stage)
    if not SW_TIMING then
        return
    end
    pct = tonumber(pct) or 0
    local td = C.progressState.timingDone or {}

    if pct > 0 and not td.first_progress then
        td.first_progress = true
        SW_TIMING.mark("single", "first_progress")
        recordTimingEvent("first_progress_seen", { percent = pct, stage = stage })
    end
    if pct >= 50 and not td.p50 then
        td.p50 = true
        SW_TIMING.mark("single", "progress_50")
        recordTimingEvent("progress_50_seen", { percent = pct, stage = stage })
    end
    if pct >= 87 and not td.p87 then
        td.p87 = true
        recordTimingEvent("progress_87_or_88_seen", { percent = pct, stage = stage })
    end
    if pct >= 90 and not td.p90 then
        td.p90 = true
        SW_TIMING.mark("single", "progress_90")
        recordTimingEvent("progress_90_or_92_seen", { percent = pct, stage = stage })
    end

    C.progressState.timingDone = td
end

local function refreshProgressActivityFromFiles()
    local now = os.time()
    local changed = false

    local stdoutSize = getFileSizeSafe(C.progressState.stdoutFile)
    if stdoutSize ~= (C.progressState.lastStdoutSize or -1) then
        C.progressState.lastStdoutSize = stdoutSize
        C.progressState.lastStdoutChangeAt = now
        changed = true
    end

    local logSize = getFileSizeSafe(C.progressState.logFile)
    if logSize ~= (C.progressState.lastLogSize or -1) then
        C.progressState.lastLogSize = logSize
        C.progressState.lastLogChangeAt = now
        changed = true
    end

    local donePath = (C.progressState.outputDir and C.progressState.outputDir ~= "")
        and (C.progressState.outputDir .. PATH_SEP .. "done.txt")
        or nil
    local doneSize = getFileSizeSafe(donePath)
    if doneSize ~= (C.progressState.lastDoneSize or -1) then
        C.progressState.lastDoneSize = doneSize
        C.progressState.lastDoneChangeAt = now
        changed = true
    end

    if changed then
        touchProgressActivity("file_update")
    end
end

-- Only for /bin/sh commands and generated POSIX scripts, never Windows parsers.
function WORKFLOW.quotePosixShellArg(value)
    local text = tostring(value or "")
    if text:find("%z") then
        error("POSIX workflow arguments cannot contain NUL bytes", 2)
    end
    return "'" .. text:gsub("'", "'\"'\"'") .. "'"
end

-- Keep a write failure sticky: a later successful close cannot validate a partial launcher.
function WORKFLOW.openPosixLauncher(path)
    local file = io.open(path, "w")
    if not file then return nil end
    local failed = nil
    return {
        write = function(_, ...)
            local ok, err = file:write(...)
            if not ok then failed = err or "launcher write failed" end
            return ok, err
        end,
        close = function()
            local ok, err = file:close()
            if failed then return nil, failed end
            return ok, err
        end,
    }
end

function WORKFLOW.failPosixLaunch(doneFile, exitCodeFile, reason)
    debugLog("POSIX launcher construction failed before dispatch: " .. tostring(reason))
    SW_LOG.writeExitCode(exitCodeFile, -1)
    local done = io.open(doneFile, "w")
    if done then done:write("ERROR\n"); done:close() end
    -- Second result: is the ERROR marker really readable? A stale or unwritable done.txt
    -- must never be mistaken for a published failure status.
    local published = false
    local check = io.open(doneFile, "r")
    if check then
        published = (check:read("*l") == "ERROR")
        check:close()
    end
    return false, published
end

function WORKFLOW.configure(ctx)
    for k, v in pairs(ctx) do C[k] = v end
end

function WORKFLOW.finishPlusRun(status, timingResult)
    local state = C.progressState
    if not state.plusRun then return end

    SW_LOG.writeCurrentProcessingState(state.runContext, status)
    SW_TIMING.endJob("single", timingResult or status)
    SW_TIMING.endRun(timingResult or status)
    state.runContext = nil
    state.plusRun = nil
    state.plusValidation, state.plusValidationResult, state.plusExitWait = nil, nil, nil
    state.workflowMode = ""
    state.workflowSource = ""
    state.requestedStage2Model = ""
    state.running = false
    state.timingDone = nil
    isProcessingActive = false
    if C.releaseActiveRunConfig then C.releaseActiveRunConfig() end
    if C.onPlusRunFinished then C.onPlusRunFinished(status) end
end

local function isDirectDrumKitRoute(runOptions)
    local workflowMode = tostring((runOptions and runOptions.workflowMode) or "")
    return workflowMode == "drumkit"
end

local function collectRuntimeDeviceIds()
    local ids = {}
    for _, dev in ipairs(RUNTIME_DEVICES or {}) do
        ids[#ids + 1] = tostring(dev and dev.id or "")
    end
    return ids
end

local function runtimeHasGpuDevice()
    for _, dev in ipairs(RUNTIME_DEVICES or {}) do
        local id = tostring(dev and dev.id or "")
        local typ = tostring(dev and dev.type or "")
        if typ == "cuda" or typ == "directml" or typ == "mps"
            or id:match("^cuda:%d+$") or id:match("^directml:%d+$") or id == "cuda" or id == "directml" or id == "mps" then
            return true
        end
    end
    return false
end

local function preflightNormalWorkflowDeviceRoute(runOptions)
    if isDirectDrumKitRoute(runOptions) then
        return true
    end
    if runOptions and runOptions.deviceIdentity then
        return true
    end

    local requestedUiDevice = (type(C.effectiveRunDevice) == "function" and C.effectiveRunDevice()) or SETTINGS.device or "auto"
    local workflowMode = tostring((runOptions and runOptions.workflowMode) or "")
    local workflowSource = tostring((runOptions and runOptions.workflowSource) or "")
    debugLog("workflow_mode=" .. workflowMode)
    debugLog("workflow_source=" .. workflowSource)
    debugLog("normal_workflow_device_ui=" .. tostring(SETTINGS.device or ""))
    debugLog("normal_workflow_device_snapshot=" .. tostring(requestedUiDevice))

    if type(C.refreshRuntimeDevicesForRun) == "function" then
        C.refreshRuntimeDevicesForRun(requestedUiDevice)
    end

    local liveIds = collectRuntimeDeviceIds()
    local liveIdsText = table.concat(liveIds, ",")
    local gpuAvailable = runtimeHasGpuDevice()
    debugLog("normal_workflow_live_device_ids=" .. liveIdsText)
    debugLog("normal_workflow_live_gpu_available=" .. (gpuAvailable and "yes" or "no"))

    local normalizedRequest = string.lower(tostring(requestedUiDevice or "auto"))
    -- Only explicit GPU requests are blocked on a CPU-only runtime; "auto" is
    -- allowed because it resolves to the best available device (GPU or CPU).
    if normalizedRequest ~= "" and normalizedRequest ~= "cpu" and normalizedRequest ~= "auto" and not gpuAvailable then
        debugLog("normal_workflow_fallback_reason=live_runtime_cpu_only")
        local msg =
            "Stem Split processing was stopped because the live Stem Split runtime reports CPU-only devices.\n\n"
            .. "Requested device: " .. tostring(requestedUiDevice) .. "\n"
            .. "Live runtime devices: " .. (liveIdsText ~= "" and liveIdsText or "auto,cpu") .. "\n\n"
            .. "This prevents a silent fallback to CPU.\n\n"
            .. "Direct Kit uses a separate Kit Split runtime and can still show GPU devices independently.\n\n"
            .. "If you want GPU processing for Stem Split, run STEMwerk-SETUP and repair/rebuild the Stem Split runtime."
        C.showMessage("Runtime Device Unavailable", msg, "error", false)
        return false
    end

    return true
end

local function snapshotActiveTakePlaybackState(item)
    if not item or not reaper.ValidatePtr(item, "MediaItem*") then
        return nil
    end
    local take = reaper.GetActiveTake(item)
    if not take or not reaper.ValidatePtr(take, "MediaItem_Take*") then
        return nil
    end

    local playrate = tonumber(reaper.GetMediaItemTakeInfo_Value(take, "D_PLAYRATE")) or 1.0
    if playrate < 0.0001 then
        playrate = 1.0
    end

    local pitch = tonumber(reaper.GetMediaItemTakeInfo_Value(take, "D_PITCH")) or 0.0
    local preservePitch = tonumber(reaper.GetMediaItemTakeInfo_Value(take, "B_PPITCH")) or 0
    if preservePitch ~= 0 then preservePitch = 1 else preservePitch = 0 end

    return {
        playrate = playrate,
        pitch = pitch,
        preservePitch = preservePitch
    }
end

local function applyPlaybackStateToTake(take, playbackState)
    if not take or not reaper.ValidatePtr(take, "MediaItem_Take*") then
        return
    end
    if not playbackState then
        return
    end

    local source = reaper.GetMediaItemTake_Source(take)
    local sourceLen = nil
    if source and reaper.GetMediaSourceLength then
        local len, lengthIsQN = reaper.GetMediaSourceLength(source)
        if not lengthIsQN then
            sourceLen = tonumber(len)
        end
    end

    local itemLen = nil
    local item = reaper.GetMediaItemTake_Item and reaper.GetMediaItemTake_Item(take) or nil
    if item and reaper.ValidatePtr(item, "MediaItem*") then
        itemLen = tonumber(reaper.GetMediaItemInfo_Value(item, "D_LENGTH"))
    end

    -- Imported stem WAVs are usually already baked in project-time.
    -- Only transfer playback-state when source duration matches the expected
    -- pre-baked length (itemLen * playrate), otherwise we would double-stretch.
    if sourceLen and itemLen and itemLen > 0 then
        local expected = itemLen * (playbackState.playrate or 1.0)
        local tolerance = math.max(0.01, expected * 0.01)
        if math.abs(sourceLen - expected) > tolerance then
            return
        end
    end

    reaper.SetMediaItemTakeInfo_Value(take, "D_PLAYRATE", playbackState.playrate or 1.0)
    reaper.SetMediaItemTakeInfo_Value(take, "D_PITCH", playbackState.pitch or 0.0)
    reaper.SetMediaItemTakeInfo_Value(take, "B_PPITCH", playbackState.preservePitch or 0)
end

function WORKFLOW.updateProgressFromFile()
    if not C.progressState.stdoutFile or C.progressState.stdoutFile == "" then return end
    local f = io.open(C.progressState.stdoutFile, "r")
    if not f then return end

    local lastProgress = nil
    local plusRun = C.progressState.plusRun
    local peakPercent = 0
    for line in f:lines() do
        local percent, stage = line:match("PROGRESS:(%d+):(.+)")
        if percent then
            local pct = tonumber(percent) or 0
            if plusRun then peakPercent = math.max(peakPercent, math.min(100, pct)) end
            lastProgress = { percent = pct, stage = stage }
            -- Record milestones at the first observed threshold crossing, using
            -- the actual line values (e.g. 92/Writing stems) instead of a later 100/Complete fallback.
            markSingleProgressMilestones(pct, stage)
        end
    end
    f:close()

    if lastProgress then
        local prevPercent = tonumber(C.progressState.percent) or 0
        local prevRawPercent = C.progressState.rawPercent
        local prevStage = tostring(C.progressState.rawStage or C.progressState.stage or "")
        local workflowSource = tostring(C.progressState.workflowSource or "")
        -- The drum workflows emit STAGE-LOCAL percentages: Kit Split stage 2 and
        -- Direct Kit both restart their own counter, so painting them straight
        -- onto the overall bar makes it jump backwards. Reuse the very same
        -- normalizer the multi-item queue already applies so both paths agree.
        -- The raw value is kept for diagnostics and milestone reporting.
        C.progressState.rawPercent = lastProgress.percent
        C.progressState.rawStage = lastProgress.stage
        C.progressState.counter = C.parseWorkCounter and C.parseWorkCounter(lastProgress.stage) or nil
        C.progressState.stageIndex = C.resolveStageIndex and C.resolveStageIndex({
            workflowSource = workflowSource,
            workflowMode = plusRun and plusRun.workflowMode or C.progressState.workflowMode,
            rawStage = lastProgress.stage,
            counter = C.progressState.counter,
            rawPercent = lastProgress.percent,
        }) or nil
        if C.observeCounterEta then
            C.progressState.counterEta = C.observeCounterEta(
                C.progressState, C.progressState.counter, uiNow())
        end
        if type(C.normalizeProgressPercent) == "function"
            and (workflowSource == "dks_extract" or workflowSource == "dks_direct") then
            C.progressState.percent = C.normalizeProgressPercent(
                lastProgress.percent,
                lastProgress.stage,
                workflowSource,
                prevPercent
            )
        else
            C.progressState.percent = lastProgress.percent
        end
        C.progressState.stage = lastProgress.stage
        if plusRun then
            C.progressState.percent = math.max(prevPercent, peakPercent)
            C.progressState.stage = DEREVERB_WORKFLOW.plusProgressLabel(
                plusRun.workflowMode, C.progressState.percent, C.T, lastProgress.stage)
        end
        if lastProgress.percent ~= prevRawPercent or tostring(lastProgress.stage or "") ~= prevStage then
            touchProgressActivity("progress_update")
        end
    end
end

-- Check if separation process is done (check for done.txt marker file)
function WORKFLOW.checkSeparationDone()
    if not C.progressState.outputDir or C.progressState.outputDir == "" then
        return false
    end
    -- Check for done marker file
    local doneFile = io.open(C.progressState.outputDir .. PATH_SEP .. "done.txt", "r")
    if doneFile then
        doneFile:close()
        return true
    end
    -- Progress can reach 100 before launcher-owned terminal files are flushed.
    -- Treat as done only when exit_code.txt exists as a terminal marker.
    if (tonumber(C.progressState.percent) or 0) >= 100 then
        local exitFile = io.open(C.progressState.outputDir .. PATH_SEP .. "exit_code.txt", "r")
        if exitFile then
            exitFile:close()
            return true
        end
    end
    return false
end

-- Start separation process in background (Windows)
function WORKFLOW.startSeparationProcess(inputFile, outputDir, model, runOptions, queueJob)
        append_diag_log("[workflow] start")
        append_diag_log("[workflow] outputDir=" .. tostring(outputDir))
        append_diag_log("[workflow] stdoutFile=" .. tostring(outputDir .. PATH_SEP .. "stdout.txt"))
        append_diag_log("[workflow] separationLogFile=" .. tostring(outputDir .. PATH_SEP .. "separation_log.txt"))
    C.refreshPythonPathFromExtState()
    local trustedWindowsRuntime = nil
    if OS == "Windows" then
        trustedWindowsRuntime = getTrustedWindowsRuntimeState()
        applyTrustedWindowsRuntimeState(trustedWindowsRuntime)
    end
    local logFile = outputDir .. PATH_SEP .. "separation_log.txt"
    local stdoutFile = outputDir .. PATH_SEP .. "stdout.txt"
    local doneFile = outputDir .. PATH_SEP .. "done.txt"
    local pidFile = outputDir .. PATH_SEP .. "pid.txt"
    local exitCodeFile = outputDir .. PATH_SEP .. "exit_code.txt"
    local plus = runOptions and runOptions.deviceIdentity

    local function failPlusLaunch(message)
        debugLog(message)
        SW_LOG.logExecResult("plus_worker_start_failed", -1, message)
        local log = io.open(logFile, "a")
        if log then log:write(message .. "\n"); log:close() end
        SW_LOG.writeExitCode(exitCodeFile, -1)
        local done = io.open(doneFile, "w")
        if done then done:write("ERROR\n"); done:close() end
        return false, message
    end

    debugLog("startSeparationProcess")
    debugLog("  inputFile=" .. tostring(inputFile))
    debugLog("  outputDir=" .. tostring(outputDir))
    debugLog("  model=" .. tostring(model))
    debugLog("  python=" .. tostring(PYTHON_PATH))
    debugLog("  separator=" .. tostring(SEPARATOR_SCRIPT))
    debugLog("  [LOG] outputDir=" .. tostring(outputDir))
    debugLog("  [LOG] stdoutFile=" .. tostring(stdoutFile))
    debugLog("  [LOG] separationLogFile=" .. tostring(logFile))

    -- Queue launches use a private state. Only the single-item window consumes this setup.
    local launchState = queueJob and {} or C.progressState
    launchState.outputDir = outputDir
    launchState.stdoutFile = stdoutFile
    launchState.logFile = logFile
    launchState.pidFile = pidFile
    launchState.exitCodeFile = exitCodeFile
    launchState.percent = 0
    launchState.rawPercent = nil
    launchState.rawStage = nil
    launchState.stageIndex = nil
    launchState._observedModel = nil
    launchState.counter = nil
    launchState.counterEta = nil
    launchState.counterEtaId = nil
    launchState.counterEtaCount = nil
    launchState.counterEtaAt = nil
    launchState.stage = C.T("progress_starting_backend") or "Starting backend..."
    launchState.startTime = os.time()
    launchState._deviceId = nil
    launchState._deviceName = nil
    launchState._cpuDeviceName = nil
    launchState._runtimeSelected = nil
    launchState._normalizedDeviceRequest = nil
    launchState._backendRuntime = nil
    launchState._previewRuntime = nil
    launchState._previewDeviceName = nil
    launchState._effectiveDevice = nil
    launchState._drumsepHelperDeviceArg = nil
    launchState._runtimeGpuCapable = nil
    launchState._runtimeDeviceNames = nil
    launchState._stage1Runtime = nil
    launchState._stage1Device = nil
    launchState._stage1DeviceName = nil
    launchState._stage2Status = nil
    launchState._stage2Runtime = nil
    launchState._stage2Device = nil
    launchState._stage2DeviceName = nil
    launchState._stage1FallbackReason = nil
    launchState._deviceInfoLastAt = nil
    launchState.lastActivityAt = launchState.startTime
    launchState.lastActivityReason = "process_start"
    launchState.lastStdoutSize = getFileSizeSafe(stdoutFile)
    launchState.lastLogSize = getFileSizeSafe(logFile)
    launchState.lastDoneSize = getFileSizeSafe(doneFile)
    launchState.lastStdoutChangeAt = launchState.startTime
    launchState.lastLogChangeAt = launchState.startTime
    launchState.lastDoneChangeAt = launchState.startTime
    launchState.cancelRequested = false
    launchState.timingDone = {}
    if SW_TIMING then SW_TIMING.mark(queueJob and queueJob.index or "single", "process_launch") end
    launchState.execLogPath = SW_LOG.getLogPath()
    local execLogPath = launchState.execLogPath or SW_LOG.getLogPath()
    -- Queue-launched Plus jobs carry their own stable job identity; the
    -- single-item path keeps "single".
    local jobTag = queueJob and queueJob.jobId or "single"
    local runCtx = queueJob and queueJob.runContext or launchState.runContext
    local runIdArg = (runCtx and runCtx.run_id) or ""
    local jobIdArg = jobTag
    local runDirNameArg = (runCtx and runCtx.run_dir_name) or ""
    local runStartedUtcArg = (runCtx and runCtx.started_utc) or ""

    -- Preflight checks so failures show up clearly in logs/UI.
    local function fileExistsLocal(p)
        if not p then return false end
        local f = io.open(p, "r")
        if f then f:close(); return true end
        return false
    end
    local function fileSizeBytes(p)
        if not p then return -1 end
        local f = io.open(p, "rb")
        if not f then return -1 end
        local sz = f:seek("end")
        f:close()
        return tonumber(sz) or -1
    end

    if not fileExistsLocal(inputFile) then
        local msg = "Input file missing: " .. tostring(inputFile)
        if plus then return failPlusLaunch(msg) end
        debugLog(msg)
        SW_LOG.logExecResult("preflight: missing input", -1, msg)
        local lf = io.open(logFile, "w")
        if lf then lf:write(msg .. "\n"); lf:close() end
        local df = io.open(doneFile, "w")
        if df then df:write("DONE\n"); df:close() end
        SW_LOG.writeExitCode(exitCodeFile, -1)
        return
    end
    local inSz = fileSizeBytes(inputFile)
    if not inSz or inSz <= 1024 then
        local msg = "Input WAV is empty (0 samples): " .. tostring(inputFile)
        if plus then return failPlusLaunch(msg) end
        debugLog(msg)
        SW_LOG.logExecResult("preflight: empty input", -1, msg)
        local lf = io.open(logFile, "w")
        if lf then
            lf:write(msg .. "\n")
            lf:write("Hint: make a longer time selection / ensure selection overlaps items.\n")
            lf:close()
        end
        local df = io.open(doneFile, "w")
        if df then df:write("DONE\n"); df:close() end
        SW_LOG.writeExitCode(exitCodeFile, -1)
        return
    end
    if not trustedWindowsRuntime then
        local pythonAvailable = false
        if C.isAbsolutePath(PYTHON_PATH) then
            pythonAvailable = fileExistsLocal(PYTHON_PATH)
        else
            pythonAvailable = C.canRunPython(PYTHON_PATH)
        end

        if not pythonAvailable then
            local msg =
                "Python not found at: " .. tostring(PYTHON_PATH) .. "\n\n"
                .. "Run STEMwerk-SETUP.lua to repair the runtime."
            if plus then return failPlusLaunch(msg) end
            debugLog(msg)
            SW_LOG.logExecResult("preflight: python missing", -1, msg)
            local lf = io.open(logFile, "w")
            if lf then lf:write(msg .. "\n"); lf:close() end
            local df = io.open(doneFile, "w")
            if df then df:write("DONE\n"); df:close() end
            SW_LOG.writeExitCode(exitCodeFile, -1)
            return
        end
        local numpyOk, numpyErr = checkNumpyCompat(PYTHON_PATH)
        if not numpyOk then
            local msg =
                "NumPy compatibility issue.\n\n"
                .. tostring(numpyErr or "Unknown error") .. "\n\n"
                .. "Fix (command):\n"
                .. "  " .. tostring(PYTHON_PATH) .. " -m pip install \"numpy<2.4\""
            if plus then return failPlusLaunch(msg) end
            debugLog(msg)
            SW_LOG.logExecResult("preflight: numpy incompatible", -1, msg)
            local lf = io.open(logFile, "w")
            if lf then lf:write(msg .. "\n"); lf:close() end
            local df = io.open(doneFile, "w")
            if df then df:write("DONE\n"); df:close() end
            SW_LOG.writeExitCode(exitCodeFile, -1)
            if reaper and reaper.ShowMessageBox then
                reaper.ShowMessageBox(msg, "Missing Dependency", 0)
            end
            return false
        end
        if (not runOptions or runOptions.workflowMode ~= "vocals_hq") and not canRunFfmpeg() then
            if plus then return failPlusLaunch("FFmpeg is unavailable in the managed runtime.") end
            if type(C.verifyDependenciesReadyForProcessing) ~= "function" or not C.verifyDependenciesReadyForProcessing() then
                return false
            end
        end
    end
    if not fileExistsLocal(SEPARATOR_SCRIPT) then
        local msg = "Separator script not found at: " .. tostring(SEPARATOR_SCRIPT)
        if plus then return failPlusLaunch(msg) end
        debugLog(msg)
        SW_LOG.logExecResult("preflight: separator missing", -1, msg)
        local lf = io.open(logFile, "w")
        if lf then lf:write(msg .. "\n"); lf:close() end
        local df = io.open(doneFile, "w")
        if df then df:write("DONE\n"); df:close() end
        SW_LOG.writeExitCode(exitCodeFile, -1)
        return
    end

    if OS == "Windows" then
        -- Create empty progress/log files (Python writes to these directly)
        local sf = io.open(stdoutFile, "w")
        if sf then sf:close() end
        local lf = io.open(logFile, "w")
        if lf then lf:close() end

        -- Launch Python hidden WITHOUT a .bat/.cmd (prevents console windows).
        -- Use WMI Win32_Process.Create to get a PID for proper cancel.
        local requestedDeviceArg = (type(C.effectiveRunDevice) == "function" and C.effectiveRunDevice()) or SETTINGS.device or "auto"
        local adapterIdentity = tostring((runOptions and runOptions.deviceIdentity) or "")
        local deviceArg = adapterIdentity ~= "" and runOptions.device or normalizeRequestedDeviceForRuntime(requestedDeviceArg)
        local workflowModeArg = tostring((runOptions and runOptions.workflowMode) or "")
        local workflowSourceArg = tostring((runOptions and runOptions.workflowSource) or "")
        debugLog("ui_device_selected_before_run=" .. tostring(requestedDeviceArg))
        debugLog("backend_device_arg=" .. tostring(deviceArg))
        if not isDirectDrumKitRoute(runOptions) then
            debugLog("normal_workflow_command_device=" .. tostring(deviceArg))
        end
        local requestedStage2ModelArg = tostring((runOptions and runOptions.requestedStage2Model) or "")
        local commandValues = {
            PYTHON_PATH, SEPARATOR_SCRIPT, inputFile, outputDir, model, deviceArg,
            workflowModeArg, workflowSourceArg, requestedStage2ModelArg, adapterIdentity,
        }
        for _, value in ipairs(commandValues) do
            if not C.quoteArg(value) then
                local reason = "Invalid Windows process argument; separation was not started"
                if plus then return failPlusLaunch(reason) end
                debugLog(reason)
                SW_LOG.writeExitCode(exitCodeFile, -1)
                local df = io.open(doneFile, "w")
                if df then df:write("ERROR\n"); df:close() end
                return false
            end
        end
        local pythonCmd = string.format(
            '%s -u %s %s %s --model %s --device %s',
            C.quoteArg(PYTHON_PATH),
            C.quoteArg(SEPARATOR_SCRIPT),
            C.quoteArg(inputFile),
            C.quoteArg(outputDir),
            C.quoteArg(model),
            C.quoteArg(deviceArg)
        )
        if workflowModeArg ~= "" then
            pythonCmd = pythonCmd .. " --workflow-mode " .. C.quoteArg(workflowModeArg)
        end
        if adapterIdentity ~= "" then
            pythonCmd = pythonCmd .. " --expected-workflow-adapter " .. C.quoteArg(adapterIdentity)
        end
        if workflowSourceArg ~= "" then
            pythonCmd = pythonCmd .. " --workflow-source " .. C.quoteArg(workflowSourceArg)
        end
        if requestedStage2ModelArg ~= "" then
            pythonCmd = pythonCmd .. " --requested-stage2-model " .. C.quoteArg(requestedStage2ModelArg)
        end
        launchState.lastCmd = pythonCmd
        SW_LOG.logExecResult("LAUNCH: " .. pythonCmd, nil, "")
        if tostring(deviceArg) ~= tostring(requestedDeviceArg) then
            debugLog("  device=" .. tostring(requestedDeviceArg) .. " -> normalized to " .. tostring(deviceArg))
        else
            debugLog("  device=" .. tostring(deviceArg))
        end

        local launcher, err = C.writeWindowsProcessLauncher({
            pythonPath = PYTHON_PATH,
            runIdVariable = "STEMWERK_RUN_ID",
            pythonPathCleanup = "Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;",
            processStart = "Start-Process -FilePath $py -ArgumentList $args",
            separatorScript = SEPARATOR_SCRIPT,
            inputFile = inputFile,
            outputDir = outputDir,
            model = model,
            device = deviceArg,
            workflowMode = workflowModeArg,
            workflowSource = workflowSourceArg,
            requestedStage2Model = requestedStage2ModelArg,
            expectedWorkflowAdapter = adapterIdentity,
            stdoutFile = stdoutFile,
            stderrFile = logFile,
            pidFile = pidFile,
            doneFile = doneFile,
            exitCodeFile = exitCodeFile,
            execLogPath = execLogPath,
            jobTag = jobTag,
            runId = runIdArg,
            jobId = jobIdArg,
            runDirName = runDirNameArg,
            runStartedUtc = runStartedUtcArg,
            psPath = outputDir .. PATH_SEP .. "run_hidden.ps1",
            vbsPath = outputDir .. PATH_SEP .. "run_hidden.vbs",
        })
        if not launcher then
            local reason = "Windows launcher creation failed: " .. tostring(err)
            if plus then return failPlusLaunch(reason) end
            debugLog(reason)
            SW_LOG.writeExitCode(exitCodeFile, -1)
            local df = io.open(doneFile, "w")
            if df then df:write("ERROR\n"); df:close() end
            return false
        end
        if reaper.ExecProcess then
            debugLog('Calling reaper.ExecProcess: ' .. launcher.command)
            local dispatch = reaper.ExecProcess(launcher.command, -1)
            if plus and dispatch == nil then
                return failPlusLaunch("Windows launcher dispatch failed.")
            end
        else
            if plus then return failPlusLaunch("Windows launcher dispatch unavailable.") end
            debugLog("Windows launcher dispatch unavailable")
            SW_LOG.writeExitCode(exitCodeFile, -1)
            local df = io.open(doneFile, "w")
            if df then df:write("ERROR\n"); df:close() end
            return false
        end
    else
        -- Unix: run in background so REAPER stays responsive and the progress window can update.
        -- Launch a tiny sh script that starts the Python worker in the background, writes a pid.txt,
        -- and writes done.txt only when the worker exits successfully.
        local requestedDeviceArg = tostring((type(C.effectiveRunDevice) == "function" and C.effectiveRunDevice()) or SETTINGS.device or "auto")
        local adapterIdentity = tostring((runOptions and runOptions.deviceIdentity) or "")
        local deviceArg = adapterIdentity ~= "" and runOptions.device or normalizeRequestedDeviceForRuntime(requestedDeviceArg)
        local modelArg  = tostring(model or SETTINGS.model or "htdemucs")
        local workflowModeArg = tostring((runOptions and runOptions.workflowMode) or "")
        local workflowSourceArg = tostring((runOptions and runOptions.workflowSource) or "")
        debugLog("ui_device_selected_before_run=" .. tostring(requestedDeviceArg))
        debugLog("backend_device_arg=" .. tostring(deviceArg))
        if not isDirectDrumKitRoute(runOptions) then
            debugLog("normal_workflow_command_device=" .. tostring(deviceArg))
        end
        local requestedStage2ModelArg = tostring((runOptions and runOptions.requestedStage2Model) or "")
        local pythonCmd = string.format(
            '%s -u %s %s %s --model %s --device %s',
            WORKFLOW.quotePosixShellArg(PYTHON_PATH),
            WORKFLOW.quotePosixShellArg(SEPARATOR_SCRIPT),
            WORKFLOW.quotePosixShellArg(inputFile),
            WORKFLOW.quotePosixShellArg(outputDir),
            WORKFLOW.quotePosixShellArg(modelArg),
            WORKFLOW.quotePosixShellArg(deviceArg)
        )
        if workflowModeArg ~= "" then
            pythonCmd = pythonCmd .. " --workflow-mode " .. WORKFLOW.quotePosixShellArg(workflowModeArg)
        end
        if adapterIdentity ~= "" then
            pythonCmd = pythonCmd .. " --expected-workflow-adapter " .. WORKFLOW.quotePosixShellArg(adapterIdentity)
        end
        if workflowSourceArg ~= "" then
            pythonCmd = pythonCmd .. " --workflow-source " .. WORKFLOW.quotePosixShellArg(workflowSourceArg)
        end
        if requestedStage2ModelArg ~= "" then
            pythonCmd = pythonCmd .. " --requested-stage2-model " .. WORKFLOW.quotePosixShellArg(requestedStage2ModelArg)
        end
        launchState.lastCmd = pythonCmd
        SW_LOG.logExecResult("LAUNCH: " .. pythonCmd, nil, "")
        if tostring(deviceArg) ~= tostring(requestedDeviceArg) then
            debugLog("  device=" .. tostring(requestedDeviceArg) .. " -> normalized to " .. tostring(deviceArg))
        end

        -- Create empty progress/log files (Python writes to these directly)
        local sf = io.open(stdoutFile, "w")
        if sf then sf:close() end
        local lf = io.open(logFile, "w")
        if lf then lf:close() end

        -- Same gfx1031 ROCm decision as the multi-track launcher in STEMwerk.lua;
        -- the single-item worker must receive it in its own environment.
        local gfx1031OverrideValue, gfx1031OverrideSource, gfx1031OverrideDetail
        if adapterIdentity == "" then
            gfx1031OverrideValue, gfx1031OverrideSource, gfx1031OverrideDetail = resolveGfx1031RocmOverrideEnv()
        end
        local gfx1031ExportSource = gfx1031OverrideSource and gfx1031OverrideSource ~= "not_linux"
            and gfx1031OverrideSource ~= "not_applicable"

        local launcherPath = outputDir .. PATH_SEP .. "run_bg.sh"
        local script = WORKFLOW.openPosixLauncher(launcherPath)
        if script then
              script:write("#!/bin/sh\n")
              script:write("PY=" .. WORKFLOW.quotePosixShellArg(PYTHON_PATH) .. "\n")
              script:write("SEP=" .. WORKFLOW.quotePosixShellArg(SEPARATOR_SCRIPT) .. "\n")
            if OS == "macOS" then
                local getExt = C.getExtStateValue
                local ffmpegPath = FFMPEG_PATH
                if (not ffmpegPath or ffmpegPath == "") and type(getExt) == "function" then
                    ffmpegPath = getExt("ffmpegPath") or getExt("FFMPEG_PATH")
                end
                if ffmpegPath and ffmpegPath ~= "" then
                    script:write("FFMPEG_PATH=" .. WORKFLOW.quotePosixShellArg(ffmpegPath) .. "\n")
                    script:write("IMAGEIO_FFMPEG_EXE=" .. WORKFLOW.quotePosixShellArg(ffmpegPath) .. "\n")
                    script:write("export FFMPEG_PATH IMAGEIO_FFMPEG_EXE\n")
                    script:write("FFMPEG_DIR=$(dirname \"$FFMPEG_PATH\")\n")
                    script:write("PATH=\"$FFMPEG_DIR:${PATH}\"\n")
                    script:write("export PATH\n")
                end
            end
            do
            script:write("IN=" .. WORKFLOW.quotePosixShellArg(inputFile) .. "\n")
            script:write("OUT=" .. WORKFLOW.quotePosixShellArg(outputDir) .. "\n")
            script:write("STEMWERK_PROCESSING_MAY_DOWNLOAD=no\n")
            script:write("STEMWERK_RUN_ID=" .. WORKFLOW.quotePosixShellArg(runIdArg) .. "\n")
            script:write("STEMWERK_JOB_ID=" .. WORKFLOW.quotePosixShellArg(jobIdArg) .. "\n")
            script:write("STEMWERK_RUN_DIR_NAME=" .. WORKFLOW.quotePosixShellArg(runDirNameArg) .. "\n")
            script:write("STEMWERK_RUN_STARTED_UTC=" .. WORKFLOW.quotePosixShellArg(runStartedUtcArg) .. "\n")
            script:write("export STEMWERK_PROCESSING_MAY_DOWNLOAD STEMWERK_RUN_ID STEMWERK_JOB_ID STEMWERK_RUN_DIR_NAME STEMWERK_RUN_STARTED_UTC\n")
            script:write("unset PYTHONPATH PYTHONHOME\n")
            script:write("MODEL=" .. WORKFLOW.quotePosixShellArg(modelArg) .. "\n")
            script:write("DEVICE=" .. WORKFLOW.quotePosixShellArg(deviceArg) .. "\n")
            script:write("WORKFLOW_MODE=" .. WORKFLOW.quotePosixShellArg(workflowModeArg) .. "\n")
            script:write("WORKFLOW_SOURCE=" .. WORKFLOW.quotePosixShellArg(workflowSourceArg) .. "\n")
            script:write("REQUESTED_STAGE2_MODEL=" .. WORKFLOW.quotePosixShellArg(requestedStage2ModelArg) .. "\n")
            script:write("WORKFLOW_ADAPTER=" .. WORKFLOW.quotePosixShellArg(adapterIdentity) .. "\n")
            script:write("STDOUT=" .. WORKFLOW.quotePosixShellArg(stdoutFile) .. "\n")
            script:write("STDERR=" .. WORKFLOW.quotePosixShellArg(logFile) .. "\n")
            script:write("DONE=" .. WORKFLOW.quotePosixShellArg(doneFile) .. "\n")
            script:write("PIDFILE=" .. WORKFLOW.quotePosixShellArg(pidFile) .. "\n")
            script:write("EXITCODE=" .. WORKFLOW.quotePosixShellArg(exitCodeFile) .. "\n")
            script:write("PY_SITE=$(\"$PY\" -c \"import sysconfig; print(sysconfig.get_paths().get('purelib',''))\")\n")
            script:write("if [ -n \"$PY_SITE\" ]; then\n")
            script:write("  for d in \"$PY_SITE\"/nvidia/*/lib \"$PY_SITE\"/nvidia/*/lib64; do\n")
            script:write("    if [ -d \"$d\" ]; then\n")
            script:write("      case \":$LD_LIBRARY_PATH:\" in\n")
            script:write("        *\":$d:\"*) ;;\n")
            script:write("        *) LD_LIBRARY_PATH=\"${LD_LIBRARY_PATH:+$LD_LIBRARY_PATH:}$d\" ;;\n")
            script:write("      esac\n")
            script:write("    fi\n")
            script:write("  done\n")
            script:write("  export LD_LIBRARY_PATH\n")
            script:write("fi\n")
            if gfx1031OverrideValue or gfx1031ExportSource then
                if gfx1031OverrideValue then
                    script:write("HSA_OVERRIDE_GFX_VERSION=" .. WORKFLOW.quotePosixShellArg(gfx1031OverrideValue) .. "\n")
                    script:write("export HSA_OVERRIDE_GFX_VERSION\n")
                end
                script:write("STEMWERK_GFX1031_OVERRIDE_SOURCE=" .. WORKFLOW.quotePosixShellArg(tostring(gfx1031OverrideSource or "")) .. "\n")
                script:write("STEMWERK_GFX1031_DETECTION_DETAIL=" .. WORKFLOW.quotePosixShellArg(tostring(gfx1031OverrideDetail or "")) .. "\n")
                script:write("export STEMWERK_GFX1031_OVERRIDE_SOURCE STEMWERK_GFX1031_DETECTION_DETAIL\n")
            end
            script:write("(\n")
            script:write('  set -- "$PY" -u "$SEP" "$IN" "$OUT" --model "$MODEL" --device "$DEVICE"\n')
            script:write('  if [ -n "$WORKFLOW_MODE" ]; then set -- "$@" --workflow-mode "$WORKFLOW_MODE"; fi\n')
            script:write('  if [ -n "$WORKFLOW_ADAPTER" ]; then set -- "$@" --expected-workflow-adapter "$WORKFLOW_ADAPTER"; fi\n')
            script:write('  if [ -n "$WORKFLOW_SOURCE" ]; then set -- "$@" --workflow-source "$WORKFLOW_SOURCE"; fi\n')
            script:write('  if [ -n "$REQUESTED_STAGE2_MODEL" ]; then set -- "$@" --requested-stage2-model "$REQUESTED_STAGE2_MODEL"; fi\n')
            script:write('  "$@" >"$STDOUT" 2>"$STDERR" &\n')
            script:write('  worker_pid=$!\n')
            script:write('  echo "$worker_pid" > "$PIDFILE"\n')
            script:write('  wait "$worker_pid"\n')
            script:write("  rc=$?\n")
            script:write('  echo "$rc" > "$EXITCODE"\n')
            script:write('  if [ "$rc" -eq 0 ]; then\n')
            script:write('    echo DONE > "$DONE"\n')
            script:write('  else\n')
            script:write('    echo "EXIT:$rc" >> "$STDERR"\n')
            script:write('    echo ERROR > "$DONE"\n')
            script:write('  fi\n')
            script:write(") &\n")
            local closed, closeError = script:close()
            if not closed then
                if plus then return failPlusLaunch("Could not write the background launcher: " .. tostring(closeError)) end
                -- Never dispatch a partial launcher. A bare return lets the progress loop consume the
                -- published ERROR marker and show the failure; false (already reported) is only for
                -- the case where no terminal status could be published, so report it here.
                local _, published = WORKFLOW.failPosixLaunch(doneFile, exitCodeFile, closeError)
                if published then return end
                C.showMessage("Separation Failed",
                    "The background launcher could not be created, so no separation was started.\n\n"
                    .. "Reason: " .. tostring(closeError)
                    .. "\nFolder: " .. tostring(outputDir)
                    .. "\nDebug log: " .. tostring(launchState.execLogPath or SW_LOG.getLogPath())
                    .. "\n\nThe source audio was not changed.", "error", false)
                return false
            end

            local cmd = "/bin/sh " .. WORKFLOW.quotePosixShellArg(launcherPath) .. C.suppressStderr()
            debugLog("Executing (background) launcher: " .. cmd)
            local ok, _, code = os.execute(cmd)
            if plus and ok ~= true and ok ~= 0 then
                return failPlusLaunch("Background launcher dispatch failed (exit " .. tostring(code or ok) .. ").")
            end
            end
        else
            if plus then return failPlusLaunch("Could not open the background launcher: " .. launcherPath) end
            -- If we couldn't write the launcher, fall back to a direct foreground run (old behavior).
            local extraArgs = ""
            if workflowModeArg ~= "" then
                extraArgs = extraArgs .. " --workflow-mode " .. WORKFLOW.quotePosixShellArg(workflowModeArg)
            end
            if workflowSourceArg ~= "" then
                extraArgs = extraArgs .. " --workflow-source " .. WORKFLOW.quotePosixShellArg(workflowSourceArg)
            end
            if adapterIdentity ~= "" then
                extraArgs = extraArgs .. " --expected-workflow-adapter " .. WORKFLOW.quotePosixShellArg(adapterIdentity)
            end
            if requestedStage2ModelArg ~= "" then
                extraArgs = extraArgs .. " --requested-stage2-model " .. WORKFLOW.quotePosixShellArg(requestedStage2ModelArg)
            end
            local gfx1031OverridePrefix = ""
            if gfx1031OverrideValue then
                gfx1031OverridePrefix = "HSA_OVERRIDE_GFX_VERSION=" .. WORKFLOW.quotePosixShellArg(gfx1031OverrideValue) .. " "
            end
            if gfx1031OverrideValue or gfx1031ExportSource then
                gfx1031OverridePrefix = gfx1031OverridePrefix
                    .. "STEMWERK_GFX1031_OVERRIDE_SOURCE=" .. WORKFLOW.quotePosixShellArg(tostring(gfx1031OverrideSource or "")) .. " "
                    .. "STEMWERK_GFX1031_DETECTION_DETAIL=" .. WORKFLOW.quotePosixShellArg(tostring(gfx1031OverrideDetail or "")) .. " "
            end
            local cmd = gfx1031OverridePrefix .. string.format(
                'STEMWERK_PROCESSING_MAY_DOWNLOAD=no STEMWERK_RUN_ID=%s STEMWERK_JOB_ID=%s STEMWERK_RUN_DIR_NAME=%s STEMWERK_RUN_STARTED_UTC=%s %s -u %s %s %s --model %s --device %s%s >%s 2>%s && echo DONE > %s',
                WORKFLOW.quotePosixShellArg(runIdArg),
                WORKFLOW.quotePosixShellArg(jobIdArg),
                WORKFLOW.quotePosixShellArg(runDirNameArg),
                WORKFLOW.quotePosixShellArg(runStartedUtcArg),
                WORKFLOW.quotePosixShellArg(PYTHON_PATH),
                WORKFLOW.quotePosixShellArg(SEPARATOR_SCRIPT),
                WORKFLOW.quotePosixShellArg(inputFile),
                WORKFLOW.quotePosixShellArg(outputDir),
                WORKFLOW.quotePosixShellArg(modelArg),
                WORKFLOW.quotePosixShellArg(deviceArg),
                extraArgs,
                WORKFLOW.quotePosixShellArg(stdoutFile),
                WORKFLOW.quotePosixShellArg(logFile),
                WORKFLOW.quotePosixShellArg(doneFile)
            )
            debugLog("Unix launcher write failed; executing (foreground) command: " .. cmd)
            local ok, _, code = os.execute(cmd)
            local rc = (ok == true or ok == 0) and 0 or (code or 1)
            SW_LOG.writeExitCode(exitCodeFile, rc)
            debugLog("Command finished with rc=" .. tostring(rc))
        end
    end
    return true
end

-- Progress loop with UI
function WORKFLOW.progressLoop()
    local loopNow = uiNow()
    refreshProgressActivityFromFiles()
    local cancelClicked = false

    local state = C.progressState
    if not state.plusValidation and not state.plusValidationResult and loopNow >= (state.nextPollAt or 0) then
        C.progressState.nextPollAt = loopNow + UI_PACING.progressPollInterval
        if C.endRunThatNeverStarted then
            C.endRunThatNeverStarted({ startTime = state.startTime, pidFile = state.pidFile, logFile = state.logFile,
                exitCodeFile = state.exitCodeFile, doneFile = tostring(state.outputDir) .. PATH_SEP .. "done.txt" })
        end
        local prevPercent = C.progressState.percent or 0
        WORKFLOW.updateProgressFromFile()
        if prevPercent < 87 and C.progressState.percent >= 87 then
            debugLog("[LOG] Progress reached ~87% (" .. tostring(C.progressState.percent) .. ") stage=" .. tostring(C.progressState.stage))
        end
    end

    if loopNow >= (C.progressState.nextFrameAt or 0) then
        C.progressState.nextFrameAt = loopNow + pacingFrameInterval("progressFrameInterval", "progressFrameIntervalFx")
        cancelClicked = C.drawProgressWindow() and true or false
    end

    local char = gfx.getchar()
    local mouseDown = gfx.mouse_cap & 1 == 1
    C.handleArtAdvance(C.progressState, mouseDown, char)
    if C.cancelPressed and C.cancelPressed(state) then cancelClicked = true end
    if char == 26161 then  -- F1 key code
        -- Reserved (no-op for now). Keep input handling centralized here so ESC is never consumed elsewhere.
    end
    local cancelRequested = cancelClicked or ((C.progressState and C.progressState.cancelRequested) and true or false)
    if char == -1 or char == 27 or cancelRequested then  -- Window closed, ESC pressed, or cancel button
        local validatorActive = state.plusValidation or state.plusValidationResult
        if state.plusValidation then DEREVERB_IMPORT.cancelPlusValidation(state.plusValidation) end
        -- Window closed by user
        C.progressState.cancelRequested = false
        C.progressState.running = false
        isProcessingActive = false  -- Reset guard so workflow can be restarted

        -- Remember any size/position changes made during processing
        C.captureWindowGeometry(WINDOW_PROCESSING)
        C.saveSettings()

        -- Preserve best-effort diagnostics before stopping worker; files may be partial on cancel.
        if C.progressState.outputDir and C.progressState.outputDir ~= "" then
            SW_LOG.preserveDiagnosticsForRun(C.progressState.outputDir, { reason = "user_cancel" })
        end
        if C.progressState.plusRun then
            WORKFLOW.finishPlusRun("cancelled", "user_cancel")
        else
            if SW_TIMING then SW_TIMING.endJob("single", "user_cancel"); SW_TIMING.endRun("user_cancel") end
            if C.progressState.runContext then
                SW_LOG.writeCurrentProcessingState(C.progressState.runContext, "cancelled")
            end
        end

        -- Best-effort kill of running worker (otherwise cancel leaves a hidden Python process running)
        if not validatorActive then HELPERS.killProcessFromPidFile(C.progressState.pidFile) end
        if C.progressState.outputDir and C.progressState.outputDir ~= "" then
            SW_LOG.preserveDiagnosticsForRun(C.progressState.outputDir, { reason = "user_cancel" })
            if C.discardCancelledRun then C.discardCancelledRun(C.progressState.outputDir) end
        end

        gfx.quit()
        C.progressState.windowOpen = false

        -- After cancel, go back to the start/selection monitoring window.
        -- This lets the user quickly pick a new item/time selection without reopening the full dialog.
        C.showMessage("Cancelled", C.T("progress_cancelled_status") or C.T("separation_cancelled"), "info", true)
        return
    end

    if state.plusValidation or state.plusValidationResult or WORKFLOW.checkSeparationDone() then
        if state.plusRun and not state.plusValidationResult then
            local approved, reason, stems
            if state.plusValidation then
                approved, reason, stems = DEREVERB_IMPORT.pollPlusValidation(state.plusValidation, loopNow)
            else
                local exitCode = SW_LOG.readExitCode(state.exitCodeFile)
                local doneFile = state.outputDir .. PATH_SEP .. "done.txt"
                local file = io.open(doneFile, "r")
                local terminal = file and file:read("*l")
                if file then file:close() end
                local ready = exitCode == 0 and terminal == "DONE"
                if (exitCode == nil or (exitCode == 0 and not ready)) and (state.plusExitWait or 0) < 8 then
                    state.plusExitWait = (state.plusExitWait or 0) + 1
                elseif ready then
                    state.plusValidation, reason = DEREVERB_IMPORT.startPlusValidation({
                        outputDir = state.outputDir,
                        stdoutFile = state.stdoutFile,
                        exitCodeFile = state.exitCodeFile,
                        doneFile = doneFile,
                        inputFile = WORKFLOW_TEMP_INPUT,
                        runId = state.runContext and state.runContext.run_id,
                        pythonPath = PYTHON_PATH,
                        validatorScript = C.validatorScript,
                        plusRun = state.plusRun,
                        quoteArg = OS == "Windows" and C.validatorWindowsQuote or C.shellQuoteSingle,
                    }, loopNow)
                    if not state.plusValidation then approved = false end
                    state.counter, state.counterEtaSeconds = nil, nil
                    state.stage = C.T("plus_progress_validating")
                    state.nextFrameAt = 0
                else
                    approved = false
                    reason = exitCode == 0 and "worker_terminal_marker_missing" or ("worker_exit:" .. tostring(exitCode))
                end
            end
            if approved ~= nil then
                state.plusValidation = nil
                state.plusValidationResult = { approved, reason, stems }
                state.nextFrameAt = 0
            end
            -- Always return to the input loop before accepting or importing
            -- a terminal result, including when it was already published.
            reaper.defer(WORKFLOW.progressLoop)
            return
        end
        -- Done!
        state.running = false
        WORKFLOW.updateProgressFromFile()
        if C.progressState.outputDir and C.progressState.outputDir ~= "" then
            SW_LOG.persistRunDiagnostics(C.progressState.outputDir)
        end
        recordTimingEvent("done_seen")

        -- Remember any size/position changes made during processing
        C.captureWindowGeometry(WINDOW_PROCESSING)
        C.saveSettings()

        gfx.quit()
        C.progressState.windowOpen = false
        WORKFLOW.finishSeparationCallback(state.plusValidationResult)
        return
    end

    -- No fixed wall-clock timeout for active jobs.
    -- Only declare stale when there has been no progress/log/state activity for a long period.
    local lastActivityAt = tonumber(C.progressState.lastActivityAt or 0) or 0
    local idleFor = lastActivityAt > 0 and (os.time() - lastActivityAt) or 0
    if idleFor > PROGRESS_IDLE_STALE_SECONDS then
        C.progressState.running = false
        isProcessingActive = false  -- Reset guard so workflow can be restarted

        -- Remember any size/position changes made during processing
        C.captureWindowGeometry(WINDOW_PROCESSING)
        C.saveSettings()

        gfx.quit()
        C.progressState.windowOpen = false
        local msg = "Separation appears stale: no progress or log updates for "
            .. tostring(math.floor(idleFor / 60)) .. " minutes.\n\n"
            .. "Run artifacts and logs were preserved for diagnostics.\n"
            .. "stdout: " .. tostring(C.progressState.stdoutFile or "unknown") .. "\n"
            .. "log: " .. tostring(C.progressState.logFile or "unknown") .. "\n"
            .. "debug: " .. tostring(C.progressState.execLogPath or SW_LOG.getLogPath())
        debugLog("progressLoop stale timeout: idleForSec=" .. tostring(idleFor) .. " lastActivityReason=" .. tostring(C.progressState.lastActivityReason or "unknown"))
        if C.progressState.plusRun then WORKFLOW.finishPlusRun("failed") end
        C.showMessage("Timeout", msg, "error", false)
        return
    end

    reaper.defer(WORKFLOW.progressLoop)
end

-- Issue #91: import completed stems into the REAPER project that requested
-- this run, never into whatever project happens to be active when
-- processing finishes. Wraps the existing processStemsResult(stems) import
-- call; does not change what processStemsResult itself does once it is safe
-- to run. See scripts/reaper/_internal/STEMwerk_Project_Context.lua.
--
-- Returns importResult, originReason:
--   originReason == "ok"  -> import ran (scoped to the origin project);
--                            importResult is processStemsResult's own
--                            return value, unchanged.
--   originReason ~= "ok"  -> import did NOT run; origin project could not
--                            be proven live (or the import itself raised,
--                            originReason == "import_exception").
--                            importResult is always false.
local function importStemsRespectingOriginProject(stems)
    if not PROJECT_CONTEXT then
        -- Defensive: the project-context module failed to load. Fail closed
        -- rather than import into an unvalidated/active project.
        return false, "project_context_unavailable"
    end
    local runCtx = C.progressState and C.progressState.runContext
    local originOk, originReason = PROJECT_CONTEXT.validateOriginProjectContext(reaper, runCtx)
    if not originOk then
        return false, originReason
    end
    local pcallOk, result = PROJECT_CONTEXT.withProjectInstance(reaper, runCtx.project.ref, function()
        return processStemsResult(stems)
    end)
    if not pcallOk then
        debugLog("ERROR: import raised inside origin project scope: " .. tostring(result))
        return false, "import_exception"
    end
    return result, "ok"
end

-- Finish separation after progress completes
function WORKFLOW.finishSeparationCallback(plusValidationResult)
    -- Small delay to ensure files are written
    local checkCount = 0
    local persistAttempts = 0
    local function fileExistsLocal(path)
        if not path or path == "" then return false end
        local f = io.open(path, "r")
        if f then f:close(); return true end
        return false
    end
    local function persistWithExitCodeRetry(onDone)
        persistAttempts = persistAttempts + 1
        if C.progressState.outputDir and C.progressState.outputDir ~= "" then
            SW_LOG.persistRunDiagnostics(C.progressState.outputDir)
        end
        local hasExitCode = SW_LOG.readExitCode(C.progressState.exitCodeFile) ~= nil
        if hasExitCode or persistAttempts >= 8 then
            if onDone then onDone() end
            return
        end
        if fileExistsLocal(C.progressState.outputDir .. PATH_SEP .. "done.txt") then
            reaper.defer(function() persistWithExitCodeRetry(onDone) end)
            return
        end
        if onDone then onDone() end
    end
    debugLog("[LOG] finishSeparationCallback: stdoutFile=" .. tostring(C.progressState.stdoutFile) .. ", separationLogFile=" .. tostring(C.progressState.logFile) .. ", outputDir=" .. tostring(C.progressState.outputDir))
    local function checkFiles()
        checkCount = checkCount + 1
        debugLog("lua_result_probe_start")
        append_diag_log("lua_result_probe_start")
        debugLog("lua_result_probe_workflow_source=" .. tostring(C.progressState.workflowSource or ""))
        append_diag_log("lua_result_probe_workflow_source=" .. tostring(C.progressState.workflowSource or ""))
        local stems = {}
        local plusRun = C.progressState.plusRun
        local isDereverb = tostring(C.progressState.workflowMode or "") == "dereverb"
        if not isDereverb and not plusRun then
        local topLevelCount = 0
        for _, stem in ipairs(STEMS) do
            if stem.selected then
                local stemPath = C.progressState.outputDir .. PATH_SEP .. stem.file
                local f = io.open(stemPath, "r")
                if f then
                    f:close()
                    stems[stem.name:lower()] = stemPath
                    topLevelCount = topLevelCount + 1
                end
            end
        end
        debugLog("lua_result_probe_top_level_count=" .. tostring(topLevelCount))
        append_diag_log("lua_result_probe_top_level_count=" .. tostring(topLevelCount))
        SW_LOG.logExecResult("dks_probe_stemset first=" .. tostring(STEMS and STEMS[1] and STEMS[1].name or "?")
            .. " stemset_count=" .. tostring(STEMS and #STEMS or 0)
            .. " top_level_count=" .. tostring(topLevelCount)
            .. " workflow_source=" .. tostring(C.progressState.workflowSource or ""), nil, "")

        if next(stems) == nil then
            debugLog("lua_result_probe_stdout_json_attempt=yes")
            append_diag_log("lua_result_probe_stdout_json_attempt=yes")
            local stdoutStems = collectStemPathsFromStdoutJson(C.progressState.stdoutFile)
            if next(stdoutStems) then
                stems = stdoutStems
                local outputCount = 0
                for _ in pairs(stems) do outputCount = outputCount + 1 end
                debugLog("lua_result_probe_stdout_json_ok=yes")
                append_diag_log("lua_result_probe_stdout_json_ok=yes")
                debugLog("lua_result_probe_stdout_json_count=" .. tostring(outputCount))
                append_diag_log("lua_result_probe_stdout_json_count=" .. tostring(outputCount))
                if tostring(C.progressState.workflowSource or "") == "dks_extract" then
                    debugLog("lua_dks_extract_outputs_detected=yes")
                    debugLog("lua_dks_extract_output_count=" .. tostring(outputCount))
                    append_diag_log("lua_dks_extract_outputs_detected=yes")
                    append_diag_log("lua_dks_extract_output_count=" .. tostring(outputCount))
                    SW_LOG.logExecResult("lua_dks_extract_outputs_detected=yes", nil, "lua_dks_extract_output_count=" .. tostring(outputCount))
                end
            else
                debugLog("lua_result_probe_stdout_json_ok=no")
                append_diag_log("lua_result_probe_stdout_json_ok=no")
                debugLog("lua_no_stems_reason=stdout_json_missing_or_invalid")
                append_diag_log("lua_no_stems_reason=stdout_json_missing_or_invalid")
            end
        else
            debugLog("lua_result_probe_stdout_json_attempt=no")
            append_diag_log("lua_result_probe_stdout_json_attempt=no")
        end

        if next(stems) and tostring(C.progressState.workflowSource or "") == "dks_extract" then
            local probeCount = 0
            for k, v in pairs(stems) do
                probeCount = probeCount + 1
                local ev = string.format("dks_import_input_path key=%q path=%q path_len=%d", tostring(k), tostring(v), #tostring(v))
                debugLog(ev)
                append_diag_log(ev)
                SW_LOG.logExecResult(ev, nil, "")
            end
            local cntMsg = "dks_validated_output_count=" .. tostring(probeCount)
            debugLog(cntMsg)
            append_diag_log(cntMsg)
            SW_LOG.logExecResult(cntMsg, nil, "")
        end
        end -- generic probing is never reachable for De-Reverb

        if next(stems) or isDereverb or plusRun then
            debugLog("[LOG] Output detected for job (finishSeparationCallback)")
            persistWithExitCodeRetry(function()
                -- Plus keeps the guard through validation and the import transaction.
                if not plusRun then isProcessingActive = false end
                if isDereverb or plusRun then
                    local gateOk, gateReason, gateStems
                    if plusRun then
                        if plusValidationResult then
                            gateOk, gateReason, gateStems = plusValidationResult[1], plusValidationResult[2], plusValidationResult[3]
                        else
                            gateOk, gateReason = false, "dereverb_gate_validator_unavailable"
                        end
                    elseif DEREVERB_IMPORT and DEREVERB_IMPORT.gateDereverbImport then
                        gateOk, gateReason, gateStems = DEREVERB_IMPORT.gateDereverbImport({
                            outputDir = C.progressState.outputDir,
                            stdoutFile = C.progressState.stdoutFile,
                            exitCodeFile = C.progressState.exitCodeFile,
                            doneFile = C.progressState.outputDir .. PATH_SEP .. "done.txt",
                            inputFile = WORKFLOW_TEMP_INPUT,
                            runId = C.progressState.runContext and C.progressState.runContext.run_id,
                            pythonPath = PYTHON_PATH,
                            validatorScript = C.validatorScript,
                            execProcess = OS == "Windows" and C.directExecProcess or C.execProcess,
                            quoteArg = OS == "Windows" and C.validatorWindowsQuote or C.shellQuoteSingle,
                        })
                    else
                        gateOk, gateReason = false, "dereverb_module_unavailable"
                    end
                    if not gateOk then
                        SW_LOG.logExecResult("workflow_success=no", nil, "workflow_failure_reason=" .. tostring(gateReason))
                        if plusRun then
                            WORKFLOW.finishPlusRun("failed")
                            local detail = SW_LOG.readFileSnippet(C.progressState.logFile, 6000) or ""
                            -- The marker is at the end of the log, past the snippet shown above.
                            local log = SW_LOG.readFileSnippet(C.progressState.logFile, math.huge) or ""
                            local message = log:find("_directml_selfcheck_failed", 1, true)
                                and C.T("plus_gpu_selfcheck_failed")
                                or log:find("worker_never_started", 1, true) and C.T("worker_never_started")
                                or (C.T("plus_worker_failed") .. "\n\n" .. tostring(gateReason) .. "\n" .. detail)
                            C.showMessage(plusRun.title, message, "error", false)
                        else
                            C.showMessage(
                                "De-Reverb Failed",
                                "De-Reverb did not complete successfully (" .. tostring(gateReason) .. "). Outputs were not imported.",
                                "error", false
                            )
                        end
                        C.cleanupTempWorkDir(C.progressState.outputDir, { success = false, keepStemPaths = stems })
                        return
                    end
                    -- Never hand the generic probe's independently collected
                    -- map to the dedicated importer.
                    stems = gateStems
                end
                debugLog("[LOG] Import start (processStemsResult)")
                if tostring(C.progressState.workflowSource or "") == "dks_extract" then
                    debugLog("lua_dks_extract_import_start")
                    append_diag_log("lua_dks_extract_import_start")
                    SW_LOG.logExecResult("lua_dks_extract_import_start", nil, "")
                end
                local importOk, originReason = importStemsRespectingOriginProject(stems)
                if originReason == "import_exception" then
                    if plusRun then WORKFLOW.finishPlusRun("failed") end
                    debugLog("[LOG] Import raised while targeting origin project")
                    SW_LOG.logExecResult("workflow_success=yes", nil, "import_result=import_exception")
                    C.showMessage(
                        "Import Error",
                        "Processing completed successfully, but an error occurred while importing stems into "
                            .. "the original project.\n\nOutputs remain available at:\n"
                            .. tostring(C.progressState.outputDir or "unknown"),
                        "error", false
                    )
                elseif originReason ~= "ok" then
                    debugLog("[LOG] Import blocked: origin project unavailable (" .. tostring(originReason) .. ")")
                    SW_LOG.logExecResult("workflow_success=yes", nil, "import_result=origin_project_unavailable reason=" .. tostring(originReason))
                    if plusRun then
                        WORKFLOW.finishPlusRun("failed")
                    elseif C.progressState.runContext then
                        SW_LOG.writeCurrentProcessingState(C.progressState.runContext, "completed")
                    end
                    C.showMessage(
                        "Original Project Unavailable",
                        "Processing completed successfully, but the REAPER project that requested it is no longer "
                            .. "available.\n\nStems were not imported.\n\nOutputs remain available at:\n"
                            .. tostring(C.progressState.outputDir or "unknown"),
                        "warning", false
                    )
                elseif importOk == false then
                    if plusRun then
                        debugLog("[LOG] Plus import failed; reason logged by processStemsResult")
                    elseif isDereverb then
                        -- processStemsResult already logged the specific De-Reverb
                        -- failure reason. The Drum Kit Split (DKS) invariant label
                        -- below applies only to Direct Kit and Kit Split. Use the
                        -- mode captured when this probe started: a failed import
                        -- reloads settings and switches the stemset.
                        debugLog("[LOG] De-Reverb import failed; reason logged by processStemsResult")
                    else
                        SW_LOG.logExecResult("workflow_success=no", nil, "workflow_failure_reason=dks_import_invariant_violation")
                    end
                end
                if tostring(C.progressState.workflowSource or "") == "dks_extract" then
                    debugLog("lua_dks_extract_import_end")
                    append_diag_log("lua_dks_extract_import_end")
                    SW_LOG.logExecResult("lua_dks_extract_import_end", nil, "")
                end
                debugLog("[LOG] Import end (processStemsResult)")
                debugLog("[LOG] Finalize start (cleanupTempWorkDir)")
                C.cleanupTempWorkDir(C.progressState.outputDir, { success = (importOk ~= false), keepStemPaths = stems })
                debugLog("[LOG] Finalize end (cleanupTempWorkDir)")
            end)
        elseif checkCount < 10 then
            -- Retry
            reaper.defer(checkFiles)
        else
            -- Failed
            debugLog("lua_dks_extract_outputs_detected=no")
            append_diag_log("lua_dks_extract_outputs_detected=no")
            SW_LOG.logExecResult("lua_dks_extract_outputs_detected=no", nil, "")
            persistWithExitCodeRetry(function()
                isProcessingActive = false  -- Reset guard so workflow can be restarted
                local exitCode = SW_LOG.readExitCode(C.progressState.exitCodeFile)
                local logSnippet = SW_LOG.readFileSnippet(C.progressState.logFile, 12000) or "(no log output found)"
                local stdoutSnippet = SW_LOG.readFileSnippet(C.progressState.stdoutFile, 1200)
                local errMsg = nil
                if C.buildKnownSeparationFailureMessage then
                    errMsg = C.buildKnownSeparationFailureMessage(
                        logSnippet,
                        exitCode,
                        C.progressState.lastCmd,
                        C.progressState.logFile,
                        C.progressState.execLogPath or SW_LOG.getLogPath(),
                        stdoutSnippet
                    )
                end
                if not errMsg then
                    debugLog("lua_no_stems_reason=no_detected_outputs_after_retries")
                    append_diag_log("lua_no_stems_reason=no_detected_outputs_after_retries")
                    errMsg = "No stems created"
                        .. "\n\nExit code: " .. tostring(exitCode or "unknown")
                        .. "\nCommand: " .. tostring(C.progressState.lastCmd or "unknown")
                        .. "\nLog file: " .. tostring(C.progressState.logFile or "unknown")
                        .. "\nDebug log: " .. tostring(C.progressState.execLogPath or SW_LOG.getLogPath())
                        .. "\n\nOutput (first 2000 chars):\n" .. logSnippet
                    if stdoutSnippet then
                        errMsg = errMsg .. "\n\nStdout (first 1200 chars):\n" .. stdoutSnippet
                    end
                end
                -- Keep this visible until user closes it; auto-monitor mode can immediately
                -- bounce back to the main window and hide actionable error details.
                C.showMessage("Separation Failed", errMsg, "error", false)
            end)
        end
    end
    checkFiles()
end

-- Run separation with progress UI
function WORKFLOW.runSeparationWithProgress(inputFile, outputDir, model, runOptions, preparePlusInput)
    local plus = runOptions and DEREVERB_WORKFLOW and DEREVERB_WORKFLOW.plusSpec(runOptions.workflowMode)
    local function failPlusStartup(messageKey, detail, kind)
        if C.progressState.windowOpen then closeProcessingWindow() end
        WORKFLOW.finishPlusRun("failed")
        C.showMessage(runOptions.title,
            C.T(messageKey) .. (detail and detail ~= "" and ("\n\n" .. detail) or ""), kind, false)
    end

    -- Load settings to get current theme
    C.loadSettings()
    C.updateTheme()

    if not plus then
        if preflightNormalWorkflowDeviceRoute(runOptions) == false then
            if OS == "Windows" and C.progressState.windowOpen then
                closeProcessingWindow()
            end
            isProcessingActive = false
            return
        end
    end

    -- Plus readiness applies only to this snapshot and is required before rendering or dispatch.
    local assetsVerified, reason, detail
    if type(C.verifyProcessingAssetsReady) == "function" then
        assetsVerified, reason, detail = C.verifyProcessingAssetsReady(runOptions)
    end
    if plus then
        if assetsVerified ~= true then
            failPlusStartup(reason or "plus_preflight_error", detail, "warning")
            return
        end
        if preparePlusInput then
            local rendered, renderDetail = preparePlusInput()
            if not rendered then
                SW_LOG.logExecResult("plus_render_failed", -1, tostring(renderDetail or ""))
                failPlusStartup("plus_render_failed", renderDetail, "warning")
                return
            end
        end
    elseif assetsVerified == false then
        if OS == "Windows" and C.progressState.windowOpen then
            closeProcessingWindow()
        end
        isProcessingActive = false
        return
    end

    if OS == "Windows" and C.progressState.windowOpen then
        showProcessingPlaceholderWindow(C.T("progress_initializing") or "Initializing...")
    end

    -- Start the process
    local ok, detail = WORKFLOW.startSeparationProcess(inputFile, outputDir, model, runOptions)
    if plus and ok ~= true then
        failPlusStartup("plus_worker_failed", detail, "error")
        return
    end
    if ok == false then
        if OS == "Windows" and C.progressState.windowOpen then
            closeProcessingWindow()
        end
        isProcessingActive = false
        return
    end
    debugLog("[LOG] All workers launched (runSeparationWithProgress)")

    -- Capture main window geometry and snapshot for cancel -> main restore
    C.captureWindowGeometry(SCRIPT_NAME)
    C.GUI.snapshotMainGeometry()

    if not C.progressState.windowOpen then
        ensureProcessingWindowOpen()
    end
    C.progressState.stage = C.T("progress_starting_backend") or "Starting backend..."

    C.progressState.running = true
    -- DEBUG: Write launcher_debug.txt with all relevant details before generating VBS launcher
    local debug_path = outputDir .. "\\launcher_debug.txt"
    local debug_file = io.open(debug_path, "w")
    if debug_file then
        debug_file:write("[STEMwerk WORKFLOW.runSeparation launcher debug]\n")
        debug_file:write("outputDir: " .. tostring(outputDir) .. "\n")
        debug_file:write("pythonExe: " .. tostring(PYTHON_PATH) .. "\n")
        debug_file:write("scriptPath: " .. tostring(SEPARATOR_SCRIPT) .. "\n")
        debug_file:write("args: " .. table.concat({inputFile, outputDir, model}, " ") .. "\n")
        debug_file:close()
    end

    if OS == "Windows" then
        WORKFLOW.progressLoop()  -- Paint first frame immediately so Windows does not show a blank client area.
    else
        reaper.defer(WORKFLOW.progressLoop)
    end
end

-- Legacy synchronous separation (fallback)
function WORKFLOW.runSeparation(inputFile, outputDir, model)
    local logFile = outputDir .. PATH_SEP .. "separation_log.txt"
    local stdoutFile = outputDir .. PATH_SEP .. "stdout.txt"

    local cmd
    if OS == "Windows" then
        local launcher, err = C.writeWindowsProcessLauncher({
            pythonPath = PYTHON_PATH,
            runIdVariable = "STEMWERK_RUN_ID",
            pythonPathCleanup = "Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;",
            processStart = "Start-Process -FilePath $py -ArgumentList $args",
            separatorScript = SEPARATOR_SCRIPT,
            inputFile = inputFile,
            outputDir = outputDir,
            model = model,
            device = "auto",
            stdoutFile = stdoutFile,
            stderrFile = logFile,
            pidFile = outputDir .. PATH_SEP .. "legacy_pid.txt",
            doneFile = outputDir .. PATH_SEP .. "legacy_done.txt",
            exitCodeFile = outputDir .. PATH_SEP .. "legacy_exit_code.txt",
            execLogPath = SW_LOG and SW_LOG.getLogPath and SW_LOG.getLogPath() or "",
            jobTag = "single",
            runId = "",
            jobId = "single",
            runDirName = "",
            runStartedUtc = "",
            psPath = outputDir .. PATH_SEP .. "run_hidden.ps1",
            vbsPath = outputDir .. PATH_SEP .. "run_hidden.vbs",
            wait = true,
        })
        if not launcher then
            return nil, "Could not create the Windows separation launcher: " .. tostring(err)
        end
        cmd = launcher.command
    else
        cmd = string.format(
            '%s -u %s %s %s --model %s >%s 2>%s',
            WORKFLOW.quotePosixShellArg(PYTHON_PATH), WORKFLOW.quotePosixShellArg(SEPARATOR_SCRIPT),
            WORKFLOW.quotePosixShellArg(inputFile), WORKFLOW.quotePosixShellArg(outputDir),
            WORKFLOW.quotePosixShellArg(model), WORKFLOW.quotePosixShellArg(stdoutFile),
            WORKFLOW.quotePosixShellArg(logFile)
        )
    end

    if OS == "Windows" then
        if not (reaper and reaper.ExecProcess) then
            return nil, "Windows process dispatch is unavailable; no separation was started."
        end
        reaper.ExecProcess(cmd, 0)
    else
        os.execute(cmd)
    end

    local stems = {}
    for _, stem in ipairs(STEMS) do
        if stem.selected then
            local stemPath = outputDir .. PATH_SEP .. stem.file
            local f = io.open(stemPath, "r")
            if f then f:close(); stems[stem.name:lower()] = stemPath end
        end
    end

    if next(stems) == nil then
        local errLog = io.open(logFile, "r")
        local errMsg = "No stems created"
        if errLog then
            local content = errLog:read("*a")
            errLog:close()
            if content and content ~= "" then
                errMsg = errMsg .. "\n\nLog:\n" .. content:sub(1, 500)
            end
        end
        return nil, errMsg
    end
    return stems
end

-- Build all new takes before changing the source item. Every stem owns its
-- PCM source directly, and each envelope is inserted only once.
local function replaceWithStemTakes(item, stemPaths, start, length, nameBase, split)
    local entries = buildTakeImportStemEntries(stemPaths)
    if #entries == 0 then return 0, nil end

    local track = reaper.GetMediaItem_Track(item)
    local sourceState = C.captureSourceState and C.captureSourceState(item, { start = start, len = length })
    local playback = not sourceState and snapshotActiveTakePlaybackState(item)
    local baseName = nameBase or getItemDisplayNameForTakes(item)
    local imported, middle, right
    local paths = {}
    local originalChunk
    if split then
        local ok, chunk = reaper.GetItemStateChunk(item, "", false)
        if not ok then return 0, nil end
        originalChunk = chunk
    end

    reaper.Undo_BeginBlock()
    local ok, err = pcall(function()
        imported = assert(reaper.AddMediaItemToTrack(track), "add stem item failed")
        reaper.SetMediaItemInfo_Value(imported, "D_POSITION", start)
        reaper.SetMediaItemInfo_Value(imported, "D_LENGTH", length)
        for i, entry in ipairs(entries) do
            local take = assert(reaper.AddTakeToMediaItem(imported), "add stem take failed")
            local source = assert(reaper.PCM_Source_CreateFromFile(entry.path), "open stem source failed")
            reaper.SetMediaItemTake_Source(take, source)
            local label = string.format("Take %d/%d: %s - %s", i, #entries, entry.stem.name, baseName)
            reaper.GetSetMediaItemTakeInfo_String(take, "P_NAME", label, true)
            local rgb = entry.stem.color
            local color = C.rgbToReaperColor(rgb[1], rgb[2], rgb[3])
            if i == 1 then HELPERS.applyItemColorIfEnabled(imported, color) end
            if #entries > 1 then HELPERS.applyTakeColorIfEnabled(take, color) end
            if sourceState then
                assert(C.applySourceState(imported, take, sourceState) ~= false, "restore stem take state failed")
            else
                reaper.SetMediaItemTakeInfo_Value(take, "D_VOL", 1.0)
                applyPlaybackStateToTake(take, playback)
            end
            paths[#paths + 1] = entry.path
        end
        reaper.SetActiveTake(reaper.GetTake(imported, 0))
        middle = item
        if split then
            if start > split.start then
                middle = assert(reaper.SplitMediaItem(item, start), "split source start failed")
                reaper.SetMediaItemInfo_Value(item, "D_FADEOUTLEN", 0)
                reaper.SetMediaItemInfo_Value(item, "D_FADEOUTLEN_AUTO", -1)
            end
            if split.finish < split.itemEnd then
                right = assert(reaper.SplitMediaItem(middle, split.finish), "split source end failed")
                reaper.SetMediaItemInfo_Value(right, "D_FADEINLEN", 0)
                reaper.SetMediaItemInfo_Value(right, "D_FADEINLEN_AUTO", -1)
            end
        end
        assert(reaper.DeleteTrackMediaItem(track, middle), "remove replaced source section failed")
    end)
    if not ok then
        if imported then reaper.DeleteTrackMediaItem(track, imported) end
        if right then reaper.DeleteTrackMediaItem(track, right) end
        if middle and middle ~= item then reaper.DeleteTrackMediaItem(track, middle) end
        if originalChunk and middle then
            if not reaper.SetItemStateChunk(item, originalChunk, false) then
                debugLog("In-place source rollback failed: " .. tostring(err))
            end
        end
        reaper.Undo_EndBlock("STEMwerk: In-place import failed", -1)
        debugLog("In-place import failed: " .. tostring(err))
        return 0, nil
    end

    HELPERS.refreshImportedMediaItems({ imported }, paths)
    reaper.Undo_EndBlock(split and "STEMwerk: Replace selection in-place" or "STEMwerk: Replace in-place", -1)
    return #entries, imported
end

function WORKFLOW.replaceInPlacePartial(item, stemPaths, selStart, selEnd, nameBase)
    local pos = reaper.GetMediaItemInfo_Value(item, "D_POSITION")
    local itemEnd = pos + reaper.GetMediaItemInfo_Value(item, "D_LENGTH")
    local start = math.max(tonumber(selStart) or pos, pos)
    local finish = math.min(tonumber(selEnd) or itemEnd, itemEnd)
    if finish <= start then return 0, nil end
    return replaceWithStemTakes(item, stemPaths, start, finish - start, nameBase,
        { start = pos, finish = finish, itemEnd = itemEnd })
end

function WORKFLOW.replaceInPlace(item, stemPaths, itemPos, itemLen, nameBase)
    return replaceWithStemTakes(item, stemPaths, itemPos, itemLen, nameBase)
end
