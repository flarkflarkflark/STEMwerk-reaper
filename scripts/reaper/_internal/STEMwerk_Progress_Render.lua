-- STEMwerk_Progress_Render.lua
-- Progress window UI helpers: text/stage formatting, terminal FX animation,
-- waveform state, window resize helper.
-- Loaded at startup; call configure() once progressState is available.

local M = {}

local PROGRESS_BASE_W = 480
local PROGRESS_BASE_H = 420

-- Injected at runtime via configure() for functions that need progressState.
local _deps = {}

function M.configure(deps)
    _deps.progressState               = deps.progressState
    _deps.getProcessingWindowTitle    = deps.getProcessingWindowTitle
    _deps.warnMissingJsWindowStyleApi = deps.warnMissingJsWindowStyleApi
    _deps.models                      = deps.models
    _deps.dksModel                    = deps.dksModel
    _deps.plusSpecFn                  = deps.plusSpecFn
    _deps.plusModelDetails            = deps.plusModelDetails
    _deps.truncateUtf8ToWidth         = deps.truncateUtf8ToWidth
end

-- ── Cancel button ─────────────────────────────────────────────────────────────

-- The progress windows redraw 8 to 20 times a second, so a short click can start
-- and end between two frames. This watches the button on every defer tick. A
-- button still held from "Process" does not count: it must have been up first.
function M.cancelPressed(state)
    local down = ((tonumber(gfx.mouse_cap) or 0) & 1) == 1
    local pressed = down and state.tickWasMouseDown == false
    state.tickWasMouseDown = down
    local r = state.cancelRect
    if not pressed or not r then return false end
    local x, y = gfx.mouse_x, gfx.mouse_y
    return x >= r[1] and x <= r[1] + r[3] and y >= r[2] and y <= r[2] + r[4]
end

-- ── Text helpers ──────────────────────────────────────────────────────────────

local function progressUiLabel(key, fallback)
    local translated = T(key)
    local rawKey = tostring(key or "")
    local humanized = rawKey:gsub("_", " ")
    if translated == nil then
        return fallback
    end
    translated = tostring(translated)
    if translated == "" or translated == rawKey or translated == humanized then
        return fallback
    end
    return translated
end

local function progressWorkflowSource()
    local ps = _deps.progressState or {}
    return tostring(ps.workflowSource or "")
end

local function isExtractDrumKitProgress()
    return progressWorkflowSource() == "dks_extract"
end

local function isDirectDrumKitProgress()
    return progressWorkflowSource() == "dks_direct"
end

local function stagePrefixLabel(stageIndex)
    if stageIndex == 1 then
        return progressUiLabel("progress_stage_label_1_of_2", "Stage 1/2")
    elseif stageIndex == 2 then
        return progressUiLabel("progress_stage_label_2_of_2", "Stage 2/2")
    end
    return ""
end

local function inferDrumKitStageIndex(stageText, counter, explicitStageIndex)
    local explicit = tonumber(explicitStageIndex)
    if explicit == 1 or explicit == 2 then
        return explicit
    end
    if type(counter) == "table" then
        if counter.key == "Demucs:segments" then return 1 end
        if counter.key == "DrumSep:batches" then return 2 end
    end
    local lower = tostring(stageText or ""):lower()
    if lower:find("stage 1", 1, true)
        or lower:find("extracting drums", 1, true)
        or lower:find("demucs segments", 1, true)
    then
        return 1
    end
    if (lower:find("stage 2", 1, true) and not lower:find("preparing kit split stage 2", 1, true))
        or lower:find("drumsep batches", 1, true)
        or lower:find("loading drum model", 1, true)
        or lower:find("queued for drumsep", 1, true)
        or lower:find("starting drum kit runtime", 1, true)
        or lower:find("splitting drum kit", 1, true)
        or lower:find("writing drum tracks", 1, true)
        or lower:find("drumsep stage2 separating kit stems", 1, true)
    then
        return 2
    end
    return nil
end

-- Only these worker messages carry measured work units. Their counters are
-- stage-local; none is a unique-audio-duration or whole-workflow counter.
local function parseWorkCounter(stage)
    local text = tostring(stage or "")
    local kind, count, total = text:match("(ViperX) chunks (%d+)/(%d+)")
    local unit = "chunks"
    if not kind then kind, count, total = text:match("(FoxJoy) chunks (%d+)/(%d+)") end
    if not kind then
        kind, count, total = text:match("(DrumSep) batches (%d+)/(%d+)")
        unit = "batches"
    end
    local pass, passes
    if not kind then
        kind, count, total, pass, passes = text:match("(Demucs) segments (%d+)/(%d+) pass (%d+)/(%d+)")
        unit = "segments"
        pass, passes = tonumber(pass), tonumber(passes)
        if kind and (pass < 1 or pass > passes) then return nil end
    end
    count, total = tonumber(count), tonumber(total)
    if not kind or not count or not total or total <= 0 or count < 0 or count > total then return nil end
    return { key = kind .. ":" .. unit, count = count, total = total, unit = unit, pass = pass, passes = passes,
        passLocal = pass ~= nil and text:find("(pass-local)", 1, true) ~= nil }
end

local function workCounterText(counter)
    if not counter then return nil end
    local fraction = string.format("%d/%d", counter.count, counter.total)
    if counter.unit == "segments" then
        return string.format(progressUiLabel("progress_demucs_segments", "%s segments processed · pass %d/%d"),
            fraction, counter.pass, counter.passes)
    end
    if counter.unit == "batches" then
        return string.format(progressUiLabel("progress_batches", "%s batches processed"), fraction)
    end
    return string.format(progressUiLabel("plus_progress_chunks", "%s chunks processed"), fraction)
end

local function counterPercent(counter)
    if type(counter) ~= "table" then return nil end
    local count = tonumber(counter.count)
    local total = tonumber(counter.total)
    if not count or not total or total <= 0 or count < 0 or count > total then return nil end
    local fraction = count / total
    if counter.passLocal then
        fraction = ((counter.pass - 1) + fraction) / counter.passes
    end
    return math.floor(fraction * 100)
end

local function inferPlusStageIndex(workflowMode, rawStage, rawPercent)
    if workflowMode ~= "vocal_dereverb" then return nil end
    local lower = tostring(rawStage or ""):lower()
    if lower:find("stage 2/2", 1, true) or lower:find("stage 2", 1, true)
        or lower:find("foxjoy", 1, true) or lower:find("de-reverb", 1, true) then
        return 2
    end
    if lower:find("stage 1/2", 1, true) or lower:find("stage 1", 1, true)
        or lower:find("viperx", 1, true) or lower:find("vocals hq", 1, true) then
        return 1
    end
    return nil
end

local function resolveStageIndex(opts)
    opts = opts or {}
    local wfSource = tostring(opts.workflowSource or progressWorkflowSource() or "")
    local wfMode = tostring(opts.workflowMode or "")
    local explicit = tonumber(opts.stageIndex)
    if wfMode == "vocal_dereverb" then
        if explicit == 1 or explicit == 2 then return explicit end
        local c = opts.counter
        if type(c) == "table" then
            if c.key == "ViperX:chunks" then return 1 end
            if c.key == "FoxJoy:chunks" then return 2 end
        end
        return inferPlusStageIndex(wfMode, opts.rawStage or opts.stage, opts.rawPercent)
    end
    if wfSource == "dks_extract" then
        if explicit == 1 or explicit == 2 then return explicit end
        local raw = (opts.rawStage ~= nil and opts.rawStage ~= "") and opts.rawStage or opts.stage
        return inferDrumKitStageIndex(raw, opts.counter, explicit)
    end
    return nil
end

local function stripStagePrefix(text)
    local out = tostring(text or "")
    for _, label in ipairs({
        progressUiLabel("progress_stage_label_1_of_2", "Stage 1/2"),
        progressUiLabel("progress_stage_label_2_of_2", "Stage 2/2"),
        "Stage 1/2", "Stage 2/2",
        "Fase 1/2", "Fase 2/2",
        "Stufe 1/2", "Stufe 2/2",
        "Stap 1/2", "Stap 2/2",
        "Schritt 1/2", "Schritt 2/2",
    }) do
        if label ~= "" and out:find(label, 1, true) == 1 then
            local rest = out:sub(#label + 1):gsub("^%s*[:%-%·—]+%s*", "")
            if rest ~= "" then
                return rest
            end
        end
    end
    out = out:gsub("^[Ss]tage%s+%d+/%d+%s*[:%-%·—]*%s*", "")
    out = out:gsub("^[Ff]ase%s+%d+/%d+%s*[:%-%·—]*%s*", "")
    out = out:gsub("^[Ss]tufe%s+%d+/%d+%s*[:%-%·—]*%s*", "")
    return out
end

-- Stage K-R3.05 (presentation only): a display that shows a measured work counter
-- keeps its explicit stage label alongside it. The label comes from the stage
-- metadata of the same job the caller supplies (workflow source/mode plus that
-- job's own raw stage text), so jobs in different stages keep their own labels;
-- nothing here reads another job's counters, percentages or metadata. Single-stage
-- workflows return the text unchanged, and text that already carries the stage
-- label is never labelled twice. Unknown stage metadata produces no label rather
-- than a guess, and the counters, percentages and ETA logic are untouched.
local function composeStageLabelResolved(displayText, workflowSource, workflowMode, rawStage, rawPercent, stageIndex, counter)
    local text = tostring(displayText or "")
    local idx = resolveStageIndex({
        workflowSource = workflowSource,
        workflowMode = workflowMode,
        rawStage = rawStage,
        rawPercent = rawPercent,
        stageIndex = stageIndex,
        counter = counter,
    })
    local prefix = stagePrefixLabel(idx)
    if prefix == "" then return text end
    if text == "" then return prefix end
    if text:find(prefix, 1, true) == 1 then return text end
    return prefix .. " · " .. text
end

local function composeStageLabel(displayText, workflowSource, workflowMode, rawStage, rawPercent)
    return composeStageLabelResolved(
        displayText,
        workflowSource,
        workflowMode,
        rawStage,
        rawPercent,
        nil,
        parseWorkCounter(rawStage)
    )
end

local function composeMultiTrackQueueSummary(jobs, workflowSource, trFn)
    local finished, active, firstActive = 0, 0, nil
    for _, job in ipairs(jobs or {}) do
        if job.done then
            finished = finished + 1
        elseif job.startTime then
            active = active + 1
            if not firstActive then firstActive = job end
        end
    end
    local fmt = type(trFn) == "function"
        and trFn("progress_source_jobs", "%d/%d source jobs finished")
        or progressUiLabel("progress_source_jobs", "%d/%d source jobs finished")
    local text = string.format(fmt, finished, #(jobs or {}))
    if active == 1 and firstActive and firstActive.counter then
        text = text .. string.format(" · #%02d: ", tonumber(firstActive.index) or 1)
            .. composeStageLabelResolved(
                workCounterText(firstActive.counter),
                tostring(firstActive.workflowSource or workflowSource or ""),
                firstActive.workflowMode,
                firstActive.rawStage or firstActive.stage,
                firstActive.rawPercent,
                firstActive.stageIndex,
                firstActive.counter
            )
    end
    return text
end

-- A stage ETA needs at least three distinct counter observations spanning ten
-- seconds. Reset on a stage/total change; suppress during long plateaus.
local function observeCounterEta(state, counter, now)
    if type(state) ~= "table" then return nil end
    now = tonumber(now)
    if not counter or not now or now ~= now or now == math.huge or now < 0 then
        state.counterEta = nil
        state.counterEtaId = nil
        state.counterEtaCount = nil
        state.counterEtaAt = nil
        state.counterEtaFirstCount = nil
        state.counterEtaFirstAt = nil
        state.counterEtaObservations = nil
        state.counterEtaRate = nil
        state.counterEtaLastEstimatedCount = nil
        return nil
    end
    -- A pass-local counter is measured in passes, like the percentage, so the
    -- estimate includes the passes still to come. One counter step is `step`.
    local position, final, step = counter.count, counter.total, 1
    if counter.passLocal then
        step = 1 / counter.total
        position, final = counter.pass - 1 + counter.count * step, counter.passes
    end
    local id = counter.key .. ":" .. (counter.passLocal and ("passes" .. counter.passes) or counter.total)
    if state.counterEtaId ~= id or (state.counterEtaCount and position < state.counterEtaCount)
        or (state.counterEtaAt and now < state.counterEtaAt) then
        state.counterEtaId = id
        state.counterEtaCount = nil
        state.counterEtaFirstCount = position
        state.counterEtaFirstAt = now
        state.counterEtaObservations = 1
        state.counterEtaRate = nil
        state.counterEtaLastEstimatedCount = nil
        state.counterEta = nil
    elseif position > (state.counterEtaCount or -1) then
        state.counterEtaObservations = (state.counterEtaObservations or 1) + 1
    end
    if position ~= state.counterEtaCount then state.counterEtaAt = now end
    state.counterEtaCount = position
    local gained = position - (state.counterEtaFirstCount or position)
    local span = now - (state.counterEtaFirstAt or now)
    if gained <= 0 or span < 10 or (state.counterEtaObservations or 0) < 3 or position >= final then
        state.counterEta = nil
        return nil
    end
    if position > (state.counterEtaLastEstimatedCount or -1) then
        state.counterEtaRate = span / gained
        state.counterEtaLastEstimatedCount = position
    end
    local secondsPerUnit = state.counterEtaRate or (span / gained)
    if now - (state.counterEtaAt or now) > math.max(15, secondsPerUnit * step * 2.5) then
        state.counterEta = nil
        return nil
    end
    local estimate = (final - position) * secondsPerUnit
    if estimate ~= estimate or estimate == math.huge or estimate <= 0 then return nil end
    if state.counterEta then estimate = state.counterEta * 0.8 + estimate * 0.2 end
    state.counterEta = estimate
    return math.floor(estimate + 0.5)
end

local function multiTrackProgressTotalUnits(sourceCount, workflowSource)
    local count = math.max(0, tonumber(sourceCount) or 0)
    return workflowSource == "dks_extract" and count * 2 or count
end

local function normalizeMultiTrackProgress(rawPercent, stage, workflowSource, previousPercent)
    local percent = math.max(0, math.min(99, tonumber(rawPercent) or 0))
    if workflowSource == "dks_extract" then
        local stageIndex = inferDrumKitStageIndex(stage)
        local lowerStage = tostring(stage or ""):lower()
        if stageIndex == 1 then
            percent = math.min(49, percent)
        elseif stageIndex == 2 then
            if lowerStage:find("splitting drum kit", 1, true)
                or lowerStage:find("drumsep stage2 separating kit stems", 1, true) then
                percent = 50 + math.floor(percent * 0.45)
            elseif lowerStage:find("writing drum tracks", 1, true) then
                percent = math.max(95, percent)
            else
                percent = math.max(50, percent)
            end
        end
    end
    return math.max(tonumber(previousPercent) or 0, math.max(0, math.min(99, percent)))
end

local function drumKitStageBaseLabel(stageIndex)
    if isDirectDrumKitProgress() then
        return progressUiLabel("progress_stage_preparing_direct_drum_kit", "Creating drum parts…")
    end
    if isExtractDrumKitProgress() then
        if stageIndex == 1 then
            return progressUiLabel("progress_stage_extracting_drums", "Isolating drums…")
        end
        if stageIndex == 2 then
            return progressUiLabel("progress_stage_splitting_drum_kit", "Stage 2/2: Creating drum parts…")
        end
    end
    return nil
end

local function decorateDrumKitStage(stageText, rawStage, explicitStageIndex, counter)
    if not isExtractDrumKitProgress() then
        return stageText
    end
    local stageIndex = inferDrumKitStageIndex(rawStage or stageText, counter, explicitStageIndex)
    if not stageIndex then
        return stageText
    end
    local prefix = stagePrefixLabel(stageIndex)
    if prefix == "" then
        return stageText
    end
    local normalized = tostring(stageText or ""):gsub("^%s+", ""):gsub("%s+$", "")
    if normalized == "" then
        return prefix
    end
    if normalized:find(prefix, 1, true) == 1 then
        return normalized
    end
    return prefix .. ": " .. normalized
end

local function normalizeProgressStage(stage, stageOpts)
    stageOpts = type(stageOpts) == "table" and stageOpts or nil
    local rawStage = tostring(stage or "")
    local authRaw = (stageOpts and stageOpts.rawStage ~= nil and stageOpts.rawStage ~= "")
        and tostring(stageOpts.rawStage) or rawStage
    stage = rawStage
    stage = stage:gsub("%s*%b[]", "")
    stage = stage:gsub("%s*%b()", "")
    stage = stage:gsub("%s+", " "):gsub("^%s+", ""):gsub("%s+$", "")
    stage = stage:gsub("^[Ss]tage%s+%d+/%d+%s*:%s*", "")
    stage = stage:gsub("^[Ss]tap%s+%d+/%d+%s*:%s*", "")
    stage = stage:gsub("^[Ss]chritt%s+%d+/%d+%s*:%s*", "")
    if not isExtractDrumKitProgress() then
        stage = stage:gsub("^[Ss]tage%s+%d+/%d+%s*%-%s*[^:]+:%s*", "")
        stage = stage:gsub("^[Ff]ase%s+%d+/%d+%s*%-%s*[^:]+:%s*", "")
        stage = stage:gsub("^[Ss]tufe%s+%d+/%d+%s*%-%s*[^:]+:%s*", "")
        stage = stage:gsub("^[Ss]tage%s+%d+/%d+%s*—%s*[^:]+:%s*", "")
        stage = stage:gsub("^[Ff]ase%s+%d+/%d+%s*—%s*[^:]+:%s*", "")
        stage = stage:gsub("^[Ss]tufe%s+%d+/%d+%s*—%s*[^:]+:%s*", "")
        stage = stage:gsub("^[Ff]ase%s+%d+/%d+%s*:%s*", "")
        stage = stage:gsub("^[Ss]tufe%s+%d+/%d+%s*:%s*", "")
    end
    local lower = stage:lower()
    local flat = lower:gsub("[%s%.:]+$", "")
    local counter = (stageOpts and stageOpts.counter) or parseWorkCounter(authRaw)
    local stageIndex = isExtractDrumKitProgress() and inferDrumKitStageIndex(authRaw, counter, stageOpts and stageOpts.stageIndex) or nil
    if counter and counter.unit == "segments" then
        local label = drumKitStageBaseLabel(stageIndex)
            or progressUiLabel("progress_stage_processing", "Processing")
        return decorateDrumKitStage(label, authRaw, stageIndex, counter)
    end
    if isDirectDrumKitProgress() and stage ~= "" then
        if flat == "starting drum kit runtime"
            or flat == "preparing direct drum kit"
            or flat == "splitting drum kit"
            or flat == "writing drum tracks"
            or flat == "drumsep stage2 separating kit stems"
        then
            local directLabel = drumKitStageBaseLabel(nil)
            if directLabel and directLabel ~= "" then
                stage = directLabel
                lower = stage:lower()
                flat = lower:gsub("[%s%.:]+$", "")
            end
        end
    elseif isExtractDrumKitProgress() and stageIndex
        and flat ~= "loading drum model"
        and flat ~= "stage 2 queued for drumsep"
    then
        local extractLabel = drumKitStageBaseLabel(stageIndex)
        if extractLabel and extractLabel ~= "" then
            stage = extractLabel
            lower = stage:lower()
            flat = lower:gsub("[%s%.:]+$", "")
        end
    end
    if stage == "" then
        stage = progressUiLabel("progress_stage_processing", "Processing")
    elseif flat == "processing" then
        stage = progressUiLabel("progress_stage_processing", "Processing")
    else
        local key = nil
        if flat == "initializing" then
            key = "progress_initializing"
        elseif flat == "loading model" then
            key = "progress_stage_loading_model"
        elseif flat == "loading ai model" then
            key = "progress_stage_loading_ai_model"
        elseif flat == "loading drum model" then
            key = "progress_stage_loading_drum_model"
        elseif flat == "starting backend" or flat == "checking drum kit backend" then
            key = "progress_starting_backend"
        elseif flat == "starting separation" then
            key = "progress_stage_starting_separation"
        elseif flat == "preparing direct drum kit" then
            key = "progress_stage_preparing_direct_drum_kit"
        elseif flat == "extracting drums" then
            key = "progress_stage_extracting_drums"
        elseif flat == "stage 2 queued for drumsep" then
            key = "progress_stage_queued_drumsep"
        elseif flat == "starting drum kit runtime" then
            key = "progress_stage_starting_drum_kit_runtime"
        elseif flat == "splitting drum kit" then
            key = "progress_stage_splitting_drum_kit"
        elseif flat == "drumsep stage2 separating kit stems" then
            key = "progress_stage_splitting_drum_kit"
        elseif flat == "writing drum tracks" then
            key = "progress_stage_writing_drum_tracks"
        elseif flat == "writing stems" then
            key = "progress_stage_writing_stems"
        elseif flat == "complete" then
            key = "progress_stage_complete"
        end
        if key then
            stage = progressUiLabel(key, stage)
        end
    end
    return decorateDrumKitStage(stage, authRaw, stageIndex, counter)
end

local function localizeProgressStagePrefix(stageText)
    local text = tostring(stageText or "")
    if text == "" then return text end
    local map = {
        {"initializing",        progressUiLabel("progress_initializing",             "Initializing")},
        {"processing",          progressUiLabel("progress_stage_processing",         "Processing")},
        {"loading ai model",    progressUiLabel("progress_stage_loading_ai_model",   "Loading AI model")},
        {"loading model",       progressUiLabel("progress_stage_loading_model",      "Loading model")},
        {"starting separation", progressUiLabel("progress_stage_starting_separation","Starting separation")},
        {"preparing direct drum kit", progressUiLabel("progress_stage_preparing_direct_drum_kit","Creating drum parts…")},
        {"stage 2 queued for drumsep", progressUiLabel("progress_stage_queued_drumsep","Queued for drum kit...")},
        {"starting backend", progressUiLabel("progress_starting_backend","Starting backend...")},
        {"starting drum kit runtime", progressUiLabel("progress_stage_starting_drum_kit_runtime","Preparing Kit Split stage 2...")},
        {"splitting drum kit", progressUiLabel("progress_stage_splitting_drum_kit","Stage 2/2: Creating drum parts…")},
        {"drumsep stage2 separating kit stems", progressUiLabel("progress_stage_splitting_drum_kit","Stage 2/2: Creating drum parts…")},
        {"writing drum tracks", progressUiLabel("progress_stage_writing_drum_tracks","Writing drum tracks...")},
        {"writing stems",       progressUiLabel("progress_stage_writing_stems",      "Writing stems")},
        {"complete",            progressUiLabel("progress_stage_complete",           "Complete")},
    }
    local trimmed = text:gsub("^%s+", "")
    local lower = trimmed:lower()
    for _, entry in ipairs(map) do
        local src, dst = entry[1], entry[2]
        if lower == src
            or lower:sub(1, #src + 1) == (src .. " ")
            or lower:sub(1, #src + 1) == (src .. "(")
            or lower:sub(1, #src + 1) == (src .. "[")
            or lower:sub(1, #src + 1) == (src .. ".")
        then
            local suffix = trimmed:sub(#src + 1)
            suffix = suffix:gsub("^%s+", "")
            local suffixLower = suffix:lower()
            if suffixLower == src
                or suffixLower:sub(1, #src + 1) == (src .. " ")
                or suffixLower:sub(1, #src + 1) == (src .. "(")
                or suffixLower:sub(1, #src + 1) == (src .. "[")
            then
                suffix = suffix:sub(#src + 1)
                suffix = suffix:gsub("^%s+", "")
            end
            if suffix ~= "" then
                return dst .. " " .. suffix
            end
            return dst
        end
    end
    return decorateDrumKitStage(text, stageText)
end

local function readableTerminalAccent(r, g, b)
    if SETTINGS.darkMode then
        return r, g, b
    end
    local dr = math.max(0.07, math.min(0.33, (r * 0.26) + 0.05))
    local dg = math.max(0.08, math.min(0.36, (g * 0.28) + 0.06))
    local db = math.max(0.07, math.min(0.34, (b * 0.26) + 0.05))
    return dr, dg, db
end

local function formatProgressLine(rawLine, trackIdx)
    if not rawLine or rawLine == "" then return nil end
    local percent, stage = rawLine:match("PROGRESS:(%d+):(.+)")
    if not percent then return nil end
    local progressLabel = T("progress_label") or "Progress"
    local stageLabel = normalizeProgressStage(stage)
    local prefix = ""
    if trackIdx then
        local trackLabel = T("track_prefix") or "Track"
        prefix = "[" .. tostring(trackLabel) .. " " .. tostring(trackIdx) .. "] "
    end
    return string.format("%s%s: %s%% %s", prefix, progressLabel, percent, stageLabel)
end

-- Stage K-R3.03: per-row identity label for the Multi-Track Progress list.
-- The stable job number and the actual selected audio duration are fixed
-- segments so duplicate names stay visually distinguishable; only the name
-- segment is shortened to fit availableW (on UTF-8 grapheme boundaries), and
-- the full label is returned for the row tooltip whenever that shortening happened.
local function formatProgressJobLabel(job, availableW)
    local function sanitizeUtf8Display(text)
        local s = tostring(text or "")
        if s == "" or utf8.len(s) then
            return s
        end
        local out = {}
        local i, len = 1, #s
        while i <= len do
            local ok, errPos = utf8.len(s, i)
            if ok then
                out[#out + 1] = s:sub(i)
                break
            end
            if errPos > i then
                out[#out + 1] = s:sub(i, errPos - 1)
            end
            out[#out + 1] = "\xEF\xBF\xBD"
            i = errPos + 1
        end
        return table.concat(out)
    end

    local function utf8ClusterEnds(text)
        local s = sanitizeUtf8Display(text)
        local ends = {}
        local prevCp = nil
        local riCount = 0
        for pos, cp in utf8.codes(s) do
            local nextByte = utf8.offset(s, 2, pos)
            local endByte = nextByte and (nextByte - 1) or #s
            local isRI = (cp >= 0x1F1E6 and cp <= 0x1F1FF)
            local extend = (prevCp == 0x200D) or (cp == 0x200D)
                or (cp >= 0x0300 and cp <= 0x036F)
                or (cp >= 0x1AB0 and cp <= 0x1AFF)
                or (cp >= 0x1DC0 and cp <= 0x1DFF)
                or (cp >= 0x20D0 and cp <= 0x20FF)
                or (cp >= 0xFE20 and cp <= 0xFE2F)
                or (cp >= 0xFE00 and cp <= 0xFE0F)
                or (cp >= 0xE0100 and cp <= 0xE01EF)
                or (cp >= 0x1F3FB and cp <= 0x1F3FF)
                or (isRI and riCount % 2 == 1)
            if #ends > 0 and extend then
                ends[#ends] = endByte
            else
                ends[#ends + 1] = endByte
            end
            riCount = isRI and (riCount + 1) or 0
            prevCp = cp
        end
        return s, ends
    end

    local idx = tonumber(job and job.index) or 0
    local rawName = tostring(job and job.trackName or "")
    if rawName == "" then rawName = tostring(job and job.jobId or "") end
    local name, ends = utf8ClusterEnds(rawName)
    local duration = job and tonumber(job.audioDuration)
    local labelFormat = progressUiLabel("mt_row_label", "%02d · %s · %.1f s")
    local nameOnlyFormat = progressUiLabel("mt_row_label_no_duration", "%02d · %s")

    local function buildRowLabel(namePart)
        if duration then
            return string.format(labelFormat, idx, namePart, duration)
        end
        return string.format(nameOnlyFormat, idx, namePart)
    end

    local fullLabel = buildRowLabel(name)
    if not availableW or availableW <= 0 then return fullLabel, nil end
    local budget = (availableW > 24) and (availableW - 6) or availableW
    if not gfx or not gfx.measurestr or gfx.measurestr(fullLabel) <= budget then
        return fullLabel, nil
    end

    local function fitFormatted(fmtFn)
        local lo, hi, best = 1, #ends, 0
        while lo <= hi do
            local mid = math.floor((lo + hi) / 2)
            local cand = fmtFn(name:sub(1, ends[mid]) .. "..")
            if gfx.measurestr(cand) <= budget then
                best = mid
                lo = mid + 1
            else
                hi = mid - 1
            end
        end
        if best > 0 then
            return fmtFn(name:sub(1, ends[best]) .. "..")
        end
        local ellOnly = fmtFn("..")
        if gfx.measurestr(ellOnly) <= budget then
            return ellOnly
        end
        return nil
    end

    -- Normal layout: keep both job number and duration intact; shorten only the name.
    local normalFit = fitFormatted(buildRowLabel)
    if normalFit then
        return normalFit, fullLabel
    end

    -- Narrow layout: omit duration and prioritize job number + name.
    if duration then
        local nameOnlyFit = fitFormatted(function(np) return string.format(nameOnlyFormat, idx, np) end)
        if nameOnlyFit then
            return nameOnlyFit, fullLabel
        end
    end

    -- Extremely narrow layout: prioritize job identity only, never exceed budget.
    for _, idCand in ipairs({ string.format("%02d", idx), tostring(idx) }) do
        if gfx.measurestr(idCand) <= budget then
            return idCand, fullLabel
        end
    end
    return "", fullLabel
end

-- ── Terminal FX animation ─────────────────────────────────────────────────────

local function drawTerminalFx(x, y, w, h, now, borderR, borderG, borderB, progR, progG, progB)
    if not SETTINGS.visualFX then return end
    if not x or not y or not w or not h then return end
    if w < 4 or h < 4 then return end
    now = now or os.clock()
    local scale = 1
    if PROGRESS_BASE_W and PROGRESS_BASE_H then
        scale = math.min(w / PROGRESS_BASE_W, h / PROGRESS_BASE_H)
        scale = math.max(0.5, math.min(4.0, scale))
    end
    local function px(val) return math.floor(val * scale + 0.5) end

    local scanY = y + (math.floor(now * 22) % math.max(1, math.floor(h - 2)))
    gfx.set(borderR or 0, borderG or 0, borderB or 0, SETTINGS.darkMode and 0.12 or 0.18)
    gfx.rect(x + 1, scanY, w - 2, 1, 1)

    local lineStep = px(4)
    local lineAlpha = SETTINGS.darkMode and 0.05 or 0.04
    gfx.set(borderR or 0, borderG or 0, borderB or 0, lineAlpha)
    for yy = y + 1, y + h - 2, lineStep do
        gfx.line(x + 1, yy, x + w - 2, yy)
    end

    local barH = px(5)
    local barW = math.max(px(28), 14)
    local pad = px(4)
    local span = math.max(1, w - (pad * 2) - barW)
    local cycle = 0.72
    local theta = now * cycle * (math.pi * 2)
    local smooth = (1 - math.cos(theta)) * 0.5
    local velocity = math.sin(theta)
    local edge = 1 - math.min(smooth, 1 - smooth) * 2
    local squash = edge * edge
    local ledW = barW * (1 - 0.18 * squash)
    local ledH = barH * (1 + 0.12 * squash)
    local ledX = x + pad + (span * smooth) + (barW - ledW) * 0.5
    local ledY = y + h - pad - ledH
    local glowW = ledW * 1.6
    local glowH = ledH * 1.6
    local glowX = ledX - (glowW - ledW) * 0.5
    local glowY = ledY - (glowH - ledH) * 0.5
    local ledR = progR or 1
    local ledG = progG or 1
    local ledB = progB or 1
    local lum = (ledR * 0.2126) + (ledG * 0.7152) + (ledB * 0.0722)
    local hot = math.max(0, math.min(1, (0.55 - lum) * 1.6))
    gfx.set(ledR, ledG, ledB, SETTINGS.darkMode and 0.18 or 0.12)
    gfx.rect(glowX, glowY, glowW, glowH, 1)

    gfx.set(ledR, ledG, ledB, SETTINGS.darkMode and 0.7 or 0.6)
    gfx.rect(ledX, ledY, ledW, ledH, 1)

    local coreW = ledW * 0.55
    local coreH = ledH * 0.55
    local coreX = ledX + (ledW - coreW) * 0.5
    local coreY = ledY + (ledH - coreH) * 0.5
    local coreR = ledR + (1 - ledR) * (hot * 0.75)
    local coreG = ledG + (1 - ledG) * (hot * 0.75)
    local coreB = ledB + (1 - ledB) * (hot * 0.75)
    gfx.set(coreR, coreG, coreB, SETTINGS.darkMode and 0.85 or 0.8)
    gfx.rect(coreX, coreY, coreW, coreH, 1)
    gfx.set(ledR, ledG, ledB, SETTINGS.darkMode and 0.25 or 0.2)
    gfx.rect(ledX + 1, ledY + 1, ledW - 2, 1, 1)

    local tailScale = math.min(1, math.abs(velocity) * 1.6) * (1 - 0.25 * squash)
    local tail1 = px(16) * tailScale
    local tail2 = px(30) * tailScale
    local tail3 = px(44) * tailScale
    local tail4 = px(60) * tailScale
    local tailDir = velocity >= 0 and -1 or 1

    local tailX = (tailDir == -1) and (ledX - tail1) or ledX
    local tailW = ledW + tail1
    gfx.set(ledR, ledG, ledB, SETTINGS.darkMode and 0.32 or 0.24)
    gfx.rect(tailX, ledY, tailW, ledH, 1)

    tailX = (tailDir == -1) and (ledX - tail2) or ledX
    tailW = ledW + tail2
    gfx.set(ledR, ledG, ledB, SETTINGS.darkMode and 0.22 or 0.16)
    gfx.rect(tailX, ledY, tailW, ledH, 1)

    tailX = (tailDir == -1) and (ledX - tail3) or ledX
    tailW = ledW + tail3
    gfx.set(ledR, ledG, ledB, SETTINGS.darkMode and 0.14 or 0.1)
    gfx.rect(tailX, ledY + 1, tailW, ledH - 1, 1)

    tailX = (tailDir == -1) and (ledX - tail4) or ledX
    tailW = ledW + tail4
    gfx.set(ledR, ledG, ledB, SETTINGS.darkMode and 0.09 or 0.06)
    gfx.rect(tailX, ledY + 2, tailW, 1, 1)
end

-- ── Window resize helper ──────────────────────────────────────────────────────

local progressWindowResizableSet = false

local function makeProgressWindowResizable()
    if progressWindowResizableSet then return true end
    if not reaper.JS_Window_Find then return false end
    if not reaper.JS_Window_GetLong or not reaper.JS_Window_SetLong then
        if _deps.warnMissingJsWindowStyleApi then
            _deps.warnMissingJsWindowStyleApi("progress window resize setup")
        end
        return false
    end

    local ps = _deps.progressState
    local title = ps and ps.windowTitle
    if not title then
        local fn = _deps.getProcessingWindowTitle
        if type(fn) == "function" then title = fn() end
    end
    local hwnd = reaper.JS_Window_Find(title or "", true)
    if not hwnd then return false end

    local style = reaper.JS_Window_GetLong(hwnd, "STYLE")
    if style then
        local WS_THICKFRAME  = 0x00040000
        local WS_MAXIMIZEBOX = 0x00010000
        reaper.JS_Window_SetLong(hwnd, "STYLE", style | WS_THICKFRAME | WS_MAXIMIZEBOX)
    end

    progressWindowResizableSet = true
    return true
end

-- ── Waveform animation state ──────────────────────────────────────────────────

local waveformState = {
    bars = {},
    particles = {},
    lastUpdate = 0,
    pulsePhase = 0,
}

local function initWaveformBars(count)
    waveformState.bars = {}
    for i = 1, count do
        waveformState.bars[i] = {
            height       = math.random() * 0.5 + 0.2,
            targetHeight = math.random() * 0.8 + 0.2,
            velocity     = 0,
            phase        = math.random() * math.pi * 2,
        }
    end
end

-- ── Exports ───────────────────────────────────────────────────────────────────

local function buildSingleActivityText(opts)
    opts = opts or {}
    local elapsed = tostring(opts.elapsed or "0:00")
    local counter = opts.counter
    local counterText = counter and workCounterText(counter) or nil
    if counterText then
        local out = counterText .. " · " .. elapsed
        local etaSec = tonumber(opts.counterEta)
        local fmt = opts.etaFormatter
        local singleStage = opts.plusRun and opts.plusRun.workflowMode == "vocals_hq"
        if etaSec and etaSec > 0 and type(fmt) == "function" then
            out = out .. " · " .. string.format(
                singleStage and progressUiLabel("progress_run_eta_short", "ETA %s")
                    or progressUiLabel("progress_stage_eta_short", "Stage ETA %s"),
                tostring(fmt(etaSec))
            )
        elseif tonumber(counter.count) and tonumber(counter.total) and counter.count < counter.total then
            out = out .. " · " .. (singleStage and progressUiLabel("progress_run_eta_estimating", "ETA: estimating")
                or progressUiLabel("progress_stage_eta_estimating", "Stage ETA: estimating"))
        end
        return out
    end

    local rawStage = tostring(opts.rawStage or opts.stage or "")
    local plusRun = opts.plusRun
    if plusRun and opts.plusActivityText then
        local plusText = opts.plusActivityText(plusRun, rawStage, tonumber(opts.rawPercent) or 0, elapsed, T)
        if plusText and plusText ~= "" then
            return plusText
        end
    end

    local cleaned = rawStage:gsub("%s*%b[]", "")
    local innerElapsed = cleaned:match("%((%d+[^)]*)%)")
    cleaned = cleaned:gsub("%s*%b()", "")
    cleaned = cleaned:gsub("^[Ss]tage%s+%d+/%d+%s*%-%s*[^:]+:%s*", "")
    cleaned = cleaned:gsub("%s+", " "):gsub("^%s+", ""):gsub("%s+$", "")

    local effectiveElapsed = (innerElapsed and innerElapsed ~= "") and innerElapsed or elapsed
    local phaseText = cleaned ~= "" and normalizeProgressStage(cleaned) or ""
    if isExtractDrumKitProgress() and phaseText ~= "" then
        phaseText = stripStagePrefix(phaseText)
    end
    if phaseText == "" then
        phaseText = progressUiLabel("progress_stage_processing", "Processing")
    end
    return phaseText .. " · " .. effectiveElapsed
end

local function formatProcessingHardwareSummary(opts)
    opts = opts or {}
    local cpuLabel = opts.cpuLabel or "CPU"
    local stageIdx = tonumber(opts.stageIdx)
    local function cleanToken(v)
        local s = tostring(v or ""):gsub("^%s+", ""):gsub("%s+$", "")
        local low = s:lower()
        if low == "" or low == "normal" or low == "drumsep" then return "" end
        return s
    end

    local activeRt = ""
    local activeDevRaw = ""
    if stageIdx == 1 then
        activeRt = cleanToken(opts.stage1Runtime)
        activeDevRaw = opts.stage1DeviceName or opts.deviceName or ""
    elseif stageIdx == 2 then
        activeRt = cleanToken(opts.stage2Runtime)
        activeDevRaw = opts.stage2DeviceName or opts.deviceName or ""
    end
    if activeRt == "" then
        for _, cand in ipairs({
            opts.runtimeSelected,
            opts.stage2Runtime,
            opts.stage1Runtime,
            opts.backendRuntime,
            opts.effectiveDevice,
        }) do
            local tok = cleanToken(cand)
            if tok ~= "" then
                activeRt = tok
                break
            end
        end
    end
    if activeDevRaw == "" then
        activeDevRaw = opts.deviceName or opts.stage1DeviceName or ""
    end

    local sanitizeFn = type(opts.sanitizeMethodFn) == "function" and opts.sanitizeMethodFn or function(v) return tostring(v or "") end
    local resolveDevFn = type(opts.resolveDeviceFn) == "function" and opts.resolveDeviceFn or function(d) return tostring((d and d.deviceName) or "") end
    -- Stage K-R3.01: the device part of the summary is a display label, so it is
    -- formatted by the one shared hardware display-name formatter. Guarded so the
    -- render stays usable when it is exercised on its own without the module.
    local hardwareNameFn = type(opts.formatHardwareNameFn) == "function" and opts.formatHardwareNameFn
        or (type(DEVICE_RUNTIME) == "table" and type(DEVICE_RUNTIME.formatHardwareDisplayName) == "function"
            and DEVICE_RUNTIME.formatHardwareDisplayName or function(v) return tostring(v or "") end)

    local confirmedBackend = ""
    if activeRt ~= "" then
        confirmedBackend = sanitizeFn(activeRt)
    end
    if confirmedBackend == "" then
        local fdd = tostring(opts.footerDeviceDetail or ""):gsub("^%s+", ""):gsub("%s+$", "")
        local fddLower = fdd:lower()
        if fdd ~= "" and not fddLower:find("auto", 1, true) then
            confirmedBackend = sanitizeFn(fdd)
        end
    end
    if confirmedBackend == "" then
        return progressUiLabel("progress_backend_initializing", "Backend: initializing..."), ""
    end

    if confirmedBackend == cpuLabel then
        local rawCpuDev, fullCpuDev = resolveDevFn({ deviceName = opts.cpuDeviceName })
        rawCpuDev = tostring(rawCpuDev or "")
        local cpuDev = rawCpuDev ~= "" and tostring(hardwareNameFn(rawCpuDev) or "") or ""
        fullCpuDev = (type(fullCpuDev) == "string" and fullCpuDev ~= "") and fullCpuDev or rawCpuDev
        local fallback = tostring(opts.drumsepCpuFallback or ""):gsub("^%s+", ""):gsub("%s+$", "")
        if cpuDev ~= "" then
            return cpuLabel .. " · " .. cpuDev, fullCpuDev
        elseif fallback ~= "" and fallback ~= cpuLabel then
            return cpuLabel .. " · " .. fallback, fallback
        end
        return cpuLabel, ""
    end

    local rawDev, fullDev = resolveDevFn({ deviceName = activeDevRaw })
    rawDev = tostring(rawDev or "")
    local resolvedDev = rawDev ~= "" and tostring(hardwareNameFn(rawDev) or "") or ""
    fullDev = (type(fullDev) == "string" and fullDev ~= "") and fullDev or rawDev
    if resolvedDev ~= "" then
        return confirmedBackend .. " · " .. resolvedDev, fullDev
    end
    return confirmedBackend, ""
end

local function findNormalModelMeta(models, id)
    local target = tostring(id or "")
    for _, m in ipairs(models or {}) do
        if m.id == target then return m end
    end
    return nil
end

local function formatPlusModelFull(modelEntry, plusModelDetails)
    if type(modelEntry) ~= "table" then return "" end
    local name = tostring(modelEntry.name or modelEntry.shortName or "")
    local det = plusModelDetails and modelEntry.detail and plusModelDetails[modelEntry.detail]
    local extra = det and (det.checkpoint or det.catalog) or nil
    if extra and extra ~= "" and extra ~= name then
        return name .. " (" .. tostring(extra) .. ")"
    end
    return name
end

local function resolveActiveModelInfo(opts)
    opts = opts or {}
    local wfMode = tostring(opts.workflowMode or "")
    local wfSource = tostring(opts.workflowSource or "")
    local models = opts.models or _deps.models
    local configured = tostring(opts.configuredModel or "htdemucs")
    if configured == "" then configured = "htdemucs" end
    local dksModel = tostring(opts.requestedStage2Model or _deps.dksModel
        or (type(DKS_WORKFLOW) == "table" and DKS_WORKFLOW.DIRECT_DKS_MODEL)
        or "MDX23C-DrumSep-aufr33-jarredou.ckpt")
    local plusSpecFn = opts.plusSpecFn or _deps.plusSpecFn
        or (type(DEREVERB_WORKFLOW) == "table" and DEREVERB_WORKFLOW.plusSpec)
    local plusSpec = opts.plusSpec or (type(plusSpecFn) == "function" and wfMode ~= "" and plusSpecFn(wfMode) or nil)
    local plusDetails = opts.plusModelDetails or _deps.plusModelDetails
        or (type(MAIN_CONTEXT) == "table" and MAIN_CONTEXT.PLUS_MODEL_DETAILS)
    local obs = tostring(opts.observedModel or ""):gsub("^%s+", ""):gsub("%s+$", "")
    local hasObs = (obs ~= "")
    local hasCounter = (type(opts.counter) == "table")
    local rawStage = opts.rawStage or opts.stage
    local stageIdx = resolveStageIndex({
        workflowSource = wfSource,
        workflowMode = wfMode,
        rawStage = rawStage,
        rawPercent = opts.rawPercent,
        stageIndex = opts.stageIndex,
        counter = opts.counter,
    })
    local tr = type(opts.trFn) == "function" and opts.trFn or progressUiLabel

    local label, full
    if wfMode == "vocal_dereverb" then
        local m1 = plusSpec and plusSpec.models and plusSpec.models[1] or { name = "ViperX 1297 BS-Roformer", shortName = "ViperX 1297", detail = "viperx" }
        local m2 = plusSpec and plusSpec.models and plusSpec.models[2] or { name = "FoxJoy De-Reverb", shortName = "FoxJoy", detail = "foxjoy" }
        local l1 = tostring(m1.shortName or m1.name or "ViperX 1297")
        local l2 = tostring(m2.shortName or m2.name or "FoxJoy")
        local f1 = formatPlusModelFull(m1, plusDetails)
        local f2 = formatPlusModelFull(m2, plusDetails)
        if stageIdx == 1 then
            label = l1
            full = (hasObs and not obs:lower():find("foxjoy", 1, true) and not obs:lower():find("reverb", 1, true))
                and (f1:find(obs, 1, true) and f1 or (f1 .. " [" .. obs .. "]")) or f1
        elseif stageIdx == 2 then
            label = l2
            full = (hasObs and (obs:lower():find("foxjoy", 1, true) or obs:lower():find("reverb", 1, true)))
                and (f2:find(obs, 1, true) and f2 or (f2 .. " [" .. obs .. "]")) or f2
        else
            label = l1 .. " → " .. l2
            full = f1 .. " → " .. f2
        end
    elseif wfMode == "vocals_hq" then
        local m1 = plusSpec and plusSpec.models and plusSpec.models[1] or { name = "ViperX 1297 BS-Roformer", shortName = "ViperX 1297", detail = "viperx" }
        label = tostring(m1.shortName or m1.name or "ViperX 1297")
        local f1 = formatPlusModelFull(m1, plusDetails)
        full = (hasObs and not f1:find(obs, 1, true)) and (f1 .. " [" .. obs .. "]") or f1
    elseif wfMode == "dereverb" then
        local m2 = plusDetails and plusDetails.foxjoy
        label = (m2 and m2.label) or "FoxJoy"
        full = (m2 and m2.checkpoint) and ("FoxJoy De-Reverb (" .. m2.checkpoint .. ")") or "FoxJoy De-Reverb"
    elseif wfSource == "dks_extract" then
        local s1Id = configured
        if hasObs and not obs:lower():find("drumsep", 1, true) and not obs:lower():find("mdx23c", 1, true) then
            s1Id = obs
        end
        local s1Meta = findNormalModelMeta(models, s1Id)
        local s1Full = (s1Meta and s1Meta.desc) or s1Id
        local s2Id = (hasObs and (obs:lower():find("drumsep", 1, true) or obs:lower():find("mdx23c", 1, true)))
            and obs or dksModel
        if stageIdx == 1 then
            label = s1Id
            full = s1Full
        elseif stageIdx == 2 then
            label = "DrumSep"
            full = s2Id
        else
            label = configured .. " → DrumSep"
            full = ((findNormalModelMeta(models, configured) and findNormalModelMeta(models, configured).desc) or configured) .. " → " .. dksModel
        end
    elseif wfSource == "dks_direct" or wfMode == "drumkit" then
        label = "DrumSep"
        full = hasObs and obs or dksModel
    else
        local id = hasObs and obs or configured
        local meta = findNormalModelMeta(models, id)
        label = id
        full = (meta and meta.desc) or id
    end

    -- Status wording follows only evidence the UI really has:
    --   active     = the worker reported measured work progress (a work counter) for this job
    --   loading    = the worker's own stage text says a model is loading
    --   reported   = the worker printed a model identifier (an echo of the request, printed BEFORE
    --                the model loads) -- never proof that the model loaded or is executing
    --   configured = nothing from the worker yet (also the case after a startup failure / cancel)
    -- A finished/failed/cancelled job without progress evidence is therefore never "active".
    local stageLower = tostring(rawStage or ""):lower()
    local loadingStage = stageLower:find("loading", 1, true) ~= nil and stageLower:find("model", 1, true) ~= nil
    local state
    if hasCounter then
        state = "active"
    elseif loadingStage then
        state = "loading"
    elseif hasObs then
        state = "reported"
    else
        state = "configured"
    end
    local prefixKey = {
        active = {"progress_model_active", "Active model"},
        loading = {"progress_model_loading", "Loading model"},
        reported = {"progress_model_reported", "Reported model"},
        configured = {"progress_model_configured", "Configured model"},
    }
    local statusPrefix = tr(prefixKey[state][1], prefixKey[state][2])
    local tooltip = statusPrefix .. ": " .. full
    return {
        label = label,
        full = full,
        tooltip = tooltip,
        state = state,
        confirmed = (state == "active"),
    }
end

local function drawRightAlignedModelLabel(opts)
    opts = opts or {}
    local info = opts.info
    if type(info) ~= "table" or not info.label or info.label == "" then
        return opts.tooltipText, opts.tooltipX, opts.tooltipY
    end
    local fontSize = opts.fontSize or 10
    local maxW = math.max(1, tonumber(opts.maxW) or 100)
    local truncFn = opts.truncateFn or _deps.truncateUtf8ToWidth
        or (type(UI_DRAW) == "table" and UI_DRAW.truncateUtf8ToWidth)
    local x, y, textW, textH
    -- Genuinely narrow bars: when not even one glyph plus an ellipsis fits, the label is replaced by a
    -- bar-wide hover target (the tooltip still names the model). Never depends on queue size.
    gfx.setfont(1, "Arial", fontSize)
    local labelUnreadable = maxW < gfx.measurestr("W…")
    if opts.hideLabel or (labelUnreadable and type(opts.hitRect) == "table") then
        local hr = opts.hitRect
        if type(hr) == "table" then
            x, y, textW, textH = hr.x or 0, hr.y or 0, hr.w or 0, hr.h or 0
        else
            return opts.tooltipText, opts.tooltipX, opts.tooltipY
        end
    else
        gfx.setfont(1, "Arial", fontSize)
        local label = type(truncFn) == "function"
            and truncFn(info.label, maxW, "…", gfx.measurestr)
            or info.label
        textW = gfx.measurestr(label)
        textH = gfx.texth
        x = (tonumber(opts.xRight) or 0) - textW
        y = tonumber(opts.y) or 0
        local c = opts.color or (type(THEME) == "table" and (THEME.textDim or THEME.text)) or {0.7, 0.7, 0.7}
        gfx.set(c[1] or 0.7, c[2] or 0.7, c[3] or 0.7, opts.alpha or 0.92)
        gfx.x = x
        gfx.y = y
        gfx.drawstr(label)
    end
    local mx, my = tonumber(opts.mx) or -1, tonumber(opts.my) or -1
    local allowTooltip = (opts.allowTooltip ~= false) and not (type(SETTINGS) == "table" and SETTINGS.tooltips == false)
    if allowTooltip and info.tooltip and info.tooltip ~= ""
        and mx >= x and mx <= x + textW and my >= y and my <= y + textH
    then
        local pad = tonumber(opts.tooltipPad) or 10
        local padY = tonumber(opts.tooltipPadY) or 15
        return info.tooltip, mx + pad, my + padY
    end
    return opts.tooltipText, opts.tooltipX, opts.tooltipY
end

-- Minimum readable Multi-Track row pitch, derived from the actual font metrics and UI scale (no job-count
-- threshold): the tallest of the row-identity text and the progress bar, plus the right-aligned model label
-- that sits beneath the bar, plus breathing room before the next row.
local function readableRowPitch(PS)
    gfx.setfont(1, "Arial", PS(10))
    local nameH = gfx.texth
    gfx.setfont(1, "Arial", PS(8))
    local labelH = gfx.texth
    local barH = PS(18)
    return math.max(PS(30), math.max(barH, nameH) + PS(1) + labelH + PS(4)), barH, labelH
end

M.readableRowPitch            = readableRowPitch
M.PROGRESS_BASE_W             = PROGRESS_BASE_W
M.PROGRESS_BASE_H             = PROGRESS_BASE_H
M.progressUiLabel             = progressUiLabel
M.normalizeProgressStage      = normalizeProgressStage
M.multiTrackProgressTotalUnits = multiTrackProgressTotalUnits
M.normalizeMultiTrackProgress = normalizeMultiTrackProgress
M.localizeProgressStagePrefix = localizeProgressStagePrefix
M.readableTerminalAccent      = readableTerminalAccent
M.formatProgressLine          = formatProgressLine
M.formatProgressJobLabel      = formatProgressJobLabel
M.parseWorkCounter            = parseWorkCounter
M.workCounterText             = workCounterText
M.counterPercent              = counterPercent
M.inferPlusStageIndex         = inferPlusStageIndex
M.inferDrumKitStageIndex      = inferDrumKitStageIndex
M.resolveStageIndex           = resolveStageIndex
M.stripStagePrefix            = stripStagePrefix
M.composeStageLabel           = composeStageLabel
M.composeMultiTrackQueueSummary = composeMultiTrackQueueSummary
M.observeCounterEta           = observeCounterEta
M.buildSingleActivityText     = buildSingleActivityText
M.formatProcessingHardwareSummary = formatProcessingHardwareSummary
M.resolveActiveModelInfo      = resolveActiveModelInfo
M.drawRightAlignedModelLabel  = drawRightAlignedModelLabel
M.drawTerminalFx              = drawTerminalFx
M.makeProgressWindowResizable = makeProgressWindowResizable
M.waveformState               = waveformState
M.initWaveformBars            = initWaveformBars

return M
