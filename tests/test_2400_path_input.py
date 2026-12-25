"""2.4.0.0: the stem folder picker, pasting a path, and a stored folder that cannot be used."""

import base64
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER_DIR = ROOT / "scripts" / "reaper"
PATH_INPUT = REAPER_DIR / "_internal" / "STEMwerk_UI_PathInput.lua"
MAIN = REAPER_DIR / "STEMwerk.lua"
LUA = shutil.which("lua") or shutil.which("lua5.4") or shutil.which("lua5.3")
POWERSHELL = shutil.which("powershell") if os.name == "nt" else None

pytestmark = pytest.mark.skipif(not LUA, reason="lua unavailable")


def _lua_str(value):
    return "[==[" + str(value) + "]==]"


def _run(tmp_path, body):
    driver = tmp_path / "driver.lua"
    driver.write_text(body, encoding="utf-8")
    result = subprocess.run([LUA, str(driver)], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _prelude(tmp_path, os_name="Win64", sws=None):
    folder = tmp_path / "Stems folder"
    folder.mkdir(exist_ok=True)
    clipboard = ""
    if sws is not None:
        clipboard = f"reaper.CF_GetClipboard = function() return {_lua_str(sws)} end\n" \
                    "reaper.CF_SetClipboard = function() end\n"
    return f"""
local commands, reply = {{}}, nil
reaper = {{
    GetOS = function() return "{os_name}" end,
    ExecProcess = function(command) commands[#commands + 1] = command return reply end,
}}
{clipboard}local FOLDER = {_lua_str(folder)}
local P = dofile({_lua_str(PATH_INPUT)})
"""


CLIXML = ('#< CLIXML\n<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
          '<S S="Error">Unable to retrieve the root folder._x000D__x000A_</S></Objs>')


# ---------------------------------------------------------------------------
# The Windows picker accepts only its own marked answer
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("output,expected", [
    ("0\n" + CLIXML, "failed"),
    ("0\n", "failed"),
    ("1\nSome error text", "failed"),
    ("0\nSTEMWERK_FAILED\n" + CLIXML, "failed"),
    ("0\nSTEMWERK_CANCELLED\r\n", "cancelled"),
    ("0\nSTEMWERK_PICKED=Stems folder\n", "failed"),
    ("0\nSTEMWERK_PICKED=<folder>-missing\n", "failed"),
    ("0\nSTEMWERK_PICKED=<folder>\r\n", "path"),
    ("0\n" + CLIXML + "\nSTEMWERK_PICKED=<folder>\n" + CLIXML, "path"),
])
def test_only_a_marked_existing_full_path_is_a_picked_folder(tmp_path, output, expected):
    output = output.replace("<folder>", str(tmp_path / "Stems folder"))
    _run(tmp_path, _prelude(tmp_path) + f"""
reply = {_lua_str(output)}
local path, why = P.browseForFolder(FOLDER)
if "{expected}" == "path" then assert(path == FOLDER and why == nil, tostring(path) .. " " .. tostring(why))
else assert(path == nil and why == "{expected}", tostring(path) .. " " .. tostring(why)) end
""")


def test_a_picker_that_does_not_run_is_a_failure(tmp_path):
    _run(tmp_path, _prelude(tmp_path) + """
reply = nil
local path, why = P.browseForFolder(FOLDER)
assert(path == nil and why == "failed", tostring(why))
""")


@pytest.mark.parametrize("status,chosen,expected", [
    (1, "<folder>", "path"), (0, "", "cancelled"), (-1, "<folder>", "failed"), (1, "garbage", "failed"),
])
def test_js_reascriptapi_answers(tmp_path, status, chosen, expected):
    chosen = chosen.replace("<folder>", str(tmp_path / "Stems folder"))
    _run(tmp_path, _prelude(tmp_path) + f"""
reaper.JS_Dialog_BrowseForFolder = function() return {status}, {_lua_str(chosen)} end
local path, why = P.browseForFolder(FOLDER)
if "{expected}" == "path" then assert(path == FOLDER, tostring(path))
else assert(path == nil and why == "{expected}", tostring(path) .. " " .. tostring(why)) end
assert(#commands == 0)
""")


@pytest.mark.skipif(not POWERSHELL, reason="Windows PowerShell only")
@pytest.mark.parametrize("dialog,expected", [
    ("$this.SelectedPath = 'C:\\Stems \u00e9\u00fc'; [System.Windows.Forms.DialogResult]::OK",
     "STEMWERK_PICKED=C:\\Stems \u00e9\u00fc"),
    ("[System.Windows.Forms.DialogResult]::Cancel", "STEMWERK_CANCELLED"),
    ("throw 'Unable to retrieve the root folder.'", "STEMWERK_FAILED"),
])
def test_the_picker_script_marks_its_answer_in_powershell(tmp_path, dialog, expected):
    """The real script, with the dialog object replaced so that no window opens."""
    out = _run(tmp_path, _prelude(tmp_path) + """
P.browseForFolder("C:\\\\it's here")
print(commands[1])
""")
    script = base64.b64decode(out.split("-EncodedCommand ")[1].strip()).decode("utf-16-le")
    fake = ("function New-Object { $o = [pscustomobject]@{Description='';ShowNewFolderButton=$false;SelectedPath=''};"
            " $o | Add-Member -MemberType ScriptMethod -Name ShowDialog -Value { " + dialog + " } -PassThru };\n")
    encoded = base64.b64encode((fake + script).encode("utf-16-le")).decode("ascii")
    result = subprocess.run([POWERSHELL, "-NoProfile", "-STA", "-EncodedCommand", encoded],
                            capture_output=True, timeout=120)
    lines = result.stdout.decode("utf-8", errors="replace").splitlines()
    assert expected in lines, (lines, result.stderr[-2000:])


# ---------------------------------------------------------------------------
# Pasting a path
# ---------------------------------------------------------------------------

PASTED = '"C:\\My Stems\\\u00e9"\r\n'
CLEAN = "C:\\My Stems\\\u00e9"


def _paste(expected):
    return f"""
local state = P.newState("")
assert(P.handleKey(state, 22) == true, "nothing pasted")
assert(state.value == {_lua_str(expected)}, state.value)
assert(state.cursor == #state.value)
state.allSelected = true
assert(P.handleKey(state, 22) == true and state.value == {_lua_str(expected)}, state.value)
"""


def test_paste_with_sws_drops_line_breaks_and_quotes(tmp_path):
    _run(tmp_path, _prelude(tmp_path, sws=PASTED) + _paste(CLEAN) + "assert(#commands == 0)\n")


def test_paste_without_sws_reads_the_windows_clipboard(tmp_path):
    reply = "0\n" + CLIXML + "\nSTEMWERK_CLIP=" + base64.b64encode(PASTED.encode()).decode() + "\n"
    _run(tmp_path, _prelude(tmp_path) + f"reply = {_lua_str(reply)}\nassert(P.canPaste() == true)\n"
         + _paste(CLEAN) + 'assert(commands[1]:find("powershell", 1, true))\n')


@pytest.mark.skipif(not POWERSHELL, reason="Windows PowerShell only")
def test_the_clipboard_script_carries_any_text_in_powershell(tmp_path):
    """The real script, with Get-Clipboard replaced so that the user's clipboard is not read."""
    out = _run(tmp_path, _prelude(tmp_path) + """
P.handleKey(P.newState(""), 22)
print(commands[1])
""")
    script = base64.b64decode(out.split("-EncodedCommand ")[1].strip()).decode("utf-16-le")
    fake = "function Get-Clipboard { param([switch]$Raw) '\"C:\\Stems \u00e9\u00fc\"' + [char]13 + [char]10 }\n"
    encoded = base64.b64encode((fake + script).encode("utf-16-le")).decode("ascii")
    result = subprocess.run([POWERSHELL, "-NoProfile", "-STA", "-EncodedCommand", encoded],
                            capture_output=True, timeout=120)
    lines = result.stdout.decode("utf-8", errors="replace").splitlines()
    expected = "STEMWERK_CLIP=" + base64.b64encode('"C:\\Stems \u00e9\u00fc"\r\n'.encode()).decode()
    assert expected in lines, (lines, result.stderr[-2000:])


@pytest.mark.parametrize("os_name,tool", [
    ("macOS-arm64", "/usr/bin/pbpaste"), ("Other", "/usr/bin/xclip"), ("Other", "/usr/bin/xsel"),
    ("Other", "/usr/bin/wl-paste"),
])
def test_paste_without_sws_uses_the_system_tool(tmp_path, os_name, tool):
    _run(tmp_path, _prelude(tmp_path, os_name=os_name) + f"""
local realOpen = io.open
io.open = function(path, mode)
    if path == "{tool}" then return {{ close = function() end }} end
    return realOpen(path, mode)
end
reply = "0\\n'/home/me/My Stems'\\n"
assert(P.canPaste() == true)
""" + _paste("/home/me/My Stems") + f'assert(commands[1]:find("{tool}", 1, true), commands[1])\n')


def test_without_sws_or_a_tool_pasting_is_not_offered(tmp_path):
    _run(tmp_path, _prelude(tmp_path, os_name="Other") + """
local realOpen = io.open
io.open = function(path, mode)
    if tostring(path):find("/bin/", 1, true) then return nil end
    return realOpen(path, mode)
end
assert(P.canPaste() == false)
local state = P.newState("/keep")
assert(P.handleKey(state, 22) == false and state.value == "/keep")
assert(#commands == 0)
""")


def test_the_sws_tip_follows_whether_pasting_works():
    source = MAIN.read_text(encoding="utf-8")
    assert "local piHintH   = UI_PATH_INPUT.canPaste() and 0 or piLineH" in source


# ---------------------------------------------------------------------------
# The main window: a failed picker, a typed folder and a stored invalid one
# ---------------------------------------------------------------------------

def _main(tmp_path):
    folder = tmp_path / "Stems folder"
    folder.mkdir(exist_ok=True)
    return f"""
local reply, ext, made = nil, {{}}, {{}}
local methods = {{
    GetOS = function() return "Win64" end,
    ExecProcess = function() return reply end,
    GetExtState = function(_, key) return ext[key] or "" end,
    SetExtState = function(_, key, value) ext[key] = value end,
    RecursiveCreateDirectory = function(path) made[#made + 1] = path return 0 end,
    GetMousePosition = function() return 0, 0 end,
}}
-- No js_ReaScriptAPI and no SWS: their functions must look absent, not empty.
reaper = setmetatable({{}}, {{ __index = function(_, k)
    if k:match("^JS_") or k:match("^CF_") then return nil end
    return methods[k] or function() return nil end
end }})
gfx = setmetatable({{ mouse_cap = 0, w = 640, h = 480 }}, {{ __index = function() return function() return 0 end end }})
local path = {_lua_str(MAIN)}
local handle = assert(io.open(path, "r"))
local text = handle:read("*a") handle:close()
assert(load((text:gsub("%s*main%(%)%s*$", "\\n")), "@" .. path))()
SW_LOG.logExecResult = function() end
local FOLDER = {_lua_str(folder)}
local OLD = FOLDER
SETTINGS.stemFileDestination, SETTINGS.customStemDir = "custom", OLD
SETTINGS.language = "en"
"""


@pytest.mark.parametrize("answer,modal", [("failed", True), ("cancelled", False), ("picked", False)])
def test_a_failed_picker_keeps_the_folder_and_opens_the_input(tmp_path, answer, modal):
    other = tmp_path / "other"
    other.mkdir()
    output = {"failed": "0\n" + CLIXML, "cancelled": "0\nSTEMWERK_CANCELLED\n",
              "picked": f"0\nSTEMWERK_PICKED={other}\n"}[answer]
    expected = _lua_str(other) if answer == "picked" else "OLD"
    _run(tmp_path, _main(tmp_path) + f"""
reply = {_lua_str(output)}
openCustomFolderDialog()
assert(SETTINGS.customStemDir == {expected}, SETTINGS.customStemDir)
if {str(modal).lower()} then
    assert(GUI.modal and GUI.modal.mode == "path_input", "no input field")
    assert(GUI.modal.message:lower():find("picker failed", 1, true), GUI.modal.message)
    assert(GUI.modal.inputValue == OLD)
else
    assert(GUI.modal == nil)
end
""")


def test_a_typed_folder_must_be_a_full_path(tmp_path):
    _run(tmp_path, _main(tmp_path) + """
-- The window closes the field before it hands over the value.
local function submit(value)
    local field = GUI.modal
    GUI.modal = nil
    field.onSubmit(value)
end
openCustomFolderDialogManual()
submit("#< CLIXML")
assert(SETTINGS.customStemDir == OLD, SETTINGS.customStemDir)
assert(GUI.modal and GUI.modal.message:lower():find("folder invalid", 1, true), "not asked again")
GUI.modal = nil
openCustomFolderDialogManual()
submit('"' .. FOLDER .. '"\\r\\n')
assert(SETTINGS.customStemDir == FOLDER, SETTINGS.customStemDir)
assert(GUI.modal == nil)
""")


@pytest.mark.parametrize("stored", ["#< CLIXML", "relative\\folder", "<missing>"])
def test_a_stored_unusable_folder_asks_for_a_new_one(tmp_path, stored):
    stored = stored.replace("<missing>", str(tmp_path / "gone"))
    _run(tmp_path, _main(tmp_path) + f"""
SETTINGS.customStemDir = {_lua_str(stored)}
isModelAvailableInCurrentMode = function() return true end
assert(canStartProcessingFromDialog() == false)
assert(GUI.modal and GUI.modal.mode == "path_input", "no way to choose a new folder")
assert(GUI.modal.message:lower():find("folder invalid", 1, true), GUI.modal.message)
SETTINGS.customStemDir, GUI.modal = FOLDER, nil
assert(canStartProcessingFromDialog() == true)
""")


def test_a_run_without_the_window_asks_too():
    source = MAIN.read_text(encoding="utf-8")
    run = source[source.index("\nfunction runSeparationWorkflow("):]
    check = run[run.index("HELPERS.resetStorageNotes()"):run.index("savedPlaybackState = reaper.GetPlayState()")]
    assert "HELPERS.unusableCustomFolder(" in check
    assert "openCustomFolderDialogManual(" in check and "showStemSelectionDialog()" in check


def test_new_messages_are_translated():
    text = (ROOT / "i18n" / "languages.lua").read_text(encoding="utf-8")
    for key in ("custom_folder_picker_failed", "custom_folder_invalid"):
        assert text.count(f"        {key} = \"") == 3, key
    assert (REAPER_DIR / "i18n" / "languages.lua").read_bytes() == (ROOT / "i18n" / "languages.lua").read_bytes()
