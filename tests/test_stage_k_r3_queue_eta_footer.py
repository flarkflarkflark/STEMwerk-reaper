"""Stage K-R3.02: the multi-track footer shows Queue ETA once.

Presentation only. The normal footer keeps the single Queue ETA in the bottom-right
execution row next to the estimated speed, and the left footer time segment no
longer shows the duplicate. In terminal view the estimated-speed row is suppressed,
so the gated copy remains the footer's only ETA placement there for that mode.
Native and flarkVisual render through the one shared UI_DRAW footer path, so the
dedup applies to both. ETA calculation, reliability gates, localization keys and the
view-suppression gates are untouched.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")

MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
UI_DRAW = ROOT / "scripts/reaper/_internal/STEMwerk_UI_Draw.lua"
LANG_PKG = ROOT / "scripts/reaper/i18n/languages.lua"

ETA_APPEND = (
    'summaryLine2 = summaryLine2 .. string.format(" | %s %d:%02d", '
    'tostring(trSafeValue("progress_queue_eta", "Queue ETA:")), etaMins, etaSecs)'
)
GATED_COPY = "if terminalViewActive and eta and eta > 0 then"


def _multitrack_source() -> str:
    source = MAIN.read_text(encoding="utf-8")
    start = source.index("function drawMultiTrackProgressWindow()")
    finish = source.index("\nfunction multiTrackProgressLoop(", start)
    return source[start:finish]


def test_normal_view_keeps_the_single_eta_next_to_the_estimated_speed():
    fn = _multitrack_source()
    summary = fn[fn.index("local summaryLine1, summaryLine2"):fn.index('local etaText = ""')]

    # The bottom-right footer row stays the single ETA placement in the normal view.
    assert "if not terminalViewActive then" in fn
    assert 'if realtimeFactor > 0 then' in summary
    assert 'local speedFmt = trSafeProgress("mt_footer_est_speed_line", "Est. speed %.2fx realtime")' in summary
    assert ETA_APPEND in summary
    assert 'T("mt_speed_calc") or "Speed calculating.."' in summary

    # Two trSafeValue call sites exist for the key: the execution-row append above
    # and the terminal-view-only copy below; nothing else may add a third.
    assert fn.count('trSafeValue("progress_queue_eta"') == 2
    assert GATED_COPY in fn


def test_left_footer_time_segment_renders_eta_only_in_terminal_view():
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    fn = _multitrack_source()
    start = fn.index('local etaText = ""')
    finish = fn.index("\n    end", start) + len("\n    end")
    block = fn[start:finish]
    cases = [
        # Normal view: the duplicate is gone; the bottom-right row owns the ETA.
        ("false", 66, "Time: 1:02"),
        # Terminal view: the speed row is suppressed, so the single copy remains here.
        ("true", 66, "Time: 1:02 | Queue ETA: 1:06"),
        # Suppression gate preserved: an unreliable or zero ETA shows nothing even
        # in terminal view.
        ("true", 0, "Time: 1:02"),
    ]
    for view, eta_value, expected in cases:
        harness = f'''
            local function T(key) return nil end
            local function trSafeValue(key, fallback)
                if key == "progress_queue_eta" then return "Queue ETA:" end
                return fallback
            end
            local terminalViewActive = {view}
            local eta = {eta_value}
            local mtTime = "Time"
            local totalMins, totalSecs = 1, 2
            {block}
            local timePart = string.format("%s: %d:%02d%s", mtTime, totalMins, totalSecs, etaText)
            assert(timePart == "{expected}", timePart)
            print("PASS")
        '''
        proc = subprocess.run([LUA, "-"], input=harness, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == "PASS"


def test_native_and_flarkvisual_share_the_one_footer_render_path():
    fn = _multitrack_source()
    # One footer block, measured and drawn through the shared UI_DRAW path for both
    # UI modes: context row plus execution row, nothing theme-specific.
    assert fn.count("UI_DRAW.measureFooterRow") == 2
    assert fn.count("UI_DRAW.drawFooterRow") == 2
    for name in ("measureFooterRow", "drawFooterRow"):
        assert f"function M.{name}(" in UI_DRAW.read_text(encoding="utf-8")
    # The utility (Native) mode gates only FX/art placement; footer text assembly is
    # shared, so no theme branch may build a second ETA fragment.
    assert 'local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()' in fn
    for line in fn.splitlines():
        if "utilityMode" in line:
            assert "progress_queue_eta" not in line
            assert "etaText" not in line


def test_terminal_view_suppression_gate_is_preserved():
    fn = _multitrack_source()
    assert "local terminalViewActive = (multiTrackQueue.showTerminal and displayH > PS(60))" in fn
    assert "if not terminalViewActive then" in fn


def test_eta_calculation_reliability_gate_and_localization_are_untouched():
    source = MAIN.read_text(encoding="utf-8")
    assert "function estimateQueueEta(jobs)" in source
    assert "return remaining >= 5 and math.floor(remaining + 0.5) or 0" in source
    text = LANG_PKG.read_text(encoding="utf-8")
    assert text.count('progress_queue_eta = "') == 3
