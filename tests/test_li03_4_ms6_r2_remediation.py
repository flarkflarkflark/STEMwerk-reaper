"""Behavioral verification for LI-03.4 MS6-R2 independent review remediation."""

from __future__ import annotations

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
MAIN_LUA = ROOT / "scripts" / "reaper" / "STEMwerk.lua"
PROCESS = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
CATALOG_PATH = INTERNAL / "stemwerk_model_catalog.py"
HELPER_PATH = INTERNAL / "stemwerk_drumsep_process.py"
I18N_MAIN = ROOT / "i18n" / "languages.lua"
I18N_MIRROR = ROOT / "scripts" / "reaper" / "i18n" / "languages.lua"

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


def _run_full_support_bundle_lua(tmp_path: Path, tail_lua: str, env_overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Execute the complete STEMwerk_Save_Support_Bundle.lua chunk (minus entrypoint) in Lua 5.4."""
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
    script = tmp_path / "full_bundle_probe.lua"
    script.write_text(prologue + src.removesuffix("runWithBusyWindow(...)\n") + "\n" + tail_lua + "\n", encoding="utf-8")
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run([LUA, str(script)], capture_output=True, text=True, env=env, timeout=30)


# --- R2-A: Custom HOME-root support-bundle privacy redaction ---


@pytest.mark.parametrize(
    "env_vars,cases",
    [
        (
            {"HOME": "/root", "USERPROFILE": ""},
            [
                ("/root/.stemwerk/runtime/state/bootstrap.env", "[HOME_DIR]/.stemwerk/runtime/state/bootstrap.env"),
                ("/root", "[HOME_DIR]"),
                ("/rootkit/do_not_redact.log", "/rootkit/do_not_redact.log"),
            ],
        ),
        (
            {"HOME": "/var/home/flark", "USERPROFILE": ""},
            [
                ("/var/home/flark/.stemwerk/runtime/state/bootstrap.env", "[HOME_DIR]/.stemwerk/runtime/state/bootstrap.env"),
                ("/var/home/flark2/keep.log", "[HOME_DIR]/keep.log"),  # /var/home/<user> is standard OSTree home root
            ],
        ),
        (
            {"HOME": "/srv/custom_users/alice", "USERPROFILE": ""},
            [
                ("/srv/custom_users/alice/.local/share/STEMwerk/logs/run.log", "[HOME_DIR]/.local/share/STEMwerk/logs/run.log"),
                ('path="/srv/custom_users/alice/My Mix/notes.txt"', 'path="[HOME_DIR]/My Mix/notes.txt"'),
                ("/srv/custom_users/alice2/unrelated.log", "/srv/custom_users/alice2/unrelated.log"),
            ],
        ),
        (
            {"HOME": "/srv/custom_users/other", "USERPROFILE": r"C:\Profiles\flark"},
            [
                (r"C:\Profiles\flark\AppData\Local\STEMwerk\components.log", r"[HOME_DIR]\AppData\Local\STEMwerk\components.log"),
                ("c:/profiles/FLARK/AppData/Local/STEMwerk/ready.env", "[HOME_DIR]/AppData/Local/STEMwerk/ready.env"),
                (r"C:\Profiles\flark2\keep.log", r"C:\Profiles\flark2\keep.log"),
            ],
        ),
        (
            {"HOME": "/srv/custom_users/other", "USERPROFILE": r"D:\Custom Profiles\Jane Doe"},
            [
                (r'"D:\Custom Profiles\Jane Doe\AppData\Local\STEMwerk\log.txt"', r'"[HOME_DIR]\AppData\Local\STEMwerk\log.txt"'),
                (r"err at D:\Custom Profiles\Jane Doe\AppData\state.env failed", r"err at [HOME_DIR]\AppData\state.env failed"),
            ],
        ),
    ],
)
def test_r2a_custom_home_roots_redacted_in_full_bundle_chunk(tmp_path, env_vars, cases):
    checks = []
    for raw, expected in cases:
        checks.append(
            f"do local got = sanitizeTextContent({json.dumps(raw)}); "
            f"assert(got == {json.dumps(expected)}, 'expected ' .. {json.dumps(expected)} .. ' got ' .. tostring(got)) end"
        )
    proc = _run_full_support_bundle_lua(tmp_path, "\n".join(checks) + "\nprint('R2A_OK')", env_overrides=env_vars)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "R2A_OK" in proc.stdout


def test_r2a_receipt_export_redacts_custom_home_and_preserves_original_bytes(tmp_path):
    custom_home = "/srv/custom_users/secret_engineer"
    win_home = r"C:\Profiles\secret_win_user"
    runtime_base = tmp_path / "runtime"
    attempts_dir = runtime_base / "state" / "provisioning_attempts"
    attempts_dir.mkdir(parents=True)
    attempt_id = "0123456789abcdef0123456789abcdef"
    receipt_text = (
        "SCHEMA=1\n"
        f"ATTEMPT_ID={attempt_id}\n"
        "STATUS=failed\n"
        "REQUESTED_BACKEND=cpu\n"
        f"STATUS_REASON=PermissionError: [Errno 13] {custom_home}/.local/share/STEMwerk/state.env\n"
        f"FAILURE_DETAIL=Win path {win_home}\\AppData\\Local\\STEMwerk\\components.log and /root/.stemwerk/x.log\n"
    )
    receipt_bytes = receipt_text.encode("utf-8")
    latest_path = runtime_base / "state" / "latest_provisioning.env"
    attempt_path = attempts_dir / f"{attempt_id}.env"
    latest_path.write_bytes(receipt_bytes)
    attempt_path.write_bytes(receipt_bytes)

    dest = tmp_path / "bundle_out"
    dest.mkdir()
    tail = f"""
    local context = {{
        runtimeBase = {json.dumps(str(runtime_base))},
        now = "2026-12-15T01:00:00Z",
        sources = {{}},
        safeFile = PROVISIONING.safeFile,
    }}
    local roots = {{
        {{ name = "latest", verdict = {{ status = "failed", source = {json.dumps(str(latest_path))} }} }}
    }}
    local copiedFiles = {{}}
    PROVISIONING.collect(context, roots, {json.dumps(str(dest))}, copiedFiles, {{}})
    print("COPIED=" .. table.concat(copiedFiles, "|"))
    """
    proc = _run_full_support_bundle_lua(
        tmp_path,
        tail,
        env_overrides={"HOME": custom_home, "USERPROFILE": win_home},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout

    # Original stored receipts are preserved byte-for-byte.
    assert latest_path.read_bytes() == receipt_bytes
    assert attempt_path.read_bytes() == receipt_bytes

    exported_latest = (dest / "latest.env").read_text(encoding="utf-8")
    exported_attempt = (dest / "provisioning_attempts" / f"{attempt_id}.env").read_text(encoding="utf-8")
    for exported in (exported_latest, exported_attempt):
        assert "secret_engineer" not in exported, exported
        assert "secret_win_user" not in exported, exported
        assert "/root/" not in exported, exported
        assert "[HOME_DIR]/.local/share/STEMwerk/state.env" in exported, exported
        assert r"[HOME_DIR]\AppData\Local\STEMwerk\components.log" in exported, exported
        assert "[HOME_DIR]/.stemwerk/x.log" in exported, exported
    assert "(redacted)" in proc.stdout


# --- R2-B: Registry fail-closed, pre-fetch validation, L6 size, non-blank loader schema ---


@pytest.mark.parametrize(
    "bad_registry_content",
    [
        "{}",
        json.dumps({"normal.fast": {"assets": [{"file": "htdemucs.yaml", "size": 21, "sha256": "a" * 64}]}}),
        json.dumps({"normal.fast": "not-a-dict", "normal.quality": {}, "normal.sixstem": {}, "drumsep": {}}),
        json.dumps(
            {
                "normal.fast": {"assets": []},
                "normal.quality": {"assets": [{"file": "htdemucs_ft.yaml"}]},
                "normal.sixstem": {"assets": [{"file": "htdemucs_6s.yaml"}]},
                "drumsep": {"assets": [{"file": "drumsep.ckpt"}]},
            }
        ),
        json.dumps(
            {
                "normal.fast": {"assets": [{"file": "   "}]},
                "normal.quality": {"assets": [{"file": "htdemucs_ft.yaml"}]},
                "normal.sixstem": {"assets": [{"file": "htdemucs_6s.yaml"}]},
                "drumsep": {"assets": [{"file": "drumsep.ckpt"}]},
            }
        ),
    ],
)
def test_r2b_empty_or_structurally_invalid_registry_fails_closed(tmp_path, monkeypatch, bad_registry_content):
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r2b_invalid")
    bad_file = tmp_path / "stemwerk_core_models.json"
    bad_file.write_text(bad_registry_content, encoding="utf-8")
    cat.REGISTRY_SOURCE_PATH = bad_file

    asset = tmp_path / "htdemucs.yaml"
    asset.write_bytes(b"present-file")
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        cat.verify_model_asset(str(asset), "htdemucs.yaml")

    work = _load(PROCESS, "audio_separator_process_r2b_invalid")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    ready, unready = work._direct_dks_assets_ready(tmp_path, {"htdemucs.yaml": "https://example.invalid/htdemucs.yaml"})
    assert ready is False, "invalid registry must never produce ready=True"
    assert len(unready) == 1 and "registry_unreadable" in unready[0], unready
    assert asset.read_bytes() == b"present-file"


def test_r2b_download_and_preflight_validate_registry_before_network_or_mkdir(tmp_path, monkeypatch):
    work = _load(PROCESS, "audio_separator_process_r2b_prefetch")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r2b_prefetch")
    cat.REGISTRY_SOURCE_PATH = tmp_path / "missing_registry.json"
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)

    target_dir = tmp_path / "fresh_models_dir"
    assert not target_dir.exists()
    # autouse network_attempts fixture guarantees zero urllib/socket calls!
    dl_ok, dl_detail = work._download_direct_dks_assets(
        target_dir, {"htdemucs.yaml": "https://example.invalid/htdemucs.yaml"}
    )
    assert dl_ok is False
    assert "registry_unreadable" in dl_detail, dl_detail
    assert not target_dir.exists(), "failed registry validation must not create model directory"

    # Also test _direct_dks_preflight_check(..., allow_downloads=True) with empty invalid registry
    empty_reg = tmp_path / "empty_registry.json"
    empty_reg.write_text("{}", encoding="utf-8")
    cat2 = _load(CATALOG_PATH, "stemwerk_model_catalog_r2b_prefetch_empty")
    cat2.REGISTRY_SOURCE_PATH = empty_reg
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat2)
    monkeypatch.setattr(work, "_find_repo_download_checks_path", lambda: None)
    checks_dir = tmp_path / "preflight_models"
    checks_dir.mkdir()
    checks = {section: {} for section in work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
    checks["other_network_list_new"] = {
        work.DIRECT_DKS_MODEL_ENTRY_NAME: {"htdemucs.yaml": "https://example.invalid/htdemucs.yaml"}
    }
    (checks_dir / "download_checks.json").write_text(json.dumps(checks), encoding="utf-8")
    pf_ok, _, _, pf_detail = work._direct_dks_preflight_check(
        work.DIRECT_DKS_MODEL_ALIAS, checks_dir, allow_downloads=True
    )
    assert pf_ok is False
    assert "registry_unreadable" in str(pf_detail), pf_detail


@pytest.mark.parametrize("bad_size", [None, True, False, 0, -1, "100", 12.5])
def test_r2b_plus_l6_preflight_rejects_missing_or_malformed_size(tmp_path, monkeypatch, bad_size):
    work = _load(PROCESS, "audio_separator_process_r2b_l6")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r2b_l6")
    fake_model = {
        "logical_id": "dereverb",
        "primary_asset": "Reverb_HQ_By_FoxJoy.onnx",
        "assets": [{"file": "Reverb_HQ_By_FoxJoy.onnx", "size": bad_size, "sha256": "a" * 64}],
    }
    monkeypatch.setattr(cat, "get_model", lambda lid: fake_model if lid == "dereverb" else None)
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    (tmp_path / "Reverb_HQ_By_FoxJoy.onnx").write_bytes(b"" if bad_size in (False, 0) else b"x")

    with pytest.raises(RuntimeError, match="invalid_declared_size"):
        work._verify_plus_loader_assets(tmp_path, "dereverb")


def test_r2b_loader_schema_rejects_blank_and_whitespace_keys_or_values(tmp_path):
    work = _load(PROCESS, "audio_separator_process_r2b_blank")
    helper = _load(HELPER_PATH, "stemwerk_drumsep_process_r2b_blank")
    checks = tmp_path / "download_checks.json"

    for bad_entry in (
        {work.DIRECT_DKS_MODEL_FILENAME: ""},
        {work.DIRECT_DKS_MODEL_FILENAME: "   "},
        {"": "https://example.invalid/model", work.DIRECT_DKS_MODEL_FILENAME: "https://example.invalid/ok"},
        {"   ": "https://example.invalid/model"},
    ):
        data = {s: {} for s in work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
        data["other_network_list_new"] = {work.DIRECT_DKS_MODEL_ENTRY_NAME: bad_entry}
        checks.write_text(json.dumps(data), encoding="utf-8")
        _, assets, _, _, status = work._resolve_direct_dks_model_catalog_entry(
            work.DIRECT_DKS_MODEL_FILENAME, tmp_path
        )
        assert status == "catalog_entry_unusable", f"{bad_entry!r} returned {status!r}"
        assert assets == {}

    for bad_helper_entry in (
        {helper.DRUMSEP_MODEL_FILENAME: "   "},
        {helper.DRUMSEP_MODEL_FILENAME: ""},
        {"": "model.yaml"},
        {"   ": "model.yaml"},
    ):
        checks.write_text(
            json.dumps({"mdx23c_download_list": {"Entry": bad_helper_entry}}),
            encoding="utf-8",
        )
        path, resolution = helper._resolve_model_yaml_path(tmp_path, helper.DRUMSEP_MODEL_FILENAME)
        assert resolution == "catalog_entry_unusable", f"{bad_helper_entry!r} returned {(path, resolution)!r}"
        assert path is None

