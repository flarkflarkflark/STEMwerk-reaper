"""Issues #128 and #134: Windows user names with a letter such as "ñ" or "ä".

REAPER keeps a saved runtime location. When that location holds no installation, for example
because the letter in the user name was damaged, STEMwerk must use the one that Setup made.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
LUA = shutil.which("lua5.4") or shutil.which("lua")

SCRIPT = r"""
local LOCAL, SAVED, INSTALLED = %(local)s, %(saved)s, {%(installed)s}
local PY = "\\.venv\\Scripts\\python.exe"
local files = {}
for _, base in ipairs(INSTALLED) do files[base .. PY] = true end
local realOpen, realGetenv = io.open, os.getenv
io.open = function(path, mode)
    if tostring(path):find("\\", 1, true) then
        if files[path] and (mode or "r"):find("r") then return realOpen("/dev/null", "rb") end
        return nil, "no such file"
    end
    return realOpen(path, mode)
end
os.getenv = function(key)
    return ({ LOCALAPPDATA = LOCAL, TEMP = LOCAL .. "\\Temp", USERPROFILE = "C:\\Users\\x" })[key] or realGetenv(key)
end
local command
reaper = {
    GetOS = function() return "Win64" end,
    GetExtState = function(_, key) return key == "runtimeBase" and SAVED or "" end,
    SetExtState = function() end, HasExtState = function() return false end, DeleteExtState = function() end,
    ShowMessageBox = function() return 7 end, ShowConsoleMsg = function() end, defer = function() end,
    GetResourcePath = function() return "/tmp" end, get_action_context = function() return "", "" end,
    RecursiveCreateDirectory = function() return 1 end,
    ExecProcess = function(value) command = value return "0" end,
}
gfx = { init = function() end, mouse_wheel = 0, mouse_cap = 0, w = 1000, h = 700 }
local INTERNAL = %(internal)s

local runtime = dofile(INTERNAL .. "/STEMwerk_Runtime_Setup.lua")
runtime.configure({ OS = "Windows", PATH_SEP = "\\", getExtStateValue = function(key) return reaper.GetExtState("", key) end,
    isAbsolutePath = function(path) return tostring(path):match("^%%a:[/\\]") ~= nil end,
    fileExists = function(path) local f = io.open(path, "r") if f then f:close() end return f ~= nil end,
    getHome = function() return "C:\\Users\\x" end })
local function hex(value) return (tostring(value):gsub(".", function(c) return string.format("%%02x", c:byte()) end)) end
print("main " .. hex(runtime.getRuntimePaths(true).base))

STEMWERK_SETUP_HEADLESS_TEST, STEMWERK_SETUP_TEST_HOOKS = true, {}
dofile(INTERNAL .. "/STEMwerk_Setup_Internal.lua")
print("setup " .. hex(STEMWERK_SETUP_TEST_HOOKS.getRuntimePaths(true).base))

local quick = dofile(INTERNAL .. "/STEMwerk_Quick_Check.lua")
files["/x"] = nil
io.open = function(path, mode)
    if tostring(path):find("stemwerk_component_setup.py", 1, true) then return realOpen("/dev/null", "rb") end
    if tostring(path):find("\\", 1, true) then return files[path] and realOpen("/dev/null", "rb") or nil end
    return realOpen(path, mode)
end
quick.start("C:\\scripts\\")
print("quick " .. (command and hex(command:match('"%%-%%-base" "([^"]*)"')) or "none"))
"""


def lua_bytes(value: bytes) -> str:
    return '"' + "".join(f"\\{byte:03d}" for byte in value) + '"'


def chosen(tmp_path, local_app_data, saved, installed):
    script = tmp_path / "case.lua"
    script.write_text(SCRIPT % {
        "local": lua_bytes(local_app_data), "saved": lua_bytes(saved),
        "installed": ", ".join(lua_bytes(base) for base in installed),
        "internal": '"' + INTERNAL.as_posix() + '"',
    }, encoding="utf-8")
    result = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    rows = dict(line.split(" ", 1) for line in result.stdout.splitlines() if line.startswith(("main ", "setup ", "quick ")))
    assert set(rows) == {"main", "setup", "quick"}, result.stdout
    return {name: None if value == "none" else bytes.fromhex(value) for name, value in rows.items()}


@pytest.mark.skipif(LUA is None, reason="needs Lua")
@pytest.mark.parametrize("name", ["beñat", "Jäger", "Jörg", "Íñigo", "Ángel"])
@pytest.mark.parametrize("damage", ["question mark", "replacement", "read as ANSI", "old folder"])
def test_a_damaged_or_old_location_does_not_hide_the_installation(tmp_path, name, damage):
    # REAPER gives %LOCALAPPDATA% in the code page of Windows.
    local_app_data = f"C:\\Users\\{name}\\AppData\\Local".encode("cp1252")
    installed = local_app_data + b"\\STEMwerk"
    good = f"C:\\Users\\{name}\\AppData\\Local\\STEMwerk"
    saved = {
        "question mark": "".join(c if c.isascii() else "?" for c in good).encode(),
        "replacement": "".join(c if c.isascii() else "\ufffd" for c in good).encode(),
        "read as ANSI": good.encode("utf-8").decode("latin-1").encode("utf-8"),
        "old folder": b"D:\\old\\STEMwerk\\",
    }[damage]
    assert chosen(tmp_path, local_app_data, saved, [installed]) == dict.fromkeys(("main", "setup", "quick"), installed)


@pytest.mark.skipif(LUA is None, reason="needs Lua")
def test_a_location_with_an_installation_is_kept(tmp_path):
    default, own = b"C:\\Users\\x\\AppData\\Local", "D:\\Müzik\\STEMwerk".encode()
    for installed in ([own], [own, default + b"\\STEMwerk"]):
        assert chosen(tmp_path, default, own, installed) == dict.fromkeys(("main", "setup", "quick"), own)


@pytest.mark.skipif(LUA is None, reason="needs Lua")
def test_without_any_installation_nothing_changes(tmp_path):
    result = chosen(tmp_path, b"C:\\Users\\x\\AppData\\Local", b"D:\\own\\STEMwerk", [])
    assert result == {"main": b"D:\\own\\STEMwerk", "setup": b"D:\\own\\STEMwerk", "quick": None}


def test_the_support_bundle_makes_the_same_choice_and_says_so():
    text = (ROOT / "scripts/reaper/STEMwerk_Save_Support_Bundle.lua").read_text(encoding="utf-8")
    body = text[text.index("local function detectRuntimeBase()"):]
    assert body.index('"default_saved_is_stale"') < body.index('return override, "extstate"')
