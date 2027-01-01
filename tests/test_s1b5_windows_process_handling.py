"""S1b.5: parser-accurate Windows process and path transport."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(os.environ.get("S1B5_REPO_ROOT", Path(__file__).resolve().parents[1]))
SYSTEM = ROOT / "scripts/reaper/_internal/STEMwerk_System.lua"
LOG = ROOT / "scripts/reaper/_internal/STEMwerk_Log.lua"
SETUP = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Internal.lua"
MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
WORKFLOW = ROOT / "scripts/reaper/_internal/STEMwerk_Workflow.lua"
DEVICES = ROOT / "scripts/reaper/_internal/STEMwerk_Devices.lua"
RUNTIME = ROOT / "scripts/reaper/_internal/STEMwerk_Runtime_Setup.lua"
PATH_INPUT = ROOT / "scripts/reaper/_internal/STEMwerk_UI_PathInput.lua"
SUPPORT = ROOT / "scripts/reaper/STEMwerk_Save_Support_Bundle.lua"
PLATFORM = ROOT / "scripts/reaper/_internal/STEMwerk_Platform.lua"
BOOTSTRAP = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Windows.ps1"
INSTALLER = ROOT / "installer/windows/STEMwerk_Installer_Windows.ps1"
LUAS = list(dict.fromkeys(
    str(Path(path).resolve())
    for name in ("lua", "lua5.4", "luajit")
    if (path := shutil.which(name))
))
PWSH = shutil.which("pwsh")

ADVERSARIAL = [
    "plain.exe",
    "",
    "with spaces",
    "tab\tvalue",
    'C:\\Users\\R&D\\song.wav',
    "C:\\Users\\%USERPROFILE%\\song.wav",
    "C:\\Users\\A^B\\song.wav",
    "C:\\Users\\A(B)\\song.wav",
    "C:\\Users\\$env:TEMP\\song.wav",
    "C:\\Users\\A;B,C=D\\song.wav",
    "C:\\Users\\O'Connor\\song.wav",
    "C:\\Users\\A`B\\song.wav",
    "Café_日本語",
    "C:\\Users\\A\\",
    'embedded"quote',
    '\\"\\',
    "a<b>c|d",
]


def section(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def lua_string(value: str) -> str:
    return '"' + "".join(f"\\{byte:03d}" for byte in value.encode("utf-8")) + '"'


def run_lua(tmp_path: Path, lua: str, source: str, body: str) -> subprocess.CompletedProcess[str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "probe.lua"
    script.write_text(source + "\n" + body, encoding="utf-8")
    env = dict(os.environ, HOME=str(tmp_path / "home"), XDG_CACHE_HOME=str(tmp_path / "cache"),
               XDG_DATA_HOME="", TMPDIR=str(tmp_path))
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[name] = "http://127.0.0.1:1"
    env.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    for name in ("PYTHONDONTWRITEBYTECODE", "COLUMNS", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        env.pop(name, None)
    return subprocess.run([lua, str(script)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=30, check=False)


def crt_argv(command: str) -> list[str]:
    args: list[str] = []
    index = 0
    size = len(command)
    while index < size:
        while index < size and command[index] in " \t":
            index += 1
        if index >= size:
            break
        value: list[str] = []
        quoted = False
        while index < size and (quoted or command[index] not in " \t"):
            slashes = 0
            while index < size and command[index] == "\\":
                slashes += 1
                index += 1
            if index < size and command[index] == '"':
                value.append("\\" * (slashes // 2))
                if slashes % 2:
                    value.append('"')
                    index += 1
                elif quoted and index + 1 < size and command[index + 1] == '"':
                    value.append('"')
                    index += 2
                else:
                    quoted = not quoted
                    index += 1
            else:
                value.append("\\" * slashes)
                if index < size:
                    value.append(command[index])
                    index += 1
        args.append("".join(value))
    return args


def quote_source(kind: str) -> str:
    if kind == "system":
        return f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(SYSTEM))})\nlocal function quote(v) return M.quoteArg(v) end'
    if kind == "setup":
        text = SETUP.read_text()
        start = "function quoteWindowsArg" if "function quoteWindowsArg" in text else "quoteArg = function(s)"
        source = section(text, start, "local function parseExecProcessResult")
        return 'OS="Windows"\n' + source + '\nlocal function quote(v) return quoteArg(v) end'
    if kind == "support":
        source = section(SUPPORT.read_text(), "local function quoteArg(arg)", "local function buildCommand")
        return 'OS="Windows"\n' + source + '\nlocal function quote(v) return quoteArg(v) end'
    if kind == "platform":
        return f'reaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(PLATFORM))})\nlocal function quote(v) return M.quote(v) end'
    if kind == "validator":
        source = section(MAIN.read_text(), "validatorWindowsQuote", "validatorScript")
        source = source.replace("validatorWindowsQuote", "local validatorWindowsQuote", 1).rstrip()
        assert source.endswith(",")
        source = source[:-1]
        prelude = f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(SYSTEM))})\nlocal quoteArg=M.quoteArg\n'
        return prelude + source + "\nlocal function quote(v) return validatorWindowsQuote(v) end"
    raise AssertionError(kind)


def quote_value(tmp_path: Path, lua: str, kind: str, value: str) -> str | None:
    body = f'''
local function hex(s) return (s:gsub(".", function(c) return string.format("%02x", c:byte()) end)) end
local value = quote({lua_string(value)})
if value == nil then print("NIL") else print(hex(value)) end
'''
    result = run_lua(tmp_path, lua, quote_source(kind), body)
    assert result.returncode == 0, result.stdout + result.stderr
    output = result.stdout.strip()
    if output == "NIL":
        return None
    return bytes.fromhex(output).decode("utf-8")


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("kind", ["system", "setup", "support", "platform", "validator"])
@pytest.mark.parametrize("value", ADVERSARIAL)
def test_windows_crt_quoting_round_trips_exactly(tmp_path, lua, kind, value):
    quoted = quote_value(tmp_path, lua, kind, value)
    assert quoted is not None
    assert crt_argv(quoted) == [value]
    if value == "" or re.search(r'[\s"&%^()!;,=\'$`<>|]', value) or value.endswith("\\") or any(ord(c) > 127 for c in value):
        assert quoted.startswith('"') and quoted.endswith('"')


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("kind", ["system", "setup", "support", "platform", "validator"])
@pytest.mark.parametrize("value", ["bad\0value", "bad\rvalue", "bad\nvalue"])
def test_windows_process_arguments_reject_nul_and_line_breaks(tmp_path, lua, kind, value):
    assert quote_value(tmp_path, lua, kind, value) is None


@pytest.mark.parametrize("lua", LUAS)
def test_system_posix_quoting_is_unchanged(tmp_path, lua):
    source = f'OS="Linux"\nreaper={{GetOS=function() return "Other" end}}\nM=dofile({lua_string(str(SYSTEM))})'
    result = run_lua(tmp_path, lua, source, '''
assert(M.quoteArg("plain") == "plain")
assert(M.quoteArg("with spaces") == '"with spaces"')
assert(M.quoteArg('a"b') == string.char(97,92,34,98))
assert(M.quoteArg("cost$100") == "cost$100")
''')
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("command,expected", [
    ('"C:\\Tools\\ffmpeg.exe" -i "C:\\Users\\R&D\\song.wav"', False),
    ('"C:\\Tools\\ffmpeg.exe" -i "a<b>c|d.wav"', False),
    ('"C:\\Tools\\ffmpeg.exe" -i song.wav > "C:\\Logs\\R&D.txt"', True),
    ('"C:\\Tools\\ffmpeg.exe" -i song.wav && echo done', True),
    ('echo %ERRORLEVEL%', True),
    ('cmd.exe /d /c echo ok', True),
    ('"C:\\Tools\\ffmpeg.exe" -i song.wav', False),
])
def test_windows_shell_detection_is_quote_aware(tmp_path, lua, command, expected):
    source = section(LOG.read_text(), "function SW_LOG.wrapCmdForWindows", "function SW_LOG.writeExitCode")
    body = f'SW_LOG={{}}\n{source}\nassert(SW_LOG.commandNeedsWindowsShell({lua_string(command)}) == {str(expected).lower()})'
    result = run_lua(tmp_path, lua, body, "")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_windows_wrapper_preserves_quoted_executable_and_redirect(tmp_path, lua):
    source = section(LOG.read_text(), "function SW_LOG.wrapCmdForWindows", "function SW_LOG.commandNeedsWindowsShell")
    command = '"C:\\Tools\\R&D\\tool.exe" "C:\\Users\\A\\" > "C:\\Logs\\out.txt"'
    body = f'''SW_LOG={{}}
{source}
local command = {lua_string(command)}
local wrapped = SW_LOG.wrapCmdForWindows(command)
assert(wrapped == 'cmd.exe /S /C "' .. command .. ' 2>&1"', wrapped)
assert(SW_LOG.wrapCmdForWindows('bad' .. string.char(0) .. 'command') == nil)
'''
    result = run_lua(tmp_path, lua, body, "")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_exec_capture_does_not_wrap_ampersands_inside_quoted_paths(tmp_path, lua):
    system = SYSTEM.read_text()
    log_functions = section(LOG.read_text(), "function SW_LOG.wrapCmdForWindows", "function SW_LOG.writeExitCode")
    capture = section(system, "function M.parseExecProcessResult", "function M.execProcess")
    command = '"C:\\Tools\\ffmpeg.exe" -i "C:\\Users\\R&D\\song.wav"'
    source = f'''OS="Windows"
PATH_SEP=string.char(92)
SW_LOG={{isWindows=function() return true end,logExecResult=function() end}}
{log_functions}
M={{}}
function M.isFlatpak() return false end
{capture}
local seen=nil
reaper={{ExecProcess=function(cmd, timeout) seen=cmd; return "0\\nok" end}}
local rc,out=M.exec_capture({lua_string(command)},100)
assert(rc==0 and out=="ok")
assert(seen=={lua_string(command)}, seen)
'''
    result = run_lua(tmp_path, lua, source, "")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_setup_windows_capture_has_no_double_cmd_wrapper(tmp_path, lua):
    text = SETUP.read_text()
    source = '\n'.join([
        'OS="Windows"',
        section(text, "local function parseExecProcessResult", "function setupPosixArgvCommand"),
        section(text, "local function execCapture", "execProcess = function"),
    ])
    command = '"C:\\Python R&D\\python.exe" --version'
    body = f'''local calls=0
local seen=nil
reaper={{ExecProcess=function(cmd,timeout) calls=calls+1;seen=cmd;return "0\\n" end}}
local rc,out=execCapture({lua_string(command)},100)
assert(rc==0 and out=="" and calls==1)
assert(seen=={lua_string(command)}, seen)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("pid", [None, 0, -1, 1.5, "12x", "1 & echo unsafe", "1\r\n"])
def test_windows_process_alive_accepts_only_positive_integer_pid(tmp_path, lua, pid):
    text = SETUP.read_text()
    start = "function quoteWindowsArg" if "function quoteWindowsArg" in text else "quoteArg = function(s)"
    source = section(text, start, "local function parseExecProcessResult")
    source += section(text, "local function isWindowsProcessAlive", "isProcessAlive = function")
    body = source + '\nlocal calls=0\nio.popen=function() calls=calls+1; return nil end\n'
    body += f'assert(isWindowsProcessAlive({lua_string(pid) if isinstance(pid, str) else ("nil" if pid is None else pid)}) == false)\n'
    body += 'assert(calls==0)\n'
    result = run_lua(tmp_path, lua, body, "")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_windows_process_alive_valid_pid_uses_fixed_filter(tmp_path, lua):
    text = SETUP.read_text()
    start = "function quoteWindowsArg" if "function quoteWindowsArg" in text else "quoteArg = function(s)"
    source = section(text, start, "local function parseExecProcessResult")
    source += section(text, "local function isWindowsProcessAlive", "isProcessAlive = function")
    body = source + '''
local seen=nil
io.popen=function(cmd)
 seen=cmd
 return {read=function() return '"Image","123",,"x"' end,close=function() return true end}
end
assert(isWindowsProcessAlive(123))
assert(seen=='tasklist /FI "PID eq 123" /NH /FO CSV 2>nul',seen)
'''
    result = run_lua(tmp_path, lua, body, "")
    assert result.returncode == 0, result.stdout + result.stderr


def directory_source(kind: str) -> str:
    # The sliced sections call the shared System helper through these names.
    internal = str(SYSTEM.parent) + "/"
    helpers = (f'RAW_SCRIPT_DIR={lua_string(internal)}\n'
               f'SCRIPT_DIR={lua_string(str(SYSTEM.parent.parent) + "/")}\n')
    if kind == "system":
        return f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(SYSTEM))})\nlocal function ensure(path) return M.makeDir(path) end'
    if kind == "log":
        source = section(LOG.read_text(), "local sw_scriptDir", "function SW_LOG.getLogDir")
        source = source.replace('debug.getinfo(1, "S").source', "(" + lua_string("@" + str(LOG)) + ")")
        return 'SW_LOG={isWindows=function() return true end}\n' + source + '\nlocal function ensure(path) return SW_LOG.ensureDir(path) end'
    if kind == "setup":
        text = SETUP.read_text()
        start = "function quoteWindowsArg" if "function quoteWindowsArg" in text else "quoteArg = function(s)"
        source = section(text, start, "local function parseExecProcessResult")
        source += section(text, "pathExists = function", "ensureDir = function")
        source += section(text, "ensureDir = function", "local function ensureWritableDir")
        source += section(text, "function setupDirectoryExists", "function setupDirectoryCreationFailed")
        return helpers + 'OS="Windows"\nPATH_SEP=string.char(92)\n' + source + '\nlocal function ensure(path) return ensureDir(path) end'
    if kind == "support":
        text = SUPPORT.read_text()
        source = section(text, "local function pathExists", "local function readFile")
        return helpers + 'OS="Windows"\n' + source + '\nlocal function ensure(path) return ensureDir(path) end'
    raise AssertionError(kind)


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("kind", ["system", "log", "setup", "support"])
def test_windows_ensure_dir_never_uses_cmd_and_checks_postcondition(tmp_path, lua, kind):
    # Stock lua.exe on Windows reads paths in the ANSI code page; REAPER reads UTF-8.
    target = tmp_path / ("R&D %USERPROFILE% Cafe" if os.name == "nt" else "R&D %USERPROFILE% Café")
    # cmd.exe has no "mkdir -p" and would expand %USERPROFILE%, so Windows moves a
    # ready-made directory into place instead of asking a shell to create one.
    staged = tmp_path / "staged-directory"
    if os.name == "nt":
        staged.mkdir()
    create = (f"os.rename({lua_string(str(staged))}, path)" if os.name == "nt"
              else 'realExecute("mkdir -p -- "..shellQuote(path))')
    body = f'''local shellCalls=0
local realExecute=os.execute
os.execute=function() shellCalls=shellCalls+1; return nil end
local function shellQuote(s) return "'"..s:gsub("'", "'\\\\''").."'" end
reaper=reaper or {{}}
reaper.RecursiveCreateDirectory=function(path,ignored)
 assert(ignored==0)
 {create}
 return 1
end
assert(ensure({lua_string(str(target))}) == true)
reaper.RecursiveCreateDirectory=function() return 1 end
assert(ensure({lua_string(str(target / "missing" / "lie"))}) == false)
assert(ensure({lua_string(str(target / "not-created"))}) == false)
assert(ensure("bad"..string.char(0).."path") == false)
assert(ensure("bad\\rpath") == false)
assert(shellCalls==0)
'''
    result = run_lua(tmp_path, lua, directory_source(kind), body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert target.is_dir()


@pytest.mark.parametrize("lua", LUAS)
def test_runtime_writable_dir_propagates_directory_failure(tmp_path, lua):
    source = section(RUNTIME.read_text(), "function M.ensureWritableDir", "-- Issue #137:")
    body = f'''M={{}}
C={{PATH_SEP="/",SW_LOG={{ensureDir=function() return false end}}}}
function isWindowsPlatform() return true end
{source}
assert(M.ensureWritableDir({lua_string(str(tmp_path / "missing"))}) == false)
'''
    result = run_lua(tmp_path, lua, body, "")
    assert result.returncode == 0, result.stdout + result.stderr


def powershell_function(path: Path, name: str) -> str:
    text = path.read_text(encoding="utf-8")
    marker = f"function {name}"
    start = text.index(marker)
    brace = text.index("{", start)
    depth = 0
    for index in range(brace, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    raise AssertionError("unterminated PowerShell function")


@pytest.mark.skipif(PWSH is None, reason="pwsh required for real PowerShell CRT helper execution")
@pytest.mark.parametrize("path", [BOOTSTRAP, INSTALLER], ids=["bootstrap", "installer"])
@pytest.mark.parametrize("value", ADVERSARIAL)
def test_powershell_crt_argument_helper_round_trips(tmp_path, path, value):
    function = powershell_function(path, "ConvertTo-WindowsCrtArgument")
    script = tmp_path / "quote.ps1"
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    script.write_text(function + f'''
$value = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))
$quoted = ConvertTo-WindowsCrtArgument $value
[Console]::WriteLine([Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($quoted)))
''', encoding="utf-8")
    result = subprocess.run([PWSH, "-NoProfile", "-File", str(script)], capture_output=True,
                            text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    quoted = base64.b64decode(result.stdout.strip()).decode("utf-8")
    assert crt_argv(quoted) == [value]


@pytest.mark.parametrize("path", [BOOTSTRAP, INSTALLER], ids=["bootstrap", "installer"])
def test_powershell_process_start_uses_crt_helper(path):
    text = path.read_text(encoding="utf-8")
    assert "ConvertTo-WindowsCrtArgument" in text
    assert re.search(r"\$quoted\s*=.*?ConvertTo-WindowsCrtArgument", text, re.S)
    assert '$_ -replace \'"\', \'""\'' not in text


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("initial", [
    "C:\\Users\\R&D\\",
    "C:\\Users\\O'Connor\\$env:TEMP\\",
    'C:\\Users\\Quote"Backtick`Percent%\\',
    "C:\\Café_日本語\\",
])
def test_folder_picker_uses_utf16_encoded_command(tmp_path, lua, initial):
    text = PATH_INPUT.read_text()
    source = "local M = {}\n" + section(text, "local function _isWindows", "function M.hasBrowse")
    capture = tmp_path / "command.txt"
    body = f'''reaper={{GetOS=function() return "Win64" end}}
reaper.ExecProcess=function(cmd,timeout)
 local f=assert(io.open({lua_string(str(capture))},"w"));f:write(cmd);f:close()
 return {lua_string("0\nSTEMWERK_PICKED=C:\\Picked\\")}
end
local picked=_browseForFolderWindowsFallback({lua_string(initial)})
assert(picked=={lua_string("C:\\Picked\\")},picked)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr
    args = crt_argv(capture.read_text())
    assert args[:4] == ["powershell", "-NoProfile", "-STA", "-EncodedCommand"]
    script = base64.b64decode(args[4]).decode("utf-16le")
    assert "'"+initial.replace("'", "''")+"'" in script
    assert "-Command" not in args


@pytest.mark.parametrize("lua", LUAS)
def test_folder_picker_rejects_nul_without_dispatch(tmp_path, lua):
    text = PATH_INPUT.read_text()
    source = "local M = {}\n" + section(text, "local function _isWindows", "function M.hasBrowse")
    body = '''local calls=0
reaper={GetOS=function() return "Win64" end,ExecProcess=function() calls=calls+1;return "0\\n" end}
assert(_browseForFolderWindowsFallback("bad"..string.char(0).."path")==nil)
assert(calls==0)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr


def windows_branch(path: Path, start: str, end: str, launcher: str) -> str:
    body = section(path.read_text(encoding="utf-8"), start, end)
    begin = body.rfind('if OS == "Windows" then', 0, body.index(launcher))
    assert begin >= 0
    return body[begin:body.index("\n    else", begin)]


@pytest.mark.parametrize("path,start,end,launcher", [
    (MAIN, "_sep.startSeparationProcessForJob = function(", "-- Normalize worker progress", "SYSTEM.writeWindowsProcessLauncher"),
    (WORKFLOW, "function WORKFLOW.startSeparationProcess(", "function WORKFLOW.progressLoop", "C.writeWindowsProcessLauncher"),
    (WORKFLOW, "function WORKFLOW.runSeparation(", "function WORKFLOW.replaceInPlacePartial(", "C.writeWindowsProcessLauncher"),
])
def test_separation_windows_routes_use_shared_direct_launcher(path, start, end, launcher):
    branch = windows_branch(path, start, end, launcher)
    assert launcher + "({" in branch
    for forbidden in ("cmd.exe", "cmd /c", "$dq=", "sh.Exec", 'WshShell.Run "cmd'):
        assert forbidden not in branch


def test_workflow_unreachable_windows_block_is_removed():
    body = section(WORKFLOW.read_text(), "    else\n        -- Unix: run in background", "    return true\nend")
    assert 'if OS == "Windows" then' not in body


def test_ffmpeg_windows_gate_and_direct_quoting_remain_pinned():
    text = MAIN.read_text()
    body = section(text, "local function runFfmpegExtract", "-- Fallback extractor:")
    assert 'local ok = ((OS == "Windows" or exitCode == 0) and sz and sz > 1024)' in body
    windows = body[body.index('if OS == "Windows" then'):body.index("    else\n", body.index('if OS == "Windows" then'))]
    assert "quoteArg(ffmpegBin)" in windows
    assert "quoteArg(sourceFile)" in windows
    assert "quoteArg(outputPath)" in windows
    assert "cmd.exe" not in windows


def test_windows_ffmpeg_directory_fallback_does_not_invoke_cmd():
    body = section(MAIN.read_text(), "    local function listDirs(pattern)", "    local winGetBase")
    assert "cmd.exe" not in body
    assert "EnumerateSubdirectories" in body or "-EncodedCommand" in body


def test_devices_windows_probe_never_invokes_cmd():
    body = section(DEVICES.read_text(), "function DEVICE_RUNTIME.startRuntimeDeviceProbeAsync", "local function extractCapabilityDeviceOutput")
    begin = body.rfind('if OS == "Windows" then', 0, body.index("local psPath"))
    windows = body[begin:body.index("    else", begin)]
    assert "cmd.exe" not in windows
    assert "cmd /c" not in windows
    assert "Start-Process -FilePath $py -ArgumentList $Arguments" in windows
    assert "C.quoteArg(SEPARATOR_SCRIPT)" in windows
    assert 'C.quoteArg("powershell.exe")' in windows
    assert 'C.quoteArg("wscript.exe")' in windows


def test_setup_windows_guard_and_legacy_launcher_contracts():
    text = SETUP.read_text()
    body = section(text, "function startWindowsSetup", "local function verifyRuntimePaths")
    assert body.index('if OS == "Windows" then') < body.index("return false")
    assert "quoteArg(powershellPath)" in body
    assert ' -Command "\n        .. quoteArg(' in body
    assert "psSingleQuote(quoteArg(scriptPath))" in body
    assert "psSingleQuote(quoteArg(runtime.base))" in body
    assert "psSingleQuote(quoteArg(stateFile))" in body
    assert "psSingleQuote(quoteArg(logFile))" in body


def test_system_exec_hidden_has_unique_names_and_no_raw_failure_fallback():
    body = section(SYSTEM.read_text(), "function M.execHidden", "return M")
    assert "M.uniqueTempPath" in body
    windows = body[body.index('if currentOS() == "Windows" then'):body.index("    os.execute(cmd)")]
    assert "os.execute" not in windows
    assert "sh.Exec(\"' .. directCmd" not in body


def decoded_ps_expressions(text: str) -> str:
    """Text with letters beyond ASCII travels as base64 bytes; show it as the literal it stands for."""
    pattern = r"\(\[Text\.Encoding\]::(UTF8|Default)\.GetString\(\[Convert\]::FromBase64String\('([A-Za-z0-9+/=]*)'\)\)\)"

    def literal(match):
        value = base64.b64decode(match[2]).decode("utf-8" if match[1] == "UTF8" else "mbcs")
        return "'" + value.replace("'", "''") + "'"

    return re.sub(pattern, literal, text)


def ps_literals(text: str) -> list[str]:
    return [match.replace("''", "'") for match in re.findall(r"'((?:[^']|'')*)'", text)]


@pytest.mark.parametrize("lua", LUAS)
def test_shared_windows_launcher_writes_parser_safe_ps1_and_vbs(tmp_path, lua):
    values = {
        "pythonPath": "C:\\Python R&D\\python.exe",
        "separatorScript": "C:\\STEMwerk Café\\separator.py",
        "inputFile": "C:\\Media\\O'Connor $env:TEMP\\song.wav",
        "outputDir": "C:\\Output\\R&D\\",
        "model": "htdemucs",
        "device": "cuda:0",
        "workflowMode": "drumkit",
        "workflowSource": "dks_direct",
        "requestedStage2Model": "model`literal",
        "stdoutFile": str(tmp_path / "stdout file.txt"),
        "stderrFile": str(tmp_path / "stderr & file.txt"),
        "pidFile": str(tmp_path / "pid.txt"),
        "doneFile": str(tmp_path / "done.txt"),
        "exitCodeFile": str(tmp_path / "exit.txt"),
        "execLogPath": "C:\\Logs\\%USERPROFILE%\\run.log",
        "jobTag": "job'tag",
        "runId": "run&1",
        "jobId": "job|1",
        "runDirName": "run dir",
        "runStartedUtc": "2026-11-21T00:00:00Z",
        "psPath": str(tmp_path / "run hidden.ps1"),
        "vbsPath": str(tmp_path / "run hidden.vbs"),
        "wait": True,
    }
    assignments = "\n".join(f"{key}={lua_string(value) if isinstance(value, str) else str(value).lower()}" for key, value in values.items())
    source = f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(SYSTEM))})'
    body = assignments + '''
local launcher,err=M.writeWindowsProcessLauncher({pythonPath=pythonPath,separatorScript=separatorScript,
 inputFile=inputFile,outputDir=outputDir,model=model,device=device,workflowMode=workflowMode,
 workflowSource=workflowSource,requestedStage2Model=requestedStage2Model,stdoutFile=stdoutFile,
 stderrFile=stderrFile,pidFile=pidFile,doneFile=doneFile,exitCodeFile=exitCodeFile,
 execLogPath=execLogPath,jobTag=jobTag,runId=runId,jobId=jobId,runDirName=runDirName,
 runStartedUtc=runStartedUtc,psPath=psPath,vbsPath=vbsPath,wait=wait})
assert(launcher,err)
local f=assert(io.open(launcher.command,"r"));f:close()
'''
    # The returned command is a command line, not a filename; capture it separately.
    body = body.replace('local f=assert(io.open(launcher.command,"r"));f:close()', 'local f=assert(io.open("command.txt","w"));f:write(launcher.command);f:close()')
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr
    ps1 = decoded_ps_expressions((tmp_path / "run hidden.ps1").read_text())
    vbs = (tmp_path / "run hidden.vbs").read_text()
    assert "cmd.exe" not in ps1 + vbs
    assert "-Command" not in ps1 + vbs
    assert "$dq" not in ps1
    assert "Start-Process" in ps1
    assert "$args = $workerArgs" in ps1
    assert "$p = Start-Process -FilePath $py -ArgumentList $args @workerStart" in ps1
    args_match = re.search(r"\$workerArgs\s*=\s*@\((.*?)\)", ps1, re.S)
    assert args_match
    transported = []
    for literal in ps_literals(args_match.group(1)):
        parsed = crt_argv(literal)
        assert len(parsed) == 1
        transported.append(parsed[0])
    assert transported == [
        "-u", values["separatorScript"], values["inputFile"], values["outputDir"],
        "--model", values["model"], "--device", values["device"],
        "--workflow-mode", values["workflowMode"], "--workflow-source", values["workflowSource"],
        "--requested-stage2-model", values["requestedStage2Model"],
    ]
    for key, variable in [("execLogPath", "STEMWERK_LOG_PATH"), ("jobTag", "STEMWERK_JOB_TAG"),
                          ("runId", "STEMWERK_RUN_ID"), ("jobId", "STEMWERK_JOB_ID"),
                          ("runDirName", "STEMWERK_RUN_DIR_NAME"),
                          ("runStartedUtc", "STEMWERK_RUN_STARTED_UTC")]:
        match = re.search(r"\$env:" + variable + r"\s*=\s*('(?:[^']|'')*')", ps1)
        assert match
        assert ps_literals(match.group(1)) == [values[key]]
    vbs_command = re.search(r'^cmd = "(.*)"$', vbs, re.M)
    assert vbs_command
    vbs_argv = crt_argv(vbs_command.group(1).replace('""', '"'))
    assert vbs_argv == ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", values["psPath"]]
    assert "sh.Run cmd, 0, True" in vbs
    assert crt_argv((tmp_path / "command.txt").read_text()) == ["wscript.exe", values["vbsPath"]]


@pytest.mark.parametrize("lua", LUAS)
def test_shared_windows_launcher_fails_closed_on_nul_and_write_failure(tmp_path, lua):
    source = f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(SYSTEM))})'
    ps_path = tmp_path / "launcher.ps1"
    vbs_path = tmp_path / "launcher.vbs"
    body = f'''local opts={{pythonPath="python.exe",separatorScript="separator.py",inputFile="in.wav",outputDir="out",
 model="htdemucs",device="cpu",psPath={lua_string(str(ps_path))},vbsPath={lua_string(str(vbs_path))}}}
opts.inputFile="bad"..string.char(0).."path"
assert(M.writeWindowsProcessLauncher(opts)==nil)
opts.inputFile="in.wav"
local realOpen=io.open
io.open=function(path,mode) if path==opts.psPath then return nil,"injected" end return realOpen(path,mode) end
assert(M.writeWindowsProcessLauncher(opts)==nil)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not ps_path.exists() and not vbs_path.exists()


@pytest.mark.parametrize("lua", LUAS)
def test_unique_windows_temp_paths_do_not_collide_with_frozen_clocks(tmp_path, lua):
    source = f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nos.time=function() return 1 end\nos.clock=function() return 1 end\nmath.random=function() return 1 end\nM=dofile({lua_string(str(SYSTEM))})'
    result = run_lua(tmp_path, lua, source, '''
local a=M.uniqueTempPath("STEMwerk_test_",".vbs")
local b=M.uniqueTempPath("STEMwerk_test_",".vbs")
assert(a and b and a~=b)
assert(a:match("%.vbs$") and b:match("%.vbs$"))
''')
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_system_posix_nil_and_nul_behavior_is_unchanged(tmp_path, lua):
    source = f'OS="Linux"\nreaper={{GetOS=function() return "Other" end}}\nM=dofile({lua_string(str(SYSTEM))})'
    result = run_lua(tmp_path, lua, source, '''
assert(M.quoteArg(nil) == "nil")
local nul="bad"..string.char(0).."path"
assert(M.quoteArg(nul) == nul)
''')
    assert result.returncode == 0, result.stdout + result.stderr


def test_windows_launchers_have_no_shell_or_popen_dispatch_fallback():
    for path, start, end, launcher in [
        (MAIN, "_sep.startSeparationProcessForJob = function(", "-- Normalize worker progress", "SYSTEM.writeWindowsProcessLauncher"),
        (WORKFLOW, "function WORKFLOW.startSeparationProcess(", "function WORKFLOW.progressLoop", "C.writeWindowsProcessLauncher"),
        (WORKFLOW, "function WORKFLOW.runSeparation(", "function WORKFLOW.replaceInPlacePartial(", "C.writeWindowsProcessLauncher"),
    ]:
        branch = windows_branch(path, start, end, launcher)
        assert "io.popen" not in branch
        assert "os.execute" not in branch
    devices = section(DEVICES.read_text(), "function DEVICE_RUNTIME.startRuntimeDeviceProbeAsync", "local function extractCapabilityDeviceOutput")
    begin = devices.rfind('if OS == "Windows" then', 0, devices.index("local psPath"))
    assert "io.popen" not in devices[begin:devices.index("    else", begin)]


def test_windows_probe_fallbacks_do_not_reenter_cmd_through_popen():
    setup = section(SETUP.read_text(), "local function runCommandWithProbe", "local function canRunPython")
    first_popen = setup.index("io.popen")
    assert 'if OS == "Windows" then' in setup[:first_popen]
    devices = section(DEVICES.read_text(), "    function execCapture(cmd, timeoutMs)", "    local cmd1 =")
    assert devices.index('if OS == "Windows" then return rc, out end') < devices.index("io.popen")
    main = section(MAIN.read_text(), "local function canRunPython", "FFMPEG_PATH = nil")
    windows_probe = main[main.index('if rc == 0 then'):main.index("    -- Final fallback")]
    assert "io.popen" not in windows_probe
    diagnostics = section(MAIN.read_text(), "-- Save detailed override diagnostics", "    local paths = {}")
    assert 'if OS == "Windows" then' in diagnostics
    assert diagnostics.index('if OS == "Windows" then') < diagnostics.index("io.popen")


@pytest.mark.parametrize("lua", LUAS)
def test_support_bundle_windows_capture_fails_closed_without_execprocess(tmp_path, lua):
    text = SUPPORT.read_text()
    source = section(text, "local function parseExecProcessResult", "local function buildShellCommand")
    command = '"C:\\R&D\\tool.exe"'
    body = source + f'''
OS="Windows"
reaper=nil
local calls=0
io.popen=function() calls=calls+1;return nil end
local rc,out=execCapture({lua_string(command)},100)
assert(rc==-1 and out=="" and calls==0)
'''
    result = run_lua(tmp_path, lua, body, "")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_platform_windows_capture_uses_execprocess_not_popen(tmp_path, lua):
    source = f'reaper={{GetOS=function() return "Win64" end,time_precise=function() return 1 end}}\nM=dofile({lua_string(str(PLATFORM))})'
    body = f'''local seen=nil
reaper.ExecProcess=function(cmd,timeout) seen=cmd;return "7\\nfailure output" end
io.popen=function() error("unexpected shell fallback") end
local result=M.spawn({{cmd={lua_string("C:\\Tools\\R&D\\tool.exe")},args={{{lua_string("C:\\Users\\A\\")}}},mode='capture'}})
assert(result.ok and result.exitCode==7 and result.stdout=="failure output")
assert(result.mechanism=="ExecProcess")
local f=assert(io.open("command.txt","w"));f:write(seen);f:close()
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert crt_argv((tmp_path / "command.txt").read_text()) == ["C:\\Tools\\R&D\\tool.exe", "C:\\Users\\A\\"]


@pytest.mark.parametrize("lua", LUAS)
def test_system_windows_capture_fails_closed_without_execprocess(tmp_path, lua):
    source = f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(SYSTEM))})'
    command = '"C:\\R&D\\tool.exe"'
    body = f'''SW_LOG={{logExecResult=function() end}}
local calls=0
os.execute=function() calls=calls+1;return true end
local rc,out=M.exec_capture({lua_string(command)},100)
assert(rc==-1 and out=="" and calls==0)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(PWSH is None, reason="pwsh required for generated launcher execution")
@pytest.mark.parametrize("lua", LUAS)
def test_generated_launcher_executes_real_worker_with_exact_argv_and_env(tmp_path, lua):
    import json
    import sys
    output = tmp_path / "Output R&D Café"
    output.mkdir()
    separator = tmp_path / "separator O'Connor.py"
    separator.write_text('''import json,os,pathlib,sys
out=pathlib.Path(sys.argv[2])
out.joinpath("record.json").write_text(json.dumps({"argv":sys.argv[1:],"env":{k:v for k,v in os.environ.items() if k.startswith("STEMWERK_") or k in ("PYTHONPATH","PYTHONHOME")}}))
print("worker stdout")
''')
    source_audio = tmp_path / "input $env:TEMP.wav"
    source_audio.write_bytes(b"fixture")
    values = {
        "pythonPath": sys.executable,
        "separatorScript": str(separator),
        "inputFile": str(source_audio),
        "outputDir": str(output),
        "model": "model with spaces",
        "device": "cpu",
        "workflowMode": "mode&literal",
        "workflowSource": "source%literal%",
        "requestedStage2Model": "stage2`literal",
        "stdoutFile": str(output / "stdout.txt"),
        "stderrFile": str(output / "stderr.txt"),
        "pidFile": str(output / "pid.txt"),
        "doneFile": str(output / "done.txt"),
        "exitCodeFile": str(output / "exit.txt"),
        "execLogPath": str(output / "exec log.txt"),
        "jobTag": "job' literal",
        "runId": "run&id",
        "jobId": "job|id",
        "runDirName": output.name,
        "runStartedUtc": "2026-11-21T00:00:00Z",
        "psPath": str(output / "launcher.ps1"),
        "vbsPath": str(output / "launcher.vbs"),
    }
    assignments = "\n".join(f"{key}={lua_string(value)}" for key, value in values.items())
    source = f'OS="Windows"\nreaper={{GetOS=function() return "Win64" end}}\nM=dofile({lua_string(str(SYSTEM))})'
    body = assignments + '''
local launcher,err=M.writeWindowsProcessLauncher({pythonPath=pythonPath,separatorScript=separatorScript,
 inputFile=inputFile,outputDir=outputDir,model=model,device=device,workflowMode=workflowMode,
 workflowSource=workflowSource,requestedStage2Model=requestedStage2Model,stdoutFile=stdoutFile,
 stderrFile=stderrFile,pidFile=pidFile,doneFile=doneFile,exitCodeFile=exitCodeFile,
 execLogPath=execLogPath,jobTag=jobTag,runId=runId,jobId=jobId,runDirName=runDirName,
 runStartedUtc=runStartedUtc,psPath=psPath,vbsPath=vbsPath,wait=true})
assert(launcher,err)
'''
    generated = run_lua(tmp_path, lua, source, body)
    assert generated.returncode == 0, generated.stdout + generated.stderr
    result = subprocess.run([PWSH, "-NoProfile", "-File", values["psPath"]], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr + (output / "stderr.txt").read_text()
    record = json.loads((output / "record.json").read_text())
    assert record["argv"] == [
        str(source_audio), str(output), "--model", values["model"], "--device", "cpu",
        "--workflow-mode", values["workflowMode"], "--workflow-source", values["workflowSource"],
        "--requested-stage2-model", values["requestedStage2Model"],
    ]
    assert record["env"]["STEMWERK_LOG_PATH"] == values["execLogPath"]
    assert record["env"]["STEMWERK_JOB_TAG"] == values["jobTag"]
    assert record["env"]["STEMWERK_RUN_ID"] == values["runId"]
    assert record["env"]["STEMWERK_JOB_ID"] == values["jobId"]
    assert record["env"]["STEMWERK_RUN_DIR_NAME"] == values["runDirName"]
    assert record["env"]["STEMWERK_RUN_STARTED_UTC"] == values["runStartedUtc"]
    assert record["env"]["STEMWERK_PROCESSING_MAY_DOWNLOAD"] == "no"
    assert "PYTHONPATH" not in record["env"]  # Only STEMWERK_ variables are recorded.
    assert (output / "done.txt").read_text().strip() == "DONE"
    assert (output / "exit.txt").read_text().strip() == "0"
    assert int((output / "pid.txt").read_text().strip()) > 0
    assert "worker stdout" in (output / "stdout.txt").read_text()
