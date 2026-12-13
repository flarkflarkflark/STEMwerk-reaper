"""GUI-01 regressions: read-only wheelcache inventory, deduplicated probes, and truthful reconciliation."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))

import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wheel_cache
from tests.test_nv05 import _create_isolated_main_venv
from tests.test_nv_cuda_setup import GPU
from tests.test_stage_i3_modular_provisioning import _build_wheel


def _snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    snap = {}
    if not root.exists():
        return snap
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            snap[str(p.relative_to(root))] = (-1, f"symlink:{p.readlink()}")
        elif p.is_file():
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            snap[str(p.relative_to(root))] = (p.stat().st_size, h)
    return snap


def _promote_wheel(tmp_path: Path, wc_root: Path, slug: str, pkg: str, version: str, *,
                   abi_tag: str = "cp312", plat_tag: str = "manylinux_2_28_x86_64",
                   py_abi: str = "cp312", plat: str = "linux_x86_64") -> Path:
    stage = tmp_path / f"stage-{slug}-{pkg}-{version}"
    stage.mkdir(parents=True, exist_ok=True)
    whl = _build_wheel(stage, pkg, version, abi_tag=abi_tag, plat_tag=plat_tag)
    bucket = wheel_cache.bucket_dir(wc_root, py_abi, plat, slug)
    bucket.mkdir(parents=True, exist_ok=True)
    return wheel_cache.promote_downloaded_wheels(stage, bucket, py_abi, plat, slug)[0]


def test_empty_and_large_wheelcache_inventories_without_zip_or_hashing(tmp_path, monkeypatch):
    # Empty / missing root.
    empty = wheel_cache.inspect_wheelcache_summary(tmp_path / "missing", "Linux", "x86_64", "cuda", {})
    assert empty["cached_bytes"] == 0
    assert empty["torch_cached_bytes"] == 0
    assert empty["estimate_status"] == "empty"
    assert empty["inventory_mode"] == "metadata_estimate"
    assert empty["integrity_verified"] is False
    assert empty["integrity_verified_bytes"] == 0

    # Large multi-bucket inventory (120 wheels across pypi + cu128).
    wc_root = tmp_path / "wheelcache"
    expected_total = 0
    expected_torch = 0
    torch_whl = _promote_wheel(tmp_path, wc_root, "cu128", "torch", "2.10.0+cu128")
    expected_total += torch_whl.stat().st_size
    expected_torch += torch_whl.stat().st_size
    for idx in range(119):
        slug = "cu128" if idx % 2 == 0 else "pypi"
        w = _promote_wheel(tmp_path, wc_root, slug, f"pkg{idx}", "1.0.0", abi_tag="none", plat_tag="any")
        expected_total += w.stat().st_size

    # Read-only inventory must never decompress ZIP entries or SHA-256 hash wheel payloads.
    monkeypatch.setattr(wheel_cache.zipfile, "ZipFile", lambda *a, **kw: pytest.fail("ZipFile must not run during inspect"))
    monkeypatch.setattr(wheel_cache, "_sha256_file", lambda *a, **kw: pytest.fail("_sha256_file must not run during inspect"))

    summary = wheel_cache.inspect_wheelcache_summary(wc_root, "Linux", "x86_64", "cuda", {})
    assert summary["cached_bytes"] == expected_total
    assert summary["estimated_cached_bytes"] == expected_total
    assert summary["torch_cached_bytes"] == expected_torch
    assert summary["estimated_torch_cached_bytes"] == expected_torch
    assert summary["inventory_mode"] == "metadata_estimate"
    assert summary["integrity_verified"] is False
    assert summary["integrity_verified_bytes"] == 0
    assert summary["estimate_status"] == "estimated"
    assert summary["unverified_entries"] == 0


@pytest.mark.parametrize("defect", [
    "missing_meta",
    "malformed_json",
    "non_dict_json",
    "missing_sha256",
    "bad_sha256",
    "bool_size",
    "negative_size",
    "wrong_filename",
    "wrong_abi",
    "wrong_platform",
    "wrong_slug",
    "size_truncated",
    "size_padded",
])
def test_missing_malformed_or_size_mismatched_metadata_yields_truthful_unknown_without_mutation(tmp_path, defect):
    wc_root = tmp_path / "wheelcache"
    whl = _promote_wheel(tmp_path, wc_root, "cu128", "torch", "2.10.0+cu128")
    meta_path = wheel_cache.meta_path_for(whl)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    if defect == "missing_meta":
        meta_path.unlink()
    elif defect == "malformed_json":
        meta_path.write_text("{broken json", encoding="utf-8")
    elif defect == "non_dict_json":
        meta_path.write_text("[]", encoding="utf-8")
    elif defect == "missing_sha256":
        meta.pop("sha256")
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "bad_sha256":
        meta["sha256"] = "not-a-sha256"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "bool_size":
        meta["size"] = True
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "negative_size":
        meta["size"] = -5
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "wrong_filename":
        meta["filename"] = "other.whl"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "wrong_abi":
        meta["py_abi"] = "cp311"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "wrong_platform":
        meta["platform"] = "win_amd64"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "wrong_slug":
        meta["index_slug"] = "cpu"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    elif defect == "size_truncated":
        whl.write_bytes(whl.read_bytes()[:-1])
    elif defect == "size_padded":
        whl.write_bytes(whl.read_bytes() + b"\x00")

    before = _snapshot_tree(wc_root)
    summary = wheel_cache.inspect_wheelcache_summary(wc_root, "Linux", "x86_64", "cuda", {})
    after = _snapshot_tree(wc_root)

    assert before == after, "read-only wheelcache inventory must never mutate or delete cache files"
    assert summary["cached_bytes"] == 0
    assert summary["torch_cached_bytes"] == 0
    assert summary["invalid_metadata_entries"] == 1
    assert summary["estimate_status"] == "unknown"
    assert summary["integrity_verified"] is False

    plan = setup.resolve([], "Linux", "x86_64")
    plan.update({"download_bytes": 0, "local_bytes": 0, "model_bytes": 0, "model_space_peak_bytes": 0, "free_model_bytes": 100})
    est = setup.compute_storage_estimate(tmp_path, plan, {"normal_stems": {"cuda": "ready"}}, summary, "cuda")
    assert est["cached_wheel_bytes"] is None
    assert est["cached_wheel_status"] == "unknown"
    assert est["cached_wheel_integrity_verified"] is False


def test_corrupt_wheel_with_unchanged_size_is_estimated_but_rejected_before_reuse(tmp_path):
    wc_root = tmp_path / "wheelcache"
    whl = _promote_wheel(tmp_path, wc_root, "pypi", "einops", "0.8.2", abi_tag="none", plat_tag="any")
    orig_size = whl.stat().st_size
    # Overwrite payload keeping exact byte size.
    whl.write_bytes(b"X" * orig_size)
    assert whl.stat().st_size == orig_size

    before = _snapshot_tree(wc_root)
    summary = wheel_cache.inspect_wheelcache_summary(wc_root, "Linux", "x86_64", "cuda", {})
    after = _snapshot_tree(wc_root)

    # Read-only inventory reports metadata-backed estimate, explicitly unverified, and preserves file.
    assert before == after
    assert summary["cached_bytes"] == orig_size
    assert summary["integrity_verified"] is False
    assert summary["integrity_verified_bytes"] == 0
    assert summary["inventory_mode"] == "metadata_estimate"

    # Actual installation/reuse still enforces full ZIP + SHA-256 verification and rejects & quarantines it.
    with pytest.raises(ValueError, match="wheelcache_offline_miss"):
        wheel_cache.cache_and_install(
            sys.executable,
            wc_root,
            ["einops==0.8.2"],
            no_deps=True,
            offline=True,
        )
    assert not whl.exists()
    assert not wheel_cache.meta_path_for(whl).exists()


def test_backend_incompatible_wheels_are_excluded_from_inventory(tmp_path):
    wc_root = tmp_path / "wheelcache"
    # Valid CUDA torch wheel.
    cuda_whl = _promote_wheel(tmp_path, wc_root, "cu128", "torch", "2.10.0+cu128")
    # Incompatible Windows wheel placed in cu128 bucket with fake metadata claiming linux_x86_64.
    win_bucket = wheel_cache.bucket_dir(wc_root, "cp312", "linux_x86_64", "cu128")
    win_whl = _build_wheel(win_bucket, "fakewin", "1.0.0", abi_tag="cp312", plat_tag="win_amd64")
    wheel_cache.meta_path_for(win_whl).write_text(json.dumps({
        "filename": win_whl.name,
        "size": win_whl.stat().st_size,
        "sha256": hashlib.sha256(win_whl.read_bytes()).hexdigest(),
        "py_abi": "cp312",
        "platform": "linux_x86_64",
        "index_slug": "cu128",
        "verified_at": 1,
    }), encoding="utf-8")
    # Also place ROCm & CPU wheels in their own isolated buckets.
    _promote_wheel(tmp_path, wc_root, "rocm7.0", "torch", "2.10.0+rocm7.0")

    before = _snapshot_tree(wc_root)
    cuda_summary = wheel_cache.inspect_wheelcache_summary(wc_root, "Linux", "x86_64", "cuda", {})
    cpu_summary = wheel_cache.inspect_wheelcache_summary(wc_root, "Linux", "x86_64", "cpu", {})
    rocm_summary = wheel_cache.inspect_wheelcache_summary(wc_root, "Linux", "x86_64", "rocm", {})
    after = _snapshot_tree(wc_root)

    assert before == after
    assert cuda_summary["cached_bytes"] == cuda_whl.stat().st_size
    assert cuda_summary["torch_cached_bytes"] == cuda_whl.stat().st_size
    assert cpu_summary["cached_bytes"] == 0
    assert rocm_summary["cached_bytes"] > 0


def test_inspect_and_plan_subprocesses_are_strictly_non_mutating_even_with_corrupt_cache(tmp_path):
    base = tmp_path / "runtime"
    models = tmp_path / "models"
    models.mkdir(parents=True)
    wc_root = base / "wheelcache"

    # Mix valid, missing-meta, malformed-meta, size-mismatched, and same-size-corrupt wheels + corrupt model file.
    _promote_wheel(tmp_path, wc_root, "cu128", "torch", "2.10.0+cu128")
    no_meta = _promote_wheel(tmp_path, wc_root, "pypi", "einops", "0.8.2", abi_tag="none", plat_tag="any")
    wheel_cache.meta_path_for(no_meta).unlink()
    bad_meta = _promote_wheel(tmp_path, wc_root, "pypi", "six", "1.17.0", abi_tag="none", plat_tag="any")
    wheel_cache.meta_path_for(bad_meta).write_text("{corrupt", encoding="utf-8")
    bad_size = _promote_wheel(tmp_path, wc_root, "pypi", "tqdm", "4.70.1", abi_tag="none", plat_tag="any")
    bad_size.write_bytes(bad_size.read_bytes() + b"123")
    corrupt_same = _promote_wheel(tmp_path, wc_root, "pypi", "pydub", "0.25.1", abi_tag="none", plat_tag="any")
    corrupt_same.write_bytes(b"Z" * corrupt_same.stat().st_size)
    (models / "htdemucs.yaml").write_bytes(b"corrupt-yaml")

    before_base = _snapshot_tree(base)
    before_models = _snapshot_tree(models)

    tool = INTERNAL / "stemwerk_component_setup.py"
    for action in ("inspect", "plan"):
        args = [sys.executable, "-I", "-B", str(tool), action, "--base", str(base),
                "--models", str(models), "--backend", "cpu", "--progress-events"]
        if action == "plan":
            args.extend(["--selected", "normal_stems,drum_separation"])
        proc = subprocess.run(args, capture_output=True, text=True, check=True)
        res = json.loads(proc.stdout.splitlines()[-1])
        assert res["ok"] is True
        assert res["wheelcache"]["integrity_verified"] is False
        assert res["storage_estimate"]["cached_wheel_integrity_verified"] is False
        assert "htdemucs.yaml" in res["readiness"]["normal_stems"]["invalid"]

    assert _snapshot_tree(base) == before_base
    assert _snapshot_tree(models) == before_models

    # Static source audit: inspect/plan paths must never reference _quarantine_wheel, list_verified_wheels, or verify_cached_wheel.
    src = tool.read_text(encoding="utf-8")
    assert "_quarantine_wheel" not in src
    assert "list_verified_wheels" not in src
    assert "verify_cached_wheel" not in src


def test_main_probe_preserves_cuda_and_cpu_distinction_and_evaluates_closure_once(tmp_path, monkeypatch):
    # 1. Healthy isolated CUDA runtime.
    base_ok, py_ok, _ = _create_isolated_main_venv(tmp_path / "healthy", backend="cuda")
    vendor_core = str(ROOT / "scripts/reaper/vendor/stemwerk-core/src")
    proc_ok = subprocess.run(
        [str(py_ok), "-I", "-B", "-c", setup.MAIN_PROBE, vendor_core, str(INTERNAL)],
        capture_output=True, text=True, check=True,
    )
    res_ok = json.loads(proc_ok.stdout.splitlines()[-1])
    assert res_ok["main"] == {"cpu": True, "rocm": False, "cuda": True}
    assert res_ok["device_qualified"]["cuda"] is True
    assert res_ok["dependency_consistency"]["ok"] is True
    assert res_ok["viperx"]["cuda"] is True and res_ok["foxjoy"]["cuda"] is True

    # 2. Missing beartype is scoped to RoFormer; core CPU/CUDA readiness remains intact.
    base_bad, py_bad, _ = _create_isolated_main_venv(tmp_path / "no-beartype", backend="cuda", corrupt="withhold_beartype")
    proc_bad = subprocess.run(
        [str(py_bad), "-I", "-B", "-c", setup.MAIN_PROBE, vendor_core, str(INTERNAL)],
        capture_output=True, text=True, check=True,
    )
    res_bad = json.loads(proc_bad.stdout.splitlines()[-1])
    assert res_bad["main"]["cuda"] is True and res_bad["main"]["cpu"] is True
    assert res_bad["dependency_consistency"]["ok"] is True
    assert res_bad["viperx"]["cuda"] is False and res_bad["viperx"]["cpu"] is False
    assert res_bad["foxjoy"]["cuda"] is True and res_bad["foxjoy"]["cpu"] is True

    # 3. Distinct backend semantics: base CPU/audio-separator deps healthy, but CUDA pin onnxruntime mismatched.
    base_pin, py_pin, site_pin = _create_isolated_main_venv(tmp_path / "cuda-pin-drift", backend="cuda")
    ort_meta = next(site_pin.glob("onnxruntime-*.dist-info/METADATA"))
    ort_meta.write_text(ort_meta.read_text().replace(setup.CUDA_PROFILE["onnxruntime"], "1.18.0"), encoding="utf-8")
    proc_pin = subprocess.run(
        [str(py_pin), "-I", "-B", "-c", setup.MAIN_PROBE, vendor_core, str(INTERNAL)],
        capture_output=True, text=True, check=True,
    )
    res_pin = json.loads(proc_pin.stdout.splitlines()[-1])
    assert res_pin["main"]["cpu"] is True, "CPU readiness must remain true when only CUDA extra pin mismatches"
    assert res_pin["main"]["cuda"] is False, "CUDA readiness must fail on CUDA pin mismatch"
    assert res_pin["dependency_consistency"]["ok"] is False
    assert any("onnxruntime" in err for err in res_pin["dependency_consistency"]["errors"])

    # 4. Physical device qualification failure preserves torch_stack.cuda=True but device_qualified.cuda=False and main.cuda=False.
    base_dev, py_dev, site_dev = _create_isolated_main_venv(tmp_path / "no-gpu", backend="cuda")
    torch_py = site_dev / "torch.py"
    torch_py.write_text(torch_py.read_text().replace("def is_available(): return True", "def is_available(): return False"), encoding="utf-8")
    proc_dev = subprocess.run(
        [str(py_dev), "-I", "-B", "-c", setup.MAIN_PROBE, vendor_core, str(INTERNAL)],
        capture_output=True, text=True, check=True,
    )
    res_dev = json.loads(proc_dev.stdout.splitlines()[-1])
    assert res_dev["torch_stack"]["cuda"] is True
    assert res_dev["device_qualified"]["cuda"] is False
    assert res_dev["main"]["cuda"] is False
    assert res_dev["main"]["cpu"] is True

    # 5. Verify MAIN_PROBE calls evaluate_main_runtime_dependencies and cuda_stack_available at most once.
    probe_ast = ast.parse(setup.MAIN_PROBE)
    calls = [
        node.func.id for node in ast.walk(probe_ast)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert calls.count("evaluate_main_runtime_dependencies") == 1
    assert calls.count("cuda_stack_available") == 1


def test_model_integrity_verification_runs_once_per_asset_in_inspect_and_plan(tmp_path, monkeypatch):
    base, models = tmp_path / "runtime", tmp_path / "models"
    models.mkdir(parents=True)
    # Place one valid small yaml and one corrupt yaml on disk.
    valid_bytes = b"dummy"
    (models / "htdemucs.yaml").write_bytes(valid_bytes)
    (models / "htdemucs_ft.yaml").write_bytes(b"corrupt")
    monkeypatch.setitem(
        setup.MODELS["normal.fast"]["assets"][0], "size", len(valid_bytes)
    )
    monkeypatch.setitem(
        setup.MODELS["normal.fast"]["assets"][0], "sha256", hashlib.sha256(valid_bytes).hexdigest()
    )

    calls = []
    orig_verify = setup.provision.verify_file

    def counted_verify(catalog, model, asset, path):
        calls.append((asset["file"], path))
        return orig_verify(catalog, model, asset, path)

    monkeypatch.setattr(setup.provision, "verify_file", counted_verify)
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [])
    monkeypatch.setattr(setup, "runtime_probes", lambda *a: {"python_abi": "cp312", "main": {"cpu": True}})

    import contextlib, io
    for action in ("inspect", "plan"):
        calls.clear()
        argv = ["stemwerk_component_setup.py", action, "--base", str(base), "--models", str(models), "--backend", "cpu"]
        if action == "plan":
            argv.extend(["--selected", "normal_stems"])
        monkeypatch.setattr(sys, "argv", argv)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = setup.main()
        assert rc == 0
        res = json.loads(buf.getvalue().splitlines()[-1])
        assert res["ok"] is True
        assert "htdemucs_ft.yaml" in res["readiness"]["normal_stems"]["invalid"]
        assert "htdemucs.yaml" not in res["readiness"]["normal_stems"]["missing"]
        # Each unique (file, path) checked at most once per invocation (no 2x/3x duplicate hashing).
        assert len(calls) == len(set(calls)), f"Duplicate verify_file calls in {action}: {calls}"


@pytest.mark.parametrize("language", ["en", "nl", "de"])
def test_reconciliation_timeout_and_retry_localized_across_languages(language):
    subprocess.run([
        "lua", str(ROOT / "tests/support/run_modular_setup_headless.lua"),
        str(ROOT), language, "classic", "dark", "", "apply_refresh_timeout",
    ], check=True)
