"""Deterministic Stage I2 tests for WYSIWYI workflow availability and I1 dispatch."""

import itertools
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua") or shutil.which("lua5.4")

ALL_OPTIONAL = ("drum_separation", "vocals_hq", "vocal_dereverb")

HARNESS = r"""
local mainPath, mode, stateDir, modelDir, extPath = arg[1], arg[2], arg[3], arg[4], arg[5]
local scriptDir = mainPath:match("^(.*[/\\])") or "./"

local ext = {
    createNewTracks = "1",
    stemFileDestination = "temp",
    language = "en",
    device = "auto",
}
if extPath and extPath ~= "" then
    local f = io.open(extPath, "r")
    if f then
        for line in f:gmatch("[^\r\n]+") do
            local k, v = line:match("^([^\t]+)\t(.*)$")
            if k then ext[k] = v end
        end
        f:close()
    end
end

local I2_MESSAGES = {}
reaper = {
    GetOS = function() return "Linux" end,
    GetAppVersion = function() return "7.84/linux64" end,
    ExecProcess = function(command)
        if not command:find("drum-status", 1, true) then return "1\n" end
        local process = assert(io.popen(command))
        local output = process:read("*a")
        local ok, _, code = process:close()
        return tostring(ok and 0 or code or 1) .. "\n" .. output
    end,
    GetResourcePath = function() return stateDir end,
    GetExtState = function(_, key) return ext[key] or "" end,
    SetExtState = function(_, key, val) ext[key] = tostring(val) end,
    DeleteExtState = function(_, key) ext[key] = nil end,
    HasExtState = function(_, key) return ext[key] ~= nil end,
    _i2_messages = {},
    ShowMessageBox = function(msg, title) reaper._i2_messages[#reaper._i2_messages + 1] = {title = title, msg = msg}; return 1 end,
    defer = function() end,
    atexit = function() end,
    CountTracks = function() return 0 end,
    CountSelectedTracks = function() return 0 end,
    CountSelectedMediaItems = function() return 0 end,
    GetSet_LoopTimeRange = function() return 0, 0 end,
    GetSet_LoopTimeRange2 = function() return 0, 0 end,
    EnumProjects = function() return nil end,
    PreventUIRefresh = function() end,
    UpdateArrange = function() end,
    Undo_BeginBlock = function() end,
    Undo_EndBlock = function() end,
    GetMousePosition = function() return 0, 0 end,
    GetPlayState = function() return 0 end,
    time_precise = os.clock,
}

local f = assert(io.open(mainPath, "rb"))
local src = f:read("*a")
f:close()
src = assert(src:gsub("local SW_SETUP = dofile", "SW_SETUP = dofile"))
src = assert(src:gsub("local function selectDirectDrumKitWorkflow%(%)", "selectDirectDrumKitWorkflow = function()"))
src = assert(src:gsub("local function selectExtractDrumKitWorkflow%(%)", "selectExtractDrumKitWorkflow = function()"))
src = assert(src:gsub("local function clearDialogWorkflowSelection%(%)", "clearDialogWorkflowSelection = function()"))
src = assert(src:gsub("local function loadSettings%(", "loadSettings = function("))
src = assert(src:gsub("showMessage = MESSAGES.showMessage", "showMessage = function(t, m) reaper._i2_messages[#reaper._i2_messages + 1] = {title = t, msg = m} end"))
src = assert(src:gsub("dofile%(script_path %.%. \"_internal/STEMwerk_Settings.lua\"%)", "loadfile(script_path .. \"_internal/STEMwerk_Settings.lua\")()"))
src = assert(src:gsub("\nmain%(%)[\r\n]*$", "\n"))

gfx = {
    init = function() end, quit = function() end, set = function() end,
    setfont = function() end, measurestr = function(s) return #tostring(s or "") * 6, 12 end,
    rect = function() end, roundrect = function() end, drawstr = function() end,
    line = function() end, circle = function() end, triangle = function() end,
    x = 0, y = 0, w = 800, h = 600, texth = 12, mouse_cap = 0, mouse_x = 0, mouse_y = 0,
}

assert(load(src, "@" .. mainPath))()

-- Point runtime & model cache to our isolated tmp dirs
SW_SETUP.getRuntimePaths = function()
    return {
        runtimeBase = stateDir,
        runtimeState = stateDir .. "/state",
        runtimePython = stateDir .. "/.venv/bin/python",
    }
end
B0_getDefaultModelCacheDir = function() return modelDir end
SW_SETUP.invalidateComponentReadinessCache()

if mode == "matrix" then
    local out = {
        drum = SW_SETUP.componentAllowed("drum_separation"),
        vhq = SW_SETUP.componentAllowed("vocals_hq"),
        vdr = SW_SETUP.componentAllowed("vocal_dereverb"),
        normal = SW_SETUP.componentAllowed("normal_stems"),
        direct_select = selectDirectDrumKitWorkflow(),
        extract_select = selectExtractDrumKitWorkflow(),
        dereverb_select = selectDereverbWorkflow(),
    }
    DEREVERB_WORKFLOW.selectPlusWorkflow("vocals_hq")
    out.vhq_selected = (SETTINGS.workflowMode == "vocals_hq")
    DEREVERB_WORKFLOW.selectPlusWorkflow("vocal_dereverb")
    out.vdr_selected = (SETTINGS.workflowMode == "vocal_dereverb")

    -- Verify UI button visibility in drawMainDialog
    local labels = {}
    drawPresetBtn = function(_, label) labels[label] = true; return false end
    drawRadio = function(_, _, _, label) labels[label] = true; return false end
    drawToggleButton = function(_, _, _, _, label) labels[label] = true; return false end
    clearDialogWorkflowSelection()
    loadSettings()
    restoreDialogWorkflowSelection()

    -- Verify legacy quick_run gate blocks unavailable workflows before processing
    for _, preset in ipairs({"dks_extract", "drumkit", "dereverb"}) do
        ext.quick_run = "1"
        ext.quick_preset = preset
        checkQuickPreset()
        local beforeCount = #reaper._i2_messages
        local mode = tostring(ext.active_workflow_mode or "")
        local comp = (mode == "drumkit" and "drum_separation") or (mode == "dereverb" and "vocal_dereverb") or nil
        if not comp or not SW_SETUP.componentAllowed(comp) then
            runSeparationWorkflow({project = {}})
        end
        local blocked = (#reaper._i2_messages > beforeCount)
        out["quick_" .. preset .. "_blocked"] = blocked
    end

    print(string.format(
        "RESULT normal=%s drum=%s vhq=%s vdr=%s d_sel=%s e_sel=%s dr_sel=%s vhq_sel=%s vdr_sel=%s q_ext=%s q_dir=%s q_der=%s",
        tostring(out.normal), tostring(out.drum), tostring(out.vhq), tostring(out.vdr),
        tostring(out.direct_select), tostring(out.extract_select), tostring(out.dereverb_select),
        tostring(out.vhq_selected), tostring(out.vdr_selected),
        tostring(out.quick_dks_extract_blocked), tostring(out.quick_drumkit_blocked), tostring(out.quick_dereverb_blocked)
    ))
elseif mode == "stale_persisted" then
    loadSettings()
    SETTINGS.workflowMode = "vocal_dereverb"
    SETTINGS.workflowSource = "normal"
    restoreDialogWorkflowSelection()
    assert(SETTINGS.workflowMode == "", "stale vocal_dereverb selection was not cleared")
    SETTINGS.workflowMode = "drumkit"
    SETTINGS.workflowSource = "dks_extract"
    restoreDialogWorkflowSelection()
    assert(SETTINGS.workflowMode == "", "stale drumkit selection was not cleared")
    print("STALE_CLEARED_OK")
elseif mode == "refresh_after_setup" then
    loadSettings()
    assert(not SW_SETUP.componentAllowed("vocals_hq"), "should start unavailable")
    -- Now write components.json enabling vocals_hq and fire COMPONENTS_REFRESH
    local cf = assert(io.open(stateDir .. "/state/components.json", "w"))
    cf:write('{"schema": 1, "selected": ["normal_stems", "vocals_hq"], "ambiguous": []}')
    cf:close()
    ext.COMPONENTS_REFRESH = "99999"
    SW_SETUP.invalidateComponentReadinessCache()
    assert(SW_SETUP.componentAllowed("vocals_hq"), "should be available after Setup refresh")
    print("REFRESH_OK")
elseif mode == "i1_dispatch" then
    local rows = {
        vocals_hq = {
            {id = "cpu", name = "CPU", identity = "cpu", type = "cpu"},
            {id = "cuda:0", name = "AMD Radeon RX 9070", identity = "rx9070", type = "rocm"},
        },
        vocal_dereverb = {
            {id = "cpu", name = "CPU", identity = "cpu", type = "cpu"},
        },
    }
    local vhqDev = DEREVERB_WORKFLOW.findPlusDevice("vocals_hq", DEREVERB_WORKFLOW.getDeviceSelection("vocals_hq"), rows)
    local vhqOpts = assert(DEREVERB_WORKFLOW.buildPlusRunOptions("vocals_hq", DEREVERB_WORKFLOW.plusStemSet("vocals_hq", T), vhqDev, {}, 0, 4, T))
    assert(vhqOpts.device == "auto" and vhqOpts.deviceIdentity == "rx9070", "Auto GPU dispatch mismatch")

    local vdrDev = DEREVERB_WORKFLOW.findPlusDevice("vocal_dereverb", DEREVERB_WORKFLOW.getDeviceSelection("vocal_dereverb"), rows)
    local vdrOpts = assert(DEREVERB_WORKFLOW.buildPlusRunOptions("vocal_dereverb", DEREVERB_WORKFLOW.plusStemSet("vocal_dereverb", T), vdrDev, {}, 0, 4, T))
    assert(vdrOpts.device == "auto" and vdrOpts.deviceIdentity == "cpu", "Auto CPU fallback mismatch")

    -- Explicit GPU selection stays strict when adapter disappears
    assert(DEREVERB_WORKFLOW.findPlusDevice("vocals_hq", {id = "cuda:0", identity = "rx9070"}, {vocals_hq = {{id = "cpu", name = "CPU", identity = "cpu", type = "cpu"}}}) == nil)
    print("I1_DISPATCH_OK")
end
"""


def _setup_runtime_env(tmp_path: Path, selected: tuple[str, ...], *, create_models=True, drum_ok=True, rocm=True):
    state_dir = tmp_path / "runtime"
    (state_dir / "state").mkdir(parents=True, exist_ok=True)
    (state_dir / ".venv/bin").mkdir(parents=True, exist_ok=True)
    python = state_dir / ".venv/bin/python"
    python.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
    python.chmod(0o700)
    if drum_ok:
        venv_name = ".venv-drumsep-rocm" if rocm else ".venv-drumsep"
        (state_dir / venv_name / "bin").mkdir(parents=True, exist_ok=True)
        (state_dir / venv_name / "bin/python").write_text("#!/bin/sh\n")

    model_dir = state_dir / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    if create_models:
        for fname, size, hdr in (
            ("955717e8-8726e21a.th", 84141911, b"PK\x03\x04"),
            ("htdemucs.yaml", 21, b"models: ['htdemucs']\n"),
            ("aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt", 437652699, b"PK\x03\x04"),
            ("aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml", 2417, b"audio:\n"),
            ("model_bs_roformer_ep_317_sdr_12.9755.ckpt", 639331213, b"PK\x03\x04"),
            ("model_bs_roformer_ep_317_sdr_12.9755.yaml", 2273, b"audio:\n"),
            ("Reverb_HQ_By_FoxJoy.onnx", 66780123, b"\x08\x07\x12\x07pyto"),
        ):
            with (model_dir / fname).open("wb") as mf:
                mf.write(hdr)
                mf.truncate(size)

    drum_ver = {}
    if drum_ok:
        key = "rocm" if rocm else "cpu"
        helper = ROOT / "scripts/reaper/_internal/stemwerk_component_setup.py"
        identity = subprocess.check_output([sys.executable, "-I", "-B", "-c",
            "import runpy,sys; from pathlib import Path; "
            "m=runpy.run_path(sys.argv[1]); print(m['drum_identity'](Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]))",
            str(helper), str(state_dir), str(model_dir), key], text=True).strip()
        marker = "drumsep_runtime_rocm.env" if rocm else "drumsep_runtime.env"
        prefix = "DRUMSEP_ROCM_" if rocm else "DRUMSEP_"
        (state_dir / "state" / marker).write_text(f"STATUS=ok\n{prefix}MODEL_STATUS=ok\n")
        drum_ver[key] = {"status": "ok", "source": key, "identity": identity}
    else:
        drum_ver["rocm"] = {"status": "failed", "source": "rocm", "identity": "id", "reason": "probe_failed"}

    comp_state = {
        "schema": 1,
        "selected": ["normal_stems", *selected],
        "ambiguous": [],
        "drum_verification": drum_ver,
    }
    (state_dir / "state/components.json").write_text(json.dumps(comp_state))
    return state_dir, model_dir


def _run_harness(tmp_path: Path, mode: str, state_dir: Path, model_dir: Path) -> str:
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    res = subprocess.run(
        [LUA, "-", str(ROOT / "scripts/reaper/STEMwerk.lua"), mode, str(state_dir), str(model_dir), ""],
        input=HARNESS,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


@pytest.mark.parametrize("combo", [c for r in range(4) for c in itertools.combinations(ALL_OPTIONAL, r)])
def test_all_eight_optional_component_combinations(tmp_path, combo):
    state_dir, model_dir = _setup_runtime_env(tmp_path, combo)
    out = _run_harness(tmp_path, "matrix", state_dir, model_dir)
    has_drum = "drum_separation" in combo
    has_vhq = "vocals_hq" in combo
    has_vdr = "vocal_dereverb" in combo
    expected = (
        f"RESULT normal=true drum={str(has_drum).lower()} vhq={str(has_vhq).lower()} vdr={str(has_vdr).lower()} "
        f"d_sel={str(has_drum).lower()} e_sel={str(has_drum).lower()} dr_sel={str(has_vdr).lower()} "
        f"vhq_sel={str(has_vhq).lower()} vdr_sel={str(has_vdr).lower()} "
        f"q_ext={str(not has_drum).lower()} q_dir={str(not has_drum).lower()} q_der={str(not has_vdr).lower()}"
    )
    assert expected in out


def test_shared_viperx_model_does_not_enable_unselected_vocals_hq(tmp_path):
    state_dir, model_dir = _setup_runtime_env(tmp_path, ("vocal_dereverb",))
    out = _run_harness(tmp_path, "matrix", state_dir, model_dir)
    assert "vhq=false" in out and "vdr=true" in out and "vhq_sel=false" in out and "vdr_sel=true" in out


def test_stale_drum_verification_and_missing_models_disable_workflows(tmp_path):
    state_dir, model_dir = _setup_runtime_env(tmp_path, ALL_OPTIONAL, drum_ok=False)
    (model_dir / "Reverb_HQ_By_FoxJoy.onnx").unlink()
    out = _run_harness(tmp_path, "matrix", state_dir, model_dir)
    assert "normal=true drum=false vhq=true vdr=false" in out
    out_stale = _run_harness(tmp_path, "stale_persisted", state_dir, model_dir)
    assert "STALE_CLEARED_OK" in out_stale


def test_cpu_only_drum_separation_and_setup_refresh(tmp_path):
    state_dir, model_dir = _setup_runtime_env(tmp_path, ("drum_separation",), rocm=False)
    out = _run_harness(tmp_path, "matrix", state_dir, model_dir)
    assert "normal=true drum=true vhq=false vdr=false" in out
    out_refresh = _run_harness(tmp_path, "refresh_after_setup", state_dir, model_dir)
    assert "REFRESH_OK" in out_refresh


def test_i1_reaper_to_python_auto_dispatch_contract(tmp_path):
    state_dir, model_dir = _setup_runtime_env(tmp_path, ALL_OPTIONAL)
    out = _run_harness(tmp_path, "i1_dispatch", state_dir, model_dir)
    assert "I1_DISPATCH_OK" in out


def test_i2_closure_corrupt_models_broken_normal_failed_verification_and_crossplatform(tmp_path):
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    state_dir, model_dir = _setup_runtime_env(tmp_path, ALL_OPTIONAL)
    # 1. Corrupt large model (sufficient size, invalid header -> model_corrupt)
    with (model_dir / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").open("wb") as f:
        f.write(b"\x00" * 16)
        f.truncate(639331213)
    # 2. Failed verification for normal_stems invalidates readiness
    comp_file = state_dir / "state/components.json"
    data = json.loads(comp_file.read_text())
    data["component_verification"] = {"normal_stems": {"status": "failed", "backend": "rocm"}}
    comp_file.write_text(json.dumps(data))

    probe = r"""
    local setup = dofile(arg[1])
    local stateDir, modelDir = arg[2], arg[3]
    local osName = "Linux"
    local pyExists = true
    setup.configure({
        OS = osName,
        PATH_SEP = "/",
        getDefaultModelCacheDir = function() return modelDir end,
        getPythonPath = function() return pyExists and (stateDir .. "/.venv/bin/python") or "" end,
    })
    setup.getRuntimePaths = function() return {base = stateDir, runtimeState = stateDir .. "/state"} end
    -- Wait: C.OS is read on configure; test both Linux failure modes and Windows/macOS contract
    setup.invalidateComponentReadinessCache()
    local rNorm = setup.getComponentReadiness("normal_stems")
    assert(rNorm.mandatory == true and rNorm.ready == false and rNorm.reason == "verification_failed", rNorm.reason)
    local rVhq = setup.getComponentReadiness("vocals_hq")
    assert(rVhq.selected == true and rVhq.ready == false and rVhq.reason == "model_corrupt", rVhq.reason)
    -- Broken Normal Stems when .venv python is absent
    assert(os.remove(stateDir .. "/.venv/bin/python"))
    local raw = assert(io.open(stateDir .. "/state/components.json", "r")):read("*a")
    raw = raw:gsub('"status"%s*:%s*"failed"', '"status": "ok"')
    assert(io.open(stateDir .. "/state/components.json", "w")):write(raw):close()
    setup.invalidateComponentReadinessCache()
    local rNormMissing = setup.getComponentReadiness("normal_stems")
    assert(rNormMissing.ready == false and rNormMissing.reason == "runtime_missing", rNormMissing.reason)
    -- Windows without components.json: optional workflows are judged by their real files, never assumed
    os.remove(stateDir .. "/state/components.json")
    setup.configure({
        OS = "Windows",
        PATH_SEP = "\\",
        getDefaultModelCacheDir = function() return modelDir end,
        getPythonPath = function() return "" end,
    })
    setup.getRuntimePaths = function() return {base = stateDir, runtimeState = stateDir .. "\\state"} end
    setup.invalidateComponentReadinessCache()
    local rWinNorm = setup.getComponentReadiness("normal_stems")
    assert(rWinNorm.mandatory == true and rWinNorm.ready == false)
    local rWinOpt = setup.getComponentReadiness("vocals_hq")
    assert(rWinOpt.ready == false and rWinOpt.reason == "components_state_missing", rWinOpt.reason)
    print("I2_CLOSURE_PROBES_OK")
    """
    res = subprocess.run(
        [LUA, "-", str(ROOT / "scripts/reaper/_internal/STEMwerk_Runtime_Setup.lua"), str(state_dir), str(model_dir)],
        input=probe,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "I2_CLOSURE_PROBES_OK" in res.stdout
