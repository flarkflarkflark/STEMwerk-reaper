"""LI-03.4 MS6-R7 -- the model-ownership inventory (decision register OD-7) is switched off.

The maintainer deferred the feature to a mandatory work item before release, see
docs/planning/OD-7_MODEL_OWNERSHIP_INVENTORY.md. The support bundle states that the inventory is
unavailable and does nothing else for it. These tests prove three things:

  1. The section launches nothing, reads no model file and classifies nothing, in any environment.
  2. A complete bundle is still produced, and everything outside the section is unaffected.
  3. The 51 tests of the deferred feature are accounted for one by one in od7_deferred_tests.json.
     They are not counted as passed; what they protected beyond the feature is checked here.

Windows and macOS are simulated on this host.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts" / "reaper"
SUPPORT_BUNDLE = REAPER / "STEMwerk_Save_Support_Bundle.lua"
LEDGER = Path(__file__).with_name("od7_deferred_tests.json")
WORK_ITEM = ROOT / "docs" / "planning" / "OD-7_MODEL_OWNERSHIP_INVENTORY.md"
ENTRYPOINT = "runWithBusyWindow(...)\n"
UNAVAILABLE = "Model-ownership inventory: temporarily unavailable (deferred)"

LUAS = [pytest.param(path, id=name) for name in ("lua5.4", "luajit") if (path := shutil.which(name))]
if not LUAS:
    LUAS = [pytest.param(None, id="no-lua", marks=pytest.mark.skip(reason="Lua interpreter unavailable"))]
both_runtimes = pytest.mark.parametrize("lua", LUAS)


def _lua(value) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _run(lua, script: Path, env=None, timeout=60) -> str:
    proc = subprocess.run([lua, str(script)], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **(env or {})}, cwd=script.parent)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    return proc.stdout


# --- 1. the section does nothing but report --------------------------------------------------------


# Every way out of the Lua chunk is recorded, and none of them works except writing files.
TRAPS = r'''
local calls = {}
local function trap(owner, name)
    owner[name] = function(...)
        local args = { ... }
        for i = 1, select("#", ...) do args[i] = tostring(args[i]) end
        calls[#calls + 1] = name .. " " .. table.concat(args, " ")
        return nil, "trapped"
    end
end
local realOpen = io.open
for _, name in ipairs({ "popen", "lines", "tmpfile" }) do trap(io, name) end
for _, name in ipairs({ "execute", "remove", "rename", "tmpname", "getenv" }) do trap(os, name) end
for _, name in ipairs({ "ExecProcess", "EnumerateFiles", "EnumerateSubdirectories", "RecursiveCreateDirectory",
                        "GetExtState", "HasExtState", "CF_ShellExecute", "defer" }) do trap(reaper, name) end
io.open = function(path, mode)
    calls[#calls + 1] = "open " .. tostring(mode or "r") .. " " .. tostring(path)
    if tostring(mode or "r"):find("w", 1, true) then return realOpen(path, mode) end
    return nil, "trapped"
end
'''


def _section(lua, base: Path, os_name: str, arguments: str) -> tuple[str, list[str], str]:
    """Call the real section with every escape route trapped; return report, calls and diagnostics."""
    bundle = base / "bundle"
    bundle.mkdir(exist_ok=True)
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    assert source.endswith(ENTRYPOINT)
    script = base / "section.lua"
    script.write_text(
        "reaper = { GetOS = function() return " + _lua({"Windows": "Win64", "macOS": "macOS-arm64"}.get(os_name, "Other"))
        + " end, GetResourcePath = function() return " + _lua(base) + " end }\n"
        + source.removesuffix(ENTRYPOINT)
        + "\n;(function()\n" + TRAPS + 'PATH_SEP = "/"\nlocal diagnostics = {}\n'
        + f"local bundle = {_lua(bundle)}\nappendModelDirInventorySection(diagnostics, bundle{arguments})\n"
        + 'for _, call in ipairs(calls) do print("CALL=" .. call) end\n'
        + 'print("DIAG=" .. table.concat(diagnostics, "\\n"))\nend)()\n', encoding="utf-8")
    out = _run(lua, script)
    calls = [line[5:] for line in out.splitlines() if line.startswith("CALL=")]
    return (bundle / "model_dir_inventory.txt").read_text(encoding="utf-8"), calls, out.split("DIAG=", 1)[1]


def _assert_notice(text: str) -> None:
    assert "temporarily unavailable (deferred)" in text, text
    assert "No model file was inspected or classified." in text, text
    # No entry rows, no counts and no name of a file that could be read as a verdict.
    for claim in ("| report |", "unowned", "owned=", "entries=", "declared asset names", "[MODEL_DIR]", ".ckpt",
                  "missing", "invalid", "Traceback", "/", "\\"):
        assert claim not in text, f"{claim!r} in {text}"


@both_runtimes
@pytest.mark.parametrize("os_name", ["Linux", "macOS", "Windows"])
# The second form is the call the feature used to get; its arguments must not revive anything.
@pytest.mark.parametrize("arguments", ["", ", { CORE_MODEL_CACHE_DIR = bundle }, '/usr/bin/python3', bundle"],
                         ids=["current-call", "former-call"])
def test_r7_section_only_writes_its_notice(tmp_path, lua, os_name, arguments):
    report, calls, diagnostics = _section(lua, tmp_path, os_name, arguments)
    assert calls == [f"open wb {tmp_path}/bundle/model_dir_inventory.txt"], calls
    assert report.startswith(UNAVAILABLE + "\n"), report
    _assert_notice(report)
    _assert_notice(diagnostics)


def test_r7_no_dormant_code_of_the_inventory_remains():
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    for token in ("model_registry", "stemwerk_model_catalog", "collectModelOwnershipNames", "getModelDirEntryStat",
                  "STEMWERK_EXEC_RC", "dump_traceback_later", "ownership_probe", "unowned model-dir"):
        assert token not in source, token
    assert source.count("appendModelDirInventorySection(") == 2, "one definition and one call"
    section = source[source.index("local function appendModelDirInventorySection("):]
    section = section[:section.index("\nend\n")]
    # No condition of any kind, so no setting, environment variable or platform can switch it on.
    assert not re.search(r"\b(if|while|for|repeat|and|or)\b", re.sub(r'"[^"\n]*"', "", section)), section


# --- 2. a complete bundle ---------------------------------------------------------------------------


DRIVER = r'''
local function names(path, want)
    local out, pipe = {}, io.popen("find '" .. path:gsub("'", "'\\''") .. "' -mindepth 1 -maxdepth 1 "
        .. (want == "d" and "-type d" or "! -type d") .. " -printf '%f\\n' 2>/dev/null | LC_ALL=C sort", "r")
    for line in pipe:lines() do out[#out + 1] = line end
    pipe:close()
    return out
end
reaper = {
    GetOS = function() return "Other" end,
    GetAppVersion = function() return "7.50/linux-x86_64" end,
    GetResourcePath = function() return RESOURCE end,
    GetExtState = function(_, key) return key == "pythonPath" and PYTHON or "" end,
    HasExtState = function(_, key) return key == "pythonPath" end,
    EnumerateFiles = function(path, idx) return names(path, "f")[idx + 1] end,
    EnumerateSubdirectories = function(path, idx) return names(path, "d")[idx + 1] end,
    ShowMessageBox = function(text) io.write("RESULT=" .. text .. "\n"); return 7 end,
}
assert(loadfile(SCRIPT))()
'''


def _install(base: Path) -> dict:
    """A private installation with a model folder that holds everything the inventory tripped over."""
    home, data = base / "home", base / "data"
    scripts = base / "resource" / "Scripts" / "STEMwerk-reaper"
    for folder in (home, base / "cache", base / "temp", data / "STEMwerk" / "state", scripts.parent):
        folder.mkdir(parents=True)
    shutil.copytree(REAPER, scripts, ignore=shutil.ignore_patterns("vendor", "__pycache__"))
    models = data / "STEMwerk" / "models"
    (models / "subfolder").mkdir(parents=True)
    (models / "htdemucs.yaml").write_text("DECLARED MODEL", encoding="utf-8")
    (models / "stray model.bin").write_text("STRAY MODEL", encoding="utf-8")
    (models / "end=model_registry").write_text("COLLIDING NAME", encoding="utf-8")
    os.mkfifo(models / "stray.fifo")
    (models / "dangling").symlink_to(base / "nowhere")
    legacy = base / "temp" / "_stemwerk_model_ownership"
    legacy.mkdir()
    os.mkfifo(legacy / "model_ownership_probe.py")
    # Anything that still asked Python for the registry would be logged, and would never return.
    python = base / "python"
    python.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{base}/python.log"\n'
        'case "$*" in *model_registry*|*stemwerk_model_catalog*) trap "" TERM; exec sleep 100;; esac\n'
        f'exec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o700)
    driver = base / "driver.lua"
    driver.write_text(f"RESOURCE, PYTHON, SCRIPT = {_lua(base / 'resource')}, {_lua(python)}, "
                      f"{_lua(scripts / SUPPORT_BUNDLE.name)}\n" + DRIVER, encoding="utf-8")
    env = {"HOME": str(home), "XDG_DATA_HOME": str(data), "XDG_CACHE_HOME": str(base / "cache"),
           "TMPDIR": str(base / "temp"), "TEMP": str(base / "temp"), "TMP": str(base / "temp")}
    return {"driver": driver, "env": env, "models": models, "temp": base / "temp", "base": base}


def _tree(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.lstat().st_mode, p.lstat().st_ino, p.lstat().st_mtime_ns) for p in root.rglob("*")}


@both_runtimes
def test_r7_complete_bundle_is_produced_without_touching_the_models(tmp_path, lua):
    setup = _install(tmp_path)
    models, legacy = setup["models"], setup["temp"] / "_stemwerk_model_ownership"
    before = _tree(models), _tree(legacy)
    started = time.monotonic()
    out = _run(lua, setup["driver"], setup["env"])
    assert time.monotonic() - started < 30, "the export was held up"
    assert "RESULT=STEMwerk support bundle" in out and "created" in out, out
    assert (_tree(models), _tree(legacy)) == before
    launches = (tmp_path / "python.log").read_text(encoding="utf-8")
    assert "model_registry" not in launches and "stemwerk_model_catalog" not in launches, launches

    bundles = [p for p in (tmp_path / "resource" / "STEMwerk-support-bundles").iterdir() if p.is_dir()]
    assert len(bundles) == 1, bundles
    files = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in bundles[0].rglob("*") if p.is_file()}
    for name in ("diagnostics.txt", "README.txt", "python_diagnostics.txt", "platform_details.txt", "temp_inventory.txt",
                 "processing_summary.txt", "drumsep_runtime_status.txt", "support_bundle_timings.txt"):
        assert files.get(name, "").strip(), f"{name} is missing or empty: {sorted(files)}"
    assert "Collected Files" in files["diagnostics.txt"] and "Intentional Exclusions" in files["diagnostics.txt"]
    _assert_notice(files["model_dir_inventory.txt"])
    assert "Model Ownership Inventory\n" in files["diagnostics.txt"]
    assert "temporarily unavailable (deferred)" in files["diagnostics.txt"]
    assert "model-ownership inventory is temporarily unavailable" in files["README.txt"]
    for name, text in files.items():
        for leaked in ("stray model.bin", "end=model_registry", "stray.fifo", "STRAY MODEL", "DECLARED MODEL", "unowned"):
            assert leaked not in text, f"{leaked!r} in {name}"


# --- 3. the deferred tests, and what they protected beyond the feature ------------------------------


def _test_functions(path: Path) -> set[str]:
    return {node.name for node in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")}


def test_r7_every_deferred_test_is_listed_once_exists_and_has_its_own_reason():
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    entries = ledger["tests"]
    assert ledger["work_item"] == str(WORK_ITEM.relative_to(ROOT)) and WORK_ITEM.is_file()
    assert len(entries) == 51
    here = _test_functions(Path(__file__))
    for key, entry in entries.items():
        name, function = key.split("::")
        assert name.startswith("test_li03_4_ms"), f"not an LI-03.4 test: {key}"
        assert function in _test_functions(Path(__file__).with_name(name)), f"no such test: {key}"
        assert len(entry["reason"]) > 40, key
        assert set(entry.get("still_checked_by", [])) <= here, key
    reasons = [entry["reason"] for entry in entries.values()]
    assert len(set(reasons)) == len(reasons), "each deferral needs its own justification"


def test_r7_support_bundle_invariants_that_shared_a_test_with_the_inventory():
    """From test_existing_invariants_are_not_broken, test_category_is_written_by_the_bundle_assembly
    and test_r3b_ownership_helper_avoids_check_then_wb_and_keeps_local_headroom."""
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    skipped = source[source.index("local SUPPORT_SKIP_DIR_NAMES = {"):]
    assert '["models"] = true' in skipped[:skipped.index("\n}")], "the model folder must never be exported"
    assert not list((REAPER / "_internal").glob("*model_ownership*"))
    for manifest in ("installer/macos/payload-manifest.txt", "installer/windows/STEMwerk_Windows_Payload.iss", "index.xml"):
        assert "model_ownership" not in (ROOT / manifest).read_text(encoding="utf-8"), manifest
    top_level = [line.split("=")[0] for line in source.splitlines() if line.startswith("local ")]
    slots = sum(1 if line.startswith("local function ") else len([n for n in line[6:].split(",") if n.strip()]) for line in top_level)
    assert slots <= 195, f"{slots} top-level locals; Lua allows 200"
    assembly = source[source.index("local function performBundleCollection()"):]
    assembly = assembly[:assembly.index("\nend\n")]
    assert "venvPython" not in assembly and "provision" not in assembly.lower()
    assert assembly.index("appendModelDirInventorySection(") < assembly.index('writeFile(joinPath(bundleDir, "diagnostics.txt")')
    readme = source[source.index("    local readme = {"):]
    assert "- model files and other large runtime payloads" in readme[:readme.index("\n    }")]


@both_runtimes
@pytest.mark.parametrize("os_name, env, folder", [
    ("Linux", {"HOME": "/home/example", "XDG_DATA_HOME": ""}, "/home/example/.local/share/STEMwerk/models"),
    ("macOS", {"HOME": "/Users/example"}, "/Users/example/Library/Application Support/STEMwerk/models"),
    ("Windows", {"USERPROFILE": "C:\\Users\\example", "LOCALAPPDATA": "", "HOME": ""}, "C:\\Users\\example\\AppData\\Local\\STEMwerk\\models"),
])
def test_r7_model_folder_resolution_and_home_redaction_still_hold(tmp_path, lua, os_name, env, folder):
    """From test_model_dir_resolution_is_shared_and_keeps_od13_home_redaction and
    test_generated_category_keeps_the_od13_home_root_redacted. The runtime diagnostics still use both."""
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    script = tmp_path / "resolve.lua"
    script.write_text(
        "reaper = { GetOS = function() return " + _lua({"Windows": "Win64", "macOS": "macOS-arm64"}.get(os_name, "Other"))
        + " end, GetResourcePath = function() return " + _lua(tmp_path) + " end }\n" + source.removesuffix(ENTRYPOINT)
        + '\nprint("DIR=" .. resolveModelDir({}))\nprint("SET=" .. resolveModelDir({ CORE_MODEL_CACHE_DIR = " /set/by/state " }))\n'
        + 'print("SAFE=" .. sanitizePathValue(resolveModelDir({})))\n', encoding="utf-8")
    out = _run(lua, script, env).splitlines()
    assert f"DIR={folder}" in out and "SET=/set/by/state" in out, out
    safe = next(line for line in out if line.startswith("SAFE="))
    assert safe.startswith("SAFE=[HOME_DIR]") and "example" not in safe, safe
    block = source[source.index("local function buildDrumsepRuntimeDiagnostics("):]
    assert "resolveModelDir(readyState)" in block[:block.index("\nend\n")]
