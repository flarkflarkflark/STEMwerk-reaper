"""Behavioural contracts for the residual LI-03.4 obligations closed by slice E3.

Six obligations, each asserted against the behaviour, not the implementation's prose:

1. A route's declared loader read-set (weights *and* the descriptor the loader reads) is checked before
   the stage creates the workspace it would work in. L6 is existence and size, no re-hash.
2. The DrumSep caller judges a registry-owned member its own table does not re-declare, and names a
   filename no identity owns as ``unowned`` -- which the contract says readiness ignores -- instead of
   treating it as verified.
3. The silent version-gate return in the vendored core names the condition it declined the progress
   adapter for; it still returns the original separator.
4. A rejected processing request creates no stage workspace (the same preflight as 1, observed on the
   two Plus routes).
5. ``processing_download_blocked`` survives the worker's preflight classifier and reaches the user.
6. The user-facing recovery sentence is the platform rule the model preflight already ships, not a
   copy of one platform's wording.

The fixture-bytes preflight tests in ``test_dependency_constraints.py`` are not touched: the managed
DrumSep pair stays on this caller's own table (the test injection point), and only the registry-owned
members outside that declared pair are resolved through the merged registry.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROCESS = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
CATALOG_PATH = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_model_catalog.py"
MAIN_LUA = ROOT / "scripts" / "reaper" / "STEMwerk.lua"
VENDOR = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _args(tmp_path: Path, **extra) -> SimpleNamespace:
    values = {
        "input": str(tmp_path / "missing.wav"),
        "output_dir": str(tmp_path / "out"),
        "device": "cpu",
        "skip_devices": "",
        "expected_workflow_adapter": "",
        "workflow_mode": "",
        "workflow_source": "",
    }
    values.update(extra)
    return SimpleNamespace(**values)


# --- 1 + 4: loader read-set and stage workspace --------------------------------------------------


def test_the_loader_read_descriptor_is_checked_before_the_stage_creates_a_workspace(
    tmp_path, monkeypatch, capsys
):
    work = _load(PROCESS, "audio_separator_process_e3_loader")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_e3_loader")
    model = cat.get_model("vocals_hq")
    ckpt = model["primary_asset"]
    descriptor = next(
        asset["file"] for asset in model["assets"] if str(asset["file"]).endswith(".yaml")
    )
    models = tmp_path / "models"
    models.mkdir()
    # L6 is existence and size: a sparse file of the declared size passes the size check, so the
    # assertion isolates the loader-read descriptor this test keeps absent.
    with (models / ckpt).open("wb") as handle:
        handle.truncate(next(a["size"] for a in model["assets"] if a["file"] == ckpt))
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(models))
    monkeypatch.setattr(work, "_resolve_plus_device", lambda *a, **k: ("cpu", "cpu"))

    rc = work._run_vocal_dereverb_route(_args(tmp_path))

    err = capsys.readouterr().err
    assert rc != 0
    # The run workspace still exists, because it is where the failure is written for the user and the
    # support bundle; only the stage's own workspace is withheld until its read-set is verified.
    (run_dir,) = (tmp_path / "out").glob("vocal_dereverb_*")
    assert not (run_dir / "stage1_vocals_hq").exists(), "a rejected request must not create the stage workspace"
    assert not (run_dir / "stage2_dereverb").exists()
    assert "local_roformer_asset_missing" in err
    assert descriptor in err, "the missing loader-read descriptor is the condition, not the weights"


def test_the_extract_route_creates_its_stage2_workspace_only_after_its_preflight():
    """Structural: the extract-DKS branch is inline in ``main`` and has no runtime harness.

    Stage 1 runs before stage 2's preflight, so its own workspace may exist first; stage 2's must not
    exist until that preflight has accepted the request. The names are the ones
    ``test_dependency_constraints.py`` already pins, so this asserts ordering, not new names.
    """
    work = _load(PROCESS, "audio_separator_process_e3_extract")
    source = inspect.getsource(work.main)
    branch = source[source.index("if _is_extract_dks_source("):]
    preflight = branch.index("_direct_dks_preflight_check(")
    assert branch.index("stage1_root.mkdir(") > preflight, "stage 1's workspace must wait for preflight"
    assert branch.index("stage2_root.mkdir(") > preflight, "stage 2's workspace must wait for preflight"


# --- 2: DrumSep ownership ------------------------------------------------------------------------


def test_the_direct_dks_caller_judges_a_registry_owned_member_outside_its_table(tmp_path, monkeypatch):
    work = _load(PROCESS, "audio_separator_process_e3_owned")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_e3_owned")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    # A real registry member this caller's own table does not re-declare.
    name = "htdemucs.yaml"
    assert name not in work.DIRECT_DKS_MODEL_EXPECTED_SHA256
    expected = cat.expected_sha256(name)
    assert isinstance(expected, str) and re.fullmatch(r"[0-9a-f]{64}", expected), expected

    target = tmp_path / name
    target.write_bytes(b"not the declared descriptor")
    ok, detail = work._direct_dks_asset_hash_ok(target, name)
    assert ok is False, "a declared registry member is not verified by absence from the table"
    assert detail.startswith("invalid:" + work.DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON + ":"), detail
    assert f"expected={expected}" in detail, detail
    assert work._evict_direct_dks_asset_if_hash_mismatched(target, name) is False
    assert not target.exists(), "a mismatch against the registry pin is still evicted"


def test_the_direct_dks_caller_names_an_unowned_member_and_ignores_it(tmp_path, monkeypatch, capsys):
    work = _load(PROCESS, "audio_separator_process_e3_unowned")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_e3_unowned")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    name = "fixture_unowned_member.onnx"
    assert cat.expected_sha256(name) is None
    original = b"unrelated bytes"
    target = tmp_path / name
    target.write_bytes(original)

    assert work._direct_dks_asset_hash_ok(target, name) == (True, "unowned")
    ready, unready = work._direct_dks_assets_ready(tmp_path, {name: "https://example.invalid"})
    err = capsys.readouterr().err

    assert ready is True, "an unowned file is ignored by readiness"
    assert unready == []
    assert f"drumsep_unowned_asset={target}" in err, "the condition is named for the log, not absorbed"
    assert target.read_bytes() == original, "unowned files are never modified or removed"


# --- 5: the block survives the worker ------------------------------------------------------------


def test_processing_download_blocked_survives_the_preflight_classifier():
    work = _load(PROCESS, "audio_separator_process_e3_classify")
    detail = "processing_download_blocked:asset_ready_check_failed:/models/x.ckpt:missing"
    assert work._classify_direct_dks_preflight_reason(detail) == "processing_download_blocked"
    # The established classifications do not move.
    assert work._classify_direct_dks_preflight_reason("unsupported_requested_model") == "drumsep_model_missing"
    assert work._classify_direct_dks_preflight_reason(
        "asset_integrity_mismatch:x.ckpt:expected=a:actual=b"
    ) == "drumsep_model_integrity_failed"


# --- 6: the user-visible recovery is the platform rule -------------------------------------------


def _lua() -> str:
    for name in ("lua5.4", "lua", "luajit", "lua5.1"):
        path = shutil.which(name)
        if path:
            return path
    pytest.skip("no Lua interpreter available")


def _render_blocked_failure(tmp_path: Path, os_name: str) -> str:
    src = MAIN_LUA.read_text(encoding="utf-8")
    rule_start = src.index('B0_MODEL_BLOCK_MESSAGE = (OS == "Windows")')
    rule = src[rule_start:src.index("\n\n", rule_start)]
    start = src.index("local function buildKnownSeparationFailureMessage(")
    end = src.index("\nend\n", start) + len("\nend\n")
    chunk = src[start:end]
    harness = (
        f'OS = "{os_name}"\n'
        + rule
        + "\nDKS_WORKFLOW = { DIRECT_DKS_MODEL = 'model' }\n"
        "SW_LOG = { getLogPath = function() return 'debug.log' end }\n"
        "function trSafeValue(_, default) return default end\n"
        + chunk
        + "\nlocal f = io.open(arg[1], 'r'); local text = f:read('*a'); f:close()\n"
        "io.write(tostring(buildKnownSeparationFailureMessage(text, 1, 'cmd', 'log.txt', 'debug.log', '')))\n"
    )
    script = tmp_path / f"render-{os_name}.lua"
    script.write_text(harness, encoding="utf-8")
    log = tmp_path / f"log-{os_name}.txt"
    log.write_text(
        "error_stage=stage2_separate\nerror_reason=processing_download_blocked\n"
        "processing_download_blocked: requested model is outside the managed pair\n",
        encoding="utf-8",
    )
    proc = subprocess.run([_lua(), str(script), str(log)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_the_user_visible_failure_keeps_the_block_and_uses_the_platform_rule(tmp_path):
    windows = _render_blocked_failure(tmp_path, "Windows")
    linux = _render_blocked_failure(tmp_path, "Linux")
    marker = "A required model is not installed and processing is not allowed to download it."
    for text in (windows, linux):
        assert marker in text
        assert "error_reason=processing_download_blocked" in text
    assert "Re-run the STEMwerk installer" in windows
    assert "Open STEMwerk Setup and run Repair" not in windows
    assert "Open STEMwerk Setup and run Repair" in linux
    assert "Re-run the STEMwerk installer" not in linux


# --- 3: the version gate names its condition -----------------------------------------------------


def test_the_version_gate_names_the_condition_it_declines_the_adapter_for(monkeypatch, capsys):
    sys.path.insert(0, str(VENDOR))
    try:
        from stemwerk_core import separator as core
    finally:
        sys.path.remove(str(VENDOR))
    monkeypatch.setattr(core, "_pkg_version", lambda _name: "0.34.1")
    original = object()

    assert core._demucs_progress_separator(original, lambda *a, **k: None) is original
    err = capsys.readouterr().err
    assert "demucs_progress_adapter=original" in err
    assert "reason=audio_separator_version:0.34.1" in err
