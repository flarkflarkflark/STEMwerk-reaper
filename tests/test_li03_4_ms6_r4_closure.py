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


# --- R4-B (Finding 6): Adversarial scratch ownership & cleanup probes ---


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
    script = tmp_path / "full_bundle_r4b_probe.lua"
    script.write_text(prologue + src.removesuffix("runWithBusyWindow(...)\n") + "\n" + tail_lua + "\n", encoding="utf-8")
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run([LUA, str(script)], capture_output=True, text=True, env=env, timeout=30)


def test_r4b_partial_helper_write_cleans_up_owned_partial_file_and_scratch_dir(tmp_path):
    """Reproduces Kimi R3 probe PARTIAL_WRITE_CONFIRMED_SCRATCH_LEFT=1 / HELPER_LEFT=True.
    When exclusive creation succeeds and writing fails partway through, the invocation owns
    that partial file and must remove both the partial file and its empty scratch directory."""
    scratch = tmp_path / "scratch_partial"
    scratch.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    bundle = tmp_path / "bundle_partial"
    bundle.mkdir()

    tail = f"""
    local orig_popen = io.popen
    io.popen = function(cmd, mode)
        if mode == "w" and tostring(cmd):find("set -C", 1, true) then
            local buf = ""
            return {{
                write = function(_, data)
                    buf = buf .. tostring(data or "")
                    local target, body = buf:match("^([^\\n]+)\\n(.*)$")
                    if target and body then
                        -- Simulate atomic creation succeeding and writing only a partial prefix.
                        local f = io.open(target, "wb")
                        f:write(body:sub(1, 24))
                        f:close()
                    end
                    return true
                end,
                close = function(_)
                    return nil, "exit", 74
                end,
            }}
        end
        return orig_popen(cmd, mode)
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc = _run_full_support_bundle_lua(
        tmp_path,
        tail,
        env_overrides={"TMPDIR": str(scratch), "TEMP": str(scratch), "TMP": str(scratch)},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert list(scratch.iterdir()) == [], f"partial write left scratch behind: {list(scratch.rglob('*'))}"
    inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "unavailable" in inv

    # Also test Windows PowerShell partial write (exit 74 after CreateNew) cleanup.
    scratch_win = tmp_path / "scratch_partial_win"
    scratch_win.mkdir()
    bundle_win = tmp_path / "bundle_partial_win"
    bundle_win.mkdir()
    tail_win = f"""
    OS = "Windows"
    local orig_exec = execCommand
    execCommand = function(cmd, args, timeout)
        if cmd == "cmd" and args[1] == "/c" and args[2] == "mkdir" then
            local ok = os.execute("mkdir " .. string.format("%q", args[3]))
            return (ok == true or ok == 0) and 0 or 1, ""
        end
        if cmd == "powershell.exe" and args and args[3] and args[3]:find("CreateNew", 1, true) then
            local target = args[3]:match("File%]::Open%('([^']+)'")
            local content = args[3]:match("GetBytes%('(.*)'%)")
            if target and content then
                content = content:gsub("''", "'")
                local f = io.open(target, "wb")
                f:write(content:sub(1, 24))
                f:close()
            end
            return 74, "partial write"
        end
        if cmd == "cmd" and args[1] == "/c" and args[2] == "rd" then
            local ok = os.execute("rmdir " .. string.format("%q", args[3]) .. " 2>/dev/null")
            return (ok == true or ok == 0) and 0 or 1, ""
        end
        return orig_exec(cmd, args, timeout)
    end
    getModelDirEntryStat = function(p)
        local ok_d = os.execute("test -d " .. string.format("%q", p))
        if ok_d == true or ok_d == 0 then return {{ ok = true, kind = "dir", size = nil, epoch = 1 }} end
        local f = io.open(p, "rb")
        if f then f:close(); return {{ ok = true, kind = "file", size = 1, epoch = 1 }} end
        return {{ ok = false, kind = "unresolved" }}
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle_win))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    """
    proc_win = _run_full_support_bundle_lua(
        tmp_path,
        tail_win,
        env_overrides={"TMPDIR": str(scratch_win), "TEMP": str(scratch_win), "TMP": str(scratch_win)},
    )
    assert proc_win.returncode == 0, proc_win.stderr + proc_win.stdout
    assert list(scratch_win.iterdir()) == [], f"Windows partial write left scratch behind: {list(scratch_win.rglob('*'))}"


def test_r4b_posix_helper_replacement_and_symlink_swap_are_preserved_and_disclosed(tmp_path):
    """Reproduces Kimi R3 probe REPLACEMENT_DELETED=True.
    If helperPath is replaced with unrelated content (or swapped to a symlink) after creation,
    cleanup must NEVER delete it, and must preserve and disclose the residual scratch directory."""
    model_dir = tmp_path / "models"
    model_dir.mkdir()

    # Case 1: Content replacement
    scratch1 = tmp_path / "scratch_replace"
    scratch1.mkdir()
    bundle1 = tmp_path / "bundle_replace"
    bundle1.mkdir()
    tail1 = f"""
    local orig_exec = execCommand
    local helper_seen = nil
    execCommand = function(cmd, args, timeout)
        local rc, out = orig_exec(cmd, args, timeout)
        if cmd == {json.dumps(sys.executable)} and args and args[1] then
            helper_seen = args[1]
            local f = io.open(helper_seen, "wb")
            f:write("UNRELATED_REPLACEMENT\\n")
            f:close()
        end
        return rc, out
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle1))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("HELPER_SEEN=" .. tostring(helper_seen))
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc1 = _run_full_support_bundle_lua(tmp_path, tail1, env_overrides={"TMPDIR": str(scratch1)})
    assert proc1.returncode == 0, proc1.stderr + proc1.stdout
    helper1 = Path(next(l.split("=", 1)[1] for l in proc1.stdout.splitlines() if l.startswith("HELPER_SEEN=")))
    assert helper1.exists(), "replaced helper file was deleted!"
    assert helper1.read_text(encoding="utf-8") == "UNRELATED_REPLACEMENT\n"
    assert len(list(scratch1.iterdir())) == 1
    inv1 = (bundle1 / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "ownership helper cleanup: incomplete" in inv1.lower(), inv1
    assert "ownership helper cleanup:" in proc1.stdout.lower(), proc1.stdout

    # Case 2: Symlink swap pointing to an external file with identical bytes
    scratch2 = tmp_path / "scratch_sym"
    scratch2.mkdir()
    bundle2 = tmp_path / "bundle_sym"
    bundle2.mkdir()
    external_target = tmp_path / "external_copy.py"
    tail2 = f"""
    local orig_exec = execCommand
    local helper_seen = nil
    execCommand = function(cmd, args, timeout)
        local rc, out = orig_exec(cmd, args, timeout)
        if cmd == {json.dumps(sys.executable)} and args and args[1] then
            helper_seen = args[1]
            local f = io.open(helper_seen, "rb")
            local exact = f:read("*a")
            f:close()
            local ext = io.open({json.dumps(str(external_target))}, "wb")
            ext:write(exact)
            ext:close()
            os.remove(helper_seen)
            os.execute("ln -s " .. string.format("%q", {json.dumps(str(external_target))}) .. " " .. string.format("%q", helper_seen))
        end
        return rc, out
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle2))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("HELPER_SEEN=" .. tostring(helper_seen))
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc2 = _run_full_support_bundle_lua(tmp_path, tail2, env_overrides={"TMPDIR": str(scratch2)})
    assert proc2.returncode == 0, proc2.stderr + proc2.stdout
    helper2 = Path(next(l.split("=", 1)[1] for l in proc2.stdout.splitlines() if l.startswith("HELPER_SEEN=")))
    assert helper2.is_symlink(), "symlink swap at helperPath was deleted!"
    assert external_target.exists(), "external symlink target was deleted!"
    inv2 = (bundle2 / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "ownership helper cleanup: incomplete" in inv2.lower(), inv2


def test_r4b_windows_unexpected_file_is_preserved_without_recursive_rd(tmp_path):
    """Reproduces Kimi R3 probe WINDOWS_OTHER_DELETED=True.
    On Windows, an unrelated file appearing inside the scratch dir must NEVER be deleted;
    recursive rd (/s /q) must never be used, and residual scratch state must be disclosed."""
    scratch = tmp_path / "scratch_win_other"
    scratch.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    bundle = tmp_path / "bundle_win_other"
    bundle.mkdir()

    tail = f"""
    OS = "Windows"
    local orig_remove = os.remove
    local orig_exec = execCommand
    local other_file = nil
    local rd_saw_recursive = false
    os.remove = function(p)
        if not tostring(p):match("%.py$") then return nil, "Permission denied" end
        return orig_remove(p)
    end
    execCommand = function(cmd, args, timeout)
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
        if cmd == {json.dumps(sys.executable)} and args and args[1] then
            local dir = args[1]:match("^(.*)[/\\\\][^/\\\\]+$")
            other_file = dir .. "/unrelated.txt"
            local f = io.open(other_file, "wb")
            f:write("DO_NOT_DELETE_WINDOWS\\n")
            f:close()
            return 0, "source=model_registry\\nhtdemucs.yaml\\n"
        end
        if cmd == "cmd" and args[1] == "/c" and args[2] == "rd" then
            for i = 3, #args do
                local tok = tostring(args[i]):lower()
                if tok == "/s" or tok == "/q" then rd_saw_recursive = true end
            end
            if rd_saw_recursive then
                os.execute("rm -rf " .. string.format("%q", args[3]))
                return 0, ""
            end
            -- Accurate non-recursive Windows rd: fails when directory is non-empty!
            local ok = os.execute("rmdir " .. string.format("%q", args[3]) .. " 2>/dev/null")
            return (ok == true or ok == 0) and 0 or 1, ""
        end
        return orig_exec(cmd, args, timeout)
    end
    getModelDirEntryStat = function(p)
        local ok_l = os.execute("test -L " .. string.format("%q", p))
        if ok_l == true or ok_l == 0 then return {{ ok = true, kind = "link", size = 0, epoch = 1 }} end
        local ok_d = os.execute("test -d " .. string.format("%q", p))
        if ok_d == true or ok_d == 0 then return {{ ok = true, kind = "dir", size = nil, epoch = 1 }} end
        local f = io.open(p, "rb")
        if f then f:close(); return {{ ok = true, kind = "file", size = 1, epoch = 1 }} end
        return {{ ok = false, kind = "unresolved" }}
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("OTHER_FILE=" .. tostring(other_file))
    print("RD_RECURSIVE=" .. tostring(rd_saw_recursive))
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc = _run_full_support_bundle_lua(
        tmp_path,
        tail,
        env_overrides={"TMPDIR": str(scratch), "TEMP": str(scratch), "TMP": str(scratch)},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "RD_RECURSIVE=false" in proc.stdout, "recursive Windows rd (/s /q) must not be used!"
    other = Path(next(l.split("=", 1)[1] for l in proc.stdout.splitlines() if l.startswith("OTHER_FILE=")))
    assert other.exists(), "unrelated Windows file inside scratch dir was deleted!"
    assert other.read_text(encoding="utf-8") == "DO_NOT_DELETE_WINDOWS\n"
    assert not (other.parent / "model_ownership_probe.py").exists(), "owned helper should still be removed"
    inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "ownership helper cleanup: incomplete" in inv.lower(), inv
    assert "ownership helper cleanup:" in proc.stdout.lower(), proc.stdout


def test_r4b_preexisting_symlink_at_helper_path_preserved_with_early_return_disclosure(tmp_path):
    """Pre-creation symlink collision at helperPath preserves both symlink and external target
    and discloses the residual scratch directory on early return."""
    scratch = tmp_path / "scratch_presym"
    scratch.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    bundle = tmp_path / "bundle_presym"
    bundle.mkdir()
    ext = tmp_path / "external_sentinel.txt"
    ext.write_text("EXTERNAL_TARGET\n", encoding="utf-8")

    tail = f"""
    local orig_exec = execCommand
    local sym_path = nil
    execCommand = function(cmd, args, timeout)
        local rc, out = orig_exec(cmd, args, timeout)
        if cmd == "mkdir" and rc == 0 and args and args[1] and args[1]:find("_stemwerk_model_ownership_", 1, true) then
            sym_path = args[1] .. "/model_ownership_probe.py"
            os.execute("ln -s " .. string.format("%q", {json.dumps(str(ext))}) .. " " .. string.format("%q", sym_path))
        end
        return rc, out
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("SYM_PATH=" .. tostring(sym_path))
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc = _run_full_support_bundle_lua(
        tmp_path,
        tail,
        env_overrides={"TMPDIR": str(scratch), "TEMP": str(scratch), "TMP": str(scratch)},
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    sym = Path(next(l.split("=", 1)[1] for l in proc.stdout.splitlines() if l.startswith("SYM_PATH=")))
    assert sym.is_symlink()
    assert ext.read_text(encoding="utf-8") == "EXTERNAL_TARGET\n"
    inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "unavailable" in inv
    assert "exclusive create failed" in inv
    assert "ownership helper cleanup: incomplete" in inv.lower(), inv
    assert "ownership helper cleanup:" in proc.stdout.lower(), proc.stdout

    # Case 2: Dangling (broken) symlink pre-existing at helperPath must not be followed,
    # must not create the missing target, and must be preserved with disclosure.
    scratch_d = tmp_path / "scratch_dangling"
    scratch_d.mkdir()
    bundle_d = tmp_path / "bundle_dangling"
    bundle_d.mkdir()
    missing_target = tmp_path / "must_never_be_created.txt"
    tail_d = f"""
    local orig_exec = execCommand
    local sym_path = nil
    execCommand = function(cmd, args, timeout)
        local rc, out = orig_exec(cmd, args, timeout)
        if cmd == "mkdir" and rc == 0 and args and args[1] and args[1]:find("_stemwerk_model_ownership_", 1, true) then
            sym_path = args[1] .. "/model_ownership_probe.py"
            os.execute("ln -s " .. string.format("%q", {json.dumps(str(missing_target))}) .. " " .. string.format("%q", sym_path))
        end
        return rc, out
    end
    local diagnostics = {{}}
    appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle_d))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
    print("SYM_PATH=" .. tostring(sym_path))
    print("DIAG=" .. table.concat(diagnostics, "\\n"))
    """
    proc_d = _run_full_support_bundle_lua(
        tmp_path,
        tail_d,
        env_overrides={"TMPDIR": str(scratch_d), "TEMP": str(scratch_d), "TMP": str(scratch_d)},
    )
    assert proc_d.returncode == 0, proc_d.stderr + proc_d.stdout
    sym_d = Path(next(l.split("=", 1)[1] for l in proc_d.stdout.splitlines() if l.startswith("SYM_PATH=")))
    assert sym_d.is_symlink(), "dangling symlink was removed!"
    assert not missing_target.exists(), "dangling symlink target was created!"
    inv_d = (bundle_d / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "exclusive create failed" in inv_d, inv_d
    assert "ownership helper cleanup: incomplete" in inv_d.lower(), inv_d
