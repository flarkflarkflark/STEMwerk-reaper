"""Regression tests for macOS FFmpeg ExtState lookup in STEMwerk_Workflow.lua."""
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Workflow.lua"


def _run_start_separation_lua(tmp_path: Path, ffmpeg_global, extstate_lua: str, configure_extstate: bool):
    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    input_wav = tmp_path / "input.wav"
    input_wav.write_bytes(b"RIFF\x24\x04\x00\x00WAVEfmt " + b"\x00" * 1024)
    fake_py = tmp_path / "python"
    fake_py.write_bytes(b"py")
    fake_sep = tmp_path / "audio_separator_process.py"
    fake_sep.write_bytes(b"sep")

    ext_cfg = f"getExtStateValue = {extstate_lua}," if configure_extstate else ""
    ff_literal = "nil" if ffmpeg_global is None else json.dumps(ffmpeg_global)

    lua_code = f"""
OS = "macOS"
PATH_SEP = "/"
PYTHON_PATH = {json.dumps(str(fake_py))}
SEPARATOR_SCRIPT = {json.dumps(str(fake_sep))}
FFMPEG_PATH = {ff_literal}
SETTINGS = {{ device = "auto", model = "BS-Roformer-Viperx-1297" }}
SW_LOG = {{
  getLogPath = function() return {json.dumps(str(out_dir / "stemwerk.log"))} end,
  logExecResult = function() end,
  writeExitCode = function() end,
}}
reaper = {{}}
function debugLog() end
function checkNumpyCompat() return true, nil end
function canRunFfmpeg() return false end
function normalizeRequestedDeviceForRuntime(d) return d end
function resolveGfx1031RocmOverrideEnv() return nil, "not_linux", "" end
local captured_cmd = nil
local orig_exec = os.execute
os.execute = function(cmd)
  captured_cmd = cmd
  return true, "exit", 0
end

dofile({json.dumps(str(WORKFLOW_LUA))})
WORKFLOW.configure({{
  progressState = {{}},
  {ext_cfg}
  refreshPythonPathFromExtState = function() end,
  T = function(s) return tostring(s) end,
  drawProgressWindow = function() end,
  isAbsolutePath = function(p) return tostring(p):sub(1, 1) == "/" end,
  canRunPython = function() return true end,
  suppressStderr = function() return "" end,
  effectiveRunDevice = function() return "auto" end,
  showMessage = function() end,
}})

WORKFLOW.startSeparationProcess(
  {json.dumps(str(input_wav))},
  {json.dumps(str(out_dir))},
  "BS-Roformer-Viperx-1297",
  {{ workflowMode = "vocals_hq", workflowSource = "normal", deviceIdentity = "mps", device = "auto" }}
)
assert(captured_cmd ~= nil, "expected run_bg.sh launcher command to be dispatched")
print("OK")
"""
    res = subprocess.run(["lua", "-e", lua_code], capture_output=True, text=True)
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert "OK" in res.stdout
    launcher = out_dir / "run_bg.sh"
    assert launcher.exists()
    return launcher.read_text(encoding="utf-8")


def test_no_bare_get_ext_state_value_call_in_workflow_lua():
    src = WORKFLOW_LUA.read_text(encoding="utf-8")
    bare_calls = re.findall(r"(?<!\.)\bgetExtStateValue\s*\(", src)
    assert bare_calls == [], f"Unexpected bare getExtStateValue() calls: {bare_calls}"


def test_macos_vocals_hq_uses_configured_extstate_ffmpeg(tmp_path):
    script = _run_start_separation_lua(
        tmp_path,
        ffmpeg_global=None,
        extstate_lua='function(k) if k == "ffmpegPath" then return "/opt/homebrew/bin/ffmpeg" end return nil end',
        configure_extstate=True,
    )
    assert "FFMPEG_PATH='/opt/homebrew/bin/ffmpeg'" in script
    assert "IMAGEIO_FFMPEG_EXE='/opt/homebrew/bin/ffmpeg'" in script
    assert "WORKFLOW_MODE='vocals_hq'" in script
    assert "WORKFLOW_ADAPTER='mps'" in script


def test_macos_vocals_hq_handles_nil_extstate_without_crash(tmp_path):
    script = _run_start_separation_lua(
        tmp_path,
        ffmpeg_global=None,
        extstate_lua="function() return nil end",
        configure_extstate=True,
    )
    assert "FFMPEG_PATH=" not in script
    assert "WORKFLOW_MODE='vocals_hq'" in script
    assert "WORKFLOW_ADAPTER='mps'" in script


def test_macos_vocals_hq_handles_unconfigured_extstate_helper(tmp_path):
    script = _run_start_separation_lua(
        tmp_path,
        ffmpeg_global=None,
        extstate_lua="",
        configure_extstate=False,
    )
    assert "FFMPEG_PATH=" not in script
    assert "WORKFLOW_MODE='vocals_hq'" in script
