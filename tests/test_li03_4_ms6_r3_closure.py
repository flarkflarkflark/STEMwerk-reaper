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
