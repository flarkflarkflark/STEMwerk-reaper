"""Slice 4 regression contracts: De-Reverb REAPER (Lua) integration.

Static source assertions plus a pure-Lua driver run under lua/luajit. No
REAPER is available here, so the live-REAPER import path is exercised only
through the pure helpers and static wiring checks; the manual REAPER smoke
tests remain deferred (documented in report 12).
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER_DIR = ROOT / "scripts" / "reaper"
MAIN_LUA = REAPER_DIR / "STEMwerk.lua"
ACTION_LUA = REAPER_DIR / "STEMwerk_De-Reverb.lua"
WORKFLOW_MODULE = REAPER_DIR / "_internal" / "STEMwerk_Dereverb_Workflow.lua"
IMPORT_MODULE = REAPER_DIR / "_internal" / "STEMwerk_Dereverb_Import.lua"
WORKFLOW_LUA = REAPER_DIR / "_internal" / "STEMwerk_Workflow.lua"
LUA_TEST = ROOT / "tests" / "lua" / "test_dereverb_flow.lua"
LUA_CHAIN_TEST = ROOT / "tests" / "lua" / "test_dereverb_import_chain.lua"
LUA_PROD_CHAIN_TEST = ROOT / "tests" / "lua" / "test_dereverb_production_chain.lua"

LUA_CANDIDATES = [
    shutil.which("lua"),
    shutil.which("lua5.4"),
    shutil.which("luajit"),
    r"C:\Users\Administrator\AppData\Local\Programs\Lua\bin\lua.exe",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _lua_interpreter():
    for candidate in LUA_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    return None


# ---------------------------------------------------------------------------
# New files exist with expected shape
# ---------------------------------------------------------------------------

def test_action_script_exists_and_sets_dereverb_preset():
    assert ACTION_LUA.exists(), "STEMwerk_De-Reverb.lua missing"
    src = _read(ACTION_LUA)
    assert '"quick_preset", "dereverb"' in src
    assert '"active_workflow_mode", "dereverb"' in src
    assert '"active_workflow_source", "normal"' in src


def test_workflow_module_exists_with_pure_helpers():
    assert WORKFLOW_MODULE.exists()
    src = _read(WORKFLOW_MODULE)
    assert "M.WORKFLOW_DEREVERB = \"dereverb\"" in src
    assert "function M.buildDereverbRunOptions" in src
    assert "function M.isDereverbMode" in src
    assert "function M.dereverbAssets" in src
    assert "Reverb_HQ_By_FoxJoy.onnx" in src
    assert "66780123" in src


def test_import_module_exists_with_pure_helpers():
    assert IMPORT_MODULE.exists()
    src = _read(IMPORT_MODULE)
    assert "function M.expectedTracksForItems" in src
    assert "function M.validateImportResult" in src
    assert "function M.gateDereverbImport" in src
    assert "M.EXPECTED_OUTPUTS_PER_ITEM = 2" in src


# ---------------------------------------------------------------------------
# STEMwerk.lua wiring
# ---------------------------------------------------------------------------

def test_main_lua_loads_and_wires_dereverb():
    src = _read(MAIN_LUA)
    for needle in (
        "DEREVERB_WORKFLOW",
        "DEREVERB_IMPORT",
        "DEREVERB_STEMS",
        "buildDereverbRunOptions",
        "selectDereverbWorkflow",
        "workflowMode == \"dereverb\"",
        "isDereverbWorkflow",
        "isDereverbJob",
    ):
        assert needle in src, f"STEMwerk.lua missing {needle!r}"


def test_cli_workflow_mode_arg_contract():
    # The worker builds --workflow-mode from runOptions.workflowMode; the
    # dereverb runOptions supplies "dereverb", so the worker will be invoked
    # with --workflow-mode dereverb.
    wf = _read(WORKFLOW_LUA)
    assert "--workflow-mode" in wf
    mod = _read(WORKFLOW_MODULE)
    assert 'workflowMode = M.WORKFLOW_DEREVERB' in mod
    assert 'M.WORKFLOW_DEREVERB = "dereverb"' in mod


# ---------------------------------------------------------------------------
# Pure-Lua driver (hermetic; no REAPER)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(_lua_interpreter() is None, reason="no lua/luajit interpreter")
def test_dereverb_flow_lua_driver():
    proc = subprocess.run(
        [_lua_interpreter(), str(LUA_TEST)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"lua driver failed:\n{proc.stdout}\n{proc.stderr}"
    assert "ALL DEREREVERB LUA TESTS PASSED" in proc.stdout


def test_import_module_has_gate_and_transactional_import():
    src = _read(IMPORT_MODULE)
    for needle in (
        "function M.gateDereverbImport",
        "function M.assertNewTracksOnly",
        "function M.importDereverbStems",
        "--dereverb-preimport",
        "dereverb_gate_validator_failed",
        "dereverb_gate_validator_response",
        "Undo_BeginBlock",
        "Undo_EndBlock",
    ):
        assert needle in src, f"import module missing {needle!r}"


def test_main_lua_resolves_dereverb_stem_set():
    src = _read(MAIN_LUA)
    assert "function stemPathMapLooksLikeDereverb" in src
    assert "stemPathMapLooksLikeDereverb(stemPaths)" in src
    assert "return DEREVERB_STEMS, true" in src
    assert "DEREVERB_IMPORT.assertNewTracksOnly" in src
    assert "dereverb_new_tracks_only" in src


def test_workflow_gate_invoked_before_import():
    wf = _read(WORKFLOW_LUA)
    assert "gateDereverbImport" in wf
    assert "dereverb_module_unavailable" in wf


@pytest.mark.skipif(_lua_interpreter() is None, reason="no lua/luajit interpreter")
def test_dereverb_import_chain_lua_driver():
    proc = subprocess.run(
        [_lua_interpreter(), str(LUA_CHAIN_TEST)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"chain driver failed:\n{proc.stdout}\n{proc.stderr}"
    assert "DEREREVERB CHAIN:" in proc.stdout
    assert "0 failed" in proc.stdout


# ---------------------------------------------------------------------------
# v3 production-path repair
# ---------------------------------------------------------------------------

@pytest.mark.skipif(_lua_interpreter() is None, reason="no lua/luajit interpreter")
def test_dereverb_production_chain_lua_driver():
    # Loads the REAL STEMwerk.lua under a faithful mock reaper and drives the
    # REAL processStemsResult completion handler, with call counters proving
    # the dedicated importer runs and the generic importer does not.
    proc = subprocess.run(
        [_lua_interpreter(), str(LUA_PROD_CHAIN_TEST)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"production chain driver failed:\n{proc.stdout}\n{proc.stderr}"
    assert "DEREREVERB PRODUCTION CHAIN:" in proc.stdout
    assert "0 failed" in proc.stdout


def test_process_stems_result_dereverb_branch_is_complete_handler():
    # Fix 1: the dereverb branch of processStemsResult must call the dedicated
    # importer and RETURN, never falling through to the generic finalize body.
    src = _read(MAIN_LUA)
    dereverb_branch = src[src.index('if tostring(progressState.workflowMode or "") == "dereverb" then'):]
    # Cut at the closing of processStemsResult's generic body start.
    dereverb_branch = dereverb_branch[:dereverb_branch.index("timing:finalize_start single")]
    assert "DEREVERB_IMPORT.importDereverbStems(reaper, stems, itemPos, itemLen)" in dereverb_branch
    assert "return true, count" in dereverb_branch
    # Generic finalize is AFTER the dereverb return.
    body = _read(MAIN_LUA)
    branch_end = body.index("return true, count") + len("return true, count")
    assert "HELPERS.finalizeStemFiles" in body[branch_end:], "generic finalize must come AFTER the dereverb return"


def test_import_module_inserttrack_then_gettrack():
    # Fix 4: REAPER InsertTrackAtIndex returns no pointer; the importer must
    # retrieve the inserted track via GetTrack.
    src = _read(IMPORT_MODULE)
    assert "reaper.InsertTrackAtIndex(index, false)" in src
    assert "reaper.GetTrack(0, index)" in src
    assert "reaper.AddTakeToMediaItem(item)" in src
    assert "reaper.GetMediaItemTake_Source(take)" in src
    assert src.index("InsertTrackAtIndex(index, false)") < src.index("GetTrack(0, index)")


def test_v4_finish_callback_uses_only_gate_map():
    src = _read(WORKFLOW_LUA)
    assert "gateOk, gateReason, gateStems = DEREVERB_IMPORT.gateDereverbImport" in src
    assert "stems = gateStems" in src
    assert src.index("stems = gateStems") < src.index("importStemsRespectingOriginProject(stems)", src.index("stems = gateStems"))


def test_v4_i18n_copies_match():
    assert (ROOT / "i18n/languages.lua").read_bytes() == (REAPER_DIR / "i18n/languages.lua").read_bytes()


def test_i18n_dereverb_keys_exactly_once_per_table():
    # Fix 3: each dereverb key must appear exactly once in en, nl and de.
    src = _read(ROOT / "scripts" / "reaper" / "i18n" / "languages.lua")
    for key in (
        "dereverb_new_tracks_only",
        "workflow_dereverb_short_label",
        "workflow_dereverb_label",
        "tooltip_preset_dereverb",
        "dereverb_stems_label",
        "tooltip_stem_dry",
        "tooltip_stem_reverb",
    ):
        assert src.count(key) == 3, f"{key!r} appears {src.count(key)} times, expected 3"


def test_multi_item_rejection_present():
    # Fix 2: single-item-only guard refuses multi-item before processing.
    src = _read(MAIN_LUA)
    assert "dereverb_multi_item_unsupported" in src
    assert "CountSelectedMediaItems" in src


# ---------------------------------------------------------------------------
# Release gate: the two new Lua modules are dofile'd from STEMwerk.lua and are
# NOT yet registered in index.xml / production_payload_contract.txt (those
# files are intentionally untouched per the Slice 4 constraints; their
# registration is a deferred release-prep item). The gate must therefore flag
# EXACTLY those two deferred files and nothing else -- no other regression.
# ---------------------------------------------------------------------------

def test_release_gate_flags_only_deferred_reapack_registration():
    gate = ROOT / "tools" / "release_gate.py"
    assert gate.exists(), "release_gate.py missing"
    proc = subprocess.run(
        [sys.executable, "-B", str(gate), "--check"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
    )
    out = proc.stdout
    # The only failing section is C (runtime dependency completeness).
    assert "[FAIL] C. Runtime dependency completeness" in out
    # The missing payload deps are exactly the two deferred Dereverb modules.
    assert "scripts/reaper/_internal/STEMwerk_Dereverb_Import.lua" in out
    assert "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua" in out
    # No OTHER section may fail.
    fail_sections = [line for line in out.splitlines() if line.startswith("[FAIL]")]
    assert fail_sections == ["[FAIL] C. Runtime dependency completeness"], f"unexpected failing sections: {fail_sections}"
    # The immutable-ref and payload-completeness gates still pass.
    assert "[PASS] G. Immutable payload ref gate" in out
    assert "[PASS] B. ReaPack payload completeness" in out


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
