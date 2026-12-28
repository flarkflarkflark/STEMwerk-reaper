"""Issues #128 and #134: a Windows user name with letters such as "ö" or "ñ".

Measured with REAPER 7.81 as "Jörg Muñoz" on 28 December 2026: os.getenv answers in the ANSI code page and
REAPER in UTF-8. A command that is all UTF-8 or all ANSI arrives whole; one that holds both arrives garbled.
The simulated REAPER below starts programs in that same way.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
LUA = shutil.which("lua5.4") or shutil.which("lua")
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(LUA is None, reason="needs Lua")

HOST = r"""
local ENV, RESOURCE, WINDOWS, SAVED = {%(env)s}, %(resource)s, %(windows)s, {}
local function hex(value) return (tostring(value):gsub(".", function(c) return ("%%02x"):format(c:byte()) end)) end
local realGetenv, realOpen = os.getenv, io.open
os.getenv = function(name) return ENV[name] end
io.open = function(path, mode)  -- every backslash path is there to be read; nothing is written
    if not tostring(path):find("\\", 1, true) then return realOpen(path, mode) end
    if (mode or "r"):find("w") or tostring(path):find("components.json", 1, true) then return nil end
    return realOpen("/dev/null", "rb")
end
reaper = {
    GetOS = function() return "Win64" end, GetResourcePath = function() return RESOURCE end,
    GetExtState = function(_, key) return SAVED[key] or %(saved)s[key] or "" end,
    SetExtState = function(_, key, value) SAVED[key] = value end,
    HasExtState = function() return false end, DeleteExtState = function() end,
    ShowMessageBox = function() return 7 end, ShowConsoleMsg = function() end, defer = function() end,
    get_action_context = function() return "", "" end, RecursiveCreateDirectory = function() return 1 end,
    ExecProcess = function(command, timeout)
        print("exec " .. tostring(timeout) .. " " .. hex(command))
        if command:find("^powershell.exe %%-NoProfile %%-NonInteractive %%-Command") then return "0\n" .. WINDOWS .. "\r\n" end
        return "0\n"
    end,
}
gfx = { init = function() end, mouse_wheel = 0, mouse_cap = 0, w = 1000, h = 700 }
local INTERNAL = "%(internal)s/"
local names = dofile(INTERNAL .. "STEMwerk_Windows_Names.lua")
%(body)s
"""

NAMES = ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP")


def lua_bytes(value):
    value = value if isinstance(value, bytes) else value.encode()
    return '"' + "".join(f"\\{byte:03d}" for byte in value) + '"'


def ansi(text, page):
    return text.encode(page, "replace")


def started(command, page):
    """What the program gets: REAPER takes a command that is not valid UTF-8 for ANSI."""
    try:
        return command.decode("utf-8")
    except UnicodeDecodeError:
        return command.decode(page, "replace")


def run(tmp_path, name, body, *, page="cp1252", portable=False, saved=None):
    profile = f"C:\\Users\\{name}"
    values = {"USERPROFILE": profile, "LOCALAPPDATA": profile + r"\AppData\Local",
              "APPDATA": profile + r"\AppData\Roaming", "TEMP": profile + r"\AppData\Local\Temp",
              "TMP": profile + r"\AppData\Local\Temp"}
    env = {**values, "HOMEDRIVE": "C:", "HOMEPATH": profile[2:], "PATH": "C:\\Windows"}
    script = tmp_path / "case.lua"
    script.write_text(HOST % {
        "env": ", ".join(f"{key} = {lua_bytes(ansi(value, page))}" for key, value in env.items()),
        "resource": lua_bytes("D:\\REAPER" if portable else profile + r"\AppData\Roaming\REAPER"),
        "windows": lua_bytes("|".join(values[key] for key in NAMES).encode().hex()),
        "saved": "({" + ", ".join(f"{key} = {lua_bytes(value)}" for key, value in (saved or {}).items()) + "})",
        "internal": (REAPER / "_internal").as_posix(), "body": body,
    }, encoding="utf-8")
    result = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    lines = [line.split(" ") for line in result.stdout.splitlines()]
    return values, lines, [bytes.fromhex(row[2]) for row in lines if row[0] == "exec"]


CASES = [("Jörg Muñoz", "cp1252"), ("beñat", "cp1252"), ("Łukasz", "cp1252"), ("Łukasz", "cp1250"),
         ("田中", "cp932"), ("Иван", "cp1251"), ("Jorg", "cp1252")]


@pytest.mark.parametrize("portable", [False, True])
@pytest.mark.parametrize("name,page", CASES)
def test_the_environment_answers_in_utf8(tmp_path, name, page, portable):
    body = "for _, key in ipairs({%s, 'HOMEPATH', 'PATH'}) do print('env ' .. key .. ' ' .. hex(os.getenv(key))) end\n" % (
        ", ".join(f"'{key}'" for key in NAMES))
    values, lines, commands = run(tmp_path, name, body + "print('none ' .. tostring(os.getenv('NOT_SET')))",
                                  page=page, portable=portable)
    found = {row[1]: bytes.fromhex(row[2]).decode() for row in lines if row[0] == "env"}
    assert found == {**values, "HOMEPATH": values["USERPROFILE"][2:], "PATH": "C:\\Windows"}
    assert ["none", "nil"] in lines
    # Windows is only asked when REAPER's own folder does not show the name, and then once.
    assert len(commands) == int(portable and not name.isascii())


@pytest.mark.parametrize("name,page", CASES)
def test_the_component_check_starts_with_whole_paths(tmp_path, name, page):
    """The fault itself: Quick Check put REAPER's folder and %LOCALAPPDATA% in one command."""
    scripts = f"C:\\Users\\{name}\\AppData\\Roaming\\REAPER\\Scripts\\STEMwerk-reaper\\_internal\\"
    values, _lines, commands = run(
        tmp_path, name, f'dofile(INTERNAL .. "STEMwerk_Quick_Check.lua").start({lua_bytes(scripts)})', page=page)
    command = started(commands[-1], page)
    base = values["LOCALAPPDATA"] + "\\STEMwerk"
    assert command.startswith(f'"{base}\\.venv\\Scripts\\pythonw.exe" ')
    assert f'"{scripts}stemwerk_component_setup.py"' in command
    assert f'"{values["TEMP"]}\\STEMwerk-components\\' in command and f'"--base" "{base}"' in command


def test_paths_saved_by_an_older_version_are_read_as_utf8(tmp_path):
    base = "C:\\Users\\Jörg Muñoz\\AppData\\Local\\STEMwerk"
    body = "print('saved ' .. hex(reaper.GetExtState('STEMwerk', 'runtimeBase')))\n" \
           "print('text ' .. hex(reaper.GetExtState('STEMwerk', 'other')))"
    _values, lines, _ = run(tmp_path, "Jörg Muñoz", body, saved={"runtimeBase": ansi(base, "cp1252"), "other": "why? é"})
    assert bytes.fromhex(lines[0][1]).decode() == base
    assert bytes.fromhex(lines[1][1]).decode() == "why? é"


def test_an_ansi_path_from_elsewhere_is_repaired_in_the_command(tmp_path):
    command = '"C:\\Users\\Jörg Muñoz\\a.exe" "'.encode("cp1252") + 'C:\\Users\\Jörg Muñoz\\b%1.py"'.encode()
    _values, _lines, commands = run(tmp_path, "Jörg Muñoz", f"reaper.ExecProcess({lua_bytes(command)}, -1)")
    assert started(commands[-1], "cp1252") == '"C:\\Users\\Jörg Muñoz\\a.exe" "C:\\Users\\Jörg Muñoz\\b%1.py"'


def read_by_windows_script_host(content, page):
    """The value of `cmd = ...` as wscript.exe computes it: the file is read in the ANSI code page."""
    line = next(row for row in content.decode(page).splitlines() if row.startswith("cmd = "))
    parts = []
    for text, code in re.findall(r'"((?:[^"]|"")*)"|ChrW\((\d+)\)', line[6:]):
        parts.append(chr(int(code)) if code else text.replace('""', '"'))
    return "".join(parts).encode("utf-16", "surrogatepass").decode("utf-16")


@pytest.mark.parametrize("name,page", [*CASES, ("a😀b", "cp1252")])
def test_processing_is_started_through_a_file_that_windows_reads_in_ansi(tmp_path, name, page):
    """Seen on 28 December 2026: processing stayed at "Starting backend" because the .vbs file held UTF-8."""
    folder = f"C:\\Users\\{name}\\AppData\\Local\\Temp\\STEMwerk_1"
    body = f"""
local system, written = dofile(INTERNAL .. "STEMwerk_System.lua"), {{}}
io.open = function(path) return {{ write = function(_, text) written[path] = text return true end, close = function() return true end }} end
os.remove = function() end
if system.configure then system.configure({{ OS = "Windows", PATH_SEP = "\\\\" }}) end
local folder, opts = {lua_bytes(folder)}, {{}}
for _, key in ipairs({{ "pythonPath", "separatorScript", "inputFile", "outputDir", "model", "device", "stdoutFile", "stderrFile",
    "pidFile", "doneFile", "exitCodeFile", "execLogPath", "jobTag", "runId", "jobId", "runDirName", "runStartedUtc" }}) do opts[key] = folder end
opts.psPath, opts.vbsPath = folder .. "\\\\run_hidden.ps1", folder .. "\\\\run_hidden.vbs"
local launcher, problem = system.writeWindowsProcessLauncher(opts)
print("vbs " .. hex(written[opts.vbsPath] or problem))
"""
    _values, lines, _ = run(tmp_path, name, body, page=page)
    content = bytes.fromhex(next(row[1] for row in lines if row[0] == "vbs"))
    assert content.isascii()
    assert read_by_windows_script_host(content, page).replace('"', "").endswith(f"-File {folder}\\run_hidden.ps1")


def test_no_other_code_writes_a_path_into_a_vbs_file():
    for path in REAPER.rglob("*.lua"):
        text = path.read_text(encoding="utf-8")
        if "WScript.Shell" in text:
            assert "windowsVbsLiteral(" in text and "escVbs" not in text, path.name


def test_nothing_changes_on_other_systems(tmp_path):
    script = tmp_path / "linux.lua"
    script.write_text(f"""
local getenv, exec = os.getenv, function() end
reaper = {{ GetOS = function() return "Other" end, ExecProcess = exec }}
dofile("{(REAPER / '_internal').as_posix()}/STEMwerk_Windows_Names.lua")
assert(os.getenv == getenv and reaper.ExecProcess == exec and STEMWERK_WINDOWS_NAMES.path("a") == "a")
""")
    subprocess.run([LUA, str(script)], check=True, timeout=60)


@pytest.mark.skipif(PWSH is None, reason="needs PowerShell")
def test_the_question_to_windows_is_valid_powershell(tmp_path):
    _values, _lines, commands = run(tmp_path, "Jörg", "", portable=True)
    assert commands == []
    _values, _lines, commands = run(tmp_path, "Jörg", "os.getenv('TEMP')", portable=True)
    script = commands[0].decode().split("-Command ", 1)[1].strip('"')
    env = {"PATH": str(Path(PWSH).parent) + ":/usr/bin:/bin", "HOME": str(tmp_path), "USERPROFILE": "C:\\Users\\Jörg",
           "LOCALAPPDATA": "L", "APPDATA": "A", "TEMP": "田", "TMP": "T"}
    out = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", script], env=env, capture_output=True,
                         text=True, timeout=120, check=True).stdout.strip()
    assert bytes.fromhex(out).decode() == "C:\\Users\\Jörg|L|A|田|T"


def test_every_script_that_can_be_started_loads_the_names_first():
    for name in ("STEMwerk.lua", "STEMwerk-SETUP.lua", "STEMwerk_Setup_Toolbar.lua", "STEMwerk_Save_Support_Bundle.lua",
                 "STEMwerk_Set_PythonPath.lua", "STEMwerk_Set_FFmpegPath.lua", "_internal/STEMwerk_Setup_Internal.lua"):
        text = (REAPER / name).read_text(encoding="utf-8")
        first = text.index("STEMwerk_Windows_Names.lua")
        for later in ("os.getenv(", "ExecProcess(", 'dofile, script_path .. "_internal/STEMwerk_Path', "GetExtState("):
            assert later not in text[:first], (name, later)
