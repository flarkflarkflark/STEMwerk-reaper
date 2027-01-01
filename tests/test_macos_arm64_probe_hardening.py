"""Regression tests for fail-closed APPLE_MPS_PROBE core verification."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SETUP_DIR = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(SETUP_DIR))

import stemwerk_component_setup as scs  # noqa: E402


def _run_apple_mps_probe(
    vendor_arg,
    *,
    mps_built: bool = True,
    mps_available: bool = True,
    ambient_dir: Path | None = None,
    preload_ambient: bool = False,
):
    """Execute the exact APPLE_MPS_PROBE source in an isolated subprocess with mocked deps."""
    harness = f"""
import sys, types
mps = types.SimpleNamespace(
    is_built=lambda: {mps_built!r},
    is_available=lambda: {mps_available!r},
)
torch_mod = types.ModuleType("torch")
torch_mod.backends = types.SimpleNamespace(mps=mps)
sys.modules["torch"] = torch_mod
for _name in ("torchaudio", "audio_separator", "onnxruntime", "numpy"):
    sys.modules[_name] = types.ModuleType(_name)
ambient = {str(ambient_dir) if ambient_dir is not None else ""!r}
if ambient:
    sys.path.append(ambient)
if {preload_ambient!r}:
    import stemwerk_core  # noqa: F401
sys.argv = ["probe"] + ({[vendor_arg]!r} if {vendor_arg is not None!r} else [])
exec({scs.APPLE_MPS_PROBE!r}, {{"__name__": "__main__"}})
"""
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", harness],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    return json.loads(proc.stdout.splitlines()[-1])


def _write_valid_fake_core(vendor_dir: Path) -> Path:
    pkg = vendor_dir / "stemwerk_core"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "devices.py").write_text("QUALIFIED = True\n", encoding="utf-8")
    (pkg / "__init__.py").write_text(
        "from . import devices\n__all__ = ['devices']\n", encoding="utf-8"
    )
    return pkg


def _assert_all_components(result: dict, *, cpu: bool, mps: bool):
    for key in ("main", "viperx", "foxjoy", "drum_sources"):
        assert result[key] == {"cpu": cpu, "mps": mps}, f"{key}: {result[key]}"


def test_missing_vendored_core_fails_closed(tmp_path):
    res = _run_apple_mps_probe(str(tmp_path / "missing"))
    assert res["core_ok"] is False
    assert res["core_error"] == "missing_vendored_core"
    assert res["core_source"] == ""
    _assert_all_components(res, cpu=False, mps=False)


def test_broken_vendored_core_import_fails_closed(tmp_path):
    pkg = tmp_path / "broken" / "stemwerk_core"
    pkg.mkdir(parents=True)
    (pkg / "devices.py").write_text("QUALIFIED = True\n", encoding="utf-8")
    (pkg / "__init__.py").write_text("raise RuntimeError('broken core')\n", encoding="utf-8")
    res = _run_apple_mps_probe(str(tmp_path / "broken"))
    assert res["core_ok"] is False
    assert res["core_error"] == "vendored_core_import_failed:RuntimeError"
    _assert_all_components(res, cpu=False, mps=False)


def test_ambient_core_cannot_mask_missing_or_broken_vendored_core(tmp_path):
    ambient = tmp_path / "ambient_site_packages"
    _write_valid_fake_core(ambient)

    res_missing = _run_apple_mps_probe(
        str(tmp_path / "missing"),
        ambient_dir=ambient,
        preload_ambient=True,
    )
    assert res_missing["core_ok"] is False
    assert res_missing["core_error"] == "missing_vendored_core"
    _assert_all_components(res_missing, cpu=False, mps=False)

    broken = tmp_path / "broken" / "stemwerk_core"
    broken.mkdir(parents=True)
    (broken / "devices.py").write_text("QUALIFIED = True\n", encoding="utf-8")
    (broken / "__init__.py").write_text("raise ImportError('broken init')\n", encoding="utf-8")
    res_broken = _run_apple_mps_probe(
        str(tmp_path / "broken"),
        ambient_dir=ambient,
        preload_ambient=True,
    )
    assert res_broken["core_ok"] is False
    assert res_broken["core_error"] == "vendored_core_import_failed:ImportError"
    _assert_all_components(res_broken, cpu=False, mps=False)


def test_missing_vendored_core_arg_fails_closed(tmp_path):
    ambient = tmp_path / "ambient_site_packages"
    _write_valid_fake_core(ambient)
    res = _run_apple_mps_probe(None, ambient_dir=ambient, preload_ambient=True)
    assert res["core_ok"] is False
    assert res["core_error"] == "missing_vendored_core_arg"
    _assert_all_components(res, cpu=False, mps=False)


def test_valid_vendored_core_succeeds(tmp_path):
    vendor_dir = tmp_path / "vendor_src"
    _write_valid_fake_core(vendor_dir)
    res = _run_apple_mps_probe(str(vendor_dir), mps_built=True, mps_available=True)
    assert res["core_ok"] is True
    assert res["core_source"] == "vendored"
    assert res["core_error"] == ""
    _assert_all_components(res, cpu=True, mps=True)


def test_unavailable_mps_keeps_cpu_ready(tmp_path):
    vendor_dir = tmp_path / "vendor_src"
    _write_valid_fake_core(vendor_dir)
    res = _run_apple_mps_probe(str(vendor_dir), mps_built=True, mps_available=False)
    assert res["core_ok"] is True
    assert res["core_source"] == "vendored"
    assert res["mps_built"] is True
    assert res["mps_available"] is False
    _assert_all_components(res, cpu=True, mps=False)


def _escape_package_files(package, external_package):
    """Make package/*.py resolve outside the vendor directory.

    File symlinks need a privilege on Windows; a directory junction is the
    unprivileged way to produce the same escape there.
    """
    try:
        for name in ("__init__.py", "devices.py"):
            (package / name).symlink_to(external_package / name)
    except OSError:
        if os.name != "nt":
            raise
        package.rmdir()
        _junction(package, external_package)


def _junction(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def _link_directory(link, target):
    try:
        link.symlink_to(target)
    except OSError:
        if os.name != "nt":
            raise
        _junction(link, target)


def test_symlinked_escape_core_fails_closed(tmp_path):
    external = tmp_path / "external_core"
    ext_pkg = _write_valid_fake_core(external)
    vendor_dir = tmp_path / "vendor_src"
    pkg = vendor_dir / "stemwerk_core"
    pkg.mkdir(parents=True)
    _escape_package_files(pkg, ext_pkg)
    res = _run_apple_mps_probe(str(vendor_dir))
    assert res["core_ok"] is False
    assert res["core_error"] == "vendored_core_path_mismatch"
    _assert_all_components(res, cpu=False, mps=False)


def test_symlinked_escape_core_rejected_before_module_execution(tmp_path):
    sentinel = tmp_path / "executed.sentinel"
    external = tmp_path / "external_core"
    ext_pkg = external / "stemwerk_core"
    ext_pkg.mkdir(parents=True)
    (ext_pkg / "devices.py").write_text(
        f"open({str(sentinel)!r}, 'w', encoding='utf-8').write('devices')\n",
        encoding="utf-8",
    )
    (ext_pkg / "__init__.py").write_text(
        f"open({str(sentinel)!r}, 'w', encoding='utf-8').write('init')\nfrom . import devices\n",
        encoding="utf-8",
    )
    # Symlink the entire package directory outside vendor_dir.
    vendor_dir = tmp_path / "vendor_src"
    vendor_dir.mkdir(parents=True)
    _link_directory(vendor_dir / "stemwerk_core", ext_pkg)

    res = _run_apple_mps_probe(str(vendor_dir))
    assert res["core_ok"] is False
    assert res["core_error"] == "vendored_core_path_mismatch"
    assert not sentinel.exists(), "escaped module code must never execute"
    _assert_all_components(res, cpu=False, mps=False)

    # Also verify file-level symlink escape never executes module code.
    vendor_dir2 = tmp_path / "vendor_src_files"
    pkg2 = vendor_dir2 / "stemwerk_core"
    pkg2.mkdir(parents=True)
    _escape_package_files(pkg2, ext_pkg)

    res2 = _run_apple_mps_probe(str(vendor_dir2))
    assert res2["core_ok"] is False
    assert res2["core_error"] == "vendored_core_path_mismatch"
    assert not sentinel.exists(), "symlinked escaped file must never execute"
    _assert_all_components(res2, cpu=False, mps=False)
