"""S1b.5 R2: fail-closed process construction and standalone quoting regressions."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Internal.lua"
SYSTEM = ROOT / "scripts/reaper/_internal/STEMwerk_System.lua"
PLATFORM = ROOT / "scripts/reaper/_internal/STEMwerk_Platform.lua"
SUPPORT = ROOT / "scripts/reaper/STEMwerk_Save_Support_Bundle.lua"
MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
WORKFLOW = ROOT / "scripts/reaper/_internal/STEMwerk_Workflow.lua"
LUAS = list(dict.fromkeys(
    str(Path(path).resolve())
    for name in ("lua", "lua5.4", "luajit")
    if (path := shutil.which(name))
))


def section(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def lua_string(value: str) -> str:
    return '"' + "".join(f"\\{byte:03d}" for byte in value.encode("utf-8")) + '"'


def run_lua(tmp_path: Path, lua: str, source: str, body: str) -> subprocess.CompletedProcess[str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "probe.lua"
    script.write_text(source + "\n" + body, encoding="utf-8")
    return subprocess.run(
        [lua, str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False,
    )


def crt_argv(command: str) -> list[str]:
    args: list[str] = []
    index = 0
    while index < len(command):
        while index < len(command) and command[index] in " \t":
            index += 1
        if index >= len(command):
            break
        value: list[str] = []
        quoted = False
        while index < len(command) and (quoted or command[index] not in " \t"):
            slashes = 0
            while index < len(command) and command[index] == "\\":
                slashes += 1
                index += 1
            if index < len(command) and command[index] == '"':
                value.append("\\" * (slashes // 2))
                if slashes % 2:
                    value.append('"')
                    index += 1
                elif quoted and index + 1 < len(command) and command[index + 1] == '"':
                    value.append('"')
                    index += 2
                else:
                    quoted = not quoted
                    index += 1
            else:
                value.append("\\" * slashes)
                if index < len(command):
                    value.append(command[index])
                    index += 1
        args.append("".join(value))
    return args


def setup_quote_source(os_name: str) -> str:
    text = SETUP.read_text(encoding="utf-8")
    return f'OS={lua_string(os_name)}\n' + section(
        text, "function quoteWindowsArg", "local function parseExecProcessResult"
    )


def capture_probe_command(tmp_path: Path, lua: str, kind: str, os_name: str) -> str:
    text = SETUP.read_text(encoding="utf-8")
    source = setup_quote_source(os_name)
    if kind == "devices":
        source += section(text, "local function directRuntimeDeviceProbe", "fileExists = function")
        body = f'''
fileExists=function(path) return path=={lua_string(sys.executable)} end
linuxEnvPrefix=function() return "" end
local calls=0
execCapture=function(cmd,timeout)
 calls=calls+1
 assert(timeout==30000)
 local f=assert(io.open("command.txt","w"));f:write(cmd);f:close()
 return 0,""
end
local out,rc=directRuntimeDeviceProbe({lua_string(sys.executable)})
assert(calls==1 and out==nil and rc==0)
'''
    else:
        source += section(text, "function checkPinnedTorchRuntime", "local function resolveUnixFfmpegFallback")
        body = f'''
resolvePath=function(path) return path end
fileExists=function(path) return path=={lua_string(sys.executable)} end
trim=function(value) return tostring(value or ""):match("^%s*(.-)%s*$") end
local calls=0
execProcess=function(cmd,timeout)
 calls=calls+1
 assert(timeout==15000)
 local f=assert(io.open("command.txt","w"));f:write(cmd);f:close()
 return 1,""
end
local result=checkPinnedTorchRuntime({lua_string(sys.executable)})
assert(calls==1 and result.ok==false and result.driftReason=="torch_runtime_probe_failed")
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr
    return (tmp_path / "command.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("kind", ["torch", "devices"])
@pytest.mark.parametrize("os_name", ["Windows", "Linux"])
def test_inline_python_probes_transport_single_line_payload_and_execute(
    tmp_path, lua, kind, os_name
):
    command = capture_probe_command(tmp_path, lua, kind, os_name)
    assert "\r" not in command and "\n" not in command
    args = crt_argv(command) if os_name == "Windows" else shlex.split(command, posix=True)
    assert args[:3] == [sys.executable, "-B", "-c"]
    assert "\r" not in args[3] and "\n" not in args[3]
    result = subprocess.run(args, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode in (0, 1), result.stdout + result.stderr
    if kind == "devices":
        assert "STEMWERK_ENV_JSON " in result.stdout
    else:
        assert "TORCH_VERSION=" in result.stdout
        assert "RUNTIME_DRIFT_REASON=" in result.stdout


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("kind", ["torch", "devices"])
@pytest.mark.parametrize("bad", ["bad\0python", "bad\rpython", "bad\npython"])
def test_inline_python_probes_reject_invalid_windows_executable_without_dispatch(
    tmp_path, lua, kind, bad
):
    text = SETUP.read_text(encoding="utf-8")
    source = setup_quote_source("Windows")
    if kind == "devices":
        source += section(text, "local function directRuntimeDeviceProbe", "fileExists = function")
        call = f'local out,rc=directRuntimeDeviceProbe({lua_string(bad)});assert(out==nil and rc==nil)'
    else:
        source += section(text, "function checkPinnedTorchRuntime", "local function resolveUnixFfmpegFallback")
        call = f'local result=checkPinnedTorchRuntime({lua_string(bad)});assert(result.ok==false)'
    body = f'''
resolvePath=function(path) return path end
fileExists=function() return true end
trim=function(value) return tostring(value or "") end
linuxEnvPrefix=function() return "" end
local calls=0
execCapture=function() calls=calls+1;return 0,"" end
execProcess=function() calls=calls+1;return 0,"" end
{call}
assert(calls==0)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("mode", ["capture", "fire-and-forget"])
@pytest.mark.parametrize("bad", ["bad\0exe", "bad\rexe", "bad\nexe"])
def test_platform_spawn_rejects_executable_without_promoting_calc(tmp_path, lua, mode, bad):
    source = f'reaper={{GetOS=function() return "Win64" end,time_precise=function() return 1 end}}\nM=dofile({lua_string(str(PLATFORM))})'
    body = f'''
local calls=0
reaper.ExecProcess=function(cmd) calls=calls+1;assert(not cmd:find("calc.exe",1,true));return "0\\n" end
io.popen=function() error("unexpected io.popen") end
local result=M.spawn({{cmd={lua_string(bad)},args={{"calc.exe"}},mode={lua_string(mode)}}})
assert(result.ok==false and result.mechanism=="none")
assert(calls==0)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("bad", ["bad\0value", "bad\rvalue", "bad\nvalue"])
def test_platform_spawn_rejects_every_argument_without_dispatch(tmp_path, lua, bad):
    source = f'reaper={{GetOS=function() return "Win64" end,time_precise=function() return 1 end}}\nM=dofile({lua_string(str(PLATFORM))})'
    body = f'''
local calls=0
reaper.ExecProcess=function() calls=calls+1;return "0\\n" end
local result=M.spawn({{cmd="tool.exe",args={{"--before",{lua_string(bad)},"--after"}},mode="capture"}})
assert(result.ok==false and result.mechanism=="none")
assert(calls==0)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr


def support_command_source() -> str:
    text = SUPPORT.read_text(encoding="utf-8")
    return 'OS="Windows"\n' + section(text, "local function quoteArg", "local function basename")


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("bad", ["bad\0exe", "bad\rexe", "bad\nexe"])
def test_support_command_rejects_executable_without_executing_calc(tmp_path, lua, bad):
    body = f'''
local calls=0
reaper={{ExecProcess=function(cmd) calls=calls+1;assert(not cmd:find("calc.exe",1,true));return "0\\n" end}}
io.popen=function() calls=calls+1;return nil end
fileExists=function() return false end
trim=function(value) return tostring(value or "") end
local cmd,err=buildCommand({lua_string(bad)},{{"calc.exe"}})
local rc=execCommand({lua_string(bad)},{{"calc.exe"}},100)
assert(cmd==nil and err and rc==-1)
assert(calls==0)
'''
    result = run_lua(tmp_path, lua, support_command_source(), body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("bad", ["bad\0value", "bad\rvalue", "bad\nvalue"])
def test_support_command_callers_reject_arguments_without_dispatch(tmp_path, lua, bad):
    body = f'''
local calls=0
reaper={{ExecProcess=function() calls=calls+1;return "0\\n" end}}
io.popen=function() calls=calls+1;return nil end
fileExists=function() return false end
trim=function(value) return tostring(value or "") end
local cmd,err=buildCommand("tool.exe",{{"--before",{lua_string(bad)},"--after"}})
assert(cmd==nil and err)
assert(execCommand("tool.exe",{{"--before",{lua_string(bad)},"--after"}},100)==-1)
assert(execPowerShell({lua_string(bad)},100)==-1)
assert(openPath({lua_string(bad)})==false)
assert(calls==0)
'''
    result = run_lua(tmp_path, lua, support_command_source(), body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_support_powershell_zip_rejects_invalid_paths_without_dispatch(tmp_path, lua):
    text = SUPPORT.read_text(encoding="utf-8")
    source = support_command_source() + section(
        text, "local function tryCreateZipWithPowerShell", "local function tryCreateZipWithZipCommand"
    )
    body = '''
local calls=0
reaper={ExecProcess=function() calls=calls+1;return "0\\n" end}
io.popen=function() calls=calls+1;return nil end
fileExists=function() return false end
trim=function(value) return tostring(value or "") end
psLiteral=function(value) return "'"..tostring(value):gsub("'","''").."'" end
local ok=tryCreateZipWithPowerShell("bad"..string.char(10).."bundle","bundle.zip")
assert(ok==false and calls==0)
'''
    result = run_lua(tmp_path, lua, source, body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("os_name", ["Windows", "Linux"])
def test_system_quote_arg_standalone_has_no_current_os_upvalue(tmp_path, lua, os_name):
    source = section(SYSTEM.read_text(encoding="utf-8"), "function M.quoteArg", "function M.shellQuoteSingle")
    body = f'''
M={{}}
OS={lua_string(os_name)}
{source}
assert(type(currentOS)=="nil")
if OS=="Windows" then
 assert(M.quoteArg("with spaces")=='"with spaces"')
 assert(M.quoteArg("bad\\nvalue")==nil)
else
 assert(M.quoteArg("with spaces")=='"with spaces"')
 assert(M.quoteArg('a"b')==string.char(97,92,34,98))
end
'''
    result = run_lua(tmp_path, lua, "", body)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("lua", LUAS)
def test_system_quote_arg_standalone_uses_reaper_os_fallback(tmp_path, lua):
    source = section(SYSTEM.read_text(encoding="utf-8"), "function M.quoteArg", "function M.shellQuoteSingle")
    body = f'''
M={{}}
OS=nil
reaper={{GetOS=function() return "Win64" end}}
{source}
assert(type(currentOS)=="nil")
assert(M.quoteArg("with spaces")=='"with spaces"')
assert(M.quoteArg("bad\\rvalue")==nil)
'''
    result = run_lua(tmp_path, lua, "", body)
    assert result.returncode == 0, result.stdout + result.stderr


def test_r2_preserves_run_identity_contract_for_all_four_main_launch_routes():
    text = MAIN.read_text(encoding="utf-8")
    start = text.index("_sep.startSeparationProcessForJob = function(job, segmentSize)")
    window = text[start:text.index("\n_sep.getProgressTotalUnits", start)]
    assert window.count("STEMWERK_RUN_ID") >= 4


def test_r2_preserves_explicit_managed_python_process_start_contract():
    assert "Start-Process -FilePath $py -ArgumentList $args" in MAIN.read_text(encoding="utf-8")


def test_r2_preserves_optional_runtime_environment_cleanup_contract():
    expected = "Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;"
    assert expected in MAIN.read_text(encoding="utf-8")
    assert expected in WORKFLOW.read_text(encoding="utf-8")
