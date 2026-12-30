"""F5: shipped toolbar actions select their own workflow.

At every launch STEMwerk.lua restores the persisted dialog workflow
(loadSettings + restoreDialogWorkflowSelection) before the toolbar quick
preset is applied. Before this fix a stem preset such as All Stems then ran in
a restored Plus workflow (e.g. Vocals HQ) and was refused. The real
checkQuickPreset and clearDialogWorkflowSelection functions are cut out of
STEMwerk.lua and run in Lua 5.4 against stubbed REAPER state, starting from a
restored Vocals HQ selection.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
MAIN = REAPER / "STEMwerk.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua")

# Shipped toolbar actions with a quick preset, and the workflow each must run.
TOOLBAR = {
    "STEMwerk_All_Stems.lua": ("all", "", ""),
    "STEMwerk_Karaoke.lua": ("karaoke", "", ""),
    "STEMwerk_Vocals_Only.lua": ("vocals", "", ""),
    "STEMwerk_Drums_Only.lua": ("drums", "", ""),
    "STEMwerk_Bass_Only.lua": ("bass", "", ""),
    "STEMwerk_Drum_Kit_Split.lua": ("dks_extract", "drumkit", "dks_extract"),
    "STEMwerk_Direct_Kit.lua": ("dks_direct", "drumkit", "dks_direct"),
    "STEMwerk_Vocals_HQ.lua": ("vocals_hq", "vocals_hq", "normal"),
    "STEMwerk_De-Reverb.lua": ("vocal_dereverb", "vocal_dereverb", "normal"),
}


def _function(text: str, header: str) -> str:
    start = text.index(header)
    end = text.index("\nend\n", start) + len("\nend\n")
    return text[start:end]


def test_every_shipped_quick_preset_action_is_covered():
    shipped = {}
    for script in sorted(REAPER.glob("STEMwerk_*.lua")):
        match = re.search(r'quick_preset", "([^"]+)"', script.read_text(encoding="utf-8"))
        if match:
            shipped[script.name] = match.group(1)
    assert shipped == {name: preset for name, (preset, _, _) in TOOLBAR.items()}


HARNESS = r"""
local ext, calls = {}, {}
reaper = {
  GetExtState = function(s, k) return ext[s .. "/" .. k] or "" end,
  SetExtState = function(s, k, v, persist) ext[s .. "/" .. k] = v end,
  DeleteExtState = function(s, k, persist) ext[s .. "/" .. k] = nil end,
}
EXT_SECTION = "STEMwerk"
DKS_WORKFLOW = dofile(ARGS.dks)
DEREVERB_WORKFLOW = dofile(ARGS.dereverb)
local PLUS = { { id = "vocals" }, { id = "instrumental" } }
local STANDARD = { {}, {}, {}, {} }
STEMS = PLUS
SETTINGS = { workflowMode = "vocals_hq", workflowSource = "normal" }
dialogWorkflowSource = "normal"
local function activateWorkflowStemSet(direct)
  calls[#calls + 1] = "stemset:" .. tostring(direct)
  STEMS = STANDARD
end
for _, n in ipairs({ "applyPresetKaraoke", "applyPresetVocalsOnly", "applyPresetDrumsOnly", "applyPresetAll" }) do
  _G[n] = function() calls[#calls + 1] = n .. ":" .. ((STEMS == STANDARD) and "standard" or "plus") end
end
DEVICE_RUNTIME = {
  keepChosenDevice = function(check) return check() end,
  applyLastKnownDevices = function() calls[#calls + 1] = "last_known"; RUNTIME_PLUS_DEVICES = ARGS.known and PLUS_LIST or nil end,
  refreshRuntimeDevices = function() calls[#calls + 1] = "asked"; RUNTIME_PLUS_DEVICES = PLUS_LIST end,
  startRuntimeDeviceProbeAsync = function() calls[#calls + 1] = "late" end,
}
PLUS_LIST = { vocals_hq = { { id = "cpu", identity = "cpu" } }, vocal_dereverb = { { id = "cpu", identity = "cpu" } } }
isWorkflowComponentAvailable = function() return true end
T = function(key) return key end
-- state restored at launch from a persisted Vocals HQ selection
ext["STEMwerk/active_workflow_mode"] = "vocals_hq"
ext["STEMwerk/active_workflow_source"] = "normal"
ext["STEMwerk/quick_run"] = "1"
ext["STEMwerk/quick_preset"] = ARGS.preset
""" + "\n"

FOOTER = r"""
local quick = checkQuickPreset()
local function q(v) return string.format("%q", tostring(v)) end
print("{" .. table.concat({
  '"quick":' .. tostring(quick),
  '"mode":' .. q(ext["STEMwerk/active_workflow_mode"] or ""),
  '"source":' .. q(ext["STEMwerk/active_workflow_source"] or ""),
  '"settings_mode":' .. q(SETTINGS.workflowMode),
  '"settings_source":' .. q(SETTINGS.workflowSource),
  '"standard_stems":' .. tostring(STEMS == STANDARD),
  '"calls":' .. q(table.concat(calls, ",")),
}, ",") .. "}")
"""


def _run_preset(tmp_path: Path, preset: str, known: bool = True) -> dict:
    text = MAIN.read_text(encoding="utf-8")
    chunk = "\n".join([
        "ARGS = " + "{ dks = %s, dereverb = %s, preset = %s, known = %s }" % (
            json.dumps(str(REAPER / "_internal/STEMwerk_DrumKit_Workflow.lua")),
            json.dumps(str(REAPER / "_internal/STEMwerk_Dereverb_Workflow.lua")),
            json.dumps(preset), str(known).lower()),
        HARNESS,
        _function(text, "local function clearDialogWorkflowSelection()"),
        _function(text, "function DEREVERB_WORKFLOW.selectPlusWorkflow(mode)"),
        _function(text, "function DEREVERB_WORKFLOW.getDeviceSelection(mode)"),
        _function(text, "function checkQuickPreset()"),
        FOOTER,
    ])
    script = tmp_path / f"quick-{preset}.lua"
    script.write_text(chunk, encoding="utf-8")
    proc = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(LUA is None, reason="needs a Lua interpreter")
@pytest.mark.parametrize("script", sorted(TOOLBAR))
def test_toolbar_action_runs_its_own_workflow_after_a_restored_plus_workflow(tmp_path, script):
    preset, mode, source = TOOLBAR[script]
    out = _run_preset(tmp_path, preset)
    assert out["quick"] is True
    assert (out["mode"], out["source"]) == (mode, source)
    assert (out["settings_mode"], out["settings_source"]) == (mode, source)
    assert out["standard_stems"] is (mode not in ("vocals_hq", "vocal_dereverb"))
    assert out["calls"].startswith("stemset:false")
    expected = {"all": "applyPresetAll", "karaoke": "applyPresetKaraoke",
                "vocals": "applyPresetVocalsOnly", "drums": "applyPresetDrumsOnly"}.get(preset)
    if expected:
        assert out["calls"].endswith(f"{expected}:standard")


@pytest.mark.skipif(LUA is None, reason="needs a Lua interpreter")
@pytest.mark.parametrize("known", [True, False])
def test_vocal_actions_have_a_device_list_before_the_run(tmp_path, known):
    """Without a dialog nothing had asked which devices exist, and the run was refused."""
    calls = _run_preset(tmp_path, "vocals_hq", known)["calls"].split(",")
    assert "last_known" in calls and "late" not in calls
    assert ("asked" in calls) is (not known)


def test_quick_preset_reset_precedes_every_preset_branch():
    body = _function(MAIN.read_text(encoding="utf-8"), "function checkQuickPreset()")
    reset = body.index("clearDialogWorkflowSelection()")
    assert reset < body.index('if preset == "karaoke"')
    # Workflow-specific presets select their workflow explicitly.
    assert body.count("selectQuickWorkflow(") == 4


def test_toolbar_action_scripts_keep_their_paths():
    # REAPER derives each action's command ID from the script path.
    for name in TOOLBAR:
        assert (REAPER / name).is_file()
    setup = (REAPER / "STEMwerk_Setup_Toolbar.lua").read_text(encoding="utf-8")
    for name in TOOLBAR:
        assert f'"{name}"' in setup
