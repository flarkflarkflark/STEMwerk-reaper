-- STEMwerk_Source_State.lua
-- Stage H2b: What You Hear Is What You Get for imported stems.
--
-- The separation input is the raw source section (ffmpeg, FLOAT32, source
-- time) or, for the Plus workflows, the take AudioAccessor (arrange time,
-- which renders playrate, pitch and channel mode). Every other audible
-- property of the source item, its take and its source track is retained as
-- editable REAPER state on the stems. All retained stages are linear gain,
-- pan, mix or time operations, so applying them to every stem reproduces the
-- audible source for the stem sum: L(sum s_k) = sum L(s_k).
--
-- Ownership contract (see the Stage H2b report for the full matrix):
--   rendered  - part of the separation input; never applied again.
--   retained  - copied as REAPER state onto each stem item/take/track.
--   routing   - provided by placing stems at the source track's folder level.
--   refused   - not representable yet (active Take FX); processing stops.
--   reported  - not reproduced; the run lists it as a visible limitation.
--
-- Pure module: the REAPER API is passed in explicitly (mock-testable).

local M = {}

M.ITEM_FIELDS = { "D_VOL" }
M.FADE_IN_FIELDS = { "D_FADEINLEN", "D_FADEINLEN_AUTO", "C_FADEINSHAPE", "D_FADEINDIR" }
M.FADE_OUT_FIELDS = { "D_FADEOUTLEN", "D_FADEOUTLEN_AUTO", "C_FADEOUTSHAPE", "D_FADEOUTDIR" }
M.TAKE_GAIN_FIELDS = { "D_VOL", "D_PAN", "D_PANLAW" }
M.TAKE_PLAYBACK_FIELDS = { "D_PLAYRATE", "D_PITCH", "B_PPITCH", "I_PITCHMODE" }
local TAKE_ENVELOPE_TYPES = { VOLENV = true, PANENV = true, MUTEENV = true, PITCHENV = true }
M.TRACK_FIELDS = { "I_PANMODE", "D_VOL", "D_PAN", "D_WIDTH", "D_DUALPANL", "D_DUALPANR",
    "D_PANLAW", "I_PANLAW_FLAGS", "B_PHASE", "B_MAINSEND" }
local TRACK_ENVELOPE_TYPES = { VOLENV = true, VOLENV2 = true, VOLENV3 = true,
    PANENV = true, PANENV2 = true, WIDTHENV = true, WIDTHENV2 = true, MUTEENV = true }

local EPS = 1e-6

-- Take envelope point times relative to the take; verified by the isolated
-- REAPER probe (Stage H2b) and recorded in the report.
M.TAKE_ENV_TIME_SCALES_WITH_PLAYRATE = true

local function num(v, default)
    v = tonumber(v)
    if v == nil or v ~= v then return default end
    return v
end

-- ------------------------------------------------------------------ checks

-- Active (enabled and online) Take FX: the input does not contain them and
-- take gain precedes them, so neither the raw input nor restored gain is
-- correct. Bypassed or offline Take FX are not part of the audible signal.
function M.activeTakeFxCount(reaper, take)
    if not take or type(reaper.TakeFX_GetCount) ~= "function" then return 0 end
    local active = 0
    for i = 0, (reaper.TakeFX_GetCount(take) or 0) - 1 do
        local enabled = reaper.TakeFX_GetEnabled and reaper.TakeFX_GetEnabled(take, i)
        local offline = reaper.TakeFX_GetOffline and reaper.TakeFX_GetOffline(take, i)
        if enabled ~= false and not offline then active = active + 1 end
    end
    return active
end

function M.activeTrackFxCount(reaper, track)
    if not track or type(reaper.TrackFX_GetCount) ~= "function" then return 0 end
    local active = 0
    for i = 0, (reaper.TrackFX_GetCount(track) or 0) - 1 do
        local enabled = reaper.TrackFX_GetEnabled and reaper.TrackFX_GetEnabled(track, i)
        local offline = reaper.TrackFX_GetOffline and reaper.TrackFX_GetOffline(track, i)
        if enabled ~= false and not offline then active = active + 1 end
    end
    return active
end

function M.activeTakeChannelMode(reaper, take)
    if not take or not reaper or type(reaper.GetMediaItemTakeInfo_Value) ~= "function" then
        return 0, 2
    end
    local cm = math.floor(num(reaper.GetMediaItemTakeInfo_Value(take, "I_CHANMODE"), 0))
    local src = reaper.GetMediaItemTake_Source and reaper.GetMediaItemTake_Source(take) or nil
    local srcCh = (src and reaper.GetMediaSourceNumChannels)
        and math.floor(num(reaper.GetMediaSourceNumChannels(src), 2)) or 2
    if srcCh <= 0 then srcCh = 2 end
    return cm, srcCh
end

function M.ffmpegChanModeFilter(reaper, take)
    local cm, srcCh = M.activeTakeChannelMode(reaper, take)
    if cm < 0 or cm > 4 or srcCh > 2 or (srcCh < 2 and (cm == 1 or cm == 4)) then
        return nil, false, cm, srcCh, "source_channel_mode_unsupported"
    end
    if srcCh == 1 then
        return "pan=stereo|c0=c0|c1=c0", true, cm, srcCh, nil
    end
    if cm == 1 then
        return "pan=stereo|c0=c1|c1=c0", true, cm, srcCh, nil
    elseif cm == 2 then
        return "pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1", true, cm, srcCh, nil
    elseif cm == 3 then
        return "pan=stereo|c0=c0|c1=c0", true, cm, srcCh, nil
    elseif cm == 4 then
        return "pan=stereo|c0=c1|c1=c1", true, cm, srcCh, nil
    end
    return nil, false, cm, srcCh, nil
end

function M.sourcePreparationIssue(reaper, take)
    if not take then return nil end
    if M.activeTakeFxCount(reaper, take) > 0 then return "source_take_fx_active" end
    local item = reaper.GetMediaItemTake_Item and reaper.GetMediaItemTake_Item(take) or nil
    if item and reaper.CountTakes and reaper.CountTakes(item) > 1
        and reaper.GetMediaItemInfo_Value(item, "B_ALLTAKESPLAY") > 0 then
        return "source_multiple_takes_playing"
    end
    local _, _, _, _, chanIssue = M.ffmpegChanModeFilter(reaper, take)
    if chanIssue then return chanIssue end
    return nil
end

function M.isFolderBoundaryTrack(reaper, track)
    if not track or not reaper or type(reaper.GetMediaTrackInfo_Value) ~= "function" then
        return false, 0
    end
    local depth = math.floor(num(reaper.GetMediaTrackInfo_Value(track, "I_FOLDERDEPTH"), 0))
    return depth ~= 0, depth
end

-- Track processing that standard output does not reproduce. Linear fader,
-- pan, width, phase and their envelopes are reproduced; these are not.
function M.trackLimitations(reaper, track)
    local out = {}
    if not track then return out end
    if M.activeTrackFxCount(reaper, track) > 0 then out[#out + 1] = "track_fx" end
    if reaper.GetTrackNumSends then
        if (reaper.GetTrackNumSends(track, 0) or 0) > 0 then out[#out + 1] = "track_sends" end
        if (reaper.GetTrackNumSends(track, -1) or 0) > 0 then out[#out + 1] = "track_receives" end
        if (reaper.GetTrackNumSends(track, 1) or 0) > 0 then out[#out + 1] = "track_hw_outputs" end
    end
    if num(reaper.GetMediaTrackInfo_Value(track, "B_MAINSEND"), 1) == 0 then out[#out + 1] = "track_no_parent_send" end
    return out
end

-- ------------------------------------------------------------------ placement

-- Stems join the source track's folder level, so parent-folder gain and
-- processing apply exactly once and no existing track changes. A plain track
-- (depth 0) keeps the established placement directly below it. A track that
-- opens or closes a folder would put tracks inserted below it inside its own
-- folder or outside the parent, so stems go directly above it instead.
function M.insertIndexForSource(reaper, sourceTrack)
    local number = math.floor(num(reaper.GetMediaTrackInfo_Value(sourceTrack, "IP_TRACKNUMBER"), 1))
    local depth = math.floor(num(reaper.GetMediaTrackInfo_Value(sourceTrack, "I_FOLDERDEPTH"), 0))
    if depth == 0 then return number, "below" end
    return number - 1, "above"
end

-- ------------------------------------------------------------------ envelopes

local function envelopeChunk(reaper, env)
    if not env or type(reaper.GetEnvelopeStateChunk) ~= "function" then return nil end
    local ok, chunk = reaper.GetEnvelopeStateChunk(env, "", false)
    if not ok or type(chunk) ~= "string" then return nil end
    return chunk, chunk:match("^%s*<(%w+)")
end

-- Shift envelope points by -delta seconds for a stem that starts delta
-- seconds into the source item. A point at time 0 carries the value the
-- source envelope has at delta, interpolated in the chunk's own value domain
-- exactly as REAPER interpolates it (linear and square segments are exact;
-- other curve shapes are approximated and reported).
function M.shiftEnvelopeChunk(chunk, delta, timeScale, exactValue)
    delta = delta or 0
    timeScale = timeScale or 1
    if math.abs(delta) < EPS and math.abs(timeScale - 1) < EPS then return chunk, nil end
    local out, pts = {}, {}
    local firstPt = nil
    for line in (chunk .. "\n"):gmatch("([^\n]*)\n") do
        local t, v, shape, tail = line:match("^%s*PT%s+([%-%d%.eE]+)%s+([%-%d%.eE]+)%s*(%-?%d*)(.*)$")
        if t then
            if not firstPt then firstPt = #out + 1; out[#out + 1] = false end
            pts[#pts + 1] = { t = tonumber(t), v = tonumber(v), shape = tonumber(shape) or 0, tail = tail or "" }
        elseif line ~= "" or #out > 0 then
            out[#out + 1] = line
        end
    end
    if not firstPt then return chunk, nil end
    local note = nil
    local hasExactPoint = false
    for _, p in ipairs(pts) do
        if math.abs(p.t - delta) <= EPS then
            hasExactPoint = true
            break
        end
    end
    local kept = {}
    if delta > EPS and not hasExactPoint then
        local value, shapeAt = pts[1].v, 0
        for i, p in ipairs(pts) do
            if p.t < delta - EPS then
                local nxt = pts[i + 1]
                if not nxt then
                    value, shapeAt = p.v, 0
                elseif nxt.t > delta + EPS then
                    if p.shape == 1 then
                        value, shapeAt = p.v, 1
                    else
                        local f = (delta - p.t) / (nxt.t - p.t)
                        value = p.v + (nxt.v - p.v) * f
                        -- REAPER splits non-linear/non-square curves into linear segments
                        -- starting at the evaluated height (curve shape is approximated).
                        shapeAt = 0
                        if p.shape ~= 0 then note = "envelope_curve_approximated" end
                    end
                end
            end
        end
        if exactValue ~= nil then value = exactValue end
        kept[1] = string.format("PT 0 %.12g %d", value, shapeAt)
    end
    for _, p in ipairs(pts) do
        if p.t >= delta - EPS then
            local relT = (p.t - delta) * timeScale
            if math.abs(relT) <= EPS or relT < 0 then relT = 0 end
            kept[#kept + 1] = string.format("PT %.12g %.12g %d%s", relT, p.v, p.shape, p.tail)
        end
    end
    out[firstPt] = table.concat(kept, "\n")
    while out[#out] == "" do out[#out] = nil end
    return table.concat(out, "\n"), note
end

-- Insert blocks at the end of take section takeIndex (0-based) of an item
-- chunk. Takes are separated by TAKE lines at item level; nested blocks
-- (<SOURCE ...>, envelopes) are skipped by depth.
function M.insertIntoTakeSection(chunk, takeIndex, blocks)
    if #blocks == 0 then return chunk end
    local lines = {}
    for line in (chunk .. "\n"):gmatch("([^\n]*)\n") do lines[#lines + 1] = line end
    while lines[#lines] == "" do lines[#lines] = nil end
    local depth, take, at = 0, 0, nil
    for i, line in ipairs(lines) do
        local t = line:match("^%s*(.-)%s*$")
        if t:sub(1, 1) == "<" then
            depth = depth + 1
        elseif t == ">" then
            if depth == 1 and take == takeIndex and not at then at = i end
            depth = depth - 1
        elseif depth == 1 and (t == "TAKE" or t:match("^TAKE%s")) then
            if take == takeIndex and not at then at = i end
            take = take + 1
        end
    end
    if not at then return nil end
    for k = #blocks, 1, -1 do table.insert(lines, at, blocks[k]) end
    return table.concat(lines, "\n") .. "\n"
end

local function envelopeCopies(reaper, blocks)
    local copies = {}
    for i, chunk in ipairs(blocks) do
        copies[i] = chunk:gsub("(\n%s*EGUID%s+)%b{}", function(prefix)
            return prefix .. reaper.genGuid()
        end)
    end
    return copies
end

local function insertBeforeClose(chunk, blocks)
    if #blocks == 0 then return chunk end
    local body, close = chunk:match("^(.*)\n(%s*>%s*)$")
    if not body then return nil end
    return body .. "\n" .. table.concat(blocks, "\n") .. "\n" .. close
end

-- ------------------------------------------------------------------ capture

-- Capture the editable state of one source item for one stem range.
-- range = { start = arrange seconds, len = seconds } (defaults to the item).
-- opts.renders = { playback = bool, chanmode = bool } names what the input
-- already contains (Plus: take AudioAccessor renders playback and channel mode).
function M.captureItem(reaper, item, range, opts)
    opts = opts or {}
    local renders = opts.renders or {}
    local take = reaper.GetActiveTake(item)
    local pos = num(reaper.GetMediaItemInfo_Value(item, "D_POSITION"), 0)
    local len = num(reaper.GetMediaItemInfo_Value(item, "D_LENGTH"), 0)
    local start = range and num(range.start, pos) or pos
    local rlen = range and num(range.len, len) or len
    local st = {
        item = item, take = take, track = reaper.GetMediaItem_Track(item),
        itemPos = pos, itemLen = len, start = start, len = rlen,
        delta = math.max(0, start - pos), renders = renders,
        item_fields = {}, fade_in = {}, fade_out = {}, take_fields = {}, playback = {},
        take_envelopes = {}, notes = {},
    }
    for _, f in ipairs(M.ITEM_FIELDS) do st.item_fields[f] = reaper.GetMediaItemInfo_Value(item, f) end
    for _, f in ipairs(M.FADE_IN_FIELDS) do st.fade_in[f] = reaper.GetMediaItemInfo_Value(item, f) end
    for _, f in ipairs(M.FADE_OUT_FIELDS) do st.fade_out[f] = reaper.GetMediaItemInfo_Value(item, f) end
    if take then
        for _, f in ipairs(M.TAKE_GAIN_FIELDS) do st.take_fields[f] = reaper.GetMediaItemTakeInfo_Value(take, f) end
        st.chanmode = reaper.GetMediaItemTakeInfo_Value(take, "I_CHANMODE")
        for _, f in ipairs(M.TAKE_PLAYBACK_FIELDS) do st.playback[f] = reaper.GetMediaItemTakeInfo_Value(take, f) end
        st.active_take_fx = M.activeTakeFxCount(reaper, take)
        if not renders.playback and (math.abs(num(st.playback.D_PLAYRATE, 1) - 1) > EPS
            or math.abs(num(st.playback.D_PITCH, 0)) > EPS) then
            st.notes[#st.notes + 1] = "playback_transform_retained"
        end
        if reaper.GetTakeNumStretchMarkers and (reaper.GetTakeNumStretchMarkers(take) or 0) > 0 then
            st.notes[#st.notes + 1] = "stretch_markers_not_reproduced"
        end
        for i = 0, (reaper.CountTakeEnvelopes and reaper.CountTakeEnvelopes(take) or 0) - 1 do
            local env = reaper.GetTakeEnvelope(take, i)
            local chunk, kind = envelopeChunk(reaper, env)
            if TAKE_ENVELOPE_TYPES[kind] and not (renders.playback and kind == "PITCHENV") then
                -- Envelope time base: see TAKE_ENV_TIME_SCALES_WITH_PLAYRATE.
                local rate = num(st.playback.D_PLAYRATE, 1)
                local envRate = M.TAKE_ENV_TIME_SCALES_WITH_PLAYRATE and rate or 1
                local envDelta = st.delta * envRate
                -- A stem with rendered playback plays at rate 1.
                local timeScale = (renders.playback and envRate ~= 1) and (1 / envRate) or 1
                local exact = nil
                if envDelta > EPS and reaper.Envelope_Evaluate and reaper.ScaleFromEnvelopeMode
                    and reaper.GetEnvelopeScalingMode then
                    local _, v = reaper.Envelope_Evaluate(env, envDelta, 0, 0)
                    if type(v) == "number" then
                        exact = reaper.ScaleFromEnvelopeMode(reaper.GetEnvelopeScalingMode(env), v)
                    end
                end
                local shifted, note = M.shiftEnvelopeChunk(chunk, envDelta, timeScale, exact)
                st.take_envelopes[#st.take_envelopes + 1] = shifted
                if note then st.notes[#st.notes + 1] = note end
            end
        end
    end
    -- A stem that starts or ends inside a fade cannot carry that fade exactly.
    local finLen = math.max(num(st.fade_in.D_FADEINLEN, 0), num(st.fade_in.D_FADEINLEN_AUTO, 0))
    local foutLen = math.max(num(st.fade_out.D_FADEOUTLEN, 0), num(st.fade_out.D_FADEOUTLEN_AUTO, 0))
    st.keep_fade_in = st.delta <= EPS
    st.keep_fade_out = math.abs((start + rlen) - (pos + len)) <= EPS
    if not st.keep_fade_in and st.delta < finLen - EPS then st.notes[#st.notes + 1] = "range_starts_inside_fade_in" end
    if not st.keep_fade_out and (pos + len) - (start + rlen) < foutLen - EPS then
        st.notes[#st.notes + 1] = "range_ends_inside_fade_out"
    end
    return st
end

-- ------------------------------------------------------------------ apply

-- Apply retained item/take state to one stem item. Never applies anything
-- that the separation input already rendered. Returns the list of notes.
function M.applyToStemItem(reaper, stemItem, stemTake, st)
    if not st then return {} end
    for f, v in pairs(st.item_fields) do reaper.SetMediaItemInfo_Value(stemItem, f, v) end
    for _, f in ipairs(M.FADE_IN_FIELDS) do
        local v = st.fade_in[f]
        if not st.keep_fade_in then
            v = (f == "D_FADEINLEN") and 0 or (f == "D_FADEINLEN_AUTO" and -1 or v)
        end
        if v ~= nil then reaper.SetMediaItemInfo_Value(stemItem, f, v) end
    end
    for _, f in ipairs(M.FADE_OUT_FIELDS) do
        local v = st.fade_out[f]
        if not st.keep_fade_out then
            v = (f == "D_FADEOUTLEN") and 0 or (f == "D_FADEOUTLEN_AUTO" and -1 or v)
        end
        if v ~= nil then reaper.SetMediaItemInfo_Value(stemItem, f, v) end
    end
    if stemTake then
        for f, v in pairs(st.take_fields) do reaper.SetMediaItemTakeInfo_Value(stemTake, f, v) end
        local cm = math.floor(num(st.chanmode, 0))
        if cm < 0 or cm > 4 then
            st.notes[#st.notes + 1] = "channel_mode_rendered_unverified"
            return st.notes, false
        elseif not st.renders.chanmode then
            reaper.SetMediaItemTakeInfo_Value(stemTake, "I_CHANMODE", cm)
        else
            -- The separation input already holds the channel selection:
            -- cm=1 swapped L/R pre-inference (so stem stays normal stereo 0);
            -- cm=2/3/4 rendered mono into [M, M] (stem keeps mono downmix 2 so
            -- REAPER applies mono pan behavior without re-selecting L/R).
            if cm == 2 or cm == 3 or cm == 4 then
                reaper.SetMediaItemTakeInfo_Value(stemTake, "I_CHANMODE", 2)
            else
                reaper.SetMediaItemTakeInfo_Value(stemTake, "I_CHANMODE", 0)
            end
        end
        if not st.renders.playback then
            -- The stem file is in source time: it must be len * playrate long.
            local rate = num(st.playback.D_PLAYRATE, 1)
            local src = reaper.GetMediaItemTake_Source(stemTake)
            local srcLen, isQN = nil, false
            if src and reaper.GetMediaSourceLength then srcLen, isQN = reaper.GetMediaSourceLength(src) end
            local expected = st.len * rate
            local sampleRate = src and reaper.GetMediaSourceSampleRate and reaper.GetMediaSourceSampleRate(src) or 44100
            local tolerance = 1.5 / math.max(sampleRate, 1)
            if isQN or not srcLen or math.abs(srcLen - expected) > tolerance then
                st.notes[#st.notes + 1] = "playback_state_length_mismatch"
                return st.notes, false
            else
                for f, v in pairs(st.playback) do reaper.SetMediaItemTakeInfo_Value(stemTake, f, v) end
            end
        end
    end
    if #st.take_envelopes > 0 and reaper.GetItemStateChunk and reaper.SetItemStateChunk then
        local ok, chunk = reaper.GetItemStateChunk(stemItem, "", false)
        local takeIndex = stemTake and math.floor(num(reaper.GetMediaItemTakeInfo_Value(stemTake, "IP_TAKENUMBER"), 0)) or 0
        local merged = ok and M.insertIntoTakeSection(chunk, takeIndex, envelopeCopies(reaper, st.take_envelopes)) or nil
        if not merged or not reaper.SetItemStateChunk(stemItem, merged, false) then
            st.notes[#st.notes + 1] = "take_envelopes_not_copied"
            return st.notes, false
        end
    end
    return st.notes
end

-- Retained linear source-track state for a generated track (a stem track in
-- standard output, or the generated folder in folder output).
function M.captureTrack(reaper, track)
    if not track then return nil end
    local tr = { track = track, fields = {}, envelopes = {}, automode = reaper.GetMediaTrackInfo_Value(track, "I_AUTOMODE") }
    for _, f in ipairs(M.TRACK_FIELDS) do tr.fields[f] = reaper.GetMediaTrackInfo_Value(track, f) end
    tr.limitations = M.trackLimitations(reaper, track)
    for i = 0, (reaper.CountTrackEnvelopes and reaper.CountTrackEnvelopes(track) or 0) - 1 do
        local env = reaper.GetTrackEnvelope(track, i)
        local chunk, kind = envelopeChunk(reaper, env)
        if TRACK_ENVELOPE_TYPES[kind] then
            if reaper.CountAutomationItems(env) > 0 then
                tr.limitations[#tr.limitations + 1] = "track_automation_items"
            else
                tr.envelopes[#tr.envelopes + 1] = chunk
            end
        end
    end
    return tr
end

function M.applyToTrack(reaper, dstTrack, tr)
    if not tr or not dstTrack then return {} end
    local notes = {}
    for _, field in ipairs(M.TRACK_FIELDS) do
        reaper.SetMediaTrackInfo_Value(dstTrack, field, tr.fields[field])
    end
    if #tr.envelopes > 0 and reaper.GetTrackStateChunk and reaper.SetTrackStateChunk then
        local ok, chunk = reaper.GetTrackStateChunk(dstTrack, "", false)
        local merged = ok and insertBeforeClose(chunk, envelopeCopies(reaper, tr.envelopes)) or nil
        if not merged or not reaper.SetTrackStateChunk(dstTrack, merged, false) then
            notes[#notes + 1] = "track_envelopes_not_copied"
            return notes, false
        end
    end
    if tr.automode ~= nil then reaper.SetMediaTrackInfo_Value(dstTrack, "I_AUTOMODE", tr.automode) end
    return notes
end

function M.copyExplodedItemAndTakeState(reaper, srcItem, srcTake, dstItem, dstTake)
    if not (reaper and srcItem and srcTake and dstItem and dstTake) then
        return false, "explode_invalid_arguments"
    end
    for _, f in ipairs(M.ITEM_FIELDS) do
        reaper.SetMediaItemInfo_Value(dstItem, f, reaper.GetMediaItemInfo_Value(srcItem, f))
    end
    local muted = reaper.GetMediaItemInfo_Value(srcItem, "B_MUTE")
    if muted ~= nil then reaper.SetMediaItemInfo_Value(dstItem, "B_MUTE", muted) end
    for _, f in ipairs(M.FADE_IN_FIELDS) do
        reaper.SetMediaItemInfo_Value(dstItem, f, reaper.GetMediaItemInfo_Value(srcItem, f))
    end
    for _, f in ipairs(M.FADE_OUT_FIELDS) do
        reaper.SetMediaItemInfo_Value(dstItem, f, reaper.GetMediaItemInfo_Value(srcItem, f))
    end
    for _, f in ipairs(M.TAKE_GAIN_FIELDS) do
        reaper.SetMediaItemTakeInfo_Value(dstTake, f, reaper.GetMediaItemTakeInfo_Value(srcTake, f))
    end
    local cm = math.floor(num(reaper.GetMediaItemTakeInfo_Value(srcTake, "I_CHANMODE"), 0))
    if cm < 0 or cm > 4 then
        return false, "source_channel_mode_unsupported"
    end
    reaper.SetMediaItemTakeInfo_Value(dstTake, "I_CHANMODE", cm)
    local startOffs = num(reaper.GetMediaItemTakeInfo_Value(srcTake, "D_STARTOFFS"), 0.0)
    reaper.SetMediaItemTakeInfo_Value(dstTake, "D_STARTOFFS", startOffs)
    for _, f in ipairs(M.TAKE_PLAYBACK_FIELDS) do
        local v = reaper.GetMediaItemTakeInfo_Value(srcTake, f)
        if f == "D_PLAYRATE" then
            v = num(v, 1.0)
            if v < 0.0001 then v = 1.0 end
        elseif f == "B_PPITCH" then
            v = (num(v, 0) ~= 0) and 1 or 0
        end
        if v ~= nil then reaper.SetMediaItemTakeInfo_Value(dstTake, f, v) end
    end
    local envBlocks = {}
    for i = 0, (reaper.CountTakeEnvelopes and reaper.CountTakeEnvelopes(srcTake) or 0) - 1 do
        local env = reaper.GetTakeEnvelope(srcTake, i)
        local chunk, kind = envelopeChunk(reaper, env)
        if TAKE_ENVELOPE_TYPES[kind] and chunk then
            envBlocks[#envBlocks + 1] = chunk
        end
    end
    if #envBlocks > 0 and reaper.GetItemStateChunk and reaper.SetItemStateChunk then
        local ok, chunk = reaper.GetItemStateChunk(dstItem, "", false)
        local takeIndex = math.floor(num(reaper.GetMediaItemTakeInfo_Value(dstTake, "IP_TAKENUMBER"), 0))
        local merged = ok and M.insertIntoTakeSection(chunk, takeIndex, envelopeCopies(reaper, envBlocks)) or nil
        if not merged or not reaper.SetItemStateChunk(dstItem, merged, false) then
            return false, "take_envelopes_not_copied"
        end
    end
    return true, nil
end

-- ------------------------------------------------------------------ source range

-- An item can reach past the start or the end of its source. REAPER plays
-- silence there, or repeats the source when "Loop source" is on, but ffmpeg
-- only delivers what the file holds. The separation input must cover the full
-- range, because the stems are attached at source time (len * playrate).
M.INPUT_RATE = 44100
-- REAPER estimates the length of these sources; the decoded audio can end a
-- little earlier. Every other source length is exact.
M.ESTIMATED_LENGTH_SOURCES = { MP3 = true, VORBIS = true, OPUS = true, VIDEO = true }
M.ESTIMATED_LENGTH_SLACK = 0.25
M.EXACT_LENGTH_SLACK = 0.002

-- Describe which parts of the source fill the requested range. Returns nil
-- when REAPER gives no source length in seconds. A part is { from, len, at }:
-- source seconds, seconds, and its start in the range in seconds.
function M.planSourceRange(reaper, take, offset, duration)
    local source = reaper.GetMediaItemTake_Source(take)
    if not (source and reaper.GetMediaSourceLength) then return nil end
    local length, isQN = reaper.GetMediaSourceLength(source)
    length = num(length, 0)
    if isQN or length <= 0 then return nil end
    local item = reaper.GetMediaItemTake_Item and reaper.GetMediaItemTake_Item(take)
    local loop = item and num(reaper.GetMediaItemInfo_Value(item, "B_LOOPSRC"), 0) > 0 or false
    local kind = reaper.GetMediaSourceType and reaper.GetMediaSourceType(source, "") or ""
    local sample = 1 / M.INPUT_RATE
    local plan = {
        frames = math.floor(duration * M.INPUT_RATE + 0.5),
        length = length, loop = loop, parts = {},
        outside = offset < -sample or offset + duration > length + sample,
        slack = M.ESTIMATED_LENGTH_SOURCES[kind] and M.ESTIMATED_LENGTH_SLACK or M.EXACT_LENGTH_SLACK,
    }
    plan.repeats = loop and plan.outside
    if plan.repeats then
        local from = offset % length
        if length - from < sample then from = 0 end
        local at = 0
        while at < duration - sample / 2 do
            local len = math.min(length - from, duration - at)
            plan.parts[#plan.parts + 1] = { from = from, len = len, at = at }
            at, from = at + len, 0
        end
    else
        local from = math.max(0, offset)
        local finish = plan.outside and math.min(length, offset + duration) or offset + duration
        if finish - from > sample then
            plan.parts[1] = { from = from, len = finish - from, at = from - offset }
        end
    end
    return plan
end

-- Frame count and data position of a FLOAT32 stereo WAV written by ffmpeg.
function M.floatWavInfo(path)
    local f = io.open(path, "rb")
    if not f then return nil end
    local size = f:seek("end")
    f:seek("set", 0)
    local head = f:read(12)
    if not head or #head < 12 or head:sub(1, 4) ~= "RIFF" or head:sub(9, 12) ~= "WAVE" then f:close() return nil end
    local blockAlign
    while true do
        local chunk = f:read(8)
        if not chunk or #chunk < 8 then f:close() return nil end
        local id, len = string.unpack("<c4I4", chunk)
        local at = f:seek()
        if id == "fmt " then
            local fmt = f:read(16)
            if not fmt or #fmt < 16 then f:close() return nil end
            local _, _, rate, _, align, bits = string.unpack("<I2I2I4I4I2I2", fmt)
            if rate ~= M.INPUT_RATE or align ~= 8 or bits ~= 32 then f:close() return nil end
            blockAlign = align
        elseif id == "data" then
            f:close()
            if not blockAlign then return nil end
            return { frames = math.min(len, size - at) // blockAlign, data = at }
        end
        f:seek("set", at + len + len % 2)
    end
end

-- Write a FLOAT32 stereo WAV of exactly `frames` frames from file sections
-- { path, data, frames, at }, sorted by `at`; everything between is silence.
function M.writeFloatWav(path, frames, sections)
    local bytes = frames * 8
    if frames <= 0 or bytes + 36 > 0xFFFFFFFF then return false, "invalid_length" end
    local out = io.open(path, "wb")
    if not out then return false, "open_failed" end
    local input
    local ok, err = pcall(function()
        local block = 65536
        local zeros = string.rep("\0", block)
        local function write(data) assert(out:write(data), "write_failed") end
        local function silence(count)
            local left = count * 8
            while left > 0 do
                local n = math.min(left, block)
                write(n == block and zeros or zeros:sub(1, n))
                left = left - n
            end
        end
        write(string.pack("<c4I4c4c4I4I2I2I4I4I2I2c4I4", "RIFF", bytes + 36, "WAVE", "fmt ", 16, 3, 2,
            M.INPUT_RATE, M.INPUT_RATE * 8, 8, 32, "data", bytes))
        local pos = 0
        for i, section in ipairs(sections) do
            local limit = sections[i + 1] and math.min(sections[i + 1].at, frames) or frames
            if section.at > pos then silence(section.at - pos) pos = section.at end
            local count = math.min(section.frames, limit - pos)
            if count > 0 then
                input = assert(io.open(section.path, "rb"), "open_section_failed")
                input:seek("set", section.data)
                local left = count * 8
                while left > 0 do
                    local data = input:read(math.min(left, block))
                    assert(data and #data > 0, "read_failed")
                    write(data)
                    left = left - #data
                end
                input:close()
                input = nil
                pos = pos + count
            end
        end
        silence(frames - pos)
    end)
    if input then input:close() end
    local closed = out:close()
    if not ok or not closed then
        os.remove(path)
        return false, tostring(err or "close_failed")
    end
    return true
end

-- Build the full input for a plan. extract(from, len, path, strict) runs
-- ffmpeg; the strict run stops at the first decoding error. Audio may only be
-- missing at the end of the file and by no more than the slack of the source
-- type. Anything else is a decoding problem and is refused, never filled.
function M.buildSourceRange(plan, outputPath, extract)
    local rate = M.INPUT_RATE
    local cache, temporary, sections = {}, {}, {}
    local function fetch(part)
        local key = part.from > 0 and "head" or "cycle"
        local found = cache[key]
        if found and found.len >= part.len - 1e-9 then return found end
        local path = outputPath .. ".range_" .. key .. ".wav"
        local strictPath = outputPath .. ".range_strict.wav"
        temporary[#temporary + 1] = path
        temporary[#temporary + 1] = strictPath
        extract(part.from, part.len, path, false)
        extract(part.from, part.len, strictPath, true)
        local info, strict = M.floatWavInfo(path), M.floatWavInfo(strictPath)
        if not info or info.frames < 1 then return nil, "no_source_audio" end
        if not strict or math.abs(strict.frames - info.frames) > 1 then return nil, "source_decode_error" end
        if info.frames < (part.len - plan.slack) * rate - 1.5 then return nil, "source_incomplete" end
        found = { path = path, data = info.data, frames = info.frames, len = part.len }
        cache[key] = found
        return found
    end
    local ok, reason = false, "outside_source"
    for i, part in ipairs(plan.parts) do
        local found, why = fetch(part)
        if not found then reason = why sections = nil break end
        local at = math.floor(part.at * rate + 0.5)
        local finish = math.floor((part.at + part.len) * rate + 0.5)
        sections[i] = { path = found.path, data = found.data, frames = math.min(found.frames, finish - at), at = at }
    end
    if sections and #sections > 0 then ok, reason = M.writeFloatWav(outputPath, plan.frames, sections) end
    for _, path in ipairs(temporary) do
        os.remove(path)
        os.remove(path .. ".ffmpeg.log")
    end
    return ok, reason
end

-- ------------------------------------------------------------------ run notes

-- Unique, ordered list of limitation codes collected during one import.
function M.newNotes()
    local notes = { list = {}, seen = {} }
    function notes.add(codes)
        for _, code in ipairs(codes or {}) do
            if not notes.seen[code] then
                notes.seen[code] = true
                notes.list[#notes.list + 1] = code
            end
        end
    end
    return notes
end

return M
