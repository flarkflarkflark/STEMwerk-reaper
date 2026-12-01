-- Pure Lua unit tests for Stage H2b-R1 Source State & De-Reverb Import remediations.
local sourceState = dofile("scripts/reaper/_internal/STEMwerk_Source_State.lua")
local dereverbImport = dofile("scripts/reaper/_internal/STEMwerk_Dereverb_Import.lua")

local passed, failed = 0, 0
local function check(cond, name)
    if cond then
        passed = passed + 1
    else
        failed = failed + 1
        io.stderr:write("FAIL: " .. tostring(name) .. "\n")
    end
end

-- F-10: Split track_sends (0) and track_receives (-1)
do
    local mockReaper = {
        GetTrackNumSends = function(track, category)
            return track.sends[category] or 0
        end,
        TrackFX_GetCount = function() return 0 end,
        GetMediaTrackInfo_Value = function() return 1 end,
    }
    local recvOnly = { sends = { [0] = 0, [-1] = 2, [1] = 0 } }
    local limR = sourceState.trackLimitations(mockReaper, recvOnly)
    check(#limR == 1 and limR[1] == "track_receives", "F-10 receive-only reports track_receives")

    local sendOnly = { sends = { [0] = 1, [-1] = 0, [1] = 0 } }
    local limS = sourceState.trackLimitations(mockReaper, sendOnly)
    check(#limS == 1 and limS[1] == "track_sends", "F-10 send-only reports track_sends")
end

-- F-09: Folder boundary detection
do
    local mockReaper = {
        GetMediaTrackInfo_Value = function(tr, key)
            if key == "I_FOLDERDEPTH" then return tr.depth end
            return 0
        end,
    }
    local b1, d1 = sourceState.isFolderBoundaryTrack(mockReaper, { depth = 1 })
    check(b1 == true and d1 == 1, "F-09 folder opener detected as boundary")
    local b2, d2 = sourceState.isFolderBoundaryTrack(mockReaper, { depth = -2 })
    check(b2 == true and d2 == -2, "F-09 folder closer detected as boundary")
    local b0, d0 = sourceState.isFolderBoundaryTrack(mockReaper, { depth = 0 })
    check(b0 == false and d0 == 0, "F-09 plain track is not boundary")
end

-- F-04: Channel mode filters & fail-closed checks + no blind multichannel copy
do
    local function makeTakeReaper(cm, srcCh)
        return {
            TakeFX_GetCount = function() return 0 end,
            GetMediaItemTake_Item = function() return nil end,
            GetMediaItemTakeInfo_Value = function(_, key)
                if key == "I_CHANMODE" then return cm end
                return 0
            end,
            GetMediaItemTake_Source = function() return {} end,
            GetMediaSourceNumChannels = function() return srcCh end,
        }
    end
    for cm, expectedFilter in pairs({
        [1] = "pan=stereo|c0=c1|c1=c0",
        [2] = "pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1",
        [3] = "pan=stereo|c0=c0|c1=c0",
        [4] = "pan=stereo|c0=c1|c1=c1",
    }) do
        local r = makeTakeReaper(cm, 2)
        local flt, ren, _, _, err = sourceState.ffmpegChanModeFilter(r, {})
        check(flt == expectedFilter and ren == true and err == nil, "F-04 filter cm=" .. cm)
        check(sourceState.sourcePreparationIssue(r, {}) == nil, "F-04 supported cm=" .. cm)
    end
    check(sourceState.sourcePreparationIssue(makeTakeReaper(5, 2), {}) == "source_channel_mode_unsupported",
        "F-04 cm>4 rejected")
    check(sourceState.sourcePreparationIssue(makeTakeReaper(0, 4), {}) == "source_channel_mode_unsupported",
        "F-04 4ch source rejected")
    check(sourceState.sourcePreparationIssue(makeTakeReaper(4, 1), {}) == "source_channel_mode_unsupported",
        "F-04 1ch mono right rejected")
    check(sourceState.sourcePreparationIssue(makeTakeReaper(1, 1), {}) == "source_channel_mode_unsupported",
        "F-04 1ch mono reverse rejected")
    check(sourceState.sourcePreparationIssue(makeTakeReaper(3, 1), {}) == nil,
        "F-04 1ch mono left allowed")

    -- applyToStemItem must refuse cm > 4 and never copy cm=1/3/4 when renders.chanmode=true
    local recorded = {}
    local applyReaper = {
        SetMediaItemInfo_Value = function() return true end,
        SetMediaItemTakeInfo_Value = function(_, key, val) recorded[key] = val; return true end,
        GetMediaItemTake_Source = function() return {} end,
        GetMediaSourceLength = function() return 2.0, false end,
        GetMediaSourceSampleRate = function() return 44100 end,
    }
    local baseState = {
        len = 2.0, renders = { playback = false, chanmode = true },
        item_fields = { D_VOL = 1 }, fade_in = {}, fade_out = {}, keep_fade_in = true, keep_fade_out = true,
        take_fields = { D_VOL = 1 }, playback = { D_PLAYRATE = 1 }, take_envelopes = {}, notes = {},
    }
    baseState.chanmode = 1
    recorded = {}
    local _, ok1 = sourceState.applyToStemItem(applyReaper, {}, {}, baseState)
    check(ok1 ~= false and recorded.I_CHANMODE == 0, "F-04 reverse stereo not double-swapped")
    baseState.chanmode = 4
    recorded = {}
    local _, ok4 = sourceState.applyToStemItem(applyReaper, {}, {}, baseState)
    check(ok4 ~= false and recorded.I_CHANMODE == 2, "F-04 mono-right sets I_CHANMODE=2, not 4")
    baseState.chanmode = 6
    baseState.notes = {}
    local n6, ok6 = sourceState.applyToStemItem(applyReaper, {}, {}, baseState)
    check(ok6 == false and n6[#n6] == "channel_mode_rendered_unverified", "F-04 apply rejects cm>4")
end

-- F-11: Genuine shape=5 Bezier tail preservation on exact boundary + linear approximation mid-segment
do
    local chunk = "<VOLENV\nACT 1\nPT 0 0.25 5 1 0 0 0.65\nPT 1 0.9 5 0 0 -0.5\nPT 3 0.4 0\n>\n"
    local shiftedExact, noteExact = sourceState.shiftEnvelopeChunk(chunk, 1.0, 1.0)
    check(noteExact == nil and shiftedExact:find("PT 0 0.9 5 0 0 -0.5", 1, true) ~= nil,
        "F-11 exact boundary preserves Bezier tail")
    local shiftedMid, noteMid = sourceState.shiftEnvelopeChunk(chunk, 1.2, 1.0)
    check(noteMid == "envelope_curve_approximated", "F-11 mid-segment Bezier emits note")
    local firstShape = shiftedMid:match("\nPT 0 [^\n]+ (%d+)")
    check(firstShape == "0", "F-11 mid-segment Bezier emits linear shape=0")
end

-- F-06: setNextDereverbFidelity keeps backward compatibility when nil
check(type(dereverbImport.setNextDereverbFidelity) == "function", "F-06 setNextDereverbFidelity exported")

print(string.format("SOURCE_STATE_H2B_R1: %d passed, %d failed", passed, failed))
assert(failed == 0)
