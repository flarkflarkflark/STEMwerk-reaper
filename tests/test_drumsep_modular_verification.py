"""Regression coverage for DrumSep setup and download-free recovery."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

INTERNAL = Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"
BOOTSTRAP = INTERNAL.parent / "STEMwerk_Bootstrap_Linux.sh"
QUALIFIED_AMD = [{"device": "0x7550", "arch": "gfx1201", "simd_count": 112}]
sys.path.insert(0, str(INTERNAL))

import stemwerk_component_setup as setup
import stemwerk_drumsep_process as drumsep


@pytest.fixture
def local_pair(tmp_path, monkeypatch):
    assets = []
    for filename in (drumsep.DRUMSEP_MODEL_FILENAME, drumsep.DRUMSEP_MODEL_YAML):
        payload = filename.encode()
        (tmp_path / filename).write_bytes(payload)
        assets.append({"file": filename, "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()})
    manifest = tmp_path / "pins.json"
    manifest.write_text(json.dumps({"drumsep": {"assets": assets}}))
    monkeypatch.setattr(drumsep, "DRUMSEP_ASSET_MANIFEST", manifest, raising=False)
    (tmp_path / "download_checks.json").write_text(json.dumps({
        "mdx23c_download_list": {},
        "other_network_list_new": {"DrumSep": {assets[0]["file"]: "https://example.invalid/model"}},
    }))
    return tmp_path


def test_managed_setup_load_bypasses_fresh_catalog(local_pair, monkeypatch):
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    original = (local_pair / "download_checks.json").read_bytes()

    class Separator:
        def download_model_files(self, filename):
            pytest.fail("Setup must resolve the managed pair without the upstream registry")

        def load_model(self, filename):
            assert self.download_model_files(filename) == (
                drumsep.DRUMSEP_MODEL_FILENAME, "MDXC", "STEMwerk managed DrumSep 6stem",
                str(local_pair / drumsep.DRUMSEP_MODEL_FILENAME), str(local_pair / drumsep.DRUMSEP_MODEL_YAML),
            )

    drumsep.load_verified_drumsep_model(Separator(), local_pair)
    assert (local_pair / "download_checks.json").read_bytes() == original


@pytest.mark.parametrize("state", ["missing", "corrupt"])
def test_managed_setup_rejects_missing_or_corrupt_asset(local_pair, state):
    checkpoint = local_pair / drumsep.DRUMSEP_MODEL_FILENAME
    if state == "missing":
        checkpoint.unlink()
    else:
        checkpoint.write_bytes(b"!" * checkpoint.stat().st_size)
    with pytest.raises(drumsep.DirectDemixValidationError, match=checkpoint.name) as failure:
        drumsep.load_verified_drumsep_model(SimpleNamespace(), local_pair)
    assert failure.value.reason == ("model_missing" if state == "missing" else "model_integrity_failed")


def test_shallow_imports_do_not_make_drumsep_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "asset_status", lambda *args: "ok")
    for env in (".venv", ".venv-drumsep-rocm"):
        path = tmp_path / env / "bin/python"
        path.parent.mkdir(parents=True)
        path.touch()
    plan = setup.make_plan(["drum_separation"], tmp_path, "Linux", "x86_64")
    rows = setup.readiness(plan, {"main": {"cpu": True, "rocm": True},
                                  "drum": {"rocm": True}}, tmp_path, QUALIFIED_AMD)
    assert rows["normal_stems"]["rocm"] == "ready"
    assert rows["drum_separation"]["runtime_installed"]
    assert rows["drum_separation"]["models_ready"]
    assert rows["drum_separation"]["rocm"] == "backend_unverified"
    assert rows["drum_separation"]["cpu"] == "runtime_unverified"


FAKE_PYTHON = r"""
import importlib.metadata
import os
import sys
from pathlib import Path
from types import SimpleNamespace as Namespace

args = sys.argv[1:]
with Path(sys.argv[0]).with_name("calls").open("a") as calls:
    calls.write(repr(args[:3]) + "\n")
if args == ["-m", "pip", "check"]:
    print("audio-separator 0.34.1 requires diffq, which is not installed.")
    if os.environ.get("TEST_UNEXPECTED_CONFLICT"):
        print("other requires missing-package, which is not installed.")
    raise SystemExit(1)
if args[:3] == ["-I", "-B", "-"]:
    code = sys.stdin.read()
    sys.argv = ["-", *args[3:]]
    sys.path.insert(0, str(Path(sys.argv[1]) / "_internal"))
    import stemwerk_drumsep_process
    stemwerk_drumsep_process.DRUMSEP_ASSET_MANIFEST = Path(sys.argv[2]) / "pins.json"
elif args[:3] == ["-I", "-B", "-c"]:
    code = args[3]
    sys.argv = ["-c", *args[4:]]
elif args == ["-"]:
    code = sys.stdin.read()
    sys.argv = ["-"]
else:
    raise AssertionError(f"Unexpected Python call: {args}")

def module(name, **attrs):
    mod = Namespace(**attrs)
    sys.modules[name] = mod
    return mod

has_rocm = ".venv-drumsep-rocm" in str(Path(__file__).parent.parent)
_FAKE_PINS = {
    "audio-separator": "0.34.1",
    "numpy": "2.4.6",
    "onnx": "1.21.0",
    "onnxruntime": "1.26.0",
    "onnx2torch": "1.5.15",
    "onnx2torch-py313": "1.6.0",
    "numba": "0.65.1",
    "beartype": "0.18.5",
    "einops": "0.8.2",
    "julius": "0.2.8",
    "librosa": "0.11.0",
    "llvmlite": "0.47.0",
    "ml-collections": "1.1.0",
    "pydub": "0.25.1",
    "PyYAML": "6.0.3",
    "requests": "2.34.2",
    "resampy": "0.4.3",
    "rotary-embedding-torch": "0.6.5",
    "samplerate": "0.1.0",
    "scipy": "1.17.1",
    "six": "1.17.0",
    "tqdm": "4.67.3",
    "soundfile": "0.14.0",
    "torch": "2.10.0+rocm7.0" if has_rocm else "2.12.0+cpu",
    "torchvision": "0.25.0+rocm7.0" if has_rocm else "0.27.0+cpu",
}
if has_rocm:
    _FAKE_PINS["torchaudio"] = "2.10.0+rocm7.0"
def _fake_version(name):
    if name not in _FAKE_PINS:
        raise importlib.metadata.PackageNotFoundError(name)
    return _FAKE_PINS[name]
importlib.metadata.version = _fake_version
importlib.metadata.distributions = lambda: [
    Namespace(metadata={"Name": pkg}, version=ver, requires=["diffq>=0.2"] if pkg == "audio-separator" else [])
    for pkg, ver in _FAKE_PINS.items()
]
for name in (
    "numpy", "onnx", "onnxruntime", "onnx2torch", "soundfile", "numba", "llvmlite",
    "beartype", "einops", "julius", "librosa", "ml_collections", "pydub",
    "requests", "resampy", "rotary_embedding_torch", "samplerate", "scipy",
    "six", "tqdm", "yaml",
):
    module(name)
module("torchvision", __version__=_FAKE_PINS["torchvision"])
if has_rocm:
    module("torchaudio", __version__=_FAKE_PINS["torchaudio"])
amd = Namespace(name="AMD Radeon RX 9070", gcnArchName="gfx1201", total_memory=16)
igpu = Namespace(name="AMD Radeon 780M Graphics", gcnArchName="gfx1103", total_memory=2)
adapters = [igpu, amd] if has_rocm and os.environ.get("CUDA_VISIBLE_DEVICES") != "" and not os.environ.get("TEST_NO_GPU") else []
cuda = Namespace(is_available=lambda: bool(adapters), device_count=lambda: len(adapters),
                 get_device_properties=lambda i: adapters[i], get_device_name=lambda i: adapters[i].name,
                 get_arch_list=lambda: ["gfx1103", "gfx1201"])
module("torch", cuda=cuda, version=Namespace(hip="7.0.51831" if has_rocm else None, cuda=None),
       __version__="2.10.0+rocm7.0" if has_rocm else "2.12.0+cpu", device=str)

class Separator:
    def __init__(self, **kwargs):
        self.torch_device = "cuda:0" if cuda.is_available() else "cpu"
        self.models = Path(kwargs["model_file_dir"])

    def download_model_files(self, name):
        raise AssertionError("Upstream catalog lookup or model download")

    def load_model(self, name):
        _, arch, _, checkpoint, config = self.download_model_files(name)
        assert arch == "MDXC" and Path(checkpoint).is_file() and (self.models / config).is_file()
        assert os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] == "no"
        if self.torch_device == "cpu":
            for name in ("CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
                assert os.environ[name] == ""
            assert self.onnx_execution_provider == ["CPUExecutionProvider"]
            assert not cuda.is_available()
        else:
            assert self.torch_device == "cuda:1", "The verifier must select the qualified RX 9070"
        if os.environ.get("TEST_LOAD_FAIL"):
            raise SystemExit(1)
        params = lambda: iter([Namespace(device=self.torch_device)])
        self.model_instance = Namespace(model_run=Namespace(parameters=params))

module("audio_separator", __path__=[])
module("audio_separator.separator", __path__=[], Separator=Separator)
module("audio_separator.separator.architectures", __path__=[])
module("audio_separator.separator.architectures.mdxc_separator")
exec(compile(code, "<bootstrap verifier>", "exec"))
"""


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    base = tmp_path / "runtime"
    (base / "state").mkdir(parents=True)
    (base / "logs").mkdir()
    main_python = base / ".venv/bin/python"
    main_python.parent.mkdir(parents=True)
    main_python.touch()
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(setup, "detected_amd", lambda: QUALIFIED_AMD)
    monkeypatch.setattr(setup, "asset_status", lambda *args: "ok")
    original_probe = setup.run_probe
    monkeypatch.setattr(setup, "run_probe", lambda path, code, *args: (
        {"main": {"cpu": True, "rocm": True}} if path == main_python else original_probe(path, code, *args)
    ))
    return base


def make_runtime(base, source):
    python = setup.drum_python(base, source)
    python.parent.mkdir(parents=True)
    python.write_text(f"#!{sys.executable}\n{FAKE_PYTHON}")
    python.chmod(0o700)
    return python


def shell_verify(base, cache, backend, source, **overrides):
    return subprocess.run(
        ["/bin/sh", str(BOOTSTRAP), "--runtime-base", str(base),
         "--mode", "drumsep-verify-only", "--component-backend", backend, "--drumsep-source", source,
         "--log-file", str(base / "logs/components.log")],
        env={**os.environ, "AUDIO_SEPARATOR_MODEL_DIR": str(cache), **overrides},
        text=True, capture_output=True, timeout=10,
    )


@pytest.mark.parametrize(("backend", "source", "device"), [
    ("cpu", "cpu", "cpu"), ("cpu", "rocm", "cpu"), ("rocm", "rocm", "cuda:1"),
])
def test_linux_bootstrap_verifiers_load_local_pair(runtime, local_pair, backend, source, device):
    python = make_runtime(runtime, source)
    stat = python.stat()
    result = shell_verify(runtime, local_pair, backend, source)
    assert (result.returncode, result.stdout.strip()) == (0, "ok")
    log = (runtime / "logs/components.log").read_text()
    assert "accepted unused Demucs-only diffq" in log and f"ok device={device}" in log
    assert setup.drum_marker(runtime, source).get("STATUS") == ("ok" if backend == source else None)
    assert python.stat().st_ino == stat.st_ino
    assert (python.parent / "calls").read_text().count("['-m', 'pip', 'check']") == 1


@pytest.mark.parametrize(("failure", "expected"), [
    ("TEST_UNEXPECTED_CONFLICT", "pip_check_failed"),
    ("TEST_LOAD_FAIL", "model_load_failed"),
    ("missing", "model_missing"),
    ("corrupt", "model_integrity_failed"),
])
def test_linux_verifier_failure_reason(runtime, local_pair, failure, expected):
    make_runtime(runtime, "rocm")
    path = local_pair / drumsep.DRUMSEP_MODEL_YAML
    if failure == "missing":
        path.unlink()
    elif failure == "corrupt":
        path.write_bytes(b"damaged")
    result = shell_verify(runtime, local_pair, "rocm", "rocm", **{failure: "1"})
    assert (result.returncode, result.stdout.strip()) == (1, expected)
    assert setup.drum_marker(runtime, "rocm")["STATUS_REASON"] == expected
    assert setup.drum_marker(runtime, "rocm")["STATUS"] != "ok"


def recover(base, cache, backend, emit):
    plan = setup.resolve(["drum_separation"], "Linux", "x86_64")
    return setup.apply_selection(base, cache, plan, "Linux", "x86_64", backend, None, emit, verify_only=True)


def component_rows(base, cache, hardware=QUALIFIED_AMD):
    state = setup.load_state(base, cache, "Linux", "x86_64")
    plan = setup.make_plan(["drum_separation"], cache, "Linux", "x86_64")
    return setup.readiness(plan, setup.runtime_probes(base, "Linux"), base, hardware, cache=cache, state=state)


def test_verify_only_recovery_updates_state_without_provision(runtime, local_pair, monkeypatch):
    python = make_runtime(runtime, "rocm")
    old = python.stat()
    setup.save_state(runtime, {"schema": 1, "selected": ["normal_stems", "vocals_hq"], "owned": [], "ambiguous": ["drum_separation"]})
    setup.drum_marker_path(runtime, "rocm").write_text("STATUS=broken\nSTATUS_REASON=model_load_failed\n")
    monkeypatch.setattr(setup, "verify_models", lambda *args: pytest.fail("Recovery must not provision models"))
    original = setup.bootstrap
    calls = []

    def verify_only(base, cache, mode, backend, *, drum_source, verify_cpu):
        assert mode == "drumsep-verify-only"
        assert "drum_separation" not in setup.load_state(base, cache, "Linux", "x86_64")["selected"]
        calls.append((backend, drum_source, verify_cpu))
        return original(base, cache, mode, backend, drum_source=drum_source, verify_cpu=verify_cpu)

    monkeypatch.setattr(setup, "bootstrap", verify_only)
    assert recover(runtime, local_pair, "rocm", lambda event: None) == {}
    rows = component_rows(runtime, local_pair)
    assert rows["normal_stems"]["rocm"] == "ready"
    assert rows["drum_separation"]["runtime_verified"] == {"cpu": True, "rocm": True}
    assert rows["drum_separation"]["cpu"] == rows["drum_separation"]["rocm"] == "ready"
    state = setup.load_state(runtime, local_pair, "Linux", "x86_64")
    assert state["selected"] == ["drum_separation", "normal_stems", "vocals_hq"]
    assert state["ambiguous"] == []
    assert calls == [("rocm", "rocm", True)]
    assert (python.parent / "calls").read_text().count("['-m', 'pip', 'check']") == 1
    assert python.stat().st_ino == old.st_ino and python.stat().st_mtime_ns == old.st_mtime_ns
    assert not (runtime / ".venv-drumsep").exists()


def test_failed_recovery_never_enables_drumsep_and_normal_stays_ready(runtime, local_pair, monkeypatch):
    python = make_runtime(runtime, "rocm")
    marker = setup.drum_marker_path(runtime, "rocm")
    monkeypatch.setenv("TEST_LOAD_FAIL", "1")
    outcome = recover(runtime, local_pair, "rocm", lambda event: None)
    assert outcome == {"drum_separation": "model_load_failed"}
    assert python.is_file()
    rows = component_rows(runtime, local_pair)
    assert rows["normal_stems"]["rocm"] == "ready"
    assert rows["drum_separation"]["rocm"] == "backend_unverified"
    assert rows["drum_separation"]["runtime_details"]["rocm"] == "model_load_failed"
    assert "STATUS=broken" in marker.read_text()
    assert setup.load_state(runtime, local_pair, "Linux", "x86_64")["selected"] == ["normal_stems"]


def test_cpu_via_rocm_ready_without_gpu(runtime, local_pair, monkeypatch):
    make_runtime(runtime, "rocm")
    monkeypatch.setenv("TEST_NO_GPU", "1")
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    assert recover(runtime, local_pair, "cpu", lambda event: None) == {}
    row = component_rows(runtime, local_pair, [])["drum_separation"]
    assert row["cpu"] == "ready"
    assert row["rocm"] == "unsupported"
    assert not (runtime / ".venv-drumsep").exists()


def test_recovery_cli_requires_consent_and_persists_verified_cpu(runtime, local_pair, monkeypatch, capsys):
    make_runtime(runtime, "rocm")
    argv = ["setup", "recover-drum", "--base", str(runtime), "--models", str(local_pair), "--backend", "cpu"]
    monkeypatch.setattr(sys, "argv", argv)
    assert setup.main() == 2
    assert json.loads(capsys.readouterr().out)["reason"] == "declined_no_consent"
    assert not (runtime / "state" / setup.STATE_NAME).exists()
    argv.append("--consent")
    assert setup.main() == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {"event": "result", "errors": {}, "ok": True}
    assert component_rows(runtime, local_pair)["drum_separation"]["cpu"] == "ready"


def test_recovery_missing_runtime_cannot_provision(runtime, local_pair, monkeypatch):
    monkeypatch.setattr(setup, "bootstrap", lambda *args, **kwargs: pytest.fail("Recovery cannot install a runtime"))
    assert recover(runtime, local_pair, "rocm", lambda event: None) == {"drum_separation": "drum_runtime_missing"}
    assert setup.load_state(runtime, local_pair, "Linux", "x86_64")["selected"] == ["normal_stems"]


@pytest.mark.parametrize(("state", "expected"), [
    ("missing", "model_missing"), ("invalid", "model_integrity_failed"),
])
def test_recovery_rejects_unverified_assets_before_bootstrap(runtime, local_pair, monkeypatch, state, expected):
    make_runtime(runtime, "rocm")
    monkeypatch.setattr(setup, "asset_status", lambda path, asset: (
        state if path.name == drumsep.DRUMSEP_MODEL_YAML else "ok"
    ))
    monkeypatch.setattr(setup, "bootstrap", lambda *args, **kwargs: pytest.fail("Assets must be verified first"))
    assert recover(runtime, local_pair, "rocm", lambda event: None) == {"drum_separation": expected}
    rows = component_rows(runtime, local_pair)
    assert rows["normal_stems"]["rocm"] == "ready"
    assert rows["drum_separation"]["runtime_installed"]
    assert not rows["drum_separation"]["models_ready"]
    assert rows["drum_separation"]["rocm"] != "ready"


@pytest.mark.parametrize("changed", ["package", "model", "resolver", "new_failure"])
def test_stale_verification_does_not_override_apply(runtime, local_pair, monkeypatch, changed):
    python = make_runtime(runtime, "rocm")
    assert recover(runtime, local_pair, "rocm", lambda event: None) == {}
    if changed == "package":
        metadata = python.parent.parent / "lib/python3.12/site-packages/audio_separator-0.34.1.dist-info/METADATA"
        metadata.parent.mkdir(parents=True)
        metadata.write_text("Name: audio-separator\nVersion: 0.34.1\n")
    elif changed == "model":
        yaml = local_pair / drumsep.DRUMSEP_MODEL_YAML
        yaml.write_bytes(yaml.read_bytes())
    elif changed == "resolver":
        reader = Path.read_bytes
        monkeypatch.setattr(Path, "read_bytes", lambda path: reader(path) + (
            b"\n" if path == INTERNAL / "stemwerk_drumsep_process.py" else b""))
    else:
        setup.drum_marker_path(runtime, "rocm").write_text("STATUS=broken\nSTATUS_REASON=model_load_failed\n")
    assert component_rows(runtime, local_pair)["drum_separation"]["rocm"] == "backend_unverified"
    monkeypatch.setattr(setup, "verify_models", lambda *args: None)
    monkeypatch.setenv("TEST_LOAD_FAIL", "1")
    plan = setup.resolve(["drum_separation"], "Linux", "x86_64")
    assert setup.apply_selection(runtime, local_pair, plan, "Linux", "x86_64", "rocm", None,
                                 lambda event: None) == {"drum_separation": "model_load_failed"}
    state = setup.load_state(runtime, local_pair, "Linux", "x86_64")
    assert state["component_verification"]["drum_separation"] == {
        "status": "failed", "backend": "rocm", "reason": "model_load_failed",
    }
    assert state["drum_verification"]["rocm"]["status"] == "failed"
    assert state["drum_verification"]["rocm"]["reason"] == "model_load_failed"
    assert "cpu" not in state["drum_verification"]
    rows = component_rows(runtime, local_pair)
    assert rows["normal_stems"]["rocm"] == "ready"
    assert rows["drum_separation"]["rocm"] == "backend_unverified"
    assert rows["drum_separation"]["verification_failed"] == "rocm"
    assert rows["drum_separation"]["cpu"] != "ready"
