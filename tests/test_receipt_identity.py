import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup


EXPECTED = "1c9d14494bf606f1445a93262013d4acf761bcb63238b30f2e9694fa700893f5"


def _fixture():
    data = json.loads((ROOT / "tests/fixtures/runtime_metadata/amd-drumsep-identity.json").read_text(encoding="utf-8"))
    assert "/home/" not in json.dumps(data)
    text = json.dumps(data).replace(data["home_placeholder"], str(Path.home()))
    return json.loads(text)


def _digest(data, **kwargs):
    pins = [(asset["file"], asset["sha256"], asset["size"]) for asset in setup.MODELS["drumsep"]["assets"]]
    return setup._drum_identity_digest(pins, data["stamps"]["rocm"], **kwargs)


def _copy_verifiers(tmp_path, monkeypatch):
    internal = tmp_path / "_internal"
    internal.mkdir()
    (internal / "stemwerk_drumsep_process.py").write_bytes(
        (INTERNAL / "stemwerk_drumsep_process.py").read_bytes()
    )
    (tmp_path / "STEMwerk_Bootstrap_Linux.sh").write_bytes(
        (INTERNAL.parent / "STEMwerk_Bootstrap_Linux.sh").read_bytes()
    )
    devices = tmp_path / "vendor/stemwerk-core/src/stemwerk_core/devices.py"
    devices.parent.mkdir(parents=True)
    devices.write_bytes((INTERNAL.parent / "vendor/stemwerk-core/src/stemwerk_core/devices.py").read_bytes())
    monkeypatch.setattr(setup, "HERE", internal)
    return internal


def test_t_rid_01_integrated_stage_g_identity_recomputes_historical_receipt():
    data = _fixture()

    assert _digest(data, stage_g=True) == EXPECTED
    assert data["receipts"]["rocm"]["identity"] == EXPECTED
    assert data["receipts"]["cpu"]["identity"] == EXPECTED


def test_t_rid_02_unregistered_verifier_edit_invalidates_identity(tmp_path, monkeypatch):
    data = _fixture()
    internal = _copy_verifiers(tmp_path, monkeypatch)
    (internal / "stemwerk_drumsep_process.py").write_bytes(b"# changed verifier\n")

    assert _digest(data, stage_g=True) is None


def test_t_rid_03_crlf_bootstrap_is_rejected(tmp_path, monkeypatch):
    data = _fixture()
    _copy_verifiers(tmp_path, monkeypatch)
    bootstrap = tmp_path / "STEMwerk_Bootstrap_Linux.sh"
    bootstrap.write_bytes(bootstrap.read_bytes().replace(b"\n", b"\r\n"))

    assert _digest(data, stage_g=True) is None


def test_p1a_old_receipts_are_accepted_and_unregistered_bootstrap_is_refused(tmp_path, monkeypatch):
    data = _fixture()
    _copy_verifiers(tmp_path, monkeypatch)
    bootstrap = tmp_path / "STEMwerk_Bootstrap_Linux.sh"
    interpreter = setup.drum_python(tmp_path, "rocm")
    interpreter.parent.mkdir(parents=True)
    interpreter.touch()
    monkeypatch.setattr(setup, "drum_marker", lambda *args: {
        "STATUS": "ok", "DRUMSEP_ROCM_MODEL_STATUS": "ok",
    })
    monkeypatch.setattr(setup, "drum_identity", lambda *args, stage_g=False: _digest(data, stage_g=stage_g))

    # The COMMON digest was also produced by the pre-LI-03.2 NVIDIA normalizer.
    common = "e7065e1a03e3007d318e9c7b0c6710da6af3f5cccdba2003216a9a97fcf9fa18"
    for backend, receipt in data["receipts"].items():
        for old in (receipt, {**receipt, "identity": common}):
            state = {"drum_verification": {backend: old}}
            assert setup.verified_drum_source(tmp_path, tmp_path, state, backend) == ("rocm", None)

    bootstrap.write_bytes(bootstrap.read_bytes() + b"# unregistered source edit\n")
    for backend, receipt in data["receipts"].items():
        state = {"drum_verification": {backend: receipt}}
        assert setup.verified_drum_source(tmp_path, tmp_path, state, backend) == (None, "runtime_changed")
