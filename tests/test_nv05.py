"""NV-05 regressions: shared dependency-consistency contract, readiness parity, and repair."""
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest

from tests.test_nv_cuda_setup import GPU, ROOT, INTERNAL, shell_function
import stemwerk_component_setup as setup


def _fake_dist(name, version, requires=(), path=None):
    return SimpleNamespace(
        metadata={"Name": name},
        version=version,
        requires=list(requires),
        _path=path,
    )


def _write_dist_info(site_dir, name, version, requires=(), modules=()):
    dist_prefix = f"{name.replace('-', '_')}-{version}"
    dist_info = site_dir / f"{dist_prefix}.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    lines = ["Metadata-Version: 2.1", f"Name: {name}", f"Version: {version}"]
    lines.extend(f"Requires-Dist: {req}" for req in requires)
    (dist_info / "METADATA").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (dist_info / "WHEEL").write_text(
        "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        encoding="utf-8",
    )
    (dist_info / "RECORD").write_text("", encoding="utf-8")
    for mod in modules:
        mod_file = site_dir / f"{mod}.py"
        if not mod_file.exists():
            mod_file.write_text("__version__ = '0.0'\n", encoding="utf-8")
    return dist_info


def _build_pure_wheel(dest_dir, name, version, requires=(), module_files=None):
    dest_dir.mkdir(parents=True, exist_ok=True)
    dist_prefix = f"{name.replace('-', '_')}-{version}"
    whl = dest_dir / f"{dist_prefix}-py3-none-any.whl"
    pkg_mod = name.replace("-", "_")
    info = f"{dist_prefix}.dist-info"
    meta = ["Metadata-Version: 2.1", f"Name: {name}", f"Version: {version}"]
    meta.extend(f"Requires-Dist: {req}" for req in requires)
    files = module_files if module_files is not None else {f"{pkg_mod}/__init__.py": f"__version__ = {version!r}\n"}
    with zipfile.ZipFile(whl, "w") as zf:
        for rel, content in files.items():
            zf.writestr(rel, content)
        zf.writestr(f"{info}/METADATA", "\n".join(meta) + "\n")
        zf.writestr(
            f"{info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        zf.writestr(f"{info}/RECORD", "")
    return whl


def _create_isolated_main_venv(tmp_path, *, backend="cuda", corrupt=None):
    """Create a real venv (no pip/network) with realistic metadata and fake modules."""
    base = tmp_path / "base"
    venv = base / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    site = next(venv.glob("lib/python*/site-packages"))

    # Copy packaging from host site-packages into the isolated venv so -I -B has a parser.
    import packaging
    pkg_src = Path(packaging.__file__).resolve().parent
    shutil.copytree(pkg_src, site / "packaging")
    for dist_dir in pkg_src.parent.glob("packaging-*.dist-info"):
        shutil.copytree(dist_dir, site / dist_dir.name)
        break

    torch_ver = {
        "cuda": setup.CUDA_PROFILE["torch"],
        "rocm": "2.10.0+rocm7.0",
        "cpu": "2.5.1+cpu",
    }[backend]
    vision_ver = setup.CUDA_PROFILE["torchvision"] if backend == "cuda" else "0.20.1"
    audio_ver = setup.CUDA_PROFILE["torchaudio"] if backend == "cuda" else ("2.10.0+rocm7.0" if backend == "rocm" else "2.5.1")

    hip_val = "'7.0.51831'" if backend == "rocm" else "None"
    cuda_val = "'12.8'" if backend == "cuda" else "None"
    if backend == "rocm":
        dev_name = "AMD Radeon RX 9070"
        torch_extra = (
            f"__version__ = {torch_ver!r}\n"
            "from types import SimpleNamespace\n"
            f"version = SimpleNamespace(cuda={cuda_val}, hip={hip_val})\n"
            "class _Cuda:\n"
            "    @staticmethod\n    def is_available(): return True\n"
            "    @staticmethod\n    def device_count(): return 1\n"
            "    @staticmethod\n    def get_device_name(i): return 'AMD Radeon RX 9070'\n"
            "    @staticmethod\n    def get_device_properties(i): "
            "return SimpleNamespace(name='AMD Radeon RX 9070', gcnArchName='gfx1201', total_memory=16*1024**3, pciBusID='0000:03:00.0')\n"
            "    @staticmethod\n    def get_arch_list(): return ['gfx1201']\n"
            "cuda = _Cuda\n"
        )
    elif backend == "cuda":
        torch_extra = (
            f"__version__ = {torch_ver!r}\n"
            "from types import SimpleNamespace\n"
            f"version = SimpleNamespace(cuda={cuda_val}, hip={hip_val})\n"
            "class _Cuda:\n"
            "    @staticmethod\n    def init(): pass\n"
            "    @staticmethod\n    def is_available(): return True\n"
            "    @staticmethod\n    def device_count(): return 1\n"
            "    @staticmethod\n    def get_device_name(i): return 'NVIDIA GeForce RTX 3060 Laptop GPU'\n"
            "    @staticmethod\n    def get_device_capability(i): return (8, 6)\n"
            "    @staticmethod\n    def get_arch_list(): return ['sm_86']\n"
            "    @staticmethod\n    def get_device_properties(i): "
            "return SimpleNamespace(name='NVIDIA GeForce RTX 3060 Laptop GPU', major=8, minor=6, "
            "uuid='GPU-12345678-1234-1234-1234-123456789abc', total_memory=6*1024**3)\n"
            "cuda = _Cuda\n"
        )
    else:
        torch_extra = (
            f"__version__ = {torch_ver!r}\n"
            "from types import SimpleNamespace\n"
            "version = SimpleNamespace(cuda=None, hip=None)\n"
            "class _Cuda:\n"
            "    @staticmethod\n    def is_available(): return False\n"
            "    @staticmethod\n    def device_count(): return 0\n"
            "cuda = _Cuda\n"
        )

    (site / "torch.py").write_text(torch_extra, encoding="utf-8")
    (site / "torchvision.py").write_text(f"__version__ = {vision_ver!r}\n", encoding="utf-8")
    (site / "torchaudio.py").write_text(f"__version__ = {audio_ver!r}\n", encoding="utf-8")

    # Package audio_separator + stemwerk_core packages with submodules.
    asep_pkg = site / "audio_separator/separator/architectures"
    asep_pkg.mkdir(parents=True)
    (site / "audio_separator/__init__.py").write_text("__version__ = '0.23.0'\n", encoding="utf-8")
    (site / "audio_separator/separator/__init__.py").write_text("", encoding="utf-8")
    (site / "audio_separator/separator/architectures/__init__.py").write_text("", encoding="utf-8")
    (asep_pkg / "demucs_separator.py").write_text("", encoding="utf-8")

    core_pkg = site / "stemwerk_core"
    core_pkg.mkdir(parents=True)
    (core_pkg / "__init__.py").write_text("__version__ = '0.1.1'\n", encoding="utf-8")
    shutil.copy2(
        ROOT / "scripts/reaper/vendor/stemwerk-core/src/stemwerk_core/devices.py",
        core_pkg / "devices.py",
    )

    pinned_versions = {
        "torch": torch_ver,
        "torchvision": vision_ver,
        "torchaudio": audio_ver,
        "audio-separator": "0.23.0",
        "stemwerk-core": "0.1.1",
        "numpy": setup.CUDA_PROFILE["numpy"],
        "onnx": setup.CUDA_PROFILE["onnx"],
        "onnxruntime": setup.CUDA_PROFILE["onnxruntime"],
        "onnx2torch": setup.CUDA_PROFILE["onnx2torch"],
        "numba": setup.CUDA_PROFILE["numba"],
        "llvmlite": setup.CUDA_PROFILE["llvmlite"],
        "librosa": setup.CUDA_PROFILE["librosa"],
        "scipy": setup.CUDA_PROFILE["scipy"],
        "soundfile": setup.CUDA_PROFILE["soundfile"],
        "ml-collections": setup.CUDA_PROFILE["ml-collections"],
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
        "pooch": "1.8.2",
    }
    requires_map = {
        "audio-separator": [
            "beartype (<0.19.0,>=0.18.5)",
            "diffq (>=0.2)",
            "einops (>=0.7)",
            "julius (>=0.2)",
            "librosa (==0.11.0)",
            "ml-collections",
            "numpy (<2.0,>=1.23.5)",
            "onnx (>=1.14)",
            "onnx2torch (>=1.5)",
            "onnxruntime (>=1.17)",
            "pydub (>=0.25)",
            "PyYAML",
            "requests (>=2)",
            "resampy (>=0.4)",
            "rotary-embedding-torch (>=0.6.1,<0.7.0)",
            "samplerate",
            "scipy (>=1.13)",
            "six (>=1.16)",
            "tqdm",
            "pytest; extra == 'dev'",
            "pywin32; sys_platform == 'win32'",
        ],
        "stemwerk-core": ["soundfile"],
        "librosa": ["pooch (>=1.1)"],
    }

    mod_map = {
        "numpy": "numpy",
        "onnx": "onnx",
        "onnxruntime": "onnxruntime",
        "onnx2torch": "onnx2torch",
        "numba": "numba",
        "llvmlite": "llvmlite",
        "librosa": "librosa",
        "scipy": "scipy",
        "soundfile": "soundfile",
        "ml-collections": "ml_collections",
        "beartype": "beartype",
        "diffq": "diffq",
        "einops": "einops",
        "julius": "julius",
        "pydub": "pydub",
        "PyYAML": "yaml",
        "requests": "requests",
        "resampy": "resampy",
        "rotary-embedding-torch": "rotary_embedding_torch",
        "samplerate": "samplerate",
        "six": "six",
        "tqdm": "tqdm",
        "pooch": "pooch",
    }

    if corrupt == "version_conflict":
        pinned_versions["beartype"] = "0.19.0"

    for pkg, ver in pinned_versions.items():
        if corrupt == "withhold_beartype" and pkg == "beartype":
            continue
        if corrupt == "missing_transitive_pooch" and pkg == "pooch":
            continue
        mods = (mod_map[pkg],) if pkg in mod_map else ()
        if corrupt == "broken_beartype_module" and pkg == "beartype":
            mods = ()
        _write_dist_info(site, pkg, ver, requires_map.get(pkg, ()), mods)

    # Provide a valid dummy ffmpeg executable in base/bin so runtime_probes keeps main.
    ffmpeg = base / "bin/ffmpeg"
    ffmpeg.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    ffmpeg.chmod(0o755)
    return base, venv / "bin/python", site


def test_distribution_consistency_markers_extras_and_failures():
    healthy = [
        _fake_dist("top", "1.0.0", [
            "mid[gpu]>=1.0,<2.0",
            "winonly>=1.0; sys_platform == 'win32'",
            "devonly>=1.0; extra == 'dev'",
        ]),
        _fake_dist("mid", "1.2.0", ["leaf>=2.0", "gpuhelper>=0.5; extra == 'gpu'"]),
        _fake_dist("leaf", "2.1.0"),
        _fake_dist("gpuhelper", "0.9.0"),
    ]
    res = setup.evaluate_distribution_consistency(
        required_roots=("top",),
        distributions=healthy,
        environ={"sys_platform": "linux"},
    )
    assert res["ok"] is True and res["errors"] == []

    # Missing transitive extra dependency activated via mid[gpu] must fail.
    no_gpu_helper = [d for d in healthy if d.metadata["Name"] != "gpuhelper"]
    res_extra = setup.evaluate_distribution_consistency(
        required_roots=("top",),
        distributions=no_gpu_helper,
        environ={"sys_platform": "linux"},
    )
    assert not res_extra["ok"]
    assert any("missing_dependency:mid:gpuhelper" in e for e in res_extra["errors"])

    # Version constraint mismatch must fail.
    bad_leaf = [
        d if d.metadata["Name"] != "leaf" else _fake_dist("leaf", "1.9.0")
        for d in healthy
    ]
    res_conflict = setup.evaluate_distribution_consistency(
        required_roots=("top",),
        distributions=bad_leaf,
        environ={"sys_platform": "linux"},
    )
    assert not res_conflict["ok"]
    assert any("conflicting_dependency:mid:leaf==1.9.0" in e for e in res_conflict["errors"])

    # Duplicate canonical distributions at distinct paths must fail.
    dup = [*healthy, _fake_dist("Leaf", "2.2.0", path="/tmp/dup-leaf")]
    res_dup = setup.evaluate_distribution_consistency(
        required_roots=("top",),
        distributions=dup,
        environ={"sys_platform": "linux"},
    )
    assert not res_dup["ok"]
    assert "duplicate_distribution:leaf" in res_dup["errors"]

    # Corrupt metadata must fail closed.
    bad_meta = [*healthy, _fake_dist("broken", "not-a-valid-version!!!")]
    res_meta = setup.evaluate_distribution_consistency(
        required_roots=("top",),
        distributions=bad_meta,
        environ={"sys_platform": "linux"},
    )
    assert not res_meta["ok"]
    assert any(e.startswith("invalid_metadata:broken") for e in res_meta["errors"])

    # DrumSep diffq exemption applies only when explicitly allowed.
    drum_dists = [_fake_dist("audio-separator", "0.34.1", ["diffq>=0.2", "beartype>=0.18.5"]), _fake_dist("beartype", "0.18.5")]
    assert not setup.evaluate_distribution_consistency(distributions=drum_dists)["ok"]
    assert setup.evaluate_distribution_consistency(
        distributions=drum_dists,
        allowed_missing={"audio-separator": {"diffq"}},
    )["ok"]


def test_dependency_parser_unavailable_fails_closed(monkeypatch):
    monkeypatch.setattr(setup, "_load_packaging_helpers", lambda: None)
    res = setup.evaluate_distribution_consistency(required_roots=("audio-separator",))
    assert res["ok"] is False
    assert res["errors"] == ["dependency_metadata_parser_unavailable"]


@pytest.mark.parametrize("backend", ["cuda", "rocm", "cpu"])
@pytest.mark.parametrize("corrupt", [
    None,
    "withhold_beartype",
    "missing_transitive_pooch",
    "version_conflict",
    "broken_beartype_module",
])
def test_main_probe_and_readiness_parity_across_backends(tmp_path, monkeypatch, backend, corrupt):
    base, py, _ = _create_isolated_main_venv(tmp_path, backend=backend, corrupt=corrupt)
    vendor_core = str(ROOT / "scripts/reaper/vendor/stemwerk-core/src")
    probe = setup.run_probe(py, setup.MAIN_PROBE, vendor_core, str(INTERNAL))
    group_only = corrupt in {"withhold_beartype", "broken_beartype_module"}
    core_healthy = corrupt is None or group_only

    assert probe["dependency_consistency"]["ok"] is core_healthy
    assert probe["torch_stack"][backend] is True
    if backend == "cuda":
        assert probe["device_qualified"]["cuda"] is True
        assert probe["main"]["cuda"] is core_healthy
        assert probe["main"]["cpu"] is core_healthy
    elif backend == "rocm":
        assert probe["device_qualified"]["rocm"] is True
        assert probe["main"]["rocm"] is core_healthy
        assert probe["main"]["cpu"] is core_healthy
    else:
        assert probe["main"]["cpu"] is core_healthy
        assert probe["main"]["rocm"] is False
        assert probe["main"]["cuda"] is False

    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    hardware = (
        [GPU]
        if backend == "cuda"
        else ([{"device": "0x7550", "arch": "gfx1201", "simd_count": 112}] if backend == "rocm" else [])
    )
    plan = setup.make_plan(["vocals_hq", "vocal_dereverb"], base / "models", "Linux", "x86_64")
    rows = setup.readiness(plan, probe, base, hardware, cache=base / "models")
    expected_ready = "ready" if core_healthy else ("runtime_unverified" if backend == "cpu" else "backend_unverified")
    assert rows["normal_stems"][backend] == expected_ready
    if not core_healthy:
        assert rows["normal_stems"]["runtime_details"][backend] == "dependency_consistency_failed"
    if corrupt is not None:
        assert rows["vocals_hq"][backend] != "ready"
        assert rows["vocal_dereverb"][backend] != "ready"
    else:
        assert rows["vocals_hq"][backend] == "ready"
        assert rows["vocal_dereverb"][backend] == "ready"


def test_check_only_inspect_and_plan_are_non_mutating_on_broken_venv(tmp_path):
    base, _, site = _create_isolated_main_venv(tmp_path, backend="cpu", corrupt="withhold_beartype")
    models = tmp_path / "models"
    before = sorted((str(p.relative_to(base)), p.stat().st_mtime_ns) for p in base.rglob("*") if p.is_file())
    for action in ("inspect", "plan"):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(INTERNAL / "stemwerk_component_setup.py"), action,
             "--base", str(base), "--models", str(models), "--backend", "cpu"],
            capture_output=True, text=True, check=True,
        )
        payload = json.loads(proc.stdout.splitlines()[-1])
        assert payload["ok"] is True
        assert payload["readiness"]["normal_stems"]["cpu"] == "models_missing"
        assert payload["readiness"]["vocals_hq"]["cpu"] == "runtime_unverified"
        if action == "plan":
            assert payload["storage_estimate"]["runtime_needed"] is False
    after = sorted((str(p.relative_to(base)), p.stat().st_mtime_ns) for p in base.rglob("*") if p.is_file())
    assert before == after
    assert not models.exists()
    assert not (site / "beartype.py").exists()


def test_bootstrap_probe_and_verify_helpers_reject_missing_beartype(tmp_path):
    base, py, _ = _create_isolated_main_venv(tmp_path, backend="cpu", corrupt="withhold_beartype")
    boot = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").read_text(encoding="utf-8")
    probe_fn = shell_function("probe_main_runtime_ready")
    verify_fn = shell_function("verify_audio_separator_runtime_deps")
    script = f'''set -u
SCRIPT_DIR={str(ROOT / "scripts/reaper")!r}
VENV_PY={str(py)!r}
BACKEND=cpu
AUDIO_SEPARATOR_IMPORT=unknown
AUDIO_SEPARATOR_DEPS_COMPLETE=unknown
BACKEND_DEPS_COMPLETE=unknown
BACKEND_DEPS_REASON=
log_step() {{ printf '%s\\n' "$*"; }}
{probe_fn}
{verify_fn}
rc_verify=0
verify_audio_separator_runtime_deps || rc_verify=$?
rc_probe=0
out_probe="$(probe_main_runtime_ready {str(py)!r} cpu)" || rc_probe=$?
printf 'VERIFY_RC=%s DEPS=%s PROBE_RC=%s PROBE=%s\\n' "$rc_verify" "$AUDIO_SEPARATOR_DEPS_COMPLETE" "$rc_probe" "$out_probe"
'''
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert "VERIFY_RC=1 DEPS=no PROBE_RC=0" in p.stdout
    assert "missing|" in p.stdout


def test_repair_targets_distinguish_broken_module_from_missing_pkg(tmp_path):
    base, py, _ = _create_isolated_main_venv(tmp_path, backend="cpu", corrupt="broken_beartype_module")
    code = (
        f"import json, sys; sys.path.insert(0, {str(INTERNAL)!r}); "
        "import stemwerk_component_setup as s; "
        "r = s.evaluate_main_runtime_dependencies(scope='audio_separator'); "
        "print(json.dumps({'report': r, 'targets': s.repair_targets_for_main_dependencies(r)}))"
    )
    p = subprocess.run([str(py), "-I", "-B", "-c", code], capture_output=True, text=True, check=True)
    data = json.loads(p.stdout)
    assert not data["report"]["ok"]
    assert not data["report"]["component_dependencies"]["roformer"]["ok"]
    assert data["targets"]["force_reinstall_no_deps"] == ["beartype==0.18.5"]
    assert "torch" not in data["targets"]["force_reinstall_no_deps"]
    assert "torch" not in data["targets"]["install_packages"]


def _setup_real_repair_fixture(tmp_path, monkeypatch, *, corrupt_mode="withhold_beartype", drop_beartype_wheel=False):
    _, _, site = _create_isolated_main_venv(tmp_path, backend="cuda", corrupt=None)
    real_base = tmp_path / "real_base"
    venv = real_base / ".venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    vpy = venv / "bin/python"
    wheels_dir = tmp_path / "wheels"

    for pkg, reqs in (
        ("beartype", ["six"]),
        ("six", []),
        ("soundfile", []),
        ("stemwerk-core", ["soundfile"]),
        ("onnxruntime", []),
        ("audio-separator", ["beartype (<0.19.0,>=0.18.5)", "numpy (<2.0)", "onnxruntime"]),
    ):
        ver = {
            "beartype": "0.18.5",
            "six": "1.17.0",
            "soundfile": "0.14.0",
            "stemwerk-core": "0.1.1",
            "onnxruntime": "1.29.0",
            "audio-separator": "0.23.0",
        }[pkg]
        if pkg == "audio-separator":
            files = {
                "audio_separator/__init__.py": "__version__ = '0.23.0'\n",
                "audio_separator/separator/__init__.py": "",
                "audio_separator/separator/architectures/__init__.py": "",
                "audio_separator/separator/architectures/demucs_separator.py": "",
            }
        elif pkg == "stemwerk-core":
            files = {
                "stemwerk_core/__init__.py": "__version__ = '0.1.1'\n",
                "stemwerk_core/devices.py": (ROOT / "scripts/reaper/vendor/stemwerk-core/src/stemwerk_core/devices.py").read_text(encoding="utf-8"),
            }
        else:
            files = None
        _build_pure_wheel(wheels_dir, pkg, ver, reqs, files)

    for pkg, ver in (
        ("numpy", setup.CUDA_PROFILE["numpy"]),
        ("onnx", setup.CUDA_PROFILE["onnx"]),
        ("onnx2torch", setup.CUDA_PROFILE["onnx2torch"]),
        ("numba", setup.CUDA_PROFILE["numba"]),
        ("llvmlite", setup.CUDA_PROFILE["llvmlite"]),
        ("librosa", setup.CUDA_PROFILE["librosa"]),
        ("scipy", setup.CUDA_PROFILE["scipy"]),
        ("ml-collections", setup.CUDA_PROFILE["ml-collections"]),
        ("diffq", "0.2.4"),
        ("einops", "0.8.2"),
        ("julius", "0.2.7"),
        ("pydub", "0.25.1"),
        ("PyYAML", "6.0.3"),
        ("requests", "2.32.3"),
        ("resampy", "0.4.3"),
        ("rotary-embedding-torch", "0.6.5"),
        ("samplerate", "0.1.0"),
        ("tqdm", "4.67.3"),
    ):
        extra_files = {"yaml/__init__.py": "__version__ = '6.0.3'\n"} if pkg == "PyYAML" else None
        _build_pure_wheel(wheels_dir, pkg, ver, module_files=extra_files)

    install_pkgs = [
        "audio-separator==0.23.0", "stemwerk-core==0.1.1", "numpy==" + setup.CUDA_PROFILE["numpy"],
        "onnx==" + setup.CUDA_PROFILE["onnx"], "onnxruntime==" + setup.CUDA_PROFILE["onnxruntime"],
        "onnx2torch==" + setup.CUDA_PROFILE["onnx2torch"], "numba==" + setup.CUDA_PROFILE["numba"],
        "llvmlite==" + setup.CUDA_PROFILE["llvmlite"], "librosa==" + setup.CUDA_PROFILE["librosa"],
        "scipy==" + setup.CUDA_PROFILE["scipy"], "soundfile==" + setup.CUDA_PROFILE["soundfile"],
        "ml-collections==" + setup.CUDA_PROFILE["ml-collections"], "diffq==0.2.4", "einops==0.8.2",
        "julius==0.2.7", "pydub==0.25.1", "PyYAML==6.0.3", "requests==2.32.3", "resampy==0.4.3",
        "rotary-embedding-torch==0.6.5", "samplerate==0.1.0", "tqdm==4.67.3",
    ]
    subprocess.run(
        [str(vpy), "-m", "pip", "install", "-q", "--no-index", "--find-links", str(wheels_dir), *install_pkgs],
        check=True,
    )

    vsite = next(venv.glob("lib/python*/site-packages"))
    for fname in ("torch.py", "torchvision.py", "torchaudio.py"):
        shutil.copy2(site / fname, vsite / fname)
    for pkg, ver in (
        ("torch", setup.CUDA_PROFILE["torch"]),
        ("torchvision", setup.CUDA_PROFILE["torchvision"]),
        ("torchaudio", setup.CUDA_PROFILE["torchaudio"]),
    ):
        _write_dist_info(vsite, pkg, ver)
    torch_stat = (vsite / "torch.py").stat()

    ffmpeg = real_base / "bin/ffmpeg"
    ffmpeg.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    ffmpeg.chmod(0o755)

    if corrupt_mode == "withhold_beartype":
        shutil.rmtree(vsite / "beartype")
        for d in list(vsite.glob("beartype-*.dist-info")):
            shutil.rmtree(d)
    elif corrupt_mode == "broken_beartype_module":
        shutil.rmtree(vsite / "beartype")

    if drop_beartype_wheel:
        for whl in wheels_dir.glob("beartype-*.whl"):
            whl.unlink()

    models = tmp_path / "models"
    models.mkdir()
    (real_base / "logs").mkdir()
    constraints = tmp_path / "constraints.txt"
    constraints.write_text("torch==2.10.0+cu128\nnumpy==1.26.4\n", encoding="utf-8")
    boot_calls = []

    def repair_bootstrap(base_arg, cache_arg, mode, backend, **kwargs):
        boot_calls.append((mode, backend))
        boot_script = f'''set -eu
SCRIPT_DIR={str(ROOT / "scripts/reaper")!r}
RUNTIME_BASE={str(base_arg)!r}
VENV_PY={str(vpy)!r}
LOG_FILE={str(base_arg / "logs/components.log")!r}
CONSTRAINTS_FILE={str(constraints)!r}
BACKEND=cuda
COMPONENT_BACKEND=cuda
PACKAGE=audio-separator==0.23.0
ONNX_PACKAGE=onnxruntime=={setup.CUDA_PROFILE["onnxruntime"]}
ACTIVE_TORCH_VERSION={setup.CUDA_PROFILE["torch"]}
ACTIVE_TORCHVISION_VERSION={setup.CUDA_PROFILE["torchvision"]}
ACTIVE_TORCHAUDIO_VERSION={setup.CUDA_PROFILE["torchaudio"]}
PINNED_TORCH_VERSION=2.5.1
PINNED_TORCHVISION_VERSION=0.20.1
PINNED_TORCHAUDIO_VERSION=2.5.1
PINNED_NUMPY_VERSION={setup.CUDA_PROFILE["numpy"]}
PINNED_NUMBA_VERSION={setup.CUDA_PROFILE["numba"]}
PINNED_LLVM_VERSION={setup.CUDA_PROFILE["llvmlite"]}
TORCH_STACK_INSTALLED_THIS_RUN=0
STATUS=ok
STATUS_REASON=
BACKEND_REASON=
BACKEND_DEPS_COMPLETE=unknown
BACKEND_DEPS_REASON=
AUDIO_SEPARATOR_IMPORT=unknown
AUDIO_SEPARATOR_DEPS_COMPLETE=unknown
log_step() {{ printf '%s\\n' "$*" >> "$LOG_FILE"; }}
log_stage() {{ printf 'STAGE: %s\\n' "$*" >> "$LOG_FILE"; }}
set_status() {{ STATUS="$1"; STATUS_REASON="$2"; }}
is_managed_python_312_linux_x86_64() {{ return 1; }}
detect_build_tools_missing_log() {{ return 1; }}
mark_build_tools_missing() {{ :; }}
pip_install_with_scope() {{
  _scope="$1"; _py="$2"; shift 2
  "$_py" -m pip install --no-index --find-links {str(wheels_dir)!r} "$@"
}}
{shell_function("audio_dependency_failure_is_deterministic")}
{shell_function("verify_audio_separator_runtime_deps")}
{shell_function("verify_current_torch_stack")}
{shell_function("assert_pinned_torch_stack")}
{shell_function("enforce_runtime_python_pins")}
'''
        boot_text = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").read_text(encoding="utf-8")
        s1 = boot_text.index('    log_stage "Checking/installing audio_separator"')
        e1 = boot_text.index('set_progress "4" "${STEP_TOTAL}" "Checking FFmpeg"', s1)
        s2 = boot_text.index('  RUNTIME_VERIFY_PROBE=$(')
        e2 = boot_text.index('  if [ $? -ne 0 ]; then', s2)
        repair_block = "if true; then\n  if true; then\n" + boot_text[s1:e1]
        full_sh = boot_script + "\n" + repair_block + "\n" + boot_text[s2:e2] + '''
if [ "${STATUS}" != "ok" ] || [ "${RUNTIME_VERIFY_PROBE}" != "ok" ]; then
  echo "FAIL_STATUS=${STATUS} REASON=${STATUS_REASON} PROBE=${RUNTIME_VERIFY_PROBE}" >&2
  exit 1
fi
'''
        res = subprocess.run(["bash", "-c", full_sh], capture_output=True, text=True)
        (base_arg / "state/bootstrap.env").write_text(
            f"PROVISIONING_ATTEMPT_ID={kwargs['attempt_id']}\nSTATUS={'ok' if res.returncode == 0 else 'deps_failed'}\n"
            f"STATUS_REASON={'' if res.returncode == 0 else 'audio_separator_install_failed'}\n",
            encoding="utf-8",
        )
        if res.returncode != 0:
            err = ValueError("runtime_provision_failed")
            err.returncode = res.returncode
            raise err

    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [GPU])
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *_: None)
    monkeypatch.setattr(setup, "_bootstrap_process", repair_bootstrap)
    return real_base, vpy, vsite, models, torch_stat, boot_calls


def test_withheld_beartype_triggers_repair_preserves_torch_and_verifies_freshly(tmp_path, monkeypatch):
    """Real pip repair against local tiny wheels: no network, torch preserved, fresh post-repair check."""
    real_base, vpy, vsite, models, torch_stat, boot_calls = _setup_real_repair_fixture(
        tmp_path, monkeypatch, corrupt_mode="withhold_beartype"
    )
    assert subprocess.run([str(vpy), "-m", "pip", "check"], capture_output=True).returncode == 1
    vendor_core = str(ROOT / "scripts/reaper/vendor/stemwerk-core/src")
    pre_probe = setup.run_probe(vpy, setup.MAIN_PROBE, vendor_core, str(INTERNAL))
    assert pre_probe["torch_stack"]["cuda"] is True
    assert pre_probe["dependency_consistency"]["ok"] is True
    assert pre_probe["main"]["cuda"] is True
    assert pre_probe["viperx"]["cuda"] is False

    plan = setup.make_plan(["vocals_hq"], models, "Linux", "x86_64")
    events = []
    errors = setup.apply_selection(real_base, models, plan, "Linux", "x86_64", "cuda", None, events.append)
    assert errors == {}, (real_base / "logs/components.log").read_text()
    assert boot_calls == [("component-main", "cuda")]
    assert any(ev.get("event") == "component_ready" and ev.get("component") == "vocals_hq" for ev in events)
    assert (vsite / "torch.py").stat().st_ino == torch_stat.st_ino
    assert (vsite / "torch.py").stat().st_mtime_ns == torch_stat.st_mtime_ns
    assert "torch_pin_reapply_skipped=current_stack_already_matches_requested_pin" in (real_base / "logs/components.log").read_text()
    assert subprocess.run([str(vpy), "-m", "pip", "check"], capture_output=True).returncode == 0

    # Healthy repeat Apply must remain idempotent (no bootstrap call).
    events2 = []
    errors2 = setup.apply_selection(real_base, models, plan, "Linux", "x86_64", "cuda", None, events2.append)
    assert errors2 == {}
    assert len(boot_calls) == 1


def test_broken_module_with_intact_metadata_repairs_via_targeted_force_reinstall(tmp_path, monkeypatch):
    real_base, vpy, vsite, models, torch_stat, boot_calls = _setup_real_repair_fixture(
        tmp_path, monkeypatch, corrupt_mode="broken_beartype_module"
    )
    plan = setup.make_plan(["vocals_hq"], models, "Linux", "x86_64")
    events = []
    errors = setup.apply_selection(real_base, models, plan, "Linux", "x86_64", "cuda", None, events.append)
    log_text = (real_base / "logs/components.log").read_text()
    assert errors == {}, log_text
    assert boot_calls == [("component-main", "cuda")]
    assert "Attempting targeted non-torch package repair" in log_text
    assert (vsite / "torch.py").stat().st_ino == torch_stat.st_ino
    assert subprocess.run([str(vpy), "-m", "pip", "check"], capture_output=True).returncode == 0


def test_unrepairable_dependency_failure_fails_closed_without_ready(tmp_path, monkeypatch):
    real_base, vpy, vsite, models, torch_stat, boot_calls = _setup_real_repair_fixture(
        tmp_path, monkeypatch, corrupt_mode="withhold_beartype", drop_beartype_wheel=True
    )
    plan = setup.make_plan(["vocals_hq"], models, "Linux", "x86_64")
    events = []
    errors = setup.apply_selection(real_base, models, plan, "Linux", "x86_64", "cuda", None, events.append)
    assert errors == {"vocals_hq": "runtime_provision_failed"}
    assert boot_calls == [("component-main", "cuda")]
    assert not any(ev.get("event") == "component_ready" and ev.get("component") == "vocals_hq" for ev in events)
    receipt = setup.read_attempt(real_base / "state/provisioning_latest_vocals_hq.env")
    assert receipt["STATUS"] == "failed"
    assert (vsite / "torch.py").stat().st_ino == torch_stat.st_ino


def test_post_repair_verification_failure_still_blocks_apply_success(tmp_path, monkeypatch):
    base, py, _ = _create_isolated_main_venv(tmp_path, backend="cuda", corrupt="withhold_beartype")
    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [GPU])
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *_: None)
    # Simulate bootstrap returning 0 without actually repairing beartype.
    monkeypatch.setattr(setup, "_bootstrap_process", lambda *a, **kw: None)

    plan = setup.make_plan(["vocals_hq"], models, "Linux", "x86_64")
    events = []
    errors = setup.apply_selection(base, models, plan, "Linux", "x86_64", "cuda", None, events.append)
    assert errors == {"vocals_hq": "verification_failed"}
    assert not any(ev.get("event") == "component_ready" and ev.get("component") == "vocals_hq" for ev in events)
    receipt = setup.read_attempt(base / "state/provisioning_latest_vocals_hq.env")
    assert receipt["STATUS"] == "failed" and receipt["STATUS_REASON"] == "verification_failed"


def test_drum_identity_source_normalization_remains_valid_after_nv05(tmp_path):
    python = setup.drum_python(tmp_path, "rocm")
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    (python.parent.parent / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    for asset in setup.MODELS["drumsep"]["assets"]:
        (tmp_path / asset["file"]).write_bytes(b"x")
    current_id = setup.drum_identity(tmp_path, tmp_path, "rocm", stage_g=False)
    legacy_id = setup.drum_identity(tmp_path, tmp_path, "rocm", stage_g=True)
    assert current_id and len(current_id) == 64
    assert legacy_id and len(legacy_id) == 64
