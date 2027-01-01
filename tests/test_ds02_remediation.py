"""DS-02 regressions: closing DS01-R01 through DS01-R05 with dynamic tests."""
from __future__ import annotations

import hashlib
import importlib.metadata as md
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

from tests.test_nv_cuda_setup import ROOT, INTERNAL, BOOT, shell_function
from tests.test_drumsep_modular_verification import FAKE_PYTHON, QUALIFIED_AMD
import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wc

ABI = "cp312"
PLAT = "linux_x86_64"


def _make_wheel(
    directory: Path,
    package: str,
    version: str,
    *,
    py_tag: str = "py3",
    abi_tag: str = "none",
    plat_tag: str = "any",
    requirements: tuple[str, ...] = (),
    meta_name: str | None = None,
    meta_version: str | None = None,
    wheel_tags: tuple[str, ...] | None = None,
    extra_files: dict[str, str] | None = None,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    dist = package.replace("-", "_")
    path = directory / f"{dist}-{version}-{py_tag}-{abi_tag}-{plat_tag}.whl"
    dist_info = f"{dist}-{version}.dist-info"
    tags = wheel_tags if wheel_tags is not None else (f"{py_tag}-{abi_tag}-{plat_tag}",)
    wheel_txt = "Wheel-Version: 1.0\nRoot-Is-Purelib: true\n" + "".join(f"Tag: {t}\n" for t in tags)
    meta_txt = (
        f"Metadata-Version: 2.1\n"
        f"Name: {meta_name or package}\n"
        f"Version: {meta_version or version}\n"
        + "".join(f"Requires-Dist: {r}\n" for r in requirements)
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{dist_info}/WHEEL", wheel_txt)
        zf.writestr(f"{dist_info}/METADATA", meta_txt)
        zf.writestr(f"{dist_info}/RECORD", "")
        zf.writestr(f"{dist}/__init__.py", f"__version__ = {version!r}\n")
        for rel, content in (extra_files or {}).items():
            zf.writestr(rel, content)
    return path


def _promote(tmp_path: Path, wc_root: Path, slug: str, whl: Path, *, abi: str = ABI, plat: str = PLAT) -> Path:
    stage = tmp_path / f"stage-{slug}-{whl.name}"
    stage.mkdir(parents=True, exist_ok=True)
    target_stage = stage / whl.name
    if whl.resolve() != target_stage.resolve():
        target_stage.write_bytes(whl.read_bytes())
    bucket = wc.bucket_dir(wc_root, abi, plat, slug)
    bucket.mkdir(parents=True, exist_ok=True)
    return wc.promote_downloaded_wheels(stage, bucket, abi, plat, slug)[0]


def _make_fake_pip_and_python_env(tmp_path: Path) -> Path:
    """Create an isolated venv-like Python that delegates pip to the real host pip with --target."""
    env_dir = tmp_path / "target_env"
    site = env_dir / "site"
    site.mkdir(parents=True)
    (env_dir / "bin").mkdir()
    py = env_dir / "bin/python"
    py.write_text(
        f"#!{sys.executable}\n"
        "import os, subprocess, sys\n"
        f"SITE = {str(site)!r}\n"
        "args = sys.argv[1:]\n"
        "if len(args) >= 2 and args[0] == '-m' and args[1] == 'pip':\n"
        "    if len(args) >= 3 and args[2] == 'install' and '--dry-run' not in args:\n"
        "        args = [*args[:3], '--target', SITE, '--upgrade', *args[3:]]\n"
        f"    env = {{**os.environ, 'PIP_CONFIG_FILE': os.devnull, 'PIP_DISABLE_PIP_VERSION_CHECK': '1'}}\n"
        f"    raise SystemExit(subprocess.run([{sys.executable!r}, '-I', '-B', *args], env=env).returncode)\n"
        f"env = {{**os.environ, 'PYTHONPATH': SITE + os.pathsep + os.environ.get('PYTHONPATH', '')}}\n"
        f"raise SystemExit(subprocess.run([{sys.executable!r}, '-B', *args], env=env).returncode)\n",
        encoding="utf-8",
    )
    py.chmod(0o755)
    return py


# ---------------------------------------------------------------------------
# DS-02A: Backend classification and fail-closed constraints (DS01-R01)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("pkg,ver", [
    ("torch", "2.15.0"),
    ("torchvision", "0.29.2"),
    ("torchaudio", "2.10.0"),
    ("triton", "3.9.0"),
    ("nvidia-cudnn-cu13", "9.0"),
    ("cuda-toolkit", "13.2"),
    ("pytorch-triton-rocm", "3.0"),
    ("torch-directml", "0.2.5"),
])
@pytest.mark.parametrize("slug", ["pypi", "cpu"])
def test_ds02a_untagged_accelerator_and_deps_rejected_in_pypi_and_cpu(tmp_path, pkg, ver, slug):
    stage = tmp_path / "stage"
    bucket = tmp_path / "bucket"
    bucket.mkdir()
    whl = _make_wheel(stage, pkg, ver)
    assert wc._wheel_compatible_with_bucket(whl.name, slug, expected_platform=PLAT) is False
    with pytest.raises(ValueError, match="wheelcache_incompatible_backend_wheel"):
        wc.promote_downloaded_wheels(stage, bucket, ABI, PLAT, slug)
    assert list(bucket.iterdir()) == []


def test_ds02a_untagged_wheel_with_nvidia_requires_dist_and_spoofed_metadata_rejected(tmp_path):
    stage = tmp_path / "stage"
    bucket = tmp_path / "bucket"
    bucket.mkdir()
    dep_whl = _make_wheel(
        stage, "custom-wrapper", "1.0.0",
        requirements=("nvidia-cublas-cu12>=12.0",),
    )
    with pytest.raises(ValueError, match="wheelcache_incompatible_backend_wheel"):
        wc.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "pypi")
    dep_whl.unlink()

    spoof_whl = _make_wheel(
        stage, "torch", "2.12.0+cpu",
        py_tag="cp312", abi_tag="cp312", plat_tag="manylinux_2_28_x86_64",
        meta_version="2.15.0",
    )
    # DS-03: a dist-info/METADATA identity mismatch is malformed wheel metadata.
    with pytest.raises(ValueError, match="wheelcache_incompatible_backend_wheel|downloaded_wheel_corrupt"):
        wc.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "cpu")
    assert spoof_whl.exists() and list(bucket.iterdir()) == []


def test_ds02a_preserves_legitimate_cuda_rocm_directml_and_mps_contracts(tmp_path):
    # CUDA 12 allowed in cu128, CUDA 13 rejected in cu128
    assert wc._wheel_compatible_with_bucket("nvidia_cudnn_cu12-9.1-py3-none-any.whl", "cu128", expected_platform=PLAT)
    assert not wc._wheel_compatible_with_bucket("nvidia_cudnn_cu13-9.0-py3-none-any.whl", "cu128", expected_platform=PLAT)
    assert wc._wheel_compatible_with_bucket("nvidia_cudnn_cu13-9.0-py3-none-any.whl", "cu130", expected_platform=PLAT)
    # ROCm triton allowed in rocm7.0, rejected in cu128
    assert wc._wheel_compatible_with_bucket("pytorch_triton_rocm-3.0-py3-none-any.whl", "rocm7.0", expected_platform=PLAT)
    assert not wc._wheel_compatible_with_bucket("pytorch_triton_rocm-3.0-py3-none-any.whl", "cu128", expected_platform=PLAT)
    # DirectML allowed in directml on Windows
    assert wc._wheel_compatible_with_bucket("torch_directml-0.2.5-cp312-cp312-win_amd64.whl", "directml", expected_platform="win_amd64")
    # MPS untagged torch allowed in pypi on macOS Darwin
    assert wc._wheel_compatible_with_bucket("torch-2.5.1-cp312-none-macosx_11_0_arm64.whl", "pypi", expected_platform="darwin_arm64")


def test_ds02a_shell_prepare_and_constraints_fail_closed(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    wc_dir = tmp_path / "wc"
    wc_dir.mkdir()
    (tmp_path / "_internal").mkdir()
    (tmp_path / "_internal/stemwerk_wheel_cache.py").touch()
    calls = tmp_path / "calls"
    fake_py = tmp_path / "fake_py"
    fake_py.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"open({str(calls)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "if '--prepare-only' in sys.argv:\n"
        "    raise SystemExit(2)\n",
        encoding="utf-8",
    )
    fake_py.chmod(0o755)
    fns = "\n".join(shell_function(n) for n in (
        "log", "log_step", "bundled_drumsep_wheelhouse_dir", "stemwerk_wheelcache_dir",
        "wheelcache_pip_available", "prepare_drumsep_torch_wheelcache",
        "write_drumsep_pip_constraints", "install_drumsep_mdxc_packages", "pip_install_with_scope",
        "isolated_pip", "drumsep_rocm_profile_name", "clear_drumsep_constraints",
        "drumsep_constraints_verified_specs",
    ))
    script = f"""set -u
SCRIPT_DIR={str(tmp_path)!r}
BUNDLED_PAYLOAD_DIR={str(tmp_path / 'none')!r}
RUNTIME_BASE={str(base)!r}
STEMWERK_WHEEL_CACHE_DIR={str(wc_dir)!r}
LOG_FILE={str(tmp_path / 'boot.log')!r}
DRUMSEP_TORCH_VERSION="2.12.0"
DRUMSEP_TORCHVISION_VERSION="0.27.0"
DRUMSEP_CPU_TORCH_INDEX_URL="https://download.pytorch.org/whl/cpu"
DRUMSEP_AUDIO_SEPARATOR_VERSION="0.34.1"
DRUMSEP_NUMPY_VERSION="2.4.6"
DRUMSEP_ONNXRUNTIME_VERSION="1.26.0"
DRUMSEP_ONNX_VERSION="1.21.0"
DRUMSEP_ONNX2TORCH_VERSION="1.5.15"
DRUMSEP_ONNX2TORCH_PY313_VERSION="1.6.0"
DRUMSEP_NUMBA_VERSION="0.65.1"
{fns}
if prepare_drumsep_torch_wheelcache "cpu" {str(fake_py)!r} "${{DRUMSEP_CPU_TORCH_INDEX_URL}}"; then
  echo "UNEXPECTED_PREPARE_OK"
  exit 99
fi
DRUMSEP_CONSTRAINTS_FILE=""
if install_drumsep_mdxc_packages {str(fake_py)!r}; then
  echo "UNEXPECTED_UNCONSTRAINED_INSTALL"
  exit 98
fi
"""
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "drumsep_constraints_invalid: refusing unconstrained MDXC installation" in (tmp_path / "boot.log").read_text()
    # Only the failing --prepare-only call ran; no subsequent unconstrained pip download/install ran.
    assert len(calls.read_text().splitlines()) == 1


# ---------------------------------------------------------------------------
# DS-02B: Verified artifact installation boundary (DS01-R02) with REAL offline pip
# ---------------------------------------------------------------------------

def test_ds02b_adversarial_real_offline_pip_cases(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    site = tmp_path / "target_env/site"
    cache = tmp_path / "wc"
    pypi = wc.bucket_dir(cache, ABI, PLAT, "pypi")
    cpu = wc.bucket_dir(cache, ABI, PLAT, "cpu")
    pypi.mkdir(parents=True)
    cpu.mkdir(parents=True)

    # 1. Correct wheel in cpu + misbucketed competing wheel in pypi (without deleting misbucketed wheel)
    good_torch = _make_wheel(tmp_path / "src1", "torch", "2.12.0+cpu", extra_files={"torch/tag.txt": "good_cpu"})
    _promote(tmp_path, cache, "cpu", good_torch)
    bad_torch = _make_wheel(pypi, "torch", "2.12.0+cpu", extra_files={"torch/tag.txt": "bad_misbucketed"})
    wc.meta_path_for(bad_torch).write_text(json.dumps({
        "filename": bad_torch.name, "size": bad_torch.stat().st_size,
        "py_abi": ABI, "platform": PLAT, "index_slug": "pypi", "sha256": "0" * 64,
    }))
    dep_whl = _make_wheel(tmp_path / "src1", "app-dep", "1.0.0", requirements=("torch==2.12.0+cpu",))
    _promote(tmp_path, cache, "pypi", dep_whl)

    res = wc.cache_and_install(
        str(py), cache, ["app-dep==1.0.0"],
        index_url="https://download.pytorch.org/whl/cpu", offline=True,
    )
    assert res["cache_hit"] is True
    assert (site / "torch/tag.txt").read_text() == "good_cpu"
    assert bad_torch.exists(), "misbucketed file in pypi must not be deleted"

    # 2. Wheel with incorrect SHA-256 and valid-looking metadata in pypi
    corrupt_pkg = _make_wheel(pypi, "badsha-pkg", "1.0.0")
    wc.meta_path_for(corrupt_pkg).write_text(json.dumps({
        "filename": corrupt_pkg.name, "size": corrupt_pkg.stat().st_size,
        "py_abi": ABI, "platform": PLAT, "index_slug": "pypi", "sha256": "f" * 64,
    }))
    with pytest.raises(ValueError, match="wheelcache_offline_miss:badsha-pkg==1.0.0"):
        wc.cache_and_install(str(py), cache, ["badsha-pkg==1.0.0"], offline=True)
    assert not (site / "badsha_pkg").exists()

    # 3. Untagged incompatible accelerator wheel (even with valid SHA sidecar) excluded from resolver
    untagged = _make_wheel(pypi, "torch", "2.15.0")
    wc.meta_path_for(untagged).write_text(json.dumps({
        "filename": untagged.name, "size": untagged.stat().st_size,
        "py_abi": ABI, "platform": PLAT, "index_slug": "pypi",
        "sha256": hashlib.sha256(untagged.read_bytes()).hexdigest(),
    }))
    need_any_torch = _make_wheel(tmp_path / "src3", "needs-any-torch", "1.0.0", requirements=("torch>=2.15",))
    _promote(tmp_path, cache, "pypi", need_any_torch)
    with pytest.raises(ValueError, match="wheelcache_offline_miss"):
        wc.cache_and_install(str(py), cache, ["needs-any-torch==1.0.0"], offline=True)
    assert untagged.exists()

    # 4. Only rejected candidates available -> fail closed
    ext_unmanifested = tmp_path / "ext_unmanifested"
    _make_wheel(ext_unmanifested, "ghost-pkg", "1.0.0")
    with pytest.raises(ValueError, match="wheelcache_offline_miss:ghost-pkg==1.0.0"):
        wc.cache_and_install(str(py), cache, ["ghost-pkg==1.0.0"], find_links=[ext_unmanifested], offline=True)
    assert not (site / "ghost_pkg").exists()

    # 5. Valid CPU + shared PyPI + manifested bundled wheelhouse across multiple buckets
    bundled = tmp_path / "bundled_payload/drumsep-wheels"
    bwhl = _make_wheel(bundled, "bundled-helper", "2.0.0", requirements=("app-dep==1.0.0",))
    (tmp_path / "bundled_payload/payload-manifest.txt").write_text(
        f"drumsep-wheels/{bwhl.name}\t{bwhl.stat().st_size}\t{hashlib.sha256(bwhl.read_bytes()).hexdigest()}\n"
    )
    res_multi = wc.cache_and_install(
        str(py), cache, ["bundled-helper==2.0.0"],
        index_url="https://download.pytorch.org/whl/cpu",
        find_links=[bundled], offline=True,
    )
    assert res_multi["cache_hit"] is True
    assert (site / "bundled_helper/__init__.py").is_file()

    # 6. Artifact mutation after initial prepare_only + no hardlink to mutable cache
    good_mut = _make_wheel(tmp_path / "src6", "mut-pkg", "1.0.0", extra_files={"mut_pkg/v.txt": "clean"})
    promoted_mut = _promote(tmp_path, cache, "pypi", good_mut)
    # Prove staging copies are independent inodes (never hardlinks to cache)
    orig_ino = promoted_mut.stat().st_ino
    seen_inos = []
    orig_report = wc.install_with_usage_report
    def check_stage_ino(cmd, b, ex):
        fl = Path(cmd[cmd.index("--find-links") + 1])
        staged_mut = fl / promoted_mut.name
        seen_inos.append(staged_mut.stat().st_ino)
        return orig_report(cmd, b, ex)
    with patch.object(wc, "install_with_usage_report", side_effect=check_stage_ino):
        wc.cache_and_install(str(py), cache, ["mut-pkg==1.0.0"], offline=True)
    assert seen_inos and seen_inos[0] != orig_ino
    # Mutate cached file after prepare_only -> next offline install must reject it
    prep = wc.cache_and_install(str(py), cache, ["mut-pkg==1.0.0"], offline=True, prepare_only=True)
    assert prep["cache_hit"] is True
    promoted_mut.write_bytes(b"TAMPERED" * 20)
    with pytest.raises(ValueError, match="wheelcache_offline_miss:mut-pkg==1.0.0"):
        wc.cache_and_install(str(py), cache, ["mut-pkg==1.0.0"], offline=True)

    # 7. Offline replay with incomplete cache -> fails closed
    with pytest.raises(ValueError, match="wheelcache_offline_miss:missing-lib==0.1"):
        wc.cache_and_install(str(py), cache, ["missing-lib==0.1"], offline=True)


# ---------------------------------------------------------------------------
# DS-02C: Reachable modular repair (DS01-R03) via production Apply entry point
# ---------------------------------------------------------------------------

def test_ds02c_full_modular_repair_sequence_preserves_cpu_torch_and_normal_stems(tmp_path, monkeypatch):
    base = tmp_path / "runtime"
    models = tmp_path / "models"
    models.mkdir()
    (base / "state").mkdir(parents=True)
    (base / "logs").mkdir(parents=True)
    # Healthy Normal Stems on CUDA
    main_py = base / ".venv/bin/python"
    main_py.parent.mkdir(parents=True)
    main_py.write_text("#!/bin/sh\n")
    (base / "state/bootstrap.env").write_text("STATUS=ok\n")
    # Partial DrumSep venv: healthy CPU torch + torchvision, missing julius
    drum_py = base / ".venv-drumsep/bin/python"
    drum_py.parent.mkdir(parents=True)
    torch_sentinel = base / ".venv-drumsep/torch_sentinel"
    torch_sentinel.write_text("healthy-cpu-torch-2.12.0+cpu")
    torch_ino = torch_sentinel.stat().st_ino

    installed_pkgs = {
        **setup.DRUMSEP_CPU_TORCH_PINS,
        **{k: v for k, v in setup.DRUMSEP_MDXC_PINS.items() if k != "julius"},
        "llvmlite": "0.47.0",
        "soundfile": "0.14.0",
    }
    broken_state = {"julius_missing": True, "torch_intact": True}

    def fake_probe(path, code, *args):
        if path == main_py:
            return {"main": {"cpu": True, "cuda": True, "rocm": False}}
        if path == drum_py:
            ok = (not broken_state["julius_missing"]) and broken_state["torch_intact"]
            return {
                "drum": {"cpu": ok, "rocm": False},
                "dependency_consistency": {"ok": ok, "errors": [] if ok else ["missing_pinned_distribution:julius"]},
            }
        return {}

    bootstrap_calls = []

    def fake_bootstrap(b, c, mode, backend, *, drum_source=None, verify_cpu=False):
        bootstrap_calls.append((mode, backend, drum_source))
        if mode == "drumsep-verify-only":
            if broken_state["julius_missing"] or not broken_state["torch_intact"]:
                raise ValueError("pip_check_failed")
            return "ok"
        if mode == "drumsep-runtime":
            # Verify torch sentinel survives targeted repair intact
            assert torch_sentinel.is_file() and torch_sentinel.stat().st_ino == torch_ino
            broken_state["julius_missing"] = False
            setup.drum_marker_path(b, "cpu").write_text(
                f"STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\nDRUMSEP_PYTHON={drum_py}\n"
            )
            return "ok"
        raise AssertionError(f"Unexpected bootstrap mode {mode}")

    drum_py.write_text("#!/bin/sh\n")
    setup.save_state(base, {
        "schema": 1,
        "selected": ["normal_stems", "drum_separation"],
        "owned": [],
        "ambiguous": [],
        "component_verification": {
            "normal_stems": {"status": "ok", "backend": "cuda"},
            "drum_separation": {"status": "failed", "backend": "cpu", "reason": "pip_check_failed"},
        },
    })
    setup.drum_marker_path(base, "cpu").write_text("STATUS=install_failed\nSTATUS_REASON=package_install_failed\n")

    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [{"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "compute_capability": "8.6"}])
    monkeypatch.setattr(setup, "runtime_probes", lambda b, s, machine=None: {
        **fake_probe(main_py, ""),
        "drum_sources": {"cpu": fake_probe(drum_py, "")["drum"]},
        "drum_dependency_consistency": {"cpu": fake_probe(drum_py, "")["dependency_consistency"]},
    })
    monkeypatch.setattr(setup, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(setup, "drum_identity", lambda b, c, src, **kw: "a" * 64)

    # 1. inspect & plan through actual production main()
    out_lines = []
    monkeypatch.setattr("builtins.print", lambda s, **kw: out_lines.append(s))
    for action, extra in (("inspect", []), ("plan", ["--selected", "normal_stems,drum_separation"])):
        out_lines.clear()
        monkeypatch.setattr(sys, "argv", [
            "setup", action, "--base", str(base), "--models", str(models), "--backend", "cuda", *extra,
        ])
        assert setup.main() == 0
        res = json.loads(out_lines[-1])
        assert res["ok"] is True
        assert res["verify_only"] is False, f"{action} must NOT force verify_only on failed partial runtime"
        assert res["readiness"]["normal_stems"]["cuda"] == "ready"
        assert res["readiness"]["drum_separation"]["cpu"] == "runtime_unverified"

    # 2. apply through actual production main() -> reaches drumsep-runtime repair -> verifies -> ready
    repair_plan_id = res["plan_id"]
    out_lines.clear()
    monkeypatch.setattr(sys, "argv", [
        "setup", "apply", "--base", str(base), "--models", str(models),
        "--selected", "normal_stems,drum_separation", "--backend", "cuda", "--consent",
        "--plan-id", repair_plan_id,
    ])
    assert setup.main() == 0
    apply_res = json.loads(out_lines[-1])
    assert apply_res == {"event": "result", "errors": {}, "ok": True}
    assert bootstrap_calls == [
        ("drumsep-verify-only", "cpu", "cpu"),
        ("drumsep-runtime", "cpu", None),
    ]
    assert torch_sentinel.stat().st_ino == torch_ino

    # 3. Truthful readiness after repair
    out_lines.clear()
    monkeypatch.setattr(sys, "argv", [
        "setup", "inspect", "--base", str(base), "--models", str(models), "--backend", "cuda",
    ])
    assert setup.main() == 0
    post = json.loads(out_lines[-1])
    assert post["readiness"]["normal_stems"]["cuda"] == "ready"
    assert post["readiness"]["drum_separation"]["cpu"] == "ready"

    # 4. Healthy installation skips repair on subsequent apply
    bootstrap_calls.clear()
    out_lines.clear()
    monkeypatch.setattr(sys, "argv", [
        "setup", "apply", "--base", str(base), "--models", str(models),
        "--selected", "normal_stems,drum_separation", "--backend", "cuda", "--consent",
        "--plan-id", post["plan_id"],
    ])
    assert setup.main() == 0
    assert bootstrap_calls == [("drumsep-verify-only", "cpu", "cpu")]


def test_ds02c_real_shell_repair_consumes_install_and_reinstall_without_wiping_healthy_torch(tmp_path):
    base = tmp_path / "base"
    (base / ".venv-drumsep/bin").mkdir(parents=True)
    (base / "state").mkdir(parents=True)
    (base / "logs").mkdir(parents=True)
    drum_py = base / ".venv-drumsep/bin/python"
    torch_sentinel = base / ".venv-drumsep/torch_sentinel"
    torch_sentinel.write_text("torch==2.12.0+cpu")
    sentinel_ino = torch_sentinel.stat().st_ino

    calls = tmp_path / "pip_calls"
    fake_state = tmp_path / "fake_state.json"
    fake_state.write_text(json.dumps({"repaired": False}))
    from tests.ds03_support import clean_python
    clean = clean_python(tmp_path)
    drum_py.write_text(
        f"#!{sys.executable}\n"
        "import json, os, subprocess, sys\n"
        f"STATE = {str(fake_state)!r}\n"
        f"CALLS = {str(calls)!r}\n"
        "args = sys.argv[1:]\n"
        "open(CALLS, 'a').write(' '.join(args) + '\\n')\n"
        "if args == ['-m', 'pip', '--version']:\n"
        "    raise SystemExit(0)\n"
        "if args == ['-m', 'pip', 'check']:\n"
        "    st = json.loads(open(STATE).read())\n"
        "    if st['repaired']:\n"
        "        print('audio-separator 0.34.1 requires diffq, which is not installed.')\n"
        "        raise SystemExit(1)\n"
        "    print('numba 0.65.1 requires llvmlite, which is not installed.')\n"
        "    raise SystemExit(1)\n"
        "if len(args) >= 3 and args[:2] == ['-I', '-B']:\n"
        "    code = sys.stdin.read()\n"
        "    if 'drumsep_constraints_text' in code or 'drumsep_mdxc_install_specs' in code:\n"
        f"        raise SystemExit(subprocess.run([{str(clean)!r}, *args], input=code, text=True).returncode)\n"
        "    if 'verify_drumsep_cpu_torch_stack' in code or 'PYDRUMTORCH' in code or 'exp_t, exp_v' in code:\n"
        "        raise SystemExit(0)\n"
        "    if 'repair_targets_for_drumsep_dependencies' in code:\n"
        "        print('reinstall|beartype')\n"
        "        print('install|llvmlite')\n"
        "        raise SystemExit(0)\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    drum_py.chmod(0o755)
    fns = "\n".join(shell_function(n) for n in (
        "log", "log_stage", "log_step", "drumsep_log_file", "drumsep_runtime_python",
        "clear_drumsep_substep_state", "set_drumsep_substep_progress", "bundled_drumsep_wheelhouse_dir",
        "write_drumsep_pip_constraints", "install_drumsep_mdxc_packages", "verify_drumsep_package_integrity",
        "verify_drumsep_cpu_torch_stack", "install_drumsep_runtime", "isolated_pip",
        "drumsep_rocm_profile_name", "clear_drumsep_constraints", "drumsep_constraints_verified_specs",
        "drumsep_existing_runtime_verdict", "drumsep_verdict_is_terminal",
        "repair_drumsep_packages_preserving_torch", "drumsep_assets_or_fail",
    ))
    # Case 1: repair succeeds, consumes both reinstall|beartype and install|llvmlite, preserves torch sentinel
    script_ok = f"""set -u
SCRIPT_DIR={str(ROOT / 'scripts/reaper')!r}
BUNDLED_PAYLOAD_DIR={str(tmp_path / 'none')!r}
RUNTIME_BASE={str(base)!r}
LOG_FILE={str(base / 'logs/boot.log')!r}
STATE_FILE={str(base / 'state/components-drum.env')!r}
MODE="drumsep-runtime"
COMPONENT_BACKEND="cpu"
PYTHON={sys.executable!r}
DRUMSEP_TORCH_VERSION="2.12.0"
DRUMSEP_TORCHVISION_VERSION="0.27.0"
DRUMSEP_CPU_TORCH_INDEX_URL="https://download.pytorch.org/whl/cpu"
DRUMSEP_AUDIO_SEPARATOR_VERSION="0.34.1"
DRUMSEP_NUMPY_VERSION="2.4.6"
DRUMSEP_ONNXRUNTIME_VERSION="1.26.0"
DRUMSEP_ONNX_VERSION="1.21.0"
DRUMSEP_ONNX2TORCH_VERSION="1.5.15"
DRUMSEP_ONNX2TORCH_PY313_VERSION="1.6.0"
DRUMSEP_NUMBA_VERSION="0.65.1"
write_state() {{ :; }}
write_drumsep_state() {{ printf 'STATUS=%s\\nSTATUS_REASON=%s\\n' "$1" "$3" > "${{RUNTIME_BASE}}/state/drumsep_runtime.env"; }}
wheelcache_pip_available() {{ return 1; }}
verify_drumsep_runtime() {{
  _n=$(wc -l < {str(calls)!r} 2>/dev/null || echo 0)
  [ -f {str(tmp_path / 'allow_verify')!r} ] && return 0
  return 1
}}
ensure_drumsep_assets() {{ return 0; }}
pip_install_with_scope() {{
  printf 'SCOPE_CALL %s\\n' "$*" >> {str(calls)!r}
  if printf '%s' "$*" | grep -q 'llvmlite'; then
    printf '{{"repaired": true}}\\n' > {str(fake_state)!r}
    : > {str(tmp_path / 'allow_verify')!r}
  fi
  [ "${{FAIL_REPAIR:-0}}" = "1" ] && return 1
  return 0
}}
{fns}
install_drumsep_runtime
"""
    p = subprocess.run(["bash", "-c", script_ok], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    call_text = calls.read_text()
    assert "--force-reinstall --no-deps beartype" in call_text
    assert "--upgrade llvmlite" in call_text
    assert torch_sentinel.is_file() and torch_sentinel.stat().st_ino == sentinel_ino

    # Case 2: non-torch repair failure fails closed WITHOUT wiping healthy .venv-drumsep
    (tmp_path / "allow_verify").unlink()
    p_fail = subprocess.run(["bash", "-c", script_ok], env={**os.environ, "FAIL_REPAIR": "1"}, capture_output=True, text=True)
    assert p_fail.returncode != 0
    assert torch_sentinel.is_file() and torch_sentinel.stat().st_ino == sentinel_ino


# ---------------------------------------------------------------------------
# DS-02D: ROCm runtime contract reconciliation (DS01-R04)
# ---------------------------------------------------------------------------

def test_ds02d_rocm_profiles_reconcile_legacy_64_and_rx9070_70():
    boot = BOOT.read_text(encoding="utf-8")
    for profile_key, ver_var in (("rocm6.4", "DRUMSEP_ROCM_TORCH_VERSION"), ("rocm7.0", "DRUMSEP_ROCM7_GFX1201_TORCH_VERSION")):
        m = re.search(rf'^{ver_var}="([^"]+)"', boot, re.M)
        assert m and m.group(1) == setup.DRUMSEP_ROCM_PROFILES[profile_key]["torch"]

    # Legacy 6.4 stack: passes CPU fallback and standalone/6.4 ROCm, rejected by RX 9070 7.0
    v64 = {k: setup.DRUMSEP_ROCM_PROFILES["rocm6.4"][k] for k in ("torch", "torchvision", "torchaudio")}
    mods64 = {k: types.SimpleNamespace(__version__=v) for k, v in v64.items()}
    mods64["torch"].version = types.SimpleNamespace(hip="6.4.43482", cuda=None)
    with patch.dict(sys.modules, mods64), patch.object(md, "version", side_effect=lambda n: (v64 | setup.DRUMSEP_MDXC_PINS)[n]):
        assert setup.evaluate_drumsep_runtime_dependencies(source="rocm", backend="cpu", check_imports=False, check_metadata=False)["ok"] is True
        assert setup.evaluate_drumsep_runtime_dependencies(source="rocm", backend="rocm", check_imports=False, check_metadata=False)["ok"] is True
        assert setup.evaluate_drumsep_runtime_dependencies(source="rocm", backend="rocm", rocm_profile="rocm6.4", check_imports=False, check_metadata=False)["ok"] is True
        assert setup.evaluate_drumsep_runtime_dependencies(source="rocm", backend="rocm", rocm_profile="rocm7.0", check_imports=False, check_metadata=False)["ok"] is False

    # RX 9070 7.0 stack: passes rocm7.0 with exact HIP 7.0.51831, rejected if wrong HIP or CUDA set
    v70 = {k: setup.DRUMSEP_ROCM_PROFILES["rocm7.0"][k] for k in ("torch", "torchvision", "torchaudio")}
    mods70 = {k: types.SimpleNamespace(__version__=v) for k, v in v70.items()}
    mods70["torch"].version = types.SimpleNamespace(hip="7.0.51831", cuda=None)
    with patch.dict(sys.modules, mods70), patch.object(md, "version", side_effect=lambda n: (v70 | setup.DRUMSEP_MDXC_PINS)[n]):
        assert setup.evaluate_drumsep_runtime_dependencies(source="rocm", backend="rocm", rocm_profile="rocm7.0", check_imports=False, check_metadata=False)["ok"] is True
        mods70["torch"].version = types.SimpleNamespace(hip="6.4", cuda=None)
        assert setup.evaluate_drumsep_runtime_dependencies(source="rocm", backend="rocm", rocm_profile="rocm7.0", check_imports=False, check_metadata=False)["ok"] is False

    # Unaccepted ROCm version rejected in both
    vbad = {"torch": "2.11.0+rocm7.0", "torchvision": "0.26.0+rocm7.0", "torchaudio": "2.11.0+rocm7.0"}
    mods_bad = {k: types.SimpleNamespace(__version__=v) for k, v in vbad.items()}
    mods_bad["torch"].version = types.SimpleNamespace(hip="7.0.51831", cuda=None)
    with patch.dict(sys.modules, mods_bad), patch.object(md, "version", side_effect=lambda n: (vbad | setup.DRUMSEP_MDXC_PINS)[n]):
        assert setup.evaluate_drumsep_runtime_dependencies(source="rocm", backend="rocm", check_imports=False, check_metadata=False)["ok"] is False


def test_ds02d_drum_probe_preserves_cpu_via_rocm_on_legacy_64(tmp_path):
    python = setup.drum_python(tmp_path, "rocm")
    python.parent.mkdir(parents=True)
    # Reuse FAKE_PYTHON swapped to legacy 2.9.1+rocm6.4 / hip 6.4.43482
    legacy_fake = (
        FAKE_PYTHON
        .replace('"2.10.0+rocm7.0"', '"2.9.1+rocm6.4"')
        .replace('"0.25.0+rocm7.0"', '"0.24.1+rocm6.4"')
        .replace('hip="7.0.51831"', 'hip="6.4.43482"')
    )
    python.write_text(f"#!{sys.executable}\n{legacy_fake}")
    python.chmod(0o700)
    vendor_core = str(ROOT / "scripts/reaper/vendor/stemwerk-core/src")
    res = setup.run_probe(python, setup.DRUM_PROBE, vendor_core, "rocm", str(INTERNAL))
    assert res["drum"] == {"cpu": True, "rocm": False, "cuda": False}
    assert res["dependency_consistency"]["ok"] is True


# ---------------------------------------------------------------------------
# DS-02E: Production resolver parity (DS01-R05)
# ---------------------------------------------------------------------------

def test_ds02e_production_pins_and_shell_contract_parity():
    boot = BOOT.read_text(encoding="utf-8")
    m = re.search(r'^DRUMSEP_NUMBA_VERSION="([^"]+)"', boot, re.M)
    assert m and m.group(1) == "0.65.1" == setup.DRUMSEP_MDXC_PINS["numba"]
    assert "0.68.1" not in shell_function("install_drumsep_mdxc_packages")
    assert "0.68.1" not in shell_function("write_drumsep_pip_constraints")
    # DS-03E: qualification drives the production orchestrator and the
    # unmodified bootstrap; it extracts no shell functions and lists no pins.
    qual_script = (ROOT / "tools/qualify_drumsep_resolver.py").read_text(encoding="utf-8")
    assert 'setup.bootstrap(base, models, "drumsep-runtime", "cpu")' in qual_script
    assert "shell_function" not in qual_script and "re.search" not in qual_script
    assert "0.65.1" not in qual_script and "numba==" not in qual_script
