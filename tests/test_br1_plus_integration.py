"""Offline disk and REAPER contracts for the qualified Plus workflows."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
VALIDATOR = INTERNAL / "stemwerk_wav_validation.py"
VOCALS = ("vocals", "instrumental")
COMBINED = ("dry_vocal", "vocal_reverb", "instrumental")


def prepare_run(root, mode, *, staged=False):
    root.mkdir()
    child = root / f"{mode}_standin"
    child.mkdir()
    keys = VOCALS if mode == "vocals_hq" else COMBINED
    output = child
    if staged or mode == "vocal_dereverb":
        output = child / "outputs"
        output.mkdir()
    signal = np.full((480, 2), 0.05, dtype=np.float32)
    source = root / "input.wav"
    sf.write(source, signal, 48000, subtype="FLOAT")
    stems = {key: output / f"{key}.wav" for key in keys}
    for path in stems.values():
        sf.write(path, signal[:441], 44100, subtype="FLOAT")
    metadata = child / f"{mode}_source_metadata.json"
    metadata.write_text(json.dumps({
        "schema": 1, "run_id": "run-br1",
        "source": {"path": str(source), "frames": 480, "samplerate": 48000, "channels": 2},
        "engine_output": {"format": "WAV", "subtype": "FLOAT", "frames": 441, "samplerate": 44100, "channels": 2},
    }))
    stdout = root / "stdout.txt"
    stdout.write_text("PROGRESS:100:Complete\n" + json.dumps({k: str(v) for k, v in stems.items()}) + "\n")
    (root / "exit_code.txt").write_text("0\n")
    (root / "done.txt").write_text("DONE\n")
    return child, stems, metadata


def validate(root, mode):
    return subprocess.run(
        [sys.executable, "-B", str(VALIDATOR), "--plus-preimport", mode, str(root),
         str(root / "stdout.txt"), str(root / "exit_code.txt"), str(root / "done.txt"),
         str(root / "input.wav"), "run-br1"],
        capture_output=True, text=True, timeout=30,
    )


@pytest.mark.parametrize("mode", ["vocals_hq", "vocal_dereverb"])
def test_full_contract_accepts_both_modes(tmp_path, mode):
    root = tmp_path / "run"
    _, stems, _ = prepare_run(root, mode)
    result = validate(root, mode)
    assert result.returncode == 0, result.stdout + result.stderr
    payload = "OK:" + "".join(f"{len(str(p).encode())}:{p}" for p in stems.values())
    assert result.stdout == payload


@pytest.mark.parametrize("fault,reason", [
    ("pcm16", "output_subtype_invalid"),
    ("frame", "output_frames_mismatch"),
    ("extra", "unexpected_outputs"),
    ("other", "output_keys_invalid"),
    ("missing", "output_layout"),
    ("cancelled", "exit_nonzero"),
    ("failed", "done_not_success"),
    ("run_id", "metadata_run_id_mismatch"),
])
def test_combined_rejects_invalid_results_even_if_bad_stem_would_not_be_imported(tmp_path, fault, reason):
    root = tmp_path / "run"
    _, stems, metadata = prepare_run(root, "vocal_dereverb")
    bad = stems["instrumental"]
    if fault in {"pcm16", "frame"}:
        sf.write(bad, np.zeros((440 if fault == "frame" else 441, 2)), 44100,
                 subtype="PCM_16" if fault == "pcm16" else "FLOAT")
    elif fault == "extra":
        shutil.copyfile(bad, bad.with_name("extra.wav"))
    elif fault == "other":
        stdout = root / "stdout.txt"
        stdout.write_text(stdout.read_text().replace('"instrumental"', '"other"'))
    elif fault == "missing":
        bad.unlink()
    elif fault == "cancelled":
        (root / "exit_code.txt").write_text("130\n")
    elif fault == "failed":
        (root / "done.txt").write_text("ERROR\n")
    elif fault == "run_id":
        metadata.write_text(metadata.read_text().replace("run-br1", "stale"))
    result = validate(root, "vocal_dereverb")
    assert result.returncode == 2
    assert reason in result.stdout


@pytest.mark.parametrize("interpreter", ["lua", "luajit"])
@pytest.mark.parametrize("mode,scenario,staged", [
    ("vocals_hq", "success", False),
    ("vocals_hq", "success", True),
    ("vocal_dereverb", "success", True),
    ("vocal_dereverb", "reject", True),
    ("vocal_dereverb", "rollback", True),
    ("vocals_hq", "selfcheck", True),
    ("vocal_dereverb", "selfcheck", True),
])
def test_reaper_completion_chain_with_real_wavs(tmp_path, interpreter, mode, scenario, staged):
    exe = shutil.which(interpreter)
    if not exe:
        pytest.skip("Lua interpreter unavailable")
    root = tmp_path / "run"
    prepare_run(root, mode, staged=staged)
    if scenario in {"reject", "selfcheck"}:
        (root / "done.txt").write_text("ERROR\n")
    if scenario == "selfcheck":
        # Past the part of the log the generic failure message shows.
        (root / "worker.log").write_text(
            "progress\n" * 2000 + "STEMWERK_ERROR_CLASS=local_roformer_directml_selfcheck_failed\n")
    driver = ROOT / "tests/lua/test_dereverb_production_chain.lua"
    result = subprocess.run([exe, str(driver), str(root), sys.executable, scenario, mode],
                            cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS Plus bypassed the generic importer and preserved the source" in result.stdout


@pytest.fixture
def worker(monkeypatch):
    import importlib.util

    script = ROOT / "scripts/reaper/audio_separator_process.py"
    spec = importlib.util.spec_from_file_location("br1_worker", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_plus_package_version", lambda name: "0.23.0")
    return module


@pytest.mark.parametrize("mode,device,bad", [
    ("vocals_hq", "cpu", None),
    ("vocals_hq", "auto", None),
    ("vocal_dereverb", "cpu", None),
    ("vocal_dereverb", "auto", None),
    ("vocal_dereverb", "cpu", "missing_yaml"),
    ("vocal_dereverb", "cpu", "damaged_ckpt"),
    ("vocal_dereverb", "cpu", "missing_foxjoy"),
    ("vocal_dereverb", "cpu", "symlink"),
])
def test_preflight_verifies_exact_assets_using_the_local_provisioner(
    worker, monkeypatch, tmp_path, capsys, mode, device, bad,
):
    from hashlib import sha256
    import socket
    from types import SimpleNamespace

    def forbidden(*args, **kwargs):
        pytest.fail("Preflight attempted a model load or a network connection")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(worker.urllib.request, "urlopen", forbidden)
    catalog = {}
    for model_id, names in {"vocals_hq": ("viper.ckpt", "viper.yaml"), "dereverb": ("foxjoy.onnx",)}.items():
        pins = []
        for name in names:
            data = b"pinned stand-in"
            (tmp_path / name).write_bytes(data)
            pins.append({"file": name, "size": len(data), "sha256": sha256(data).hexdigest()})
        catalog[model_id] = {"assets": pins}

    if bad == "missing_yaml":
        (tmp_path / "viper.yaml").unlink()
    elif bad == "damaged_ckpt":
        (tmp_path / "viper.ckpt").write_bytes(b"wrong contents!")
    elif bad == "missing_foxjoy":
        (tmp_path / "foxjoy.onnx").unlink()
    elif bad == "symlink":
        (tmp_path / "foxjoy.onnx").rename(tmp_path / "real.onnx")
        (tmp_path / "foxjoy.onnx").symlink_to(tmp_path / "real.onnx")

    monkeypatch.setattr(worker, "_load_plus_model_catalog", lambda: SimpleNamespace(get_model=catalog.get))
    monkeypatch.setattr(worker, "_run_vocals_hq_route", forbidden)
    monkeypatch.setattr(worker, "_run_vocal_dereverb_route", forbidden)
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(tmp_path))
    expected_adapter = worker._select_plus_auto_record(mode, "")[3] if device == "auto" else "cpu"
    args = SimpleNamespace(plus_preflight=mode, device=device, skip_devices="", expected_workflow_adapter=expected_adapter)
    code = worker._run_plus_preflight(args)
    output = capsys.readouterr().out
    if bad is None:
        assert code == 0 and output.strip() == "STEMWERK_PLUS_READY"
    else:
        assert code == 2 and output.startswith("MODEL:")
        assert "STEMWERK_PLUS_READY" not in output


def test_capability_roster_separates_visible_gpus_from_route_qualification(worker, monkeypatch):
    from types import SimpleNamespace

    worker._prefer_vendored_stemwerk_core()
    from stemwerk_core import devices

    torch = SimpleNamespace(__version__="2.10.0+rocm7.0", version=SimpleNamespace(hip="7.0.51831"))
    rx = SimpleNamespace(name="AMD Radeon RX 9070", gcnArchName="gfx1201", total_memory=16 << 30, uuid="rx")
    igpu = SimpleNamespace(name="AMD Radeon 780M Graphics", gcnArchName="gfx1103", total_memory=8 << 30, uuid="igpu")
    monkeypatch.setattr(worker, "_require_core", lambda: None)
    monkeypatch.setattr(worker, "core_devices", devices)
    monkeypatch.setattr(devices, "has_rocm_gfx_override", lambda: False)
    monkeypatch.setattr(devices, "discover_hip_devices", lambda: (torch, [igpu, rx], ["gfx1201"]))

    rows = list(worker._plus_device_records())
    gpu = [r for r in rows if r[3] != "cpu"]
    identity = worker._plus_adapter_identity(rx)
    assert gpu == [(mode, "cuda:1", rx.name, "rocm", identity) for mode in ("vocals_hq", "vocal_dereverb")]
    monkeypatch.setattr(devices, "discover_hip_devices", lambda: (torch, [rx], ["gfx1201"]))
    masked = [r for r in worker._plus_device_records() if r[3] != "cpu"]
    assert masked == [(mode, "cuda:0", rx.name, "rocm", identity) for mode in ("vocals_hq", "vocal_dereverb")]
    torch.version.hip = "7.9"
    assert all(row[3] == "cpu" for row in worker._plus_device_records())


@pytest.mark.parametrize("lua", [shutil.which("lua"), shutil.which("luajit")])
@pytest.mark.parametrize("mode,device,identity", [
    ("vocals_hq", "cpu", "cpu"),
    ("vocals_hq", "cuda:1", "a" * 64),
    ("vocal_dereverb", "cuda:1", "a" * 64),
])
@pytest.mark.parametrize("platform", ["Linux", "Windows"])
def test_existing_launcher_keeps_workflow_and_device_snapshot(
    tmp_path, lua, mode, device, identity, monkeypatch, platform,
):
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    from tests.test_s1b1_main_workflow_shell_safety import run, lua_string

    pwsh = shutil.which("pwsh")
    if platform == "Windows" and not pwsh:
        pytest.skip("PowerShell interpreter unavailable")
    cache = str(tmp_path / "model cache O'Connor")
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", cache)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-reaper-cuda-mask")
    monkeypatch.setenv("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    monkeypatch.setenv("ROCR_VISIBLE_DEVICES", "GPU-reaper-mask")
    extra = f"""
local original = WORKFLOW.startSeparationProcess
WORKFLOW.startSeparationProcess = function(i, o, model)
    return original(i, o, model, {{workflowMode={lua_string(mode)}, workflowSource="normal",
        device={lua_string(device)}, deviceIdentity={lua_string(identity)}}})
end
function normalizeRequestedDeviceForRuntime() error("Plus must preserve the selected runtime ordinal") end
function resolveGfx1031RocmOverrideEnv() error("generic GFX override is not part of Plus") end
"""
    if platform == "Windows":
        monkeypatch.delenv("ROCR_VISIBLE_DEVICES")
        extra += """
getTrustedWindowsRuntimeState = function() return {} end
applyTrustedWindowsRuntimeState = function() end
WORKFLOW.configure({writeWindowsProcessLauncher=SYS.writeWindowsProcessLauncher})
reaper = {ExecProcess=function(cmd)
    assert(cmd:find("run_hidden.vbs", 1, true))
    return "0"
end}
"""
    _, records, _, out = run(
        tmp_path, lua, "single-bg", platform, "Plus O'Connor & CUDA",
        extra=extra, wait_done=platform == "Linux",
    )
    if platform == "Windows":
        # Execute the production PowerShell script with a recording worker.
        env = dict(os.environ, S1B1_RECORD=str(tmp_path / "argv.jsonl"), S1B1_MODE="worker")
        result = subprocess.run([pwsh, "-NoProfile", "-File", str(out / "run_hidden.ps1")],
                                env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
        records = [json.loads(line) for line in (tmp_path / "argv.jsonl").read_text().splitlines()]
    (record,) = records
    argv = record["argv"]
    assert argv[argv.index("--workflow-mode") + 1] == mode
    assert argv[argv.index("--device") + 1] == device
    assert argv[argv.index("--expected-workflow-adapter") + 1] == identity
    assert argv[argv.index("--workflow-source") + 1] == "normal"
    assert record["env"]["STEMWERK_PROCESSING_MAY_DOWNLOAD"] == "no"
    assert record["env"]["AUDIO_SEPARATOR_MODEL_DIR"] == cache
    assert record["env"]["CUDA_VISIBLE_DEVICES"] == "GPU-reaper-cuda-mask"
    assert record["env"]["CUDA_DEVICE_ORDER"] == "PCI_BUS_ID"
    assert record["env"].get("ROCR_VISIBLE_DEVICES") == ("GPU-reaper-mask" if platform == "Linux" else None)
    assert (out / "exit_code.txt").read_text().strip() == "0"
    assert (out / "done.txt").read_text().strip() == "DONE"


def test_canonical_plus_translation_keys_are_present_in_every_language():
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    script = r'''
local langs = dofile(arg[1])
for _, lang in ipairs({ "en", "nl", "de" }) do
    local keys = 0
    for key in pairs(langs.en) do
        if key:match("^plus_") or key:match("^workflow_vocal") or key:match("^tooltip_preset_vocal") then
            assert(type(langs[lang][key]) == "string" and langs[lang][key] ~= "")
            keys = keys + 1
        end
    end
    assert(keys >= 21)
end
'''
    subprocess.run([lua, "-", str(ROOT / "scripts/reaper/i18n/languages.lua")],
                   input=script, text=True, check=True, timeout=10)


@pytest.mark.parametrize("mode", ["vocals_hq", "vocal_dereverb"])
def test_explicit_gpu_requires_the_selected_physical_identity(worker, monkeypatch, mode):
    from types import SimpleNamespace

    worker._prefer_vendored_stemwerk_core()
    from stemwerk_core import devices

    props = SimpleNamespace(name="AMD Radeon RX 9070", gcnArchName="gfx1201", total_memory=16 << 30, uuid="rx")
    torch = SimpleNamespace(__version__="2.10.0+rocm7.0", version=SimpleNamespace(hip="7.0.51831"))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr(devices, "bind_rocm_device", lambda selector: (selector, [None, props]))
    identity = worker._plus_adapter_identity(props)
    assert worker._resolve_plus_device("cuda:1", "", mode, identity, report=False) == ("cuda:1", "rocm")
    with pytest.raises(ValueError, match="visible adapter changed"):
        worker._resolve_plus_device("cuda:1", "", mode, "stale", report=False)


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_platforms_without_plus_evidence_advertise_no_plus_devices(worker, monkeypatch, platform):
    from types import SimpleNamespace

    monkeypatch.setattr(worker, "sys", SimpleNamespace(platform=platform))
    assert list(worker._plus_device_records()) == []


def test_progress_labels_and_stale_adapter_selection(tmp_path):
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    source = tmp_path / "stdout.txt"
    script = r'''
DEREVERB_WORKFLOW = dofile(arg[1])
dofile(arg[2])
function debugLog() end
local rows = {
    vocals_hq = {
        {id="cpu", name="CPU", identity="cpu", type="cpu"},
        {id="cuda:1", name="AMD Radeon RX 9070", identity="right", type="rocm"},
    },
    vocal_dereverb = {
        {id="cpu", name="CPU", identity="cpu", type="cpu"},
        {id="cuda:1", name="AMD Radeon RX 9070", identity="right", type="rocm"},
    },
}
assert(DEREVERB_WORKFLOW.findPlusDevice("vocal_dereverb", {id="auto"}, rows).identity == "right")
assert(DEREVERB_WORKFLOW.findPlusDevice("vocal_dereverb", {id="auto"}, rows).targetId == "cuda:1")
assert(DEREVERB_WORKFLOW.findPlusDevice("vocal_dereverb", {id="auto", identity="cpu"}, rows).identity == "right")
assert(DEREVERB_WORKFLOW.findPlusDevice("vocal_dereverb", {id="auto"}, {vocal_dereverb={{id="cpu", name="CPU", identity="cpu", type="cpu"}}}).identity == "cpu")
assert(DEREVERB_WORKFLOW.findPlusDevice("vocal_dereverb", {id="cuda:1", identity="wrong"}, rows) == nil)
assert(DEREVERB_WORKFLOW.findPlusDevice("vocal_dereverb", {id="cuda:0", identity="right"}, rows).id == "cuda:1")
assert(DEREVERB_WORKFLOW.findPlusDevice("vocals_hq", {id="cuda:0", identity="right"}, rows).id == "cuda:1")
local state = {stdoutFile=arg[3], percent=0, plusRun={workflowMode="vocal_dereverb"}}
WORKFLOW.configure({progressState=state, T=function(key) return key end})
local function progress(n)
    local f = assert(io.open(arg[3], "w"))
    f:write("PROGRESS:" .. n .. ":backend detail\n")
    f:close()
    WORKFLOW.updateProgressFromFile()
end
progress(15)
assert(state.percent == 15 and state.stage == "plus_progress_stage1")
progress(65)
assert(state.percent == 65 and state.stage == "plus_progress_stage2")
progress(30)
assert(state.percent == 65 and state.stage == "plus_progress_stage2" and state.rawPercent == 30)
'''
    subprocess.run([lua, "-", str(INTERNAL / "STEMwerk_Dereverb_Workflow.lua"),
                    str(INTERNAL / "STEMwerk_Workflow.lua"), str(source)],
                   input=script, text=True, check=True, timeout=10)


@pytest.mark.parametrize("result", [1, -1])
def test_strict_reaper_input_render_preserves_float_and_checks_frame_coverage(tmp_path, result):
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    main = (ROOT / "scripts/reaper/STEMwerk.lua").read_text()
    start = main.index("local function renderTakeAccessorToWav")
    end = main.index("-- Render selected item", start)
    mock = r'''
local function debugLog() end
reaper = {
    CreateTakeAudioAccessor=function() return {} end,
    DestroyAudioAccessor=function() end,
    ValidatePtr=function() return true end,
    GetAudioAccessorStartTime=function() return 10 end,
    GetAudioAccessorEndTime=function() return 10.1 end,
    new_array=function() return {} end,
    GetAudioAccessorSamples=function(_, rate, channels, start, frames, buf)
        assert(rate == 44100 and channels == 2 and start == 10 and frames == 4410)
        for i=1,frames*2,2 do buf[i] = 1.25; buf[i+1] = -1.25 end
        return tonumber(arg[2])
    end,
}
'''
    assertion = r'''
local ok, detail = renderTakeAccessorToWav({}, 10, 10.1, arg[1], true)
if arg[2] == "1" then assert(ok, detail) else assert(not ok and detail:find("incomplete item render")) end
'''
    output = tmp_path / "render.wav"
    subprocess.run([lua, "-", str(output), str(result)], input=mock + main[start:end] + assertion,
                   text=True, check=True, timeout=10)
    if result == 1:
        data, rate = sf.read(output, dtype="float32")
        assert (sf.info(output).subtype, rate, data.shape) == ("FLOAT", 44100, (4410, 2))
        np.testing.assert_array_equal(data[0], [1.25, -1.25])
    else:
        assert not output.exists()
