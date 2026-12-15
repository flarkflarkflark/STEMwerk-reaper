"""Behavioral reproduction and closure tests for LI-03.4 MS6-R3 (Findings 2, 3, and 6)."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SUPPORT_BUNDLE = ROOT / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"
PROCESS = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
CATALOG_PATH = INTERNAL / "stemwerk_model_catalog.py"
CORE_MODELS_PATH = INTERNAL / "stemwerk_core_models.json"
LUA = shutil.which("lua5.4") or shutil.which("lua")


class NetworkAttempt(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def network_attempts(monkeypatch):
    attempts = []

    def refuse(name):
        def _refuse(*args, **kwargs):
            attempts.append((name, repr(args)[:200]))
            raise NetworkAttempt(f"network attempt during verification: {name}")
        return _refuse

    monkeypatch.setattr(socket, "getaddrinfo", refuse("socket.getaddrinfo"))
    monkeypatch.setattr(socket, "create_connection", refuse("socket.create_connection"))
    monkeypatch.setattr(socket.socket, "connect", refuse("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", refuse("socket.socket.connect_ex"))
    monkeypatch.setattr(urllib.request, "urlopen", refuse("urllib.request.urlopen"))
    try:
        import requests

        monkeypatch.setattr(requests.Session, "request", refuse("requests.Session.request"))
        monkeypatch.setattr(requests.Session, "send", refuse("requests.Session.send"))
    except ImportError:
        pass
    yield attempts
    assert attempts == [], f"unexpected network access: {attempts}"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _real_core_models() -> dict:
    return json.loads(CORE_MODELS_PATH.read_text(encoding="utf-8"))


# --- R3-A (Finding 2): Required asset membership, uniqueness, and complete pins ---


@pytest.mark.parametrize("model_id", ["normal.fast", "normal.quality", "normal.sixstem", "drumsep"])
def test_r3a_removing_required_asset_from_any_core_model_fails_closed(tmp_path, monkeypatch, model_id):
    """Exact reproduction of Kimi R2 probe: removing the last required asset from any core model
    must reject the registry instead of treating the removed asset as unowned + ready."""
    data = _real_core_models()
    removed = data[model_id]["assets"].pop()
    removed_name = removed["file"]

    bad_reg = tmp_path / "stemwerk_core_models.json"
    bad_reg.write_text(json.dumps(data), encoding="utf-8")

    cat = _load(CATALOG_PATH, f"cat_r3a_missing_{model_id.replace('.', '_')}")
    cat.REGISTRY_SOURCE_PATH = bad_reg
    asset_file = tmp_path / removed_name
    asset_file.write_bytes(b"present-unverified-bytes")

    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat.core_models()
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat.verify_model_asset(str(asset_file), removed_name)

    work = _load(PROCESS, f"work_r3a_missing_{model_id.replace('.', '_')}")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    # Use a non-managed filename (or removed filename when not in DIRECT_DKS_DECLARED_FILENAMES)
    probe_name = removed_name if removed_name not in work.DIRECT_DKS_DECLARED_FILENAMES else "htdemucs.yaml"
    probe_file = tmp_path / probe_name
    probe_file.write_bytes(b"present-unverified-bytes")
    ready, unready = work._direct_dks_assets_ready(tmp_path, {probe_name: f"https://example.invalid/{probe_name}"})
    assert ready is False, f"partial registry for {model_id} produced ready=True"
    assert len(unready) == 1 and "registry_unreadable" in unready[0], unready
    assert probe_file.read_bytes() == b"present-unverified-bytes"


def test_r3a_substituted_duplicate_or_wrong_primary_core_asset_fails_closed(tmp_path):
    base = _real_core_models()

    # 1. Substituted required asset (same count, valid pin shape, wrong filename)
    sub = copy.deepcopy(base)
    sub["normal.fast"]["assets"][1]["file"] = "substituted_weight.th"
    p_sub = tmp_path / "sub.json"
    p_sub.write_text(json.dumps(sub), encoding="utf-8")
    cat_sub = _load(CATALOG_PATH, "cat_r3a_sub")
    cat_sub.REGISTRY_SOURCE_PATH = p_sub
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat_sub.core_models()

    # 2. Duplicate asset within a model
    dup_in = copy.deepcopy(base)
    dup_in["normal.fast"]["assets"].append(copy.deepcopy(dup_in["normal.fast"]["assets"][0]))
    p_dup_in = tmp_path / "dup_in.json"
    p_dup_in.write_text(json.dumps(dup_in), encoding="utf-8")
    cat_dup_in = _load(CATALOG_PATH, "cat_r3a_dup_in")
    cat_dup_in.REGISTRY_SOURCE_PATH = p_dup_in
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat_dup_in.core_models()

    # 3. Duplicate asset ownership across two models
    dup_cross = copy.deepcopy(base)
    dup_cross["extra.model"] = {
        "logical_id": "extra.model",
        "primary_asset": "htdemucs.yaml",
        "assets": [copy.deepcopy(base["normal.fast"]["assets"][0])],
    }
    p_dup_cross = tmp_path / "dup_cross.json"
    p_dup_cross.write_text(json.dumps(dup_cross), encoding="utf-8")
    cat_dup_cross = _load(CATALOG_PATH, "cat_r3a_dup_cross")
    cat_dup_cross.REGISTRY_SOURCE_PATH = p_dup_cross
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat_dup_cross.core_models()

    # 4. Wrong primary_asset on a required model
    bad_primary = copy.deepcopy(base)
    bad_primary["normal.fast"]["primary_asset"] = "wrong.yaml"
    p_primary = tmp_path / "bad_primary.json"
    p_primary.write_text(json.dumps(bad_primary), encoding="utf-8")
    cat_primary = _load(CATALOG_PATH, "cat_r3a_primary")
    cat_primary.REGISTRY_SOURCE_PATH = p_primary
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat_primary.core_models()


@pytest.mark.parametrize(
    "mutation_name,mutator",
    [
        ("missing_sha256", lambda a: a.pop("sha256", None)),
        ("empty_sha256", lambda a: a.__setitem__("sha256", "")),
        ("malformed_sha256", lambda a: a.__setitem__("sha256", "ZZZZ" * 16)),
        ("missing_size", lambda a: a.pop("size", None)),
        ("zero_size", lambda a: a.__setitem__("size", 0)),
        ("negative_size", lambda a: a.__setitem__("size", -1)),
        ("bool_size", lambda a: a.__setitem__("size", True)),
        ("string_size", lambda a: a.__setitem__("size", "21")),
    ],
)
def test_r3a_missing_or_invalid_required_pin_fails_closed_never_unowned_ready(
    tmp_path, monkeypatch, mutation_name, mutator
):
    """Exact reproduction of Kimi R2 probes MISSING_SHA256_READY and MISSING_SIZE_READY."""
    data = _real_core_models()
    payload = b"fixture-htdemucs-yaml"
    data["normal.fast"]["assets"][0]["sha256"] = hashlib.sha256(payload).hexdigest()
    data["normal.fast"]["assets"][0]["size"] = len(payload)
    mutator(data["normal.fast"]["assets"][0])

    bad_reg = tmp_path / f"reg_{mutation_name}.json"
    bad_reg.write_text(json.dumps(data), encoding="utf-8")

    cat = _load(CATALOG_PATH, f"cat_r3a_pin_{mutation_name}")
    cat.REGISTRY_SOURCE_PATH = bad_reg
    target = tmp_path / "htdemucs.yaml"
    target.write_bytes(payload)

    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat.core_models()

    work = _load(PROCESS, f"work_r3a_pin_{mutation_name}")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    ready, unready = work._direct_dks_assets_ready(tmp_path, {"htdemucs.yaml": "https://example.invalid/htdemucs.yaml"})
    assert ready is False, f"{mutation_name} produced ready=True"
    assert len(unready) == 1 and "registry_unreadable" in unready[0], unready


# --- R3-A (Finding 3): No URL access or mkdir on partial / invalid-pin registry ---


@pytest.mark.parametrize("allow_downloads", [True, False])
def test_r3a_partial_or_missing_pin_registry_refuses_before_network_or_mkdir(
    tmp_path, monkeypatch, allow_downloads
):
    """Exact reproduction of Kimi R2 probe PARTIAL_REQUIRED_DOWNLOAD_CORRECTED."""
    data = _real_core_models()
    removed = data["normal.fast"]["assets"].pop()
    removed_name = removed["file"]
    bad_reg = tmp_path / "partial_core_models.json"
    bad_reg.write_text(json.dumps(data), encoding="utf-8")

    cat = _load(CATALOG_PATH, f"cat_r3a_acq_{allow_downloads}")
    cat.REGISTRY_SOURCE_PATH = bad_reg
    work = _load(PROCESS, f"work_r3a_acq_{allow_downloads}")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)

    # Direct download path: must fail closed with zero urlopen calls and zero directory creation.
    fresh_dir = tmp_path / f"fresh_dl_{allow_downloads}"
    assert not fresh_dir.exists()
    dl_ok, dl_detail = work._download_direct_dks_assets(
        fresh_dir, {removed_name: f"https://example.invalid/{removed_name}"}
    )
    assert dl_ok is False
    assert "registry_unreadable" in dl_detail, dl_detail
    assert not fresh_dir.exists(), "partial registry created target dir before rejection"

    # Preflight path: must fail closed before download_checks write or acquisition.
    monkeypatch.setattr(work, "_find_repo_download_checks_path", lambda: None)
    models = tmp_path / f"pf_models_{allow_downloads}"
    models.mkdir()
    checks = {section: {} for section in work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
    checks["other_network_list_new"] = {
        work.DIRECT_DKS_MODEL_ENTRY_NAME: {removed_name: f"https://example.invalid/{removed_name}"}
    }
    checks_file = models / "download_checks.json"
    checks_bytes = json.dumps(checks).encode("utf-8")
    checks_file.write_bytes(checks_bytes)

    pf_ok, _, _, pf_detail = work._direct_dks_preflight_check(
        work.DIRECT_DKS_MODEL_ALIAS, models, allow_downloads=allow_downloads
    )
    assert pf_ok is False
    assert "registry_unreadable" in str(pf_detail), pf_detail
    assert checks_file.read_bytes() == checks_bytes, "preflight mutated download_checks on invalid registry"
    assert not (models / removed_name).exists()


def test_r3a_unpinned_catalog_asset_never_reads_as_unowned_or_downloads(tmp_path, monkeypatch):
    """Defense in depth: a MODEL_CATALOG entry whose size or sha256 is invalid must report
    unpinned (never unowned + ready) and refuse acquisition before network/mkdir."""
    cat = _load(CATALOG_PATH, "cat_r3a_unpinned_catalog")
    work = _load(PROCESS, "work_r3a_unpinned_catalog")
    broken_model = {
        "logical_id": "broken_optional",
        "primary_asset": "broken_opt.ckpt",
        "assets": [{"file": "broken_opt.ckpt", "size": 0, "sha256": "a" * 64}],
    }
    monkeypatch.setitem(cat.MODEL_CATALOG, "broken_optional", broken_model)
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)

    target = tmp_path / "broken_opt.ckpt"
    target.write_bytes(b"present-bytes")
    ready, unready = work._direct_dks_assets_ready(tmp_path, {"broken_opt.ckpt": "https://example.invalid/opt"})
    assert ready is False
    assert len(unready) == 1 and "unpinned" in unready[0], unready

    fresh_dir = tmp_path / "fresh_unpinned"
    dl_ok, dl_detail = work._download_direct_dks_assets(
        fresh_dir, {"broken_opt.ckpt": "https://example.invalid/opt"}
    )
    assert dl_ok is False
    assert "unpinned" in dl_detail, dl_detail
    assert not fresh_dir.exists()


# --- R3-B (Finding 6): Atomic exclusive helper creation, explicit ownership, verified cleanup ---


def _run_full_support_bundle_lua(tmp_path: Path, tail_lua: str, env_overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    src = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    assert src.endswith("runWithBusyWindow(...)\n")
    prologue = (
        "reaper = {\n"
        "    GetOS = function() return 'Other' end,\n"
        "    GetResourcePath = function() return " + json.dumps(str(tmp_path)) + " end,\n"
        "    GetExtState = function() return '' end,\n"
        "    HasExtState = function() return false end,\n"
        "    EnumerateSubdirectories = function() return nil end,\n"
        "    EnumerateFiles = function() return nil end,\n"
        "    RecursiveCreateDirectory = function(p) return os.execute('mkdir -p ' .. string.format('%q', p)) == true and 1 or 0 end,\n"
        "}\n"
    )
    script = tmp_path / "full_bundle_r3b_probe.lua"
    script.write_text(prologue + src.removesuffix("runWithBusyWindow(...)\n") + "\n" + tail_lua + "\n", encoding="utf-8")
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run([LUA, str(script)], capture_output=True, text=True, env=env, timeout=30)


def test_r3b_concurrent_helper_insertion_preserves_sentinel_and_discloses_cleanup(tmp_path):
    """Exact reproduction of Kimi R2 probes RACE_SENTINEL_OVERWRITTEN and EARLY_RETURN_SCRATCH_LEFT.

    Case A: A sentinel is inserted at helperPath immediately after mkdir (collision before creation).
    Case B: A sentinel is inserted via io.open/writeFile hook (TOCTOU race between any check and write).
    In both cases:
      - RACE_SENTINEL must NEVER be overwritten and NEVER be deleted (not owned by invocation).
      - Ownership must fail closed (unavailable).
      - Remaining scratch directory must be explicitly disclosed in both inventory and diagnostics.
    """
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    (model_dir / "note.txt").write_text("x", encoding="utf-8")

    # Case A: Pre-existing helper inserted immediately after mkdir
    scratch_a = tmp_path / "scratch_a"
    scratch_a.mkdir()
    bundle_a = tmp_path / "bundle_a"
    bundle_a.mkdir()
    tail_a = f"""
    local orig_exec = execCommand
    local inserted_path = nil
    execCommand = function(cmd, args, timeout)
        local rc, out = orig_exec(cmd, args, timeout)
        if cmd == "mkdir" and rc == 0 and args and args[1] and args[1]:find("_stemwerk_model_ownership_", 1, true) then
            inserted_path = args[1] .. "/model_ownership_probe.py"
            local f = io.open(inserted_path, "wb")
            f:write("RACE_SENTINEL_A\\n")
            f:close()
        end
        return rc, out
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle_a))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    assert(inserted_path ~= nil, "mkdir hook never fired")
    print("INSERTED_PATH=" .. inserted_path)
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc_a = _run_full_support_bundle_lua(tmp_path, tail_a, env_overrides={"TMPDIR": str(scratch_a)})
    assert proc_a.returncode == 0, proc_a.stderr + proc_a.stdout
    inserted_a = Path(next(line.split("=", 1)[1] for line in proc_a.stdout.splitlines() if line.startswith("INSERTED_PATH=")))
    assert inserted_a.exists(), "unowned pre-existing sentinel was deleted!"
    assert inserted_a.read_text(encoding="utf-8") == "RACE_SENTINEL_A\n", "unowned pre-existing sentinel was overwritten!"
    inv_a = (bundle_a / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "unavailable" in inv_a
    assert "ownership helper cleanup: incomplete" in inv_a.lower(), f"early-return cleanup leak was silent:\n{inv_a}"
    assert "ownership helper cleanup:" in proc_a.stdout.lower(), f"cleanup warning missing in diagnostics:\n{proc_a.stdout}"

    # Case B: TOCTOU race hook on writeFile (if code still uses check-then-writeFile, sentinel gets overwritten)
    scratch_b = tmp_path / "scratch_b"
    scratch_b.mkdir()
    bundle_b = tmp_path / "bundle_b"
    bundle_b.mkdir()
    tail_b = f"""
    local orig_write = writeFile
    local race_path = nil
    writeFile = function(path, content, mode)
        if tostring(path):find("model_ownership_probe.py", 1, true) then
            race_path = path
            local f = io.open(path, "wb")
            f:write("RACE_SENTINEL_B\\n")
            f:close()
        end
        return orig_write(path, content, mode)
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle_b))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("RACE_PATH=" .. tostring(race_path or "NONE"))
    """
    proc_b = _run_full_support_bundle_lua(tmp_path, tail_b, env_overrides={"TMPDIR": str(scratch_b)})
    assert proc_b.returncode == 0, proc_b.stderr + proc_b.stdout
    # Either writeFile is never called for helperPath (atomic exclusive creation used instead),
    # OR if called it must never overwrite RACE_SENTINEL_B.
    assert "RACE_PATH=NONE" in proc_b.stdout, f"helper creation still routed through non-exclusive writeFile: {proc_b.stdout}"


def test_r3b_failed_helper_creation_without_collision_cleans_owned_scratch_dir(tmp_path):
    scratch = tmp_path / "scratch_fail"
    scratch.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    bundle = tmp_path / "bundle_fail"
    bundle.mkdir()

    tail = f"""
    local orig_popen = io.popen
    io.popen = function(cmd, mode)
        if mode == "w" and tostring(cmd):find("set -C", 1, true) then
            return nil, "simulated_excl_open_failure"
        end
        return orig_popen(cmd, mode)
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc = _run_full_support_bundle_lua(tmp_path, tail, env_overrides={"TMPDIR": str(scratch)})
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert list(scratch.iterdir()) == [], f"owned empty scratch dir leaked on creation failure: {list(scratch.iterdir())}"
    inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "unavailable" in inv


def test_r3b_dir_collision_retries_and_preserves_colliding_directory(tmp_path):
    scratch = tmp_path / "scratch_collide"
    scratch.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    bundle = tmp_path / "bundle_collide"
    bundle.mkdir()

    tail = f"""
    local orig_exec = execCommand
    local mkdir_attempts = 0
    local collider_file = nil
    execCommand = function(cmd, args, timeout)
        if cmd == "mkdir" and args and args[1] and args[1]:find("_stemwerk_model_ownership_", 1, true) then
            mkdir_attempts = mkdir_attempts + 1
            if mkdir_attempts == 1 then
                orig_exec("mkdir", {{args[1]}}, timeout)
                collider_file = args[1] .. "/keep_me.txt"
                local f = io.open(collider_file, "wb")
                f:write("COLLIDER_DATA")
                f:close()
                return 1, "File exists"
            end
        end
        return orig_exec(cmd, args, timeout)
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    assert(mkdir_attempts == 2, "expected retry after mkdir collision, got " .. tostring(mkdir_attempts))
    print("COLLIDER=" .. tostring(collider_file))
    """
    proc = _run_full_support_bundle_lua(tmp_path, tail, env_overrides={"TMPDIR": str(scratch)})
    assert proc.returncode == 0, proc.stderr + proc.stdout
    collider = Path(next(line.split("=", 1)[1] for line in proc.stdout.splitlines() if line.startswith("COLLIDER=")))
    assert collider.read_text(encoding="utf-8") == "COLLIDER_DATA"
    # Only the pre-existing colliding dir remains; our second invocation-owned dir was cleaned up.
    assert [p.name for p in scratch.iterdir()] == [collider.parent.name]
    inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "model_registry (" in inv


def test_r3b_ownership_helper_avoids_check_then_wb_and_keeps_local_headroom():
    src = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    start = src.index("local function collectModelOwnershipNames(")
    end = src.index("\n    local modelDir = resolveModelDir(", start)
    fn_src = src[start:end]
    assert 'writeFile(helperPath' not in fn_src, "collectModelOwnershipNames must not use non-exclusive writeFile"
    assert 'io.open(helperPath, "wb")' not in fn_src, "collectModelOwnershipNames must not use non-exclusive wb"
    top_locals = [line for line in src.splitlines() if line.startswith("local ") and not line.startswith("local --")]
    assert len(top_locals) <= 195, f"top-level local ceiling exceeded headroom: {len(top_locals)}"
