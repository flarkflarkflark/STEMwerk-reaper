"""The Help window: same text in both modes, nothing outside its place (28 Dec 2026).

Before 2.4 the visual mode drew text under the Back button, over the next step and off both sides
of the window. The real module is run here with a gfx stand-in that measures text.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
LUA = shutil.which("lua5.4") or shutil.which("lua")
pytestmark = pytest.mark.skipif(LUA is None, reason="needs Lua")

HARNESS = r"""
local dir, lang = "%(reaper)s/", "%(lang)s"
local languages = dofile(dir .. "i18n/languages.lua")
local words = languages[lang]
local missing = {}
local function T(key)
    if words[key] == nil then missing[#missing + 1] = key end
    return words[key] or key
end
local size, box = 10, nil
local bad = {}
local function inside(x, y, w, h)
    if x < box.x - 1 or x + w > box.x + box.w + 1 then bad[#bad + 1] = "x " .. x .. "+" .. w end
    if y < box.y - 1 or y + h > box.y + box.h + 1 then bad[#bad + 1] = "y " .. y .. "+" .. h end
end
drawn = {}
gfx = { x = 0, y = 0, texth = 10, a = 1, set = function() end, line = function() end,
    loadimg = function(slot) return slot end,
    setfont = function(_, _, s) size = s gfx.texth = s end,
    measurestr = function(s) return math.floor((utf8.len(s) or #s) * size * 0.5) end,
    drawstr = function(s) inside(gfx.x, gfx.y, gfx.measurestr(s), size) drawn[#drawn + 1] = s end,
    rect = function(x, y, w, h) inside(x, y, w, h) end,
    circle = function(x, y, r) end,
    blit = function(_, _, _, _, _, _, _, x, y, w, h) inside(x, y, w, h) end }
reaper = {}
local HELP = dofile(dir .. "_internal/STEMwerk_UI_Help.lua")
local style = { text = {1,1,1}, dim = {1,1,1}, accent = {1,1,1}, link = {1,1,1}, border = {1,1,1}, dark = true }
%(body)s
"""


def run(lang, body):
    script = HARNESS % {"reaper": REAPER.as_posix(), "lang": lang, "body": body}
    done = subprocess.run([LUA, "-"], input=script, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.parametrize("lang", ["en", "nl", "de"])
def test_every_page_fits_and_every_text_exists(lang):
    out = run(lang, r"""
for _, visual in ipairs({ true, false }) do
    for tab = 1, 6 do
        for _, win in ipairs({ { 804, 420, 1.6 }, { 600, 380, 1.2 }, { 1500, 800, 2.2 } }) do
            box = { x = 18, y = 90, w = win[1], h = win[2] }
            local result = HELP.draw({ page = HELP.page(tab, T, { visual = visual, version = "2.4.0.0" }),
                x = box.x, y = box.y, w = box.w, h = box.h, scale = win[3], smallest = 0.45, centered = visual,
                grow = visual and { body = 1.18, head = 1.1 } or { body = 1.28, head = 1.18, title = 1.15 },
                mx = -1, my = -1, iconDir = "x/", style = style })
            if result.maxScroll > 0 then bad[#bad + 1] = "height " .. result.height end
            for _, b in ipairs(bad) do print("BAD", tab, visual, win[1], b) end
            bad = {}
        end
    end
end
for _, key in ipairs(missing) do print("MISSING", key) end
""")
    assert out == ""


@pytest.mark.parametrize("lang", ["en", "nl", "de"])
def test_larger_reading_text_is_never_smaller_than_without_it(lang):
    """Icons and space give way first, so asking for larger text helps on full pages too."""
    out = run(lang, r"""
for _, visual in ipairs({ true, false }) do
    for tab = 1, 6 do
        for _, win in ipairs({ { 640, 300, 1 }, { 730, 330, 1 }, { 1500, 800, 2 } }) do
            box = { x = 0, y = 0, w = win[1], h = win[2] }
            local function body(grow)
                return HELP.draw({ page = HELP.page(tab, T, { visual = visual }), x = 0, y = 0, w = win[1], h = win[2],
                    scale = win[3], smallest = 0.5, centered = visual, mx = -1, my = -1, style = style, grow = grow }).body
            end
            local plain, large = body(nil), body({ body = 1.28, head = 1.18, title = 1.15 })
            if large < plain or (win[1] == 1500 and not visual and large < plain * 1.1) then print(tab, visual, win[1], plain, large) end
        end
    end
end
""")
    assert out == ""


def test_a_page_that_stays_too_long_scrolls_inside_its_own_area():
    out = run("en", r"""
box = { x = 10, y = 50, w = 420, h = 200 }
for _, scroll in ipairs({ 0, 60, 99999 }) do
    drawn = {}
    local result = HELP.draw({ page = HELP.page(4, T, {}), x = 10, y = 50, w = 420, h = 200, scale = 1.2,
        clip = true, scroll = scroll, mx = -1, my = -1, style = style })
    print(result.maxScroll > 0, #bad, drawn[1], drawn[#drawn])
end
""")
    rows = [line.split("\t") for line in out.splitlines()]
    assert [row[:2] for row in rows] == [["true", "0"]] * 3
    assert rows[0][2] == "Selection and files"
    assert rows[2][3] == "Ask on the REAPER forum"


def test_a_link_answers_only_under_the_mouse():
    out = run("en", r"""
box = { x = 0, y = 0, w = 9999, h = 9999 }
local place = { page = HELP.page(6, T, {}), x = 0, y = 0, w = 700, h = 500, scale = 1, mx = -1, my = -1, style = style }
print(HELP.draw(place).url)
local found = {}
for y = 0, 500, 3 do
    place.mx, place.my = 400, y
    local url = HELP.draw(place).url
    if url then found[url] = true end
end
print(found[HELP.ISSUES_URL], found[HELP.FORUM_URL], found["https://ko-fi.com/flarkaudio"])
""")
    assert out.split() == ["nil", "true", "true", "true"]


@pytest.mark.parametrize("system,expected", [
    ("Win64", "rundll32.exe url.dll,FileProtocolHandler URL"), ("macOS-arm64", "/usr/bin/open URL"), ("Other", "xdg-open URL"),
])
def test_a_link_opens_without_the_sws_extension(system, expected):
    out = run("en", f'reaper = {{ GetOS = function() return "{system}" end, ExecProcess = function(c) print(c) end }}\nHELP.openUrl("URL")')
    assert out.strip() == expected


def test_both_modes_use_the_shared_pages_and_shipped_icons():
    main = (REAPER / "STEMwerk.lua").read_text(encoding="utf-8")
    assert main.count("UI_HELP.draw({") == 2 and main.count("UI_HELP.page(") == 2
    module = (REAPER / "_internal/STEMwerk_UI_Help.lua").read_text(encoding="utf-8")
    names = set(re.findall(r'icon = "(\w+)"', module)) | set(re.findall(r'chips\("(\w+)"', module))
    assert len(names) == 5
    for name in names:
        assert (REAPER / f"assets/toolbar_icons/strips_180x60/stemwerk_{name}_180x60.png").is_file()
