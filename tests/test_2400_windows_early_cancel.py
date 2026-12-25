"""A cancel that arrives before the launcher has written the process id still stops the worker."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

ROOT = Path(os.environ.get("STEMWERK_TEST_ROOT", Path(__file__).resolve().parents[1]))
SYSTEM = ROOT / "scripts/reaper/_internal/STEMwerk_System.lua"
HELPERS = ROOT / "scripts/reaper/_internal/STEMwerk_Helpers.lua"
LUA = shutil.which("lua") or shutil.which("lua5.4") or shutil.which("luajit")

pytestmark = pytest.mark.skipif(
    os.name != "nt" or not LUA, reason="runs the real Windows launcher; needs Windows and Lua"
)

WORKER = """import os, pathlib, sys, time
out = pathlib.Path(sys.argv[2])
(out / "started.txt").write_text(str(os.getpid()))
time.sleep(float(os.environ.get("FAKE_WORKER_SECONDS", "45")))
(out / "finished.txt").write_text("finished")
"""


def lua_string(value: object) -> str:
    return '"' + "".join(f"\\{byte:03d}" for byte in str(value).encode("utf-8")) + '"'


def run_lua(folder: Path, body: str) -> None:
    script = folder / "probe.lua"
    script.write_text(body, encoding="utf-8")
    result = subprocess.run([LUA, str(script)], cwd=folder, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def write_launcher(folder: Path, out: Path) -> Path:
    worker = folder / "fake_worker.py"
    worker.write_text(WORKER, encoding="utf-8")
    values = {
        "pythonPath": sys.executable, "separatorScript": worker, "inputFile": folder / "in.wav",
        "outputDir": out, "model": "htdemucs", "device": "cpu", "stdoutFile": out / "stdout.txt",
        "stderrFile": out / "stderr.txt", "pidFile": out / "pid.txt", "doneFile": out / "done.txt",
        "exitCodeFile": out / "exit_code.txt", "execLogPath": out / "exec.log", "jobTag": "t",
        "runId": "r", "jobId": "1", "runDirName": "d", "runStartedUtc": "2026-12-24T00:00:00Z",
        "psPath": out / "run_hidden.ps1", "vbsPath": out / "run_hidden.vbs",
    }
    fields = ",".join(f"{key}={lua_string(value)}" for key, value in values.items())
    run_lua(folder, f"""
reaper={{GetOS=function() return "Win64" end}}
local system=dofile({lua_string(SYSTEM)})
assert(system.writeWindowsProcessLauncher({{wait=true,{fields}}}))
""")
    return out / "run_hidden.vbs"


def cancel(folder: Path, out: Path) -> None:
    """Run the cancel function of the REAPER script on this run folder."""
    run_lua(folder, f"""
local f=assert(io.open({lua_string(HELPERS)},"rb"))
local source=f:read("*a"):gsub("\\r\\n","\\n"); f:close()
local body=assert(source:match("(function HELPERS%.killWindowsProcessFromPidFile.-\\nend)\\n"))
local env=setmetatable({{HELPERS={{}},OS="Windows",debugLog=function() end}},{{__index=_G}})
assert(load(body,"cancel","t",env))()
env.HELPERS.killWindowsProcessFromPidFile({lua_string(out / "pid.txt")})
""")


def launch(vbs: Path, worker_seconds: int) -> float:
    start = time.monotonic()
    env = dict(os.environ, FAKE_WORKER_SECONDS=str(worker_seconds))
    subprocess.run(["wscript.exe", str(vbs)], env=env, check=True, timeout=120)
    return time.monotonic() - start


def is_running(pid: str) -> bool:
    result = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return pid in result.stdout.split()


def test_cancel_before_the_process_id_exists_stops_the_worker(tmp_path):
    out = tmp_path / "run"
    out.mkdir()
    vbs = write_launcher(tmp_path, out)
    assert not (out / "pid.txt").exists()
    cancel(tmp_path, out)

    seconds = launch(vbs, 45)

    assert seconds < 40
    assert not (out / "finished.txt").exists()
    assert (out / "done.txt").read_text().strip() == "ERROR"
    assert not is_running((out / "pid.txt").read_text().strip())
    started = out / "started.txt"
    assert not started.exists() or not is_running(started.read_text())


def test_a_failed_worker_is_not_reported_as_done(tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "WORKER", "raise SystemExit(3)")
    out = tmp_path / "run"
    out.mkdir()

    launch(write_launcher(tmp_path, out), 0)

    assert (out / "exit_code.txt").read_text().strip() == "3"
    assert (out / "done.txt").read_text().strip() == "ERROR"


def test_an_old_cancel_marker_does_not_stop_the_next_run(tmp_path):
    out = tmp_path / "run"
    out.mkdir()
    cancel(tmp_path, out)
    vbs = write_launcher(tmp_path, out)

    launch(vbs, 1)

    assert (out / "finished.txt").exists()
    assert (out / "done.txt").read_text().strip() == "DONE"
