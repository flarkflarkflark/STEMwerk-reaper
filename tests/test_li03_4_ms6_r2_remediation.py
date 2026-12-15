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


# --- R2-C: Ownership-helper collision-safe scratch handling and observable cleanup ---


def test_r2c_preexisting_scratch_files_are_preserved_and_unique_dir_is_cleaned(tmp_path):
    scratch_base = tmp_path / "tmpbase"
    legacy_dir = scratch_base / "_stemwerk_model_ownership"
    legacy_dir.mkdir(parents=True)
    sentinel_helper = legacy_dir / "model_ownership_probe.py"
    sentinel_other = legacy_dir / "user_important.txt"
    sentinel_helper.write_bytes(b"# pre-existing user file MUST NOT BE OVERWRITTEN\n")
    sentinel_other.write_bytes(b"precious-data")

    model_dir = tmp_path / "models"
    model_dir.mkdir()
    (model_dir / "unowned_note.txt").write_text("hello", encoding="utf-8")
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()

    tail = f"""
    reaper.EnumerateFiles = function(path, idx)
        if path == {json.dumps(str(model_dir))} and idx == 0 then return "unowned_note.txt" end
        return nil
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle_dir))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc = _run_full_support_bundle_lua(
        tmp_path,
        tail,
        env_overrides={"TMPDIR": str(scratch_base), "AUDIO_SEPARATOR_MODEL_DIR": str(model_dir)},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout

    # Pre-existing files at the fixed legacy path must be completely untouched.
    assert sentinel_helper.read_bytes() == b"# pre-existing user file MUST NOT BE OVERWRITTEN\n"
    assert sentinel_other.read_bytes() == b"precious-data"
    # No leftover invocation-owned scratch directories remain.
    remaining = sorted(p.name for p in scratch_base.iterdir())
    assert remaining == ["_stemwerk_model_ownership"], f"leaked invocation scratch dirs: {remaining}"
    inv = (bundle_dir / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "unowned_note.txt" in inv, inv
    assert "ownership helper cleanup:" not in inv.lower()


def test_r2c_refused_cleanup_is_disclosed_in_inventory_and_diagnostics(tmp_path):
    scratch_base = tmp_path / "tmpbase"
    scratch_base.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    (model_dir / "extra.bin").write_bytes(b"123")
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()

    tail = f"""
    os.remove = function() return nil, "Permission denied" end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle_dir))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc = _run_full_support_bundle_lua(
        tmp_path,
        tail,
        env_overrides={"TMPDIR": str(scratch_base), "AUDIO_SEPARATOR_MODEL_DIR": str(model_dir)},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout

    inv = (bundle_dir / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "ownership helper cleanup:" in inv.lower(), f"cleanup failure was silent in inventory:\n{inv}"
    assert "ownership helper cleanup:" in proc.stdout.lower(), f"cleanup failure was silent in diagnostics:\n{proc.stdout}"


def test_r2c_windows_rd_cleanup_verifies_real_absence_and_discloses_failure(tmp_path):
    scratch_base = tmp_path / "tmpbase"
    scratch_base.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    (model_dir / "note.txt").write_text("x", encoding="utf-8")
    bundle_ok = tmp_path / "bundle_ok"
    bundle_ok.mkdir()
    bundle_fail = tmp_path / "bundle_fail"
    bundle_fail.mkdir()

    # Case 1: Windows rd actually deletes the unique directory -> final absence verified, no cleanup warning.
    tail_ok = f"""
    OS = "Windows"
    local orig_remove = os.remove
    local orig_exec = execCommand
    local rd_targets = {{}}
    os.remove = function(p)
        if not tostring(p):match("%.py$") then return nil, "Permission denied" end
        return orig_remove(p)
    end
    execCommand = function(cmd, args, timeout)
        if cmd == "cmd" and args[1] == "/c" and args[2] == "rd" then
            rd_targets[#rd_targets + 1] = args[3]
            os.execute("rm -rf " .. string.format("%q", args[3]))
            return 0, ""
        end
        if cmd == "cmd" and args[1] == "/c" and args[2] == "mkdir" then
            local ok = os.execute("mkdir " .. string.format("%q", args[3]))
            return (ok == true or ok == 0) and 0 or 1, ""
        end
        if cmd == "powershell.exe" and args and args[3] and args[3]:find("CreateNew", 1, true) then
            local target = args[3]:match("File%]::Open%('([^']+)'")
            local content = args[3]:match("GetBytes%('(.*)'%)")
            if target and content then
                content = content:gsub("''", "'")
                local p = io.popen("sh -c 'set -C; IFS= read -r t; cat > \\"$t\\"' 2>/dev/null", "w")
                if p then
                    p:write(target .. "\\n" .. content)
                    local cOk, _, rc = p:close()
                    return ((cOk == true and rc == 0) or cOk == 0) and 0 or 1, ""
                end
            end
            return 1, "CreateNew failed"
        end
        if cmd == {json.dumps(sys.executable)} then
            return 0, "source=model_registry\\nhtdemucs.yaml\\n"
        end
        return orig_exec(cmd, args, timeout)
    end
    getModelDirEntryStat = function(p)
        local f = io.open(p, "rb")
        if f then f:close(); return {{ ok = true, kind = "file", size = 1, epoch = 1 }} end
        local ok = os.execute("test -d " .. string.format("%q", p))
        if ok == true or ok == 0 then return {{ ok = true, kind = "dir", size = nil, epoch = 1 }} end
        return {{ ok = false, kind = "unresolved" }}
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle_ok))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    assert(#rd_targets == 1, "expected 1 rd call, got " .. tostring(#rd_targets))
    print("RD_TARGET=" .. rd_targets[1])
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc_ok = _run_full_support_bundle_lua(
        tmp_path,
        tail_ok,
        env_overrides={"TMPDIR": str(scratch_base), "AUDIO_SEPARATOR_MODEL_DIR": str(model_dir)},
    )
    assert proc_ok.returncode == 0, proc_ok.stderr + proc_ok.stdout
    assert list(scratch_base.iterdir()) == [], f"Windows scratch dir still exists: {list(scratch_base.iterdir())}"
    assert "ownership helper cleanup:" not in (bundle_ok / "model_dir_inventory.txt").read_text(encoding="utf-8").lower()

    # Case 2: Windows rd fails / leaves directory behind -> cleanup failure disclosed.
    tail_fail = tail_ok.replace(
        'os.execute("rm -rf " .. string.format("%q", args[3]))\n            return 0, ""',
        'return 1, "Access is denied"',
    ).replace(json.dumps(str(bundle_ok)), json.dumps(str(bundle_fail)))
    proc_fail = _run_full_support_bundle_lua(
        tmp_path,
        tail_fail,
        env_overrides={"TMPDIR": str(scratch_base), "AUDIO_SEPARATOR_MODEL_DIR": str(model_dir)},
    )
    assert proc_fail.returncode == 0, proc_fail.stderr + proc_fail.stdout
    inv_fail = (bundle_fail / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "ownership helper cleanup:" in inv_fail.lower(), f"Windows rd failure was silent:\n{inv_fail}"
    assert "ownership helper cleanup:" in proc_fail.stdout.lower(), f"Windows rd failure silent in diagnostics:\n{proc_fail.stdout}"


def test_r2c_consecutive_invocations_use_distinct_scratch_paths(tmp_path):
    scratch_base = tmp_path / "tmpbase"
    scratch_base.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    bundle1 = tmp_path / "b1"
    bundle2 = tmp_path / "b2"
    bundle1.mkdir()
    bundle2.mkdir()

    tail = f"""
    local seen = {{}}
    local orig_exec = execCommand
    execCommand = function(cmd, args, timeout)
        if cmd == {json.dumps(sys.executable)} and args and args[1] then
            seen[#seen + 1] = args[1]
        end
        return orig_exec(cmd, args, timeout)
    end
    appendModelDirInventorySection({{}}, {json.dumps(str(bundle1))}, {{}}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    appendModelDirInventorySection({{}}, {json.dumps(str(bundle2))}, {{}}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    assert(#seen == 2, "expected 2 probes")
    assert(seen[1] ~= seen[2], "consecutive invocations reused same scratch path: " .. tostring(seen[1]))
    print("SEEN_1=" .. seen[1])
    print("SEEN_2=" .. seen[2])
    """
    proc = _run_full_support_bundle_lua(
        tmp_path,
        tail,
        env_overrides={"TMPDIR": str(scratch_base), "AUDIO_SEPARATOR_MODEL_DIR": str(model_dir)},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert list(scratch_base.iterdir()) == []


# --- R2-D: EN/NL/DE localization for processing_download_blocked recovery ---


def test_r2d_processing_download_blocked_recovery_localized_en_nl_de_across_platforms(tmp_path):
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    assert I18N_MAIN.read_bytes() == I18N_MIRROR.read_bytes(), "language mirrors must stay byte-identical"

    main_src = MAIN_LUA.read_text(encoding="utf-8")
    tr_start = main_src.index("function trSafeValue(")
    tr_end = main_src.index("\nend\n", tr_start) + len("\nend\n")
    tr_chunk = main_src[tr_start:tr_end]

    fn_start = main_src.index("local function buildKnownSeparationFailureMessage(")
    fn_end = main_src.index("\nend\n", fn_start) + len("\nend\n")
    fn_chunk = main_src[fn_start:fn_end]

    i18n_mod = INTERNAL / "STEMwerk_I18N.lua"
    expectations = {
        "en": {
            "headline": "A required model is not installed and processing is not allowed to download it.",
            "Windows": ("Re-run the STEMwerk installer", "Repair"),
            "Linux": ("Open STEMwerk Setup and run Repair", "installer"),
            "macOS": ("Open STEMwerk Setup and run Repair", "installer"),
        },
        "nl": {
            "headline": "Een vereist model is niet geïnstalleerd",
            "Windows": ("STEMwerk-installer", "Herstel"),
            "Linux": ("Herstel", "STEMwerk-installer"),
            "macOS": ("Herstel", "STEMwerk-installer"),
        },
        "de": {
            "headline": "Ein erforderliches Modell ist nicht installiert",
            "Windows": ("STEMwerk-Installer", "Reparatur"),
            "Linux": ("Reparatur", "STEMwerk-Installer"),
            "macOS": ("Reparatur", "STEMwerk-Installer"),
        },
    }

    for lang, spec in expectations.items():
        for os_name in ("Windows", "Linux", "macOS"):
            harness = (
                f'OS = {json.dumps(os_name)}\n'
                f'SCRIPT_DIR = {json.dumps(str(ROOT / "scripts" / "reaper"))}\n'
                f'I18N = dofile({json.dumps(str(i18n_mod))})\n'
                'I18N.loadLanguages(SCRIPT_DIR)\n'
                f'I18N.setLanguage({json.dumps(lang)})\n'
                'function T(k) return I18N.T(k) end\n'
                'DKS_WORKFLOW = { DIRECT_DKS_MODEL = "model" }\n'
                'SW_LOG = { getLogPath = function() return "debug.log" end }\n'
                + tr_chunk
                + "\n"
                + fn_chunk
                + '\nlocal msg = buildKnownSeparationFailureMessage("error_stage=stage2_separate\\nerror_reason=processing_download_blocked\\n", 1, "cmd", "log.txt", "debug.log", "")\n'
                + 'io.write(tostring(msg))\n'
            )
            script = tmp_path / f"r2d_{lang}_{os_name}.lua"
            script.write_text(harness, encoding="utf-8")
            proc = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0, f"{lang}/{os_name}: {proc.stderr}"
            out = proc.stdout
            assert "error_reason=processing_download_blocked" in out
            assert spec["headline"] in out, f"{lang}/{os_name} missing localized headline: {out!r}"
            want, forbid = spec[os_name]
            assert want in out, f"{lang}/{os_name} missing expected route {want!r}: {out!r}"
            assert forbid not in out, f"{lang}/{os_name} leaked forbidden route {forbid!r}: {out!r}"



