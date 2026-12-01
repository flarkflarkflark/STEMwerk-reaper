"""Unit & regression checks for Stage H2b-R1 remediation findings (F-01..F-11)."""
from __future__ import annotations

import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STEMWERK_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
SOURCE_STATE_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Source_State.lua"
DEREVERB_IMPORT_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Import.lua"


def test_lua_source_state_h2b_r1_suite() -> None:
    proc = subprocess.run(
        ["lua", str(ROOT / "tests/lua/test_source_state_h2b_r1.lua")],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    assert "0 failed" in proc.stdout


def test_stemwerk_top_level_local_limit_safe() -> None:
    lines = STEMWERK_LUA.read_text(encoding="utf-8").splitlines()
    top_locals = sum(1 for line in lines if line.startswith("local "))
    assert top_locals <= 200, f"STEMwerk.lua top-level locals={top_locals} exceeds Lua 200-local limit"


def test_build_result_message_lines_shows_fidelity_on_multi_modes() -> None:
    src = STEMWERK_LUA.read_text(encoding="utf-8")
    start = src.index("function buildResultMessageLines()")
    end = src.index("\nend\n", start)
    body = src[start:end]
    assert body.count("for _, note in ipairs(data.fidelityNotes or {}) do") >= 4, (
        "fidelityNotes must render across single, multi_new_tracks (incl. partial), and multi_in_place"
    )


def test_folder_boundary_delete_guard_present_in_both_importers() -> None:
    src = STEMWERK_LUA.read_text(encoding="utf-8")
    assert src.count("SOURCE_STATE.isFolderBoundaryTrack(reaper, track)") >= 2
    assert 'folder_track_delete_blocked' in src


def test_dereverb_import_call_contract_and_fidelity_hook() -> None:
    src = STEMWERK_LUA.read_text(encoding="utf-8")
    assert "DEREVERB_IMPORT.setNextDereverbFidelity(" in src
    assert "DEREVERB_IMPORT.importDereverbStems(reaper, stems, itemPos, itemLen)" in src
    imp = DEREVERB_IMPORT_LUA.read_text(encoding="utf-8")
    assert "pendingDereverbFidelity" in imp


def test_i18n_copies_identical_and_h2b_r1_keys_present() -> None:
    root_lang = (ROOT / "i18n/languages.lua").read_bytes()
    pkg_lang = (ROOT / "scripts/reaper/i18n/languages.lua").read_bytes()
    assert root_lang == pkg_lang
    text = root_lang.decode("utf-8")
    for key in (
        "source_channel_mode_unsupported",
        "source_combined_multiple_items",
        "fidelity_track_receives",
        "fidelity_folder_track_delete_blocked",
        "tooltip_plus_create_folder_unsupported",
    ):
        assert text.count(f"{key} = ") == 3, f"expected EN/NL/DE definitions for {key}"
