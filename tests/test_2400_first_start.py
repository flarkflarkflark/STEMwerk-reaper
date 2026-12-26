"""The first start in REAPER: the small STEMwerk window and the background component check.

The real modules run in a plain Lua interpreter against a stand-in for gfx and reaper.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
LUA = shutil.which("lua") or shutil.which("lua5.4") or shutil.which("luajit")
pytestmark = pytest.mark.skipif(not LUA, reason="no lua interpreter available on this host")

PRELUDE = r"""
local INTERNAL = @INTERNAL@
local unpack_ = table.unpack or unpack
local stored, deferred, chars, drawn, quits = {}, nil, {}, {}, 0
reaper = {
    GetExtState = function(_, key) return stored[key] or "" end,
    SetExtState = function(_, key, value) stored[key] = value end,
    GetOS = function() return "Win64" end,
    defer = function(fn) deferred = fn end,
    time_precise = function() return 0 end,
}
local function noop() end
gfx = {
    mouse_x = 0, mouse_y = 0, mouse_cap = 0, x = 0, y = 0, texth = 16, w = 0, h = 0,
    init = function(_, w, h) gfx.w, gfx.h = w, h return 1 end,
    quit = function() quits = quits + 1 end,
    getchar = function() return table.remove(chars, 1) or 0 end,
    measurestr = function(s) return #tostring(s) * 7 end,
    setfont = noop, set = noop, rect = noop, circle = noop, line = noop, update = noop,
    drawstr = function(text) drawn[tostring(text)] = { gfx.x, gfx.y } end,
    showmenu = function() return 0 end,
}

local notice = dofile(INTERNAL .. "STEMwerk_Notice.lua")
local tr = notice.load(INTERNAL)

local chosen = {}
local function open()
    chosen = {}
    return notice.open({
        content = function()
            return { title = tr("notice_toolbar_question"), lines = {}, buttons = {
                { id = "add", label = tr("notice_toolbar_add"), primary = true },
                { id = "later", label = tr("notice_not_now") } } }
        end,
        choose = function(id, window)
            chosen[#chosen + 1] = tostring(id)
            window.close()
        end,
    })
end

local function frame()
    local fn = deferred
    deferred = nil
    drawn = {}
    if fn then fn() end
end

local function click(label)
    frame()
    local at = assert(drawn[label], "not drawn: " .. label)
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = at[1] + 2, at[2] + 2, 1
    frame()
    gfx.mouse_cap = 0
    frame()
end

local function key(code)
    chars[#chars + 1] = code
    frame()
end

local function say(name) print(name .. "=" .. table.concat(chosen, ",") .. " open=" .. tostring(deferred ~= nil)) end
"""


def run(tmp_path, body, local_app_data=""):
    script = tmp_path / "harness.lua"
    internal = json.dumps(str(INTERNAL).replace("\\", "/") + "/")
    script.write_text(PRELUDE.replace("@INTERNAL@", internal) + body, encoding="utf-8")
    # The computer that runs the tests may have a real STEMwerk installation.
    result = subprocess.run([LUA, str(script)], capture_output=True, text=True, encoding="utf-8",
                            env={**os.environ, "LOCALAPPDATA": str(local_app_data)})
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.splitlines()


def test_mouse_and_keys_choose_a_button(tmp_path):
    lines = run(tmp_path, r"""
open() click("Add toolbar") say("mouse_main")
open() click("Not now") say("mouse_other")
open() key(13) say("enter")
open() key(9) key(13) say("tab_enter")
open() key(9) key(9) key(13) say("tab_wraps")
open() key(27) say("esc")
open() key(-1) say("closed")
""")
    assert lines == [
        "mouse_main=add open=false",
        "mouse_other=later open=false",
        "enter=add open=false",
        "tab_enter=later open=false",
        "tab_wraps=add open=false",
        "esc=nil open=false",
        "closed=nil open=false",
    ]


def test_a_button_held_while_the_window_opens_is_not_a_click(tmp_path):
    lines = run(tmp_path, r"""
open()
local at = drawn["Add toolbar"]
gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = at[1] + 2, at[2] + 2, 1
drawn = {}
open()
frame()
say("held")
""")
    assert lines == ["held= open=true"]


def test_the_window_uses_and_saves_the_stored_settings(tmp_path):
    lines = run(tmp_path, r"""
open()
click("EN")
print(stored.language, drawn["Toevoegen"] ~= nil, drawn["Nu niet"] ~= nil)
click("NL")
print(stored.language, drawn["Hinzufügen"] ~= nil)
""")
    assert lines == ["nl\ttrue\ttrue", "de\ttrue"]


@pytest.mark.parametrize("saved,by_setup,expected", [
    ("", "nl", "nl\tToevoegen"),
    ("", "de\r\n", "de\tHinzufügen"),
    ("", "en", "en\tAdd toolbar"),
    # The choice made in STEMwerk wins from Setup.
    ("de", "nl", "de\tHinzufügen"),
    # Nothing usable: English, and nothing is stored in the user's name.
    ("", None, "\tAdd toolbar"),
    ("", "../x", "\tAdd toolbar"),
])
def test_the_first_window_speaks_the_language_of_setup(tmp_path, saved, by_setup, expected):
    if by_setup is not None:
        path = Path(str(tmp_path) + r"\STEMwerk\state\setup_language.txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(by_setup.encode())
    lines = run(tmp_path, f"""
stored.language = {json.dumps(saved)}
local tr = notice.load(INTERNAL)
print(stored.language, tr("notice_toolbar_add"))
""", tmp_path)
    assert lines == [expected]


def test_setup_writes_the_language_the_window_reads():
    body = setup_block("STEMwerk.iss", "if CurStep = ssPostInstall then", "function IsBootstrapSucceeded")
    assert "'\\state\\setup_language.txt', LText('en', 'nl', 'de'), False)" in body


def test_without_a_window_the_plain_box_answers(tmp_path):
    lines = run(tmp_path, r"""
local buttons = { { id = "add" }, { id = "later" } }
for _, answer in ipairs({ 6, 7 }) do
    reaper.ShowMessageBox = function(text, _, kind) print(text, kind) return answer end
    print(notice.plain({ title = "Question", lines = {}, buttons = buttons }))
end
gfx = nil
print(notice.open({}))
""")
    assert lines == ["Question\t4", "add", "Question\t4", "later", "nil"]


def test_ready_means_every_installed_component_is_ready(tmp_path):
    view = {
        "event": "result", "ok": True, "backend_mode": "auto", "recommended_backend": "directml",
        "supported_backends": ["auto", "cpu", "directml"],
        "state": {"selected": ["normal_stems", "drum_separation"], "ambiguous": []},
        "readiness": {
            "normal_stems": {"cpu": "ready", "directml": "ready", "models_ready": True},
            "drum_separation": {"cpu": "ready", "directml": "ready", "models_ready": True},
            # Not installed, so it must not count.
            "vocals_hq": {"cpu": "not_installed", "directml": "not_installed"},
        },
    }
    stale = json.loads(json.dumps(view))
    stale["readiness"]["drum_separation"].update(cpu="runtime_unverified", directml="backend_unverified")
    failed = {"event": "result", "ok": False, "reason": "helper_failed"}
    events = tmp_path / "events"
    body = ""
    for row in (view, stale, failed):
        events.write_text('{"event": "stage", "stage": "runtime_check"}\n' + json.dumps(row) + "\n",
                          encoding="utf-8")
        name = f"events{len(body)}"
        (tmp_path / name).write_bytes(events.read_bytes())
        body += f"""
do
    local file = assert(io.open({json.dumps(str(tmp_path / name).replace(chr(92), "/"))}, "rb"))
    local result = check.result(file:read("*a"))
    file:close()
    print(result.event, check.allReady(result, model))
end
"""
    lines = run(tmp_path, r"""
local check = dofile(INTERNAL .. "STEMwerk_Quick_Check.lua")
local model = dofile(INTERNAL .. "STEMwerk_Setup_Model.lua")
print(check.decode("not json"), check.decode('{"a": "x\\\\y\\u00e9", "b": [1, true, null]}').a)
""" + body)
    assert lines == ["nil\tx\\y?", "result\ttrue", "result\tfalse", "result\tfalse"]


def setup_block(name, start, end):
    text = (ROOT / "installer/windows" / name).read_text(encoding="utf-8-sig")
    return text[text.index(start):text.index(end, text.index(start))]


def test_setup_opens_reaper_as_the_user_without_a_second_copy():
    body = setup_block("STEMwerk_Setup_Result.iss", "procedure FinishedNextClick;", "procedure CloseWithoutReaperClick")
    # Only after a complete, attended installation, and never from the preview.
    assert "if not BootstrapSucceeded or RsJustClose or WizardSilent then" in body
    assert body.index("#ifndef StemwerkPreview") < body.index("ShellExecAsOriginalUser")
    assert "'https://www.reaper.fm/download.php'" in body
    assert "ExpandConstant('{app}\\STEMwerk_Setup_Toolbar.lua')" in body
    assert "ExecAsOriginalUser(RsReaperExe, '-nonewinst \"' + Script + '\"'" in body
    click = setup_block("STEMwerk_Wizard_Components.iss", "function NextButtonClick", "CurPageID = wpReady")
    assert "else if CurPageID = wpFinished then" in click and "FinishedNextClick" in click


def test_setup_looks_for_reaper_where_it_registered_itself():
    body = setup_block("STEMwerk_Setup_Result.iss", "function ReaperExeIn", "procedure FinishedNextClick;")
    assert "'SOFTWARE\\REAPER'" in body
    assert "'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\REAPER', 'InstallLocation'" in body
    assert "(VersionMS shr 16) < 7" in body


def test_setup_names_the_button_for_what_it_found():
    text = setup_block("STEMwerk_Setup_Result.iss", "procedure ShowReaperButtons;", "// The header above")
    assert "LText('Open REAPER', 'Open REAPER', 'REAPER öffnen')" in text
    assert "LText('Get REAPER', 'REAPER downloaden', 'REAPER herunterladen')" in text
    assert "LText('Close', 'Sluiten', 'Schließen')" in text
