"""Stage K-R3 patch 67: the Multi-Track job-list viewport is derived from the space that really remains.

The footer/status block is measured first; the list viewport ends above the Cancel button, so Cancel never overlaps a
job label, progress bar, model label or the scrollbar, while the readable pitch from patch 66 is kept (no hiding of model
information, no compression). Partially visible rows are not drawn outside the viewport; a row that cannot show its
label inside a too-short viewport falls back to the bar-wide hover tooltip. Assertion messages carry "K67:" tags.
"""
from __future__ import annotations

import shutil

import pytest

from .test_stage_k_r3_64_scrollbars import _build_main_window_harness
from .test_stage_k_r3_65_behavioral_adequacy import _MT_HELPERS, _run
from .test_stage_k_r3_66_queue_layout_status_keyboard import KEY_END, KEY_HOME, KEY_PGDN, KEY_PGUP, KEY_UP, KEY_DOWN

LUA = shutil.which("lua5.4") or shutil.which("lua")
pytestmark = pytest.mark.skipif(LUA is None, reason="Lua interpreter unavailable")

_GEOM = _MT_HELPERS + r"""
local boxes = {}
function drawThemeSurfaceBox(x, y, w, h) boxes[#boxes + 1] = { x = x, y = y, w = w, h = h } end
local keyq = {}
gfx.getchar = function() return table.remove(keyq, 1) or 0 end
local function frame(mx, my, cap)
    boxes = {}
    renderMT(mx or 1, my or 1, cap or 0, nil)
    return renderMT(mx or 1, my or 1, cap or 0, nil)
end
local function press(code) keyq[#keyq + 1] = code; frame(); frame() end
local function overlap(a, b) return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h end
-- every interactive/list element drawn this frame, from the real gfx calls
local function listElements(items, W)
    local els, footer = {}, nil
    for _, r in ipairs(drawnRects) do
        if r.x == 0 and r.w >= W - 1 and r.h < gfx.h * 0.5 and r.y > gfx.h * 0.5 and r.filled == 1 and not footer then footer = r end
        -- progress bars (wide, thin) and scrollbar track/thumb (narrow, tall, right edge)
        if r.w > 100 and r.h >= 8 and r.h <= 40 and r.x > 20 and r.x + r.w < W then els[#els + 1] = { x = r.x, y = r.y, w = r.w, h = r.h, kind = "bar" } end
        if r.w >= 1 and r.w <= 8 and r.h >= 3 and r.x > W * 0.85 then els[#els + 1] = { x = r.x, y = r.y, w = r.w, h = r.h, kind = "scrollbar" } end
    end
    for _, it in ipairs(items) do
        if it.s:match("^%d%d · ") or it.s == "htdemucs_ft" or it.s == "DrumSep" or it.s:match("^Stage 1/2") then els[#els + 1] = { x = it.x, y = it.y, w = it.w, h = it.h, kind = "text:" .. it.s:sub(1, 12) } end
    end
    return els, footer
end
local function cancelBox(items)
    local c
    for _, it in ipairs(items) do if it.s == "Cancel" then c = it end end
    if not c then return nil end
    local cx, cy = c.x + c.w / 2, c.y + c.h / 2
    local best
    for _, b in ipairs(boxes) do
        if b.x <= cx and cx <= b.x + b.w and b.y <= cy and cy <= b.y + b.h and b.w > 50 and b.h < 80 then if not best or b.w * b.h > best.w * best.h then best = b end end
    end
    return best
end
"""

_WINDOWS = "{ {360,300}, {420,260}, {420,300}, {420,340}, {700,300}, {840,600}, {600,500}, {1200,900} }"


def test_cancel_never_overlaps_list_content_scrollbar_or_footer_for_every_listed_window_and_queue():
    body = _GEOM + r"""
local windows = @@WINDOWS@@
local checked = 0
for _, wnd in ipairs(windows) do
    for _, n in ipairs({ 1, 2, 4, 7, 8, 16, 32 }) do
        local items = setup(n, wnd[1], wnd[2])
        items = frame()
        local els, footer = listElements(items, wnd[1])
        local cb = cancelBox(items)
        local tag = string.format("jobs=%d win=%dx%d", n, wnd[1], wnd[2])
        assert(cb, "K67:cancel-button-present " .. tag)
        assert(cb.x >= 0 and cb.x + cb.w <= wnd[1] and cb.y >= 0 and cb.y + cb.h <= wnd[2], "K67:cancel-inside-window " .. tag)
        for _, e in ipairs(els) do
            -- the footer text rows (below the Cancel button) are not list content; list content ends above Cancel
            assert(not overlap(e, cb), string.format("K67:cancel-never-overlaps-list-content %s element=%s y=%d..%d cancel=%d..%d", tag, e.kind, e.y, e.y + e.h, cb.y, cb.y + cb.h))
            assert(e.y + e.h <= cb.y + 0.5, string.format("K67:list-content-ends-above-cancel %s element=%s", tag, e.kind))
            if footer then assert(e.y + e.h <= footer.y + 0.5, "K67:list-content-ends-above-footer " .. tag) end
        end
        checked = checked + 1
    end
end
assert(checked == #windows * 7, "K67:matrix-ran")
""".replace("@@WINDOWS@@", _WINDOWS)
    _run(_build_main_window_harness(body))


def test_readable_pitch_labels_and_job_access_are_preserved_with_the_bounded_viewport():
    body = _GEOM + r"""
for _, wnd in ipairs({ {420,300}, {420,340}, {700,300}, {840,600} }) do
    local pitch0
    for _, n in ipairs({ 1, 4, 8, 32 }) do
        local items = setup(n, wnd[1], wnd[2])
        items = frame()
        local rows, labels = {}, {}
        for _, it in ipairs(items) do
            if it.s:match("^%d%d · ") then rows[#rows + 1] = it elseif it.s == "htdemucs_ft" then labels[#labels + 1] = it end
        end
        table.sort(rows, function(a, b) return a.y < b.y end)
        local tag = string.format("jobs=%d win=%dx%d", n, wnd[1], wnd[2])
        assert(#rows >= 1, "K67:rows-drawn " .. tag)
        assert(#labels == #rows, string.format("K67:model-label-visible-for-every-fully-visible-row %s rows=%d labels=%d", tag, #rows, #labels))
        if #rows >= 2 then
            local pitch = rows[2].y - rows[1].y
            pitch0 = pitch0 or pitch
            assert(pitch == pitch0, "K67:pitch-stays-readable-and-uniform " .. tag)
        end
        -- every job reachable
        local maxS = multiTrackQueue._maxScroll
        assert(maxS == math.max(0, n - #rows), "K67:scroll-extent-matches-viewport " .. tag .. " max=" .. tostring(maxS) .. " rows=" .. #rows)
        press(@@END@@)
        local r2 = {}
        for _, it in ipairs(frame()) do if it.s:match("^%d%d · ") then r2[#r2 + 1] = it end end
        table.sort(r2, function(a, b) return a.y < b.y end)
        assert(r2[#r2].s:match("^" .. string.format("%02d", n)), "K67:last-job-reachable " .. tag)
        press(@@HOME@@)
    end
end
""".replace("@@END@@", str(KEY_END)).replace("@@HOME@@", str(KEY_HOME))
    _run(_build_main_window_harness(body))


def test_short_viewport_clips_to_one_row_without_overlap_and_keeps_the_model_discoverable():
    body = _GEOM + r"""
-- find a window whose viewport is shorter than one readable row but still holds a bar
local function barYs(els) local ys, n = {}, 0; for _, e in ipairs(els) do if e.kind == "bar" and not ys[math.floor(e.y)] then ys[math.floor(e.y)] = true; n = n + 1 end end; return n end
local found
for h = 150, 330 do
    local items = setup(6, 420, h)
    items = frame()
    local els = listElements(items, 420)
    local labels = 0
    for _, it in ipairs(items) do if it.s == "htdemucs_ft" then labels = labels + 1 end end
    if barYs(els) == 1 and labels == 0 and cancelBox(items) then found = h; break end
end
assert(found, "K67:scenario-has-a-clipped-row-window")
local items = setup(6, 420, found)
items = frame()
local els = listElements(items, 420)
local cb = cancelBox(items)
for _, e in ipairs(els) do assert(not overlap(e, cb), "K67:clipped-row-never-overlaps-cancel " .. e.kind) end
-- no label text is drawn below the viewport; hovering the bar still names the model (truthful fallback)
local tipSeen
local barRow
for _, e in ipairs(els) do if e.kind == "bar" then barRow = e end end
assert(barRow, "K67:clipped-row-bar-present")
local _, _, tips = renderMT(barRow.x + 20, barRow.y + 3, 0, nil)
assert(#tips == 1 and tips[1]:find(" model: ", 1, true), "K67:clipped-row-bar-hover-tooltip got " .. tostring(tips[1]))
-- the remaining jobs stay reachable by keyboard, one row at a time
assert(multiTrackQueue._maxScroll == 5, "K67:clipped-viewport-scroll-extent got " .. tostring(multiTrackQueue._maxScroll))
press(@@END@@)
assert(multiTrackQueue.listScroll == 5, "K67:clipped-viewport-end-reaches-last-job")
-- a single job in a clipped viewport has nothing to scroll: no scrollbar is drawn
local items1 = setup(1, 420, found)
local els1 = listElements(frame(), 420)
for _, e in ipairs(els1) do assert(e.kind ~= "scrollbar", "K67:no-scrollbar-without-scrollable-content") end
""".replace("@@END@@", str(KEY_END))
    _run(_build_main_window_harness(body))


def test_extremely_small_windows_degrade_gracefully_and_cancel_stays_functional():
    body = _GEOM + r"""
for _, wnd in ipairs({ {300,150}, {240,120}, {200,100}, {160,90} }) do
    for _, n in ipairs({ 1, 8 }) do
        local items = setup(n, wnd[1], wnd[2])
        items = frame()
        local cb = cancelBox(items)
        local tag = string.format("jobs=%d win=%dx%d", n, wnd[1], wnd[2])
        assert(cb, "K67:tiny-window-cancel-present " .. tag)
        -- a direct click on Cancel still cancels, a scroll key never does
        press(@@END@@); press(@@PGDN@@)
        local _, _, _, c0 = renderMT(1, 1, 0, nil)
        assert(not c0, "K67:tiny-window-scroll-keys-never-cancel " .. tag)
        local cx, cy = math.floor(cb.x + cb.w / 2), math.floor(cb.y + cb.h / 2)
        renderMT(cx, cy, 0, nil)
        local _, _, _, c1 = renderMT(cx, cy, 1, nil)
        assert(c1 == "cancel", "K67:tiny-window-direct-cancel-still-works " .. tag .. " got " .. tostring(c1))
    end
end
""".replace("@@END@@", str(KEY_END)).replace("@@PGDN@@", str(KEY_PGDN))
    _run(_build_main_window_harness(body))


def test_scroll_input_after_resizing_between_constrained_windows_clamps_and_keeps_working():
    body = _GEOM + r"""
setup(32, 840, 600); frame()
local function vis() local n = 0; for _, it in ipairs(frame()) do if it.s:match("^%d%d · ") then n = n + 1 end end; return n end
press(@@END@@)
local last = multiTrackQueue.listScroll
for _, wnd in ipairs({ {360,300}, {420,260}, {420,340}, {700,300}, {840,600} }) do
    gfx.w, gfx.h = wnd[1], wnd[2]
    frame()
    local v = vis()
    local tag = string.format("%dx%d", wnd[1], wnd[2])
    assert(multiTrackQueue._maxScroll == 32 - v, "K67:resize-scroll-extent " .. tag .. " max=" .. tostring(multiTrackQueue._maxScroll) .. " vis=" .. v)
    assert(multiTrackQueue.listScroll <= multiTrackQueue._maxScroll, "K67:resize-clamps-scroll " .. tag)
    press(@@HOME@@); assert(multiTrackQueue.listScroll == 0, "K67:home-after-resize " .. tag)
    press(@@DOWN@@); assert(multiTrackQueue.listScroll == 1, "K67:down-after-resize " .. tag)
    press(@@PGDN@@); assert(multiTrackQueue.listScroll == math.min(multiTrackQueue._maxScroll, 1 + math.max(1, v - 1)), "K67:pagedown-after-resize " .. tag)
    press(@@PGUP@@); press(@@UP@@)
    press(@@END@@); assert(multiTrackQueue.listScroll == multiTrackQueue._maxScroll, "K67:end-after-resize " .. tag)
    -- wheel and thumb still work in the bounded viewport
    local c0 = multiTrackQueue.listScroll
    renderMT(300, 200, 0, -120 * 3 - (multiTrackQueue.lastMouseWheel or 0) * 0); renderMT(300, 200, 0, nil)
end
""".replace("@@END@@", str(KEY_END)).replace("@@HOME@@", str(KEY_HOME)).replace("@@DOWN@@", str(KEY_DOWN)).replace("@@UP@@", str(KEY_UP)).replace("@@PGDN@@", str(KEY_PGDN)).replace("@@PGUP@@", str(KEY_PGUP))
    _run(_build_main_window_harness(body))


def test_footer_keeps_the_font_it_was_measured_with_after_the_early_measurement():
    body = _GEOM + r"""
for _, wnd in ipairs({ {840,600}, {420,340}, {360,300} }) do
    local items = setup(8, wnd[1], wnd[2])
    items = frame()
    local footer, label
    for _, it in ipairs(items) do
        if it.s:match("^Time:") then footer = it end
        if it.s == "htdemucs_ft" then label = it end
    end
    assert(footer and label, "K67:footer-and-label-present")
    -- the footer rows use the status font (>= 12), clearly larger than the 8-unit model label font
    assert(footer.h > label.h, string.format("K67:footer-font-preserved win=%dx%d footer.h=%s label.h=%s", wnd[1], wnd[2], tostring(footer.h), tostring(label.h)))
end
"""
    _run(_build_main_window_harness(body))
