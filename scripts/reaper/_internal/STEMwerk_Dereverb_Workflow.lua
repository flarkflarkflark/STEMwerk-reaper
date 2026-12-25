local M = {}

M.WORKFLOW_DEREVERB = "dereverb"
M.SOURCE_NORMAL = "normal"
M.MODEL_FILENAME = "Reverb_HQ_By_FoxJoy.onnx"
M.MODEL_MIN_BYTES = 66780123
M.EXPECTED_STEMS = { "dry", "reverb" }

function M.isDereverbMode(mode)
    return tostring(mode or "") == M.WORKFLOW_DEREVERB
end

function M.isDereverbSource(source)
    return tostring(source or "") == M.SOURCE_NORMAL
end

function M.buildDereverbRunOptions()
    return {
        workflowMode = M.WORKFLOW_DEREVERB,
        workflowSource = M.SOURCE_NORMAL,
    }
end

function M.dereverbAssets()
    return { { name = M.MODEL_FILENAME, minBytes = M.MODEL_MIN_BYTES } }
end

-- name/shortName are the technical identities; "detail" selects the
-- user-facing label and model details in STEMwerk_Main_Context.lua.
local viperxModel = { name = "ViperX 1297 BS-Roformer", shortName = "ViperX 1297", detail = "viperx" }

local plusSpecs = {
    vocals_hq = {
        labelKey = "workflow_vocals_hq_label",
        helpKey = "tooltip_preset_vocals_hq",
        models = { viperxModel },
        stems = {
            { id = "vocals", labelKey = "vocals", color = {255, 100, 100} },
            { id = "instrumental", labelKey = "plus_stem_instrumental", color = {100, 255, 150} },
        },
    },
    vocal_dereverb = {
        labelKey = "workflow_vocal_dereverb_label",
        helpKey = "tooltip_preset_vocal_dereverb",
        models = { viperxModel, { name = "FoxJoy De-Reverb", shortName = "FoxJoy", detail = "foxjoy" } },
        stems = {
            { id = "dry_vocal", labelKey = "plus_stem_dry_vocal", color = {255, 205, 90} },
            { id = "vocal_reverb", labelKey = "plus_stem_vocal_reverb", color = {120, 170, 255} },
            { id = "instrumental", labelKey = "plus_stem_instrumental", color = {100, 255, 150} },
        },
    },
}

M.plusModes = { "vocals_hq", "vocal_dereverb" }

function M.plusSpec(mode)
    return plusSpecs[mode]
end

function M.plusStemSet(mode, translate)
    local stems = {}
    for i, spec in ipairs(plusSpecs[mode].stems) do
        stems[i] = {
            id = spec.id, name = translate(spec.labelKey), labelKey = spec.labelKey,
            file = spec.id .. ".wav", color = spec.color, selected = true, key = tostring(i),
            persistSelection = false,
        }
    end
    return stems
end

-- "directml_unavailable[_reason]" rows are only shown, with the reason; they never run.
function M.plusRowBlocked(row)
    return tostring(row.type or ""):find("^directml_unavailable") ~= nil
end

function M.plusBlockedReasonKey(row)
    if row.type == "directml_unavailable_low_memory" then return "plus_low_memory_unavailable" end
    if row.type == "directml_unavailable_memory_unknown" then return "plus_memory_unknown_unavailable" end
    return tostring(row.name):find("780M", 1, true) and "plus_780m_unavailable" or "plus_gpu_unsupported"
end

function M.plusDeviceChoices(mode, records)
    local list = (records or {})[mode] or {}
    local best = nil
    for _, row in ipairs(list) do
        if row.id ~= "cpu" and not M.plusRowBlocked(row) then
            best = row
            break
        end
    end
    if not best then
        for _, row in ipairs(list) do
            if row.id == "cpu" then
                best = row
                break
            end
        end
    end
    local choices = {}
    if best then
        choices[#choices + 1] = {
            id = "auto",
            identity = best.identity,
            type = best.type,
            name = best.name,
            targetId = best.id,
        }
    end
    for _, row in ipairs(list) do
        choices[#choices + 1] = row
    end
    return choices
end

function M.findPlusDevice(mode, selection, records)
    local choices = M.plusDeviceChoices(mode, records)
    if not selection or not selection.id or selection.id == "auto" then
        for _, row in ipairs(choices) do
            if row.id == "auto" then return row end
        end
        return nil
    end
    for _, row in ipairs(choices) do
        if row.id ~= "auto" and not M.plusRowBlocked(row) then
            if selection.identity and selection.identity ~= "cpu" then
                if row.identity == selection.identity then return row end
            elseif row.id == selection.id then
                return row
            end
        end
    end
end

function M.buildPlusRunOptions(mode, stems, device, sourceItem, itemPos, itemLen, translate)
    local spec = plusSpecs[mode]
    if not spec or not device then return nil, "plus_device_unavailable" end
    local snapshot = {
        workflowMode = mode, workflowSource = M.SOURCE_NORMAL, model = "BS-Roformer-Viperx-1297",
        device = device.id, deviceIdentity = device.identity, deviceName = device.name,
        title = translate(spec.labelKey), entries = {}, selectedCount = 0,
        sourceItem = sourceItem, itemPos = itemPos, itemLen = itemLen,
    }
    for i, stem in ipairs(spec.stems) do
        local selected = stems[i] and stems[i].id == stem.id and stems[i].selected == true
        snapshot.entries[i] = {
            id = stem.id, name = translate(stem.labelKey), labelKey = stem.labelKey, selected = selected,
            color = {stem.color[1], stem.color[2], stem.color[3]},
        }
        if selected then snapshot.selectedCount = snapshot.selectedCount + 1 end
    end
    if snapshot.selectedCount == 0 then return nil, "plus_select_stem" end
    return snapshot
end

function M.verifyPlusRun(python, separator, run, quote, execute)
    if type(python) ~= "string" or python == "" or type(separator) ~= "string" or separator == "" then
        return false, "plus_preflight_error"
    end
    local args = { python, "-B", separator, "--plus-preflight", run.workflowMode,
        "--device", run.device, "--expected-workflow-adapter", run.deviceIdentity }
    local command = {}
    for i, arg in ipairs(args) do
        command[i] = quote(arg)
        if not command[i] then return false, "plus_preflight_error" end
    end
    local ok, code, output = pcall(execute, table.concat(command, " "), 120000)
    if not ok then return false, "plus_preflight_error", tostring(code) end
    if tonumber(code) == 0 and type(output) == "string"
        and output:match("^%s*STEMWERK_PLUS_READY%s*$") then
        return true
    end
    output = type(output) == "string" and output or ""
    local kind, details = output:match("^%s*(%u+):(.+)")
    if kind == "MODEL" then return false, "plus_models_missing", details end
    if kind == "DEVICE" then return false, "plus_device_unavailable", details end
    if output == "" then
        output = code == nil and "Readiness process did not return a status."
            or ("Readiness process exited with status " .. tostring(code) .. " without output.")
    end
    return false, "plus_preflight_error", output
end

function M.plusRunTitle(run, translate)
    local spec = run and M.plusSpec(run.workflowMode)
    if not spec then return nil end
    local title = translate(spec.labelKey)
    if (tonumber(run.jobCount) or 1) > 1 then
        title = string.format("%s (%d/%d)", title, tonumber(run.jobIndex) or 1, tonumber(run.jobCount))
    end
    return title
end

function M.plusActivityText(run, stage, percent, elapsed, translate)
    if not run then return nil end
    stage = tostring(stage or "")
    local chunks = stage:match("FoxJoy chunks (%d+/%d+)$") or stage:match("ViperX chunks (%d+/%d+)$")
    if chunks then
        return string.format(translate("plus_progress_chunks"), chunks) .. " · " .. elapsed
    end
    if stage:find("processing FoxJoy audio", 1, true) or stage:find("separating vocals and instrumental on ", 1, true) then
        return translate("plus_progress_audio_active") .. " · " .. elapsed
    end
    if stage:find("checking the graphics card", 1, true) then
        return translate("plus_progress_gpu_check") .. " · " .. elapsed
    end
    if stage:find("digital silence", 1, true) then
        return translate("plus_progress_silence") .. " · " .. elapsed
    end
    if stage:find("checking the vocal stem", 1, true) or stage:find("validat", 1, true) then
        return translate("plus_progress_validating") .. " · " .. elapsed
    end
end

function M.plusProgressLabel(mode, percent, translate, rawStage)
    if mode == "vocal_dereverb" then
        local lower = tostring(rawStage or ""):lower()
        if lower:find("stage 2", 1, true) or lower:find("foxjoy", 1, true) or lower:find("de-reverb", 1, true) then
            return translate("plus_progress_stage2")
        end
        if lower:find("stage 1", 1, true) or lower:find("viperx", 1, true) or lower:find("vocals hq", 1, true) then
            return translate("plus_progress_stage1")
        end
        return translate("progress_stage_processing") or "Processing"
    end
    return translate("workflow_vocals_hq_label")
end

-- ---------------------------------------------------------------------------
-- Plus selection and settings contract (Stage H1).
--
-- Pure functions over plain snapshots: no REAPER calls, so the contract is
-- testable without a running REAPER. The caller captures the selection.
-- ---------------------------------------------------------------------------

-- Destructive after-processing options are not yet transactionally proven for
-- the Plus importer. They are hidden in Plus mode and never applied; the
-- originals are kept and the run reports which persisted options were skipped.
M.PLUS_SUPPRESSED_SETTINGS = { "deleteOriginal", "deleteOriginalTrack", "muteSelection", "deleteSelection" }

-- Minimum overlap for time-selection targets, identical to the Normal resolver.
M.PLUS_MIN_OVERLAP_SEC = 1 / 100

-- Returns contract, nil or nil, reason. The contract never changes SETTINGS.
function M.plusSettingsContract(settings)
    settings = settings or {}
    if settings.createNewTracks ~= true then return nil, "plus_requires_new_tracks" end
    if settings.stemFileDestination ~= "temp" then return nil, "plus_requires_temp_storage" end
    local suppressed = {}
    for _, key in ipairs(M.PLUS_SUPPRESSED_SETTINGS) do
        if settings[key] then suppressed[#suppressed + 1] = key end
    end
    -- Same precedence as the Normal cleanup: a track-level option wins over
    -- the item-level one. A suppressed Delete track never degrades into a mute.
    local muteTrack = settings.muteOriginalTrack == true and settings.deleteOriginalTrack ~= true
    local muteItems = (not muteTrack) and settings.muteOriginal == true
        and settings.deleteOriginalTrack ~= true
    return { muteItems = muteItems, muteTrack = muteTrack, suppressed = suppressed }
end

local function itemProblem(item)
    if not item.hasTake then return "plus_selection_item_without_take" end
    if item.isMidi then return "plus_selection_contains_midi" end
    if type(item.len) ~= "number" or item.len <= 0 then return "plus_selection_item_empty" end
    return nil
end

local function fullJob(item)
    return { item = item.ref, track = item.track, start = item.pos, len = item.len, partial = false }
end

-- Resolve the Plus processing plan with the same precedence as Normal Stems:
--   1. selected items (time selection ignored),
--   2. otherwise items on selected tracks (time selection ignored),
--   3. otherwise items overlapping the time selection on all tracks,
--   4. otherwise nothing to process.
-- snapshot = {
--   selectedItems  = { item... },
--   selectedTracks = { { ref, audible, items = { item... } }... },
--   timeSelection  = { start = s, finish = e } or nil,
--   allItems       = { item... } (only needed for rule 3),
-- }
-- item = { ref, track, pos, len, hasTake, isMidi, audible }
-- Returns plan, nil or nil, reason. plan = { mode, jobs, timeSelectionIgnored, skippedMidi }.
function M.resolvePlusPlan(snapshot)
    snapshot = snapshot or {}
    local ts = snapshot.timeSelection
    local hasTs = type(ts) == "table" and type(ts.start) == "number" and type(ts.finish) == "number"
        and ts.finish > ts.start
    local selectedItems = snapshot.selectedItems or {}
    if #selectedItems > 0 then
        for _, item in ipairs(selectedItems) do
            local problem = itemProblem(item)
            if problem then return nil, problem end
        end
        local jobs = {}
        for _, item in ipairs(selectedItems) do
            if item.audible then jobs[#jobs + 1] = fullJob(item) end
        end
        if #jobs == 0 then
            -- Explicitly selected but muted items: process them anyway, as the
            -- Normal workflow keeps an explicit selection.
            for _, item in ipairs(selectedItems) do jobs[#jobs + 1] = fullJob(item) end
        end
        return { mode = "selected_items", jobs = jobs, timeSelectionIgnored = hasTs, skippedMidi = 0 }
    end

    local selectedTracks = snapshot.selectedTracks or {}
    if #selectedTracks > 0 then
        local jobs, anyAudible, skippedMidi = {}, false, 0
        for _, track in ipairs(selectedTracks) do
            if track.audible then
                anyAudible = true
                for _, item in ipairs(track.items or {}) do
                    if item.audible and item.hasTake and not item.isMidi
                        and type(item.len) == "number" and item.len > 0 then
                        jobs[#jobs + 1] = fullJob(item)
                    elseif item.isMidi then
                        skippedMidi = skippedMidi + 1
                    end
                end
            end
        end
        if not anyAudible then return nil, "plus_tracks_not_audible" end
        if #jobs == 0 then return nil, "plus_tracks_without_audio_items" end
        return { mode = "selected_tracks", jobs = jobs, timeSelectionIgnored = hasTs, skippedMidi = skippedMidi }
    end

    if hasTs then
        local jobs, skippedMidi = {}, 0
        for _, item in ipairs(snapshot.allItems or {}) do
            if type(item.pos) == "number" and type(item.len) == "number" then
                local s = math.max(item.pos, ts.start)
                local e = math.min(item.pos + item.len, ts.finish)
                if e - s > M.PLUS_MIN_OVERLAP_SEC and item.audible then
                    if item.isMidi then
                        skippedMidi = skippedMidi + 1
                    elseif item.hasTake then
                        jobs[#jobs + 1] = {
                            item = item.ref, track = item.track, start = s, len = e - s,
                            partial = (s > item.pos + 1e-9) or (e < item.pos + item.len - 1e-9),
                        }
                    end
                end
            end
        end
        if #jobs == 0 then return nil, "plus_time_selection_no_audio_items" end
        return { mode = "time_selection", jobs = jobs, timeSelectionIgnored = false, skippedMidi = skippedMidi }
    end

    return nil, "plus_nothing_selected"
end

-- After-processing actions for one job, derived from the contract.
function M.plusAfterActions(contract, job, jobs, currentIndex)
    if not contract or not job then return nil end
    local muteTrack = contract.muteTrack and job.track or nil
    if muteTrack and jobs and currentIndex then
        for i = currentIndex + 1, #jobs do
            if jobs[i].track == muteTrack then
                muteTrack = nil
                break
            end
        end
    end
    return {
        muteItem = contract.muteItems and job.item or nil,
        muteTrack = muteTrack,
    }
end

return M
