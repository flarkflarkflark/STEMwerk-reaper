"""Regression tests for platform-independent Component Setup primary action UX."""
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Components.lua"
LANGUAGES_LUA = ROOT / "scripts/reaper/i18n/languages.lua"


def test_lua_syntax_if_luac_available():
    luac = shutil.which("luac")
    if not luac:
        return
    for path in (COMPONENTS_LUA, LANGUAGES_LUA):
        res = subprocess.run([luac, "-p", str(path)], capture_output=True, text=True)
        assert res.returncode == 0, f"{path}: {res.stderr}"


def test_primary_action_i18n_keys_present_in_en_nl_de():
    text = LANGUAGES_LUA.read_text(encoding="utf-8")
    for key in (
        "components_apply_changes",
        "components_repair_action",
        "components_confirm_consequence_selection",
        "components_confirm_consequence_verify",
        "components_runtime_mps",
        "components_tooltip_runtime_mps",
    ):
        matches = re.findall(rf"\b{key}\s*=\s*\"([^\"]+)\"", text)
        assert len(matches) == 3, f"expected 3 translations (EN/NL/DE) for {key}, found {len(matches)}"
        assert all(m.strip() for m in matches)


def test_close_primary_hides_apply_and_avoids_duplicate_close():
    src = COMPONENTS_LUA.read_text(encoding="utf-8")
    assert "local function computePrimaryAction()" in src
    assert "local allReady = planCurrent and (not job) and (not pending.hasAnyPending)" in src
    assert "if not isClosePrimary then\n                drawPillControl(\"close\"" in src
    assert "if isClosePrimary then\n                drawPillControl(\"close\", tr(\"close\"), pad + contentW - rightW" in src
    assert "\"primary\", focus == primaryBtnIdx, close, nil, tr(\"close\"), false)" in src
    assert "if not confirmState and not lastClosePrimary then\n                    focus = primaryBtnIdx" in src


def test_empty_plan_does_not_hide_unsaved_selection_or_backend_changes():
    src = COMPONENTS_LUA.read_text(encoding="utf-8")
    assert "local function hasUnsavedChanges()" in src
    assert "sortedKey(currentSelected) ~= sortedKey(view.state.selected)" in src
    assert "if backendMode ~= savedMode then" in src
    assert "if effectiveBackend() ~= savedBackend then" in src
    assert "if drumRuntime ~= savedDrum then" in src
    assert "selectionOnly = unsaved and not hasPlanOps" in src
    assert "hasAnyPending = hasPlanOps or unsaved" in src


def test_contextual_primary_labels_and_honest_confirmation_copy():
    src = COMPONENTS_LUA.read_text(encoding="utf-8")
    for key in (
        "components_verify_only",
        "components_install_action",
        "components_repair_action",
        "components_apply",
        "components_apply_changes",
        "components_confirm_consequence_selection",
        "components_confirm_consequence_verify",
    ):
        assert key in src, f"missing {key} in STEMwerk_Setup_Components.lua"
    # Utility buttons preserved.
    assert 'drawPillControl("source", tr("components_source")' in src
    assert 'drawPillControl("refresh", refreshLabel' in src
    assert 'drawPillControl("support_bundle", tr("save_support_bundle")' in src
