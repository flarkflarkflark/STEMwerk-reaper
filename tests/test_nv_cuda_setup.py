"""NV-01: clean/legacy CUDA setup, strict identity and offline lifecycle tests."""
import ast
import copy
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wheels

GPU = {"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "compute_capability": "8.6"}
AMD = {"device": "0x7550", "arch": "gfx1201", "simd_count": 112}
BOOT = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh"


def shell_function(name):
    text = BOOT.read_text()
    start = text.index(name + "() {")
    return text[start:text.index("\n}\n", start) + 3]


def test_profile_matches_unchanged_qualified_adapter_and_torch_guard():
    tree = ast.parse((ROOT / "scripts/reaper/audio_separator_process.py").read_text())
    node = next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "_PLUS_RTX_3060_LAPTOP" for t in n.targets))
    assert setup.CUDA_PROFILE["qualified_adapters"] == [list(ast.literal_eval(node.value))]
    devices = (ROOT / "scripts/reaper/vendor/stemwerk-core/src/stemwerk_core/devices.py").read_text()
    assert f'torch.__version__ != "{setup.CUDA_PROFILE["torch"]}"' in devices
    assert f'torch.version.cuda != "{setup.CUDA_PROFILE["cuda"]}"' in devices


@pytest.mark.parametrize("hardware,expected", [([], "cpu"), ([GPU], "cuda"), ([AMD], "rocm"),
    ([AMD, GPU], "rocm"), ([{**GPU, "name": "NVIDIA GeForce RTX 3060"}], "cpu"),
    ([{**GPU, "compute_capability": "8.9"}], "cpu")])
def test_recommendation_preserves_amd_and_exact_nvidia_scope(hardware, expected):
    assert setup.recommended_backend_for_host("Linux", hardware) == expected
    assert setup.resolve_backend("auto", "Linux", hardware) == expected
    assert ("cuda" in setup.supported_backends_for_host("Linux", hardware)) == (expected == "cuda")
    assert setup.supported_backends_for_host("Windows", hardware) == ["cpu"]


def test_clean_hardware_detection_and_wsl_do_not_need_a_runtime(monkeypatch):
    monkeypatch.setattr(setup.platform, "system", lambda: "Linux")
    monkeypatch.setattr(setup.platform, "release", lambda: "arch")
    calls = []
    def run(args, **kw):
        calls.append(args)
        return SimpleNamespace(stdout="NVIDIA GeForce RTX 3060 Laptop GPU, 8.6\n")
    monkeypatch.setattr(setup.subprocess, "run", run)
    assert setup.is_cuda_qualified_adapter(setup.detected_cuda()[0])
    assert "--query-gpu=name,compute_cap" in calls[0]
    monkeypatch.setattr(setup.platform, "release", lambda: "microsoft-standard-WSL2")
    assert setup.detected_cuda() == []
    assert len(calls) == 1


@pytest.mark.parametrize("defect", [None, "torch", "torchaudio", "torchvision", "audio-separator",
    "numpy", "onnx", "onnxruntime", "onnx2torch", "beartype", "cuda", "hip", "hardware", "missing_gpu", "wsl"])
def test_runtime_recognition_is_strict_and_cpu_survives_mask(monkeypatch, defect):
    versions = dict(setup.CUDA_PROFILE)
    if defect in versions and defect != "cuda": versions[defect] = "0.0"
    torch = ModuleType("torch")
    torch.__version__ = versions["torch"]
    torch.version = SimpleNamespace(cuda="13.0" if defect == "cuda" else "12.8", hip="7.0" if defect == "hip" else None)
    torch.cuda = SimpleNamespace(is_available=lambda: defect != "missing_gpu", device_count=lambda: 0 if defect == "missing_gpu" else 1,
        get_device_name=lambda _: "Other GPU" if defect == "hardware" else GPU["name"],
        get_device_capability=lambda _: (8, 6))
    torch.cuda.init = lambda: None
    torch.cuda.get_arch_list = lambda: ['sm_86']
    torch.cuda.get_device_properties = lambda _: SimpleNamespace(
        name=torch.cuda.get_device_name(0), major=8, minor=6,
        uuid='GPU-12345678-1234-1234-1234-123456789abc', total_memory=6 * 1024**3)
    monkeypatch.setitem(sys.modules, "torch", torch)
    records = [] if defect == "missing_gpu" else [{**GPU, "name": "Other GPU"} if defect == "hardware" else GPU]
    core = ModuleType("stemwerk_core")
    core.devices = SimpleNamespace(discover_cuda_devices=lambda: records)
    monkeypatch.setitem(sys.modules, "stemwerk_core", core)
    dist_versions = {
        "torch": versions["torch"].split("+", 1)[0] if "+" not in versions["torch"] else versions["torch"],
        "torchaudio": versions["torchaudio"],
        "torchvision": versions["torchvision"],
        "audio-separator": versions["audio-separator"],
        "stemwerk-core": "0.1.1",
        "numpy": versions["numpy"],
        "onnx": versions["onnx"],
        "onnxruntime": versions["onnxruntime"],
        "onnx2torch": versions["onnx2torch"],
        "numba": versions["numba"],
        "llvmlite": versions["llvmlite"],
        "librosa": versions["librosa"],
        "scipy": versions["scipy"],
        "soundfile": versions["soundfile"],
        "ml-collections": versions["ml-collections"],
        "beartype": "0.18.5",
        "diffq": "0.2.4",
        "einops": "0.8.2",
        "julius": "0.2.7",
        "pydub": "0.25.1",
        "PyYAML": "6.0.3",
        "requests": "2.32.3",
        "resampy": "0.4.3",
        "rotary-embedding-torch": "0.6.5",
        "samplerate": "0.1.0",
        "six": "1.17.0",
        "tqdm": "4.67.3",
    }
    if defect == "beartype":
        dist_versions.pop("beartype")
    dist_requires = {
        "audio-separator": ["beartype (<0.19.0,>=0.18.5)", "numpy (<2.0.0,>=1.23.5)", "onnxruntime (>=1.17.0)"],
        "stemwerk-core": ["soundfile"],
    }
    fake_dists = [
        SimpleNamespace(metadata={"Name": pkg}, version=ver, requires=dist_requires.get(pkg, []))
        for pkg, ver in dist_versions.items()
    ]
    monkeypatch.setattr(importlib.metadata, "distributions", lambda: fake_dists)
    monkeypatch.setattr(importlib.metadata, "version", lambda name: versions[name])
    monkeypatch.setattr(importlib, "import_module", lambda name: SimpleNamespace(__version__=versions.get(name)))
    monkeypatch.setattr(setup.platform, "system", lambda: "Linux")
    monkeypatch.setattr(setup.platform, "release", lambda: "microsoft" if defect == "wsl" else "arch")
    core_healthy = defect in {None, "onnx", "onnx2torch", "beartype"}
    assert setup.cuda_runtime_available() == core_healthy
    assert setup.cuda_runtime_available(require_device=False) == (core_healthy or defect in {"missing_gpu", "hardware"})


def test_clean_and_existing_readiness_and_failed_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    plan = setup.make_plan(["normal_stems", "vocals_hq", "vocal_dereverb"], tmp_path, "Linux", "x86_64")
    r = setup.readiness(plan, {}, tmp_path, [GPU], cache=tmp_path)
    assert all(v["cuda"] == "not_installed" for v in r.values())
    py = tmp_path / ".venv/bin/python"; py.parent.mkdir(parents=True); py.touch()
    probes = {name: {"cpu": True, "cuda": True} for name in ("main", "viperx", "foxjoy")}
    r = setup.readiness(plan, probes, tmp_path, [GPU], cache=tmp_path)
    assert all(v["cuda"] == "ready" and v["cpu"] == "ready" for v in r.values())
    state = {"component_verification": {"vocals_hq": {"status": "failed", "backend": "cuda"}}}
    r = setup.readiness(plan, probes, tmp_path, [GPU], cache=tmp_path, state=state)
    assert r["vocals_hq"]["cuda"] == "backend_unverified"
    assert r["normal_stems"]["cuda"] == "ready"
    assert setup._initial_preferred_backend({}, probes, tmp_path, ["auto", "cpu", "cuda"]) == "cuda"
    assert setup._initial_preferred_backend({"backend_mode": "cpu"}, probes, tmp_path, ["auto", "cpu", "cuda"]) == "cpu"


def test_incremental_clean_provisioning_preserves_shared_resources_and_receipts(tmp_path, monkeypatch):
    # Tiny deterministic assets; no actual bootstrap, package installer or model loader.
    base, cache = tmp_path / "base", tmp_path / "models"
    cache.mkdir()
    probes = {}
    bootstraps = []
    transfers = []
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [GPU])
    monkeypatch.setattr(setup, "asset_status", lambda p, a: "ok" if p.is_file() else "missing")
    monkeypatch.setattr(setup, "runtime_probes", lambda *_: copy.deepcopy(probes))
    def bootstrap(base, cache, mode, backend, **kw):
        bootstraps.append((mode, backend))
        if mode == "component-main":
            py = base / ".venv/bin/python"; py.parent.mkdir(parents=True); py.touch()
            probes.update({name: {"cpu": True, "cuda": True} for name in ("main", "viperx", "foxjoy")})
        elif mode == "drumsep-cuda-runtime":
            assert backend == "cuda"
            py = setup.drum_python(base, "cuda"); py.parent.mkdir(parents=True); py.touch()
            setup.drum_marker_path(base, "cuda").write_text(f"STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\nDRUMSEP_PYTHON={py}\n")
            probes["drum_sources"] = {"cuda": {"cpu": True, "cuda": True}}
        elif mode == "drumsep-verify-only":
            assert backend in {"cpu", "cuda"} and kw["drum_source"] == "cuda"
            return "ok"
        else: pytest.fail("Unexpected provisioning path: " + mode)
    monkeypatch.setattr(setup, "bootstrap", bootstrap)
    def models(plan, cache, cid, source, emit, owned, approved):
        for name, a in plan["assets"].items():
            if cid in a["owners"] and not (cache / name).exists():
                assert name in approved
                transfers.append(name); (cache / name).write_bytes(b"fixture"); owned.add(name)
    monkeypatch.setattr(setup, "verify_models", models)
    selected = []
    for cid in ("normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb"):
        selected.append(cid)
        plan = setup.make_plan(selected, cache, "Linux", "x86_64")
        assert setup.apply_selection(base, cache, plan, "Linux", "x86_64", "auto", None, lambda _: None) == {}
        state = setup.load_state(base, cache, "Linux", "x86_64")
        expected = "cuda"
        assert state["component_verification"][cid] == {**state["component_verification"][cid], "status": "ok", "backend": expected}
    assert [call for call in bootstraps if call[0] != "drumsep-verify-only"] == [("component-main", "cuda"), ("drumsep-cuda-runtime", "cuda")]
    assert len(transfers) == len(set(transfers)) == 14
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert state["backend"] == "cuda"
    assert setup.verified_drum_source(base, cache, state, "cpu") == ("cuda", None)
    missing = copy.deepcopy(state); missing.pop("drum_verification")
    assert setup.verified_drum_source(base, cache, missing, "cpu")[1] == "receipt_missing"
    invalid = copy.deepcopy(state); invalid["drum_verification"]["cpu"]["identity"] = "0" * 64
    assert setup.verified_drum_source(base, cache, invalid, "cpu")[1] == "runtime_changed"
    ready = setup.readiness(plan, probes, base, [GPU], cache=cache, state=state)
    assert ready["drum_separation"]["cuda"] == "ready"
    assert ready["drum_separation"]["cpu"] == "ready"
    assert setup.verified_drum_source(base, cache, state, "cuda") == ("cuda", None)
    estimate = setup.compute_storage_estimate(base, setup.make_plan(selected, cache, "Linux", "x86_64"), ready,
        {"cached_bytes": 0, "torch_cached_bytes": 0}, "cuda")
    assert estimate["runtime_needed"] is False and estimate["model_storage_delta_bytes"] == 0


def test_cuda_drum_verification_only_and_unknown_runtime_estimate():
    plan = {"components": ["normal_stems", "drum_separation"], "model_bytes": 0, "download_bytes": 0,
            "local_bytes": 0, "model_space_peak_bytes": 0, "free_model_bytes": 100}
    state = {"selected": plan["components"]}
    ready = {"normal_stems": {"cuda": "ready"}, "drum_separation": {"cpu": "ready", "cuda": "backend_unverified"}}
    assert setup.can_verify_drum_only(plan, state, ready, "cuda")
    est = setup.compute_storage_estimate(Path("/unused"), plan, ready, {"cached_bytes": 0, "torch_cached_bytes": 0}, "cuda")
    assert est["runtime_needed"] and est["runtime_download_bytes"] is None


def test_bootstrap_exact_profile_and_index_without_running_installer(tmp_path):
    log = tmp_path / "calls"
    script = f'''set -eu
SCRIPT_DIR={str(ROOT / 'scripts/reaper')!r}
PYTHON={sys.executable!r}
COMPONENT_BACKEND=cuda
LOG_FILE=/dev/null
{shell_function('configure_component_cuda_profile')}
{shell_function('install_linux_torch_stack')}
log_step() {{ :; }}
bundled_main_has_required_torch_stack() {{ return 1; }}
pip_install_with_scope() {{ printf '%s\\n' "$*" >> {str(log)!r}; }}
enforce_runtime_python_pins() {{ :; }}
verify_current_torch_stack() {{ [ "$3" = "after_install" ]; }}
VENV_PY=/bin/true
configure_component_cuda_profile
install_linux_torch_stack cuda
printf '%s|%s|%s' "$TORCH_RUNTIME_POLICY" "$ACTIVE_TORCH_VERSION" "$SELECTED_TORCH_INDEX"
'''
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert p.stdout == "linux-nvidia-cu128|2.10.0+cu128|https://download.pytorch.org/whl/cu128"
    args = log.read_text()
    for spec in ("torch==2.10.0+cu128", "torchaudio==2.10.0+cu128", "torchvision==0.25.0+cu128"):
        assert spec in args
    assert "--index-url https://download.pytorch.org/whl/cu128" in args


def test_lua_mixed_backend_readiness_remains_explicit():
    p = subprocess.run(["lua", "-", str(INTERNAL / "STEMwerk_Setup_Model.lua")], input='''
local model = dofile(arg[1])
local view = {state={selected={"drum_separation"}},readiness={drum_separation={cpu="ready",cuda="unsupported",backend_map={cuda="cpu"}}}}
assert(model.componentBackend(view,"drum_separation","cuda") == "cpu")
assert(model.componentVerdict(view,"drum_separation",true,"cuda").class == "ready")
assert(model.backendClass(view.readiness.drum_separation,"cuda") == "unsupported")
''', capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def test_cu128_cache_accounting_is_separate_from_cpu_and_untrusted_files(tmp_path):
    from tests.test_stage_i3_modular_provisioning import _build_wheel
    bucket = wheels.bucket_dir(tmp_path, "cp312", "linux_x86_64", "cu128")
    whl = _build_wheel(bucket, "torch", "2.10.0+cu128")
    # Unmanifested cache bytes must not be presented as verified reuse.
    assert wheels.inspect_wheelcache_summary(tmp_path, "Linux", "x86_64", "cuda", {})["cached_bytes"] == 0


def test_verified_cu128_cache_reuse_never_crosses_index_or_abi(tmp_path):
    from tests.test_stage_i3_modular_provisioning import _build_wheel
    stage = tmp_path / "stage"
    whl = _build_wheel(stage, "torch", "2.10.0+cu128")
    compressed_size = whl.stat().st_size
    bucket = wheels.bucket_dir(tmp_path, "cp312", "linux_x86_64", "cu128")
    bucket.mkdir(parents=True)
    wheels.promote_downloaded_wheels(stage, bucket, "cp312", "linux_x86_64", "cu128")
    report = wheels.inspect_wheelcache_summary(tmp_path, "Linux", "x86_64", "cuda", {})
    assert report["torch_cached_bytes"] == compressed_size
    assert wheels.inspect_wheelcache_summary(tmp_path, "Linux", "x86_64", "cpu", {})["cached_bytes"] == 0
    assert wheels.inspect_wheelcache_summary(tmp_path, "Linux", "x86_64", "cuda", {}, py_abi="cp311")["cached_bytes"] == 0


@pytest.mark.parametrize("language", ["en", "nl", "de"])
@pytest.mark.parametrize("scenario", ["apply_cuda", "apply_cuda_partial"])
def test_native_setup_harness_reconciles_cuda_main_and_cpu_drum(language, scenario):
    p = subprocess.run(["lua", str(ROOT / "tests/support/run_modular_setup_headless.lua"),
                        str(ROOT), language, "classic", "dark", "", scenario],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr


@pytest.mark.parametrize("torch_version,cuda_version,hip,expected", [
    ("2.10.0+cu128", "12.8", None, 0),
    ("2.10.0+cu126", "12.6", None, 1),
    ("2.10.0", None, None, 1),
    ("2.10.0+cu128", "13.0", None, 1),
    ("2.10.0+cu128", "12.8", "7.0", 1),
])
def test_shell_verifier_checks_cuda_suffix_and_flavour(tmp_path, torch_version, cuda_version, hip, expected):
    for name, version in (("torch", torch_version), ("torchaudio", "2.10.0+cu128"), ("torchvision", "0.25.0+cu128")):
        extra = f"\nfrom types import SimpleNamespace\nversion=SimpleNamespace(cuda={cuda_version!r},hip={hip!r})" if name == "torch" else ""
        (tmp_path / (name + ".py")).write_text(f"__version__={version!r}" + extra)
    code = f'''set -u
COMPONENT_BACKEND=cuda
ACTIVE_TORCH_VERSION=2.10.0+cu128
ACTIVE_TORCHVISION_VERSION=0.25.0+cu128
ACTIVE_TORCHAUDIO_VERSION=2.10.0+cu128
log_step() {{ :; }}
{shell_function('verify_current_torch_stack')}
verify_current_torch_stack {sys.executable!r} cuda unit
'''
    import os
    p = subprocess.run(["bash", "-c", code], capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"})
    assert p.returncode == expected, p.stdout + p.stderr
