import shutil
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
UI_DRAW_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_UI_Draw.lua"
PROGRESS_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_Progress_Render.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua")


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


def test_format_progress_job_label_unicode_and_narrow_cases():
    script = f"""
-- Approximate real glyph widths: ASCII=7, combining=0, CJK/Cyrillic/emoji=14
local function measure(s)
    if not utf8.len(s) then return #s * 7 end
    local w = 0
    for _, cp in utf8.codes(s) do
        if (cp >= 0x0300 and cp <= 0x036F) or cp == 0x200D or (cp >= 0xFE00 and cp <= 0xFE0F) then
            w = w + 0
        elseif cp > 0x2E80 then
            w = w + 14
        elseif cp > 0x7F then
            w = w + 8
        else
            w = w + 7
        end
    end
    return w
end
gfx = {{ measurestr = measure }}
function T() return nil end
local pr = dofile({str(PROGRESS_LUA)!r})

local cases = {{
    "Plain ASCII very long track name for separation",
    "Zang – café crème ïn België en München Straße ß",
    "Вокал основной дубль номер два длинный",
    "日本語のボーカルトラック名前テスト用の長い名前",
    "中文人声分轨测试非常长的轨道名称",
    "Cafe\\u{{0301}} e\\u{{0301}} combining marks \\u{{1F3A4}} \\u{{1F468}}\\u{{200D}}\\u{{1F469}}\\u{{200D}}\\u{{1F467}} \\u{{1F1F3}}\\u{{1F1F1}}",
    "Mix: 日本語 + Müller + Вокал + \\u{{1F941}} drums",
    "",
}}

-- Test normal, medium, narrow, and extremely narrow widths
for _, name in ipairs(cases) do
    for _, avail in ipairs({{ 400, 220, 150, 95, 50, 20, 4 }}) do
        local label, tip = pr.formatProgressJobLabel({{ index = 1, trackName = name, jobId = "item_1", audioDuration = 19.0 }}, avail)
        assert(utf8.len(label) ~= nil, "invalid utf8 in label for " .. name .. " at " .. avail)
        assert(measure(label) <= avail, "oversized label (" .. measure(label) .. " > " .. avail .. ") for " .. name)
        if tip ~= nil then
            assert(utf8.len(tip) ~= nil, "invalid utf8 in tooltip")
            assert(tip:find("01", 1, true) and tip:find("19.0", 1, true), "tooltip missing identity/duration: " .. tip)
        end
    end
end

-- Combining mark must not be detached from its base character
local comb = "e\\u{{0301}}e\\u{{0301}}e\\u{{0301}}e\\u{{0301}}e\\u{{0301}}e\\u{{0301}}e\\u{{0301}}e\\u{{0301}}"
local combLabel, combTip = pr.formatProgressJobLabel({{ index = 2, trackName = comb, audioDuration = 12.5 }}, 110)
assert(utf8.len(combLabel) ~= nil)
assert(combTip ~= nil)
-- Ensure no dangling combining mark right before ".."
local beforeEll = combLabel:match("^(.-)%.%.")
if beforeEll and #beforeEll > 0 then
    local lastCp
    for _, cp in utf8.codes(beforeEll) do lastCp = cp end
    assert(lastCp == 0x0301 or lastCp == 0x20 or lastCp == 0xB7, "split combining cluster: " .. combLabel)
end

-- ZWJ emoji must not be split mid-sequence
local zwj = "\\u{{1F468}}\\u{{200D}}\\u{{1F469}}\\u{{200D}}\\u{{1F467}} \\u{{1F468}}\\u{{200D}}\\u{{1F469}}\\u{{200D}}\\u{{1F467}} \\u{{1F468}}\\u{{200D}}\\u{{1F469}}\\u{{200D}}\\u{{1F467}}"
local zwjLabel, _ = pr.formatProgressJobLabel({{ index = 3, trackName = zwj, audioDuration = 8.0 }}, 145)
assert(utf8.len(zwjLabel) ~= nil)
assert(not zwjLabel:find("\\u{{200D}}%.%."), "dangling ZWJ before ellipsis")

-- Malformed UTF-8 must not throw and must return valid UTF-8
local malformed = string.char(0xFF, 0xFE) .. "Track_" .. string.char(0xE3, 0x81) .. "_end"
local mLabel, mTip = pr.formatProgressJobLabel({{ index = 4, trackName = malformed, audioDuration = 5.0 }}, 120)
assert(utf8.len(mLabel) ~= nil, "malformed input produced invalid UTF-8 label")
assert(mTip == nil or utf8.len(mTip) ~= nil, "malformed input produced invalid UTF-8 tooltip")

-- Duplicate track names with equal and unequal durations remain distinguishable
local d1 = pr.formatProgressJobLabel({{ index = 1, trackName = "Duplicate Track Name Long", audioDuration = 19.0 }}, 180)
local d2 = pr.formatProgressJobLabel({{ index = 2, trackName = "Duplicate Track Name Long", audioDuration = 19.0 }}, 180)
local d3 = pr.formatProgressJobLabel({{ index = 3, trackName = "Duplicate Track Name Long", audioDuration = 24.5 }}, 180)
assert(d1 ~= d2 and d2 ~= d3)
assert(d1:find("^01") and d2:find("^02") and d3:find("^03"))
assert(d1:find("19%.0") and d3:find("24%.5"))

-- Extremely narrow: omits duration first, then falls back to job number, then ""
local narrow1 = pr.formatProgressJobLabel({{ index = 7, trackName = "Very Long Track", audioDuration = 19.0 }}, 65)
assert(narrow1:find("^07") and measure(narrow1) <= 65)
local narrow2 = pr.formatProgressJobLabel({{ index = 7, trackName = "Very Long Track", audioDuration = 19.0 }}, 18)
assert(narrow2 == "07", "expected '07', got " .. tostring(narrow2))
local narrow3 = pr.formatProgressJobLabel({{ index = 7, trackName = "Very Long Track", audioDuration = 19.0 }}, 2)
assert(narrow3 == "", "expected empty at 2px, got " .. tostring(narrow3))

print("OK")
"""
    assert _run_lua(script) == "OK"


def test_ui_draw_fit_text_and_terminal_clamp_utf8_safe():
    script = f"""
gfx = {{
    measurestr = function(s)
        local n = utf8.len(s)
        return (n or #s) * 7
    end,
    setfont = function() end,
}}
local ui = dofile({str(UI_DRAW_LUA)!r})

-- fitTextToBox with Japanese + malformed UTF-8
local jp = "日本語のボーカルトラック名前テスト用の長い名前"
local fitted, tw = ui.fitTextToBox(jp, 70, 12, 10)
assert(utf8.len(fitted) ~= nil, "fitTextToBox produced invalid UTF-8")
assert(tw <= 70, "fitTextToBox exceeded width: " .. tostring(tw))

local bad = "abc" .. string.char(0xC3) .. "defghijklmnop"
local fittedBad = ui.fitTextToBox(bad, 49, 12, 10)
assert(utf8.len(fittedBad) ~= nil, "fitTextToBox on malformed UTF-8 produced invalid UTF-8")

-- truncateUtf8Chars for terminal clamping (80 and 100)
local longJp = string.rep("あ", 95)
local clamped = ui.truncateUtf8Chars(longJp, 80, "..")
assert(utf8.len(clamped) == 80, "expected 80 chars, got " .. tostring(utf8.len(clamped)))
assert(clamped:sub(-2) == "..")

local shortStr = "short line"
assert(ui.truncateUtf8Chars(shortStr, 80, "..") == shortStr)

print("OK")
"""
    assert _run_lua(script) == "OK"
