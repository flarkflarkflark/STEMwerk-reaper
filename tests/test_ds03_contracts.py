"""DS-03 provisioning contract regression matrix.

Contract-level tests for the third remediation round: the verified artifact
boundary, backend/constraint authority, terminal failures, ROCm profile and
device policy, and bundle identity. Real-pip adversarial and full production
bootstrap qualification evidence is produced by the qualification harnesses.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import types
from unittest.mock import patch
import zipfile

import pytest

from tests.ds03_support import (
    BOOT, DRUMSEP_CONTRACT_FUNCTIONS, ROOT, bootstrap_constants, clean_python, contract_delegating_python,
    shell_function,
)

INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup  # noqa: E402
import stemwerk_wheel_cache as wc  # noqa: E402

ABI, PLAT = "cp312", "linux_x86_64"


def make_wheel(directory: Path, name: str, version: str = "1.0", requires=(), *, tag="py3-none-any") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    dist = name.replace("-", "_")
    path = directory / f"{dist}-{version}-{tag}.whl"
    py, abi, plat = tag.split("-")
    tags = "".join(f"Tag: {p}-{a}-{x}\n" for p in py.split(".") for a in abi.split(".") for x in plat.split("."))
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{dist}-{version}.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\n" + tags)
        zf.writestr(f"{dist}-{version}.dist-info/METADATA",
                    f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
                    + "".join(f"Requires-Dist: {r}\n" for r in requires))
        zf.writestr(f"{dist}/__init__.py", "")
    return path


# ---------------------------------------------------------------------------
# DS-03A: validated identity and dependency policy (DS02-R03, DS02-R04)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("requires,abi,plat,extras,expected", [
    (("NVIDIA.CUDNN_CU12==9",), ABI, PLAT, (), False),
    (('nvidia-cudnn-cu12; python_version >= "3.14"',), "cp314", PLAT, (), False),
    (('nvidia-cudnn-cu12; python_version >= "3.14"',), ABI, PLAT, (), True),
    (("nvidia-cudnn-cu12",), ABI, "darwin_arm64", (), False),
    (('nvidia-cudnn-cu12; extra == "gpu"',), ABI, PLAT, (), True),
    (('nvidia-cudnn-cu12; extra == "gpu"',), ABI, PLAT, ("gpu",), False),
    (("six @ https://example.invalid/six.whl",), ABI, PLAT, (), False),
    (("???",), ABI, PLAT, (), False),
    (('six; bogus_marker == "1"',), ABI, PLAT, (), False),
])
def test_requires_dist_policy_is_target_and_extras_aware(requires, abi, plat, extras, expected):
    assert wc._requires_dist_compatible(requires, "pypi", plat, expected_abi=abi, extras=extras) is expected


def test_strict_metadata_rejects_ambiguous_and_mismatched_wheels(tmp_path):
    good = make_wheel(tmp_path / "good", "audit-root")
    assert wc._read_wheel_archive_metadata(good)["name"] == "audit-root"
    for label, mutate in {
        "two-dist-info": lambda z: z.writestr("other-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: other\nVersion: 1.0\n"),
        "duplicate-name-header": None,
    }.items():
        path = make_wheel(tmp_path / label, "audit-root")
        if mutate:
            with zipfile.ZipFile(path, "a") as zf:
                mutate(zf)
        else:
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("audit_root-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nTag: py3-none-any\n")
                zf.writestr("audit_root-1.0.dist-info/METADATA",
                            "Metadata-Version: 2.1\nName: audit-root\nName: other\nVersion: 1.0\n")
        assert wc._read_wheel_archive_metadata(path) is None, label
    tags = tmp_path / "tags" / "audit_root-1.0-py3-none-any.whl"
    tags.parent.mkdir()
    with zipfile.ZipFile(tags, "w") as zf:
        zf.writestr("audit_root-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nTag: cp312-cp312-manylinux_2_28_x86_64\n")
        zf.writestr("audit_root-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: audit-root\nVersion: 1.0\n")
    assert wc._read_wheel_archive_metadata(tags) is None


def test_constraint_files_are_strict_and_snapshot_bound(tmp_path):
    for text, reason in (
        ("--find-links /tmp/x\nsix==1.0\n", "option_line"),
        ("six @ https://example.invalid/six.whl\n", "direct_reference"),
        ("six[extra]==1.0\n", "extras"),
        ("this is not a requirement\n", "malformed_line"),
    ):
        with pytest.raises(ValueError, match=f"wheelcache_constraints_invalid:{reason}"):
            wc._parse_constraint_text(text)
    with pytest.raises(ValueError, match="conflicting_pin:six"):
        wc._exact_pins(wc._parse_constraint_text("six==1.0\nsix==2.0\n"), wc._marker_environment_for(ABI, PLAT))
    good = tmp_path / "c.txt"
    good.write_text("six==1.0\n")
    stage = tmp_path / "stage"
    stage.mkdir()
    staged, data = wc._stage_constraints(good, stage, hashlib.sha256(b"six==1.0\n").hexdigest())
    good.write_text("six==9.9\n")
    assert staged.read_bytes() == data == b"six==1.0\n"
    with pytest.raises(ValueError, match="wheelcache_constraints_digest_mismatch"):
        wc._stage_constraints(good, tmp_path, hashlib.sha256(b"six==1.0\n").hexdigest())
    with pytest.raises(ValueError, match="wheelcache_constraints_missing"):
        wc._parse_exact_constraints(tmp_path / "absent.txt", ABI, PLAT)


def test_drumsep_constraints_have_one_authoritative_source():
    text = setup.drumsep_constraints_text("cpu")
    pins = dict(line.split("==", 1) for line in text.splitlines())
    assert pins == {**setup.DRUMSEP_CPU_TORCH_PINS, **setup.DRUMSEP_MDXC_PINS}
    rocm = dict(line.split("==", 1) for line in setup.drumsep_constraints_text("rocm", "rocm6.4").splitlines())
    assert rocm["torch"] == setup.DRUMSEP_ROCM_PROFILES["rocm6.4"]["torch"] and "+cpu" not in str(rocm)
    with pytest.raises(ValueError, match="drumsep_profile_unknown"):
        setup.drumsep_torch_pins("rocm", None)
    boot = BOOT.read_text()
    assert "printf \"beartype==0.18.5\\n\"" not in boot and '"einops==0.8.2"' not in boot


def test_incomplete_or_stale_constraints_refuse_mdxc_installation(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    calls = tmp_path / "calls"
    fake_py = contract_delegating_python(tmp_path / "py", clean_python(tmp_path), calls)
    fns = "\n".join(shell_function(n) for n in DRUMSEP_CONTRACT_FUNCTIONS)
    script = f"""set -u
SCRIPT_DIR={str(ROOT / 'scripts/reaper')!r}
RUNTIME_BASE={str(base)!r}
LOG_FILE={str(tmp_path / 'boot.log')!r}
{bootstrap_constants()}
pip_install_with_scope() {{ echo "PIP $*" >> {str(calls)!r}; return 0; }}
{fns}
write_drumsep_pip_constraints {str(fake_py)!r} cpu || exit 7
printf 'numba==0.65.1\\n' > "${{DRUMSEP_CONSTRAINTS_FILE}}"
if install_drumsep_mdxc_packages {str(fake_py)!r}; then echo PARTIAL_ACCEPTED; exit 8; fi
write_drumsep_pip_constraints {str(fake_py)!r} cpu || exit 7
DRUMSEP_CONSTRAINTS_SHA256="$(printf '%064d' 0)"
if install_drumsep_mdxc_packages {str(fake_py)!r}; then echo STALE_ACCEPTED; exit 9; fi
"""
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "PIP" not in calls.read_text()
    assert (tmp_path / "boot.log").read_text().count("drumsep_constraints_invalid") == 2


# ---------------------------------------------------------------------------
# DS-03B: exclusive verified artifact boundary (DS02-R01, DS02-R02, DS02-R08, DS02-R09)
# ---------------------------------------------------------------------------

def test_every_resolver_subprocess_is_config_and_environment_isolated(monkeypatch):
    monkeypatch.setenv("PIP_FIND_LINKS", "/raw")
    monkeypatch.setenv("PIP_INDEX_URL", "file:///raw")
    monkeypatch.setenv("PYTHONPATH", "/shadow")
    env = wc._isolated_pip_env()
    assert env["PIP_CONFIG_FILE"] == os.devnull
    assert "PIP_FIND_LINKS" not in env and "PIP_INDEX_URL" not in env and "PYTHONPATH" not in env
    cmd = wc._pip("py", "install", "x")
    assert cmd[:6] == ["py", "-m", "pip", "install", "--isolated", "--disable-pip-version-check"]


def test_closure_validation_rejects_direct_foreign_and_unrecorded_sources(tmp_path):
    stage = tmp_path / "stage"
    whl = make_wheel(stage, "audit-root")
    staged = {whl.name: {"path": whl, "pkg": "audit-root", "version": "1.0", "slug": "pypi", "from_cache": True,
                         "sha256": hashlib.sha256(whl.read_bytes()).hexdigest(),
                         "metadata": wc._read_wheel_archive_metadata(whl)}}
    item = {"download_info": {"url": whl.as_uri()}, "is_direct": False,
            "metadata": {"name": "audit-root", "version": "1.0"}}
    env = wc._marker_environment_for(ABI, PLAT)
    kwargs = dict(expected_abi=ABI, expected_platform=PLAT, target_env=env)
    assert wc._validate_closure({"install": [item]}, stage, staged, **kwargs)[0]["file"] == whl.name
    for bad, reason in (
        ({**item, "is_direct": True}, "direct_reference_rejected"),
        ({**item, "download_info": {"url": (tmp_path / whl.name).as_uri()}}, "unverified_source"),
        ({**item, "download_info": {"url": "https://example.invalid/" + whl.name}}, "unverified_source"),
        ({**item, "download_info": {"url": whl.as_uri(), "archive_info": {"hashes": {"sha256": "0" * 64}}}},
         "closure_digest_mismatch"),
        ({**item, "metadata": {"name": "audit-root", "version": "2.0"}}, "closure_identity_mismatch"),
    ):
        with pytest.raises(ValueError, match=reason):
            wc._validate_closure({"install": [bad]}, stage, staged, **kwargs)


def test_only_the_declared_torch_profile_sibling_is_admitted(tmp_path):
    cache = tmp_path / "cache"
    primary = wc.bucket_dir(cache, ABI, PLAT, "pypi")
    primary.mkdir(parents=True)
    legacy = wc.bucket_dir(cache, ABI, PLAT, "pypi.org-legacy")
    legacy.mkdir(parents=True)
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(ValueError, match="wheelcache_sibling_unauthorized:pypi.org-legacy"):
        wc._stage_verified_sources(stage, primary, [legacy], ABI, PLAT, "pypi", torch_bucket="cpu")
    assert wc._stage_verified_sources(stage, primary, [legacy], ABI, PLAT, "pypi",
                                      torch_bucket="pypi.org-legacy")["wheels"] == {}
    with pytest.raises(ValueError, match="wheelcache_sibling_unauthorized:pypi"):
        wc.cache_and_install(sys.executable, cache, ["six==1.0"], torch_bucket="pypi", offline=True)


def test_external_trust_anchors_precedence_and_conflicts(tmp_path):
    payload = tmp_path / "payload"
    house = payload / "drumsep-wheels"
    a = make_wheel(house, "audit-a")
    b = make_wheel(house, "audit-b")
    sha_a = hashlib.sha256(a.read_bytes()).hexdigest()
    (payload / "payload-manifest.txt").write_text(
        "# relpath\tsize_bytes\tsha256\n"
        f"drumsep-wheels/{a.name}\t{a.stat().st_size}\t{sha_a}\n"
        f"drumsep-wheels/{b.name}\t{b.stat().st_size}\t{'1' * 64}\n"
        f"drumsep-wheels/{b.name}\t{b.stat().st_size}\t{'2' * 64}\n"
        "malformed row\n")
    wc.meta_path_for(b).write_text("[]")
    (house / "SHA256SUMS").write_text(f"{hashlib.sha256(b.read_bytes()).hexdigest()}  {b.name}\n")
    digests, conflicts, identity = wc._external_trust_records(house)
    assert digests == {a.name: (sha_a, a.stat().st_size)}
    assert b.name in conflicts and identity is None


def test_bundle_identity_mismatch_is_fatal_offline_and_reported_online(capsys):
    ident = [{"wheelhouse": "drumsep-wheels", "backend": "cpu", "torch_slug": "cpu"}]
    assert wc._check_bundle_identities(ident, "cpu", None, offline=True) == []
    assert wc._check_bundle_identities(ident, "pypi", None, offline=True) == []
    with pytest.raises(ValueError, match="wheelcache_bundle_bucket_mismatch:drumsep-wheels:cpu:rocm6.4"):
        wc._check_bundle_identities(ident, "rocm6.4", None, offline=True)
    assert wc._check_bundle_identities(ident, "pypi", "cu128", offline=False)
    assert "wheelcache_bundle_bucket_mismatch" in capsys.readouterr().err


def test_linux_variant_builder_declares_authenticated_bundle_identity(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import build_linux_variant_payload as builder
    for variant, spec in builder.VARIANT_SPECS.items():
        out = tmp_path / variant
        out.mkdir()
        builder.write_bundle_identity(out / "bundle-identity.json", ROOT, variant, spec)
        builder.write_manifest(out / "payload-manifest.txt", out)
        identity = json.loads((out / "bundle-identity.json").read_text())
        houses = identity["wheelhouses"]
        if spec["include_drumsep"]:
            expected = {"cpu": "cpu", "cuda": "cu128", "rocm": spec.get("rocm_profile", "rocm6.4")}[spec["backend"]]
            assert houses["drumsep-wheels"]["torch_slug"] == expected
        (out / "drumsep-wheels").mkdir(exist_ok=True)
        (out / "wheels/main").mkdir(parents=True, exist_ok=True)
        builder.write_manifest(out / "payload-manifest.txt", out)
        house = "drumsep-wheels" if spec["include_drumsep"] else "wheels/main"
        assert wc._external_trust_records(out / house)[2]["torch_slug"] == houses[house]["torch_slug"]
    assert builder.drumsep_backend_for("cuda") == "cuda"
    assert builder.wheelhouse_torch_slug(ROOT, "main", "rocm") is None


@pytest.mark.parametrize("spec,candidate,expected", [
    ("torch==2.5.1", "2.5.1+cpu", True),
    ("torch==2.5.1+cpu", "2.5.1+cu128", False),
    ("torch==2.5.1+cpu", "2.5.1+cpu", True),
    ("torch>=2.5", "2.6.0+cpu", True),
])
def test_public_pins_match_local_tagged_artifacts_like_pip(spec, candidate, expected):
    staged = {"x": {"pkg": "torch", "version": candidate, "size": 1}}
    assert wc.specs_satisfied_by_wheels([spec], staged)[0] is expected


def test_bundled_main_guard_admits_local_tags_for_public_pins(tmp_path):
    house = tmp_path / "wheels/main"
    house.mkdir(parents=True)
    for name, ver in (("torch", "2.5.1+cpu"), ("torchvision", "0.20.1+cpu"), ("torchaudio", "2.5.1+cpu")):
        (house / f"{name}-{ver}-cp312-cp312-linux_x86_64.whl").touch()
    script = f"""set -u
BUNDLED_PAYLOAD_DIR={str(tmp_path)!r}
PINNED_TORCH_VERSION=2.5.1
PINNED_TORCHVISION_VERSION=0.20.1
PINNED_TORCHAUDIO_VERSION=2.5.1
{shell_function('bundled_main_wheelhouse_dir')}
{shell_function('bundled_main_wheel_present')}
{shell_function('bundled_main_has_required_torch_stack')}
bundled_main_has_required_torch_stack && echo PUBLIC_OK
ACTIVE_TORCH_VERSION=2.5.1+cu128
bundled_main_has_required_torch_stack || echo LOCAL_MISMATCH_REJECTED
"""
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout
    assert "PUBLIC_OK" in out and "LOCAL_MISMATCH_REJECTED" in out
    torch_fn = shell_function("install_linux_torch_stack")
    # DS-05: one invocation per route (offline preflight, managed, direct), each with the route's explicit index.
    assert torch_fn.count('--index-url "${_route_index}"') == 3 and '"${VENV_PY}" -m pip install' not in torch_fn


def test_no_direct_unisolated_pip_install_in_linux_bootstrap():
    boot = BOOT.read_text()
    assert not re.findall(r'-m pip install(?! --isolated)', boot.replace('"${_ip_cmd}"', "")), \
        "every Linux bootstrap pip install goes through the helper or isolated_pip"
    assert 'pip_install_with_scope main "${VENV_PY}" --no-deps "${diffq_wheel}"' in boot


def test_locks_are_taken_in_one_global_order(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    order = []
    real = wc._lock_one

    def spy(path, *, exclusive):
        order.append((path.name, exclusive))
        return real(path, exclusive=exclusive)

    with patch.object(wc, "_lock_one", side_effect=spy):
        with wc._bucket_locks(b, [a]):
            pass
        with wc._bucket_locks(a, [b]):
            pass
    assert order == [("a", False), ("b", True), ("a", True), ("b", False)]


# ---------------------------------------------------------------------------
# DS-03C: terminal failures and repair state machine (DS02-R05)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cpu_reason,rocm_reason,expected", [
    ("model_integrity_failed", "pip_check_failed", "model_integrity_failed"),
    ("pip_check_failed", "model_integrity_failed", "model_integrity_failed"),
    ("model_load_failed", "model_integrity_failed", "model_integrity_failed"),
    ("model_missing", "pip_check_failed", "model_missing"),
])
def test_terminal_verdict_from_any_source_blocks_runtime_repair(tmp_path, cpu_reason, rocm_reason, expected):
    for name in (".venv-drumsep", ".venv-drumsep-rocm"):
        py = tmp_path / name / "bin/python"
        py.parent.mkdir(parents=True)
        py.touch()
    calls = []
    reasons = {"cpu": cpu_reason, "rocm": rocm_reason}

    def boot(base, cache, mode, backend, *, drum_source=None, verify_cpu=False):
        calls.append(mode)
        if mode == "drumsep-verify-only":
            raise ValueError(reasons[drum_source])
        raise AssertionError("runtime repair started after a terminal verdict")

    receipts = {}
    with patch.object(setup, "bootstrap", side_effect=boot), patch.object(setup, "drum_identity", return_value="a" * 64):
        for verify_only in (False, True):
            calls.clear()
            with pytest.raises(ValueError, match=expected):
                setup.ensure_drum_runtime(tmp_path, tmp_path / "models", "cpu", receipts, lambda e: None,
                                          verify_only=verify_only)
            assert calls == ["drumsep-verify-only", "drumsep-verify-only"]
    assert receipts["cpu"]["terminal"] is True


def test_repairable_failures_still_reach_repair(tmp_path):
    py = tmp_path / ".venv-drumsep/bin/python"
    py.parent.mkdir(parents=True)
    py.touch()
    calls = []

    def boot(base, cache, mode, backend, *, drum_source=None, verify_cpu=False):
        calls.append(mode)
        if mode == "drumsep-verify-only":
            raise ValueError("pip_check_failed")

    with patch.object(setup, "bootstrap", side_effect=boot), patch.object(setup, "drum_identity", return_value="a" * 64):
        setup.ensure_drum_runtime(tmp_path, tmp_path / "models", "cpu", {}, lambda e: None, verify_only=False)
    assert calls == ["drumsep-verify-only", "drumsep-runtime"]


def test_unavailable_identity_never_verifies(tmp_path):
    py = setup.drum_python(tmp_path, "cpu")
    py.parent.mkdir(parents=True)
    py.touch()
    state = {"drum_verification": {"cpu": {"status": "ok", "source": "cpu", "identity": None}}}
    with patch.object(setup, "drum_identity", return_value=None):
        assert setup.verified_drum_source(tmp_path, tmp_path, state, "cpu") == (None, "runtime_changed")


def _shell_installer(tmp_path, source, verdict, torch_healthy):
    calls = tmp_path / "calls"
    base = tmp_path / "base"
    venv = ".venv-drumsep-rocm" if source == "rocm" else ".venv-drumsep"
    py = base / venv / "bin/python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 0\n")
    py.chmod(0o755)
    sentinel = base / venv / "torch_sentinel"
    sentinel.write_text("torch")
    fn = "install_drumsep_rocm_runtime" if source == "rocm" else "install_drumsep_runtime"
    fns = "\n".join(shell_function(n) for n in (
        fn, "drumsep_existing_runtime_verdict", "drumsep_verdict_is_terminal",
    ))
    script = f"""set -u
RUNTIME_BASE={str(base)!r}
TMPDIR={str(tmp_path)!r}
log_stage() {{ :; }}
log_step() {{ echo "STEP $*" >> {str(calls)!r}; }}
drumsep_log_file() {{ echo {str(tmp_path / 'log')!r}; }}
drumsep_rocm_log_file() {{ echo {str(tmp_path / 'log')!r}; }}
drumsep_runtime_python() {{ echo {str(py)!r}; }}
drumsep_rocm_runtime_python() {{ echo {str(py)!r}; }}
select_drumsep_rocm_torch_stack() {{ DRUMSEP_ACTIVE_ROCM_TORCH_INDEX_URL=https://download.pytorch.org/whl/rocm7.0; DRUMSEP_ACTIVE_ROCM_STACK_POLICY=rocm7_gfx1201_align_main_runtime; }}
verify_drumsep_runtime() {{ printf '%s\\n' {verdict} > "${{DRUMSEP_VERIFY_RC_FILE:-/dev/null}}"; [ {verdict} -eq 0 ]; }}
verify_drumsep_rocm_runtime() {{ printf '%s\\n' {verdict} > "${{DRUMSEP_VERIFY_RC_FILE:-/dev/null}}"; [ {verdict} -eq 0 ]; }}
verify_drumsep_cpu_torch_stack() {{ {'return 0' if torch_healthy else 'return 1'}; }}
verify_drumsep_rocm_torch_stack() {{ {'return 0' if torch_healthy else 'return 1'}; }}
repair_drumsep_packages_preserving_torch() {{ echo "REPAIR $1" >> {str(calls)!r}; }}
drumsep_assets_or_fail() {{ :; }}
clear_drumsep_substep_state() {{ :; }}
set_drumsep_substep_progress() {{ :; }}
set_progress() {{ :; }}
drumsep_rocm_disk_preflight() {{ echo "REBUILD" >> {str(calls)!r}; return 1; }}
write_drumsep_state() {{ :; }}
write_drumsep_rocm_state() {{ :; }}
PYTHON=/bin/false
{fns}
{fn}
"""
    rc = subprocess.run(["bash", "-c", script], capture_output=True, text=True).returncode
    if source == "cpu" and not torch_healthy:
        pass
    text = calls.read_text() if calls.exists() else ""
    return rc, text, sentinel.exists()


@pytest.mark.parametrize("source", ["cpu", "rocm"])
@pytest.mark.parametrize("verdict", [3, 4])
def test_shell_terminal_verdicts_never_repair_or_rebuild(tmp_path, source, verdict):
    rc, calls, sentinel = _shell_installer(tmp_path, source, verdict, torch_healthy=True)
    assert rc == 1 and "REPAIR" not in calls and "REBUILD" not in calls and sentinel
    assert f"drumsep_terminal_verdict={verdict}" in calls


@pytest.mark.parametrize("source", ["cpu", "rocm"])
def test_shell_healthy_runtime_is_untouched_and_damaged_packages_repair_torch_preserving(tmp_path, source):
    rc, calls, sentinel = _shell_installer(tmp_path / "healthy", source, 0, torch_healthy=True)
    assert rc == 0 and "REPAIR" not in calls and "REBUILD" not in calls
    rc, calls, sentinel = _shell_installer(tmp_path / "damaged", source, 5, torch_healthy=True)
    assert f"REPAIR {source}" in calls and "REBUILD" not in calls and sentinel


# ---------------------------------------------------------------------------
# DS-03D: unified ROCm profile and device policy (DS02-R06)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("profile,hip,ok", [
    ("rocm6.4", "6.4.43484", True),
    ("rocm6.4", "6.4.43484-1f2e3d", True),
    ("rocm6.4", "6.40.0", False),
    ("rocm6.4", "6.4", False),
    ("rocm6.4", "6.5.0", False),
    ("rocm7.0", "7.0.51831", True),
    ("rocm7.0", "7.0.0", False),
    ("rocm7.0", "7.0.51831-x", False),
])
def test_hip_identity_matching_is_exact_series_or_exact_build(profile, hip, ok):
    spec = setup.DRUMSEP_ROCM_PROFILES[profile]
    assert setup._rocm_profile_matches(spec, spec["torch"], spec["torchvision"], spec["torchaudio"], hip, None) is ok
    # CPU-via-ROCm no longer widens HIP acceptance.
    assert setup._rocm_profile_matches(spec, spec["torch"], spec["torchvision"], spec["torchaudio"], hip, None,
                                       allow_any_hip=True) is ok


def _pyverify(profile, hip, policy, *, modular="", image="AMD Radeon", supported=False, backend="rocm", runtime=""):
    source = ROOT / "scripts/reaper"
    body = re.search(r"<<'PYVERIFY'\n(.*?)\nPYVERIFY", BOOT.read_text(), re.S).group(1).partition(
        "\ntry:\n    if not Path(models).is_dir():")[0]
    spec = setup.DRUMSEP_ROCM_PROFILES[profile]
    torch = types.ModuleType("torch")
    torch.__version__ = spec["torch"]
    torch.version = types.SimpleNamespace(hip=hip, cuda=None)
    torch.cuda = types.SimpleNamespace(is_available=lambda: True, device_count=lambda: 1,
                                       get_device_name=lambda _i: image, current_device=lambda: 0)
    torch.device = str
    tv = types.SimpleNamespace(__version__=spec["torchvision"])
    ta = types.SimpleNamespace(__version__=spec["torchaudio"])
    devices = types.SimpleNamespace(has_rocm_gfx_override=lambda: False,
                                    discover_hip_devices=lambda: (None, [object()], ["gfx1201"]),
                                    rocm_usable_adapters=lambda *_: [0] if supported else [])
    versions = {**setup.DRUMSEP_MDXC_PINS, "torch": spec["torch"], "torchvision": spec["torchvision"],
                "torchaudio": spec["torchaudio"]}
    legacy, rx = setup.DRUMSEP_ROCM_PROFILES["rocm6.4"], setup.DRUMSEP_ROCM_PROFILES["rocm7.0"]
    argv = ["python", str(source), "/tmp/unused-models", backend, "rocm", modular,
            *(versions[k] for k in ("audio-separator", "numpy", "onnxruntime", "onnx", "onnx2torch", "numba")),
            "2.12.0", legacy["torch"], rx["torch"], policy,
            legacy["torchvision"], legacy["torchaudio"], legacy["index_url"],
            rx["torchvision"], rx["torchaudio"], rx["index_url"], runtime]
    with (
        patch.dict(sys.modules, {n: types.ModuleType(n) for n in ("numpy", "onnxruntime", "onnx", "onnx2torch")}),
        patch.dict(sys.modules, {"torch": torch, "torchvision": tv, "torchaudio": ta,
                                "audio_separator.separator": types.SimpleNamespace(Separator=object),
                                "stemwerk_drumsep_process": types.SimpleNamespace(
                                    DirectDemixValidationError=Exception, _apply_separator_requested_device=None,
                                    load_verified_drumsep_model=None),
                                "stemwerk_core": types.SimpleNamespace(devices=devices)}),
        patch.object(importlib.metadata, "version", side_effect=lambda name: versions[name]),
        patch.object(setup, "evaluate_drumsep_runtime_dependencies",
                     side_effect=lambda **kw: {"ok": setup._rocm_profile_matches(
                         setup.DRUMSEP_ROCM_PROFILES[kw["rocm_profile"]], spec["torch"], spec["torchvision"],
                         spec["torchaudio"], hip, None) if kw.get("rocm_profile") else True, "errors": ["x"]}),
        patch.object(sys, "argv", argv),
    ):
        try:
            exec(compile(body, "production PYVERIFY pre-model", "exec"), {})
        except SystemExit as exc:
            return exc.code
    return 0


@pytest.mark.parametrize("profile,hip,policy,kwargs,expected", [
    ("rocm6.4", "6.4.43484", "rocm6_4_default", {}, 0),
    ("rocm6.4", "6.4.43484", "", {}, 0),
    ("rocm6.4", "6.40.0", "rocm6_4_default", {}, 1),
    ("rocm6.4", "6.40.0", "", {}, 1),
    ("rocm7.0", "7.0.51831", "rocm7_gfx1201_align_main_runtime", {"modular": "rocm", "supported": True}, 0),
    ("rocm7.0", "7.0.51831", "", {"image": "AMD Radeon RX 6800"}, 1),
    ("rocm7.0", "7.0.51831", "rocm7_gfx1201_align_main_runtime", {"image": "AMD Radeon RX 6800"}, 1),
    ("rocm7.0", "7.0.51831", "", {"supported": True}, 0),
    ("rocm7.0", "7.0.0", "", {"supported": True}, 1),
    ("rocm6.4", "6.4.43484", "", {"modular": "rocm"}, 1),
    # Setup's runtime for AMD cards outside the RX 9070 series.
    ("rocm6.4", "6.4.43484", "", {"modular": "rocm", "runtime": "rocm7", "supported": True}, 0),
    ("rocm6.4", "6.4.43484", "", {"modular": "rocm", "runtime": "rocm7"}, 1),
    ("rocm7.0", "7.0.51831", "", {"modular": "rocm", "runtime": "rocm7", "supported": True}, 0),
    ("rocm7.0", "7.0.0", "", {"backend": "cpu"}, 1),
    ("rocm6.4", "6.4.43484", "", {"backend": "cpu"}, 0),
])
def test_native_verifier_rocm_profile_and_device_policy(profile, hip, policy, kwargs, expected):
    assert _pyverify(profile, hip, policy, **kwargs) == expected


def test_shell_rocm_selector_fails_closed_on_profile_drift(tmp_path):
    def run(extra):
        script = f"""set -u
SCRIPT_DIR={str(ROOT / 'scripts/reaper')!r}
PYTHON={str(clean_python(tmp_path))!r}
{bootstrap_constants()}
{extra}
main_runtime_python() {{ echo /nonexistent; }}
log_step() {{ echo "$*"; }}
{shell_function('select_drumsep_rocm_torch_stack')}
select_drumsep_rocm_torch_stack && echo "SELECTED $DRUMSEP_ACTIVE_ROCM_STACK_POLICY"
"""
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout
    assert "SELECTED rocm6_4_default" in run("")
    drift = run('DRUMSEP_ROCM7_GFX1201_TORCHVISION_VERSION="0.24.0+rocm7.0"')
    assert "drumsep_rocm_profile_contract_mismatch" in drift and "SELECTED" not in drift


# ---------------------------------------------------------------------------
# Normal Stems preservation and CPU/accelerator coexistence
# ---------------------------------------------------------------------------

def test_cpu_drumsep_and_cuda_normal_stems_buckets_coexist(tmp_path):
    cache = tmp_path / "cache"
    for slug, name, ver in (("cpu", "torch", "2.12.0+cpu"), ("cu128", "torch", "2.10.0+cu128")):
        bucket = wc.bucket_dir(cache, ABI, PLAT, slug)
        bucket.mkdir(parents=True)
        stage = tmp_path / f"s-{slug}"
        make_wheel(stage, name, ver, tag="cp312-cp312-manylinux_2_28_x86_64")
        wc.promote_downloaded_wheels(stage, bucket, ABI, PLAT, slug)
    stage = tmp_path / "vstage"
    stage.mkdir()
    pypi = wc.bucket_dir(cache, ABI, PLAT, "pypi")
    pypi.mkdir(parents=True, exist_ok=True)
    got = wc._stage_verified_sources(stage, pypi, [wc.bucket_dir(cache, ABI, PLAT, "cpu")], ABI, PLAT, "pypi",
                                     torch_bucket="cpu")["wheels"]
    assert list(got) == ["torch-2.12.0+cpu-cp312-cp312-manylinux_2_28_x86_64.whl"]
    with pytest.raises(ValueError, match="sibling_unauthorized:cu128"):
        wc._stage_verified_sources(stage, pypi, [wc.bucket_dir(cache, ABI, PLAT, "cu128")], ABI, PLAT, "pypi",
                                   torch_bucket="cpu")


def test_inspect_and_plan_inventory_remain_metadata_only(tmp_path):
    cache = tmp_path / "cache"
    stage = tmp_path / "s"
    make_wheel(stage, "six", "1.17.0")
    wc.bucket_dir(cache, ABI, PLAT, "pypi").mkdir(parents=True)
    wc.promote_downloaded_wheels(stage, wc.bucket_dir(cache, ABI, PLAT, "pypi"), ABI, PLAT, "pypi")
    before = sorted((p.relative_to(cache).as_posix(), p.stat().st_mtime_ns) for p in cache.rglob("*"))
    with patch.object(wc, "_sha256_file", side_effect=AssertionError("Inspect must not hash")), \
         patch.object(wc.zipfile, "ZipFile", side_effect=AssertionError("Inspect must not open archives")):
        summary = wc.inspect_wheelcache_summary(cache, "Linux", "x86_64", "cpu", {})
    assert summary["buckets"]["pypi"]["wheel_count"] == 1
    assert sorted((p.relative_to(cache).as_posix(), p.stat().st_mtime_ns) for p in cache.rglob("*")) == before


def test_resolver_authorization_state_is_never_inherited(tmp_path):
    boot = BOOT.read_text()
    head = boot[:boot.index("while [ $# -gt 0 ]")] if "while [ $# -gt 0 ]" in boot else boot[:boot.index("case \"$1\"")]
    for name in ("STEMWERK_ACTIVE_MAIN_TORCH_CACHE", "STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE",
                 "STEMWERK_MAIN_TORCH_PROFILE", "STEMWERK_DRUMSEP_TORCH_PROFILE",
                 "STEMWERK_WHEELCACHE_CONSTRAINTS_SHA256", "DRUMSEP_CONSTRAINTS_SHA256",
                 "DRUMSEP_ACTIVE_ROCM_STACK_POLICY"):
        assert f'\n{name}=""\n' in head, name
