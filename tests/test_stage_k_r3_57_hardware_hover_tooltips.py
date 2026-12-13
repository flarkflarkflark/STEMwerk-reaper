import re
import shutil
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
UI_DRAW_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_UI_Draw.lua"
PROGRESS_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_Progress_Render.lua"
MAIN_LUA = REPO_ROOT / "scripts" / "reaper" / "STEMwerk.lua"

LUA = shutil.which("lua5.4") or shutil.which("lua")
LUAC = shutil.which("luac")


def _run_lua(script: str) -> str:
    if not LUA:
        pytest.skip("lua5.4 / lua not available")
    completed = subprocess.run(
        [LUA, "-"], input=script, text=True, capture_output=True, timeout=20
    )
    assert completed.returncode == 0, (
        f"lua failed (rc={completed.returncode})\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    return completed.stdout.strip()


def _extract_lua_function(source: str, signature: str) -> str:
    start = source.index(signature)
    lines = source[start:].splitlines(keepends=True)
    depth = 0
    out = []
    for line in lines:
        out.append(line)
        stripped = re.sub(r"--.*$", "", line)
        depth += len(re.findall(r"\b(function|if|for|while|repeat)\b", stripped))
        depth -= len(re.findall(r"\b(end|until)\b", stripped))
        if depth == 0:
            break
    return "".join(out)


def test_footer_hover_segments_wrapped_and_settings_guard():
    script = f"""
local drawn = {{}}
gfx = {{
    x = 0, y = 0, texth = 14,
    measurestr = function(s) return #tostring(s or "") * 7 end,
    drawstr = function(s) drawn[#drawn + 1] = {{ x = gfx.x, y = gfx.y, s = tostring(s) }} end,
    setfont = function() end,
}}
SETTINGS = {{ tooltips = true }}
local ui = dofile({str(UI_DRAW_LUA)!r})

-- 1. Backward compatibility of _wrapTextToWidth
local word = "Supercalifragilisticexpialidocious"
assert(table.concat(ui._wrapTextToWidth(word, 88, true)) == word)

-- 2. Single-line left parts: hover on hardware hits, adjacent & leave miss
local fullCpu = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"
local leftParts = {{
    {{ text = "Time: 4:07" }},
    {{ text = "Fast" }},
    {{ text = "Parallel cap 2" }},
    {{ text = "CPU · AMD Ryzen 7 7840HS", tip = fullCpu }},
}}
local row = ui.measureFooterRow(leftParts, "Track 1 | Cancel", 820, 12)
assert(#row.left == 1, "expected single line at 820px")

-- Find rendered x of hardware segment
local hwOffset = (#"Time: 4:07 | Fast | Parallel cap 2 | ") * 7
gfx.mouse_x = 14 + hwOffset + 20
gfx.mouse_y = 553 + 4
local tip = ui.drawFooterRow(row, 14, 553, 820)
assert(tip == fullCpu, "expected fullCpu on hardware hover, got " .. tostring(tip))

-- Adjacent part ("Time: 4:07") must NOT trigger hardware tooltip
gfx.mouse_x = 14 + 10
gfx.mouse_y = 553 + 4
local adjTip = ui.drawFooterRow(row, 14, 553, 820)
assert(adjTip == nil, "expected nil on adjacent part, got " .. tostring(adjTip))

-- Mouse leave must clear tooltip
gfx.mouse_x = 1
gfx.mouse_y = 10
local leaveTip = ui.drawFooterRow(row, 14, 553, 820)
assert(leaveTip == nil, "expected nil on mouse leave, got " .. tostring(leaveTip))

-- 3. Wrapped narrow row (400px, PS-scaled texth=18): hardware wraps to line 2+
gfx.texth = 18
local wrappedRow = ui.measureFooterRow(leftParts, "Cancel", 400, 12)
assert(#wrappedRow.left >= 2, "expected wrapped footer at 400px")
local hwLineIdx
for i, line in ipairs(wrappedRow.left) do
    if line:find("7840HS", 1, true) then hwLineIdx = i; break end
end
assert(hwLineIdx and hwLineIdx >= 2, "expected hardware on line 2+")

-- Hover on line 1 ("Time: 4:07") must miss
gfx.mouse_x = 20
gfx.mouse_y = 300 + 5
assert(ui.drawFooterRow(wrappedRow, 10, 300, 400) == nil)

-- Hover on hardware line at the hardware segment x must hit
local hwLine = wrappedRow.left[hwLineIdx]
local prefixLen = 0
local pos = hwLine:find("CPU", 1, true) or hwLine:find("7840HS", 1, true)
if pos and pos > 1 then prefixLen = (pos - 1) * 7 end
gfx.mouse_x = 10 + prefixLen + 10
gfx.mouse_y = 300 + (hwLineIdx - 1) * 18 + 5
assert(ui.drawFooterRow(wrappedRow, 10, 300, 400) == fullCpu)

-- 4. Right-aligned column hover (Single-Track summaryRight) with GPU name
local fullGpu = "AMD Radeon RX 9070 XT"
local stRow = ui.measureFooterRow("Stage 1/2 · Vocals HQ", {{ {{ text = "ROCm · RX 9070 XT", tip = fullGpu }} }}, 820, 12)
local rLine = stRow.right[1]
local rX = 14 + 820 - #rLine * 7
gfx.mouse_x = rX + 20
gfx.mouse_y = 570 + 5
assert(ui.drawFooterRow(stRow, 14, 570, 820) == fullGpu)

-- 5. SETTINGS.tooltips == false suppresses hover
SETTINGS.tooltips = false
assert(ui.drawFooterRow(stRow, 14, 570, 820) == nil)

-- 6. gfx stub without mouse_x / mouse_y must not error
SETTINGS.tooltips = true
gfx.mouse_x = nil
gfx.mouse_y = nil
assert(ui.drawFooterRow(stRow, 14, 570, 820) == nil)

print("OK")
"""
    assert _run_lua(script) == "OK"


def test_format_processing_hardware_summary_returns_full_name():
    script = f"""
local pr = dofile({str(PROGRESS_LUA)!r})
local compact, full = pr.formatProcessingHardwareSummary({{
    runtimeSelected = "cpu",
    cpuDeviceName = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics",
    sanitizeMethodFn = function(v) return v == "cpu" and "CPU" or v end,
    formatHardwareNameFn = function(v)
        return tostring(v):gsub("%s+w/.*$", "")
    end,
}})
assert(compact == "CPU · AMD Ryzen 7 7840HS", "got " .. tostring(compact))
assert(full == "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics", "got " .. tostring(full))

local gCompact, gFull = pr.formatProcessingHardwareSummary({{
    runtimeSelected = "rocm",
    deviceName = "AMD Radeon RX 9070",
    formatHardwareNameFn = function(v)
        return tostring(v):gsub("^AMD%s+Radeon%s+", "")
    end,
}})
assert(gCompact == "rocm · RX 9070", "got " .. tostring(gCompact))
assert(gFull == "AMD Radeon RX 9070", "got " .. tostring(gFull))
print("OK")
"""
    assert _run_lua(script) == "OK"


def test_lua_compiler_and_call_count_budgets():
    if not LUAC:
        pytest.skip("luac not available")
    source = MAIN_LUA.read_text(encoding="utf-8")
    top_locals = sum(1 for line in source.splitlines() if line.startswith("local "))
    assert top_locals <= 199, f"top-level local count {top_locals} > 199"

    mt_fn = _extract_lua_function(source, "function drawMultiTrackProgressWindow()")
    assert mt_fn.count("UI_DRAW.measureFooterRow(") == 2
    assert mt_fn.count("UI_DRAW.drawFooterRow(") == 2

    res = subprocess.run([LUAC, "-l", "-p", str(MAIN_LUA)], text=True, capture_output=True, timeout=20)
    assert res.returncode == 0, res.stderr
    main_match = re.search(r"main <[^>]+>.*\n0\+ params, (\d+) slots", res.stdout)
    assert main_match and int(main_match.group(1)) <= 205, f"main slots: {main_match and main_match.group(1)}"
    mt_match = re.search(r"(\d+) slots, 28 upvalues", res.stdout)
    assert mt_match and int(mt_match.group(1)) <= 151, f"drawMultiTrackProgressWindow slots: {mt_match and mt_match.group(1)}"
