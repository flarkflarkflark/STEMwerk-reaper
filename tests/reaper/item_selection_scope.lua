-- Run in a disposable REAPER instance. The H4a-R1 launcher supplies the fixture
-- and the installed candidate path. The production callback and extraction
-- execute normally. Single and queued model dispatch stop at their boundaries.
local r = reaper
local out = assert(os.getenv("H4_JOB"))
local target = assert(os.getenv("H4_SCRIPT"))
local fixture = assert(os.getenv("H4_FIXTURE"))
assert(r.GetResourcePath() == os.getenv("H3B_PROFILE"))
assert(r.CountTracks(0) == 0 and not r.EnumProjects(1))
local report = assert(io.open(out .. "/trace.tsv", "w"))
local function log(...)
    local fields = {...}
    for i, field in ipairs(fields) do fields[i] = tostring(field):gsub("[\t\r\n]+", " ") end
    report:write(table.concat(fields, "\t") .. "\n")
    report:flush()
end

local f = assert(io.open(target, "rb"))
local source = f:read("*a")
f:close()
local count
source, count = source:gsub("showMessage = MESSAGES.showMessage", "showMessage = H4R1Message")
assert(count == 1)
source, count = source:gsub("\nmain%(%)[\r\n]*$", [[
H4R1 = {
    ext = EXT_SECTION, load = loadSettings, activate = activateWorkflowStemSet,
    sep = _sep, choosePlus = DEREVERB_WORKFLOW.selectPlusWorkflow,
    selection = function() return selectedItem, timeSelectionMode, itemPos, itemLen end,
}
]])
assert(count == 1)
local outcome
H4R1Message = function(title, text) outcome = {kind = "message", title = title, text = text} end
assert(load(source, "@" .. target))()
verifyProcessingAssetsReady = function() return true end
verifyDependenciesReadyForProcessing = function() return true end

local function beginCase()
    for i = r.CountTracks(0) - 1, 0, -1 do r.DeleteTrack(r.GetTrack(0, i)) end
    r.GetSet_LoopTimeRange(true, false, 0, 0, false)
    r.GetSet_LoopTimeRange(true, true, 0, 0, false)
    isProcessingActive = false
    PLUS_QUEUE = nil
    PROCESS_SELECTION_SNAPSHOT = nil
    selectedItemsNoTimeMap = nil
    timeSelectionItemMap = nil
    ACTIVE_RUN_CONFIG = nil
    outcome = nil
    for k, v in pairs({createNewTracks = "1", createFolder = "0", muteOriginal = "0",
        stemFileDestination = "temp", language = "en", device = "cpu", model = "htdemucs"}) do
        r.SetExtState(H4R1.ext, k, v, false)
    end
    H4R1.load()
end

local function track(selected, muted, solo)
    local i = r.CountTracks(0)
    r.InsertTrackAtIndex(i, false)
    local t = assert(r.GetTrack(0, i))
    r.SetTrackSelected(t, selected == true)
    r.SetMediaTrackInfo_Value(t, "B_MUTE", muted and 1 or 0)
    r.SetMediaTrackInfo_Value(t, "I_SOLO", solo and 2 or 0)
    return t
end

local function item(t, position, selected, muted)
    local i = assert(r.AddMediaItemToTrack(t))
    local take = assert(r.AddTakeToMediaItem(i))
    r.SetMediaItemTake_Source(take, assert(r.PCM_Source_CreateFromFile(fixture)))
    r.SetMediaItemTakeInfo_Value(take, "D_STARTOFFS", 2)
    r.SetMediaItemInfo_Value(i, "D_POSITION", position)
    r.SetMediaItemInfo_Value(i, "D_LENGTH", 4)
    r.SetMediaItemInfo_Value(i, "B_MUTE", muted and 1 or 0)
    r.SetMediaItemSelected(i, selected == true)
    return i
end

WORKFLOW.runSeparationWithProgress = function(path, _, model, options, prepare)
    local selected, range, pos, len = H4R1.selection()
    local prepared, failure = true, nil
    if prepare then prepared, failure = prepare() end
    assert(prepared, tostring(failure))
    local wave = assert(r.PCM_Source_CreateFromFile(path), "production extraction missing")
    local duration = r.GetMediaSourceLength(wave)
    r.PCM_Source_Destroy(wave)
    outcome = {kind = "single", item = selected, range = range, pos = pos,
        len = len, duration = duration, model = model, mode = options.workflowMode,
        source = options.workflowSource}
end
H4R1.sep.runSingleTrackSeparation = function(tracks)
    outcome = {kind = "multi", tracks = tracks, explicit = selectedItemsNoTimeMap}
end

local function run(mode, sourceMode, model)
    r.SetExtState(H4R1.ext, "model", model or "htdemucs", false)
    H4R1.load()
    if mode == "vocals_hq" or mode == "vocal_dereverb" then
        RUNTIME_PLUS_DEVICES = {[mode] = {{id = "cpu", identity = "cpu", name = "CPU", type = "cpu"}}}
        H4R1.choosePlus(mode)
        r.SetExtState(H4R1.ext, "plus_device_" .. mode, "cpu\tcpu\tCPU", false)
    else
        H4R1.activate(mode == "drumkit")
    end
    for _, stem in ipairs(STEMS) do stem.selected = true end
    r.SetExtState(H4R1.ext, "active_workflow_mode", mode or "", false)
    r.SetExtState(H4R1.ext, "active_workflow_source", sourceMode or "normal", false)
    runSeparationWorkflow()
    return assert(outcome, "no dispatch or refusal")
end

local function checkSingle(result, expectedItem, range, pos, len)
    assert(result.kind == "single", result.text or result.kind)
    if expectedItem then assert(result.item == expectedItem, "wrong source item") end
    assert(result.range == range, "wrong selection mode")
    assert(result.pos == pos and result.len == len, "wrong timeline geometry")
    assert(math.abs(result.duration - len) < 0.5 / 44100, "wrong input duration")
end

local function checkMap(result, expected)
    assert(result.kind == "multi" and result.explicit, "missing queued selection")
    for t, items in pairs(result.explicit) do
        local wanted = assert(expected[t], "unwanted source track")
        assert(#items == #wanted, "wrong item count")
        for i, selected in ipairs(items) do assert(selected == wanted[i], "wrong queued item") end
    end
    for t in pairs(expected) do assert(result.explicit[t], "missing source track") end
end

local function case(name, body)
    beginCase()
    local ok, message = xpcall(body, debug.traceback)
    log("case", name, ok and "pass" or "fail", message or "")
end

r.defer(function()
    for _, preset in ipairs({
        {"fast", "", "normal", "htdemucs"},
        {"quality", "", "normal", "htdemucs_ft"},
        {"six", "", "normal", "htdemucs_6s"},
        {"direct_kit", "drumkit", "dks_direct", "htdemucs"},
        {"kit_split", "drumkit", "dks_extract", "htdemucs_ft"},
    }) do
        case(preset[1], function()
            local sourceItem = item(track(true), 2, true)
            local result = run(preset[2], preset[3], preset[4])
            checkSingle(result, sourceItem, false, 2, 4)
            local expectedModel = preset[3] == "dks_direct" and "MDX23C-DrumSep-aufr33-jarredou.ckpt" or preset[4]
            assert(result.source == preset[3] and result.model == expectedModel, "wrong preset dispatch")
        end)
    end
    case("selected_track", function()
        local sourceItem = item(track(true), 2, false)
        checkSingle(run(), sourceItem, false, 2, 4)
        assert(r.IsMediaItemSelected(sourceItem))
    end)
    case("multiple_selected_items", function()
        local t = track(true)
        local a, b = item(t, 2, true), item(t, 8, true)
        checkMap(run(), {[t] = {a, b}})
    end)
    case("muted_item_filtered", function()
        local t = track(true)
        item(t, 2, true, true)
        local b = item(t, 8, true)
        checkMap(run(), {[t] = {b}})
    end)
    case("muted_track_filtered", function()
        item(track(true, true), 2, true)
        local t = track(true)
        local b = item(t, 8, true)
        checkMap(run(), {[t] = {b}})
    end)
    case("solo_audibility", function()
        item(track(true), 2, true)
        local t = track(true, false, true)
        local b = item(t, 8, true)
        checkMap(run(), {[t] = {b}})
    end)
    case("muted_track_refused", function()
        item(track(true, true), 2, false)
        local result = run()
        assert(result.kind == "message" and result.title == "No audible tracks")
    end)
    case("explicit_item_precedes_wider_time_selection", function()
        local i = item(track(true), 2, true)
        r.GetSet_LoopTimeRange(true, false, 0, 100, false)
        checkSingle(run(), i, false, 2, 4)
    end)
    case("time_selection_only", function()
        item(track(false), 2, false)
        r.GetSet_LoopTimeRange(true, false, 3, 5, false)
        checkSingle(run(), nil, true, 3, 2)
    end)
    for _, mode in ipairs({"vocals_hq", "vocal_dereverb"}) do
        case(mode .. "_selection_precedence", function()
            local i = item(track(true), 2, true)
            r.GetSet_LoopTimeRange(true, false, 0, 100, false)
            local result = run(mode)
            checkSingle(result, i, false, 2, 4)
            assert(result.mode == mode)
        end)
    end
    case("active_take_fx_refused", function()
        local i = item(track(true), 2, true)
        assert(r.TakeFX_AddByName(r.GetActiveTake(i), "JS: H3b/h3a_gain_p6db", -1) >= 0)
        local result = run()
        assert(result.kind == "message" and result.text:find("active Take FX", 1, true), "missing explicit refusal")
        assert(r.CountTracks(0) == 1 and r.GetMediaItemInfo_Value(i, "B_MUTE") == 0)
    end)
    report:close()
    assert(io.open(out .. "/done", "w")):close()
end)
