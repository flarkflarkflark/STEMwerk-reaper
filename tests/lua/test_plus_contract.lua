-- Stage H1: Plus selection/settings contract and reversible after-actions.
-- Pure module tests plus the real Plus importer under a mock REAPER.
local here = debug.getinfo(1, 'S').source:match('@?(.*[/\\])') or ''
local W = dofile(here .. '../../scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua')
local I = dofile(here .. '../../scripts/reaper/_internal/STEMwerk_Dereverb_Import.lua')
local passed, failed = 0, 0
local function check(value, name, extra)
    if value then passed = passed + 1; print('PASS ' .. name)
    else failed = failed + 1; print('FAIL ' .. name .. (extra and (' -- ' .. tostring(extra)) or '')) end
end

-- ---------------------------------------------------------------- settings
-- Exact persisted [STEMwerk] ExtState from the failing AMD Linux session.
local maintainer = { createNewTracks = true, stemFileDestination = 'temp', outputGrouping = 'per_item',
    muteOriginal = true, muteOriginalTrack = false, deleteOriginal = false, deleteOriginalTrack = false,
    muteSelection = false, deleteSelection = false, createFolder = false }
local c, why = W.plusSettingsContract(maintainer)
check(c and c.muteItems == true and c.muteTrack == false and #c.suppressed == 0,
    'maintainer settings accepted with Mute original', why)

c = W.plusSettingsContract({ createNewTracks = true, stemFileDestination = 'temp', muteOriginalTrack = true })
check(c and c.muteTrack and not c.muteItems, 'Mute track accepted')

c = W.plusSettingsContract({ createNewTracks = true, stemFileDestination = 'temp',
    muteOriginal = true, muteOriginalTrack = true })
check(c and c.muteTrack and not c.muteItems, 'conflicting legacy mute flags: track wins as in Normal cleanup')

c = W.plusSettingsContract({ createNewTracks = true, stemFileDestination = 'temp',
    deleteOriginal = true, deleteOriginalTrack = true, muteOriginal = true })
check(c and not c.muteItems and not c.muteTrack and #c.suppressed == 2,
    'suppressed Delete track never degrades into a mute')

c = W.plusSettingsContract({ createNewTracks = true, stemFileDestination = 'temp',
    deleteOriginal = true, muteSelection = true, deleteSelection = true })
check(c and #c.suppressed == 3 and not c.muteItems, 'destructive options suppressed and reported')

local _, r1 = W.plusSettingsContract({ createNewTracks = false, stemFileDestination = 'temp' })
check(r1 == 'plus_requires_new_tracks', 'In-place gives a specific reason')
local _, r2 = W.plusSettingsContract({ createNewTracks = true, stemFileDestination = 'custom' })
check(r2 == 'plus_requires_temp_storage', 'custom storage gives a specific reason')
local _, r3 = W.plusSettingsContract({ createNewTracks = true, stemFileDestination = 'project_media' })
check(r3 == 'plus_requires_temp_storage', 'project storage gives a specific reason')

local frozen = { createNewTracks = true, stemFileDestination = 'temp', deleteOriginal = true }
W.plusSettingsContract(frozen)
check(frozen.deleteOriginal == true, 'contract never mutates SETTINGS')

-- ---------------------------------------------------------------- plan
local function item(id, track, pos, len, extra)
    local it = { ref = { id = id }, track = track, pos = pos, len = len, hasTake = true, isMidi = false, audible = true }
    for k, v in pairs(extra or {}) do it[k] = v end
    return it
end
local T1, T2 = { id = 'T1' }, { id = 'T2' }

-- Exact failing interactive state: one trimmed item (SOFFS 10.04 s), its
-- track selected, and a project-wide time selection left in place.
local yello = item('yello', T1, 0, 207)
local plan, reason = W.resolvePlusPlan({
    selectedItems = { yello },
    selectedTracks = { { ref = T1, audible = true, items = { yello } } },
    timeSelection = { start = 0, finish = 3491.7558836084063 },
})
check(plan and plan.mode == 'selected_items' and #plan.jobs == 1, 'maintainer selection resolves to one job', reason)
check(plan and plan.jobs[1].start == 0 and plan.jobs[1].len == 207 and plan.jobs[1].partial == false,
    'full item processed, time selection not applied')
check(plan and plan.timeSelectionIgnored == true, 'ignored time selection is reported')

local a, b = item('a', T1, 10, 5), item('b', T2, 30, 8)
plan = W.resolvePlusPlan({ selectedItems = { a, b } })
check(plan and #plan.jobs == 2 and plan.jobs[1].item.id == 'a' and plan.jobs[2].item.id == 'b',
    'multiple items on two tracks become ordered jobs')

local muted = item('m', T1, 0, 3, { audible = false })
plan = W.resolvePlusPlan({ selectedItems = { muted, a } })
check(plan and #plan.jobs == 1 and plan.jobs[1].item.id == 'a', 'inaudible selected item skipped when audible ones exist')
plan = W.resolvePlusPlan({ selectedItems = { muted } })
check(plan and #plan.jobs == 1 and plan.jobs[1].item.id == 'm', 'explicit muted-only selection kept like Normal')

_, reason = W.resolvePlusPlan({ selectedItems = { a, item('midi', T1, 0, 1, { isMidi = true }) } })
check(reason == 'plus_selection_contains_midi', 'MIDI in selection gives a specific reason')
_, reason = W.resolvePlusPlan({ selectedItems = { item('nt', T1, 0, 1, { hasTake = false }) } })
check(reason == 'plus_selection_item_without_take', 'take-less item gives a specific reason')
_, reason = W.resolvePlusPlan({ selectedItems = { item('z', T1, 0, 0) } })
check(reason == 'plus_selection_item_empty', 'empty item gives a specific reason')

plan = W.resolvePlusPlan({
    selectedTracks = { { ref = T1, audible = true, items = {
        item('t1', T1, 0, 4), item('t2', T1, 5, 4, { audible = false }), item('t3', T1, 10, 4, { isMidi = true }),
        item('t4', T1, 20, 4) } } },
    timeSelection = { start = 1, finish = 2 },
})
check(plan and plan.mode == 'selected_tracks' and #plan.jobs == 2 and plan.skippedMidi == 1
    and plan.jobs[1].len == 4 and plan.timeSelectionIgnored, 'track selection: audible audio items, full length')
_, reason = W.resolvePlusPlan({ selectedTracks = { { ref = T1, audible = false, items = { a } } } })
check(reason == 'plus_tracks_not_audible', 'inaudible tracks give a specific reason')
_, reason = W.resolvePlusPlan({ selectedTracks = { { ref = T1, audible = true, items = {} } } })
check(reason == 'plus_tracks_without_audio_items', 'empty tracks give a specific reason')

plan = W.resolvePlusPlan({
    timeSelection = { start = 12, finish = 33 },
    allItems = { item('p', T1, 10, 5), item('q', T2, 30, 8), item('far', T2, 100, 5),
        item('tiny', T1, 32.995, 1) },
})
check(plan and plan.mode == 'time_selection' and #plan.jobs == 2, 'time selection only: overlapping items')
check(plan and plan.jobs[1].start == 12 and plan.jobs[1].len == 3 and plan.jobs[1].partial,
    'first partial segment exact')
check(plan and plan.jobs[2].start == 30 and plan.jobs[2].len == 3 and plan.jobs[2].partial,
    'second partial segment exact')
_, reason = W.resolvePlusPlan({ timeSelection = { start = 50, finish = 60 }, allItems = { a } })
check(reason == 'plus_time_selection_no_audio_items', 'empty time selection gives a specific reason')
_, reason = W.resolvePlusPlan({})
check(reason == 'plus_nothing_selected', 'nothing selected')

local acts = W.plusAfterActions({ muteItems = true, muteTrack = false }, { item = 'I', track = 'T' })
check(acts.muteItem == 'I' and acts.muteTrack == nil, 'after-actions follow contract')
check(W.plusRunTitle({ workflowMode = 'vocals_hq', jobIndex = 2, jobCount = 3 }, function(k) return 'Vocals HQ' end)
    == 'Vocals HQ (2/3)', 'queued progress title shows job number')
check(W.plusRunTitle({ workflowMode = 'vocals_hq' }, function(k) return 'Vocals HQ' end) == 'Vocals HQ',
    'single job title unchanged')

-- ---------------------------------------------------------------- importer
local function response(a1, b1) return 'OK:' .. #a1 .. ':' .. a1 .. #b1 .. ':' .. b1 end
local function mock(opts)
    opts = opts or {}
    local st = { tracks = {}, undoBegin = 0, undoEnd = 0, insertCalls = 0 }
    local r = {}
    function r.ValidatePtr(p, kind) return type(p) == 'table' and p.kind == kind end
    function r.CountTracks() return #st.tracks end
    function r.Undo_BeginBlock() st.undoBegin = st.undoBegin + 1; st.snapshot = #st.tracks end
    function r.Undo_EndBlock() st.undoEnd = st.undoEnd + 1 end
    function r.Undo_DoUndo2() while #st.tracks > st.snapshot do table.remove(st.tracks) end end
    function r.InsertTrackAtIndex(idx)
        st.insertCalls = st.insertCalls + 1
        table.insert(st.tracks, idx + 1, { items = {} })
    end
    function r.GetTrack(_, idx) return st.tracks[idx + 1] end
    function r.GetSetMediaTrackInfo_String(tr, _, name) tr.name = name; return true, name end
    function r.AddMediaItemToTrack(tr) local it = { position = 0, length = 0 }; table.insert(tr.items, it); return it end
    function r.AddTakeToMediaItem(it) local tk = {}; it.take = tk; return tk end
    function r.PCM_Source_CreateFromFile(path)
        if opts.failSource and st.insertCalls == opts.failSource then return nil end
        return { path = path }
    end
    function r.SetMediaItemTake_Source(tk, src) tk.source = src end
    function r.GetMediaItemTake_Source(tk) return tk.source end
    function r.GetMediaSourceFileName(src) return src.path end
    function r.GetMediaSourceLength() return 5, false end
    function r.GetMediaSourceSampleRate() return 44100 end
    function r.GetMediaSourceNumChannels() return 2 end
    function r.SetMediaItemInfo_Value(it, key, v)
        if key == 'D_POSITION' then it.position = v elseif key == 'D_LENGTH' then it.length = v
        elseif key == 'B_MUTE' then it.mute = v; st.itemMuteWrites = (st.itemMuteWrites or 0) + 1 end
    end
    function r.GetMediaItemInfo_Value(it, key)
        if key == 'D_POSITION' then return it.position elseif key == 'D_LENGTH' then return it.length
        elseif key == 'B_MUTE' then return it.mute or 0 end
    end
    function r.SetMediaTrackInfo_Value(tr, key, v) if key == 'B_MUTE' then tr.mute = v end end
    function r.GetMediaTrackInfo_Value(tr, key) if key == 'B_MUTE' then return tr.mute or 0 end end
    function r.DeleteTrack(tr)
        for i = #st.tracks, 1, -1 do if st.tracks[i] == tr then table.remove(st.tracks, i); return end end
    end
    return r, st
end
local paths = { vocals = '/run/vocals.wav', instrumental = '/run/instrumental.wav' }
local function approvedMap()
    local ok, _, map = I.gateDereverbImport({ outputDir = '/run', inputFile = '/run/input.wav', runId = 'run-h1',
        stdoutFile = '/run/stdout.txt', doneFile = '/run/done.txt', exitCodeFile = '/run/exit_code.txt',
        pythonPath = 'python', validatorScript = 'validator.py', quoteArg = function(x) return x end,
        execProcess = function() return 0, response(paths.vocals, paths.instrumental) end,
        plusRun = { workflowMode = 'vocals_hq', entries = { { id = 'vocals' }, { id = 'instrumental' } } } })
    assert(ok)
    return map
end
local function snapshot(after)
    return { itemPos = 10, itemLen = 5, selectedCount = 2, title = 'Vocals HQ', after = after, entries = {
        { id = 'vocals', name = 'Vocals', selected = true }, { id = 'instrumental', name = 'Instrumental', selected = true } } }
end

local srcItem = { kind = 'MediaItem*', mute = 0 }
local srcTrack = { kind = 'MediaTrack*', mute = 0 }
local r, st = mock()
local ok, why2, count = I.importPlusStems(r, approvedMap(), snapshot({ muteItem = srcItem }))
check(ok and count == 2 and srcItem.mute == 1 and st.undoBegin == 1 and st.undoEnd == 1,
    'Mute original applied once inside the import undo block', why2)

r, st = mock()
ok = I.importPlusStems(r, approvedMap(), snapshot({ muteTrack = srcTrack }))
check(ok and srcTrack.mute == 1, 'Mute track applied inside the import undo block')

local srcItem2 = { kind = 'MediaItem*', mute = 0 }
r, st = mock({ failSource = 2 })
ok = I.importPlusStems(r, approvedMap(), snapshot({ muteItem = srcItem2 }))
check(not ok and #st.tracks == 0 and srcItem2.mute == 0 and st.undoBegin == st.undoEnd,
    'failed import creates no tracks and leaves the source unmuted')

local stale = { kind = 'gone' }
r, st = mock()
ok = I.importPlusStems(r, approvedMap(), snapshot({ muteItem = stale }))
check(not ok and #st.tracks == 0, 'invalid mute target rolls the whole import back')

local preMuted = { kind = 'MediaItem*', mute = 1 }
r, st = mock()
ok = I.importPlusStems(r, approvedMap(), snapshot({ muteItem = preMuted }))
check(ok and preMuted.mute == 1, 'already muted source stays muted')

r, st = mock()
ok = I.importPlusStems(r, approvedMap(), snapshot(nil))
check(ok and #st.tracks == 2, 'no after-actions keeps the source untouched')

print(string.format('PLUS CONTRACT: %d passed, %d failed', passed, failed))
os.exit(failed == 0 and 0 or 1)
