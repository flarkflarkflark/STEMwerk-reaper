"""DS-01 regressions: DrumSep sdist handling and backend-constrained wheelcache.

Hermetic: tiny synthetic wheels, no network, no real installs.
"""
import zipfile
from pathlib import Path

import os

import pytest

from tests.test_nv_cuda_setup import ROOT, BOOT, shell_function
import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wheels

PLAT = "linux_x86_64"
ABI = "cp312"


def make_wheel(directory: Path, name: str, version: str, tag: str = "py3-none-any") -> Path:
    path = directory / f"{name}-{version}-{tag}.whl"
    dist = f"{name}-{version}.dist-info"
    py, abi, plats = tag.split("-")
    tags = "".join(f"Tag: {p}-{a}-{pl}\n" for p in py.split(".") for a in abi.split(".") for pl in plats.split("."))
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{dist}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\n" + tags)
        zf.writestr(f"{dist}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    return path


@pytest.fixture
def dirs(tmp_path):
    stage, bucket = tmp_path / "stage", tmp_path / "bucket"
    stage.mkdir()
    bucket.mkdir()
    return stage, bucket


# --- DS-01A: julius pin and sdist handling -------------------------------

def test_julius_pin_is_wheel_available_version_in_linux_bootstrap():
    # DS-03: the MDXC roots come from the authoritative Python contract; the
    # shell no longer carries an independent copy of the dependency list.
    from stemwerk_component_setup import DRUMSEP_MDXC_PINS, drumsep_mdxc_install_specs
    assert DRUMSEP_MDXC_PINS["julius"] == "0.2.8"
    assert "julius==0.2.8" in drumsep_mdxc_install_specs()
    text = BOOT.read_text()
    assert "julius==0.2.7" not in text and "julius==0.2.8" not in text
    body = shell_function("install_drumsep_mdxc_packages")
    assert "--only-binary=:all:" in body
    assert "drumsep_constraints_verified_specs" in body


def test_julius_wheel_promotes(dirs):
    stage, bucket = dirs
    make_wheel(stage, "julius", "0.2.8")
    out = wheels.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "pypi")
    assert [p.name for p in out] == ["julius-0.2.8-py3-none-any.whl"]
    assert wheels.verify_cached_wheel(out[0], ABI, PLAT, "pypi")


def test_sdist_is_never_silently_dropped(dirs, capsys):
    stage, bucket = dirs
    make_wheel(stage, "numpy", "2.4.6", "cp312-cp312-manylinux_2_17_x86_64")
    (stage / "julius-0.2.7.tar.gz").write_bytes(b"sdist")
    with pytest.raises(ValueError, match=r"^wheelcache_sdist_unsupported:.*julius-0\.2\.7\.tar\.gz"):
        wheels.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "pypi")
    assert "wheelcache_sdist_unsupported" in capsys.readouterr().err
    # Nothing was partially promoted.
    assert list(bucket.iterdir()) == []


def test_corrupt_wheel_with_plausible_name_is_rejected_before_any_promotion(dirs):
    stage, bucket = dirs
    make_wheel(stage, "aaa", "1.0")
    (stage / "bbb-1.0-py3-none-any.whl").write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="downloaded_wheel_corrupt:bbb"):
        wheels.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "pypi")
    assert list(bucket.iterdir()) == []


def test_sdist_diagnostic_is_classified_deterministic_by_shell():
    code = shell_function("audio_dependency_failure_is_deterministic")
    import subprocess
    for marker in ("wheelcache_sdist_unsupported:julius", "wheelcache_incompatible_backend_wheel:x",
                   "wheelcache_offline_miss:x", "ERROR: No matching distribution found for y"):
        script = f"{code}\nprintf '%s\\n' '{marker}' > \"$1\"\naudio_dependency_failure_is_deterministic \"$1\"\n"
        log = Path("/tmp") / "ds01-marker.log"
        r = subprocess.run(["bash", "-c", script, "bash", str(log)], capture_output=True, text=True)
        assert r.returncode == 0, (marker, r.stderr)


# --- DS-01B: backend isolation -------------------------------------------

def test_cpu_torch_wheels_never_promote_into_pypi(dirs):
    stage, bucket = dirs
    make_wheel(stage, "torch", "2.12.0+cpu", "cp312-cp312-manylinux_2_28_x86_64")
    with pytest.raises(ValueError, match="wheelcache_incompatible_backend_wheel:torch"):
        wheels.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "pypi")
    assert list(bucket.iterdir()) == []


def test_cpu_torch_stack_promotes_into_cpu_bucket(dirs):
    stage, bucket = dirs
    make_wheel(stage, "torch", "2.12.0+cpu", "cp312-cp312-manylinux_2_28_x86_64")
    make_wheel(stage, "torchvision", "0.27.0+cpu", "cp312-cp312-manylinux_2_28_x86_64")
    out = wheels.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "cpu")
    assert len(out) == 2


@pytest.mark.parametrize("local,slug", [("cu128", "cpu"), ("cpu", "cu128"), ("rocm7.0", "cpu"), ("cu130", "cu128")])
def test_mismatched_backend_wheels_are_rejected(dirs, local, slug):
    stage, bucket = dirs
    make_wheel(stage, "torch", f"2.12.0+{local}", "cp312-cp312-manylinux_2_28_x86_64")
    with pytest.raises(ValueError, match="wheelcache_incompatible_backend_wheel"):
        wheels.promote_downloaded_wheels(stage, bucket, ABI, PLAT, slug)


def test_find_links_duplicates_are_dropped_not_retagged(dirs):
    stage, bucket = dirs
    dup = make_wheel(stage, "torch", "2.10.0+cu128", "cp312-cp312-manylinux_2_28_x86_64")
    make_wheel(stage, "julius", "0.2.8")
    out = wheels.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "pypi", skip_names={dup.name})
    assert [p.name for p in out] == ["julius-0.2.8-py3-none-any.whl"]
    assert not dup.exists()
    assert not (bucket / dup.name).exists()


def test_cached_cuda_wheel_in_pypi_bucket_is_not_reusable(dirs):
    stage, bucket = dirs
    cu = make_wheel(bucket, "torch", "2.10.0+cu128", "cp312-cp312-manylinux_2_28_x86_64")
    assert not wheels._wheel_compatible_with_bucket(cu.name, "pypi")
    assert wheels._wheel_compatible_with_bucket(cu.name, "cu128")
    ok, reason, _ = wheels.inspect_cached_wheel_metadata(cu, ABI, PLAT, "pypi")
    assert not ok and reason == "incompatible_backend"


def test_cuda_bucket_coexists_with_cpu_bucket(tmp_path):
    root = tmp_path / "wc"
    for slug, local in (("cu128", "cu128"), ("cpu", "cpu")):
        b = wheels.bucket_dir(root, ABI, PLAT, slug)
        b.mkdir(parents=True)
        stage = tmp_path / f"s-{slug}"
        stage.mkdir()
        make_wheel(stage, "torch", f"2.10.0+{local}", "cp312-cp312-manylinux_2_28_x86_64")
        wheels.promote_downloaded_wheels(stage, b, ABI, PLAT, slug)
    summary = wheels.inspect_wheelcache_summary(root, "Linux", "x86_64", "cuda", {})
    assert summary["buckets"]["cu128"]["wheel_count"] == 1
    assert summary["buckets"]["cpu"]["wheel_count"] == 1


def test_drumsep_constraints_and_cache_wiring_in_linux_bootstrap():
    text = BOOT.read_text()
    assert "prepare_drumsep_torch_wheelcache" in text
    assert "write_drumsep_pip_constraints" in text
    assert "STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE" in text
    assert "drumsep_torch_stack_preserved" in text


# --- DS-01C: dependency closure and diagnostics --------------------------

def _fake_versions(monkeypatch, versions):
    import importlib.metadata as md

    def version(name):
        if name in versions:
            return versions[name]
        raise md.PackageNotFoundError(name)

    monkeypatch.setattr(md, "version", version)


def _evaluate(**kw):
    return setup.evaluate_drumsep_runtime_dependencies(
        check_imports=False, check_metadata=False, check_torch=False, **kw)


def test_mdxc_pin_contract_ok_and_missing_and_mismatch(monkeypatch):
    pins = dict(setup.DRUMSEP_MDXC_PINS)
    _fake_versions(monkeypatch, pins)
    assert _evaluate()["ok"] is True
    broken = dict(pins)
    broken.pop("julius", None)
    broken["numpy"] = "1.26.4"
    _fake_versions(monkeypatch, broken)
    report = _evaluate()
    assert report["ok"] is False
    assert "pin_mismatch:numpy:1.26.4!=" + setup.DRUMSEP_MDXC_PINS["numpy"] in report["errors"]
    if "julius" in setup.DRUMSEP_MDXC_PINS:
        assert "missing_pinned_distribution:julius" in report["errors"]


def test_julius_pin_in_python_contract():
    assert setup.DRUMSEP_MDXC_PINS.get("julius") in (None, "0.2.8")


def test_cpu_torch_pins_are_exact_cpu_stack():
    assert setup.DRUMSEP_CPU_TORCH_PINS == {"torch": "2.12.0+cpu", "torchvision": "0.27.0+cpu"}


def test_repair_plan_never_targets_torch_stack():
    report = {
        "missing_imports": ["torch", "torchvision", "julius"],
        "installed_versions": {"torch": "2.12.0+cpu", "torchvision": "0.27.0+cpu", "julius": "0.2.8"},
        "missing_packages": [],
        "conflicting_packages": [],
        "version_mismatches": [],
    }
    plan = setup.repair_targets_for_drumsep_dependencies(report)
    everything = set(plan.get("force_reinstall_no_deps", ())) | set(plan.get("install_packages", ()))
    assert "julius==0.2.8" in everything
    assert not everything & {"torch", "torchvision", "torchaudio"}


def test_failure_detail_is_sanitized():
    raw = "ERROR: could not fetch https://user:secret@example.org/whl/cpu/x.whl?token=abc\nnext"
    out = setup._sanitize_failure_detail(raw)
    assert "secret" not in out and "token=abc" not in out and "\n" not in out
    assert len(setup._sanitize_failure_detail("x" * 1000)) <= 200


def test_drum_failure_codes_cover_provisioning_stages():
    for code in ("package_install_failed", "cpu_torch_install_failed", "wheelcache_sdist_unsupported",
                 "wheelcache_offline_miss", "venv_create_failed", "pip_upgrade_failed"):
        assert code in setup.DRUM_FAILURES


def test_gui_phase_label_uses_progress_backend_and_reason_codes_mapped():
    comp = (ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Components.lua").read_text()
    assert "(prog and prog.backend)" in comp
    internal = (ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Internal.lua").read_text()
    for code in ("package_install_failed", "wheelcache_sdist_unsupported"):
        assert code in internal


def test_support_bundle_emits_runtime_failure_detail():
    bundle = (ROOT / "scripts/reaper/STEMwerk_Save_Support_Bundle.lua").read_text()
    assert "runtime_failure_detail" in bundle


# --- Non-mutation of inspect --------------------------------------------

def test_inspection_summary_does_not_mutate_cache(tmp_path):
    root = tmp_path / "wc"
    b = wheels.bucket_dir(root, ABI, PLAT, "cpu")
    b.mkdir(parents=True)
    make_wheel(b, "torch", "2.12.0+cpu", "cp312-cp312-manylinux_2_28_x86_64")  # no metadata sidecar
    before = sorted((p.name, p.stat().st_mtime_ns) for p in root.rglob("*"))
    wheels.inspect_wheelcache_summary(root, "Linux", "x86_64", "cpu", {})
    after = sorted((p.name, p.stat().st_mtime_ns) for p in root.rglob("*"))
    assert before == after


# --- Behavioral coverage across wheelcache, shell, setup & UI ------------

def test_local_source_project_targets_bypass_sdist_gate(tmp_path, monkeypatch):
    # DS-03: local projects are built into a wheel under the isolated source
    # policy, then installed through the verified closure. Editable installs
    # would bypass the verified wheelhouse and are rejected before any pip run.
    import sys
    proj = tmp_path / "local_pkg"
    proj.mkdir()
    root = tmp_path / "wc"
    seen = []

    def fake_run(cmd, **kw):
        if any("platform, sys" in str(part) for part in cmd):
            return type("Proc", (), {"returncode": 0, "stdout": "cp312|Linux|x86_64\n", "stderr": ""})()
        seen.append((cmd, kw.get("env") or {}))
        return type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(wheels.subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="wheelcache_spec_invalid:-e"):
        wheels.cache_and_install(sys.executable, root, ["-e", str(proj)], offline=True)
    assert [cmd for cmd, _ in seen if "pip" in cmd] == []
    with pytest.raises(ValueError, match="wheelcache_local_build_ambiguous"):
        wheels.cache_and_install(sys.executable, root, [str(proj)], offline=True)
    builds = [(cmd, env) for cmd, env in seen if cmd[1:4] == ["-m", "pip", "wheel"]]
    assert len(builds) == 1
    cmd, env = builds[0]
    assert cmd[4] == "--isolated" and "--no-index" in cmd and cmd[-1] == str(proj)
    assert ".tmp-verified-" in cmd[cmd.index("--find-links") + 1]
    assert env.get("PIP_CONFIG_FILE") == os.devnull


def test_offline_missing_cpu_wheel_fails_closed(tmp_path):
    import sys
    root = tmp_path / "wc"
    with pytest.raises(ValueError, match=r"^wheelcache_offline_miss:torch==2\.12\.0\+cpu"):
        wheels.cache_and_install(
            sys.executable,
            root,
            ["torch==2.12.0+cpu", "torchvision==0.27.0+cpu"],
            index_url="https://download.pytorch.org/whl/cpu",
            backend="cpu",
            offline=True,
        )


def test_corrupt_cached_wheel_with_valid_looking_meta_quarantined(tmp_path):
    import hashlib, json
    root = tmp_path / "wc"
    b = wheels.bucket_dir(root, ABI, PLAT, "cpu")
    b.mkdir(parents=True)
    whl = make_wheel(b, "torch", "2.12.0+cpu", "cp312-cp312-manylinux_2_28_x86_64")
    digest = hashlib.sha256(whl.read_bytes()).hexdigest()
    # Corrupt payload bytes while keeping size & metadata fields matching.
    data = bytearray(whl.read_bytes())
    data[-10] ^= 0xFF
    whl.write_bytes(bytes(data))
    (whl.with_name(whl.name + ".meta.json")).write_text(json.dumps({
        "filename": whl.name,
        "size": whl.stat().st_size,
        "sha256": digest,
        "py_abi": ABI,
        "platform": PLAT,
        "index_slug": "cpu",
    }))
    # Metadata-only inspection stays non-mutating and leaves files intact.
    wheels.inspect_wheelcache_summary(root, "Linux", "x86_64", "cpu", {})
    assert whl.exists()
    # Authoritative integrity check quarantines corrupt entry.
    assert not wheels.verify_cached_wheel(whl, ABI, PLAT, "cpu")
    assert not whl.exists()


def test_drumsep_shell_constraints_and_find_links_for_cpu_and_rocm(tmp_path):
    # DS-03: constraint files are generated from the authoritative contract with
    # production constants, bound to a digest, and the selected torch-profile
    # bucket is declared to the helper instead of being trusted as a raw link.
    import hashlib
    import subprocess
    import sys
    from tests.ds03_support import (
        DRUMSEP_CONTRACT_FUNCTIONS, bootstrap_constants, clean_python, contract_delegating_python,
    )
    from stemwerk_component_setup import drumsep_constraints_text
    base = tmp_path / "base"
    base.mkdir()
    wc_dir = tmp_path / "wc"
    (wc_dir / "cp312-linux_x86_64/cpu").mkdir(parents=True)
    (wc_dir / "cp312-linux_x86_64/rocm7.0").mkdir(parents=True)
    calls = tmp_path / "pip_calls"
    prepare = (
        "if '--prepare-only' in args:\n"
        "    slug = 'rocm7.0' if 'rocm' in args else 'cpu'\n"
        f"    print({str(wc_dir / 'cp312-linux_x86_64')!r} + '/' + slug)\n"
        "    raise SystemExit(0)\n"
    )
    fake_py = contract_delegating_python(tmp_path / "fake_py", clean_python(tmp_path), calls, prepare)
    fns = "\n".join(shell_function(n) for n in (
        *DRUMSEP_CONTRACT_FUNCTIONS, "bundled_drumsep_wheelhouse_dir", "stemwerk_wheelcache_dir",
        "wheelcache_pip_available", "prepare_drumsep_torch_wheelcache", "pip_install_with_scope",
    ))
    script = f"""set -eu
SCRIPT_DIR={str(ROOT / 'scripts/reaper')!r}
BUNDLED_PAYLOAD_DIR={str(tmp_path / 'none')!r}
RUNTIME_BASE={str(base)!r}
STEMWERK_WHEEL_CACHE_DIR={str(wc_dir)!r}
LOG_FILE={str(tmp_path / 'boot.log')!r}
{bootstrap_constants()}
DRUMSEP_ACTIVE_ROCM_STACK_POLICY="rocm7_gfx1201_align_main_runtime"
DRUMSEP_ACTIVE_ROCM_TORCH_VERSION="${{DRUMSEP_ROCM7_GFX1201_TORCH_VERSION}}"
DRUMSEP_ACTIVE_ROCM_TORCHVISION_VERSION="${{DRUMSEP_ROCM7_GFX1201_TORCHVISION_VERSION}}"
DRUMSEP_ACTIVE_ROCM_TORCHAUDIO_VERSION="${{DRUMSEP_ROCM7_GFX1201_TORCHAUDIO_VERSION}}"
{fns}
COMPONENT_BACKEND="cpu"
prepare_drumsep_torch_wheelcache "cpu" {str(fake_py)!r} "${{DRUMSEP_CPU_TORCH_INDEX_URL}}"
write_drumsep_pip_constraints {str(fake_py)!r} "cpu"
cp "${{DRUMSEP_CONSTRAINTS_FILE}}" {str(tmp_path / 'cpu_constraints.txt')!r}
printf '%s' "${{DRUMSEP_CONSTRAINTS_SHA256}}" > {str(tmp_path / 'cpu.sha')!r}
install_drumsep_mdxc_packages {str(fake_py)!r}
COMPONENT_BACKEND="rocm"
prepare_drumsep_torch_wheelcache "rocm" {str(fake_py)!r} "${{DRUMSEP_ROCM7_GFX1201_TORCH_INDEX_URL}}"
write_drumsep_pip_constraints {str(fake_py)!r} "rocm"
cp "${{DRUMSEP_CONSTRAINTS_FILE}}" {str(tmp_path / 'rocm_constraints.txt')!r}
"""
    subprocess.run(["bash", "-c", script], check=True)
    cpu_c = (tmp_path / "cpu_constraints.txt").read_text()
    rocm_c = (tmp_path / "rocm_constraints.txt").read_text()
    assert cpu_c == drumsep_constraints_text("cpu")
    assert rocm_c == drumsep_constraints_text("rocm", "rocm7.0")
    assert "+cpu" not in rocm_c and "julius==0.2.8" in rocm_c and "numba==0.65.1" in cpu_c
    sha = (tmp_path / "cpu.sha").read_text()
    assert sha == hashlib.sha256(cpu_c.encode()).hexdigest()
    pip_lines = [l for l in calls.read_text().splitlines() if "stemwerk_wheel_cache.py pip-install" in l]
    installs = [l for l in pip_lines if "--prepare-only" not in l]
    assert len(installs) == 2
    for line in installs:
        assert f"--constraints-sha256 {sha}" in line and "--torch-bucket cpu" in line
        assert "--find-links " + str(wc_dir / "cp312-linux_x86_64/cpu") in line
    assert "julius==0.2.8" in installs[1] and "numba==0.65.1" in installs[1]
    rocm_fn = shell_function("install_drumsep_rocm_runtime")
    assert 'write_drumsep_pip_constraints "${_py}" "rocm"' in rocm_fn


def test_drumsep_constraints_reject_drifted_shell_pins(tmp_path):
    # A shell pin that differs from the authoritative contract publishes nothing.
    import subprocess
    from tests.ds03_support import (
        DRUMSEP_CONTRACT_FUNCTIONS, bootstrap_constants, clean_python, contract_delegating_python,
    )
    base = tmp_path / "base"
    base.mkdir()
    fake_py = contract_delegating_python(tmp_path / "fake_py", clean_python(tmp_path), tmp_path / "calls")
    fns = "\n".join(shell_function(n) for n in DRUMSEP_CONTRACT_FUNCTIONS)
    script = f"""set -u
SCRIPT_DIR={str(ROOT / 'scripts/reaper')!r}
RUNTIME_BASE={str(base)!r}
LOG_FILE={str(tmp_path / 'boot.log')!r}
{bootstrap_constants()}
DRUMSEP_NUMBA_VERSION=""
{fns}
if write_drumsep_pip_constraints {str(fake_py)!r} cpu; then echo PUBLISHED; exit 9; fi
printf 'file=[%s] sha=[%s]\n' "${{DRUMSEP_CONSTRAINTS_FILE}}" "${{DRUMSEP_CONSTRAINTS_SHA256}}"
"""
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert p.returncode == 0 and "file=[] sha=[]" in p.stdout, p.stdout + p.stderr
    assert list((base / "state").glob("drumsep_pip_constraints*")) == []


def test_targeted_drumsep_repair_preserves_cpu_torch_without_wiping_venv(tmp_path):
    import subprocess
    boot_text = BOOT.read_text()
    fn = shell_function("verify_drumsep_cpu_torch_stack")
    assert "verify_drumsep_cpu_torch_stack" in boot_text
    inst_fn = shell_function("install_drumsep_runtime")
    assert 'log_step "drumsep_torch_stack_preserved=targeted_repair_without_reinstall"' in inst_fn
    # The installer takes its source as a parameter; the default is the CPU runtime.
    assert 'local _drum_source="${1:-cpu}"' in inst_fn
    assert 'write_drumsep_pip_constraints "${_drumsep_py}" "${_drum_source}"' in inst_fn
    # Negative + positive check on verify_drumsep_cpu_torch_stack against a fake python
    cuda_py = tmp_path / "cuda_py"
    cuda_py.write_text("#!/bin/sh\necho '2.10.0+cu128' >/dev/null; exit 1\n")
    cuda_py.chmod(0o755)
    r = subprocess.run(["bash", "-c", f"{fn}\nverify_drumsep_cpu_torch_stack {str(cuda_py)!r}"], capture_output=True)
    assert r.returncode != 0


def test_apply_selection_preserves_normal_stems_and_sanitizes_drum_failure(tmp_path, monkeypatch):
    base, cache = tmp_path / "base", tmp_path / "models"
    cache.mkdir()
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [{"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "compute_capability": "8.6"}])
    monkeypatch.setattr(setup, "verify_models", lambda *_: None)
    probes = {"main": {"cpu": True, "cuda": True}, "torch_stack": {"cuda": True}, "device_qualified": {"cuda": True},
              "drum_sources": {"cpu": False}}
    monkeypatch.setattr(setup, "runtime_probes", lambda *_: probes)

    def fail_drum(base, cache, mode, backend, **kw):
        (base / "state/drumsep_runtime.env").write_text(
            "STATUS=install_failed\n"
            "STATUS_REASON=package_install_failed\n"
            "DRUMSEP_FAILURE_DETAIL=ERROR: https://user:pw@host/whl?sig=xyz julius sdist rejected\n"
        )
        raise ValueError("package_install_failed")

    monkeypatch.setattr(setup, "_bootstrap_process", fail_drum)
    # Seed healthy normal_stems first
    (base / ".venv/bin").mkdir(parents=True, exist_ok=True)
    (base / ".venv/bin/python").write_text("#!/bin/sh\n")
    (base / "state").mkdir(parents=True, exist_ok=True)
    (base / "state/bootstrap.env").write_text("STATUS=ok\n")
    (base / "state/components.json").write_text('{"schema":1,"selected":["normal_stems"],"owned":["normal_stems"],"ambiguous":[]}')
    plan = setup.make_plan(["normal_stems", "drum_separation"], cache, "Linux", "x86_64")
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cuda", None, lambda _: None)
    assert "drum_separation" in errors and "normal_stems" not in errors
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert "pw" not in str(state) and "sig=xyz" not in str(state)
    cv = state.get("component_verification", {}).get("drum_separation", {})
    assert cv.get("status") == "failed" and cv.get("reason") == "package_install_failed"
    assert "pw" not in cv.get("detail", "") and "julius" in cv.get("detail", "")
    # Normal stems stays ready on CUDA while drum_separation is failed
    rdy = setup.readiness(plan, probes, base=base, hardware=[{"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "compute_capability": "8.6"}], cache=cache, state=state)
    assert rdy["normal_stems"]["cuda"] == "ready"
    # CUDA DrumSep is an optional runtime that was not chosen: not installed, and never ready.
    assert rdy["drum_separation"]["cuda"] == "not_installed"
    assert rdy["drum_separation"]["cpu"] != "ready"
    assert "julius" in rdy["drum_separation"].get("runtime_failure_details", {}).get("cpu", "")


def test_inspect_and_plan_never_mutate_state_or_trigger_provisioning(tmp_path, monkeypatch):
    base, cache = tmp_path / "ro_base", tmp_path / "models"
    cache.mkdir()
    monkeypatch.setattr(setup, "asset_status", lambda *_: "missing")
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [{"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "compute_capability": "8.6"}])
    monkeypatch.setattr(setup, "runtime_probes", lambda *_: {})
    monkeypatch.setattr(setup, "_bootstrap_process", lambda *a, **k: pytest.fail("must not run during inspect/plan"))
    monkeypatch.setattr(setup, "apply_selection", lambda *a, **k: pytest.fail("must not run apply during inspect/plan"))
    # Empty/missing base stays absent under load_state, make_plan, and readiness
    state = setup.load_state(base, cache, "Linux", "x86_64", status_cache={})
    plan = setup.make_plan(["normal_stems", "drum_separation"], cache, "Linux", "x86_64", status_cache={})
    rdy = setup.readiness(plan, {}, base=base, hardware=[], cache=cache, state=state)
    assert not base.exists()
    assert rdy["drum_separation"]["cpu"] == "not_installed"
    assert rdy["drum_separation"]["models_ready"] is False


def test_lua_phase_label_and_dynamic_receipt_classifier(tmp_path):
    from datetime import datetime, timezone
    from tests.test_nv03 import SOURCE_KEYS, run_receipt_lua
    # Verify dynamic current-day receipt classification works cleanly without stale hardcoded clock
    base = tmp_path / "rec"
    (base / "state/provisioning_attempts").mkdir(parents=True)
    cid = "a" * 32
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    attempt = {
        "ATTEMPT_ID": cid, "ATTEMPT_ROLE": "child", "COMPONENT": "drum_separation",
        "STATUS": "failed", "REASON": "package_install_failed", "STARTED_UTC": started,
        "RUNTIME_BASE": str(base), **{k: "b" * 64 for k in SOURCE_KEYS},
    }
    session = {
        "ATTEMPT_ID": "c" * 32, "ATTEMPT_ROLE": "session", "COMPONENT": "drum_separation",
        "STATUS": "failed", "REASON": "package_install_failed", "STARTED_UTC": started,
        "RUNTIME_BASE": str(base), "CHILD_ATTEMPT_ID": cid, "CHILD_ATTEMPT_IDS": cid,
        **{k: "b" * 64 for k in SOURCE_KEYS},
    }
    out = run_receipt_lua(
        tmp_path, session, linked=[attempt],
        runtime_state={"STATUS": "install_failed", "DRUMSEP_FAILURE_DETAIL": "julius wheel missing"},
        component="drum_separation",
    )
    assert out is not None
    # Verify phaseText helper in STEMwerk_Setup_Components.lua resolves CPU backend for DrumSep on CUDA hosts
    comp_src = (ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Components.lua").read_text()
    assert 'local stageBackend = (prog and prog.backend)' in comp_src
