"""Deterministic Stage I3 tests: shared wheelcache, incremental provisioning, repair, estimates, progress."""
import concurrent.futures
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))

import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wheel_cache


def _build_wheel(dest_dir: Path, pkg: str, version: str, py_tag: str = "cp312", abi_tag: str = "cp312",
                 plat_tag: str = "manylinux_2_28_x86_64", extra_bytes: bytes = b"payload") -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dist = pkg.replace("-", "_")
    name = f"{dist}-{version}-{py_tag}-{abi_tag}-{plat_tag}.whl"
    whl_path = dest_dir / name
    dist_info = f"{dist}-{version}.dist-info"
    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{dist}/__init__.py", f'__version__ = "{version}"\n')
        zf.writestr(f"{dist}/blob.bin", extra_bytes)
        zf.writestr(f"{dist_info}/METADATA", f"Metadata-Version: 2.1\nName: {pkg}\nVersion: {version}\n")
        zf.writestr(f"{dist_info}/WHEEL", f"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: false\nTag: {py_tag}-{abi_tag}-{plat_tag}\n")
        zf.writestr(f"{dist_info}/RECORD", "")
    return whl_path


def _install_fake_pip_python(path: Path, upstream_index: Path, log_file: Path, *,
                             abi: str = "cp312", fail_download: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    helper = path.with_name("_fake_pip_driver.py")
    helper.write_text(f'''import hashlib, json, os, runpy, shutil, sys, zipfile
from pathlib import Path

UPSTREAM = Path({str(upstream_index)!r})
LOG = Path({str(log_file)!r})
ABI = {abi!r}
FAIL_DL = {fail_download!r}
SITE = Path(__file__).resolve().parent / "site-packages"

args = sys.argv[1:]
if len(args) >= 2 and args[0] == "-B" and args[1].endswith(".py"):
    sys.argv = [args[1], *args[2:]]
    runpy.run_path(args[1], run_name="__main__")
    raise SystemExit(0)
if len(args) >= 2 and args[0] == "-c":
    if "sys.version_info" in args[1]:
        minor = ABI.replace("cp3", "")
        print(f"cp3{{minor}}|Linux|x86_64")
        raise SystemExit(0)
    exec(args[1])
    raise SystemExit(0)

if args[:3] == ["-m", "pip", "download"]:
    dest = None
    specs = []
    idx_url = "pypi"
    find_links = []
    i = 3
    while i < len(args):
        if args[i] == "--dest":
            dest = Path(args[i + 1]); i += 2
        elif args[i] == "--index-url":
            idx_url = args[i + 1]; i += 2
        elif args[i] == "--find-links":
            find_links.append(Path(args[i + 1])); i += 2
        elif args[i] == "-r":
            for line in Path(args[i + 1]).read_text().splitlines():
                spec, _, digest = line.partition(" --hash=sha256:")
                specs.append((spec.strip(), digest.strip()))
            i += 2
        elif args[i] in ("-c", "--cache-dir", "--log"):
            i += 2
        elif args[i].startswith("-"):
            i += 1
        else:
            specs.append((args[i], None)); i += 1
    if FAIL_DL:
        (dest / "partial.whl").write_bytes(b"corrupt-partial")
        raise SystemExit(9)
    slug = "rocm7.0" if "rocm7.0" in idx_url else ("cpu" if idx_url.endswith("/cpu") else "pypi")
    bucket_dir = UPSTREAM / slug
    records = []
    for spec, digest in specs:
        pkg, ver = spec.split("==", 1)
        dist = pkg.replace("-", "_")
        matches = [m for m in bucket_dir.glob(f"{{dist}}-{{ver}}-*.whl")
                   if digest is None or hashlib.sha256(m.read_bytes()).hexdigest() == digest]
        if not matches:
            raise SystemExit(3)
        for m in matches:
            shutil.copy2(m, dest / m.name)
            records.append({{"event": "download", "pkg": pkg, "ver": ver, "slug": slug, "file": m.name}})
    with LOG.open("a", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\\n")
    raise SystemExit(0)

if args[:3] == ["-m", "pip", "install"]:
    dry = "--dry-run" in args
    no_index = "--no-index" in args
    links = []
    specs = []
    hashes = {{}}
    report = None
    idx_url = "pypi"
    i = 3
    while i < len(args):
        if args[i] == "--find-links":
            links.append(Path(args[i + 1])); i += 2
        elif args[i] == "--report":
            report = Path(args[i + 1]); i += 2
        elif args[i] in ("-c", "--cache-dir", "--index-url", "--log"):
            if args[i] == "--index-url":
                idx_url = args[i + 1]
            i += 2
        elif args[i] == "-r":
            for line in Path(args[i + 1]).read_text().splitlines():
                spec, _, digest = line.partition(" --hash=sha256:")
                specs.append(spec.strip()); hashes[spec.strip()] = digest.strip()
            i += 2
        elif args[i] in ("--dry-run", "--no-index", "--no-cache-dir", "--no-deps", "--upgrade", "--force-reinstall"):
            i += 1
        elif args[i].startswith("-"):
            i += 1
        else:
            specs.append(args[i]); i += 1
    if not no_index:
        # Online resolution (dry run with report): staged files first, then the index.
        if not dry or report is None:
            raise SystemExit(4)
        slug = "rocm7.0" if "rocm7.0" in idx_url else ("cpu" if idx_url.endswith("/cpu") else "pypi")
        host = "files.pythonhosted.org" if slug == "pypi" else "download.pytorch.org"
        items = []
        for spec in specs:
            pkg, ver = spec.split("==", 1)
            dist = pkg.replace("-", "_")
            local = [c for fl in links for c in fl.glob(f"{{dist}}-{{ver}}-*.whl")]
            remote = list((UPSTREAM / slug).glob(f"{{dist}}-{{ver}}-*.whl"))
            if local:
                info = {{"url": local[0].resolve().as_uri()}}
            elif remote:
                info = {{"url": f"https://{{host}}/packages/{{remote[0].name}}",
                        "archive_info": {{"hashes": {{"sha256": hashlib.sha256(remote[0].read_bytes()).hexdigest()}}}}}}
            else:
                raise SystemExit(2)
            items.append({{"download_info": info, "is_direct": False, "metadata": {{"name": pkg, "version": ver}}}})
        report.write_text(json.dumps({{"install": items}}))
        raise SystemExit(0)
    found = []
    for spec in specs:
        pkg, ver = spec.split("==", 1)
        dist = pkg.replace("-", "_")
        hit = None
        for fl in links:
            cand = list(fl.glob(f"{{dist}}-{{ver}}-*.whl"))
            if cand:
                hit = cand[0]
                break
        if hit is None:
            raise SystemExit(2)
        if spec in hashes and hashlib.sha256(hit.read_bytes()).hexdigest() != hashes[spec]:
            raise SystemExit(7)
        found.append((pkg, ver, hit))
    if report:
        report.write_text(json.dumps({{"install": [
            {{"download_info": {{"url": whl.resolve().as_uri()}}, "is_direct": False,
              "metadata": {{"name": pkg, "version": ver}}}} for pkg, ver, whl in found
        ]}}))
    if not dry:
        SITE.mkdir(parents=True, exist_ok=True)
        for pkg, ver, whl in found:
            with zipfile.ZipFile(whl, "r") as zf:
                zf.extractall(SITE)
            with LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps({{"event": "install", "pkg": pkg, "ver": ver, "env": str(SITE.parent)}}) + "\\n")
    raise SystemExit(0)

raise SystemExit(1)
''', encoding="utf-8")
    path.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{helper}" "$@"\n', encoding="utf-8")
    path.chmod(0o755)


def test_root_cause_audit_no_global_pip_disable_and_rocm210_preserved():
    comp_py = (INTERNAL / "stemwerk_component_setup.py").read_text(encoding="utf-8")
    boot_sh = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").read_text(encoding="utf-8")
    assert '"PIP_NO_CACHE_DIR": "1"' not in comp_py
    assert '"STEMWERK_WHEEL_CACHE_DIR"' in comp_py
    assert "wheelcache_pip_available()" in boot_sh
    assert "prepare_main_torch_wheelcache()" in boot_sh
    assert 'if backend == "rocm" and (major, minor) == (2, 10) and hip:' in boot_sh


def test_shared_wheelcache_deduplicates_rocm_torch_and_keeps_venvs_isolated(tmp_path, monkeypatch):
    upstream = tmp_path / "upstream"
    rocm_bucket = upstream / "rocm7.0"
    pypi_bucket = upstream / "pypi"
    _build_wheel(rocm_bucket, "torch", "2.10.0+rocm7.0", extra_bytes=b"rocm-torch" * 1000)
    _build_wheel(rocm_bucket, "torchaudio", "2.10.0+rocm7.0", extra_bytes=b"rocm-audio" * 500)
    _build_wheel(rocm_bucket, "torchvision", "0.25.0+rocm7.0", extra_bytes=b"rocm-vision" * 500)
    _build_wheel(pypi_bucket, "scipy", "1.17.1", extra_bytes=b"scipy" * 200)
    _build_wheel(pypi_bucket, "audio-separator", "0.23.0", "py3", "none", "any", b"sep0230")
    _build_wheel(pypi_bucket, "audio-separator", "0.34.1", "py3", "none", "any", b"sep0341")
    _build_wheel(pypi_bucket, "numpy", "1.26.4", extra_bytes=b"np1264")
    _build_wheel(pypi_bucket, "numpy", "2.4.6", extra_bytes=b"np246")

    log_file = tmp_path / "pip_events.jsonl"
    py_main = tmp_path / "base/.venv/bin/python"
    py_drum = tmp_path / "base/.venv-drumsep-rocm/bin/python"
    _install_fake_pip_python(py_main, upstream, log_file)
    _install_fake_pip_python(py_drum, upstream, log_file)
    cache_root = tmp_path / "base/wheelcache"
    usage_log = tmp_path / "wheel-usage"
    monkeypatch.setenv("STEMWERK_COMPONENT_WHEEL_USAGE", str(usage_log))

    res_main_torch = wheel_cache.cache_and_install(
        str(py_main), cache_root,
        ["torch==2.10.0+rocm7.0", "torchaudio==2.10.0+rocm7.0", "torchvision==0.25.0+rocm7.0"],
        index_url="https://download.pytorch.org/whl/rocm7.0", no_deps=True, backend="rocm",
    )
    assert not res_main_torch["cache_hit"]
    assert len(res_main_torch["downloaded"]) == 3
    assert not usage_log.exists()

    wheel_cache.cache_and_install(
        str(py_main), cache_root, ["scipy==1.17.1", "audio-separator==0.23.0", "numpy==1.26.4"],
        no_deps=True, backend="rocm",
    )

    # DrumSep ROCm uses an isolated venv + audio-separator 0.34.1 + numpy 2.4.6,
    # while hitting the shared wheelcache for PyTorch 2.10.0+rocm7.0 and scipy 1.17.1.
    res_drum_torch = wheel_cache.cache_and_install(
        str(py_drum), cache_root,
        ["torch==2.10.0+rocm7.0", "torchaudio==2.10.0+rocm7.0", "torchvision==0.25.0+rocm7.0"],
        index_url="https://download.pytorch.org/whl/rocm7.0", no_deps=True, backend="rocm",
    )
    assert res_drum_torch["cache_hit"] is True
    assert res_drum_torch["downloaded"] == []
    assert usage_log.read_text().splitlines() == ["3"]

    res_drum_deps = wheel_cache.cache_and_install(
        str(py_drum), cache_root, ["scipy==1.17.1", "audio-separator==0.34.1", "numpy==2.4.6"],
        no_deps=True, backend="rocm",
    )
    assert not res_drum_deps["cache_hit"]
    assert sorted(p.split("-")[0] for p in res_drum_deps["downloaded"]) == ["audio_separator", "numpy"]
    assert usage_log.read_text().splitlines() == ["3", "1"]

    events = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    torch_downloads = [e for e in events if e["event"] == "download" and e["pkg"] == "torch"]
    scipy_downloads = [e for e in events if e["event"] == "download" and e["pkg"] == "scipy"]
    assert len(torch_downloads) == 1
    assert len(scipy_downloads) == 1
    assert "0.23.0" in (tmp_path / "base/.venv/bin/site-packages/audio_separator/__init__.py").read_text()
    assert "0.34.1" in (tmp_path / "base/.venv-drumsep-rocm/bin/site-packages/audio_separator/__init__.py").read_text()
    assert "1.26.4" in (tmp_path / "base/.venv/bin/site-packages/numpy/__init__.py").read_text()
    assert "2.4.6" in (tmp_path / "base/.venv-drumsep-rocm/bin/site-packages/numpy/__init__.py").read_text()


def test_wheelcache_abi_platform_index_isolation_and_corruption_quarantine(tmp_path):
    assert wheel_cache.wheel_matches_target("torch-2.10.0+rocm7.0-cp312-cp312-manylinux_2_28_x86_64.whl", "cp312", "linux_x86_64")
    assert not wheel_cache.wheel_matches_target("torch-2.10.0+rocm7.0-cp311-cp311-manylinux_2_28_x86_64.whl", "cp312", "linux_x86_64")
    assert not wheel_cache.wheel_matches_target("torch-2.5.1-cp312-cp312-macosx_11_0_arm64.whl", "cp312", "linux_x86_64")
    assert not wheel_cache.wheel_matches_target("torch-2.5.1-cp312-cp312-win_amd64.whl", "cp312", "linux_x86_64")

    b_rocm7 = wheel_cache.bucket_dir(tmp_path, "cp312", "linux_x86_64", wheel_cache.normalize_index_slug("https://download.pytorch.org/whl/rocm7.0"))
    b_rocm64 = wheel_cache.bucket_dir(tmp_path, "cp312", "linux_x86_64", wheel_cache.normalize_index_slug("https://download.pytorch.org/whl/rocm6.4"))
    b_cpu = wheel_cache.bucket_dir(tmp_path, "cp312", "linux_x86_64", wheel_cache.normalize_index_slug("https://download.pytorch.org/whl/cpu"))
    assert len({b_rocm7, b_rocm64, b_cpu}) == 3

    stage = tmp_path / "stage"
    whl = _build_wheel(stage, "scipy", "1.17.1")
    b_pypi = wheel_cache.bucket_dir(tmp_path, "cp312", "linux_x86_64", "pypi")
    b_pypi.mkdir(parents=True)
    promoted = wheel_cache.promote_downloaded_wheels(stage, b_pypi, "cp312", "linux_x86_64", "pypi")
    cached = promoted[0]
    assert wheel_cache.verify_cached_wheel(cached, "cp312", "linux_x86_64", "pypi")

    # Tamper bytes inside cached wheel -> must be quarantined and rejected
    raw = bytearray(cached.read_bytes())
    raw[-12] ^= 0xFF
    cached.write_bytes(bytes(raw))
    assert not wheel_cache.verify_cached_wheel(cached, "cp312", "linux_x86_64", "pypi")
    assert not cached.exists()
    assert not wheel_cache.meta_path_for(cached).exists()


def test_wheelcache_interrupted_temp_cleanup_offline_and_concurrency(tmp_path):
    upstream = tmp_path / "upstream"
    _build_wheel(upstream / "pypi", "einops", "0.8.2", "py3", "none", "any", b"einops")

    # Failed download leaves zero partial wheels in bucket
    py_fail = tmp_path / "fail_env/bin/python"
    _install_fake_pip_python(py_fail, upstream, tmp_path / "fail.jsonl", fail_download=True)
    wc = tmp_path / "wc"
    with pytest.raises(ValueError, match="wheelcache_download_failed"):
        wheel_cache.cache_and_install(str(py_fail), wc, ["einops==0.8.2"], no_deps=True)
    bucket = wheel_cache.bucket_dir(wc, "cp312", "linux_x86_64", "pypi")
    stale = bucket / ".tmp-dl-interrupted"
    stale.mkdir(parents=True)
    (stale / "aborted.whl").write_bytes(b"half")

    # Concurrent installs from two isolated envs serialize cleanly and share 1 download
    log = tmp_path / "conc.jsonl"
    py1 = tmp_path / "env1/bin/python"
    py2 = tmp_path / "env2/bin/python"
    _install_fake_pip_python(py1, upstream, log)
    _install_fake_pip_python(py2, upstream, log)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(wheel_cache.cache_and_install, str(py1), wc, ["einops==0.8.2"], no_deps=True)
        f2 = pool.submit(wheel_cache.cache_and_install, str(py2), wc, ["einops==0.8.2"], no_deps=True)
        r1, r2 = f1.result(), f2.result()
    assert not stale.exists()
    dl_events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if '"download"' in line]
    assert len(dl_events) == 1
    assert r1["cache_hit"] != r2["cache_hit"]

    # Offline hit succeeds without network, offline miss fails cleanly
    py3 = tmp_path / "env3/bin/python"
    _install_fake_pip_python(py3, upstream, log)
    hit = wheel_cache.cache_and_install(str(py3), wc, ["einops==0.8.2"], no_deps=True, offline=True)
    assert hit["cache_hit"] is True
    with pytest.raises(ValueError, match="wheelcache_offline_miss:missing-pkg==1.0"):
        wheel_cache.cache_and_install(str(py3), wc, ["missing-pkg==1.0"], no_deps=True, offline=True)


@pytest.mark.parametrize("chosen", tuple(itertools.product((False, True), repeat=3)))
def test_incremental_all_eight_combinations_and_shared_viperx_removal(chosen, tmp_path, monkeypatch):
    base, cache = tmp_path / "runtime", tmp_path / "models"
    names = ("drum_separation", "vocals_hq", "vocal_dereverb")
    sel = [name for name, on in zip(names, chosen) if on]

    cache.mkdir(parents=True)
    local_src = tmp_path / "local_plus"
    local_src.mkdir()
    asset_hashes = {}
    for mid, m in setup.MODELS.items():
        for a in m["assets"]:
            content = f"asset:{a['file']}".encode()
            sha = hashlib.sha256(content).hexdigest()
            asset_hashes[a["file"]] = (content, len(content), sha)
            monkeypatch.setitem(a, "size", len(content))
            monkeypatch.setitem(a, "sha256", sha)
            if mid in setup.LOCAL_ONLY:
                (local_src / a["file"]).write_bytes(content)

    plan = setup.resolve(sel, "Linux", "x86_64")

    def fake_asset_status(path, entry):
        if not path.is_file() or path.is_symlink():
            return "missing"
        expected = asset_hashes.get(entry["file"])
        return "ok" if (expected and path.read_bytes() == expected[0]) else "invalid"

    bootstrap_calls = []
    def fake_bootstrap(b, c, mode, backend, *, drum_source=None, verify_cpu=False):
        bootstrap_calls.append((mode, backend, drum_source, verify_cpu))
        if mode == "component-main":
            py = b / ".venv/bin/python"
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("#!/bin/sh\n")
        elif mode in {"drumsep-runtime", "drumsep-rocm-runtime"}:
            dpy = b / setup.DRUM_VENVS[backend] / "bin/python"
            dpy.parent.mkdir(parents=True, exist_ok=True)
            dpy.write_text("#!/bin/sh\n")
            marker = setup.drum_marker_path(b, backend)
            marker.parent.mkdir(parents=True, exist_ok=True)
            field = "DRUMSEP_ROCM_MODEL_STATUS" if backend == "rocm" else "DRUMSEP_MODEL_STATUS"
            marker.write_text(f"STATUS=ok\n{field}=ok\n")
        return "ok"

    monkeypatch.setattr(setup, "asset_status", fake_asset_status)
    monkeypatch.setattr(setup, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "drum_identity", lambda b, c, src, **kw: hashlib.sha256(f"id-{src}".encode()).hexdigest())
    monkeypatch.setattr(setup, "runtime_probes", lambda b, sys_name: {
        "main": {"cpu": (b / ".venv/bin/python").is_file(), "rocm": False},
        "viperx": {"cpu": (b / ".venv/bin/python").is_file(), "rocm": False},
        "foxjoy": {"cpu": (b / ".venv/bin/python").is_file(), "rocm": False},
        "drum_sources": {s: {"cpu": (b / d / "bin/python").is_file(), "rocm": False} for s, d in setup.DRUM_VENVS.items()},
    })
    monkeypatch.setattr(setup.provision, "install_model", lambda mid, k, catalog, models_dir, emit=None, approved_downloads=None: (
        [(Path(models_dir) / a["file"]).write_bytes(asset_hashes[a["file"]][0]) for a in setup.MODELS[mid]["assets"]],
        {"status": "installed"},
    )[1])

    errs = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cpu", local_src, lambda e: None)
    assert errs == {}
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert set(state["selected"]) == {"normal_stems", *sel}
    assert ("vocals_hq" in state["selected"]) == chosen[1]
    assert ("vocal_dereverb" in state["selected"]) == chosen[2]

    # Re-applying with an already-installed configuration skips component-main bootstrap
    before_calls = len(bootstrap_calls)
    errs2 = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cpu", local_src, lambda e: None)
    assert errs2 == {}
    assert bootstrap_calls[before_calls:] == ([("drumsep-verify-only", "cpu", "cpu", False)] if chosen[0] else [])

    # Shared ViperX removal contract: dropping vocals_hq keeps ViperX if vocal_dereverb remains selected
    if chosen[1] and chosen[2]:
        plan_keep_dr = setup.resolve([c for c in sel if c != "vocals_hq"], "Linux", "x86_64")
        errs3 = setup.apply_selection(base, cache, plan_keep_dr, "Linux", "x86_64", "cpu", local_src, lambda e: None)
        assert errs3 == {}
        assert (cache / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").is_file()
        state3 = setup.load_state(base, cache, "Linux", "x86_64")
        assert "vocals_hq" not in state3.get("component_verification", {})
        assert "vocals_hq" not in state3["selected"]
        assert "vocal_dereverb" in state3["selected"]


def test_resource_specific_repair_and_corrupt_drum_venv_recovery(tmp_path, monkeypatch):
    base, cache = tmp_path / "runtime", tmp_path / "models"
    cache.mkdir(parents=True)
    (base / "state").mkdir(parents=True)
    (base / ".venv/bin").mkdir(parents=True)
    (base / ".venv/bin/python").write_text("#!/bin/sh\n")
    # Broken .venv-drumsep-rocm dir (exists on disk, python binary missing)
    (base / ".venv-drumsep-rocm/lib").mkdir(parents=True)

    asset_bytes = {}
    for a in setup.resolve(["drum_separation"], "Linux", "x86_64")["assets"].values():
        b = f"data:{a['file']}".encode()
        monkeypatch.setitem(a, "size", len(b))
        monkeypatch.setitem(a, "sha256", hashlib.sha256(b).hexdigest())
        asset_bytes[a["file"]] = b
    for m in setup.MODELS.values():
        for a in m["assets"]:
            if a["file"] in asset_bytes:
                monkeypatch.setitem(a, "size", len(asset_bytes[a["file"]]))
                monkeypatch.setitem(a, "sha256", hashlib.sha256(asset_bytes[a["file"]]).hexdigest())
                (cache / a["file"]).write_bytes(asset_bytes[a["file"]])

    calls = []
    def fake_bs(b, c, mode, backend, *, drum_source=None, verify_cpu=False):
        calls.append(mode)
        if mode == "drumsep-rocm-runtime":
            py = b / ".venv-drumsep-rocm/bin/python"
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("#!/bin/sh\n")
            marker = setup.drum_marker_path(b, "rocm")
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("STATUS=ok\nDRUMSEP_ROCM_MODEL_STATUS=ok\n")
        return "ok"

    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "ok" if path.is_file() and path.read_bytes() == asset_bytes.get(entry["file"]) else "missing")
    monkeypatch.setattr(setup, "bootstrap", fake_bs)
    monkeypatch.setattr(setup, "detected_amd", lambda: [{"device": "0x7550", "arch": "gfx1201", "simd_count": 112, "marketing_name": "AMD Radeon RX 9070", "rocm_qualified": True}])
    monkeypatch.setattr(setup, "drum_identity", lambda b, c, src, **kw: hashlib.sha256(f"id-{src}".encode()).hexdigest())
    monkeypatch.setattr(setup, "runtime_probes", lambda b, s: {
        "main": {"cpu": True, "rocm": True},
        "drum_sources": {"rocm": {"cpu": True, "rocm": (b / ".venv-drumsep-rocm/bin/python").is_file()}},
    })

    # verify_only (recover-drum) refuses without mutating
    errs_ro = setup.apply_selection(base, cache, setup.resolve(["drum_separation"], "Linux", "x86_64"),
                                    "Linux", "x86_64", "rocm", None, lambda e: None, verify_only=True)
    assert errs_ro == {"drum_separation": "drum_runtime_missing"}
    assert calls == []

    # Normal Apply / Repair rebuilds ONLY the broken drum venv without rebuilding healthy .venv
    errs_rw = setup.apply_selection(base, cache, setup.resolve(["drum_separation"], "Linux", "x86_64"),
                                    "Linux", "x86_64", "rocm", None, lambda e: None, verify_only=False)
    assert errs_rw == {}
    assert calls == ["drumsep-rocm-runtime", "drumsep-verify-only"]


def test_plan_storage_estimate_reflects_wheelcache_and_progress_never_shows_100_early(tmp_path):
    base, cache = tmp_path / "runtime", tmp_path / "models"
    base.mkdir()
    wc_root = base / "wheelcache"
    bucket = wheel_cache.bucket_dir(wc_root, "cp312", "linux_x86_64", "cpu")
    stage = tmp_path / "stage"
    _build_wheel(stage, "torch", "2.5.1+cpu", extra_bytes=b"torch-cache" * 100)
    bucket.mkdir(parents=True)
    wheel_cache.promote_downloaded_wheels(stage, bucket, "cp312", "linux_x86_64", "cpu")

    script = INTERNAL / "stemwerk_component_setup.py"
    p = subprocess.run(
        [sys.executable, "-I", "-B", str(script), "plan", "--selected", "drum_separation",
         "--base", str(base), "--models", str(cache), "--backend", "cpu"],
        capture_output=True, text=True, check=True,
    )
    res = json.loads(p.stdout)
    assert res["storage_estimate"]["runtime_needed"] is True
    assert res["storage_estimate"]["runtime_download_unknown"] is True
    assert res["storage_estimate"]["runtime_download_bytes"] is None
    assert res["storage_estimate"]["cached_wheel_bytes"] == sum(p.stat().st_size for p in bucket.glob("*.whl"))
    assert res["storage_estimate"]["cached_wheel_bytes"] > 0
    assert res["storage_estimate"]["model_storage_delta_bytes"] == res["plan"]["model_bytes"]
    assert "wheelcache" in res["paths"]

    # Check Lua Setup Internal progress cap and STEP_INDEX handling via headless Lua test
    lua = shutil.which("lua")
    if lua:
        probe = (
            'local src = assert(io.open(arg[1], "r")):read("*a")\n'
            'local s_idx = assert(src:find("local function summarizeProgress(events, action, job)", 1, true))\n'
            'local e_idx = assert(src:find("return next(summary) and summary or nil\\n", s_idx, true))\n'
            'local end_pos = assert(src:find("end", e_idx, true)) + 2\n'
            'local snippet = src:sub(s_idx, end_pos)\n'
            'local state_file = arg[2]\n'
            'local fn = assert(load("local PATH_SEP = \'/\'\\nlocal runtime = { runtimeState = " .. string.format("%q", state_file) .. " }\\n" .. [[local function readComponentText(p) local f = io.open(p, "r"); if not f then return end; local s = f:read("*a"); f:close(); return s end\nlocal function parseStateFile(p)\n'
            '  local t = {} for line in io.lines(p) do local k,v = line:match("([^=]+)=(.*)") if k then t[k]=v end end return t\n'
            'end\n]] .. snippet .. "\\nreturn summarizeProgress"), "load summarizeProgress")()\n'
            'local s1 = fn({{event="stage", stage="runtime_install", component="normal_stems"}}, "apply")\n'
            'assert(s1.stepCurrent == 5 and s1.stepTotal == 5 and s1.percent == nil, "runtime step counts must not produce a percentage")\n'
            'local model = dofile(arg[3])\n'
            'local step = model.progressState(s1)\n'
            'local old = assert(io.open(state_file .. "/bootstrap.env", "r")):read("*a")\n'
            'local stale = fn({{event="stage", stage="runtime_install", component="normal_stems"}}, "apply", {stateAtLaunch={["bootstrap.env"]=old}})\n'
            'assert(not model.progressState(stale).determinate)\n'
            'assert(step.counter.kind == "steps" and step.fraction < 1)\n'
            'local event = {event="progress", bytes=1000, total=1000, component="normal_stems"}\n'
            'local start = {event="stage", stage="model_download", component="normal_stems"}\n'
            'local s2 = model.progressState(fn({start, event}, "apply"))\n'
            'assert(s2.counter.current == 1000 and s2.counter.total == 1000 and s2.fraction < 1)\n'
            'local s3 = model.progressState(fn({start, event, {event="stage", stage="verify"}}, "apply"))\n'
            'assert(s3.phase == "verifying" and not s3.determinate and s3.counter == nil)\n'
        )
        state_dir = tmp_path / "st"
        state_dir.mkdir()
        (state_dir / "bootstrap.env").write_text("STEP_INDEX=5\nSTEP_TOTAL=5\nSTEP_LABEL=Verifying\n")
        probe_lua = tmp_path / "probe.lua"
        probe_lua.write_text(probe)
        subprocess.run([lua, str(probe_lua), str(INTERNAL / "STEMwerk_Setup_Internal.lua"), str(state_dir),
                        str(INTERNAL / "STEMwerk_Setup_Model.lua")], check=True)


def test_setup_components_headless_en_nl_de_smoke(tmp_path):
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("lua interpreter unavailable")
    for lang in ("en", "nl", "de"):
        svg = tmp_path / f"setup_{lang}.svg"
        subprocess.run(
            [lua, str(ROOT / "tests/support/run_modular_setup_headless.lua"),
             str(ROOT), lang, "classic", "dark", str(svg), "ready_all"],
            check=True,
        )
        assert svg.is_file() and svg.stat().st_size > 100


def test_bootstrap_linux_shell_executes_wheelcache_across_main_and_drumsep(tmp_path):
    upstream = tmp_path / "upstream"
    _build_wheel(upstream / "rocm7.0", "torch", "2.10.0+rocm7.0", extra_bytes=b"rocm-torch" * 200)
    _build_wheel(upstream / "rocm7.0", "torchvision", "0.25.0+rocm7.0", extra_bytes=b"rocm-vision" * 100)
    _build_wheel(upstream / "rocm7.0", "torchaudio", "2.10.0+rocm7.0", extra_bytes=b"rocm-audio" * 100)
    _build_wheel(upstream / "pypi", "audio-separator", "0.34.1", "py3", "none", "any", b"sep0341")

    log_file = tmp_path / "boot_events.jsonl"
    base = tmp_path / "base"
    venv_py = base / ".venv/bin/python"
    drum_py = base / ".venv-drumsep-rocm/bin/python"
    _install_fake_pip_python(venv_py, upstream, log_file)
    _install_fake_pip_python(drum_py, upstream, log_file)

    boot_sh = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").read_text(encoding="utf-8")
    # Extract shared wheelcache functions + pip_install_with_scope directly from STEMwerk_Bootstrap_Linux.sh
    start = boot_sh.index("bundled_main_wheelhouse_dir() {")
    end = boot_sh.index("copy_bundled_models_to_cache() {", start)
    funcs = boot_sh[start:end]

    harness = tmp_path / "run_boot_slice.sh"
    harness.write_text(f'''#!/bin/bash
set -eu
SCRIPT_DIR={str(ROOT / "scripts/reaper")!r}
BUNDLED_PAYLOAD_DIR="{tmp_path}/none"
RUNTIME_BASE={str(base)!r}
LOG_FILE="{tmp_path}/boot.log"
BACKEND="rocm"
COMPONENT_BACKEND="rocm"
ACTIVE_TORCH_VERSION="2.10.0+rocm7.0"
ACTIVE_TORCHVISION_VERSION="0.25.0+rocm7.0"
ACTIVE_TORCHAUDIO_VERSION="2.10.0+rocm7.0"
PINNED_TORCH_VERSION="2.5.1"
PINNED_TORCHVISION_VERSION="0.20.1"
PINNED_TORCHAUDIO_VERSION="2.5.1"
VENV_PY={str(venv_py)!r}
DRUM_PY={str(drum_py)!r}
log_step() {{ :; }}
{funcs}
prepare_main_torch_wheelcache "rocm" "https://download.pytorch.org/whl/rocm7.0"
pip_install_with_scope main "$VENV_PY" --upgrade --force-reinstall --no-cache-dir \
  torch==2.10.0+rocm7.0 torchvision==0.25.0+rocm7.0 torchaudio==2.10.0+rocm7.0
STEMWERK_ACTIVE_MAIN_TORCH_CACHE=""
pip_install_with_scope drumsep "$DRUM_PY" --no-cache-dir --index-url https://download.pytorch.org/whl/rocm7.0 \
  torch==2.10.0+rocm7.0 torchvision==0.25.0+rocm7.0 torchaudio==2.10.0+rocm7.0
pip_install_with_scope drumsep "$DRUM_PY" --no-cache-dir --no-deps audio-separator==0.34.1
''', encoding="utf-8")
    subprocess.run(["/bin/bash", str(harness)], check=True)

    events = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    torch_downloads = [e for e in events if e["event"] == "download" and e["pkg"] == "torch"]
    torch_installs = [e for e in events if e["event"] == "install" and e["pkg"] == "torch"]
    assert len(torch_downloads) == 1
    assert len(torch_installs) == 2


def test_crossplatform_wheelcache_keys_and_remembered_local_source_contract():
    win_bucket = wheel_cache.bucket_dir(Path("/cache"), "cp312", wheel_cache.normalize_platform("Windows", "AMD64"), "cu124")
    mac_bucket = wheel_cache.bucket_dir(Path("/cache"), "cp312", wheel_cache.normalize_platform("Darwin", "arm64"), "pypi")
    lin_bucket = wheel_cache.bucket_dir(Path("/cache"), "cp312", wheel_cache.normalize_platform("Linux", "x86_64"), "rocm7.0")
    assert win_bucket.as_posix().endswith("cp312-win_amd64/cu124")
    assert mac_bucket.as_posix().endswith("cp312-darwin_arm64/pypi")
    assert lin_bucket.as_posix().endswith("cp312-linux_x86_64/rocm7.0")

    setup_internal = (INTERNAL / "STEMwerk_Setup_Internal.lua").read_text(encoding="utf-8")
    setup_comp = (INTERNAL / "STEMwerk_Setup_Components.lua").read_text(encoding="utf-8")
    assert 'lastLocalModelSource' in setup_internal
    assert 'ctx.initialSource' in setup_comp
