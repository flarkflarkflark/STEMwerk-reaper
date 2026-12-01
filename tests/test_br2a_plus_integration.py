"""Hermetic launcher, localization and preferences checks for Plus workflows."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from tests.test_s1b1_main_workflow_shell_safety import fixture, harness, lua_string, section
from tests.test_vocal_dereverb_backend import worker as combined_worker


ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
INTERNAL = REAPER / "_internal"
LUA = shutil.which("lua")
PWSH = shutil.which("pwsh") or shutil.which("powershell")


def run_lua(program, *args):
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    result = subprocess.run(
        [LUA, "-", *(str(arg) for arg in args)], input=program, cwd=ROOT,
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.skipif(not PWSH, reason="PowerShell unavailable")
@pytest.mark.parametrize("identity", ["", "cpu", "0123456789abcdef" * 4, """Adapter 'A' "B" $100 `literal` \\"""])
def test_windows_workflow_launcher_forwards_full_adapter_identity(tmp_path, monkeypatch, identity):
    source, output, worker, python, ffmpeg, _ = fixture(tmp_path, "Windows Plus")
    record = tmp_path / "argv.jsonl"
    monkeypatch.setenv("S1B1_RECORD", str(record))
    monkeypatch.setenv("S1B1_MODE", "worker")
    extra = f"""
reaper = {{ExecProcess = function(command, timeout)
    assert(timeout == -1 and command:find("wscript.exe", 1, true))
    return ""
end}}
function getTrustedWindowsRuntimeState() return true end
function applyTrustedWindowsRuntimeState() end
WORKFLOW.configure({{writeWindowsProcessLauncher = SYS.writeWindowsProcessLauncher}})
local original = WORKFLOW.startSeparationProcess
WORKFLOW.startSeparationProcess = function(i, o, model)
    local identity = {lua_string(identity)}
    local mode = identity == "" and "stems" or "vocal_dereverb"
    return original(i, o, model, {{workflowMode=mode, workflowSource="normal",
        device="cpu", deviceIdentity=identity ~= "" and identity or nil}})
end
"""
    assert "RESULT true" in run_lua(harness(source, output, worker, python, ffmpeg, "single-bg", "Windows", extra))
    result = subprocess.run(
        [PWSH, "-NoProfile", "-File", str(output / "run_hidden.ps1")],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr + (output / "separation_log.txt").read_text()
    argv = [str(source), str(output), "--model", "htdemucs", "--device", "cpu"]
    argv += ["--workflow-mode", "vocal_dereverb" if identity else "stems", "--workflow-source", "normal"]
    if identity:
        argv += ["--expected-workflow-adapter", identity]
    assert json.loads(record.read_text())["argv"] == argv
    assert (output / "done.txt").read_text().strip() == "DONE"


@pytest.mark.parametrize("mode", ["vocals_hq", "vocal_dereverb"])
def test_footer_translates_the_same_plus_stem_set_after_language_switches(mode):
    source = (REAPER / "STEMwerk.lua").read_text()
    footer = section(source, "\nbuildFooterLines = function()", "\nfunction renderHelpTabs(ctx)")
    run_lua(r'''
local languages = dofile(arg[1])
local workflow = dofile(arg[2])
local i18n = dofile(arg[3])
local mode = arg[4]
MAIN_CONTEXT = dofile(arg[5])  -- Stage J1: the footer describes effective workflow options
assert(i18n.setLanguage("nl"))
T = i18n.T
function getProcessingSoloActive() return false end
SETTINGS = {workflowMode=mode, createNewTracks=true}
DKS_WORKFLOW = {WORKFLOW_DRUMKIT="drumkit"}
STEMS = workflow.plusStemSet(mode, T)
reaper = {
    CountSelectedTracks=function() return 0 end,
    CountSelectedMediaItems=function() return 0 end,
    GetSet_LoopTimeRange=function() return 0, 0 end,
}
HELPERS = {getCachedTimeSelectionTargets=function() return nil end}
''' + footer + r'''
for _, lang in ipairs({"nl", "en", "de", "nl"}) do
    assert(i18n.setLanguage(lang))
    local line = buildFooterLines().locLine
    local expected = {}
    for _, stem in ipairs(workflow.plusSpec(mode).stems) do
        expected[#expected+1] = assert(languages[lang][stem.labelKey])
    end
    assert(line:find(table.concat(expected, ", "), 1, true), lang .. ": " .. line)
end
''', REAPER / "i18n/languages.lua", INTERNAL / "STEMwerk_Dereverb_Workflow.lua",
       INTERNAL / "STEMwerk_I18N.lua", mode, INTERNAL / "STEMwerk_Main_Context.lua")


def test_plus_stem_settings_do_not_read_or_write_legacy_selections():
    run_lua(r'''
local workflow = dofile(arg[1])
local settings = dofile(arg[2])
local values = {stem_Vocals="0", stem_Instrumental="1", stem_Drums="1"}
local stemReads, stemWrites = 0, 0
local api = {
    GetExtState=function(_, key)
        if key:find("^stem_") then stemReads = stemReads + 1 end
        return values[key] or ""
    end,
    SetExtState=function(_, key, value)
        if key:find("^stem_") then stemWrites = stemWrites + 1 end
        values[key] = value
    end,
}
local config = {model="htdemucs", device="cpu", language="en"}
settings.configure({reaper=api, EXT_SECTION="STEMwerk", SETTINGS=config,
    refreshModelAvailability=function() end, updateTheme=function() end,
    normalizeThemePreset=function() return "classic" end,
    setLanguage=function() return true end, getWindowState=function() end})
local names = {vocals="Vocals", plus_stem_instrumental="Instrumental"}
for _, mode in ipairs(workflow.plusModes) do
    local stems = workflow.plusStemSet(mode, function(key) return names[key] or key end)
    settings.configure({STEMS=stems})
    settings.load()
    assert(stems[1].selected, "Legacy preference changed the Plus selection")
    stems[2].selected = false
    settings.save()
end
assert(stemReads == 0 and stemWrites == 0)
assert(values.stem_Vocals == "0" and values.stem_Instrumental == "1" and values.stem_Drums == "1")
local ordinary = {{name="Vocals", selected=true}, {name="Drums", selected=false}}
settings.configure({STEMS=ordinary})
settings.load()
assert(not ordinary[1].selected and ordinary[2].selected)
ordinary[1].selected = true
settings.save()
assert(values.stem_Vocals == "1")
''', INTERNAL / "STEMwerk_Dereverb_Workflow.lua", INTERNAL / "STEMwerk_Settings.lua")


@pytest.mark.parametrize("mode,asset_index,error", [
    ("vocals_hq", 0, "local_roformer_asset_invalid"),
    ("vocal_dereverb", 0, "local_roformer_asset_invalid"),
    ("vocal_dereverb", 2, "dereverb_model_invalid"),
])
def test_worker_refuses_model_changes_after_successful_ui_readiness(
    combined_worker, monkeypatch, capsys, mode, asset_index, error,
):
    worker = combined_worker
    for variable in ("CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
        monkeypatch.setenv(variable, "")
    monkeypatch.setattr(worker.module, "_plus_package_version", lambda _: "0.23.0")
    ready = SimpleNamespace(plus_preflight=mode, device="cpu", skip_devices="", expected_workflow_adapter="cpu")
    with monkeypatch.context() as preflight:
        # The fixture supplies stand-in engine modules. Only report their availability here.
        preflight.setattr(importlib.util, "find_spec", lambda _: object())
        assert worker.module._run_plus_preflight(ready) == 0
    assert capsys.readouterr().out.strip() == "STEMWERK_PLUS_READY"

    asset = (*worker.hq_assets, worker.foxjoy_asset)[asset_index]
    asset.write_bytes(b"!" * asset.stat().st_size)
    assert worker.run("cpu", "--workflow-mode", mode, "--expected-workflow-adapter", "cpu") == 1
    captured = capsys.readouterr()
    assert f"STEMWERK_ERROR_CLASS={error}" in captured.err
    assert not any(line.startswith("{") for line in captured.out.splitlines())
    assert "stage1" not in worker.calls and "stage2" not in worker.calls
