-- STEMwerk_Dereverb_Import.lua
-- Pure helpers for De-Reverb import validation and transaction-safe import.
-- No reaper/gfx dependencies so this module can be unit-tested with a plain
-- Lua interpreter (reaper is passed in explicitly only to importDereverbStems).
--
-- The gateDereverbImport function is the SINGLE authoritative completion gate:
-- it delegates to the committed Python WAV validator. Nothing is imported
-- unless that read-only check proves the completed run and real audio files.

local M = {}
local approvedMaps = setmetatable({}, { __mode = "k" })
local pendingDereverbFidelity = nil

function M.setNextDereverbFidelity(fidelity)
    pendingDereverbFidelity = type(fidelity) == "table" and fidelity or nil
end

-- Optional host callbacks injected via configure(); the module stays pure and
-- unit-testable without them (colors are then simply not applied).
local C = {}

function M.configure(ctx)
    for k, v in pairs(ctx or {}) do C[k] = v end
end

M.EXPECTED_OUTPUTS_PER_ITEM = 2
M.METADATA_FILENAME = "dereverb_source_metadata.json"

-- The worker result and WAV contents are parsed only by the committed Python
-- validator. No worker-controlled JSON is parsed in REAPER's Lua callback.

function M.expectedTracksForItems(itemCount)
    local items = tonumber(itemCount) or 0
    if items < 0 then items = 0 end
    return items * M.EXPECTED_OUTPUTS_PER_ITEM
end

function M.validateImportResult(expected, imported)
    local exp = tonumber(expected) or 0
    local imp = tonumber(imported) or 0
    if exp <= 0 then return false, "dereverb_expected_outputs_missing" end
    if imp ~= exp then return false, "dereverb_import_count_mismatch" end
    return true, "ok"
end

local VALIDATOR_TIMEOUT_SECONDS = 120
local MAX_RECEIPT_BYTES = 4 + 3 + 3 * (10 + 32768)

local function validatorArguments(state)
    if not state.pythonPath or not state.validatorScript or not state.inputFile
        or not state.runId or state.runId == "" or not state.outputDir
        or not state.stdoutFile or not state.exitCodeFile or not state.doneFile then
        return nil
    end
    local plus = state.plusRun
    local keys = { "dry", "reverb" }
    local args = { state.pythonPath, "-B", state.validatorScript }
    if plus then
        args[#args + 1] = "--plus-preimport"
        args[#args + 1] = plus.workflowMode
        keys = {}
        for i, stem in ipairs(plus.entries) do keys[i] = stem.id end
    else
        args[#args + 1] = "--dereverb-preimport"
    end
    for _, arg in ipairs({ state.outputDir, state.stdoutFile, state.exitCodeFile, state.doneFile,
        state.inputFile, state.runId }) do
        args[#args + 1] = arg
    end
    if plus and state.jobId then args[#args + 1] = state.jobId end
    return args, keys
end

local function validatorCommand(args, quote)
    if type(quote) ~= "function" then return nil end
    local quoted = {}
    for i, arg in ipairs(args) do
        quoted[i] = quote(arg)
        if not quoted[i] then return nil end
    end
    return table.concat(quoted, " ")
end

-- Both transports decode the same Python validator response and mint the
-- same single-use approval. REAPER never parses worker-controlled JSON.
local function acceptValidatorResponse(keys, rc, output)
    if tonumber(rc) ~= 0 or type(output) ~= "string" then
        return false, "dereverb_gate_validator_failed:" .. tostring(output or rc)
    end
    local pos = 4
    if output:sub(1, 3) ~= "OK:" then return false, "dereverb_gate_validator_response" end
    local function takePath()
        local digits = output:sub(pos):match("^(%d+):")
        if not digits or #digits > 9 then return nil end
        local length = tonumber(digits)
        if not length or length < 1 or length > 32768 then return nil end
        pos = pos + #digits + 1
        local value = output:sub(pos, pos + length - 1)
        if #value ~= length then return nil end
        pos = pos + length
        return value
    end
    local stems, approval = {}, {}
    for _, key in ipairs(keys) do
        local path = takePath()
        if not path then return false, "dereverb_gate_validator_response" end
        stems[key], approval[key] = path, path
    end
    if pos <= #output then return false, "dereverb_gate_validator_response" end
    approvedMaps[stems] = approval
    return true, "ok", stems
end

function M.gateDereverbImport(state)
    state = state or {}
    local args, keys = validatorArguments(state)
    local cmd = args and validatorCommand(args, state.quoteArg)
    if not cmd or type(state.execProcess) ~= "function" then
        return false, "dereverb_gate_validator_unavailable"
    end
    local ok, rc, output = pcall(state.execProcess, cmd, VALIDATOR_TIMEOUT_SECONDS * 1000)
    if not ok then return acceptValidatorResponse(keys, nil, rc) end
    return acceptValidatorResponse(keys, rc, output)
end

-- The worker checks its own published files before it leaves and writes the answer the background
-- check would give, which saves starting Python twice more. Exit code and DONE marker stay required.
local function workerReceipt(state)
    local function marker(path)
        local file = io.open(path, "rb")
        if not file then return nil end
        local text = file:read(16)
        file:close()
        return text and text:match("^%s*(.-)%s*$")
    end
    if marker(state.exitCodeFile) ~= "0" or marker(state.doneFile) ~= "DONE" then return nil end
    local path = state.outputDir .. "/plus_validation_worker_" .. (state.runId:gsub("[^%w%-]", ""))
    if state.jobId then path = path .. "_" .. (state.jobId:gsub("[^%w%-]", "")) end
    path = path .. ".receipt"
    local file = io.open(path, "rb")
    if not file then return nil end
    file:close()
    return path
end

function M.startPlusValidation(state, now)
    local args, keys = validatorArguments(state)
    if not args or not state.plusRun or not C.dispatchValidation or not C.validationToken then
        return nil, "dereverb_gate_validator_unavailable"
    end
    local answered = workerReceipt(state)
    if answered then
        return { keys = keys, receipt = answered, deadline = now + VALIDATOR_TIMEOUT_SECONDS + 5 }
    end
    local token = C.validationToken()
    if type(token) ~= "string" or not token:match("^[a-fA-F0-9-]+$") then
        return nil, "dereverb_gate_validator_unavailable"
    end
    local receipt = state.outputDir .. "/plus_validation_" .. token .. ".receipt"
    for _, suffix in ipairs({ "", ".tmp", ".cancel" }) do
        local existing = io.open(receipt .. suffix, "rb")
        if existing then
            existing:close()
            return nil, "dereverb_gate_validator_response"
        end
    end
    args[4] = "--plus-preimport-background"
    table.insert(args, 5, receipt)
    local cmd = validatorCommand(args, state.quoteArg)
    if not cmd then return nil, "dereverb_gate_validator_unavailable" end
    local dispatched, started = pcall(C.dispatchValidation, cmd)
    if not dispatched or not started then return nil, "dereverb_gate_validator_launch_failed" end
    return {
        keys = keys, receipt = receipt,
        -- Python enforces the 120-second execution limit. This watchdog
        -- allows five seconds for process start and atomic publication.
        deadline = now + VALIDATOR_TIMEOUT_SECONDS + 5,
    }
end

function M.cancelPlusValidation(validation)
    if not validation or validation.finished then return end
    validation.finished = true
    local file = io.open(validation.receipt .. ".cancel", "wb")
    if file then file:close() end
end

-- Returns nil while pending, otherwise the same triple as the synchronous gate.
function M.pollPlusValidation(validation, now)
    if validation.finished then return false, "dereverb_gate_validator_finished" end
    if now > validation.deadline then
        M.cancelPlusValidation(validation)
        return false, "dereverb_gate_validator_timeout"
    end
    local file = io.open(validation.receipt, "rb")
    if not file then return nil end
    local payload = file:read(MAX_RECEIPT_BYTES + 1)
    file:close()
    validation.finished = true
    if not payload or #payload > MAX_RECEIPT_BYTES then
        return false, "dereverb_gate_validator_response"
    end
    local rc, output = payload:match("^(-?%d+)\n(.*)$")
    if not rc then return false, "dereverb_gate_validator_response" end
    return acceptValidatorResponse(validation.keys, rc, output)
end

-- De-Reverb must import to NEW tracks only; destructive/in-place modes are
-- refused fail-closed before any media is created.
function M.assertNewTracksOnly(settings)
    settings = settings or {}
    if settings.createNewTracks ~= true then
        return false, "dereverb_new_tracks_required"
    end
    if settings.deleteOriginal or settings.deleteOriginalTrack
        or settings.muteOriginal or settings.muteOriginalTrack
        or settings.muteSelection or settings.deleteSelection then
        return false, "dereverb_destructive_mode_rejected"
    end
    return true, "ok"
end

-- Moves validated stems to the chosen storage folder. The single-use approval
-- follows the files, so a map that was not approved is still refused.
function M.relocateApprovedStems(stems, relocate)
    local approval = approvedMaps[stems]
    if not approval then return false end
    for key, path in pairs(approval) do
        if stems[key] ~= path then return false end
    end
    local moved = relocate(stems)
    for key, path in pairs(approval) do
        local target = moved and moved[key] or path
        stems[key], approval[key] = target, target
    end
    return true
end

-- Transaction-safe import of exactly two stems onto two NEW tracks.
-- reaper is passed explicitly (mock-testable). On any failure after the first
-- track is created, every created track is deleted (rollback) and the undo
-- block is closed. Returns (ok, reason, createdCount).
-- opts.external_undo: the caller owns the surrounding Undo transaction (the
-- Plus multi-item coordinated import); this call then neither opens/closes
-- its own block nor invokes Undo_DoUndo2 on rollback.
local function importApprovedStems(reaper, stems, itemPos, itemLen, entries, title, plus, after, fidelity, opts)
    if not reaper or type(reaper.Undo_BeginBlock) ~= "function" or type(reaper.Undo_EndBlock) ~= "function"
        or type(reaper.CountTracks) ~= "function" or type(reaper.GetTrack) ~= "function" then
        return false, "dereverb_import_no_reaper", 0
    end
    local approval = approvedMaps[stems]
    if not approval or type(stems) ~= "table" then
        return false, "dereverb_import_unvalidated_paths", 0
    end
    for key, path in pairs(approval) do
        if stems[key] ~= path then return false, "dereverb_import_unvalidated_paths", 0 end
    end
    for key in pairs(stems) do
        if not approval[key] then return false, "dereverb_import_unvalidated_paths", 0 end
    end
    -- Single-use capability: a second or substituted map cannot import.
    approvedMaps[stems] = nil
    if type(itemPos) ~= "number" or type(itemLen) ~= "number" or itemLen <= 0 then
        return false, "dereverb_import_invalid_timeline", 0
    end
    local createdTracks, createdItems = {}, {}
    local originalCount = reaper.CountTracks(0)
    if type(originalCount) ~= "number" then return false, "dereverb_import_track_count_unavailable", 0 end
    -- Stage H2b: stems join the source track's folder level when the caller
    -- provides a placement; otherwise they are appended as before.
    if type(fidelity) ~= "table" then fidelity = nil end
    local baseIndex = originalCount
    if fidelity and type(fidelity.insertIndex) == "number" and fidelity.insertIndex >= 0
        and fidelity.insertIndex <= originalCount then
        baseIndex = math.floor(fidelity.insertIndex)
    end
    local externalUndo = type(opts) == "table" and opts.external_undo == true
    local undoOpen = false
    local mutedItem, mutedTrack = nil, nil
    local ok, err = pcall(function()
        if not externalUndo then
            reaper.Undo_BeginBlock()
            undoOpen = true
        end
        for _, entry in ipairs(entries) do
            local key = entry.id
            local index = baseIndex + #createdTracks
            reaper.InsertTrackAtIndex(index, false)
            if reaper.CountTracks(0) ~= originalCount + #createdTracks + 1 then error("insert_track_count_invalid") end
            local track = reaper.GetTrack(0, index)
            if not track then error("insert_track_pointer_missing") end
            table.insert(createdTracks, track)
            reaper.GetSetMediaTrackInfo_String(track, "P_NAME", entry.trackName or entry.name, true)
            if fidelity and fidelity.applyTrack then fidelity.applyTrack(track) end
            local item = reaper.AddMediaItemToTrack(track)
            if not item then error("add_item_failed") end
            createdItems[#createdItems + 1] = item
            local take = reaper.AddTakeToMediaItem(item)
            if not take then error("add_take_failed") end
            local src = reaper.PCM_Source_CreateFromFile(stems[key])
            if not src then error("pcm_source_missing") end
            if plus then
                local length, isQN = reaper.GetMediaSourceLength(src)
                if isQN or type(length) ~= "number" or math.abs(length - itemLen) > 0.001
                    or reaper.GetMediaSourceSampleRate(src) ~= 44100
                    or reaper.GetMediaSourceNumChannels(src) ~= 2 then
                    if reaper.PCM_Source_Destroy then reaper.PCM_Source_Destroy(src) end
                    error("pcm_source_format_or_duration_mismatch")
                end
            end
            reaper.SetMediaItemTake_Source(take, src)
            if entry.takeName then reaper.GetSetMediaItemTakeInfo_String(take, "P_NAME", entry.takeName, true) end
            local attached = reaper.GetMediaItemTake_Source(take)
            if not attached then error("pcm_source_not_attached") end
            local sourcePath = reaper.GetMediaSourceFileName(attached, "")
            local function comparable(path)
                local value = tostring(path or ""):gsub("\\", "/")
                return value:match("^%a:/") and value:lower() or value
            end
            if comparable(sourcePath) ~= comparable(stems[key]) then
                error("pcm_source_path_mismatch")
            end
            reaper.SetMediaItemInfo_Value(item, "D_POSITION", itemPos)
            reaper.SetMediaItemInfo_Value(item, "D_LENGTH", itemLen)
            if math.abs((reaper.GetMediaItemInfo_Value(item, "D_POSITION") or -1) - itemPos) > 0.000001
                or math.abs((reaper.GetMediaItemInfo_Value(item, "D_LENGTH") or -1) - itemLen) > 0.000001 then
                error("item_timeline_mismatch")
            end
            -- Retained source item/take state (gain, pan, fades, envelopes).
            if fidelity and fidelity.applyItem then fidelity.applyItem(item, take) end
            -- Same convention as the classic new-tracks import: the stem color
            -- goes on the track and the item, honoring the user's color mode
            -- through the injected HELPERS applicators.
            local rgb = entry.color
            if type(rgb) == "table" and C.rgbToReaperColor
                and C.applyTrackColor and C.applyItemColor then
                local native = C.rgbToReaperColor(rgb[1], rgb[2], rgb[3])
                C.applyTrackColor(track, native)
                C.applyItemColor(item, native)
            end
        end
        -- Non-destructive after-processing actions run last, inside the same
        -- undo block, and only once every stem track exists.
        if type(after) == "table" then
            if after.muteItem then
                if not reaper.ValidatePtr(after.muteItem, "MediaItem*") then error("after_mute_item_invalid") end
                mutedItem = { item = after.muteItem, previous = reaper.GetMediaItemInfo_Value(after.muteItem, "B_MUTE") }
                reaper.SetMediaItemInfo_Value(after.muteItem, "B_MUTE", 1)
            end
            if after.muteTrack then
                if not reaper.ValidatePtr(after.muteTrack, "MediaTrack*") then error("after_mute_track_invalid") end
                mutedTrack = { track = after.muteTrack, previous = reaper.GetMediaTrackInfo_Value(after.muteTrack, "B_MUTE") }
                reaper.SetMediaTrackInfo_Value(after.muteTrack, "B_MUTE", 1)
            end
        end
        if not externalUndo then
            reaper.Undo_EndBlock(title, -1)
            undoOpen = false
        end
    end)
    if not ok then
        if mutedTrack then
            pcall(function() reaper.SetMediaTrackInfo_Value(mutedTrack.track, "B_MUTE", mutedTrack.previous or 0) end)
        end
        if mutedItem then
            pcall(function() reaper.SetMediaItemInfo_Value(mutedItem.item, "B_MUTE", mutedItem.previous or 0) end)
        end
        -- Delete only our tracked tracks, then verify the project count. A
        -- failed pointer lookup or DeleteTrack requires undoing this block.
        for i = #createdTracks, 1, -1 do
            pcall(function() reaper.DeleteTrack(createdTracks[i]) end)
        end
        if undoOpen then
            pcall(function() reaper.Undo_EndBlock(title .. " failed", -1) end)
            undoOpen = false
        end
        if not externalUndo and reaper.CountTracks(0) ~= originalCount and type(reaper.Undo_DoUndo2) == "function" then
            pcall(function() reaper.Undo_DoUndo2(0) end)
        end
        if reaper.CountTracks(0) ~= originalCount then
            return false, "dereverb_rollback_incomplete:" .. tostring(err), #createdTracks
        end
        return false, "dereverb_import_failed:" .. tostring(err), 0
    end
    if externalUndo and opts.deferPeaks then
        opts.deferPeaks(createdItems)
    elseif C.deferImportedPeakBuild then
        C.deferImportedPeakBuild(createdItems)
    end
    return true, "ok", #createdTracks
end

function M.importDereverbStems(reaper, stems, itemPos, itemLen)
    local fidelity = pendingDereverbFidelity
    pendingDereverbFidelity = nil
    if not stems or type(stems.dry) ~= "string" or type(stems.reverb) ~= "string"
        or stems.dry == stems.reverb then
        return false, "dereverb_import_contract_invalid", 0
    end
    local keys = 0
    for key in pairs(stems) do
        if key ~= "dry" and key ~= "reverb" then return false, "dereverb_import_contract_invalid", 0 end
        keys = keys + 1
    end
    if keys ~= 2 then return false, "dereverb_import_contract_invalid", 0 end
    return importApprovedStems(reaper, stems, itemPos, itemLen, {
        { id = "dry", name = "Dry" }, { id = "reverb", name = "Reverb" },
    }, "STEMwerk De-Reverb", false, nil, fidelity)
end

function M.importPlusStems(reaper, stems, snapshot, opts)
    local selected = {}
    for _, entry in ipairs(snapshot.entries) do
        if entry.selected then
            -- Same track and take names as the classic import.
            local names = C.stemOutputNames and C.stemOutputNames(snapshot.sourceItem, entry.name)
            selected[#selected + 1] = {
                id = entry.id, name = entry.name, color = entry.color,
                trackName = names and names.trackName, takeName = names and names.takeName,
            }
        end
    end
    if #selected ~= snapshot.selectedCount or #selected == 0 then
        return false, "plus_import_selection_invalid", 0
    end
    local after
    if not (opts and opts.defer_source_actions) then after = snapshot.after end
    return importApprovedStems(reaper, stems, snapshot.itemPos, snapshot.itemLen, selected,
        "STEMwerk " .. snapshot.title, true, after, snapshot.fidelity, opts)
end

-- Both Plus workflows share one journal across all selected job imports.
function M.importPlusOperation(reaper, project, jobs, title, muteSources, onJobStart)
    local mutes = {}
    for _, job in ipairs(jobs) do
        local run = job.plusRunOptions
        local after = muteSources and run.after
        if after and after.muteItem then
            if not reaper.ValidatePtr2(project, after.muteItem, "MediaItem*") then
                return false, "plus_multi_source_changed"
            end
            mutes[#mutes + 1] = {
                target = after.muteItem, item = true,
                previous = reaper.GetMediaItemInfo_Value(after.muteItem, "B_MUTE_ACTUAL"),
                solo = reaper.GetMediaItemInfo_Value(after.muteItem, "C_MUTE_SOLO"),
            }
        end
        if after and after.muteTrack then
            if not reaper.ValidatePtr2(project, after.muteTrack, "MediaTrack*") then
                return false, "plus_multi_source_changed"
            end
            mutes[#mutes + 1] = {
                target = after.muteTrack, previous = reaper.GetMediaTrackInfo_Value(after.muteTrack, "B_MUTE"),
            }
        end
    end

    local peaks, originalTracks = {}, {}
    for index = 0, reaper.CountTracks(project) - 1 do
        local track = reaper.GetTrack(project, index)
        if not track then return false, "plus_multi_source_changed" end
        originalTracks[#originalTracks + 1] = track
        originalTracks[track] = true
    end
    -- A REAPER Undo block can replace the user's upcoming Redo even if all
    -- edits were reversed before EndBlock. Keep this callback synchronous and
    -- publish one native Undo state only after every project edit succeeds.
    local appliedMutes = 0
    reaper.PreventUIRefresh(1)
    local ok, reason = pcall(function()
        for _, job in ipairs(jobs) do
            local run = job.plusRunOptions
            if onJobStart then onJobStart(job) end
            local didImport, failure, count = M.importPlusStems(reaper, job.resolvedStems, run, {
                external_undo = true,
                defer_source_actions = true,
                deferPeaks = function(items)
                    for _, item in ipairs(items) do peaks[#peaks + 1] = item end
                end,
            })
            if not didImport or count ~= run.selectedCount then error(failure or "plus_import_failed", 0) end
            job.importedCount = count
        end
        -- Defer source mutes until every selected stem was attached. On a
        -- partial worker result, no source actions were entered in the journal.
        for index, mute in ipairs(mutes) do
            appliedMutes = index
            local set = mute.item and reaper.SetMediaItemInfo_Value or reaper.SetMediaTrackInfo_Value
            if not set(mute.target, "B_MUTE", 1) then error("plus_source_mute_failed", 0) end
        end
    end)
    if not ok then
        local restored = true
        for index = appliedMutes, 1, -1 do
            local mute = mutes[index]
            local checked, matched = pcall(function()
                if mute.item then
                    local get, set = reaper.GetMediaItemInfo_Value, reaper.SetMediaItemInfo_Value
                    if get(mute.target, "B_MUTE_ACTUAL") ~= mute.previous then
                        set(mute.target, "B_MUTE_ACTUAL", mute.previous)
                    end
                    if get(mute.target, "C_MUTE_SOLO") ~= mute.solo then
                        set(mute.target, "C_MUTE_SOLO", mute.solo)
                    end
                    return get(mute.target, "B_MUTE_ACTUAL") == mute.previous and get(mute.target, "C_MUTE_SOLO") == mute.solo
                end
                local get, set = reaper.GetMediaTrackInfo_Value, reaper.SetMediaTrackInfo_Value
                if get(mute.target, "B_MUTE") ~= mute.previous then set(mute.target, "B_MUTE", mute.previous) end
                return get(mute.target, "B_MUTE") == mute.previous
            end)
            restored = restored and checked and matched
        end
        -- Only this callback can insert tracks during the transaction.
        -- Compare against the original pointers so an insertion whose
        -- subsequent pointer lookup failed is also removed.
        for index = reaper.CountTracks(project) - 1, 0, -1 do
            local track = reaper.GetTrack(project, index)
            if track and not originalTracks[track] then pcall(reaper.DeleteTrack, track) end
        end
        restored = restored and reaper.CountTracks(project) == #originalTracks
        for index, track in ipairs(originalTracks) do
            restored = restored and reaper.GetTrack(project, index - 1) == track
        end
        reaper.PreventUIRefresh(-1)
        reaper.UpdateArrange()
        if not restored then
            return false, "plus_multi_rollback_failed"
        end
        return false, tostring(reason)
    end
    -- Track configuration (1) and media items (4). REAPER owns the Undo
    -- snapshot and can replay the entire successfully imported operation.
    reaper.Undo_OnStateChangeEx2(project, title, 5, -1)
    reaper.PreventUIRefresh(-1)
    return true, "ok", peaks
end

return M
