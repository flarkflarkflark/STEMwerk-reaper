"""LI-03.6, R20/Q36: each ROCm bundle follows one profile of the runtime contract."""
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("packaging")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "scripts/reaper/_internal")]
import build_linux_variant_payload as payload
import build_linux_wheelhouse as builder
import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wc

TORCH = builder.TORCH_REQUIREMENTS


def rocm_variants():
    return {name: spec for name, spec in payload.VARIANT_SPECS.items() if spec["backend"] == "rocm"}


def slug(profile):
    return setup.DRUMSEP_ROCM_PROFILES[profile]["index_url"].rsplit("/", 1)[-1]


def test_every_rocm_profile_of_the_runtime_has_one_bundle():
    used = [spec.get("rocm_profile") or builder.DEFAULT_ROCM_PROFILE for spec in rocm_variants().values()]
    assert sorted(used) == sorted(setup.DRUMSEP_ROCM_PROFILES)


def test_generic_rocm_bundle_is_unchanged():
    spec = payload.VARIANT_SPECS["offline-bundled-rocm-allmodels"]
    assert "rocm_profile" not in spec
    assert builder.wheelhouse_spec(ROOT, "main", "rocm") == builder.SPECS[("main", "rocm")]
    drum = builder.wheelhouse_spec(ROOT, "drumsep", "rocm")
    fixed = builder.SPECS[("drumsep", "rocm")]
    assert sorted(drum.requirements) == sorted(fixed.requirements) and drum.index_url == fixed.index_url
    assert payload.wheelhouse_torch_slug(ROOT, "main", "rocm") is None
    assert payload.wheelhouse_torch_slug(ROOT, "drumsep", "rocm") == "rocm6.4"


@pytest.mark.parametrize("profile", sorted(setup.DRUMSEP_ROCM_PROFILES))
def test_drumsep_wheelhouse_follows_the_profile(profile):
    spec = builder.wheelhouse_spec(ROOT, "drumsep", "rocm", profile)
    contract = setup.DRUMSEP_ROCM_PROFILES[profile]
    assert spec.index_url == contract["index_url"]
    assert {f"{name}=={contract[name]}" for name in TORCH} <= set(spec.requirements)
    assert builder.contract_pins(ROOT, "drumsep", "rocm", profile) == {
        builder.canonicalize_name(line.split("==")[0]): line.split("==")[1]
        for line in setup.drumsep_constraints_text("rocm", profile).splitlines()}


def test_main_torch_is_bundled_only_where_the_bootstrap_fixes_it():
    pins = builder.main_rocm_pins(ROOT, "rocm7.0")
    assert {name: pins[name] for name in TORCH} == setup.drumsep_torch_pins("rocm", "rocm7.0")
    assert (pins["numpy"], pins["onnx"], pins["onnxruntime"]) == ("1.26.4", "1.22.0", "1.29.0")
    assert builder.main_rocm_pins(ROOT, "rocm6.4") == {}
    spec = builder.wheelhouse_spec(ROOT, "main", "rocm", "rocm7.0")
    assert spec.index_url.endswith("/rocm7.0") and not spec.skipped_dependency_names


def test_main_pins_are_read_from_the_bootstrap_and_drift_stops_the_build(tmp_path):
    internal = tmp_path / "scripts/reaper/_internal"
    internal.mkdir(parents=True)
    boot = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").read_text()
    target = internal.parent / "STEMwerk_Bootstrap_Linux.sh"
    target.write_text(boot.replace('echo "onnx==1.22.0"', 'echo "onnx==9.9.9"'))
    assert builder.main_rocm_pins(tmp_path, "rocm7.0")["onnx"] == "9.9.9"
    target.write_text(boot.replace('echo "onnx==1.22.0"', ""))
    with pytest.raises(SystemExit, match="cannot read the main ROCm pins"):
        builder.main_rocm_pins(tmp_path, "rocm7.0")


def test_unknown_or_misplaced_profiles_are_refused():
    with pytest.raises(SystemExit, match="unknown ROCm profile"):
        builder.wheelhouse_spec(ROOT, "main", "rocm", "rocm9.9")
    with pytest.raises(SystemExit, match="needs --backend rocm"):
        builder.wheelhouse_spec(ROOT, "drumsep", "cpu", "rocm7.0")


@pytest.mark.parametrize("variant", sorted(rocm_variants()))
def test_setup_accepts_only_the_bundle_of_its_own_profile(variant, tmp_path):
    spec = payload.VARIANT_SPECS[variant]
    own = slug(spec.get("rocm_profile") or builder.DEFAULT_ROCM_PROFILE)
    (tmp_path / "drumsep-wheels").mkdir()
    (tmp_path / "wheels/main").mkdir(parents=True)
    payload.write_bundle_identity(tmp_path / "bundle-identity.json", ROOT, variant, spec)
    payload.write_manifest(tmp_path / "payload-manifest.txt", tmp_path)
    houses = json.loads((tmp_path / "bundle-identity.json").read_text())["wheelhouses"]
    assert houses["drumsep-wheels"]["torch_slug"] == own
    assert houses["wheels/main"]["torch_slug"] in (own if spec.get("rocm_profile") else None,)
    identity = wc._external_trust_records(tmp_path / "drumsep-wheels")[2]
    for profile in setup.DRUMSEP_ROCM_PROFILES:
        if slug(profile) == own:
            assert wc._check_bundle_identities([identity], slug(profile), None, offline=True) == []
        else:
            with pytest.raises(ValueError, match="wheelcache_bundle_bucket_mismatch:drumsep-wheels"):
                wc._check_bundle_identities([identity], slug(profile), None, offline=False)


def test_payload_builder_passes_the_profile_to_both_wheelhouses(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(payload.subprocess, "run", lambda cmd, check: calls.append(cmd))
    payload.build_wheelhouse(ROOT, "drumsep", "rocm", tmp_path, "rocm7.0")
    payload.build_wheelhouse(ROOT, "drumsep", "rocm", tmp_path)
    assert calls[0][-2:] == ["--rocm-profile", "rocm7.0"] and "--rocm-profile" not in calls[1]


def test_triton_comes_from_the_torch_index():
    assert builder.uses_torch_index("triton-rocm==3.6.0") and builder.uses_torch_index("pytorch-triton-rocm==3.5.1")


def _wheel(directory, name, version, tag="py3-none-any", requires=()):
    dist = f"{name.replace('-', '_')}-{version}"
    with zipfile.ZipFile(directory / f"{dist}-{tag}.whl", "w") as zf:
        zf.writestr(f"{dist}.dist-info/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
                    + "".join(f"Requires-Dist: {req}\n" for req in requires))
        zf.writestr(f"{dist}.dist-info/WHEEL", f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n")


@pytest.mark.skipif(subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode != 0,
                    reason="needs pip")
def test_step_check_accepts_linux_wheels_and_names_the_failing_step(tmp_path):
    house = tmp_path / "main"
    house.mkdir()
    for tool in ("pip", "setuptools", "wheel"):
        _wheel(house, tool, "99.0")
    _wheel(house, "triton-rocm", "3.6.0", "cp312-cp312-linux_x86_64")
    _wheel(house, "torch", "2.10.0+rocm7.0", "cp312-cp312-manylinux_2_28_x86_64", ["triton-rocm==3.6.0"])
    steps = [("tools", ["pip", "setuptools", "wheel"], []), ("torch stack", ["torch==2.10.0+rocm7.0"], [])]
    builder.verify_steps(house, {}, lambda c: steps)
    with pytest.raises(SystemExit, match="does not resolve the audio step"):
        builder.verify_steps(house, {}, lambda c: [("audio", ["audio-separator==0.23.0"], c)])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["main"]


def test_rebuild_script_knows_every_variant_and_skips_the_deb_for_rocm():
    script = (ROOT / "installer/linux/rebuild_linux_artifacts.sh").read_text()
    matrix = script.split("variants=(\n", 1)[1].split(")", 1)[0].split()
    assert set(matrix) == {"online-minimal", *payload.VARIANT_SPECS}
    body = re.search(r"^variant_suffix\(\) \{.*?^\}", script, re.M | re.S).group()
    suffixes = [subprocess.run(["bash", "-c", f"{body}\nvariant_suffix {name}"], capture_output=True, text=True,
                               check=True).stdout for name in matrix]
    assert len(set(suffixes)) == len(matrix)
    for name in rocm_variants():
        assert f'"$variant" == "{name}" ]]; then\n    skip_deb=1' in script


@pytest.mark.parametrize("bundled", [True, False])
@pytest.mark.parametrize("mode", ["rocm", "cpu"])
def test_drumsep_torch_step_uses_the_bundle_for_every_backend(tmp_path, mode, bundled):
    boot = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").read_text()
    body = re.search(r"^prepare_drumsep_torch_wheelcache\(\) \{.*?^\}", boot, re.M | re.S).group()
    house = tmp_path / "bundle/drumsep-wheels"
    if bundled:
        house.mkdir(parents=True)
    python = tmp_path / "python"
    python.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/args"\necho "{tmp_path}"\n')
    python.chmod(0o755)
    script = f"""set -eu
wheelcache_pip_available() {{ true; }}
stemwerk_wheelcache_dir() {{ echo cache; }}
log_step() {{ :; }}
SCRIPT_DIR=scripts; LOG_FILE={tmp_path}/log; BUNDLED_PAYLOAD_DIR={tmp_path}/bundle
DRUMSEP_ACTIVE_ROCM_TORCH_VERSION=1; DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION=2; DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION=3
DRUMSEP_TORCH_VERSION=1; DRUMSEP_TORCHVISION_VERSION=2
{body}
prepare_drumsep_torch_wheelcache {mode} {python} https://example.invalid/whl
"""
    subprocess.run(["sh", "-c", script], check=True)
    args = (tmp_path / "args").read_text().splitlines()
    pip_args = args[args.index("--") + 1:]
    expected = ["--find-links", str(house)] if bundled else []
    assert pip_args[:pip_args.index("--index-url")] == expected
