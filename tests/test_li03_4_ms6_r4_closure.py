"""Adversarial behavioral reproduction and closure tests for LI-03.4 MS6-R4 (Findings 3 & 6)."""

from __future__ import annotations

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


def _write_partial_core_models(path: Path, remove_from: str = "normal.fast") -> Path:
    data = json.loads(CORE_MODELS_PATH.read_text(encoding="utf-8"))
    data[remove_from]["assets"].pop()
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# --- R4-A (Finding 3): Unconditional registry validation for managed DrumSep assets ---


@pytest.mark.parametrize("registry_kind", ["partial_normal_fast", "partial_drumsep", "missing_file", "empty_json"])
def test_r4a_managed_drumsep_download_validates_registry_before_url_or_mkdir(
    tmp_path, monkeypatch, registry_kind
):
    """Exact reproduction of Kimi R3 probe PARTIAL_MANAGED_DOWNLOAD:
    Even when asset_map contains ONLY managed DrumSep checkpoint/YAML filenames,
    an incomplete or unreadable core registry must fail closed with zero URL calls,
    zero model-directory creation, and an explicit registry_unreadable reason."""
    cat = _load(CATALOG_PATH, f"cat_r4a_dl_{registry_kind}")
    if registry_kind == "partial_normal_fast":
        cat.REGISTRY_SOURCE_PATH = _write_partial_core_models(tmp_path / "reg.json", "normal.fast")
    elif registry_kind == "partial_drumsep":
        cat.REGISTRY_SOURCE_PATH = _write_partial_core_models(tmp_path / "reg.json", "drumsep")
    elif registry_kind == "missing_file":
        cat.REGISTRY_SOURCE_PATH = tmp_path / "absent.json"
    else:
        p = tmp_path / "empty.json"
        p.write_text("{}", encoding="utf-8")
        cat.REGISTRY_SOURCE_PATH = p

    work = _load(PROCESS, f"work_r4a_dl_{registry_kind}")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)

    managed_map = {
        work.DIRECT_DKS_MODEL_FILENAME: "https://example.invalid/managed.ckpt",
        work.DIRECT_DKS_MODEL_YAML: "https://example.invalid/managed.yaml",
    }
    fresh_dir = tmp_path / f"managed_models_{registry_kind}"
    assert not fresh_dir.exists()

    dl_ok, dl_detail = work._download_direct_dks_assets(fresh_dir, managed_map)
    assert dl_ok is False, f"managed download succeeded under {registry_kind}"
    assert "registry_unreadable" in dl_detail, dl_detail
    assert "model_registry_source_unreadable" in dl_detail, dl_detail
    assert not fresh_dir.exists(), f"model directory created under invalid registry ({registry_kind})"


@pytest.mark.parametrize("allow_downloads", [True, False])
def test_r4a_managed_drumsep_preflight_and_readiness_validate_registry_unconditionally(
    tmp_path, monkeypatch, allow_downloads
):
    """Managed DrumSep preflight (both allow_downloads=True and allow_downloads=False) and
    readiness must reject a partial core registry before catalog writes, mkdir, or URL fetch."""
    cat = _load(CATALOG_PATH, f"cat_r4a_pf_{allow_downloads}")
    cat.REGISTRY_SOURCE_PATH = _write_partial_core_models(tmp_path / "partial.json", "normal.fast")
    work = _load(PROCESS, f"work_r4a_pf_{allow_downloads}")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    monkeypatch.setattr(work, "_find_repo_download_checks_path", lambda: None)

    # Readiness with present managed files matching their pins must STILL fail closed on invalid registry.
    models_ready = tmp_path / f"ready_{allow_downloads}"
    models_ready.mkdir()
    ckpt_path = models_ready / work.DIRECT_DKS_MODEL_FILENAME
    yaml_path = models_ready / work.DIRECT_DKS_MODEL_YAML
    ckpt_bytes = b"managed-ckpt-fixture"
    yaml_bytes = b"managed-yaml-fixture"
    ckpt_path.write_bytes(ckpt_bytes)
    yaml_path.write_bytes(yaml_bytes)
    import hashlib

    monkeypatch.setattr(
        work,
        "DIRECT_DKS_MODEL_EXPECTED_SHA256",
        {
            work.DIRECT_DKS_MODEL_FILENAME: hashlib.sha256(ckpt_bytes).hexdigest(),
            work.DIRECT_DKS_MODEL_YAML: hashlib.sha256(yaml_bytes).hexdigest(),
        },
    )
    ready, unready = work._direct_dks_assets_ready(
        models_ready,
        {
            work.DIRECT_DKS_MODEL_FILENAME: "https://example.invalid/managed.ckpt",
            work.DIRECT_DKS_MODEL_YAML: "https://example.invalid/managed.yaml",
        },
    )
    assert ready is False
    assert all("registry_unreadable" in item for item in unready), unready
    assert ckpt_path.read_bytes() == ckpt_bytes
    assert yaml_path.read_bytes() == yaml_bytes

    # Preflight on a non-existent cache dir (builtin fallback asset_map contains managed pair only)
    # must fail closed WITHOUT creating the cache dir or download_checks.json.
    fresh_cache = tmp_path / f"fresh_pf_cache_{allow_downloads}"
    assert not fresh_cache.exists()
    pf_ok, _, _, pf_detail = work._direct_dks_preflight_check(
        work.DIRECT_DKS_MODEL_ALIAS,
        fresh_cache,
        allow_downloads=allow_downloads,
    )
    assert pf_ok is False
    assert "registry_unreadable" in str(pf_detail), pf_detail
    assert not fresh_cache.exists(), "preflight created cache dir despite invalid registry"
