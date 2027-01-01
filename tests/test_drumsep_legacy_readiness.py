import importlib.metadata
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup


FIXTURE = json.loads((ROOT / "tests/fixtures/runtime_metadata/amd-drumsep.json").read_text(encoding="utf-8"))
IDENTITY = "a" * 64


def _evaluate(monkeypatch, *, julius=None, numpy=None, optimize=0):
    versions = {row["name"]: row["version"] for row in FIXTURE["distributions"]}
    if julius is not None:
        versions["julius"] = julius
    if numpy is not None:
        versions["numpy"] = numpy
    distributions = []
    for row in FIXTURE["distributions"]:
        version = versions[row["name"]]
        distributions.append(SimpleNamespace(
            metadata={"Name": row["name"]},
            version=version,
            requires=row["requires"],
            _path=None,
        ))
    canonical_versions = {name.lower().replace("_", "-"): version for name, version in versions.items()}
    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda name: canonical_versions[name.lower().replace("_", "-")],
    )
    profile = setup.DRUMSEP_ROCM_PROFILES["rocm7.0"]
    torch = SimpleNamespace(__version__=profile["torch"], version=SimpleNamespace(hip=profile["hip_exact"], cuda=None))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torchvision", SimpleNamespace(__version__=profile["torchvision"]))
    monkeypatch.setitem(sys.modules, "torchaudio", SimpleNamespace(__version__=profile["torchaudio"]))
    if optimize:
        monkeypatch.setattr(sys, "flags", SimpleNamespace(optimize=optimize))
    return setup.evaluate_drumsep_runtime_dependencies(
        source="rocm",
        backend="cpu",
        rocm_profile="rocm7.0",
        check_imports=False,
        distributions=distributions,
        environ=FIXTURE["marker_environment"],
    )


def _ready_base(tmp_path):
    main_python = tmp_path / ".venv/bin/python"
    main_python.parent.mkdir(parents=True)
    main_python.touch()
    python = setup.drum_python(tmp_path, "rocm")
    python.parent.mkdir(parents=True)
    python.touch()
    setup.drum_marker_path(tmp_path, "rocm").parent.mkdir(parents=True, exist_ok=True)
    setup.drum_marker_path(tmp_path, "rocm").write_text(
        "STATUS=ok\nDRUMSEP_ROCM_MODEL_STATUS=ok\n",
        encoding="utf-8",
    )
    return python


def test_t_p0_10_real_amd_legacy_candidate_is_ready_only_with_receipt(tmp_path, monkeypatch):
    report = _evaluate(monkeypatch)
    assert report["ok"] is True
    assert report["legacy_julius_candidate"] is True
    assert report["dependency_contract"] == "drumsep-mdxc-legacy-julius-0.2.7"

    _ready_base(tmp_path)
    probes = {
        "main": {"rocm": True},
        "drum_sources": {"rocm": {"rocm": True}},
        "drum_dependency_consistency": {"rocm": report},
    }
    monkeypatch.setattr(setup, "drum_identity", lambda *args, **kwargs: IDENTITY)
    monkeypatch.setattr(setup, "asset_status", lambda *args: "ok")
    plan = setup.make_plan(["drum_separation"], tmp_path / "models", "Linux", "x86_64")
    hardware = [{"device": "0x7550", "arch": "gfx1201", "simd_count": 112}]

    without_receipt = setup.readiness(
        plan, probes, tmp_path, hardware, cache=tmp_path / "models", state={}
    )["drum_separation"]
    assert without_receipt["rocm"] == "backend_unverified"
    assert without_receipt["runtime_details"]["rocm"] == "drumsep_dependency_legacy_unverified"

    state = {"drum_verification": {"rocm": {"status": "ok", "source": "rocm", "identity": IDENTITY}}}
    with_receipt = setup.readiness(
        plan, probes, tmp_path, hardware, cache=tmp_path / "models", state=state
    )["drum_separation"]
    assert with_receipt["rocm"] == "ready"
    assert with_receipt["dependency_status"]["rocm"] == "legacy_julius_0.2.7"


def test_t_p0_12_legacy_candidate_rejects_another_pin_mismatch(monkeypatch):
    report = _evaluate(monkeypatch, numpy="2.0.0")

    assert report["ok"] is False
    assert report["legacy_julius_candidate"] is False


@pytest.mark.parametrize("version", ["0.2.6", "0.2.9"])
def test_t_p0_13_only_exact_julius_0_2_7_can_be_legacy(monkeypatch, version):
    report = _evaluate(monkeypatch, julius=version)

    assert report["ok"] is False
    assert report["legacy_julius_candidate"] is False


def test_t_p0_20_legacy_candidate_requires_unoptimized_helper(monkeypatch):
    report = _evaluate(monkeypatch, optimize=1)

    assert report["python_optimize"] == 1
    assert report["legacy_julius_candidate"] is False
    assert report["ok"] is False


def test_t_p0_14_acquisition_contract_remains_exact_julius_0_2_8():
    assert setup.DRUMSEP_MDXC_PINS["julius"] == "0.2.8"
    assert "julius==0.2.8\n" in setup.drumsep_constraints_text("cpu")
    assert "julius==0.2.7" not in setup.drumsep_constraints_text("cpu")
    assert "julius==0.2.7" not in setup.drumsep_constraints_text("rocm", "rocm7.0")


def test_new_receipts_include_informational_backend_and_contract_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "runtime_probes", lambda *args: {
        "drum_dependency_consistency": {"rocm": {
            "ok": True,
            "legacy_julius_candidate": True,
            "dependency_contract": "drumsep-mdxc-legacy-julius-0.2.7",
        }}
    })

    primary = setup._successful_drum_receipt(tmp_path, "rocm", "rocm", IDENTITY, "primary")
    auxiliary = setup._successful_drum_receipt(tmp_path, "rocm", "cpu", IDENTITY, "auxiliary_cpu")

    assert primary == {
        "identity_version": 2,
        "status": "ok",
        "source": "rocm",
        "identity": setup.drum_v2.bind_receipt(IDENTITY, "rocm", "rocm", "primary"),
        "dependency_contract": "drumsep-mdxc-legacy-julius-0.2.7",
        "verified_backend": "rocm",
        "verification_mode": "primary",
    }
    assert auxiliary["verified_backend"] == "cpu"
    assert auxiliary["verification_mode"] == "auxiliary_cpu"
    assert auxiliary["reason"] is None
