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
