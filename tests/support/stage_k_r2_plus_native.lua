-- Native queue and transaction regression with deterministic WAVs and a mock launcher.
local R = reaper
local home = assert(os.getenv("KR2_TEST_ROOT"))
assert(R.GetResourcePath() == home .. "/profile" and R.CountTracks(0) == 0)
local source = assert(os.getenv("KR2_SOURCE")) .. "/STEMwerk.lua"
local report = assert(io.open(home .. "/result.txt", "w"))
local function log(value)
    report:write(tostring(value), "\n")
    report:flush()
end
local function write(path, value)
    local f = assert(io.open(path, "wb"))
    assert(f:write(value))
    f:close()
end
local chunk = assert(io.open(source, "rb"))
local code = chunk:read("*a")
chunk:close()
local mockLaunch
KR2_TEST_LAUNCH = function(...) return mockLaunch(...) end
local count
code, count = code:gsub("\nmain%(%)[\r\n]*$", [[
WORKFLOW.startSeparationProcess = KR2_TEST_LAUNCH
DEREVERB_WORKFLOW.verifyPlusRun = function() return true end
DEREVERB_WORKFLOW.getDeviceSelection = function() return { id = "cpu", identity = "cpu" } end
RUNTIME_PLUS_DEVICES = {
    vocals_hq = {{ id = "cpu", identity = "cpu", type = "cpu", name = "CPU" }},
    vocal_dereverb = {{ id = "cpu", identity = "cpu", type = "cpu", name = "CPU" }},
}
PYTHON_PATH = os.getenv("KR2_PYTHON")
KR2_TEST = {
    start = function(mode, project, jobs, muteTrack, selectedOnly)
        STEMS = DEREVERB_WORKFLOW.plusStemSet(mode, T)
        if selectedOnly then
            for index = 2, #STEMS do STEMS[index].selected = false end
        end
        return _sep.startPlusMultiTrackRun({ jobs = jobs },
            { muteItems = not muteTrack, muteTrack = muteTrack, suppressed = {} }, mode, project)
    end,
    state = multiTrackQueue,
    single = progressState,
    startSingle = function(mode, context, job)
        STEMS = DEREVERB_WORKFLOW.plusStemSet(mode, T)
        local run = assert(DEREVERB_WORKFLOW.buildPlusRunOptions(mode, STEMS,
            { id = "cpu", identity = "cpu", name = "CPU" }, job.item, job.start, job.len, T))
        WORKFLOW_TEMP_DIR, WORKFLOW_TEMP_INPUT = job.trackDir, job.inputFile
        setWorkflowContextForRun(run)
        progressState.outputDir, progressState.stdoutFile = job.trackDir, job.stdoutFile
        progressState.exitCodeFile, progressState.logFile = job.exitCodeFile, job.trackDir .. "/separation_log.txt"
        progressState.runContext = context
        progressState.startTime = os.time()
        progressState.running = true
        isProcessingActive = true
        SW_LOG.writeCurrentProcessingState(context, "running")
        ensureProcessingWindowOpen()
    end,
    pumpSingle = function()
        progressState.nextPollAt, progressState.nextFrameAt = 0, 0
        WORKFLOW.progressLoop()
    end,
    options = SETTINGS,
    language = setLanguage,
    complete = function() return resultWindowState.messageData end,
    messageHook = function(fn)
        showMessage = fn
        WORKFLOW.configure({showMessage = fn})
    end,
    idle = function()
        return not isProcessingActive and not multiTrackQueue.active and ACTIVE_RUN_CONFIG == nil
    end,
}
]])
assert(count == 1)
local function fileBytes(path)
    local f = assert(io.open(path, "rb"))
    local content = f:read("*a")
    f:close()
    return content
end
local function q(value)
    return "'" .. tostring(value):gsub("'", "'\\''") .. "'"
end
local function newFixture(project)
    R.Undo_BeginBlock2(project)
    local jobs = {}
    for i = 1, 2 do
        R.InsertTrackAtIndex(i - 1, false)
        local track = R.GetTrack(project, i - 1)
        R.GetSetMediaTrackInfo_String(track, "P_NAME", "Original " .. i, true)
        R.SetMediaTrackInfo_Value(track, "D_VOL", 0.8)
        R.SetTrackSelected(track, i == 2)
        local item = R.AddMediaItemToTrack(track)
        local take = R.AddTakeToMediaItem(item)
        R.SetMediaItemTake_Source(take, assert(R.PCM_Source_CreateFromFile(home .. "/fixture" .. i .. ".wav")))
        local length = i / 10
        R.SetMediaItemInfo_Value(item, "D_POSITION", i + 0.25)
        R.SetMediaItemInfo_Value(item, "D_LENGTH", length)
        R.SetMediaItemInfo_Value(item, "D_VOL", 0.7)
        R.SetMediaItemInfo_Value(item, "D_FADEINLEN", 0.01)
        R.SetMediaItemInfo_Value(item, "I_GROUPID", 8)
        R.SetMediaItemSelected(item, i == 1)
        R.SetMediaItemTakeInfo_Value(take, "D_VOL", 0.6)
        jobs[i] = { track = track, item = item, start = i + 0.25, len = length }
    end
    R.CreateTrackSend(jobs[1].track, jobs[2].track)
    R.GetSetTrackGroupMembership(jobs[1].track, "VOLUME_LEAD", 1, 1)
    R.GetSetTrackGroupMembership(jobs[2].track, "VOLUME_FOLLOW", 1, 1)
    R.SetMediaTrackInfo_Value(jobs[1].track, "I_FOLDERDEPTH", 1)
    R.SetMediaTrackInfo_Value(jobs[2].track, "I_FOLDERDEPTH", -1)
    local mutedItem = R.AddMediaItemToTrack(jobs[2].track)
    R.SetMediaItemInfo_Value(mutedItem, "D_POSITION", 5)
    R.SetMediaItemInfo_Value(mutedItem, "D_LENGTH", 0.1)
    R.SetMediaItemInfo_Value(mutedItem, "B_MUTE", 1)
    R.GetSet_LoopTimeRange2(project, true, false, 0.1, 0.9, false)
    R.SetEditCurPos2(project, 0.185, false, false)
    R.Undo_EndBlock2(project, "Previous user edit", -1)
    return jobs
end
local function projectState(project)
    local state = {}
    for i = 0, R.CountTracks(project) - 1 do
        local ok, track = R.GetTrackStateChunk(R.GetTrack(project, i), "", false)
        assert(ok)
        -- REAPER emits defaults for empty FX chains and lane recording on replay.
        state[#state + 1] = track:gsub("\nLANEREC %-1 %-1 %-1 0", "")
            :gsub("\n<FXCHAIN\nSHOW 0\nLASTSEL 0\nDOCKED 0\n>", "")
    end
    local first, last = R.GetSet_LoopTimeRange2(project, false, false, 0, 0, false)
    return table.concat(state) .. string.format("|%.6f|%.6f|%.6f", first, last, R.GetCursorPositionEx(project))
end

local function main()
    assert(load(code, "@" .. source))()
    local api, project = KR2_TEST, R.EnumProjects(-1)
    R.set_action_options(0)
    local draw, poll, defer = gfx.drawstr, gfx.getchar, R.defer
    local displayed, launched, cancel, message
    local newPCM, insert = R.PCM_Source_CreateFromFile, R.InsertTrackAtIndex
    local setItem = R.SetMediaItemInfo_Value
    api.messageHook(function(_, detail) message = detail end)
    gfx.drawstr = function(value, ...)
        if displayed then displayed[#displayed + 1] = tostring(value) end
        return draw(value, ...)
    end
    gfx.getchar = function()
        if cancel then return 27 end
        if (poll() or 0) < 0 then return 0 end
        return 0
    end
    local function pump()
        api.state.nextPollAt, api.state.nextFrameAt = 0, 0
        multiTrackProgressLoop()
    end
    local function exists(path)
        local f = io.open(path, "rb")
        if not f then return false end
        f:close()
        return true
    end
    local function idleSleep()
        R.ExecProcess("/bin/sleep 0.015", 500)
    end
    local function publish(job, exit)
        SW_LOG.writeExitCode(job.exitCodeFile, exit)
        write(job.doneFile, exit == 0 and "DONE\n" or "ERROR\n")
    end
    local function workflow(mode, case, count, locale, theme)
        R.defer = function() end
        local jobs = newFixture(project)
        local failedImport = case == "first-mutation-fails" or case:match("^second%-import")
            or case == "mute-fails"
        local priorRedoState
        if case == "mute-fails" then
            R.Undo_BeginBlock2(project)
            R.SetMediaItemInfo_Value(jobs[1].item, "C_MUTE_SOLO", -1)
            R.Undo_EndBlock2(project, "Previous user solo edit", -1)
        end
        if failedImport and not case:match("without%-redo") then
            R.Undo_BeginBlock2(project)
            R.SetMediaItemInfo_Value(jobs[1].item, "D_PAN", 0.4)
            R.Undo_EndBlock2(project, "Existing user redo", -1)
            priorRedoState = projectState(project)
            assert(R.Undo_DoUndo2(project) ~= 0)
            -- REAPER may replace pointers when it restores track/item chunks.
            for i, job in ipairs(jobs) do
                job.track = R.GetTrack(project, i - 1)
                job.item = R.GetTrackMediaItem(job.track, 0)
            end
        end
        local before, beforeUndo, beforeRedo = projectState(project), R.Undo_CanUndo2(project), R.Undo_CanRedo2(project)
        local historyCount = R.Undo_GetNumEntries(project)
        local completed
        api.options.darkMode, api.options.themePreset, api.options.visualFX = true, theme, false
        api.language(locale)
        launched, displayed, cancel, message = {}, {}, false, nil
        mockLaunch = function(input, dir, _, options, job)
            launched[#launched + 1] = job
            if case == "launch-failure" and job.index == 2 then return false, "mock launch refused" end
            local args = { os.getenv("KR2_PYTHON"), "-B", os.getenv("KR2_MOCK"), input, dir,
                options.workflowMode, job.runContext.run_id, job.jobId, job.runContext.run_dir_name }
            for i, arg in ipairs(args) do args[i] = q(arg) end
            local result = R.ExecProcess(table.concat(args, " "), 15000)
            assert(type(result) == "string" and result:match("^0[\r\n]"), tostring(result))
            if job.index == 1 and (case == "cancel-during-validation" or case == "validator-timeout") then
                write(dir .. "/test_validator_delay", "5")
            end
            return true
        end
        local trackMute = case == "partial" or case == "track-mute"
        assert(api.start(mode, PROJECT_CONTEXT.capture(R, jobs[1].item), jobs, trackMute, case == "selected-output"))
        assert(#launched == 1 and api.state.active and projectState(project) == before)
        assert(launched[1].plusRunOptions.workflowMode == mode)
        api.state.elapsedStartedAt = api.state.elapsedStartedAt - 2
        local context = api.state.runContext
        if case == "cancel-active" then
            cancel = true; pump()
            assert(#launched == 1 and api.idle() and projectState(project) == before)
        else
            local stage1 = mode == "vocal_dereverb" and "Stage 1/2 - Vocals HQ: ViperX chunks 1/4"
                or "Vocals HQ: ViperX chunks 1/4"
            local initialOutput = fileBytes(launched[1].stdoutFile)
            write(launched[1].stdoutFile, "PROGRESS:20:" .. stage1 .. "\n" .. initialOutput)
            pump()
            assert(api.state.jobs[1].counter.key == "ViperX:chunks")
            if mode == "vocal_dereverb" then
                write(launched[1].stdoutFile, "PROGRESS:75:Stage 2/2 - De-Reverb: FoxJoy chunks 2/4\n" .. initialOutput)
                pump()
                assert(api.state.jobs[1].counter.key == "FoxJoy:chunks")
            end
            if case == "cancel-after-first" then cancel = true end
            publish(launched[1], case == "all-fail" and 1 or 0)
            pump()
            if case == "cancel-after-first" then
                assert(api.idle() and #launched == 1 and projectState(project) == before)
            else
                assert(#launched == 2 and projectState(project) == before)
                if case == "source-change" then
                    R.SetMediaItemInfo_Value(jobs[1].item, "D_FADEINLEN", 0.02)
                    before = projectState(project)
                elseif case == "first-mutation-fails" then
                    R.InsertTrackAtIndex = function() end
                elseif case:match("^second%-import") then
                    local calls = 0
                    local firstJobCount = mode == "vocals_hq" and 2 or 3
                    local failure = firstJobCount + (case == "second-import-fails" and 1 or 2)
                    R.PCM_Source_CreateFromFile = function(path)
                        calls = calls + 1
                        if calls == failure then return nil end
                        return newPCM(path)
                    end
                elseif case == "mute-fails" then
                    R.SetMediaItemInfo_Value = function(item, key, value)
                        if item == jobs[2].item and key == "B_MUTE" and value == 1 then error("mute fault") end
                        return setItem(item, key, value)
                    end
                end
                if case ~= "launch-failure" then
                    publish(launched[2], (case == "partial" or case == "all-fail") and 7 or 0)
                end
                if case == "tab-switch" then R.Main_OnCommand(40859, 0) end
                local activeProject = R.EnumProjects(-1)
                local deadline, activeFrames = R.time_precise() + 12, 0
                local maxActiveFrame, terminalFrame = 0, 0
                local interruptedValidator
                repeat
                    local tick = R.time_precise()
                    pump()
                    local elapsed = R.time_precise() - tick
                    local pending = launched[1].plusValidation
                    if api.idle() then terminalFrame = elapsed end
                    if case == "cancel-at-import" and api.state.plusValidationIndex == #launched + 1 then
                        assert(launched[1].resolvedStems and launched[2].resolvedStems)
                        cancel = true
                    elseif pending and not exists(pending.receipt) and exists(launched[1].trackDir .. "/test_validator_started") then
                        activeFrames = activeFrames + 1
                        maxActiveFrame = math.max(maxActiveFrame, elapsed)
                        assert(elapsed < 0.75, "validation blocked REAPER frame")
                        if activeFrames >= 3 then
                            interruptedValidator = pending
                            if case == "cancel-during-validation" then
                                cancel = true
                            elseif case == "validator-timeout" then
                                pending.deadline = R.time_precise() - 1
                            end
                        end
                    end
                    assert(R.time_precise() < deadline, "queue failed to finalize")
                    if not api.idle() then idleSleep() end
                until api.idle()
                if case == "cancel-during-validation" or case == "validator-timeout" then
                    assert(interruptedValidator and interruptedValidator.finished and activeFrames >= 3)
                    assert(exists(interruptedValidator.receipt .. ".cancel"))
                    assert(not exists(launched[1].trackDir .. "/test_validator_finished"))
                    assert(table.concat(displayed, " "):find("Validating outputs", 1, true))
                    -- Simulate publication after abandonment and check that
                    -- the retired handle can never mint an approval.
                    local dir = launched[1].trackDir .. "/vocals_hq_fixture/outputs/"
                    local first, second = dir .. "vocals.wav", dir .. "instrumental.wav"
                    write(interruptedValidator.receipt, "0\nOK:" .. #first .. ":" .. first .. #second .. ":" .. second)
                    assert(DEREVERB_IMPORT.pollPlusValidation(interruptedValidator, R.time_precise()) == false)
                    log(string.format("validator %s live_frames=%d max_active_frame_ms=%.1f terminal_frame_ms=%.1f late_receipt_ignored=true",
                        case, activeFrames, maxActiveFrame * 1000, terminalFrame * 1000))
                end
                assert(R.EnumProjects(-1) == activeProject)
                R.PCM_Source_CreateFromFile, R.InsertTrackAtIndex = newPCM, insert
                R.SetMediaItemInfo_Value = setItem
                assert(api.idle())
                if count > 0 then
                    local data = api.complete()
                    assert(data and data.kind == "multi_new_tracks" and data.resultStatus ==
                        ((case == "partial" or case == "launch-failure" or case == "validator-timeout") and "partial" or "success"), message or "no Complete")
                    local generated = case == "selected-output" and 4 or count
                    assert(data.stemsCreated == count and data.generatedOutputs == generated and data.totalTimeSec >= 2)
                    assert(table.concat(displayed, " "):find(mode == "vocal_dereverb" and "FoxJoy" or "ViperX", 1, true))
                    assert(data.observedBackends.cpu and not data.observedBackends.rocm)
                    assert(#buildResultMessageLines() >= 4)
                    assert(R.CountTracks(project) == 2 + count and R.Undo_CanUndo2(project):match("^STEMwerk"))
                    for i = 0, R.CountTracks(project) - 1 do
                        local track = R.GetTrack(project, i)
                        local _, name = R.GetTrackName(track)
                        local item = R.GetTrackMediaItem(track, 0)
                        if name:match("^Original") then
                            local muted = R.GetMediaItemInfo_Value(item, "B_MUTE")
                            local sourceKept = case == "partial" or case == "launch-failure" or case == "validator-timeout" or case == "track-mute"
                            assert(muted == (sourceKept and 0 or 1))
                            assert(R.GetMediaTrackInfo_Value(track, "B_MUTE") == (case == "track-mute" and 1 or 0))
                        else
                            assert(math.abs(R.GetMediaTrackInfo_Value(track, "D_VOL") - 0.8) < 0.00001)
                            assert(math.abs(R.GetMediaItemInfo_Value(item, "D_VOL") - 0.7) < 0.00001)
                            assert(math.abs(R.GetMediaItemInfo_Value(item, "D_FADEINLEN") - 0.01) < 0.00001)
                            assert(math.abs(R.GetMediaItemTakeInfo_Value(R.GetActiveTake(item), "D_VOL") - 0.6) < 0.00001)
                            local pos = R.GetMediaItemInfo_Value(item, "D_POSITION")
                            assert(pos == 1.25 or pos == 2.25)
                        end
                    end
                    log("UI " .. locale .. " " .. theme .. " " .. mode .. " draw calls=" .. #displayed)
                    completed = projectState(project)
                    assert(R.Undo_DoUndo2(project) ~= 0)
                elseif not case:match("^cancel") then
                    assert(message, "missing terminal message")
                end
                R.SelectProjectInstance(project)
            end
        end
        local marker = fileBytes(SW_LOG.getCurrentProcessingDir() .. "/" .. context.run_id .. ".json")
        local expected = case:match("^cancel") and "cancelled"
            or (count == 0 and "failed")
            or ((case == "partial" or case == "launch-failure" or case == "validator-timeout") and "partial")
            or "completed"
        assert(marker:find('"status": "' .. expected .. '"', 1, true))
        assert(marker:find('"imported_output_count": ' .. count .. '[,%s]'))
        local after = projectState(project)
        if after ~= before then
            local first = 1
            while after:sub(first, first) == before:sub(first, first) do first = first + 1 end
            log("before " .. before:sub(math.max(1, first - 30), first + 110):gsub("\n", " | "))
            log("after " .. after:sub(math.max(1, first - 30), first + 110):gsub("\n", " | "))
            error("project state differs after " .. case)
        end
        assert(R.Undo_CanUndo2(project) == beforeUndo, "earlier undo entry changed in " .. case)
        if completed then
            assert(R.Undo_DoRedo2(project) ~= 0)
            local redone = projectState(project)
            if redone ~= completed then
                local first = 1
                while redone:sub(first, first) == completed:sub(first, first) do first = first + 1 end
                log("completed " .. completed:sub(math.max(1, first - 35), first + 115):gsub("\n", " | "))
                log("redone " .. redone:sub(math.max(1, first - 35), first + 115):gsub("\n", " | "))
                error("successful Redo changed project state")
            end
            assert(R.Undo_DoUndo2(project) ~= 0 and projectState(project) == before)
        elseif failedImport then
            local priorityRedo = R.Undo_CanRedo2(project)
            if priorityRedo ~= beforeRedo then
                local resurrected = R.Undo_DoRedo2(project) ~= 0 and projectState(project) ~= before
                log("bad Redo " .. tostring(priorityRedo) .. " changed_state=" .. tostring(resurrected)
                    .. " tracks=" .. R.CountTracks(project))
            end
            assert(priorityRedo == beforeRedo and R.Undo_GetNumEntries(project) == historyCount,
                "failed import modified user Undo/Redo history")
            if priorRedoState then
                assert(R.Undo_DoRedo2(project) ~= 0 and projectState(project) == priorRedoState,
                    "Redo must replay only the unrelated user edit")
                assert(R.Undo_DoUndo2(project) ~= 0 and projectState(project) == before)
            else
                assert(R.Undo_DoRedo2(project) == 0 and projectState(project) == before,
                    "failed import left a replayable change")
            end
        end
        if case == "tab-switch" then R.SelectProjectInstance(project) end
        log("PASS " .. mode .. " " .. case)
        gfx.quit()
        for i = R.CountTracks(project) - 1, 0, -1 do R.DeleteTrack(R.GetTrack(project, i)) end
        R.defer = defer
    end
    workflow("vocals_hq", "success", 4, "en", "reaper_native")
    workflow("vocals_hq", "selected-output", 2, "en", "reaper_native")
    workflow("vocals_hq", "track-mute", 4, "en", "reaper_native")
    workflow("vocal_dereverb", "tab-switch", 6, "de", "classic")
    workflow("vocals_hq", "cancel-active", 0, "nl", "reaper_native")
    workflow("vocal_dereverb", "cancel-after-first", 0, "en", "reaper_native")
    workflow("vocals_hq", "cancel-at-import", 0, "en", "reaper_native")
    workflow("vocals_hq", "cancel-during-validation", 0, "en", "reaper_native")
    workflow("vocals_hq", "validator-timeout", 2, "en", "reaper_native")
    workflow("vocals_hq", "partial", 2, "nl", "reaper_native")
    workflow("vocals_hq", "launch-failure", 2, "en", "reaper_native")
    workflow("vocals_hq", "all-fail", 0, "en", "reaper_native")
    workflow("vocals_hq", "source-change", 0, "en", "reaper_native")
    workflow("vocals_hq", "first-mutation-fails", 0, "en", "reaper_native")
    workflow("vocal_dereverb", "second-import-fails", 0, "en", "reaper_native")
    workflow("vocals_hq", "second-import-midway", 0, "en", "reaper_native")
    workflow("vocal_dereverb", "second-import-midway", 0, "en", "reaper_native")
    workflow("vocal_dereverb", "second-import-without-redo", 0, "en", "reaper_native")
    workflow("vocal_dereverb", "first-mutation-fails", 0, "en", "reaper_native")
    workflow("vocals_hq", "mute-fails", 0, "en", "reaper_native")
    workflow("vocal_dereverb", "mute-fails", 0, "en", "reaper_native")

    local function single(mode, shouldCancel)
        R.defer = function() end
        local job = newFixture(project)[1]
        local before, previousUndo = projectState(project), R.Undo_CanUndo2(project)
        local id = "single-" .. mode .. "-" .. (shouldCancel and "cancel" or "success")
        job.trackDir = home .. "/" .. id
        assert(R.RecursiveCreateDirectory(job.trackDir, 0) > 0)
        job.inputFile, job.stdoutFile = job.trackDir .. "/input.wav", job.trackDir .. "/stdout.txt"
        write(job.inputFile, fileBytes(home .. "/fixture1.wav"))
        job.exitCodeFile, job.doneFile = job.trackDir .. "/exit_code.txt", job.trackDir .. "/done.txt"
        local context = {schema = 1, run_id = id, run_dir_name = id,
            started_utc = os.date("!%Y-%m-%dT%H:%M:%SZ"), project = PROJECT_CONTEXT.capture(R, job.item)}
        local args = { os.getenv("KR2_PYTHON"), "-B", os.getenv("KR2_MOCK"), job.inputFile, job.trackDir,
            mode, id, "single", id }
        for i, arg in ipairs(args) do args[i] = q(arg) end
        assert(R.ExecProcess(table.concat(args, " "), 15000):match("^0[\r\n]"))
        publish(job, 0)
        if shouldCancel then write(job.trackDir .. "/test_validator_delay", "5") end
        cancel, message, displayed = false, nil, {}
        api.startSingle(mode, context, job)
        if not shouldCancel then
            write(job.doneFile, "D")
            api.pumpSingle()
            assert(api.single.plusValidation == nil and not api.idle())
            write(job.doneFile, "DONE\n")
        end
        local deadline, frames, validator = R.time_precise() + 9, 0, nil
        repeat
            local start = R.time_precise()
            api.pumpSingle()
            if shouldCancel and api.single.plusValidation and exists(job.trackDir .. "/test_validator_started") then
                frames = frames + 1
                assert(R.time_precise() - start < 0.75, "single validation blocked REAPER frame")
                if frames == 3 then validator, cancel = api.single.plusValidation, true end
            end
            assert(R.time_precise() < deadline, message or "single operation did not finish")
            if not api.idle() then idleSleep() end
        until api.idle()
        local status = shouldCancel and "cancelled" or "completed"
        local marker = fileBytes(SW_LOG.getCurrentProcessingDir() .. "/" .. id .. ".json")
        assert(marker:find('"status": "' .. status .. '"', 1, true), message or marker)
        if shouldCancel then
            assert(validator and validator.finished and exists(validator.receipt .. ".cancel"))
            assert(not exists(job.trackDir .. "/test_validator_finished"))
            assert(table.concat(displayed, " "):find("Validating outputs", 1, true))
            assert(R.Undo_CanUndo2(project) == previousUndo and R.Undo_CanRedo2(project) == nil)
        else
            assert(R.CountTracks(project) == (mode == "vocals_hq" and 4 or 5))
            local result = projectState(project)
            assert(R.Undo_DoUndo2(project) ~= 0 and projectState(project) == before)
            assert(R.Undo_DoRedo2(project) ~= 0 and projectState(project) == result)
            assert(R.Undo_DoUndo2(project) ~= 0)
        end
        assert(projectState(project) == before)
        log("PASS " .. mode .. " single " .. status .. " live_frames=" .. frames)
        gfx.quit()
        for i = R.CountTracks(project) - 1, 0, -1 do R.DeleteTrack(R.GetTrack(project, i)) end
        R.defer = defer
    end
    for _, mode in ipairs({"vocals_hq", "vocal_dereverb"}) do
        single(mode, false)
        single(mode, true)
    end
end
local ok, err = xpcall(main, debug.traceback)
if not ok then log(err) end
log(ok and "PASS native REAPER" or "FAIL native REAPER")
report:close()
