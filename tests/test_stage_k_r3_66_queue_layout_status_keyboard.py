"""Stage K-R3 patch 66: readable queue layout, truthful model status, consistent scrolling controls.

Presentation/interaction only. Covers:
- Multi-Track rows keep ONE readable pitch (font metrics + UI scale), the beneath-bar model label stays
  visible for every queue size, rows never overlap, every job is reachable (wheel/thumb/track/keyboard),
  a documented fallback applies only to genuinely narrow bars.
- Model status wording follows only evidence the UI has: configured / reported / loading / active.
- Keyboard scrolling (Up/Down line, PageUp/PageDown viewport, Home/End) in every scrollable area, never
  consuming other keys and never activating Cancel/buttons.

Assertion messages carry a "K66:<behavior>" tag for the mutation driver.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from .test_stage_k_r3_63_active_model_info import _build_render_harness
from .test_stage_k_r3_64_scrollbars import _build_main_window_harness, _extract_lua_function
from .test_stage_k_r3_65_behavioral_adequacy import (
    _HELP_PREFIX, _MT_HELPERS, _cs_program, _diag_internal_dir, _run,
)

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")
INTERNAL = ROOT / "scripts/reaper/_internal"
MAIN_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
UI_DRAW_LUA = INTERNAL / "STEMwerk_UI_Draw.lua"
UI_WINDOW_LUA = INTERNAL / "STEMwerk_UI_Window.lua"
SETUP_INT_LUA = INTERNAL / "STEMwerk_Setup_Internal.lua"
LANG_LUA = ROOT / "scripts/reaper/i18n/languages.lua"

pytestmark = pytest.mark.skipif(LUA is None, reason="Lua interpreter unavailable")

KEY_UP, KEY_DOWN, KEY_PGUP, KEY_PGDN, KEY_HOME, KEY_END = 30064, 1685026670, 1885828464, 1885824110, 1752132965, 6647396

# ---------------------------------------------------------------------------
# Multi-Track layout
# ---------------------------------------------------------------------------

_LAYOUT_HELPERS = _MT_HELPERS + r"""
local keyq = {}
gfx.getchar = function() return table.remove(keyq, 1) or 0 end
local function press(code, mx, my)
    keyq[#keyq + 1] = code
    renderMT(mx or 300, my or 250, 0, nil)
    return renderMT(mx or 300, my or 250, 0, nil)
end
-- Rows are identified by their "NN · name · dur" identity text, labels by the model name beneath the bar.
local function collect(items)
    local rows, labels, seen = {}, {}, {}
    for _, it in ipairs(items) do
        if it.s:match("^%d%d · ") then
            local key = it.s
            if not seen[key] then seen[key] = true; rows[#rows + 1] = it end
        elseif it.s == "htdemucs_ft" or it.s == "DrumSep" then
            labels[#labels + 1] = it
        end
    end
    table.sort(rows, function(a, b) return a.y < b.y end)
    table.sort(labels, function(a, b) return a.y < b.y end)
    return rows, labels
end
"""


def test_every_visible_row_shows_its_model_label_for_every_queue_size_and_window():
    body = _LAYOUT_HELPERS + r"""
local windows = { {840, 600}, {840, 1000}, {600, 340}, {420, 300}, {360, 300}, {1200, 500} }
local counts = { 1, 2, 4, 7, 8, 16, 32 }
local checked = 0
for _, wnd in ipairs(windows) do
    local basePitch
    for _, n in ipairs(counts) do
        local items = setup(n, wnd[1], wnd[2])
        local rows, labels = collect(items)
        assert(#rows >= 1, "K66:rows-drawn " .. n .. "@" .. wnd[1] .. "x" .. wnd[2])
        assert(#labels == #rows, string.format("K66:label-visible-for-every-row jobs=%d win=%dx%d rows=%d labels=%d", n, wnd[1], wnd[2], #rows, #labels))
        -- one pitch for every queue size in the same window (no compression, no job-count threshold)
        if #rows >= 2 then
            local pitch = rows[2].y - rows[1].y
            basePitch = basePitch or pitch
            assert(pitch == basePitch, string.format("K66:pitch-independent-of-job-count jobs=%d win=%dx%d pitch=%d base=%d", n, wnd[1], wnd[2], pitch, basePitch))
        end
        for i, row in ipairs(rows) do
            local lab = labels[i]
            -- label sits beneath its own bar/row and above the next row; never overlaps rows
            assert(lab.y > row.y, "K66:label-beneath-row")
            if rows[i + 1] then assert(lab.y + lab.h <= rows[i + 1].y, string.format("K66:rows-do-not-overlap jobs=%d win=%dx%d row=%d", n, wnd[1], wnd[2], i)) end
            -- right-aligned inside the window
            assert(lab.x + lab.w <= wnd[1], "K66:label-inside-window")
        end
        -- overflow <=> scrollbar; every job reachable through the scroll range
        local maxS = multiTrackQueue._maxScroll
        assert(maxS == math.max(0, n - #rows), string.format("K66:scroll-extent-matches-content jobs=%d win=%dx%d max=%s rows=%d", n, wnd[1], wnd[2], tostring(maxS), #rows))
        if maxS > 0 then
            press(KEY_END_PLACEHOLDER)
            local rows2 = collect(renderMT(300, 250, 0, nil))
            assert(rows2[#rows2].s:match("^" .. string.format("%02d", n)), string.format("K66:last-job-reachable jobs=%d win=%dx%d got %s", n, wnd[1], wnd[2], rows2[#rows2].s))
            press(KEY_HOME_PLACEHOLDER)
            local rows3 = collect(renderMT(300, 250, 0, nil))
            assert(rows3[1].s:match("^01"), "K66:first-job-reachable")
        end
        checked = checked + 1
    end
end
assert(checked == #windows * #counts, "K66:matrix-ran")
""".replace("KEY_END_PLACEHOLDER", str(KEY_END)).replace("KEY_HOME_PLACEHOLDER", str(KEY_HOME))
    _run(_build_main_window_harness(body))


def test_overflow_extents_thumb_and_resize_clamp_follow_actual_content():
    body = _LAYOUT_HELPERS + r"""
local items = setup(32, 840, 600)
local rows = collect(items)
local vis = #rows
assert(vis < 32 and multiTrackQueue._maxScroll == 32 - vis, "K66:extent-32")
local thumb = findThumb(drawnRects, 840)
assert(thumb, "K66:scrollbar-present-when-overflowing")
local small = findThumb(select(2, (function() setup(16, 840, 600); return nil, drawnRects end)()), 840)
assert(small and small.h > thumb.h, "K66:thumb-shrinks-with-more-content got " .. tostring(small and small.h) .. " vs " .. tostring(thumb.h))
-- ordinary progress updates never move the viewport
setup(32, 840, 600)
multiTrackQueue.listScroll = 6
for i = 1, 32 do multiTrackQueue.jobs[i].rawPercent = 10 + i; multiTrackQueue.jobs[i].counter = UI_PROGRESS.parseWorkCounter("Demucs segments 3/5 pass 1/1 (pass-local)") end
renderMT(300, 250, 0, nil); renderMT(300, 250, 0, nil)
assert(multiTrackQueue.listScroll == 6, "K66:progress-update-does-not-jump got " .. tostring(multiTrackQueue.listScroll))
-- End then growing the window clamps to the new extent; content shrinking clamps to 0
press(KEY_END)
local before = multiTrackQueue.listScroll
assert(before == multiTrackQueue._maxScroll and before > 0, "K66:end-reaches-extent")
gfx.h = 1000
renderMT(300, 250, 0, nil); renderMT(300, 250, 0, nil)
assert(multiTrackQueue.listScroll == multiTrackQueue._maxScroll and multiTrackQueue.listScroll < before, "K66:resize-clamps-scroll got " .. tostring(multiTrackQueue.listScroll))
multiTrackQueue.jobs = makeJobs(3)
renderMT(300, 250, 0, nil)
assert(multiTrackQueue.listScroll == 0 and multiTrackQueue._maxScroll == 0, "K66:shrinking-content-clamps-scroll")
""".replace("KEY_END", str(KEY_END))
    _run(_build_main_window_harness(body))


def test_label_fallback_only_for_genuinely_narrow_bars_and_stays_discoverable():
    body = _LAYOUT_HELPERS + r"""
-- genuinely narrow windows: not even one glyph + ellipsis fits beside the bar -> no label text, but the bar
-- itself is a hover target that still names the model (truthful, discoverable fallback)
for _, w in ipairs({ 100, 140, 160 }) do
    local items = setup(16, w, 420)
    local _, labels = collect(items)
    assert(#labels == 0, "K66:narrow-fallback-hides-unreadable-label at width " .. w)
    local found
    for y = 120, 400, 5 do
        for x = 4, w - 4, 5 do
            local _, _, tips = renderMT(x, y, 0, nil)
            if #tips == 1 and tips[1]:find(" model: ", 1, true) then found = tips[1]; break end
        end
        if found then break end
    end
    assert(found, "K66:narrow-fallback-bar-hover-tooltip at width " .. w)
end
-- readable widths never use the fallback, whatever the queue size
for _, w in ipairs({ 280, 360, 420, 840 }) do
    for _, n in ipairs({ 4, 16, 32 }) do
        local rows, labels = collect(setup(n, w, 420))
        assert(#rows >= 1 and #labels == #rows, string.format("K66:label-not-suppressed-when-readable width=%d jobs=%d rows=%d labels=%d", w, n, #rows, #labels))
    end
end
"""
    _run(_build_main_window_harness(body))


# ---------------------------------------------------------------------------
# Keyboard scrolling: shared helper + every area
# ---------------------------------------------------------------------------

_CTRL_PREFIX = f"""
gfx = {{ set = function() end, rect = function() end }}
local UI = dofile([[{UI_DRAW_LUA}]])
"""


def test_shared_keyboard_scroll_helper_semantics_and_non_scroll_keys_are_not_consumed():
    _run(_CTRL_PREFIX + rf"""
local K = UI.keyboardScroll
assert(K({KEY_DOWN}, 10, 100, 3, 30) == 13, "K66:key-down-line")
assert(K({KEY_UP}, 10, 100, 3, 30) == 7, "K66:key-up-line")
assert(K({KEY_PGDN}, 10, 100, 3, 30) == 40, "K66:key-pagedown-viewport")
assert(K({KEY_PGUP}, 50, 100, 3, 30) == 20, "K66:key-pageup-viewport")
assert(K({KEY_HOME}, 55, 100, 3, 30) == 0, "K66:key-home")
assert(K({KEY_END}, 5, 100, 3, 30) == 100, "K66:key-end")
assert(K({KEY_UP}, 1, 100, 3, 30) == 0 and K({KEY_PGUP}, 5, 100, 3, 30) == 0, "K66:key-clamp-top")
assert(K({KEY_DOWN}, 99, 100, 3, 30) == 100 and K({KEY_PGDN}, 90, 100, 3, 30) == 100, "K66:key-clamp-bottom")
assert(K({KEY_END}, 0, 0, 3, 30) == 0, "K66:key-with-no-overflow")
-- keys that belong to other controls are never consumed
for _, c in ipairs({{13, 27, 9, 32, 8, 65, 97, 49, 1818584692, 1919379572, -1, 0, 43, 61, 45}}) do
    assert(K(c, 10, 100, 3, 30) == nil, "K66:non-scroll-key-not-consumed " .. tostring(c))
end
assert(K(nil, 10, 100, 3, 30) == nil, "K66:nil-key")
print("PASS")
""")


def test_multitrack_keyboard_scrolling_mixed_with_wheel_thumb_resize_and_never_cancels():
    body = _LAYOUT_HELPERS + rf"""
setup(32, 840, 600)
local rows = collect(renderMT(300, 250, 0, nil))
local VIS, MAXS = #rows, multiTrackQueue._maxScroll
assert(MAXS == 32 - VIS and MAXS > 4, "K66:scenario-overflow")
local function key(code)
    keyq[#keyq + 1] = code
    local _, _, _, c1 = renderMT(300, 250, 0, nil)
    local _, _, _, c2 = renderMT(300, 250, 0, nil)
    return c1 or c2
end
assert(not key({KEY_DOWN}) and multiTrackQueue.listScroll == 1, "K66:mt-down-one-row got " .. tostring(multiTrackQueue.listScroll))
assert(not key({KEY_DOWN}) and multiTrackQueue.listScroll == 2, "K66:mt-down-one-row-again")
assert(not key({KEY_UP}) and multiTrackQueue.listScroll == 1, "K66:mt-up-one-row")
assert(not key({KEY_PGDN}) and multiTrackQueue.listScroll == 1 + (VIS - 1), "K66:mt-pagedown-one-viewport got " .. tostring(multiTrackQueue.listScroll))
assert(not key({KEY_PGUP}) and multiTrackQueue.listScroll == 1, "K66:mt-pageup-one-viewport")
assert(not key({KEY_END}) and multiTrackQueue.listScroll == MAXS, "K66:mt-end")
assert(not key({KEY_DOWN}) and multiTrackQueue.listScroll == MAXS, "K66:mt-bottom-boundary")
assert(not key({KEY_HOME}) and multiTrackQueue.listScroll == 0, "K66:mt-home")
assert(not key({KEY_UP}) and multiTrackQueue.listScroll == 0, "K66:mt-top-boundary")
-- mixed input: wheel, then keyboard, then the thumb, then the keyboard again
renderMT(300, 250, 0, -240); renderMT(300, 250, 0, -240)
local afterWheel = multiTrackQueue.listScroll
assert(afterWheel > 0, "K66:mt-wheel-in-mixed-sequence")
assert(not key({KEY_DOWN}) and multiTrackQueue.listScroll == afterWheel + 1, "K66:mt-key-after-wheel")
local thumb = findThumb(drawnRects, 840)
renderMT(math.floor(thumb.x + 1), math.floor(thumb.y + 3), 0, nil)
renderMT(math.floor(thumb.x + 1), math.floor(thumb.y + 3), 1, nil)
renderMT(20, 160, 1, nil)
renderMT(20, 160, 0, nil)
assert(multiTrackQueue.listScroll == 0, "K66:mt-thumb-after-keyboard got " .. tostring(multiTrackQueue.listScroll))
assert(not key({KEY_END}) and multiTrackQueue.listScroll == MAXS, "K66:mt-key-after-thumb")
-- scroll keys never cancel, Enter/Space do not scroll, Escape and a closed window still cancel
for _, c in ipairs({{{KEY_UP}, {KEY_DOWN}, {KEY_PGUP}, {KEY_PGDN}, {KEY_HOME}, {KEY_END}, 13}}) do
    assert(not key(c), "K66:scroll-keys-never-cancel " .. tostring(c))
end
multiTrackQueue.listScroll = 5
assert(not key(13) and multiTrackQueue.listScroll == 5, "K66:enter-does-not-scroll")
assert(key(27) == "cancel", "K66:escape-still-cancels")
assert(key(-1) == "cancel", "K66:window-close-still-cancels")
-- resize after End clamps to the new extent
multiTrackQueue.listScroll = MAXS
gfx.h = 1000
renderMT(300, 250, 0, nil); renderMT(300, 250, 0, nil)
assert(multiTrackQueue.listScroll == multiTrackQueue._maxScroll, "K66:mt-resize-clamp")
-- terminal view (not a list): scroll keys do nothing
"""
    _run(_build_main_window_harness(body))


def test_native_help_home_end_and_other_keys_not_consumed():
    _run(_HELP_PREFIX + rf"""
frame(300, 200, 0, 0)
frame(300, 200, 0, nil, {KEY_END})
local bottom = helpState.nativeScroll
assert(bottom > 0, "K66:help-end")
frame(300, 200, 0, nil, {KEY_END})
assert(helpState.nativeScroll == bottom, "K66:help-end-boundary")
frame(300, 200, 0, nil, {KEY_DOWN})
assert(helpState.nativeScroll == bottom, "K66:help-down-at-bottom-boundary")
frame(300, 200, 0, nil, {KEY_HOME})
assert(helpState.nativeScroll == 0, "K66:help-home")
frame(300, 200, 0, nil, {KEY_UP})
assert(helpState.nativeScroll == 0, "K66:help-up-at-top-boundary")
frame(300, 200, 0, nil, {KEY_DOWN})
local one = helpState.nativeScroll
assert(one > 0, "K66:help-down-one-line")
frame(300, 200, 0, nil, {KEY_PGDN})
assert(helpState.nativeScroll > one, "K66:help-pagedown")
-- Enter / letters are not consumed as scrolling; Left/Right keep switching tabs and reset the scroll
local before = helpState.nativeScroll
frame(300, 200, 0, nil, 13)
frame(300, 200, 0, nil, 97)
assert(helpState.nativeScroll == before, "K66:help-other-keys-not-scrolling")
frame(300, 200, 0, nil, 1818584692)
frame(300, 200, 0, nil)
assert(helpState.currentTab == 4 and helpState.nativeScroll == 0, "K66:help-left-key-still-switches-tab got tab " .. tostring(helpState.currentTab))
-- Escape still closes
assert(frame(300, 200, 0, nil, 27) == "close", "K66:help-escape-still-closes")
print("PASS")
""")


def test_result_window_keyboard_line_page_home_end_and_buttons_keep_their_keys():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    draw_result = _extract_lua_function(main_src, "drawResultWindow()")
    body = r"""
UI_TOKENS = { result = {} }
THEME.button = {0.25, 0.25, 0.25}; THEME.buttonPrimary = {0.3, 0.5, 0.3}; THEME.buttonHover = {0.4, 0.4, 0.4}; THEME.accent = {0.3, 0.7, 0.9}
function drawResultWindowControls() end
function renderResultTitleArea() end
for i = 1, 60 do resultMsgLines[i] = "Result detail line #" .. i .. " verifying complete window scroll" end
local keyq = {}
gfx.getchar = function() return table.remove(keyq, 1) or 0 end
""" + draw_result + rf"""
gfx.w, gfx.h = 640, 420
resultWindowState = {{ messageScroll = 0, selectedStems = STEMS, focus = 1, wasMouseDown = false, msgBoxWasDown = false }}
local function frame(key)
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = 1, 1, 0
    if key then keyq[#keyq + 1] = key end
    return drawResultWindow()
end
frame(); frame()
local vis, maxS = resultWindowState.msgVisible, resultWindowState.msgMax
assert(vis and maxS and maxS > vis, "K66:scenario-overflow")
frame({KEY_DOWN}); assert(resultWindowState.messageScroll == 1, "K66:result-down-one-line got " .. tostring(resultWindowState.messageScroll))
frame({KEY_DOWN}); frame({KEY_UP}); assert(resultWindowState.messageScroll == 1, "K66:result-up-one-line")
frame({KEY_PGDN}); assert(resultWindowState.messageScroll == 1 + (vis - 1), "K66:result-pagedown-one-viewport got " .. tostring(resultWindowState.messageScroll))
frame({KEY_PGUP}); assert(resultWindowState.messageScroll == 1, "K66:result-pageup-one-viewport")
frame({KEY_END}); frame(); assert(resultWindowState.messageScroll == maxS, "K66:result-end")
frame({KEY_DOWN}); frame(); assert(resultWindowState.messageScroll == maxS, "K66:result-bottom-boundary")
frame({KEY_HOME}); frame(); assert(resultWindowState.messageScroll == 0, "K66:result-home")
frame({KEY_UP}); frame(); assert(resultWindowState.messageScroll == 0, "K66:result-top-boundary")
-- Enter still activates the focused button and does not scroll; Escape still dismisses
resultWindowState.messageScroll = 4
assert(frame(13) == "back", "K66:result-enter-still-activates-focused-button")
assert(resultWindowState.messageScroll == 4, "K66:result-enter-does-not-scroll")
assert(frame(27) == "dismiss", "K66:result-escape-still-dismisses")
-- scrolling keys never return a button action
for _, c in ipairs({{{KEY_UP}, {KEY_DOWN}, {KEY_PGUP}, {KEY_PGDN}, {KEY_HOME}, {KEY_END}}}) do
    assert(not frame(c), "K66:result-scroll-keys-never-activate-buttons")
end
"""
    _run(_build_main_window_harness(body))


def test_component_setup_keyboard_scrolls_the_region_under_the_pointer_and_respects_overlays():
    _run(_cs_program(rf"""
local keyq = {{}}
gfx.getchar = function() return table.remove(keyq, 1) or 0 end
local function key(code, mx, my)
    keyq[#keyq + 1] = code
    local f = step(mx, my, 0, nil)
    return step(mx, my, 0, nil)
end
gfx.w, gfx.h = 700, 360
local f0 = step(10, 10, 0, 0)
assert(f0.pageMax > 0 and f0.panelMax > 0, "K66:scenario-both-regions")
local panelY = math.floor((f0.documentTop + f0.documentBottom) / 2)
-- pointer over the inner panel: the PANEL scrolls, the page does not
local f = key({KEY_DOWN}, 300, panelY)
assert(f.panelScroll > 0 and f.pageScroll == 0, "K66:setup-down-scrolls-panel-under-pointer")
local one = f.panelScroll
f = key({KEY_PGDN}, 300, panelY)
assert(f.panelScroll > one and f.pageScroll == 0, "K66:setup-pagedown-panel")
f = key({KEY_END}, 300, panelY)
assert(f.panelScroll == f.panelMax and f.pageScroll == 0, "K66:setup-end-panel")
f = key({KEY_DOWN}, 300, panelY)
assert(f.panelScroll == f.panelMax, "K66:setup-panel-bottom-boundary")
f = key({KEY_HOME}, 300, panelY)
assert(f.panelScroll == 0 and f.pageScroll == 0, "K66:setup-home-panel")
-- pointer on the outer page (outside the panel): the PAGE scrolls, the panel does not
local pageY = f0.midTop + 8
f = key({KEY_END}, 20, pageY)
assert(f.pageScroll == f.pageMax and f.pageMax > 0 and f.panelScroll == 0, "K66:setup-end-scrolls-page-when-pointer-on-page got page=" .. tostring(f.pageScroll) .. " panel=" .. tostring(f.panelScroll))
f = key({KEY_UP}, 20, pageY)
assert(f.pageScroll < f.pageMax, "K66:setup-up-page")
f = key({KEY_HOME}, 20, pageY)
assert(f.pageScroll == 0, "K66:setup-home-page")
-- other keys are not consumed: Enter/Space do not scroll, Tab still moves focus
local fb = f.focus
f = key(9, 20, pageY)
assert(f.focus ~= fb, "K66:setup-tab-still-moves-focus")
local ps, pn = f.pageScroll, f.panelScroll
f = key(97, 300, panelY)
assert(f.pageScroll == ps and f.panelScroll == pn, "K66:setup-letter-not-scrolling")
-- the confirmation overlay owns the keyboard: nothing scrolls underneath it
local apply
for _, t in ipairs(f.targets) do if t.id == "apply" then apply = t end end
assert(apply, "K66:scenario-apply-button")
f = step(10, 5, 0, 0)
local a = apply
for _, t in ipairs(f.targets) do if t.id == "apply" then a = t end end
step(a.x + a.w / 2, a.y + a.h / 2, 1, nil)
f = step(a.x + a.w / 2, a.y + a.h / 2, 0, nil)
if f.confirm then
    local sp, sn = f.pageScroll, f.panelScroll
    f = key({KEY_END}, 300, panelY)
    assert(f.pageScroll == sp and f.panelScroll == sn, "K66:setup-keys-ignored-under-confirmation-overlay")
end
""", str(INTERNAL)))


def test_component_setup_diagnostics_keyboard_updates_stick_to_bottom():
    internal = _diag_internal_dir()
    try:
        _run(_cs_program(rf"""
local keyq = {{}}
gfx.getchar = function() return table.remove(keyq, 1) or 0 end
local function key(code, mx, my)
    keyq[#keyq + 1] = code
    step(mx, my, 0, nil)
    return step(mx, my, 0, nil)
end
gfx.w, gfx.h = 960, 640
local f0 = step(10, 10, 0, 0)
local diag
for _, t in ipairs(f0.targets) do if t.id == "tab_diagnostics" then diag = t end end
step(diag.x + diag.w / 2, diag.y + diag.h / 2, 1, nil)
local f1 = step(diag.x + diag.w / 2, diag.y + diag.h / 2, 0, nil)
assert(f1.viewMode == "diagnostics" and f1.panelMax > 0 and f1.panelScroll == f1.panelMax, "K66:diag-opens-at-bottom")
local midY = math.floor((f1.documentTop + f1.documentBottom) / 2)
local f = key({KEY_PGUP}, 300, midY)
assert(f.panelScroll < f.panelMax, "K66:diag-pageup-leaves-bottom")
local held = f.panelScroll
K65_PUSH("line appended while scrolled back")
f = step(300, midY, 0, nil)
assert(f.panelScroll == held, "K66:diag-keyboard-scroll-stops-following got " .. tostring(f.panelScroll) .. " held " .. tostring(held))
f = key({KEY_END}, 300, midY)
assert(f.panelScroll == f.panelMax, "K66:diag-end-reaches-bottom")
K65_PUSH("line appended at the bottom")
f = step(300, midY, 0, nil)
assert(f.panelScroll == f.panelMax, "K66:diag-end-resumes-following")
f = key({KEY_HOME}, 300, midY)
assert(f.panelScroll == 0, "K66:diag-home")
K65_PUSH("line appended at the top")
f = step(300, midY, 0, nil)
assert(f.panelScroll == 0, "K66:diag-home-does-not-follow")
""", internal))
    finally:
        shutil.rmtree(Path(internal).parent, ignore_errors=True)


def test_classic_setup_console_keyboard_line_page_home_end():
    src = SETUP_INT_LUA.read_text(encoding="utf-8")
    start = src.index("    local key = gfx.getchar()\n    if key == 43 or key == 61 then")
    end = src.index("    if key == -1 or (LINUX_SETUP.finalized and key == 27) then", start)
    segment = src[start:end]
    setm = _extract_lua_function(src, "setLinuxLogScrollManual(newScroll, totalLines, visibleLines, target)")
    adj = _extract_lua_function(src, "adjustLinuxLogScroll(delta, totalLines, visibleLines, target)")
    leave = _extract_lua_function(src, "leaveLinuxLiveFollowAfterKey(totalLines, visibleLines, target)")
    program = f"""
local function clamp(v, lo, hi) return math.max(lo, math.min(hi, v)) end
local function captureLinuxLogAnchor() return nil end
local fontScaleCalls = 0
local function adjustLinuxSetupFontScale() fontScaleCalls = fontScaleCalls + 1 end
local function resetLinuxSetupFontScale() fontScaleCalls = fontScaleCalls + 1 end
local LINUX_SETUP_FONT_SCALE_STEP = 0.1
local keyq = {{}}
gfx = {{ getchar = function() return table.remove(keyq, 1) or 0 end }}
LINUX_SETUP = {{ logScroll = 0, followTail = true, totalLogLines = 100, visibleLogLines = 20 }}
{setm}
{adj}
{leave}
local function key(code)
    keyq[#keyq + 1] = code
    local function seg()
{segment}
    end
    seg()
    return LINUX_SETUP.logScroll
end
assert(key({KEY_UP}) == 1, "K66:console-up-one-line got " .. tostring(LINUX_SETUP.logScroll))
-- a deliberate one-line Up must leave live-follow (the wheel tolerance of 2 lines would snap it back)
assert(LINUX_SETUP.followTail == false, "K66:console-one-line-up-leaves-live-follow")
assert(key({KEY_UP}) == 2, "K66:console-up-one-line-again")
assert(key({KEY_DOWN}) == 1, "K66:console-down-one-line")
assert(LINUX_SETUP.followTail == false, "K66:console-near-bottom-keyboard-position-kept")
assert(key({KEY_PGUP}) == 21, "K66:console-pageup-one-viewport got " .. tostring(LINUX_SETUP.logScroll))
assert(key({KEY_PGDN}) == 1, "K66:console-pagedown-one-viewport")
assert(key({KEY_DOWN}) == 0 and LINUX_SETUP.followTail == true, "K66:console-down-to-exact-bottom-resumes-follow")
key({KEY_UP})
assert(key({KEY_HOME}) == 80, "K66:console-home-oldest got " .. tostring(LINUX_SETUP.logScroll))
assert(key({KEY_UP}) == 80, "K66:console-top-boundary")
assert(key({KEY_END}) == 0 and LINUX_SETUP.followTail == true, "K66:console-end-resumes-live-follow")
assert(key({KEY_DOWN}) == 0, "K66:console-bottom-boundary")
-- unrelated keys neither scroll nor activate anything
local before = LINUX_SETUP.logScroll
key(13); key(97); key(9)
assert(LINUX_SETUP.logScroll == before, "K66:console-other-keys-not-scrolling")
print("PASS")
"""
    _run(program)


# ---------------------------------------------------------------------------
# Truthful model status wording
# ---------------------------------------------------------------------------

_STATUS_HELPERS = r"""
local R = UI_PROGRESS.resolveActiveModelInfo
local function res(o)
    o.trFn = trSafeValue
    o.workflowMode = o.workflowMode or "stems"; o.workflowSource = o.workflowSource or "normal"
    o.configuredModel = o.configuredModel or "htdemucs_ft"
    if o.started == nil then o.started = true end
    return R(o)
end
"""


def test_model_status_follows_only_evidence_the_ui_has():
    body = _STATUS_HELPERS + r"""
local counter = UI_PROGRESS.parseWorkCounter("Demucs segments 3/5 pass 1/1 (pass-local)")
-- nothing from the worker yet
local c = res{ rawStage = "Starting backend..." }
assert(c.state == "configured" and c.tooltip:find("^Configured model: "), "K66:status-configured")
-- the worker printed a model identifier (an echo of the request, BEFORE the model loads) -> only "reported"
local r = res{ rawStage = "Starting backend...", observedModel = "htdemucs_ft" }
assert(r.state == "reported" and r.tooltip:find("^Reported model: ") and not r.tooltip:find("Active"), "K66:status-reported-is-not-active")
-- the worker's own stage says a model is loading
local l = res{ rawStage = "Loading AI model...", observedModel = "htdemucs_ft" }
assert(l.state == "loading" and l.tooltip:find("^Loading model: "), "K66:status-loading")
-- measured work progress is the evidence for "active"
local a = res{ rawStage = "Separating", observedModel = "htdemucs_ft", counter = counter }
assert(a.state == "active" and a.tooltip:find("^Active model: "), "K66:status-active-needs-progress-evidence")
-- progress evidence wins over a stale loading line; identity text is unchanged
assert(a.full:find("htdemucs_ft - Best quality", 1, true), "K66:tooltip-full-model-text-preserved")
-- startup failure / cancel / done WITHOUT progress evidence never claims an active model
for _, extra in ipairs({ { done = true }, { done = true, observedModel = "htdemucs_ft" }, { done = true, started = true, rawStage = "Starting backend..." } }) do
    extra.rawStage = extra.rawStage or "Starting backend..."
    local f = res(extra)
    assert(f.state ~= "active" and not f.tooltip:find("Active model", 1, true), "K66:failed-startup-not-active state=" .. tostring(f.state))
end
-- a job that never started stays configured even with a stale observed model cleared
local q = res{ started = false }
assert(q.state == "configured", "K66:queued-job-configured")
-- stage-specific identity is preserved: Kit Split stage 1 vs stage 2, De-Reverb stage 1 vs stage 2
local ks1 = res{ workflowMode = "drumkit", workflowSource = "dks_extract", requestedStage2Model = DKS_WORKFLOW.DIRECT_DKS_MODEL, stageIndex = 1, rawStage = "Stage 1/2 - Extracting drums", counter = counter, observedModel = "MDX23C-DrumSep-aufr33-jarredou.ckpt" }
assert(ks1.label == "htdemucs_ft" and ks1.state == "active", "K66:kit-split-stage1-identity-preserved")
local ks2 = res{ workflowMode = "drumkit", workflowSource = "dks_extract", requestedStage2Model = DKS_WORKFLOW.DIRECT_DKS_MODEL, stageIndex = 2, rawStage = "DrumSep batches 2/9", counter = UI_PROGRESS.parseWorkCounter("DrumSep batches 2/9"), observedModel = "MDX23C-DrumSep-aufr33-jarredou.ckpt" }
assert(ks2.label == "DrumSep" and ks2.state == "active", "K66:kit-split-stage2-identity-preserved")
-- Vocals HQ / Vocal De-Reverb emit no identifier: neutral "Configured" until progress evidence exists
local vh = res{ workflowMode = "vocals_hq", rawStage = "Starting backend..." }
assert(vh.state == "configured", "K66:vocals-hq-neutral-without-confirmation")
local vd = res{ workflowMode = "vocal_dereverb", stageIndex = 2, rawStage = "Stage 2/2 - De-Reverb" }
assert(vd.state == "configured" and vd.label:find("FoxJoy", 1, true), "K66:vocal-dereverb-stage-identity-neutral-status")
"""
    _run(_build_render_harness(body))


@pytest.mark.parametrize("lang,expected", [
    ("nl", {"configured": "Geconfigureerd model", "reported": "Gemeld model", "loading": "Model laden", "active": "Actief model"}),
    ("de", {"configured": "Konfiguriertes Modell", "reported": "Gemeldetes Modell", "loading": "Modell wird geladen", "active": "Aktives Modell"}),
    ("en", {"configured": "Configured model", "reported": "Reported model", "loading": "Loading model", "active": "Active model"}),
])
def test_model_status_wording_is_localized_for_every_state(lang, expected):
    body = _STATUS_HELPERS + f"""
SETTINGS.language = "{lang}"
local counter = UI_PROGRESS.parseWorkCounter("Demucs segments 3/5 pass 1/1 (pass-local)")
local cases = {{
    configured = res{{ rawStage = "Starting backend..." }},
    reported = res{{ rawStage = "Starting backend...", observedModel = "htdemucs_ft" }},
    loading = res{{ rawStage = "Loading AI model...", observedModel = "htdemucs_ft" }},
    active = res{{ rawStage = "Separating", observedModel = "htdemucs_ft", counter = counter }},
}}
""" + "".join(
        f'assert(cases.{state}.tooltip:find("^{text}: ", 1, false), "K66:status-localized-{lang}-{state} got " .. cases.{state}.tooltip)\n'
        for state, text in expected.items()
    )
    _run(_build_render_harness(body))


def test_status_language_keys_exist_in_en_nl_de_with_parity():
    keys = ["progress_model_active", "progress_model_configured", "progress_model_reported", "progress_model_loading"]
    for lang_file in (ROOT / "scripts/reaper/i18n/languages.lua", ROOT / "i18n/languages.lua"):
        text = lang_file.read_text(encoding="utf-8")
        for key in keys:
            assert len(re.findall(rf"^\s+{key} = \"[^\"]+\",", text, re.M)) == 3, (lang_file.name, key)
    assert (ROOT / "scripts/reaper/i18n/languages.lua").read_bytes() == (ROOT / "i18n/languages.lua").read_bytes()
    text = (ROOT / "scripts/reaper/i18n/languages.lua").read_text(encoding="utf-8")
    for key in ("progress_model_reported", "progress_model_loading"):
        values = re.findall(rf"^\s+{key} = \"([^\"]+)\",", text, re.M)
        assert len(set(values)) == 3, (key, values)  # EN/NL/DE are all different strings


def test_failed_startup_job_tooltip_in_the_queue_never_says_active():
    body = r"""
local function job(i, extra)
    local j = { index = i, trackName = "Track " .. i, audioDuration = 10, startTime = 9900, workflowMode = "stems", workflowSource = "normal",
        model = "htdemucs_ft", rawStage = "Starting backend...", stage = "Starting backend..." }
    for k, v in pairs(extra) do j[k] = v end
    return j
end
multiTrackQueue = { active = true, workflowMode = "stems", workflowSource = "normal", globalStartTime = 9900, elapsedStartedAt = 90, jobs = {
    job(1, { done = true, workerFailed = true, observedModel = "htdemucs_ft" }),
    job(2, { done = true, observedModel = "htdemucs_ft" }),
    job(3, { startTime = nil }),
} }
local items = renderMulti(1, 1)
local labels = {}
for _, it in ipairs(items) do if it.s == "htdemucs_ft" then labels[#labels + 1] = it end end
assert(#labels == 3, "K66:queue-labels-visible-for-failed-cancelled-queued got " .. #labels)
table.sort(labels, function(a, b) return a.y < b.y end)
for i = 1, 3 do
    local _, tips = renderMulti(labels[i].x + labels[i].w / 2, labels[i].y + 3)
    assert(#tips == 1 and not tips[1]:find("Active model", 1, true), "K66:failed-startup-not-active-in-queue row " .. i .. ": " .. tostring(tips[1]))
end
local _, t1 = renderMulti(labels[1].x + 2, labels[1].y + 3)
assert(t1[1]:find("Reported model", 1, true), "K66:failed-job-with-reported-model-is-reported")
local _, t3 = renderMulti(labels[3].x + 2, labels[3].y + 3)
assert(t3[1]:find("Configured model", 1, true), "K66:queued-job-is-configured")
"""
    _run(_build_render_harness(body))
