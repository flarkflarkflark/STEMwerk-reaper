"""Stage K-R3.04: Multi-Track Progress rows keep one compact, consistent pitch.

Presentation only. The row pitch is the compact default whenever the queue fits at
it; it tightens toward the minimum only when a row cannot fit, and no longer
stretches to spread a small queue across the whole list area, so surplus space
stays between the last row and the info block. The same computation runs for the
native and flarkVisual themes (one row loop, no theme branch), through PS() for
DPI scaling, and the existing scroll branch keeps the minimum pitch for queues
that overflow the list area. Progress calculation, scheduler, backend, import and
cancellation paths are untouched; row content geometry (label field, bar, stage
text, percent column), the patch 54 hover condition and the tBarH formula are
pinned unchanged here.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")
LUAC = shutil.which("luac")

MAIN = ROOT / "scripts/reaper/STEMwerk.lua"

DEFAULT_PITCH = 30
MIN_PITCH = 22
DPI_SCALE = 600 / 340

PITCH_LINE = (
    "trackSpacing = math.min(defaultTrackSpacing, math.max(minTrackSpacing, "
    "math.floor(listAreaH / numJobs)))"
)
HOVER_LINE = (
    "if rowLabelTooltip and mx >= barX and mx <= tBarX and my >= yPos and my <= yPos + trackSpacing then"
)
TBARH_LINE = "local tBarH = math.max(PS(14), math.min(PS(18), trackSpacing - PS(6)))"


def _read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _multitrack_source() -> str:
    source = _read_utf8(MAIN)
    start = source.index("function drawMultiTrackProgressWindow()")
    finish = source.index("\nfunction multiTrackProgressLoop(", start)
    return source[start:finish]


def _spacing_region() -> str:
    """The shipped pitch computation plus the scroll branch that follows it.

    The region runs from the pitch constants to the first draw call, so a harness
    can evaluate exactly the code the window executes for layout decisions.
    """
    fn = _multitrack_source()
    start = fn.index("local defaultTrackSpacing")
    finish = fn.index("gfx.", start)
    return fn[start:finish]


def _row_loop() -> str:
    fn = _multitrack_source()
    start = fn.index("for i = visibleStart, visibleEnd do")
    finish = fn.index("if scrollNeeded then", start)
    return fn[start:finish]


def _run_lua(program: str) -> str:
    proc = subprocess.run([LUA, "-"], input=program, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


def _row_geometry(num_jobs: int, list_area_h: int, scale: float, scroll: int = 0) -> dict:
    """Run the shipped spacing/scroll region for one deterministic window state."""
    program = f"""
local function PS(value) return math.floor(value * {scale} + 0.5) end
local numJobs = {num_jobs}
local listAreaY, listAreaH = 0, {list_area_h}
local displayX, displayW = PS(15), PS(840) - PS(30)
local mx, my, mouseWheel, mouseDown, wasMouseDown = -1, -1, 0, false, false
local multiTrackQueue = {{ listScroll = {scroll}, lastMouseWheel = 0, listScrollDragging = false, listScrollDragOffset = 0 }}
{_spacing_region()}
print(trackSpacing, scrollNeeded and 1 or 0, visibleRows, visibleStart, visibleEnd,
      thumbY and math.floor(thumbY) or -1, thumbH and math.floor(thumbH) or -1)
"""
    values = [int(v) for v in _run_lua(program).split()]
    return {
        "pitch": values[0],
        "scroll_needed": bool(values[1]),
        "visible_rows": values[2],
        "visible_start": values[3],
        "visible_end": values[4],
        "thumb_y": values[5],
        "thumb_h": values[6],
    }


def _row_content_height(pitch: int, scale: float) -> dict:
    """Row content extents the pitch must accommodate: bar, stage text, percent column.

    Bar bottom is tBarH from the row top; the stage text and percent column sit at
    yPos + PS(3) / yPos + PS(2) with PS(9) / PS(10) fonts, so the deepest content
    is PS(12). The label font (PS(10)) is shallower, and the hover band runs from
    the row top to yPos + trackSpacing.
    """
    program = f"""
local function PS(value) return math.floor(value * {scale} + 0.5) end
local trackSpacing = {pitch}
local tBarH = math.max(PS(14), math.min(PS(18), trackSpacing - PS(6)))
print(tBarH, math.max(PS(12), tBarH))
"""
    t_bar_h, content_h = (int(v) for v in _run_lua(program).split())
    return {"t_bar_h": t_bar_h, "content_h": content_h}


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_small_queues_keep_the_compact_pitch_instead_of_stretching():
    # Few jobs in a tall window: the pitch stays at the compact default and the
    # surplus space falls between the last row and the info block.
    for jobs in (2, 4):
        for list_area_h in (120, 200, 300):
            geo = _row_geometry(jobs, list_area_h, 1.0)
            assert geo["pitch"] == DEFAULT_PITCH, (jobs, list_area_h, geo)
            assert not geo["scroll_needed"], (jobs, list_area_h, geo)
            used = jobs * DEFAULT_PITCH
            assert used <= list_area_h
            # The surplus stays below the last row: rows end inside the list area.
            surplus = list_area_h - used
            assert surplus >= 0
            content = _row_content_height(DEFAULT_PITCH, 1.0)
            assert content["content_h"] <= DEFAULT_PITCH
            # Readability pins: the bar keeps its floor height at the compact pitch.
            assert content["t_bar_h"] == min(18, DEFAULT_PITCH - 6), content

    # The pitch is independent of window height for queues that fit at it.
    pitches = [
        _row_geometry(4, area_h, 1.0)["pitch"] for area_h in (120, 200, 300, 340, 420)
    ]
    assert set(pitches) == {DEFAULT_PITCH}, pitches


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_pitch_only_tightens_when_a_row_cannot_fit_and_overflow_keeps_the_minimum():
    # A queue that does not fit at the compact pitch tightens toward, but never
    # below, the minimum, and the scroll branch keeps it there when it overflows.
    geo = _row_geometry(8, 200, 1.0)
    assert geo["pitch"] == 25, geo  # floor(200 / 8), below default, above minimum
    assert geo["pitch"] >= MIN_PITCH
    assert not geo["scroll_needed"]
    assert geo["visible_rows"] == 8 and geo["visible_start"] == 1 and geo["visible_end"] == 8

    # Overflow: 16 jobs cannot fit at 25 in a 200 px list area, so the minimum
    # pitch and scrolling remain in force.
    geo = _row_geometry(16, 200, 1.0)
    assert geo["pitch"] == MIN_PITCH, geo
    assert geo["scroll_needed"], geo
    assert geo["visible_rows"] == 200 // MIN_PITCH == 9, geo
    assert geo["visible_start"] == 1 and geo["visible_end"] == 9, geo

    # Scrolling a larger queue moves the visible window without changing pitch.
    geo = _row_geometry(16, 300, 1.0, scroll=2)
    assert geo["pitch"] == MIN_PITCH, geo
    assert geo["scroll_needed"], geo
    assert geo["visible_rows"] == 300 // MIN_PITCH == 13, geo
    assert geo["visible_start"] == 3 and geo["visible_end"] == 15, geo
    # Thumb stays inside the scroll track.
    assert geo["thumb_h"] >= 18 and 0 <= geo["thumb_y"] <= 300, geo
    # Scroll cannot run past the last row.
    geo = _row_geometry(16, 300, 1.0, scroll=99)
    assert geo["visible_end"] == 16 and geo["visible_start"] == 4, geo


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_rows_never_overlap_each_other_or_the_info_block_and_the_hover_band_covers_the_row():
    for jobs, list_area_h in ((2, 300), (4, 300), (8, 240), (8, 200), (16, 300)):
        geo = _row_geometry(jobs, list_area_h, 1.0)
        content = _row_content_height(geo["pitch"], 1.0)
        # Content stays inside its own row band, so rows cannot overlap.
        assert content["content_h"] <= geo["pitch"], (jobs, list_area_h, geo, content)
        # The hover band (yPos .. yPos + trackSpacing) covers the whole row.
        assert content["content_h"] <= geo["pitch"]
        visible = geo["visible_end"] - geo["visible_start"] + 1
        bottom = (visible - 1) * geo["pitch"] + content["content_h"]
        assert bottom <= list_area_h, (jobs, list_area_h, geo, content, bottom)
        # The info block sits below the list area, so the deepest row content stays
        # clear of it (infoY = listAreaY + listAreaH + listGap).
        assert bottom < list_area_h + 4, (jobs, list_area_h, bottom)


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_pitch_and_scroll_run_through_ps_for_dpi_scaling():
    # Same window state at a higher DPI scale: every term goes through PS(), so the
    # pitch tracks the scaled constants rather than fixed pixels.
    geo = _row_geometry(2, int(300 * DPI_SCALE + 0.5), DPI_SCALE)
    expected = int(30 * DPI_SCALE + 0.5)
    assert geo["pitch"] == expected, geo
    assert not geo["scroll_needed"], geo
    # At the same DPI scale, the minimum pitch is the scaled minimum, not 22 px.
    geo = _row_geometry(40, int(200 * DPI_SCALE + 0.5), DPI_SCALE)
    assert geo["pitch"] == int(22 * DPI_SCALE + 0.5), geo
    assert geo["scroll_needed"], geo


@pytest.mark.skipif(not LUAC, reason="luac required")
def test_pinned_patch_54_hover_and_bar_geometry_and_the_existing_branches_are_unchanged():
    fn = _multitrack_source()
    loop = _row_loop()
    region = _spacing_region()
    # Patch 54 pins stay verbatim, and both still key off trackSpacing so the hover
    # target scales with the compact pitch.
    assert HOVER_LINE in loop
    assert TBARH_LINE in loop
    assert "tooltipText = rowLabelTooltip" in loop
    # Scroll branch pins.
    assert "if (numJobs * trackSpacing) > listAreaH then" in region
    assert "trackSpacing = minTrackSpacing" in region
    assert "visibleRows = math.max(1, math.floor(listAreaH / trackSpacing))" in region
    assert "thumbH = math.max(PS(18), math.floor(scrollTrackH * (visibleRows / math.max(1, numJobs))))" in region
    assert "visibleEnd = math.min(numJobs, visibleStart + visibleRows - 1)" in region
    # Row content columns and the display/list-area reserve are untouched.
    assert "local tBarX = barX + PS(120)" in loop
    assert "local tBarW = barW - PS(150)" in loop
    assert "local infoBlockReserve = terminalViewActive and 0 or PS(34)" in fn
    assert "local infoY = listAreaY + listAreaH + listGap" in fn
    # Terminal view is a separate display path; its list area equals the display
    # height and the row path only runs in the non-terminal branch.
    assert "local listAreaH = terminalViewActive and displayH or math.max(PS(78), displayH - infoBlockReserve - listGap)" in fn
    assert "if terminalViewActive then" in fn
    assert fn.index("if terminalViewActive then") < fn.index("local defaultTrackSpacing")
    assert "else\n        if multiTrackQueue.showTerminal then" in fn
    # One row loop for both execution modes and both themes, no theme branch inside.
    assert fn.count("for i = visibleStart, visibleEnd do") == 1
    assert "utilityMode" not in _spacing_region()
    # Progress calculation paths are untouched by the layout change.
    assert "UI_PROGRESS.counterPercent(job.counter)" in loop
    assert 'rowDetPct ~= nil and string.format("%d%%", rowDetPct) or "…"' in loop
    assert "multiTrackProgressLoop" not in region
    proc = subprocess.run([LUAC, "-p", str(MAIN)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not LUAC, reason="luac required")
def test_no_hardcoded_small_queue_special_case_and_budgets_are_unchanged():
    region = _spacing_region()
    # The pitch comes from one min/max composition, not from a per-count branch.
    assert PITCH_LINE in region
    for forbidden in ("numJobs == 1", "numJobs == 2", "numJobs < 3", "numJobs <= 4"):
        assert forbidden not in region, forbidden
    # No literal pixel pitch: every term goes through PS().
    assert "defaultTrackSpacing = PS(30)" in region
    assert "minTrackSpacing = PS(22)" in region
    assert re.search(r"trackSpacing = math\.min\(defaultTrackSpacing, math\.max\(minTrackSpacing", region)
    assert not re.search(r"trackSpacing = \d+", region)

    count = sum(1 for line in _read_utf8(MAIN).splitlines() if line.startswith("local "))
    assert count == 199, f"top-level local declarations changed: {count}"
    proc = subprocess.run([LUAC, "-l", str(MAIN)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert int(re.search(r"(\d+) slots", proc.stdout).group(1)) == 205
    header = next(
        line for line in proc.stdout.splitlines() if "slots, 28 upvalues" in line
    )
    slots = int(re.search(r"(\d+) slots", header).group(1))
    assert slots <= 151, f"drawMultiTrackProgressWindow slots exceeded 151: {slots}"
