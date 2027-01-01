import importlib
import importlib.metadata
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


INTERNAL = Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup


VERSIONS = {
    "audio-separator": "0.23.0",
    "stemwerk-core": "0.1.1",
    "torch": "2.5.1+cpu",
    "torchaudio": "2.5.1",
    "torchvision": "0.20.1",
    "onnxruntime": "1.29.0",
    "numpy": "1.26.4",
    "numba": "0.59.1",
    "llvmlite": "0.42.0",
    "librosa": "0.11.0",
    "soundfile": "0.14.0",
    "samplerate": "0.1.0",
    "beartype": "0.18.5",
    "diffq": "0.2.4",
    "einops": "0.8.2",
    "julius": "0.2.8",
    "ml-collections": "1.1.0",
    "onnx": "1.22.0",
    "onnx2torch": "1.5.15",
    "rotary-embedding-torch": "0.6.5",
    "pydub": "0.25.1",
    "requests": "2.34.2",
    "resampy": "0.4.3",
    "scipy": "1.17.1",
    "six": "1.17.0",
    "tqdm": "4.67.3",
    "PyYAML": "6.0.3",
}


def _dist(name, version, requires=()):
    return SimpleNamespace(metadata={"Name": name}, version=version, requires=list(requires), _path=None)


def _distributions():
    audio_requirements = [
        "beartype>=0.18.5,<0.19",
        "diffq>=0.2",
        "einops>=0.7",
        "julius>=0.2",
        "ml-collections",
        "numpy>=1.23.5,<2",
        "onnx>=1.14",
        "onnx2torch>=1.5",
        "onnxruntime>=1.17",
        "rotary-embedding-torch>=0.6.1,<0.7",
        "colorama; sys_platform == 'win32'",
    ]
    return [
        _dist(name, version, audio_requirements if name == "audio-separator" else ())
        for name, version in VERSIONS.items()
    ]


def _evaluate(monkeypatch, *, missing=(), broken_imports=(), versions=None, environ=None):
    installed_versions = {**VERSIONS, **(versions or {})}
    for name in missing:
        installed_versions.pop(name, None)
    distributions = [
        dist for dist in _distributions()
        if dist.metadata["Name"] in installed_versions
    ]
    for dist in distributions:
        name = dist.metadata["Name"]
        dist.version = installed_versions[name]

    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda name: installed_versions[name] if name in installed_versions else (_ for _ in ()).throw(
            importlib.metadata.PackageNotFoundError(name)
        ),
    )

    def fake_import(name):
        top = name.split(".", 1)[0]
        distribution = setup.IMPORT_TO_DISTRIBUTION.get(top, top)
        if top in broken_imports or name in broken_imports:
            raise ImportError(f"broken:{name}")
        if distribution not in installed_versions:
            raise ModuleNotFoundError(name)
        return SimpleNamespace()

    monkeypatch.setattr(importlib, "import_module", fake_import)
    return setup.evaluate_main_runtime_dependencies(
        distributions=distributions,
        environ=environ or {"sys_platform": "linux"},
    )


def test_t_p0_01_all_core_and_component_groups_are_independently_ready(monkeypatch):
    report = _evaluate(monkeypatch)

    assert report["ok"] is True
    assert report["errors"] == []
    assert set(report["component_dependencies"]) == {"demucs", "roformer", "foxjoy"}
    assert all(group["ok"] for group in report["component_dependencies"].values())


def test_t_p0_02_missing_roformer_only_distribution_does_not_fail_l1(monkeypatch):
    report = _evaluate(monkeypatch, missing={"rotary-embedding-torch"})

    assert report["ok"] is True
    assert report["component_dependencies"]["roformer"]["ok"] is False
    assert "component_dependency_missing:roformer:rotary-embedding-torch" in report["component_dependencies"]["roformer"]["errors"]
    assert report["component_dependencies"]["demucs"]["ok"] is True
    assert report["component_dependencies"]["foxjoy"]["ok"] is True


def test_t_p0_03_missing_core_distribution_fails_l1(monkeypatch):
    report = _evaluate(monkeypatch, missing={"soundfile"})

    assert report["ok"] is False
    assert "missing_required_distribution:soundfile" in report["errors"]


def test_t_p0_04_any_version_conflict_fails_l1(monkeypatch):
    report = _evaluate(monkeypatch, versions={"numpy": "2.0.0"})

    assert report["ok"] is False
    assert any(error.startswith("conflicting_dependency:") for error in report["errors"])


def test_t_p0_07_group_import_failure_is_l2_and_core_import_failure_is_l1(monkeypatch):
    group = _evaluate(monkeypatch, broken_imports={"beartype"})
    core = _evaluate(monkeypatch, broken_imports={"soundfile"})

    assert group["ok"] is True
    assert group["component_dependencies"]["roformer"]["ok"] is False
    assert core["ok"] is False
    assert any(error.startswith("import_failed:soundfile:") for error in core["errors"])


def test_t_p0_18_declared_roformer_requirement_uses_rule_2_narrowing(monkeypatch):
    report = _evaluate(monkeypatch, missing={"rotary-embedding-torch"})

    assert any("rotary-embedding-torch" in dist.requires[-2] for dist in _distributions() if dist.metadata["Name"] == "audio-separator")
    assert report["ok"] is True
    assert not any(error.startswith("missing_dependency:audio-separator") for error in report["errors"])


def test_t_p0_19_linux_readiness_never_uses_windows_markers(monkeypatch):
    linux = _evaluate(monkeypatch, environ={"sys_platform": "linux"})
    windows = _evaluate(monkeypatch, environ={"sys_platform": "win32"})

    assert linux["ok"] is True
    assert windows["ok"] is False
    assert any("colorama" in error for error in windows["errors"])


def _fixture_distributions(name):
    fixture = json.loads((INTERNAL.parents[2] / "tests/fixtures/runtime_metadata" / name).read_text(encoding="utf-8"))
    return fixture, [
        _dist(row["name"], row["version"], row["requires"])
        for row in fixture["distributions"]
    ]


def _evaluate_fixture(monkeypatch, name, **kwargs):
    fixture, distributions = _fixture_distributions(name)
    versions = {row["name"]: row["version"] for row in fixture["distributions"]}
    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda dist: versions[dist] if dist in versions else (_ for _ in ()).throw(
            importlib.metadata.PackageNotFoundError(dist)
        ),
    )
    return setup.evaluate_main_runtime_dependencies(
        check_imports=False,
        distributions=distributions,
        environ=fixture["marker_environment"],
        **kwargs,
    )


def test_t_p0_17_real_amd_metadata_has_l1_and_all_component_groups_ready(monkeypatch):
    report = _evaluate_fixture(monkeypatch, "amd-main.json")

    assert report["ok"] is True, report["errors"]
    assert all(group["ok"] for group in report["component_dependencies"].values())
    assert len(report["installed_versions"]) == 64


def test_real_nvidia_cuda_metadata_has_no_shared_runtime_conflict(monkeypatch):
    report = _evaluate_fixture(monkeypatch, "nvidia-cuda-main.json", profile="cuda")

    assert report["ok"] is True, report["errors"]
    assert all(group["ok"] for group in report["component_dependencies"].values())
    assert len(report["installed_versions"]) == 81


def test_real_fixture_group_narrowing_does_not_hide_core_transitive_absence(monkeypatch):
    _fixture, distributions = _fixture_distributions("amd-main.json")
    narrowed = [dist for dist in distributions if dist.metadata["Name"] != "pooch"]
    versions = {dist.metadata["Name"]: dist.version for dist in narrowed}
    monkeypatch.setattr(importlib.metadata, "version", lambda name: versions[name])
    report = setup.evaluate_main_runtime_dependencies(
        check_imports=False,
        distributions=narrowed,
        environ={"sys_platform": "linux", "platform_machine": "x86_64", "python_version": "3.12"},
    )

    assert report["ok"] is False
    assert "pooch" in report["missing_packages"]
    assert any(error.startswith("missing_dependency:") for error in report["errors"])
