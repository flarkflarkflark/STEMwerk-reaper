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
    from stemwerk_core.devices import PLUS_CUDA_RUNTIMES
    assert PLUS_CUDA_RUNTIMES["linux"] == (setup.CUDA_PROFILE["torch"], setup.CUDA_PROFILE["audio-separator"])
    devices = (ROOT / "scripts/reaper/vendor/stemwerk-core/src/stemwerk_core/devices.py").read_text()
    assert f'torch.version.cuda != "{setup.CUDA_PROFILE["cuda"]}"' in devices


@pytest.mark.parametrize("hardware,expected", [([], "cpu"), ([GPU], "cuda"), ([AMD], "rocm"),
    ([AMD, GPU], "rocm"), ([{**GPU, "name": "NVIDIA GeForce RTX 3060"}], "cpu"),
    ([{**GPU, "compute_capability": "8.9"}], "cpu")])
def test_recommendation_preserves_amd_and_exact_nvidia_scope(hardware, expected):
    assert setup.recommended_backend_for_host("Linux", hardware) == expected
    assert setup.resolve_backend("auto", "Linux", hardware) == expected
    assert ("cuda" in setup.supported_backends_for_host("Linux", hardware)) == (expected == "cuda")
    # Linux-shaped records name no Windows adapter, so no GPU backend is offered there.
    assert setup.supported_backends_for_host("Windows", hardware) == ["auto", "cpu"]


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
        elif mode == "drumsep-runtime":
            assert backend == "cpu"
            py = setup.drum_python(base, "cpu"); py.parent.mkdir(parents=True); py.touch()
            setup.drum_marker_path(base, "cpu").write_text(f"STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\nDRUMSEP_PYTHON={py}\n")
            probes["drum_sources"] = {"cpu": {"cpu": True}}
        elif mode == "drumsep-verify-only":
            assert backend == "cpu"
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
        expected = "cpu" if cid == "drum_separation" else "cuda"
        assert state["component_verification"][cid] == {**state["component_verification"][cid], "status": "ok", "backend": expected}
    assert [call for call in bootstraps if call[0] != "drumsep-verify-only"] == [("component-main", "cuda"), ("drumsep-runtime", "cpu")]
    assert len(transfers) == len(set(transfers)) == 14
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert state["backend"] == "cuda"
    assert setup.verified_drum_source(base, cache, state, "cpu") == ("cpu", None)
    missing = copy.deepcopy(state); missing.pop("drum_verification")
    assert setup.verified_drum_source(base, cache, missing, "cpu")[1] == "receipt_missing"
    invalid = copy.deepcopy(state); invalid["drum_verification"]["cpu"]["identity"] = "0" * 64
    assert setup.verified_drum_source(base, cache, invalid, "cpu")[1] == "runtime_changed"
    ready = setup.readiness(plan, probes, base, [GPU], cache=cache, state=state)
    # CUDA DrumSep is an optional runtime here: available to opt in to, never installed by default.
    assert ready["drum_separation"]["cuda"] == "not_installed"
    assert ready["drum_separation"]["cpu"] == "ready"
    # Without an explicit opt-in, the CUDA main runtime keeps the verified CPU DrumSep runtime.
    assert ready["drum_separation"]["backend_map"] == {"cuda": "cpu"}
    assert setup.verified_drum_source(base, cache, state, "cuda")[0] is None
    assert not setup.drum_python(base, "cuda").exists() and "drum_runtime" not in state
    estimate = setup.compute_storage_estimate(base, setup.make_plan(selected, cache, "Linux", "x86_64"), ready,
        {"cached_bytes": 0, "torch_cached_bytes": 0}, "cuda")
    assert estimate["runtime_needed"] is False and estimate["model_storage_delta_bytes"] == 0


def test_cuda_drum_verification_only_and_unknown_runtime_estimate():
    plan = {"components": ["normal_stems", "drum_separation"], "model_bytes": 0, "download_bytes": 0,
            "local_bytes": 0, "model_space_peak_bytes": 0, "free_model_bytes": 100}
    state = {"selected": plan["components"]}
    ready = {"normal_stems": {"cuda": "ready"}, "drum_separation": {"cpu": "runtime_unverified", "cuda": "unsupported"}}
    assert setup.can_verify_drum_only(plan, state, ready, "cuda")
    est = setup.compute_storage_estimate(Path("/unused"), plan, ready, {"cached_bytes": 0, "torch_cached_bytes": 0}, "cuda")
    assert est["runtime_needed"] and est["runtime_download_bytes"] is None



def _nvidia_cpu_drum_install(tmp_path, monkeypatch, backend_mode="auto"):
    """An NVIDIA install with a verified CUDA main runtime and the verified CPU DrumSep runtime."""
    base, cache = tmp_path / "base", tmp_path / "models"
    cache.mkdir()
    probes = {name: {"cpu": True, "cuda": True} for name in ("main", "viperx", "foxjoy")}
    probes["drum_sources"] = {"cpu": {"cpu": True}}
    calls = []
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [GPU])
    monkeypatch.setattr(setup, "asset_status", lambda p, a: "ok")
    monkeypatch.setattr(setup, "runtime_probes", lambda *_: copy.deepcopy(probes))
    monkeypatch.setattr(setup, "verify_models", lambda *a: None)
    identities = {"cpu": "a" * 64, "rocm": "b" * 64, "cuda": "d" * 64}
    monkeypatch.setattr(setup, "drum_identity", lambda base, cache, source, **kw: identities[source])
    for name in (".venv", ".venv-drumsep"):
        python = base / name / "bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
    (base / "state").mkdir()
    setup.drum_marker_path(base, "cpu").write_text("STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\n")

    def bootstrap(base, cache, mode, backend, **kw):
        calls.append((mode, backend, kw.get("drum_source")))
        if mode == "drumsep-cuda-runtime":
            assert backend == "cuda"
            python = setup.drum_python(base, "cuda")
            python.parent.mkdir(parents=True)
            python.touch()
            setup.drum_marker_path(base, "cuda").write_text("STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\n")
            probes["drum_sources"]["cuda"] = {"cpu": True, "cuda": True}
        elif mode != "drumsep-verify-only":
            pytest.fail("Unexpected provisioning path: " + mode)
        return "ok"

    monkeypatch.setattr(setup, "bootstrap", bootstrap)
    selected = ["normal_stems", "drum_separation"]
    setup.save_state(base, {
        "schema": 1, "selected": selected, "owned": [], "ambiguous": [],
        "backend_mode": backend_mode, "backend": "cuda",
        "drum_verification": {"cpu": {"status": "ok", "source": "cpu", "identity": "a" * 64}},
        "component_verification": {"normal_stems": {"status": "ok", "backend": "cuda"},
                                   "drum_separation": {"status": "ok", "backend": "cpu"}},
    })
    return base, cache, selected, calls


def _drum_plan(base, cache, selected, backend, drum_runtime="saved"):
    plan = setup.make_plan(selected, cache, "Linux", "x86_64")
    state = setup.load_state(base, cache, "Linux", "x86_64")
    preference = setup.drum_runtime_preference(state, drum_runtime)
    probes = setup.runtime_probes(base, "Linux")
    ready = setup.readiness(plan, probes, base, [GPU], cache=cache, state=state, drum_runtime=preference)
    effective = setup.resolve_backend(backend, "Linux", [GPU])
    return plan, setup.planned_operations(base, plan, plan, state, effective, probes, ready,
                                          verify_only=False, drum_runtime=preference)


@pytest.mark.parametrize("backend", ["auto", "cuda"])
def test_cuda_main_runtime_alone_never_plans_cuda_drumsep(tmp_path, monkeypatch, backend):
    # A saved or explicit CUDA main runtime is not a DrumSep opt-in: the plan stays empty.
    base, cache, selected, calls = _nvidia_cpu_drum_install(tmp_path, monkeypatch, backend_mode=backend)
    plan, operations = _drum_plan(base, cache, selected, backend)
    assert operations["runtime"] == {}
    assert setup.apply_selection(base, cache, plan, "Linux", "x86_64", backend, None, lambda _: None) == {}
    assert [call[0] for call in calls] == ["drumsep-verify-only"]
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert "drum_runtime" not in state and not setup.drum_python(base, "cuda").exists()
    assert state["component_verification"]["drum_separation"]["backend"] == "cpu"


def test_explicit_cuda_drumsep_opt_in_is_planned_recorded_and_kept(tmp_path, monkeypatch):
    base, cache, selected, calls = _nvidia_cpu_drum_install(tmp_path, monkeypatch, backend_mode="cuda")
    plan, operations = _drum_plan(base, cache, selected, "cuda", "cuda")
    assert operations["runtime"] == {
        "drum_separation": {"mode": "drumsep-cuda-runtime", "backend": "cuda", "action": "install"}}
    # The explicit choice is part of the authorization; the saved choice gives another plan.
    ids = {setup.plan_identity(base, cache, "Linux", "x86_64", selected, "cuda", "cuda", operations,
                               verify_only=False, drum_runtime=request) for request in ("saved", "cuda")}
    assert len(ids) == 2
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                   drum_runtime="cuda")
    assert errors == {}
    assert [call[:2] for call in calls] == [("drumsep-cuda-runtime", "cuda")]
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert state["drum_runtime"] == "cuda"
    assert state["component_verification"]["drum_separation"]["backend"] == "cuda"
    assert state["drum_verification"]["cuda"]["source"] == "cuda"
    # The independently verified CPU receipt survives the CUDA install.
    assert state["drum_verification"]["cpu"] == {"status": "ok", "source": "cpu", "identity": "a" * 64}
    # An installed and verified CUDA DrumSep is kept: later plans are empty and verify it, never reinstall it.
    for backend in ("auto", "cuda"):
        plan, operations = _drum_plan(base, cache, selected, backend)
        assert operations["runtime"] == {}
    del calls[:]
    assert setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None) == {}
    assert [call[0] for call in calls] == ["drumsep-verify-only"]
    assert setup.load_state(base, cache, "Linux", "x86_64")["drum_runtime"] == "cuda"


def test_cuda_drumsep_opt_out_keeps_files_and_stops_offering_cuda(tmp_path, monkeypatch):
    base, cache, selected, calls = _nvidia_cpu_drum_install(tmp_path, monkeypatch, backend_mode="cuda")
    plan, _ = _drum_plan(base, cache, selected, "cuda", "cuda")
    assert setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                 drum_runtime="cuda") == {}
    plan, operations = _drum_plan(base, cache, selected, "cuda", "cpu")
    assert operations["runtime"] == {}
    assert setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                 drum_runtime="cpu") == {}
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert "drum_runtime" not in state and "cuda" not in state["drum_verification"]
    assert setup.verified_drum_source(base, cache, state, "cuda")[0] is None
    assert setup.drum_python(base, "cuda").exists()
    assert setup.verified_drum_source(base, cache, state, "cpu")[0] in {"cpu", "cuda"}


def _install_unverified_cuda_drumsep(tmp_path, monkeypatch, *, saved_runtime=None, cpu_verified=True,
                                     cuda_verified=False, verify_fails=None):
    base, cache, selected, calls = _nvidia_cpu_drum_install(tmp_path, monkeypatch, backend_mode="cuda")
    cuda_py = setup.drum_python(base, "cuda")
    cuda_py.parent.mkdir(parents=True)
    cuda_py.touch()
    setup.drum_marker_path(base, "cuda").write_text("STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\n")
    probes = {name: {"cpu": True, "cuda": True} for name in ("main", "viperx", "foxjoy")}
    probes["drum_sources"] = {"cpu": {"cpu": True}, "cuda": {"cpu": True, "cuda": True}}
    monkeypatch.setattr(setup, "runtime_probes", lambda *_: copy.deepcopy(probes))

    def bootstrap(b, c, mode, backend, **kw):
        calls.append((mode, backend, kw.get("drum_source")))
        if mode != "drumsep-verify-only":
            pytest.fail("Unexpected provisioning path: " + mode)
        if verify_fails == "bootstrap_error":
            raise ValueError("drum_runtime_broken")
        if verify_fails == "marker_failed":
            setup.drum_marker_path(b, kw.get("drum_source") or backend).write_text("STATUS=failed\nDRUMSEP_MODEL_STATUS=failed\n")
            return "failed"
        return "ok"

    monkeypatch.setattr(setup, "bootstrap", bootstrap)
    drum_verification = {}
    if cpu_verified:
        drum_verification["cpu"] = {"status": "ok", "source": "cpu", "identity": "a" * 64}
    if cuda_verified == "stale":
        drum_verification["cuda"] = {"status": "ok", "source": "cuda", "identity": "0" * 64}
    elif cuda_verified:
        drum_verification["cuda"] = {"status": "ok", "source": "cuda", "identity": "d" * 64}
    state = {
        "schema": 1, "selected": selected, "owned": [], "ambiguous": [],
        "backend_mode": "cuda", "backend": "cuda",
        "drum_verification": drum_verification,
        "component_verification": {"normal_stems": {"status": "ok", "backend": "cuda"},
                                   "drum_separation": {"status": "ok", "backend": "cuda" if saved_runtime == "cuda" else "cpu"}},
    }
    if saved_runtime is not None:
        state["drum_runtime"] = saved_runtime
    setup.save_state(base, state)
    return base, cache, selected, calls


def _verify_only_plan(base, cache, selected, drum_runtime):
    plan = setup.make_plan(selected, cache, "Linux", "x86_64")
    state = setup.load_state(base, cache, "Linux", "x86_64")
    preference = setup.drum_runtime_preference(state, drum_runtime)
    probes = setup.runtime_probes(base, "Linux")
    ready = setup.readiness(plan, probes, base, [GPU], cache=cache, state=state, drum_runtime=preference)
    verify_only = setup.can_verify_drum_only(plan, state, ready, "cuda", preference)
    operations = setup.planned_operations(base, plan, plan, state, "cuda", probes, ready,
                                          verify_only=verify_only, drum_runtime=preference)
    plan_id = setup.plan_identity(base, cache, "Linux", "x86_64", selected, "cuda", "cuda",
                                  operations, verify_only=verify_only, drum_runtime=drum_runtime)
    return plan, verify_only, operations, plan_id


def test_verify_only_explicit_cuda_opt_in_persists_choice_without_reinstall(tmp_path, monkeypatch):
    base, cache, selected, calls = _install_unverified_cuda_drumsep(
        tmp_path, monkeypatch, saved_runtime=None, cpu_verified=True, cuda_verified="stale")
    before_bytes = (base / "state" / setup.STATE_NAME).read_bytes()
    plan, verify_only, operations, plan_id = _verify_only_plan(base, cache, selected, "cuda")
    assert verify_only is True
    assert operations["runtime"] == {}
    # Planning is read-only: state is untouched before Apply.
    assert (base / "state" / setup.STATE_NAME).read_bytes() == before_bytes
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                   verify_only=True, plan_only=True, plan_id=plan_id, drum_runtime="cuda")
    assert errors == {}
    assert [call[:2] for call in calls] == [("drumsep-verify-only", "cuda")]
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert state["drum_runtime"] == "cuda"
    assert state["drum_verification"]["cuda"]["status"] == "ok"
    assert state["drum_verification"]["cuda"]["identity"] == setup.drum_v2.bind_receipt(
        "d" * 64, "cuda", "cuda", "primary")
    assert state["drum_verification"]["cpu"] == {"status": "ok", "source": "cpu", "identity": "a" * 64}
    assert state["component_verification"]["drum_separation"]["backend"] == "cuda"
    # Subsequent default plan keeps CUDA DrumSep and requires no operations.
    _, next_verify, next_ops, _ = _verify_only_plan(base, cache, selected, "saved")
    assert next_verify is False and next_ops["runtime"] == {}


def test_verify_only_explicit_cpu_opt_out_persists_choice_and_keeps_files(tmp_path, monkeypatch):
    base, cache, selected, calls = _install_unverified_cuda_drumsep(
        tmp_path, monkeypatch, saved_runtime="cuda", cpu_verified=False, cuda_verified=True)
    plan, verify_only, operations, plan_id = _verify_only_plan(base, cache, selected, "cpu")
    assert verify_only is True
    assert operations["runtime"] == {}
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                   verify_only=True, plan_only=True, plan_id=plan_id, drum_runtime="cpu")
    assert errors == {}
    assert calls == [("drumsep-verify-only", "cpu", "cpu"), ("drumsep-verify-only", "cpu", "cuda")]
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert "drum_runtime" not in state
    assert "cuda" not in state["drum_verification"]
    assert state["drum_verification"]["cpu"]["status"] == "ok"
    assert state["component_verification"]["drum_separation"]["backend"] == "cpu"
    assert setup.drum_python(base, "cuda").exists()


@pytest.mark.parametrize("saved_runtime,request_runtime,cpu_verified,cuda_verified", [
    (None, "cuda", True, False),
    ("cuda", "cpu", False, True),
])
@pytest.mark.parametrize("verify_fails", ["bootstrap_error", "marker_failed"])
def test_verify_only_failed_verification_does_not_persist_runtime_choice(
        tmp_path, monkeypatch, saved_runtime, request_runtime, cpu_verified, cuda_verified, verify_fails):
    base, cache, selected, calls = _install_unverified_cuda_drumsep(
        tmp_path, monkeypatch, saved_runtime=saved_runtime,
        cpu_verified=cpu_verified, cuda_verified=cuda_verified, verify_fails=verify_fails)
    plan, verify_only, operations, plan_id = _verify_only_plan(base, cache, selected, request_runtime)
    assert verify_only is True
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                   verify_only=True, plan_only=True, plan_id=plan_id, drum_runtime=request_runtime)
    assert "drum_separation" in errors
    assert all(mode == "drumsep-verify-only" and backend == request_runtime for mode, backend, _ in calls)
    assert calls
    state = setup.load_state(base, cache, "Linux", "x86_64")
    if saved_runtime is None:
        assert "drum_runtime" not in state
        assert state["drum_verification"].get("cuda", {}).get("status") != "ok"
        assert state["drum_verification"]["cpu"] == {"status": "ok", "source": "cpu", "identity": "a" * 64}
    else:
        assert state["drum_runtime"] == "cuda"
        assert state["drum_verification"]["cuda"] == {"status": "ok", "source": "cuda", "identity": "d" * 64}
        assert state["drum_verification"].get("cpu", {}).get("status") != "ok"
    if verify_fails == "bootstrap_error":
        assert state["drum_verification"][request_runtime]["status"] == "failed"
        assert state["drum_verification"][request_runtime]["reason"] == "drum_runtime_broken"


def test_verify_only_saved_never_implicitly_opts_in_cuda(tmp_path, monkeypatch):
    base, cache, selected, calls = _install_unverified_cuda_drumsep(
        tmp_path, monkeypatch, saved_runtime=None, cpu_verified=False, cuda_verified=True)
    plan, verify_only, operations, plan_id = _verify_only_plan(base, cache, selected, "saved")
    assert verify_only is True
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                   verify_only=True, plan_only=True, plan_id=plan_id, drum_runtime="saved")
    assert errors == {}
    assert calls == [("drumsep-verify-only", "cpu", "cpu"), ("drumsep-verify-only", "cpu", "cuda")]
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert "drum_runtime" not in state


@pytest.mark.parametrize("hardware,backend", [([], "cpu"), ([AMD], "rocm"), ([AMD], "auto")])
def test_cuda_drumsep_request_requires_the_cuda_main_runtime(hardware, backend):
    effective = setup.resolve_backend(backend, "Linux", hardware)
    with pytest.raises(ValueError, match="drum_runtime_requires_cuda"):
        setup.check_drum_runtime_request("cuda", effective)
    setup.check_drum_runtime_request("cpu", effective)
    setup.check_drum_runtime_request("saved", effective)
    # AMD and CPU hosts keep their own DrumSep runtime whatever was saved.
    assert setup.drum_target(effective, "cuda") == effective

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


@pytest.mark.parametrize("language", ["en", "nl", "de"])
def test_native_setup_offers_cuda_drumsep_only_as_an_explicit_choice(language):
    p = subprocess.run(["lua", str(ROOT / "tests/support/run_modular_setup_headless.lua"),
                        str(ROOT), language, "classic", "dark", "", "cuda_drum_toggle"],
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


@pytest.mark.parametrize(("backend", "source"), [
    ("cuda", "cuda"), ("cpu", "cuda"), ("cpu", "cpu"), ("rocm", "rocm"),
])
def test_drumsep_verifier_native_paths_are_child_local(tmp_path, backend, source):
    # Capture the actual shell-to-interpreter boundary, before Python imports torch.
    venv = tmp_path / "runtime with spaces" / setup.DRUM_VENVS[source]
    site = venv / "lib/python3.12/site-packages"
    dirs = [site / name for name in ("torch/lib", "nvidia/cublas/lib", "nvidia/cudnn/lib")]
    for directory in dirs:
        directory.mkdir(parents=True)
    for name in ("libcudnn.so.9", "libcudnn_graph.so.9"):
        (dirs[-1] / name).touch()
    interpreter = tmp_path / "managed-python"
    interpreter.write_text('#!/bin/sh\nprintf "%s\\n" "$LD_LIBRARY_PATH"\n')
    interpreter.chmod(0o755)
    python = venv / "bin/python"
    python.parent.mkdir()
    python.symlink_to(interpreter)
    script = BOOT.read_text()
    verifier = script[script.index("run_drumsep_runtime_check() ("):script.index("verify_drumsep_local_runtime() (")]
    inherited = str(tmp_path / ".venv/lib/python3.12/site-packages/nvidia/cudnn/lib")
    command = f"""
model_cache_dir() {{ echo /models; }}
{verifier}
export LD_LIBRARY_PATH="$1"
run_drumsep_runtime_check "$2" "$3" "$4" || exit 1
printf '%s\\n' "$LD_LIBRARY_PATH"
"""
    args = ["/bin/sh", "-c", command, "test", inherited, backend, source, str(python)]
    child, parent = subprocess.check_output(args, text=True).splitlines()
    assert parent == inherited
    if backend == "cuda":
        assert child.split(":") == list(map(str, dirs))
        (dirs[-1] / "libcudnn_graph.so.9").unlink()
        failure = subprocess.run(args, text=True, capture_output=True)
        assert failure.returncode != 0 and "libcudnn_graph.so.9" in failure.stdout
    else:
        assert child == inherited


def test_cuda_repair_plan_verifies_existing_runtime_before_install(tmp_path, monkeypatch):
    base, cache, selected, calls = _install_unverified_cuda_drumsep(tmp_path, monkeypatch)
    marker = setup.drum_marker_path(base, "cuda")
    marker.write_text("STATUS=broken\nSTATUS_REASON=verify_failed\nDRUMSEP_MODEL_STATUS=unverified\n")
    plan, verify_only, operations, plan_id = _verify_only_plan(base, cache, selected, "cuda")
    assert not verify_only and operations["runtime"]["drum_separation"]["action"] == "repair"
    verify = setup.bootstrap

    def successful_check(*args, **kwargs):
        result = verify(*args, **kwargs)  # Fixture rejects any installation.
        marker.write_text("STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\n")
        return result

    monkeypatch.setattr(setup, "bootstrap", successful_check)
    assert setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None,
                                 plan_id=plan_id, drum_runtime="cuda") == {}
    assert calls == [("drumsep-verify-only", "cuda", "cuda")]
    assert setup.load_state(base, cache, "Linux", "x86_64")["drum_runtime"] == "cuda"
    _, verify_only, operations, _ = _verify_only_plan(base, cache, selected, "saved")
    assert not verify_only and not any(operations.values())
