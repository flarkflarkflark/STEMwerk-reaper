"""Stage K-R3.04 / K-R3.08: Multi-Track Progress rows keep one readable, consistent pitch.

Presentation only. K-R3.04 introduced the compact pitch; K-R3.08 (patch 66) replaces the old
"tighten toward a minimum, then scroll" rule (which hid the beneath-bar model label for 8+ jobs)
with ONE readable pitch derived from the real font metrics and UI scale: identity text, progress
bar and the right-aligned model label beneath it, plus spacing. The pitch never depends on the job
count; small queues keep it without stretching, larger queues overflow naturally and every job is
reachable through the existing scrollbar. One row loop serves native and flarkVisual, all values go
through PS() for DPI scaling. Progress calculation, scheduler, backend, import and cancellation paths,
the patch 54 hover condition, the tBarH formula and the row columns stay pinned unchanged.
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

DPI_SCALE = 600 / 340
PROGRESS = ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua"

PITCH_LINE = "local trackSpacing = UI_PROGRESS.readableRowPitch(PS)"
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
    """The shipped pitch computation plus the scroll branch that follows it (up to the first draw call)."""
    fn = _multitrack_source()
    start = fn.index("local trackSpacing = UI_PROGRESS.readableRowPitch(PS)")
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


_PRELUDE = f"""
gfx = {{ texth = 12, mouse_wheel = 0, setfont = function(_, _, sz) gfx.texth = math.floor((sz or 12) * 1.25 + 0.5) end }}
UI_PROGRESS = dofile([[{PROGRESS}]])
"""


def _row_geometry(num_jobs: int, list_area_h: int, scale: float, scroll: int = 0) -> dict:
    """Run the shipped spacing/scroll region for one deterministic window state."""
    program = f"""{_PRELUDE}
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
    return {"pitch": values[0], "scroll_needed": bool(values[1]), "visible_rows": values[2],
            "visible_start": values[3], "visible_end": values[4], "thumb_y": values[5], "thumb_h": values[6]}


def _row_content(scale: float) -> dict:
    """Metrics the pitch must accommodate: bar, identity text, and the label beneath the bar."""
    program = f"""{_PRELUDE}
local function PS(value) return math.floor(value * {scale} + 0.5) end
local pitch, barH, labelH = UI_PROGRESS.readableRowPitch(PS)
gfx.setfont(1, "Arial", PS(10)); local nameH = gfx.texth
local tBarH = math.max(PS(14), math.min(PS(18), pitch - PS(6)))
print(pitch, tBarH, labelH, nameH)
"""
    pitch, t_bar_h, label_h, name_h = (int(v) for v in _run_lua(program).split())
    return {"pitch": pitch, "t_bar_h": t_bar_h, "label_h": label_h, "name_h": name_h}


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_small_queues_keep_the_compact_pitch_instead_of_stretching():
    base = _row_content(1.0)["pitch"]
    for jobs in (1, 2, 4, 7):
        for list_area_h in (240, 300, 400):
            geo = _row_geometry(jobs, list_area_h, 1.0)
            assert geo["pitch"] == base, (jobs, list_area_h, geo)
            assert not geo["scroll_needed"], (jobs, list_area_h, geo)
            assert jobs * base <= list_area_h
    # independent of window height for queues that fit
    assert {_row_geometry(4, h, 1.0)["pitch"] for h in (120, 200, 300, 340, 420)} == {base}


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_pitch_never_depends_on_job_count_and_overflow_scrolls_at_the_readable_pitch():
    base = _row_content(1.0)["pitch"]
    # 8, 16 and 32 jobs: same pitch as 1 job (no compression, no job-count threshold)
    for jobs in (1, 2, 7, 8, 9, 16, 32, 100):
        assert _row_geometry(jobs, 300, 1.0)["pitch"] == base, jobs
    geo = _row_geometry(16, 300, 1.0)
    assert geo["scroll_needed"] and geo["visible_rows"] == 300 // base, geo
    assert geo["visible_start"] == 1 and geo["visible_end"] == 300 // base, geo
    # scrolling moves the window without changing the pitch; the last job is reachable
    visible = 300 // base
    geo = _row_geometry(32, 300, 1.0, scroll=5)
    assert geo["pitch"] == base and geo["visible_start"] == 6 and geo["visible_end"] == 5 + visible, geo
    geo = _row_geometry(32, 300, 1.0, scroll=999)
    assert geo["visible_end"] == 32 and geo["visible_start"] == 32 - visible + 1, geo
    # scroll extents follow the real content: thumb inside the track, smaller thumb for more content
    t16 = _row_geometry(16, 300, 1.0)["thumb_h"]
    t32 = _row_geometry(32, 300, 1.0)["thumb_h"]
    assert 18 <= t32 < t16 <= 300, (t16, t32)
    assert 0 <= _row_geometry(32, 300, 1.0, scroll=32 - visible)["thumb_y"] <= 300


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_rows_never_overlap_each_other_or_the_info_block_and_the_hover_band_covers_the_row():
    for scale in (1.0, DPI_SCALE, 2.0):
        c = _row_content(scale)
        # bar + 1px + label height + gap must fit in the pitch: label never touches the next row's bar
        assert max(c["t_bar_h"], c["name_h"]) + 1 + c["label_h"] < c["pitch"], (scale, c)
    for jobs, list_area_h in ((2, 300), (4, 300), (8, 240), (16, 300), (32, 200)):
        geo = _row_geometry(jobs, list_area_h, 1.0)
        c = _row_content(1.0)
        visible = geo["visible_end"] - geo["visible_start"] + 1
        bottom = (visible - 1) * geo["pitch"] + c["t_bar_h"] + 1 + c["label_h"]
        assert bottom <= list_area_h, (jobs, list_area_h, geo, c, bottom)


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_pitch_and_scroll_run_through_ps_for_dpi_scaling():
    for scale in (1.0, DPI_SCALE, 2.0):
        c = _row_content(scale)
        geo = _row_geometry(2, int(400 * scale + 0.5), scale)
        assert geo["pitch"] == c["pitch"] and not geo["scroll_needed"], (scale, geo)
        geo = _row_geometry(40, int(200 * scale + 0.5), scale)
        assert geo["pitch"] == c["pitch"] and geo["scroll_needed"], (scale, geo)
    assert _row_content(DPI_SCALE)["pitch"] > _row_content(1.0)["pitch"]


@pytest.mark.skipif(not LUAC, reason="luac required")
def test_pinned_patch_54_hover_and_bar_geometry_and_the_existing_branches_are_unchanged():
    fn = _multitrack_source()
    loop = _row_loop()
    region = _spacing_region()
    assert HOVER_LINE in loop
    assert TBARH_LINE in loop
    assert "tooltipText = rowLabelTooltip" in loop
    assert "if (numJobs * trackSpacing) > listAreaH and numJobs > math.max(1, math.floor(listAreaH / trackSpacing)) then" in region
    assert "visibleRows = math.max(1, math.floor(listAreaH / trackSpacing))" in region
    assert "thumbH = math.max(PS(18), math.floor(scrollTrackH * (visibleRows / math.max(1, numJobs))))" in region
    assert "visibleEnd = math.min(numJobs, visibleStart + visibleRows - 1)" in region
    # the old compression is gone for good
    assert "minTrackSpacing" not in fn and "defaultTrackSpacing" not in fn
    assert "trackSpacing = minTrackSpacing" not in region
    assert "local tBarX = barX + PS(120)" in loop
    assert "local tBarW = barW - PS(150)" in loop
    assert "local infoBlockReserve = terminalViewActive and 0 or PS(34)" in fn
    assert "local infoY = listAreaY + listAreaH + listGap" in fn
    # K-R3.09: the viewport is bounded by the Cancel button top (footer measured first), never by a fixed minimum row block
    assert "local listAreaH = terminalViewActive and displayH or math.max(PS(18), math.min(displayH - infoBlockReserve - listGap," in fn
    assert "PS(78)" not in fn
    assert "if terminalViewActive then" in fn
    assert fn.index("if terminalViewActive then") < fn.index(PITCH_LINE)
    assert "else\n        if multiTrackQueue.showTerminal then" in fn
    assert fn.count("for i = visibleStart, visibleEnd do") == 1
    assert "utilityMode" not in region
    assert "UI_PROGRESS.counterPercent(job.counter)" in loop
    assert 'rowDetPct ~= nil and string.format("%d%%", rowDetPct) or "…"' in loop
    assert "multiTrackProgressLoop" not in region
    proc = subprocess.run([LUAC, "-p", str(MAIN)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not LUAC, reason="luac required")
def test_no_hardcoded_job_count_special_case_and_budgets_are_unchanged():
    region = _spacing_region()
    assert PITCH_LINE in region
    for forbidden in ("numJobs == 1", "numJobs == 2", "numJobs < 3", "numJobs <= 4", "numJobs >= 8", "numJobs > 7", "numJobs >= 9"):
        assert forbidden not in region, forbidden
    assert not re.search(r"trackSpacing = \d+", region)
    # the label is never suppressed by queue size: no pitch-based hide in the row loop
    assert "hideLabel = (trackSpacing" not in _row_loop()
    count = sum(1 for line in _read_utf8(MAIN).splitlines() if line.startswith("local "))
    assert count == 199, f"top-level local declarations changed: {count}"
    proc = subprocess.run([LUAC, "-l", str(MAIN)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert int(re.search(r"(\d+) slots", proc.stdout).group(1)) <= 205
    header = next(line for line in proc.stdout.splitlines() if "slots, 28 upvalues" in line)
    slots = int(re.search(r"(\d+) slots", header).group(1))
    assert slots <= 151, f"drawMultiTrackProgressWindow slots exceeded 151: {slots}"
