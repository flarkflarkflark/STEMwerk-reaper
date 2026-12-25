"""Deterministic Stage J1 tests: context-aware Main GUI, Simple/Advanced modes.

The pure contract lives in scripts/reaper/_internal/STEMwerk_Main_Context.lua.
The render/dispatch tests load the production STEMwerk.lua under stubbed
REAPER/gfx APIs, draw the real Main columns and record every drawn string.
"""

import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua") or shutil.which("lua5.4")
MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
CONTEXT = ROOT / "scripts/reaper/_internal/STEMwerk_Main_Context.lua"
WORKFLOWS = ("normal_fast", "normal_quality", "normal_6stem", "direct_kit", "kit_split", "vocals_hq", "vocal_dereverb")
ALL_OPTIONAL = ("drum_separation", "vocals_hq", "vocal_dereverb")

JSON_LUA = r"""
local function enc(v)
    local t = type(v)
    if t == "nil" then return "null" end
    if t == "boolean" or t == "number" then return tostring(v) end
    if t == "string" then return '"' .. v:gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('\n', '\\n'):gsub('[%z\1-\31]', '') .. '"' end
    if #v > 0 or next(v) == nil then
        local p = {}
        for _, x in ipairs(v) do p[#p + 1] = enc(x) end
        return "[" .. table.concat(p, ",") .. "]"
    end
    local p = {}
    for k, x in pairs(v) do
        if type(x) ~= "function" then p[#p + 1] = enc(tostring(k)) .. ":" .. enc(x) end
    end
    return "{" .. table.concat(p, ",") .. "}"
end
J1_JSON = enc
"""

PURE = JSON_LUA + r"""
local M = dofile(arg[1])
local out = { ids = {}, controls = {}, eff = {}, migrate = {}, layout = {}, auto = {} }
local settingsFor = {
    normal_fast = { model = "htdemucs" }, normal_quality = { model = "htdemucs_ft" },
    normal_6stem = { model = "htdemucs_6s" },
    direct_kit = { model = "htdemucs_6s", workflowMode = "drumkit", workflowSource = "dks_direct" },
    kit_split = { model = "htdemucs_ft", workflowMode = "drumkit", workflowSource = "dks_extract" },
    vocals_hq = { workflowMode = "vocals_hq", workflowSource = "normal" },
    vocal_dereverb = { workflowMode = "vocal_dereverb", workflowSource = "normal" },
}
for id, s in pairs(settingsFor) do
    out.ids[id] = M.workflowId(s)
    for _, mode in ipairs({ "simple", "advanced" }) do
        out.controls[id .. ":" .. mode] = M.controls(id, mode)
    end
    local raw = { model = s.model, workflowMode = s.workflowMode, workflowSource = s.workflowSource,
        createNewTracks = false, stemFileDestination = "custom", outputGrouping = "source_track", createFolder = true,
        postProcessTakes = "explode_in_place", deleteOriginal = true, muteOriginal = false, parallelProcessing = true,
        device = "auto", colorMode = "both" }
    local eff = M.effectiveSettings(raw, id)
    out.eff[id] = { eff = eff, opts = M.effectiveOptions(id, raw), rawUnchanged = (raw.createNewTracks == false
        and raw.stemFileDestination == "custom" and raw.createFolder == true) }
    local nt = { model = s.model, workflowMode = s.workflowMode, workflowSource = s.workflowSource,
        createNewTracks = true, stemFileDestination = "temp", deleteOriginalTrack = true, muteOriginalTrack = true }
    out.eff[id].newTracksDeleteTrack = M.effectiveOptions(id, nt)
end
local function ext(t) return function(k) return t[k] or "" end end
out.migrate.clean = { M.resolveUiMode(ext({ language = "nl", pythonPath = "/x" })) }
out.migrate.existing = { M.resolveUiMode(ext({ createNewTracks = "0", model = "htdemucs_ft" })) }
out.migrate.stored_simple = { M.resolveUiMode(ext({ uiMode = "simple", createNewTracks = "1" })) }
out.migrate.stored_advanced = { M.resolveUiMode(ext({ uiMode = "advanced" })) }
out.migrate.invalid = { M.resolveUiMode(ext({ uiMode = "expert" })) }
local cols = { { id = "a", weight = 76, maxW = 100 }, { id = "b", weight = 82, maxW = 108 }, { id = "c", weight = 72, maxW = 104 },
    { id = "d", weight = 80, maxW = 116 }, { id = "e", weight = 70, maxW = 100 }, { id = "f", weight = 76, maxW = 104 } }
local function flat(L)
    local list = {}
    for i, id in ipairs(L) do list[i] = { id = id, x = L[id].x, w = L[id].w } end
    return list
end
out.layout.advanced = flat(M.columnLayout(cols, 10, 470, 5))
out.layout.simple = flat(M.columnLayout({ cols[1], cols[2], cols[4], { id = "s", weight = 154, maxW = 176 } }, 10, 470, 5))
for _, n in ipairs({ "AMD Radeon RX 9070", "AMDRadeonRX9070", "NVIDIA GeForce RTX 3060 Laptop GPU", "AMD Radeon RX 7900 XTX", "Apple MPS" }) do
    out.auto[n] = M.autoDeviceLabel(n)
end
out.auto["<none>"] = M.autoDeviceLabel(nil)
out.tooltip = M.plusModelTooltip(M.PLUS_MODEL_DETAILS.viperx) .. "\n--\n" .. M.plusModelTooltip(M.PLUS_MODEL_DETAILS.foxjoy)
print(J1_JSON(out))
"""

HARNESS = JSON_LUA + r"""
local mainPath, mode, stateDir, modelDir, extSpec = arg[1], arg[2], arg[3], arg[4], arg[5]
local ext = { createNewTracks = "1", stemFileDestination = "temp", language = "en", device = "auto" }
if extSpec and extSpec ~= "" then
    for k, v in extSpec:gmatch("([%w_]+)=([^;]*)") do
        if v == "<nil>" then ext[k] = nil else ext[k] = v end
    end
end
reaper = setmetatable({
    GetOS = function() return "Linux" end,
    -- Rendering fixture: return a qualified backend from the read-only
    -- Setup helper. Receipt validation is exercised by the I2 and K-R1 tests.
    ExecProcess = function(command)
        if command:find("drum-status", 1, true) then return "0\nrocm\n" end
        return "1\n"
    end,
    GetAppVersion = function() return "7.84/linux64" end,
    GetResourcePath = function() return stateDir end,
    GetExtState = function(_, key) return ext[key] or "" end,
    SetExtState = function(_, key, val) ext[key] = tostring(val) end,
    DeleteExtState = function(_, key) ext[key] = nil end,
    HasExtState = function(_, key) return ext[key] ~= nil end,
    ShowMessageBox = function() return 1 end,
    defer = function() end, atexit = function() end,
    CountTracks = function() return 0 end, CountSelectedTracks = function() return 0 end,
    CountSelectedMediaItems = function() return 0 end, CountMediaItems = function() return 0 end,
    GetSet_LoopTimeRange = function() return 0, 0 end, GetSet_LoopTimeRange2 = function() return 0, 0 end,
    EnumProjects = function() return nil end, PreventUIRefresh = function() end, UpdateArrange = function() end,
    Undo_BeginBlock = function() end, Undo_EndBlock = function() end, GetMousePosition = function() return 0, 0 end,
    GetPlayState = function() return 0 end, time_precise = os.clock,
    ColorToNative = function(r, g, b) return r + g * 256 + b * 65536 end,
    GetThemeColor = function() return -1 end, GetToggleCommandState = function() return 0 end,
}, { __index = function() return function() return nil end end })

local f = assert(io.open(mainPath, "rb")); local src = f:read("*a"); f:close()
src = assert(src:gsub("local SW_SETUP = dofile", "SW_SETUP = dofile"))
src = assert(src:gsub("local function selectDirectDrumKitWorkflow%(%)", "selectDirectDrumKitWorkflow = function()"))
src = assert(src:gsub("local function selectExtractDrumKitWorkflow%(%)", "selectExtractDrumKitWorkflow = function()"))
src = assert(src:gsub("local function clearDialogWorkflowSelection%(%)", "clearDialogWorkflowSelection = function()"))
src = assert(src:gsub("local function loadSettings%(", "loadSettings = function("))
src = assert(src:gsub("showMessage = MESSAGES.showMessage", "showMessage = function() end"))
src = assert(src:gsub("dofile%(script_path %.%. \"_internal/STEMwerk_Settings.lua\"%)", "loadfile(script_path .. \"_internal/STEMwerk_Settings.lua\")()"))
src = assert(src:gsub("\nmain%(%)[\r\n]*$", "\n"))

J1_DRAWN = {}
local injected = {}
gfx = setmetatable({
    x = 0, y = 0, w = 840, h = 600, texth = 12, mouse_cap = 0, mouse_x = -100, mouse_y = -100, mouse_wheel = 0,
    measurestr = function(s) return #tostring(s or "") * 6, 12 end,
    drawstr = function(s) J1_DRAWN[#J1_DRAWN + 1] = tostring(s) end,
    getchar = function() return table.remove(injected, 1) or 0 end,
}, { __index = function() return function() return 0 end end })

assert(load(src, "@" .. mainPath))()
SW_SETUP.getRuntimePaths = function()
    return { runtimeBase = stateDir, runtimeState = stateDir .. "/state", runtimePython = stateDir .. "/.venv/bin/python" }
end
B0_getDefaultModelCacheDir = function() return modelDir end
SW_SETUP.invalidateComponentReadinessCache()
loadSettings()

local PROCESSING_KEYS = { "model", "device", "createNewTracks", "createFolder", "outputGrouping", "colorMode",
    "stemFileDestination", "customStemDir", "postProcessTakes", "muteOriginal", "muteSelection", "deleteOriginal",
    "deleteSelection", "deleteOriginalTrack", "muteOriginalTrack", "parallelProcessing", "keepTempFiles",
    "workflowMode", "workflowSource" }
local function snapshot()
    local t = {}
    for _, k in ipairs(PROCESSING_KEYS) do t[k] = SETTINGS[k] end
    local stems = {}
    for _, st in ipairs(STEMS) do stems[#stems + 1] = tostring(st.name or st.id) .. "=" .. tostring(st.selected) end
    t.stems = table.concat(stems, ",")
    return t
end
local function pick(wf)
    if wf == "direct_kit" then return selectDirectDrumKitWorkflow() end
    if wf == "kit_split" then return selectExtractDrumKitWorkflow() end
    if wf == "vocals_hq" or wf == "vocal_dereverb" then DEREVERB_WORKFLOW.selectPlusWorkflow(wf); return SETTINGS.workflowMode == wf end
    clearDialogWorkflowSelection()
    setModelPreservingStemIntent(({ normal_fast = "htdemucs", normal_quality = "htdemucs_ft", normal_6stem = "htdemucs_6s" })[wf])
    return true
end
local function render(uiMode)
    SETTINGS.uiMode = uiMode
    J1_DRAWN = {}
    local ctx = { S = function(v) return math.floor(v * 1.7 + 0.5) end, w = 840, h = 600, mx = -100, my = -100,
        mouseDown = false, rightMouseDown = false, time = 0 }
    renderUiModeToggle(ctx)
    renderMainColumns(ctx)
    local seen, list = {}, {}
    for _, s in ipairs(J1_DRAWN) do if not seen[s] then seen[s] = true; list[#list + 1] = s end end
    return list
end

local out = {}
if mode == "matrix" then
    out.available = {}
    for _, wf in ipairs({ "normal_fast", "normal_quality", "normal_6stem", "direct_kit", "kit_split", "vocals_hq", "vocal_dereverb" }) do
        -- Every workflow starts from a persisted "worst case" left by an
        -- earlier Normal run: 6-Stem model, Folder and Delete original.
        clearDialogWorkflowSelection()
        setModelPreservingStemIntent("htdemucs_6s")
        SETTINGS.createNewTracks = true
        SETTINGS.createFolder, SETTINGS.deleteOriginal = true, true
        local ok = pick(wf)
        out.available[wf] = ok and true or false
        if ok then
            local before = snapshot()
            local simple = render("simple")
            local mid = snapshot()
            local advanced = render("advanced")
            local after = snapshot()
            local simple2 = render("simple")
            local stable = true
            for k, v in pairs(before) do
                local ok1 = (mid[k] == v and after[k] == v)
                if not ok1 then stable = false; out.unstable = (out.unstable or "") .. wf .. ":" .. k .. " " end
            end
            out[wf] = { simple = simple, advanced = advanced, simple2 = simple2, stable = stable,
                workflowId = MAIN_CONTEXT.workflowId(SETTINGS), is6 = MAIN_CONTEXT.isSixStem(MAIN_CONTEXT.workflowId(SETTINGS)),
                effective = MAIN_CONTEXT.effectiveOptions(MAIN_CONTEXT.workflowId(SETTINGS), SETTINGS) }
        end
    end
elseif mode == "migration" then
    out.uiMode = SETTINGS.uiMode
    saveSettings()
    out.saved = ext.uiMode
    loadSettings()
    out.reloaded = SETTINGS.uiMode
elseif mode == "summary" then
    -- The Simple summary must describe the effective configuration.
    local cases = {}
    local function case(name, wf, apply)
        pick(wf)
        for k, v in pairs(apply) do SETTINGS[k] = v end
        cases[name] = { drawn = render("simple"), opts = MAIN_CONTEXT.effectiveOptions(MAIN_CONTEXT.workflowId(SETTINGS), SETTINGS) }
    end
    local base = { createNewTracks = true, stemFileDestination = "temp", createFolder = false, outputGrouping = "per_item",
        muteOriginal = false, deleteOriginal = false, deleteOriginalTrack = false, muteOriginalTrack = false,
        muteSelection = false, deleteSelection = false, postProcessTakes = "none", colorMode = "both" }
    local function with(t) local r = {} for k, v in pairs(base) do r[k] = v end for k, v in pairs(t) do r[k] = v end return r end
    case("normal_default", "normal_fast", with({}))
    case("normal_inplace_explode", "normal_quality", with({ createNewTracks = false, postProcessTakes = "explode_new_tracks" }))
    case("normal_delete_track_folder_pertrack", "normal_fast", with({ deleteOriginalTrack = true, deleteOriginal = true,
        createFolder = true, outputGrouping = "source_track", colorMode = "off", stemFileDestination = "project_media" }))
    case("kit_mute_track_custom", "kit_split", with({ muteOriginalTrack = true, stemFileDestination = "custom", customStemDir = "/x" }))
    case("plus_hidden_inplace_delete", "vocals_hq", with({ createNewTracks = false, stemFileDestination = "custom",
        deleteOriginal = true, createFolder = true }))
    case("plus_mute_original", "vocal_dereverb", with({ muteOriginal = true }))
    -- "Project" means the project folder only once the project has a file.
    case("normal_project_unsaved", "normal_fast", with({ stemFileDestination = "project_media" }))
    case("plus_project_unsaved", "vocals_hq", with({ stemFileDestination = "project_media" }))
    reaper.EnumProjects = function() return 0, "/projects/song.rpp" end
    case("normal_project_saved", "normal_fast", with({ stemFileDestination = "project_media" }))
    case("plus_project_saved", "vocals_hq", with({ stemFileDestination = "project_media" }))
    out.cases = cases
elseif mode == "source_actions" then
    local answer, prompts = 7, {}
    reaper.ShowMessageBox = function(body, _, kind)
        assert(kind == 4)
        prompts[#prompts + 1] = body
        return answer
    end
    local function pressMute(wf, newTracks, conflicting)
        pick(wf)
        SETTINGS.createNewTracks, SETTINGS.muteOriginal = newTracks, false
        SETTINGS.deleteOriginal, SETTINGS.deleteOriginalTrack = conflicting, conflicting
        muteOriginalFromMain(true)
        return { mute = SETTINGS.muteOriginal, delete = SETTINGS.deleteOriginal, track = SETTINGS.deleteOriginalTrack }
    end
    out.in_place = pressMute("normal_fast", false, true)
    out.declined = pressMute("normal_fast", true, true)
    answer = 6
    out.accepted = pressMute("normal_fast", true, true)
    out.plus = pressMute("vocals_hq", false, false)
    saveSettings()
    loadSettings()
    out.persisted = SETTINGS.muteOriginal and not SETTINGS.createNewTracks
    out.prompts = prompts
elseif mode == "source_confirmation" then
    local reached, callbacks, revision = 0, {}, 1
    reaper.defer = function(fn) callbacks[#callbacks + 1] = fn end
    reaper.GetProjectStateChangeCount = function() return revision end
    reaper.ShowMessageBox = function() error("external source confirmation") end
    SW_SETUP.getComponentReadiness = function() return { ready = true } end
    verifyProcessingAssetsReady = function()
        reached = reached + 1
        return false
    end
    local function run(uiMode, newTracks, setting, keys, workflow, approval, stale)
        callbacks = {}
        SETTINGS.uiMode, SETTINGS.createNewTracks = uiMode, newTracks
        SETTINGS.deleteOriginal = setting == "deleteOriginal"
        SETTINGS.deleteOriginalTrack = setting == "deleteOriginalTrack"
        SETTINGS.deleteSelection = setting == "deleteSelection"
        if workflow then
            reaper.SetExtState(EXT_SECTION, "active_workflow_mode", "drumkit", false)
            reaper.SetExtState(EXT_SECTION, "active_workflow_source", workflow, false)
        end
        saveSettings()
        loadSettings()
        local prior = reached
        runSeparationWorkflow(nil, approval)
        local prompt = GUI.modal and GUI.modal.message
        if stale then revision = revision + 1 end
        for _, key in ipairs(keys or {}) do
            injected[#injected + 1] = key
            assert(table.remove(callbacks, 1))()
        end
        assert(not isProcessingActive and SETTINGS[setting] and ext[setting] == "1")
        return { prompt = prompt, reached = reached - prior }
    end
    out.simple_item_no = run("simple", true, "deleteOriginal", {27})
    out.advanced_track_no = run("advanced", true, "deleteOriginalTrack", {13})
    out.kit_selection_no = run("simple", true, "deleteSelection", {-1}, "dks_direct")
    out.in_place = run("simple", false, "deleteOriginal")
    out.item_yes = run("simple", true, "deleteOriginal", {9, 13})
    out.same_run_retry = run("simple", true, "deleteOriginal", nil, nil,
        {action = "delete_original", source = WORKFLOW.sourceSelectionSnapshot()})
    out.changed_action = run("simple", true, "deleteOriginalTrack", nil, nil,
        {action = "delete_original", source = WORKFLOW.sourceSelectionSnapshot()})
    out.stale_selection = run("simple", true, "deleteOriginal", {9, 13}, nil, nil, true)
    out.new_run_no = run("simple", true, "deleteOriginal", {27})
    SETTINGS.postProcessTakes = "explode_new_tracks"
    out.persisted_explode_no = run("simple", false, "deleteOriginal", {27})
elseif mode == "unsaved" then
    pick("normal_fast")
    local where = {}
    gfx.drawstr = function(s)
        J1_DRAWN[#J1_DRAWN + 1] = tostring(s)
        where[tostring(s)] = { x = gfx.x, y = gfx.y }
    end
    local function tipOn(uiMode, label)
        gfx.mouse_x, gfx.mouse_y = -100, -100
        render(uiMode)
        local at = where[label]
        if not at then return "not drawn: " .. label end
        gfx.mouse_x, gfx.mouse_y, GUI.tooltip = at.x + 2, at.y + 2, nil
        render(uiMode)
        gfx.mouse_x, gfx.mouse_y = -100, -100
        return GUI.tooltip or "no tooltip"
    end
    SETTINGS.stemFileDestination = "temp"
    out.temp_advanced = render("advanced")
    SETTINGS.stemFileDestination = "project_media"
    out.unsaved_advanced = render("advanced")
    out.short_tip = tipOn("advanced", "Not saved yet: Temp")
    out.summary_tip = tipOn("simple", "\226\128\162 Storage: Temp folder")
    reaper.EnumProjects = function() return 0, "/projects/song.rpp" end
    out.saved_advanced = render("advanced")
elseif mode == "keyboard" then
    local function key(wf, ch)
        pick(wf)
        local before = snapshot()
        injected[#injected + 1] = ch
        handleDialogKeyboard({})
        local r = { before = before, after = snapshot(), modal = GUI.modal and GUI.modal.title or nil }
        GUI.modal = nil
        return r
    end
    out.direct_S = key("direct_kit", 115)
    out.direct_F = key("direct_kit", 102)
    out.direct_5 = key("direct_kit", 53)
    out.plus_Q = key("vocals_hq", 113)
    out.kit_Q = key("kit_split", 113)
    out.kit_6 = key("kit_split", 54)
    out.normal_S = key("normal_fast", 115)
    out.normal_fast_5 = key("normal_fast", 53)
    out.normal_6_5 = key("normal_6stem", 53)
    out.plus_K = key("vocal_dereverb", 107)
    out.normal_Z = key("normal_fast", 122)
    out.normal_X = key("normal_fast", 120)
elseif mode == "canstart" then
    local realAvail = isModelAvailableInCurrentMode
    isModelAvailableInCurrentMode = function(id) return id ~= "htdemucs_6s" end
    clearDialogWorkflowSelection(); SETTINGS.model = "htdemucs_6s"
    pick("direct_kit"); GUI.modal = nil
    out.direct_with_unavailable_normal_model = canStartProcessingFromDialog()
    out.direct_modal = GUI.modal and GUI.modal.title or nil
    GUI.modal = nil
    clearDialogWorkflowSelection(); SETTINGS.model = "htdemucs_6s"
    out.normal_with_unavailable_model = canStartProcessingFromDialog()
    GUI.modal = nil
    isModelAvailableInCurrentMode = realAvail
    clearDialogWorkflowSelection(); SETTINGS.model = "htdemucs"
    SETTINGS.createNewTracks, SETTINGS.stemFileDestination, SETTINGS.customStemDir = false, "custom", ""
    out.normal_custom_without_dir = canStartProcessingFromDialog()
    out.normal_custom_modal = GUI.modal and GUI.modal.title or "none"
    GUI.modal = nil
    RUNTIME_PLUS_DEVICES = { vocals_hq = { { id = "cpu", name = "CPU", identity = "cpu", type = "cpu" } } }
    DEREVERB_WORKFLOW.selectPlusWorkflow("vocals_hq")
    out.plus_custom_without_dir = canStartProcessingFromDialog()
    out.plus_modal = GUI.modal and GUI.modal.title or "none"
    GUI.modal = nil
    SETTINGS.customStemDir = stateDir
    out.plus_custom_with_dir = canStartProcessingFromDialog()
    out.plus_custom_with_dir_modal = GUI.modal and GUI.modal.title or "none"
    GUI.modal = nil
    SETTINGS.customStemDir = ""
    local _, reasonRaw = DEREVERB_WORKFLOW.plusSettingsContract(SETTINGS)
    local contractEff = DEREVERB_WORKFLOW.plusSettingsContract(MAIN_CONTEXT.effectiveSettings(SETTINGS, "vocals_hq"))
    out.plus_raw_reason = reasonRaw
    out.plus_effective_ok = contractEff ~= nil
    out.plus_settings_preserved = (SETTINGS.createNewTracks == false and SETTINGS.stemFileDestination == "custom")
end
print("J1RESULT " .. J1_JSON(out))
"""


def _lua(script: str, *args: str) -> str:
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    # Component readiness honours this variable; another test leaving it behind must not change what is drawn.
    env = {k: v for k, v in os.environ.items() if k != "AUDIO_SEPARATOR_MODEL_DIR"}
    res = subprocess.run([LUA, "-", *args], input=script, capture_output=True, text=True, timeout=60, check=False, env=env)
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-3000:]
    return res.stdout


def _runtime(tmp_path: Path, selected) -> tuple[Path, Path]:
    state_dir = tmp_path / "runtime"
    (state_dir / "state").mkdir(parents=True)
    (state_dir / ".venv/bin").mkdir(parents=True)
    (state_dir / ".venv/bin/python").write_text("#!/bin/sh\n")
    (state_dir / ".venv-drumsep-rocm/bin").mkdir(parents=True)
    (state_dir / ".venv-drumsep-rocm/bin/python").write_text("#!/bin/sh\n")
    (state_dir / "state/bootstrap.env").write_text("STATUS=ok\nPYTHON_PATH=/x\n")
    model_dir = state_dir / "models"
    model_dir.mkdir()
    for name, size, header in (
        ("955717e8-8726e21a.th", 84141911, b"PK\x03\x04"), ("htdemucs.yaml", 21, b"models: ['htdemucs']\n"),
        ("aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt", 437652699, b"PK\x03\x04"),
        ("aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml", 2417, b"audio:\n"),
        ("model_bs_roformer_ep_317_sdr_12.9755.ckpt", 639331213, b"PK\x03\x04"),
        ("model_bs_roformer_ep_317_sdr_12.9755.yaml", 2273, b"audio:\n"),
        ("Reverb_HQ_By_FoxJoy.onnx", 66780123, b"\x08\x07\x12\x07pyto"),
    ):
        with (model_dir / name).open("wb") as fh:
            fh.write(header)
            fh.truncate(size)
    (state_dir / "state/components.json").write_text(json.dumps({
        "schema": 1, "selected": ["normal_stems", *selected], "ambiguous": [],
        "drum_verification": {"rocm": {"status": "ok", "source": "rocm", "identity": "id"}},
    }))
    return state_dir, model_dir


def _harness(tmp_path, mode, selected=ALL_OPTIONAL, ext=""):
    state_dir, model_dir = _runtime(tmp_path, selected)
    out = _lua(HARNESS, str(MAIN), mode, str(state_dir), str(model_dir), ext)
    line = [ln for ln in out.splitlines() if ln.startswith("J1RESULT ")][-1]
    return json.loads(line[len("J1RESULT "):])


@pytest.fixture(scope="module")
def pure():
    return json.loads(_lua(PURE, str(CONTEXT)).strip().splitlines()[-1])


def test_workflow_ids(pure):
    assert pure["ids"] == {wf: wf for wf in WORKFLOWS}


def test_control_matrix(pure):
    c = pure["controls"]
    for wf in WORKFLOWS:
        simple, adv = c[f"{wf}:simple"], c[f"{wf}:advanced"]
        assert simple["outputSummary"] and not adv["outputSummary"]
        for key in ("outputMode", "grouping", "storage", "folder", "processing", "tempFiles", "after", "soloPresets", "modelInfo"):
            assert not simple[key], (wf, key)
        assert simple["stems"] and adv["stems"] and simple["device"] and adv["device"]
    for wf in ("normal_fast", "normal_quality", "normal_6stem"):
        assert c[f"{wf}:simple"]["presets"] and c[f"{wf}:simple"]["modelChoice"]
        adv = c[f"{wf}:advanced"]
        assert all(adv[k] for k in ("presets", "soloPresets", "modelChoice", "processing", "outputMode", "grouping",
                                    "storage", "folder", "afterDestructive"))
    assert not c["direct_kit:advanced"]["modelChoice"] and c["direct_kit:advanced"]["modelInfo"]
    assert not c["direct_kit:simple"]["modelChoice"] and not c["direct_kit:simple"]["modelInfo"]
    assert c["kit_split:simple"]["modelChoice"] and c["kit_split:advanced"]["modelChoice"]
    for wf in ("direct_kit", "kit_split"):
        assert not c[f"{wf}:advanced"]["presets"]
        assert all(c[f"{wf}:advanced"][k] for k in ("outputMode", "grouping", "storage", "folder", "afterDestructive", "processing"))
    for wf in ("vocals_hq", "vocal_dereverb"):
        adv = c[f"{wf}:advanced"]
        assert adv["fixedOutput"] and adv["modelInfo"] and adv["after"]
        assert adv["storage"], wf
        for key in ("outputMode", "grouping", "folder", "afterDestructive", "processing", "tempFiles",
                    "modelChoice", "presets"):
            assert not adv[key], (wf, key)


def test_effective_options_normalize_only_plus(pure):
    for wf in ("vocals_hq", "vocal_dereverb"):
        eff = pure["eff"][wf]["eff"]
        assert eff["createNewTracks"] is True and eff["stemFileDestination"] == "custom"
        assert eff["createFolder"] is False and eff["outputGrouping"] == "per_item" and eff["postProcessTakes"] == "none"
        assert eff["deleteOriginal"] is True  # left for the Plus contract, which suppresses and reports it
        assert pure["eff"][wf]["opts"]["source"] == "kept" and pure["eff"][wf]["rawUnchanged"]
        # Plus contract precedence: a suppressed Delete track never degrades into a mute.
        assert pure["eff"][wf]["newTracksDeleteTrack"]["source"] == "kept"
    for wf in ("normal_fast", "normal_quality", "normal_6stem", "direct_kit", "kit_split"):
        eff = pure["eff"][wf]["eff"]
        assert eff["createNewTracks"] is False and eff["stemFileDestination"] == "custom" and eff["createFolder"] is True
        assert pure["eff"][wf]["opts"]["source"] == "takes_added"
        assert pure["eff"][wf]["newTracksDeleteTrack"]["source"] == "track_deleted"
        assert pure["eff"][wf]["newTracksDeleteTrack"]["destructive"] is True
    assert pure["eff"]["direct_kit"]["opts"]["model"] == "DrumSep MDX23C"
    assert pure["eff"]["kit_split"]["opts"]["stage1Model"] == "htdemucs_ft"


def test_ui_mode_migration_policy(pure):
    m = pure["migrate"]
    assert m["clean"] == ["simple", "clean_profile_default"]
    assert m["existing"] == ["advanced", "migrated_existing_profile"]
    assert m["stored_simple"] == ["simple", "stored"]
    assert m["stored_advanced"] == ["advanced", "stored"]
    assert m["invalid"] == ["simple", "clean_profile_default"]


def test_column_layout_fits_and_does_not_overlap(pure):
    for name, layout in pure["layout"].items():
        cols = layout
        assert len(cols) == (6 if name == "advanced" else 4), name
        assert cols[0]["x"] >= 10 and cols[-1]["x"] + cols[-1]["w"] <= 480, name
        for a, b in zip(cols, cols[1:]):
            assert a["x"] + a["w"] < b["x"], name


def test_auto_device_labels(pure):
    assert pure["auto"]["AMD Radeon RX 9070"] == "Auto (RX 9070)"
    assert pure["auto"]["AMDRadeonRX9070"] == "Auto (RX 9070)"
    assert pure["auto"]["NVIDIA GeForce RTX 3060 Laptop GPU"] == "Auto (RTX 3060)"
    assert pure["auto"]["AMD Radeon RX 7900 XTX"] == "Auto (RX 7900 XTX)"
    assert pure["auto"]["Apple MPS"] == "Auto (Apple MPS)"
    assert pure["auto"]["<none>"] == "Auto"


def test_plus_model_details_keep_technical_identity(pure):
    tip = pure["tooltip"]
    for needle in ("RoFormer HQ", "BS-RoFormer", "model_bs_roformer_ep_317_sdr_12.9755.ckpt", "BS-Roformer-Viperx-1297",
                   "ViperX (weights)", "De-Reverb HQ", "MDX-Net (ONNX)", "Reverb_HQ_By_FoxJoy.onnx", "Reverb HQ By FoxJoy"):
        assert needle in tip
    wf = (ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua").read_text()
    assert 'name = "ViperX 1297 BS-Roformer", shortName = "ViperX 1297", detail = "viperx"' in wf
    assert 'name = "FoxJoy De-Reverb", shortName = "FoxJoy", detail = "foxjoy"' in wf


@pytest.mark.parametrize("combo", [c for r in range(4) for c in itertools.combinations(ALL_OPTIONAL, r)])
def test_rendered_main_matches_workflow_matrix(tmp_path, combo):
    out = _harness(tmp_path, "matrix", combo)
    has = {"direct_kit": "drum_separation" in combo, "kit_split": "drum_separation" in combo,
           "vocals_hq": "vocals_hq" in combo, "vocal_dereverb": "vocal_dereverb" in combo}
    for wf in WORKFLOWS:
        expected = has.get(wf, True)
        assert out["available"][wf] is expected, (wf, combo)
        if not expected:
            continue
        r = out[wf]
        assert r["stable"], out.get("unstable")
        assert r["workflowId"] == wf and r["is6"] == (wf == "normal_6stem")
        # REAPER Native appends model shortcuts ("Fast (F)"); compare both forms.
        def labels(seq):
            return set(seq) | {re.sub(r" \((?:F|Q|S)\)$", "", x) for x in seq}
        simple, adv = labels(r["simple"]), labels(r["advanced"])
        assert r["simple"] == r["simple2"]
        for label, flag in (("Direct Kit", has["direct_kit"]), ("Kit Split", has["kit_split"]),
                            ("Vocals HQ", has["vocals_hq"]), ("Vocal De-Reverb", has["vocal_dereverb"])):
            assert any(label in s for s in r["simple"]) is flag, (wf, label)
            assert any(label in s for s in r["advanced"]) is flag, (wf, label)
        assert "Simple" in simple and "Advanced" in simple and "Change in Advanced" in simple
        for hidden in ("In-place", "Per item", "Per track", "Project", "Custom", "Parallel", "Sequential",
                       "Delete track", "Keep", "Delete"):
            assert hidden not in simple, (wf, hidden)
        assert not any(s.startswith("Guitar (G") or s.startswith("Piano (P") for s in simple | adv)
        assert "ViperX 1297" not in simple | adv and "FoxJoy De-Reverb" not in simple | adv
        if wf.startswith("normal"):
            assert {"Fast", "Quality", "6-Stem", "Karaoke (K)", "All (A)"} <= simple
            assert {"V", "D", "B", "O", "In-place", "Per item", "Project", "Parallel", "Delete original"} <= adv
            assert any(s.startswith("Guitar") for s in simple) is (wf == "normal_6stem")
            assert ("G" in adv and "P" in adv) is (wf == "normal_6stem")
            # The persisted Delete original is shown (warning) instead of applied invisibly.
            assert "\u2022 Delete original" in simple
        if wf == "direct_kit":
            assert not {"Fast", "Quality", "Expanded", "6-Stem", "Karaoke (K)", "Drum extract:"} & (simple | adv)
            assert "DrumSep" in adv and "DrumSep" not in simple
            assert {"In-place", "Per item", "Delete original", "Folder"} <= adv
        if wf == "kit_split":
            assert {"Drum extract:", "Fast", "Quality", "6-Stem"} <= simple
            assert "Karaoke (K)" not in simple | adv and "DrumSep" not in simple | adv
        if wf in ("vocals_hq", "vocal_dereverb"):
            assert "RoFormer HQ" in adv and "RoFormer HQ" not in simple
            assert ("De-Reverb HQ" in adv) is (wf == "vocal_dereverb")
            for hidden in ("In-place", "Per item", "Per track", "Folder", "Delete original",
                           "Delete track", "Parallel", "Fast", "Karaoke (K)"):
                assert hidden not in adv, (wf, hidden)
            # Plus honors the same three storage choices as Normal.
            assert {"New tracks", "Temp folder", "Project", "Custom", "Mute original", "Mute track"} <= adv
            assert "\u2022 Original kept" in simple and "\u2022 Folder" not in simple


def test_simple_summary_reflects_effective_configuration(tmp_path):
    cases = _harness(tmp_path, "summary")["cases"]

    def lines(name):
        return {s[2:] for s in cases[name]["drawn"] if s.startswith("\u2022 ")}

    assert lines("normal_default") == {"New tracks", "Storage: Temp folder", "Original kept", "Stem colours: tracks + items"}
    assert {"In-place", "Stems added as takes", "Explode to new tracks"} <= lines("normal_inplace_explode") or \
        {"In-place", "Stems added as takes"} <= lines("normal_inplace_explode")
    assert not any("Folder" in x for x in lines("normal_inplace_explode"))
    dl = lines("normal_delete_track_folder_pertrack")
    assert {"New tracks", "Delete track", "Folder", "Per track", "Stem colours: off"} <= dl
    assert "Storage: Temp folder" in dl  # project storage, but the project has no file yet
    assert cases["normal_delete_track_folder_pertrack"]["opts"]["destructive"] is True
    assert {"New tracks", "Mute track"} <= lines("kit_mute_track_custom")
    assert "Storage: Custom" in lines("kit_mute_track_custom")
    # Plus: hidden In-place/Folder/Delete are not applied, so not listed; the
    # Plus importer does honor the storage choice and the colour mode.
    pl = lines("plus_hidden_inplace_delete")
    assert pl == {"New tracks", "Storage: Custom", "Original kept", "Stem colours: tracks + items"}
    assert lines("plus_mute_original") == {"New tracks", "Storage: Temp folder", "Mute original", "Stem colours: tracks + items"}
    for name in ("normal_project_unsaved", "plus_project_unsaved"):
        assert lines(name) == {"New tracks", "Storage: Temp folder", "Original kept", "Stem colours: tracks + items"}, name
    for name in ("normal_project_saved", "plus_project_saved"):
        assert lines(name) == {"New tracks", "Storage: Project", "Original kept", "Stem colours: tracks + items"}, name


@pytest.mark.parametrize("ext,expected", [
    ("createNewTracks=<nil>;stemFileDestination=<nil>;device=<nil>;language=<nil>", "simple"),
    ("createNewTracks=1", "advanced"),
    ("uiMode=simple;createNewTracks=1", "simple"),
    ("uiMode=advanced", "advanced"),
])
def test_migration_through_real_settings_module(tmp_path, ext, expected):
    out = _harness(tmp_path, "migration", ext=ext)
    assert out["uiMode"] == expected and out["saved"] == expected and out["reloaded"] == expected


def test_keyboard_shortcuts_are_context_aware(tmp_path):
    out = _harness(tmp_path, "keyboard")
    for name in ("direct_S", "direct_F", "plus_Q"):
        assert out[name]["after"] == out[name]["before"], name
    assert out["kit_Q"]["after"]["model"] == "htdemucs_ft" and out["kit_Q"]["after"]["workflowSource"] == "dks_extract"
    assert "Crash=false" in out["kit_6"]["after"]["stems"]
    assert out["normal_S"]["after"]["model"] == "htdemucs_6s"
    assert "Ride=false" in out["direct_5"]["after"]["stems"] and "Ride=true" in out["direct_5"]["before"]["stems"]
    assert out["normal_fast_5"]["after"]["stems"] == out["normal_fast_5"]["before"]["stems"]
    assert out["normal_6_5"]["after"]["stems"] != out["normal_6_5"]["before"]["stems"]
    # Existing preset/workflow shortcuts are preserved.
    assert out["plus_K"]["after"]["workflowMode"] == "" and "Vocals=false" in out["plus_K"]["after"]["stems"]
    assert out["normal_Z"]["after"]["workflowSource"] == "dks_direct"
    assert out["normal_X"]["after"]["workflowSource"] == "dks_extract"


def test_start_validation_uses_effective_workflow_options(tmp_path):
    out = _harness(tmp_path, "canstart")
    assert out["direct_with_unavailable_normal_model"] is True and out.get("direct_modal") is None
    assert out["normal_with_unavailable_model"] is False
    assert out["normal_custom_without_dir"] is False
    # Plus now stores where the user chose, so it needs a folder for Custom too.
    assert out["plus_custom_without_dir"] is False and out["plus_modal"] == out["normal_custom_modal"]
    assert out["plus_custom_with_dir"] is True and out["plus_custom_with_dir_modal"] == "none"
    assert out["plus_raw_reason"] == "plus_requires_new_tracks"
    assert out["plus_effective_ok"] is True and out["plus_settings_preserved"] is True


def test_dispatch_and_footer_use_effective_settings():
    src = MAIN.read_text(encoding="utf-8")
    assert "DEREVERB_WORKFLOW.plusSettingsContract(\n                MAIN_CONTEXT.effectiveSettings(SETTINGS, workflowModeState))" in src
    assert src.count("MAIN_CONTEXT.effectiveSettings(SETTINGS, plusSpec and workflowModeState or nil).stemFileDestination") == 1
    assert "local footerSettings = MAIN_CONTEXT.effectiveSettings(SETTINGS)" in src
    assert '"Auto (GPU)"' not in src
    assert 'elseif char == 53 and SETTINGS.model == "htdemucs_6s"' not in src
    assert "label = MAIN_CONTEXT.autoDeviceLabel(predictedAutoName)" in src


def test_syntax_and_main_chunk_local_budget():
    luac = shutil.which("luac") or shutil.which("luac5.4")
    if not luac:
        pytest.skip("luac unavailable")
    for path in (MAIN, CONTEXT, ROOT / "scripts/reaper/_internal/STEMwerk_Settings.lua"):
        subprocess.run([luac, "-p", str(path)], check=True)
    # luac -p already enforces the 200 active-locals limit. J1 must not add
    # main-chunk locals: the declared count stays at the 27-patch value (207).
    listing = subprocess.run([luac, "-p", "-l", "-l", str(MAIN)], capture_output=True, text=True, check=True).stdout
    main_locals = re.search(r"^locals \((\d+)\)", listing, re.M)
    assert main_locals and int(main_locals.group(1)) == 207
    src = MAIN.read_text(encoding="utf-8")
    for name in ("renderUiModeToggle", "renderOutputSummary", "mainTrSafe"):
        assert f"\nfunction {name}(" in src
    assert "\nMAIN_CONTEXT = dofile(" in src


def test_i18n_keys_present_and_synced():
    canonical = (ROOT / "i18n/languages.lua").read_bytes()
    assert canonical == (ROOT / "scripts/reaper/i18n/languages.lua").read_bytes()
    text = canonical.decode("utf-8")
    blocks = re.split(r"\n    (?:nl|de) = \{\n", text)
    assert len(blocks) == 3
    for key in ("ui_mode_simple", "ui_mode_advanced", "tooltip_main_ui_mode", "workflow_header", "tooltip_section_workflow",
                "workflow_normal_short_label", "kit_split_stage1_header", "tooltip_kit_split_stage1", "main_direct_kit_model_desc",
                "main_direct_kit_model_note", "main_plus_output_fixed", "plus_model_roformer_hq", "plus_model_dereverb_hq",
                "plus_model_roformer_hq_purpose", "plus_model_dereverb_hq_purpose", "model_detail_architecture",
                "model_detail_author", "model_detail_checkpoint", "model_detail_catalog", "model_detail_backend",
                "summary_source_kept", "summary_takes_added", "summary_change_in_advanced", "tooltip_summary_source",
                "tooltip_summary_header", "tooltip_summary_advanced", "footer_location_new_drum_tracks",
                "summary_colors_both", "summary_colors_items", "summary_colors_tracks", "summary_colors_off"):
        for block in blocks:
            assert re.search(r"^\s+" + key + r" = \"[^\"]+\",$", block, re.M), key


def test_new_module_is_in_every_payload():
    rel = "scripts/reaper/_internal/STEMwerk_Main_Context.lua"
    assert "STEMwerk_Main_Context.lua" in (ROOT / "tools/build_modular_setup_resources.py").read_text()
    assert f"{rel}\t_internal/STEMwerk_Main_Context.lua" in (ROOT / "installer/macos/payload-manifest.txt").read_text()
    assert "_internal\\STEMwerk_Main_Context.lua" in (ROOT / "installer/windows/STEMwerk_Windows_Payload.iss").read_text()
    assert f"required\tcommon\t{rel}" in (ROOT / "tools/production_payload_contract.txt").read_text()


def test_strict_snapshot_index_requires_main_context(tmp_path):
    import importlib.util

    from tools import release_gate
    spec = importlib.util.spec_from_file_location("_j1_builder", ROOT / "tools/build_modular_setup_resources.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    index = tmp_path / "dev-index.xml"
    index.write_text(builder.reapack_snapshot(
        "https://raw.githubusercontent.com/stemwerk/STEMwerk-reaper/0123456789abcdef0123456789abcdef01234567"
    ), encoding="utf-8")
    assert "STEMwerk_Main_Context.lua" in index.read_text(encoding="utf-8")
    sections, fails = release_gate.run_check(release_gate.ROOT, index_path=index)
    assert fails == 0
    by_name = {s.name: s for s in sections}
    for name in ("C. Runtime dependency completeness", "F. Production payload contract completeness"):
        assert by_name[name].status == "PASS"
        assert "deferred to next release index" not in "\n".join(by_name[name].messages)
    index.write_text(index.read_text(encoding="utf-8").replace("STEMwerk_Main_Context.lua", "MISSING_J1.lua"), encoding="utf-8")
    sections, fails = release_gate.run_check(release_gate.ROOT, index_path=index)
    by_name = {s.name: s for s in sections}
    assert fails >= 2
    assert by_name["C. Runtime dependency completeness"].status == "FAIL"
    assert by_name["F. Production payload contract completeness"].status == "FAIL"


def test_simple_mute_respects_shared_source_settings(tmp_path):
    actions = _harness(tmp_path, "source_actions")
    conflict = {"mute": False, "delete": True, "track": True}
    muted = {"mute": True, "delete": False, "track": False}
    assert actions["in_place"] == actions["declined"] == conflict
    assert actions["accepted"] == actions["plus"] == muted
    assert actions["persisted"]
    assert len(actions["prompts"]) == 2


def test_persisted_source_deletion_requires_per_run_approval(tmp_path):
    guard = _harness(tmp_path, "source_confirmation")
    for case, action in (
        ("simple_item_no", "Delete original"),
        ("advanced_track_no", "Delete track"),
        ("kit_selection_no", "Delete selection"),
        ("new_run_no", "Delete original"),
    ):
        assert action in guard[case]["prompt"] and guard[case]["reached"] == 0
    assert "replaces the original item" in guard["persisted_explode_no"]["prompt"]
    assert guard["persisted_explode_no"]["reached"] == 0
    assert guard["in_place"] == guard["same_run_retry"] == {"reached": 1}
    assert "Delete original" in guard["item_yes"]["prompt"] and guard["item_yes"]["reached"] == 1
    assert guard["changed_action"] == {"reached": 0}
    assert "Delete original" in guard["stale_selection"]["prompt"]
    assert guard["stale_selection"]["reached"] == 0


def test_an_unsaved_project_is_explained_in_both_modes(tmp_path):
    out = _harness(tmp_path, "unsaved")
    short = "Not saved yet: Temp"
    assert short in out["unsaved_advanced"]
    assert short not in out["temp_advanced"] and short not in out["saved_advanced"]
    for tip in (out["summary_tip"], out["short_tip"]):
        # Before processing: what will happen, not where finished stems are.
        assert "Save the project first" in tip and "new stems" in tip, tip
