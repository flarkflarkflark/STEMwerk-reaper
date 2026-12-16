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
    """Kimi R3 probe PARTIAL_WRITE_CONFIRMED_SCRATCH_LEFT=1 / HELPER_LEFT=True.
    Since MS6-R5 the program is never written, so it cannot be partial: no write route is used on
    POSIX or Windows. What can still be cut short is the lookup's output, and that must make
    ownership unavailable instead of classifying files against an incomplete list."""
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    (model_dir / "note.txt").write_text("x", encoding="utf-8")
    full = "source=model_registry count=1 length=26 names=687464656d7563732e79616d6c end\n"

    for os_name in ("Linux", "Windows"):
        for label, output in (("complete", full), ("partial", full[:24]), ("no_end", full.rsplit(" end", 1)[0])):
            scratch = tmp_path / f"scratch_{os_name}_{label}"
            scratch.mkdir()
            bundle = tmp_path / f"bundle_{os_name}_{label}"
            bundle.mkdir()
            tail = f"""
            OS = "{os_name}"
            local orig_popen = io.popen
            io.popen = function(cmd, mode)
                if mode == "w" then print("WRITE=" .. tostring(cmd)) end
                return orig_popen(cmd, mode)
            end
            execCommand = function(cmd, args, timeout)
                if cmd == {json.dumps(sys.executable)} then return 0, {json.dumps(output)} end
                print("WRITE=" .. cmd .. " " .. table.concat(args, " "))
                return 1, ""
            end
            getModelDirEntryStat = function(p) return {{ ok = true, kind = "dir", size = nil, epoch = 1 }} end
            local diagnostics = {{}}
            appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
            """
            proc = _run_full_support_bundle_lua(
                tmp_path,
                tail,
                env_overrides={"TMPDIR": str(scratch), "TEMP": str(scratch), "TMP": str(scratch)},
            )
            assert proc.returncode == 0, proc.stderr + proc.stdout
            assert "WRITE=" not in proc.stdout, f"{os_name}: {proc.stdout}"
            assert list(scratch.iterdir()) == [], f"lookup left state behind: {list(scratch.rglob('*'))}"
            inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
            expected = "model_registry (1 declared" if label == "complete" else "unavailable (helper output was incomplete)"
            assert f"ownership source: {expected}" in inv, f"{os_name}/{label}:\n{inv}"


def test_r4b_posix_helper_replacement_and_symlink_swap_are_preserved_and_disclosed(tmp_path):
    """Kimi R3 probe REPLACEMENT_DELETED=True.
    The attack replaced the program file right after it ran, with unrelated content or with a
    symlink. The hook stays armed for any file the interpreter is given; since MS6-R5 it is given
    none, so nothing can be swapped in and nothing is deleted or left behind."""
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    external_target = tmp_path / "external_copy.py"
    external_target.write_text("EXTERNAL_TARGET\n", encoding="utf-8")

    attacks = {
        "replace": 'echo UNRELATED_REPLACEMENT > "$1"',
        "symlink": f'rm -f "$1"; ln -s {json.dumps(str(external_target))} "$1"',
    }
    for label, attack in attacks.items():
        scratch = tmp_path / f"scratch_{label}"
        scratch.mkdir()
        bundle = tmp_path / f"bundle_{label}"
        bundle.mkdir()
        tail = f"""
        local orig_exec, orig_remove = execCommand, os.remove
        os.remove = function(p) print("REMOVE=" .. tostring(p)); return orig_remove(p) end
        local launches = 0
        execCommand = function(cmd, args, timeout)
            local rc, out = orig_exec(cmd, args, timeout)
            if cmd == {json.dumps(sys.executable)} then
                launches = launches + 1
                for _, value in ipairs(args) do
                    local f = io.open(value .. "", "rb")
                    if f and f:read(0) then
                        f:close()
                        print("SWAPPED=" .. value)
                        os.execute("set -- " .. quoteArg(value) .. "; " .. {json.dumps(attack)})
                    end
                end
            end
            return rc, out
        end
        local diagnostics = {{}}
        appendModelDirInventorySection(diagnostics, {json.dumps(str(bundle))}, {{ CORE_MODEL_CACHE_DIR = {json.dumps(str(model_dir))} }}, {json.dumps(sys.executable)}, {json.dumps(str(INTERNAL))})
        assert(launches == 1, "expected one lookup, got " .. tostring(launches))
        print("DIAG=" .. table.concat(diagnostics, "\\n"))
        """
        proc = _run_full_support_bundle_lua(tmp_path, tail, env_overrides={"TMPDIR": str(scratch)})
        assert proc.returncode == 0, proc.stderr + proc.stdout
        assert "SWAPPED=" not in proc.stdout and "REMOVE=" not in proc.stdout, proc.stdout
        assert list(scratch.iterdir()) == []
        assert external_target.read_text(encoding="utf-8") == "EXTERNAL_TARGET\n"
        inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
        assert "ownership source: model_registry (" in inv, inv
        assert "ownership helper cleanup:" not in (inv + proc.stdout).lower(), inv


def test_r4b_windows_unexpected_file_is_preserved_without_recursive_rd(tmp_path):
    """Kimi R3 probe WINDOWS_OTHER_DELETED=True.
    An unrelated file that appears in the temp folder while the lookup runs must survive. Since
    MS6-R5 the Windows route issues no `rd` at all, recursive or not, and removes no file."""
    scratch = tmp_path / "scratch_win_other"
    scratch.mkdir()
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    bundle = tmp_path / "bundle_win_other"
    bundle.mkdir()
    other = scratch / "unrelated.txt"

    tail = f"""
    OS = "Windows"
    os.remove = function(p) print("REMOVE=" .. tostring(p)); return nil, "Permission denied" end
    execCommand = function(cmd, args, timeout)
        print("EXEC=" .. cmd .. " " .. tostring(args[1]))
        if cmd == {json.dumps(sys.executable)} then
            local f = io.open({json.dumps(str(other))}, "wb")
            f:write("DO_NOT_DELETE_WINDOWS\\n")
            f:close()
            return 0, "source=model_registry count=1 length=26 names=687464656d7563732e79616d6c end\\r\\n"
        end
        if cmd == "cmd" then os.execute("rm -rf " .. string.format("%q", args[3])) end
        return 0, ""
    end
    getModelDirEntryStat = function(p) return {{ ok = true, kind = "dir", size = nil, epoch = 1 }} end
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
    actions = [line for line in proc.stdout.splitlines() if line.startswith(("EXEC=", "REMOVE="))]
    assert actions == [f"EXEC={sys.executable} -c"], actions
    assert other.read_text(encoding="utf-8") == "DO_NOT_DELETE_WINDOWS\n"
    assert list(scratch.iterdir()) == [other]
    inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
    assert "ownership source: model_registry (1 declared asset names)" in inv, inv
    assert "ownership helper cleanup:" not in (inv + proc.stdout).lower(), "residue reported that is not ours"


def test_r4b_preexisting_symlink_at_helper_path_preserved_with_early_return_disclosure(tmp_path):
    """A symlink planted at the helper path the moment its folder exists, live or dangling, used to
    abort the lookup. The hook stays armed; since MS6-R5 no folder is created for it to fire on, so
    links at the former location are ignored, kept as they are, and the lookup succeeds."""
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    ext = tmp_path / "external_sentinel.txt"
    ext.write_text("EXTERNAL_TARGET\n", encoding="utf-8")
    missing_target = tmp_path / "must_never_be_created.txt"

    for label, target in (("live", ext), ("dangling", missing_target)):
        scratch = tmp_path / f"scratch_{label}"
        existing = scratch / "_stemwerk_model_ownership" / "model_ownership_probe.py"
        existing.parent.mkdir(parents=True)
        existing.symlink_to(target)
        bundle = tmp_path / f"bundle_{label}"
        bundle.mkdir()
        tail = f"""
        local orig_exec = execCommand
        execCommand = function(cmd, args, timeout)
            local rc, out = orig_exec(cmd, args, timeout)
            if cmd == "mkdir" and rc == 0 then
                print("SYM_PATH=" .. args[1])
                os.execute("ln -s " .. string.format("%q", {json.dumps(str(target))}) .. " " .. string.format("%q", args[1] .. "/model_ownership_probe.py"))
            end
            return rc, out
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
        assert "SYM_PATH=" not in proc.stdout, proc.stdout
        assert existing.is_symlink() and os.readlink(existing) == str(target)
        assert [p.name for p in scratch.iterdir()] == [existing.parent.name]
        assert ext.read_text(encoding="utf-8") == "EXTERNAL_TARGET\n"
        assert not missing_target.exists(), "dangling symlink target was created!"
        inv = (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8")
        assert "ownership source: model_registry (" in inv, inv
        assert "ownership helper cleanup:" not in (inv + proc.stdout).lower(), inv
