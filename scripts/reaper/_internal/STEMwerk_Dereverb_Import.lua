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

-- THE authoritative completion gate. Returns (ok, reason, stems).
--   ok=false -> do not import; reason is one of the stable strings below.
function M.gateDereverbImport(state)
    state = state or {}
    if type(state.execProcess) ~= "function" or type(state.quoteArg) ~= "function"
        or not state.pythonPath or not state.validatorScript or not state.inputFile
        or not state.runId or state.runId == "" or not state.outputDir then
        return false, "dereverb_gate_validator_unavailable"
    end
    -- Only the committed Python validator parses JSON and reads WAV samples.
    -- Its length-prefixed response is decoded without evaluating or reparsing
    -- any worker-controlled JSON in Lua.
    local args = { state.pythonPath, "-B", state.validatorScript,
        "--dereverb-preimport", state.outputDir, state.stdoutFile,
        state.exitCodeFile, state.doneFile, state.inputFile, state.runId }
    local quoted = {}
    for i, arg in ipairs(args) do quoted[i] = state.quoteArg(arg) end
    local ok, rc, output = pcall(state.execProcess, table.concat(quoted, " "), 120000)
    if not ok or tonumber(rc) ~= 0 or type(output) ~= "string" then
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
    local dry, reverb = takePath(), takePath()
    if not dry or not reverb or pos <= #output then
        return false, "dereverb_gate_validator_response"
    end
    local stems = { dry = dry, reverb = reverb }
    approvedMaps[stems] = { dry = dry, reverb = reverb }
    return true, "ok", stems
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
    if settings.stemFileDestination ~= "temp" then
        return false, "dereverb_destination_unsupported"
    end
    return true, "ok"
end

-- Transaction-safe import of exactly two stems onto two NEW tracks.
-- reaper is passed explicitly (mock-testable). On any failure after the first
-- track is created, every created track is deleted (rollback) and the undo
-- block is closed. Returns (ok, reason, createdCount).
function M.importDereverbStems(reaper, stems, itemPos, itemLen)
    if not reaper or type(reaper.Undo_BeginBlock) ~= "function" or type(reaper.Undo_EndBlock) ~= "function"
        or type(reaper.CountTracks) ~= "function" or type(reaper.GetTrack) ~= "function" then
        return false, "dereverb_import_no_reaper", 0
    end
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
    local approval = approvedMaps[stems]
    if not approval or approval.dry ~= stems.dry or approval.reverb ~= stems.reverb then
        return false, "dereverb_import_unvalidated_paths", 0
    end
    -- Single-use capability: a second or substituted map cannot import.
    approvedMaps[stems] = nil
    if type(itemPos) ~= "number" or type(itemLen) ~= "number" or itemLen <= 0 then
        return false, "dereverb_import_invalid_timeline", 0
    end
    local createdTracks = {}
    local originalCount = reaper.CountTracks(0)
    if type(originalCount) ~= "number" then return false, "dereverb_import_track_count_unavailable", 0 end
    local undoOpen = false
    local ok, err = pcall(function()
        reaper.Undo_BeginBlock()
        undoOpen = true
        for _, key in ipairs({ "dry", "reverb" }) do
            local index = originalCount + #createdTracks
            reaper.InsertTrackAtIndex(index, false)
            if reaper.CountTracks(0) ~= index + 1 then error("insert_track_count_invalid") end
            local track = reaper.GetTrack(0, index)
            if not track then error("insert_track_pointer_missing") end
            table.insert(createdTracks, track)
            reaper.GetSetMediaTrackInfo_String(track, "P_NAME", key == "dry" and "Dry" or "Reverb", true)
            local item = reaper.AddMediaItemToTrack(track)
            if not item then error("add_item_failed") end
            local take = reaper.AddTakeToMediaItem(item)
            if not take then error("add_take_failed") end
            local src = reaper.PCM_Source_CreateFromFile(stems[key])
            if not src then error("pcm_source_missing") end
            reaper.SetMediaItemTake_Source(take, src)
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
        end
        reaper.Undo_EndBlock("STEMwerk De-Reverb", -1)
        undoOpen = false
    end)
    if not ok then
        -- Delete only our tracked tracks, then verify the project count. A
        -- failed pointer lookup or DeleteTrack requires undoing this block.
        for i = #createdTracks, 1, -1 do
            pcall(function() reaper.DeleteTrack(createdTracks[i]) end)
        end
        if undoOpen then
            pcall(function() reaper.Undo_EndBlock("STEMwerk De-Reverb failed", -1) end)
            undoOpen = false
        end
        if reaper.CountTracks(0) ~= originalCount and type(reaper.Undo_DoUndo2) == "function" then
            pcall(function() reaper.Undo_DoUndo2(0) end)
        end
        if reaper.CountTracks(0) ~= originalCount then
            return false, "dereverb_rollback_incomplete:" .. tostring(err), #createdTracks
        end
        return false, "dereverb_import_failed:" .. tostring(err), 0
    end
    return true, "ok", #createdTracks
end

return M
