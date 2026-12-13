-- STEMwerk Main dialog context (Stage J1).
--
-- Pure module: no REAPER or gfx calls. It owns three contracts shared by the
-- Main GUI and the processing dispatch:
--   1. which workflow is active (workflowId / family),
--   2. which Main controls are meaningful for that workflow in Simple or
--      Advanced presentation (controls),
--   3. the effective, normalized processing options for that workflow
--      (effectiveSettings / effectiveOptions).
-- Simple and Advanced are presentation modes only. They read and write the
-- same SETTINGS table and never change a processing parameter by themselves.
local M = {}

M.UI_SIMPLE = "simple"
M.UI_ADVANCED = "advanced"
M.UI_MODE_KEY = "uiMode"
-- Width (in unscaled UI units) the Main columns need, margins included.
M.LAYOUT_W = 500

M.WORKFLOW_IDS = {
    "normal_fast", "normal_quality", "normal_6stem",
    "direct_kit", "kit_split", "vocals_hq", "vocal_dereverb",
}

local NORMAL_MODEL_WORKFLOW = {
    htdemucs = "normal_fast",
    htdemucs_ft = "normal_quality",
    htdemucs_6s = "normal_6stem",
}

local FAMILY = {
    normal_fast = "normal", normal_quality = "normal", normal_6stem = "normal",
    direct_kit = "drumkit", kit_split = "drumkit",
    vocals_hq = "plus", vocal_dereverb = "plus",
    dereverb = "dereverb",
}

-- Keys written by every SETTINGS_MOD.save() since 2.3.0. Their presence means
-- the profile already has established STEMwerk preferences.
M.ESTABLISHED_PROFILE_KEYS = { "createNewTracks", "model", "device", "stemFileDestination", "themePreset" }

function M.normalizeUiMode(value)
    local v = tostring(value or ""):lower()
    if v == M.UI_SIMPLE or v == M.UI_ADVANCED then return v end
    return nil
end

-- Migration policy: an explicit stored choice always wins. Without one, a
-- clean profile starts in Simple; a profile with established preferences
-- keeps the full (Advanced) interface it already knows.
-- getExt(key) -> string ("" when unset).
function M.resolveUiMode(getExt)
    local stored = M.normalizeUiMode(getExt(M.UI_MODE_KEY))
    if stored then return stored, "stored" end
    for _, key in ipairs(M.ESTABLISHED_PROFILE_KEYS) do
        if tostring(getExt(key) or "") ~= "" then
            return M.UI_ADVANCED, "migrated_existing_profile"
        end
    end
    return M.UI_SIMPLE, "clean_profile_default"
end

function M.workflowId(settings)
    settings = settings or {}
    local mode = tostring(settings.workflowMode or "")
    local source = tostring(settings.workflowSource or "")
    if mode == "vocals_hq" or mode == "vocal_dereverb" then return mode end
    if mode == "dereverb" then return "dereverb" end
    if mode == "drumkit" then
        if source == "dks_extract" then return "kit_split" end
        if source == "dks_direct" or source == "drumkit" then return "direct_kit" end
    end
    return NORMAL_MODEL_WORKFLOW[tostring(settings.model or "")] or "normal_fast"
end

function M.family(id)
    return FAMILY[tostring(id or "")] or "normal"
end

function M.isSixStem(id)
    return id == "normal_6stem"
end

-- Which Normal model keys (F/Q/S) and model radios are meaningful.
function M.modelChoiceApplies(id)
    local fam = M.family(id)
    return fam == "normal" or id == "kit_split"
end

-- Control visibility for the Main dialog. A control absent here is not drawn
-- and its value is not applied by effectiveOptions().
function M.controls(id, uiMode)
    local fam = M.family(id)
    local advanced = (uiMode == M.UI_ADVANCED)
    -- Every non-Plus workflow imports through the Normal stem importer.
    local normalLike = (fam ~= "plus")
    return {
        presets = (fam == "normal"),
        soloPresets = (fam == "normal") and advanced,
        stems = true,
        modelChoice = M.modelChoiceApplies(id),
        modelInfo = advanced and (fam == "plus" or id == "direct_kit"),
        processing = advanced and normalLike,
        tempFiles = advanced and normalLike,
        device = true,
        outputMode = advanced and normalLike,
        grouping = advanced and normalLike,
        storage = advanced and normalLike,
        fixedOutput = advanced and (fam == "plus"),
        after = advanced,
        afterDestructive = advanced and normalLike,
        folder = advanced and normalLike,
        outputSummary = not advanced,
    }
end

local function copy(t)
    local out = {}
    for k, v in pairs(t or {}) do out[k] = v end
    return out
end

local function normalizeGrouping(v)
    return tostring(v or ""):lower() == "source_track" and "source_track" or "per_item"
end

-- Settings as the selected workflow will actually use them. The Plus importer
-- supports New Tracks with Temp storage only, one track set per job, and no
-- folder; those values are fixed here instead of being refused later or
-- silently ignored. Destructive Plus options are left for the existing Plus
-- contract, which suppresses and reports them.
function M.effectiveSettings(settings, id)
    local eff = copy(settings)
    id = id or M.workflowId(settings)
    local fam = M.family(id)
    eff.outputGrouping = normalizeGrouping(eff.outputGrouping)
    if fam == "plus" then
        eff.createNewTracks = true
        eff.stemFileDestination = "temp"
        eff.outputGrouping = "per_item"
        eff.createFolder = false
        eff.postProcessTakes = "none"
        eff.parallelProcessing = false
    end
    return eff
end

-- Exploding takes replaces the original item with imported take items.
-- With New Tracks, account for the single importer's cleanup precedence
-- even when an old profile contains mutually exclusive flags together.
function M.sourceConfirmationKey(settings)
    if not settings.createNewTracks then
        local mode = settings.postProcessTakes
        if mode == "explode_new_tracks" then return "explode_to_new_tracks" end
        if mode == "explode_in_place" or mode == "explode_in_order" then return mode end
    elseif settings.deleteOriginalTrack then
        return "delete_track"
    elseif not settings.muteOriginalTrack then
        if settings.deleteOriginal then return "delete_original" end
        if settings.deleteSelection and not settings.muteOriginal and not settings.muteSelection then
            return "delete_selection"
        end
    end
end

-- Effective processing options in a flat, comparable form (tests, probes,
-- Simple-mode summary).
function M.effectiveOptions(id, settings)
    local fam = M.family(id)
    local eff = M.effectiveSettings(settings, id)
    local newTracks = eff.createNewTracks == true
    local opts = {
        workflow = id,
        family = fam,
        createNewTracks = newTracks,
        stemFileDestination = tostring(eff.stemFileDestination or "temp"),
        outputGrouping = newTracks and eff.outputGrouping or "n/a",
        createFolder = newTracks and eff.createFolder == true,
        colorMode = tostring(eff.colorMode or "both"),
        postProcessTakes = newTracks and "none" or tostring(eff.postProcessTakes or "none"),
        device = tostring(eff.device or "auto"),
        parallelProcessing = eff.parallelProcessing == true,
    }
    if fam == "normal" then
        opts.model = tostring(eff.model or "htdemucs")
    elseif id == "kit_split" then
        opts.model = "DrumSep MDX23C"
        opts.stage1Model = tostring(eff.model or "htdemucs")
    elseif id == "direct_kit" then
        opts.model = "DrumSep MDX23C"
    elseif fam == "plus" then
        opts.model = (id == "vocals_hq") and "BS-RoFormer" or "BS-RoFormer + MDX-Net"
    end
    -- Original-item handling follows the importer precedence: cleanup only
    -- runs for New Tracks; Plus supports the reversible mute actions only.
    local source = "kept"
    if newTracks then
        if fam == "plus" then
            if eff.muteOriginalTrack and not eff.deleteOriginalTrack then source = "track_muted"
            elseif eff.muteOriginal and not eff.deleteOriginalTrack then source = "item_muted" end
        else
            if eff.deleteOriginalTrack then source = "track_deleted"
            elseif eff.muteOriginalTrack then source = "track_muted"
            elseif eff.deleteOriginal then source = "item_deleted"
            elseif eff.muteOriginal then source = "item_muted"
            elseif eff.muteSelection then source = "selection_muted"
            elseif eff.deleteSelection then source = "selection_deleted" end
        end
    else
        source = "takes_added"
    end
    opts.source = source
    opts.destructive = (source == "track_deleted" or source == "item_deleted" or source == "selection_deleted")
    return opts
end

-- Proportional column layout: distributes contentW over the visible columns
-- by weight, caps each column at its optional maxW and centers the group.
-- Returns { [id] = { x = , w = }, ids in order at [1..n] }.
function M.columnLayout(columns, contentX, contentW, gutter)
    local total = 0
    for _, col in ipairs(columns) do total = total + (col.weight or 1) end
    local free = contentW - gutter * math.max(0, #columns - 1)
    local widths, used = {}, gutter * math.max(0, #columns - 1)
    for i, col in ipairs(columns) do
        local w = math.floor(free * (col.weight or 1) / total)
        if col.maxW and w > col.maxW then w = col.maxW end
        widths[i] = w
        used = used + w
    end
    local out = {}
    local x = contentX + math.floor((contentW - used) / 2)
    for i, col in ipairs(columns) do
        out[col.id] = { x = x, w = widths[i] }
        out[i] = col.id
        x = x + widths[i] + gutter
    end
    return out
end

-- Human-readable Plus model identities. Display labels are presentation
-- only; checkpoint names, registry ids and checksums are unchanged.
M.PLUS_MODEL_DETAILS = {
    viperx = {
        labelKey = "plus_model_roformer_hq", label = "RoFormer HQ",
        checkpoint = "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        catalog = "BS-Roformer-Viperx-1297",
        author = "ViperX (weights); Ultimate Vocal Remover project (hosting and configuration)",
        architecture = "BS-RoFormer (band-split RoFormer)",
        purposeKey = "plus_model_roformer_hq_purpose",
    },
    foxjoy = {
        labelKey = "plus_model_dereverb_hq", label = "De-Reverb HQ",
        checkpoint = "Reverb_HQ_By_FoxJoy.onnx",
        catalog = "Reverb HQ By FoxJoy",
        author = "FoxJoy; Ultimate Vocal Remover project",
        architecture = "MDX-Net (ONNX)",
        purposeKey = "plus_model_dereverb_hq_purpose",
    },
}

function M.plusModelTooltip(detail, translate)
    local tr = translate or function(_, fallback) return fallback end
    local purpose = tr(detail.purposeKey, "")
    local lines = {
        tr(detail.labelKey, detail.label),
        purpose,
        tr("model_detail_architecture", "Architecture") .. ": " .. detail.architecture,
        tr("model_detail_author", "Author") .. ": " .. detail.author,
        tr("model_detail_checkpoint", "Checkpoint") .. ": " .. detail.checkpoint,
        tr("model_detail_catalog", "Catalog name") .. ": " .. detail.catalog,
        tr("model_detail_backend", "Runs on CPU or on a qualified GPU; Auto only selects qualified GPUs."),
    }
    local out = {}
    for _, line in ipairs(lines) do if line ~= "" then out[#out + 1] = line end end
    return table.concat(out, "\n")
end

-- Stage K-R3.01: display labels go through the one shared hardware display-name
-- formatter. Guarded so this module also works when it is exercised on its own.
local function hardwareDisplayLabel(name)
    if type(DEVICE_RUNTIME) == "table" and type(DEVICE_RUNTIME.formatHardwareDisplayName) == "function" then
        return DEVICE_RUNTIME.formatHardwareDisplayName(name)
    end
    return tostring(name or "")
end

-- Shortened adapter name for an Auto label: "AMD Radeon RX 9070" -> "RX 9070".
local GPU_SUFFIXES = { XT = true, XTX = true, GRE = true, Ti = true, SUPER = true, Super = true }
function M.shortGpuName(name)
    local n = hardwareDisplayLabel(name):gsub("^%s+", ""):gsub("%s+$", "")
    for _, family in ipairs({ "RX", "RTX", "GTX" }) do
        local s, e, digits = n:find(family .. "%s*(%d+)")
        if s then
            local short = family .. " " .. digits
            local suffix = n:sub(e + 1):match("^%s*(%a+)")
            if suffix and GPU_SUFFIXES[suffix] then short = short .. " " .. suffix end
            return short
        end
    end
    n = n:gsub("^AMD%s+Radeon%s+", ""):gsub("^AMD%s+", ""):gsub("^NVIDIA%s+", ""):gsub("^GeForce%s+", "")
    n = n:gsub("%s+GPU$", ""):gsub("%s+Laptop$", "")
    return n
end

-- Predicted Auto label. predicted is the adapter name the existing Stage I1
-- prediction returns, or nil/"" when Auto would use CPU or is unknown.
function M.autoDeviceLabel(predicted, cpuLabel)
    local short = M.shortGpuName(predicted)
    if short ~= "" and short ~= "Auto" then
        return "Auto (" .. short .. ")"
    end
    if cpuLabel and cpuLabel ~= "" then return "Auto (" .. cpuLabel .. ")" end
    return "Auto"
end

return M
