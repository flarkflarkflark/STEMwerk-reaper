-- Project simulation for tests/test_import_source_range.py. The extraction and
-- import code is taken from the real scripts; only REAPER and the window code
-- are replaced. Undo works on full snapshots of the simulated project.
local ROOT = ...
local SCRIPTS = ROOT .. "/scripts/reaper/"

local function read(path)
    local f = assert(io.open(path, "rb"), path)
    local data = f:read("*a"):gsub("\r\n", "\n")
    f:close()
    return data
end
local main = read(SCRIPTS .. "STEMwerk.lua")
local function slice(text, from, to)
    local a = assert(text:find(from, 1, true), from)
    local b = assert(text:find(to, a, true), to)
    return text:sub(a, b - 1)
end

-- ------------------------------------------------------------------- REAPER
P = { tracks = {}, undo = {}, depth = 0, selection = { 0, 0 } }
local ITEM = { D_VOL = 1, D_FADEINLEN = 0, D_FADEINLEN_AUTO = -1, D_FADEOUTLEN = 0, D_FADEOUTLEN_AUTO = -1,
    B_LOOPSRC = 1, B_MUTE = 0 }
local TAKE = { D_VOL = 1, D_PAN = 0, D_PANLAW = -1, D_PLAYRATE = 1, D_PITCH = 0, B_PPITCH = 1, I_PITCHMODE = -1,
    D_STARTOFFS = 0, I_CHANMODE = 0 }
local TRACK = { D_VOL = 1, D_PAN = 0, D_WIDTH = 1, B_MAINSEND = 1, I_FOLDERDEPTH = 0, B_MUTE = 0 }
local function object(kind, defaults)
    local v = {}
    for k, x in pairs(defaults) do v[k] = x end
    return { kind = kind, v = v, name = "" }
end
function newTrack(name) local t = object("MediaTrack*", TRACK) t.items, t.name = {}, name or "" return t end
local function indexOf(list, x) for i, y in ipairs(list) do if x == y then return i end end end
local function trackOf(item) for _, t in ipairs(P.tracks) do if indexOf(t.items, item) then return t end end end

function snapshot()
    local out = {}
    local function values(v)
        local keys = {}
        for k in pairs(v) do keys[#keys + 1] = k end
        table.sort(keys)
        for _, k in ipairs(keys) do out[#out + 1] = k .. "=" .. tostring(v[k]) end
    end
    for i, t in ipairs(P.tracks) do
        out[#out + 1] = "TRACK " .. i .. " " .. t.name
        values(t.v)
        for _, item in ipairs(t.items) do
            out[#out + 1] = "ITEM"
            values(item.v)
            for _, take in ipairs(item.takes) do
                out[#out + 1] = "TAKE " .. take.name .. " " .. tostring(take.source and take.source.path)
                values(take.v)
            end
        end
    end
    return table.concat(out, "\n")
end

local function wavLength(path)
    local f = io.open(path, "rb")
    if not f then return nil end
    local head = f:read(12)
    if not head or head:sub(1, 4) ~= "RIFF" then f:close() return nil end
    local rate, align
    while true do
        local c = f:read(8)
        if not c or #c < 8 then f:close() return nil end
        local id, len = string.unpack("<c4I4", c)
        local at = f:seek()
        if id == "fmt " then local _, _, r, _, a = string.unpack("<I2I2I4I4I2", f:read(14)) rate, align = r, a end
        if id == "data" then f:close() return (len // align) / rate, rate end
        f:seek("set", at + len + len % 2)
    end
end

reaper = {}
local R = reaper
function R.ValidatePtr(x, kind) return type(x) == "table" and x.kind == kind and not x.deleted end
function R.CountTracks() return #P.tracks end
function R.GetTrack(_, i) return P.tracks[i + 1] end
function R.InsertTrackAtIndex(i) table.insert(P.tracks, i + 1, newTrack()) end
function R.DeleteTrack(t) t.deleted = true table.remove(P.tracks, indexOf(P.tracks, t)) end
function R.CountTrackMediaItems(t) return #t.items end
function R.GetTrackMediaItem(t, i) return t.items[i + 1] end
function R.GetMediaItem_Track(item) return trackOf(item) end
function R.AddMediaItemToTrack(t) local i = object("MediaItem*", ITEM) i.takes, i.v.B_LOOPSRC = {}, 0 t.items[#t.items + 1] = i return i end
function R.DeleteTrackMediaItem(t, item) item.deleted = true table.remove(t.items, indexOf(t.items, item)) return true end
function R.AddTakeToMediaItem(item) local t = object("MediaItem_Take*", TAKE) t.item = item item.takes[#item.takes + 1] = t return t end
function R.CountTakes(item) return #item.takes end
function R.GetTake(item, i) return item.takes[i + 1] end
function R.GetActiveTake(item) return item.takes[1] end
function R.SetActiveTake() end
function R.GetMediaItemTake_Item(take) return take.item end
function R.GetMediaItemTake_Source(take) return take.source end
function R.SetMediaItemTake_Source(take, source) take.source = source end
function R.PCM_Source_CreateFromFile(path)
    local len, rate = wavLength(path)
    return len and { path = path, length = len, rate = rate, type = "WAVE" } or nil
end
function R.GetMediaSourceFileName(s) return s.path end
function R.GetMediaSourceLength(s) return s.length, s.isQN or false end
function R.GetMediaSourceSampleRate(s) return s.rate end
function R.GetMediaSourceType(s) return s.type end
function R.GetMediaSourceNumChannels() return 2 end
function R.GetMediaItemInfo_Value(x, k) return x.v[k] or 0 end
function R.SetMediaItemInfo_Value(x, k, v) x.v[k] = v return true end
R.GetMediaItemTakeInfo_Value, R.SetMediaItemTakeInfo_Value = R.GetMediaItemInfo_Value, R.SetMediaItemInfo_Value
function R.GetMediaTrackInfo_Value(t, k) if k == "IP_TRACKNUMBER" then return indexOf(P.tracks, t) end return t.v[k] or 0 end
R.SetMediaTrackInfo_Value = R.SetMediaItemInfo_Value
local function nameInfo(x, _, value, set) if set then x.name = value end return true, x.name end
R.GetSetMediaTrackInfo_String, R.GetSetMediaItemTakeInfo_String = nameInfo, nameInfo
function R.GetTrackName(t) return true, t.name end
function R.IsMediaItemSelected(item) return item.selected == true end
function R.CountSelectedMediaItems() return 0 end
function R.GetSelectedTrack() return nil end
function R.GetSet_LoopTimeRange() return P.selection[1], P.selection[2] end
function R.CountTakeEnvelopes() return 0 end
R.CountTrackEnvelopes, R.GetTakeNumStretchMarkers, R.TakeFX_GetCount, R.TrackFX_GetCount, R.GetTrackNumSends =
    R.CountTakeEnvelopes, R.CountTakeEnvelopes, R.CountTakeEnvelopes, R.CountTakeEnvelopes, R.CountTakeEnvelopes
function R.GetItemStateChunk(item) return true, "<ITEM\n>\n" end
function R.SplitMediaItem(item, pos)
    local v = item.v
    if pos <= v.D_POSITION or pos >= v.D_POSITION + v.D_LENGTH then return nil end
    local right = object("MediaItem*", item.v)
    right.takes = {}
    for _, take in ipairs(item.takes) do
        local copy = object("MediaItem_Take*", take.v)
        copy.item, copy.source, copy.name = right, take.source, take.name
        copy.v.D_STARTOFFS = take.v.D_STARTOFFS + (pos - v.D_POSITION) * take.v.D_PLAYRATE
        right.takes[#right.takes + 1] = copy
    end
    right.v.D_POSITION, right.v.D_LENGTH = pos, v.D_POSITION + v.D_LENGTH - pos
    v.D_LENGTH = pos - v.D_POSITION
    local track = trackOf(item)
    table.insert(track.items, indexOf(track.items, item) + 1, right)
    return right
end
function R.Undo_BeginBlock() if P.depth == 0 then P.before = snapshot() end P.depth = P.depth + 1 end
function R.Undo_EndBlock(label)
    P.depth = P.depth - 1
    assert(P.depth >= 0, "unbalanced undo block")
    if P.depth == 0 then P.undo[#P.undo + 1] = { label = label, before = P.before, after = snapshot() } end
end
R.PreventUIRefresh, R.UpdateArrange, R.SetEditCurPos = function() end, function() end, function() end
function R.GetPlayState() return 0 end
function R.GetCursorPosition() return 0 end

-- ----------------------------------------------------- surroundings and code
LOG, MESSAGES, RESULTS = {}, {}, {}
OS, PATH_SEP, SCRIPT_NAME, FFMPEG_PATH = "Linux", "/", "STEMwerk", "ffmpeg"
SETTINGS = { createNewTracks = true, language = "en" }
SW_LOG = setmetatable({
    logExecResult = function(cmd, _, out) LOG[#LOG + 1] = cmd .. (out and out ~= "" and (" " .. out) or "") end,
    readExitCode = function(path) return path end,
    preserveDiagnosticsForRun = function(_, opts) DIAGNOSTICS = DIAGNOSTICS or {} DIAGNOSTICS[#DIAGNOSTICS + 1] = opts end,
    readFileSnippet = function() return "worker finished" end,
}, { __index = function() return function() end end })
SW_TIMING = setmetatable({}, { __index = function() return function() end end })
SOURCE_STATE = dofile(SCRIPTS .. "_internal/STEMwerk_Source_State.lua")
function debugLog() end
function writeTimingEvent() end
function T(key) return key end
function trSafeValue(_, fallback) return fallback end
function rgbToReaperColor() return 0 end
function fileExists(path) local f = io.open(path, "rb") if f then f:close() end return f ~= nil end
function makeDir() end
function getProcessingSoloActive() return false end
function getTempDir() return TMP end
function getItemDisplayNameForTakes() return "item" end
function showMessage(title, text, kind) MESSAGES[#MESSAGES + 1] = { title = title, text = text, kind = kind } end
function showResultWindow(_, data) RESULTS[#RESULTS + 1] = data end
function normalizeOutputGrouping(v) return v or "per_item" end
function isEffectiveRun6Stem() return false end
function effectiveRunModel() return "htdemucs" end
function effectiveRunRequestedParallel() return true end
function effectiveRunDevice() return "auto" end
function isDrumKitWorkflowActive() return multiTrackQueue and multiTrackQueue.isDrumKitWorkflow end
function activeDrumKitFolderSuffix() return "Kit" end
function applyMultiTrackResultRuntime() end
function resolveResultMethodLabel() return "" end
function logNormalFinalMethodDiagnostics() end
function cleanupTempWorkDir() end
function buildKnownSeparationFailureMessage() return nil end
function explodeTakesFromItem() return 0 end
function addPostProcessCandidate() end
function collectStemPathsFromStdoutJson() return {} end
function exec_capture() error("not on this system") end
function quoteArg(v) return v end
AUDIBILITY = { isTrackAudible = function() return true end, isItemAudible = function() return true end }
UI_Window = { ensureTrackHeight = function() end, adjustTrackLayout = function() end }
progressState, multiTrackQueue = {}, {}
WORKFLOW = { quotePosixShellArg = function(v) return "'" .. tostring(v):gsub("'", "'\\''") .. "'" end }
HELPERS = {
    getNoAudibleTargetsMessage = function() return "none" end,
    stemSourceNames = function() return "Track", "Item" end,
    buildStemOutputNames = function(track, item, stem)
        return { trackName = stem .. " - " .. track, takeName = stem .. " - " .. item, folderBase = track }
    end,
    applyTrackColorIfEnabled = function() end, applyItemColorIfEnabled = function() end,
    applyTakeColorIfEnabled = function() end, refreshImportedMediaItems = function() end,
    stripAudioExtension = function(v) return v end, takeStorageNoteLines = function() return {} end,
    noteLine = function(key) return key end, finalizeStemFiles = function(stems) return stems end,
}
DKS_WORKFLOW = { SOURCE_EXTRACT = "dks_extract", WORKFLOW_DRUMKIT = "drumkit", DIRECT_DKS_MODEL = "m",
    isDrumKitSource = function(s) return s == "dks_extract" or s == "dks_direct" end }
DEREVERB_WORKFLOW = { WORKFLOW_DEREVERB = "dereverb", isDereverbSource = function() return false end }
local function stemSet(names)
    local out = {}
    for i, name in ipairs(names) do out[i] = { name = name, selected = true, color = { 1, 1, 1 } } end
    return out
end
STEMS = stemSet({ "Vocals", "Drums", "Bass", "Other" })
DRUMKIT_STEMS = stemSet({ "Kick", "Snare", "Toms", "Hi-Hat", "Ride", "Crash" })
function normalizeStemPathKey(name) return tostring(name):lower() end
function normalizeStemPathMap(map) return map end
function resolveStemSetForPaths(map) if map.kick then return DRUMKIT_STEMS, true end return STEMS, false end
_sep = setmetatable({}, { __index = function() return function() end end })

local function run(code, name) assert(load(code, "=" .. name))() end
run(slice(main, "local function fileSizeBytes(p)", "\nend\n") .. "\nend\n"
    .. slice(main, "local function runFfmpegExtract(", "-- Fallback extractor:")
    .. "local function renderTakeAccessorToWav() return false, 'no accessor in this test' end\n"
    .. slice(main, "function accessorEquivalentToExtraction", "-- Progress window state")
    .. "\nRENDER = { item = renderItemToWav, single = renderSingleItemToWav, selection = renderTimeSelectionToWav }\n",
    "extraction")
run(slice(main, "SOURCE_FIDELITY_NOTES = nil\n\nfunction sourceFidelityNotes", "-- Process stems after separation completes"),
    "import")
run(slice(main, "_sep.processAllStemsResult = function()", "-- Separation workflow"), "batch")

local workflow = read(SCRIPTS .. "_internal/STEMwerk_Workflow.lua")
C = { captureSourceState = captureSourceStateForStems, applySourceState = applySourceStateToStem,
    rgbToReaperColor = rgbToReaperColor }
function buildTakeImportStemEntries(paths)
    local out = {}
    for _, stem in ipairs((resolveStemSetForPaths(paths))) do
        out[#out + 1] = { stem = stem, path = paths[normalizeStemPathKey(stem.name)] }
    end
    return out
end
run(slice(workflow, "-- Build all new takes before changing", "function WORKFLOW.replaceInPlace(")
    .. "function WORKFLOW.replaceInPlace(item, stemPaths, itemPos, itemLen, nameBase)\n"
    .. "    return replaceWithStemTakes(item, stemPaths, itemPos, itemLen, nameBase)\nend\n", "in place")

-- ----------------------------------------------------------------- shorthand
function addItem(track, spec)
    local item = R.AddMediaItemToTrack(track)
    item.v.D_POSITION, item.v.D_LENGTH, item.v.B_LOOPSRC, item.selected = spec.pos or 0, spec.len, spec.loop, true
    local take = R.AddTakeToMediaItem(item)
    take.source = { path = spec.path, length = spec.source, rate = spec.rate_hz or 44100, type = spec.type or "WAVE", isQN = spec.qn }
    take.v.D_STARTOFFS, take.v.D_PLAYRATE, take.v.D_PITCH = spec.offs or 0, spec.rate or 1, spec.pitch or 0
    return item
end
-- Stands in for the model: every stem has the exact length of its input.
function separate(input, dir, names)
    local data, stems = read_raw(input), {}
    for _, name in ipairs(names) do
        local path = dir .. "/" .. name .. ".wav"
        local f = assert(io.open(path, "wb"))
        f:write(data)
        f:close()
        stems[name] = path
    end
    return stems
end
function read_raw(path) local f = assert(io.open(path, "rb")) local d = f:read("*a") f:close() return d end
KIT = { "kick", "snare", "toms", "hi-hat", "ride", "crash" }
MIX = { "vocals", "drums", "bass", "other" }
function logged(text) for _, line in ipairs(LOG) do if line:find(text, 1, true) then return line end end return nil end
