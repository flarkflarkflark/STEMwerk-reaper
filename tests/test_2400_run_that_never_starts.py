"""A run that Windows never starts ends with an explanation instead of "Starting backend" for ever (28 Dec 2026)."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
LUA = shutil.which("lua5.4") or shutil.which("lua")
pytestmark = pytest.mark.skipif(LUA is None, reason="needs Lua")

SCRIPT = r"""
local now = 1000
os.time = function() return now end
%(system)s
local M = {}
%(body)s
local run = { startTime = 1000, pidFile = "%(dir)s/pid.txt", doneFile = "%(dir)s/done.txt",
    logFile = "%(dir)s/log.txt", exitCodeFile = "%(dir)s/exit_code.txt" }
now = now + %(seconds)d
print(M.endRunThatNeverStarted(run))
"""


def settle(tmp_path, seconds, system="Windows", existing=()):
    for name in existing:
        (tmp_path / name).write_text("1", encoding="utf-8")
    source = (REAPER / "_internal/STEMwerk_System.lua").read_text(encoding="utf-8")
    start = source.index("local WORKER_START_LIMIT_SECONDS")
    script = SCRIPT % {"system": f'local function currentOS() return "{system}" end', "dir": tmp_path.as_posix(),
                       "body": source[start:source.index("function M.execHidden(cmd)")], "seconds": seconds}
    done = subprocess.run([LUA, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip() == "true"


def test_nothing_after_the_limit_ends_the_run(tmp_path):
    assert settle(tmp_path, 90)
    assert (tmp_path / "done.txt").read_text() == "ERROR\n"
    assert (tmp_path / "exit_code.txt").read_text() == "-1\n"
    assert "worker_never_started" in (tmp_path / "log.txt").read_text()
    assert (tmp_path / "pid.txt.cancel").exists()  # a very late launcher stops its own worker


@pytest.mark.parametrize("seconds,system,existing", [
    (89, "Windows", ()), (5000, "Windows", ("pid.txt",)), (5000, "Windows", ("done.txt",)),
    (5000, "Linux", ()), (5000, "macOS", ()),
])
def test_a_run_that_started_is_left_alone(tmp_path, seconds, system, existing):
    assert not settle(tmp_path, seconds, system, existing)
    assert not (tmp_path / "log.txt").exists()


def test_every_route_checks_and_explains():
    main = (REAPER / "STEMwerk.lua").read_text(encoding="utf-8")
    workflow = (REAPER / "_internal/STEMwerk_Workflow.lua").read_text(encoding="utf-8")
    assert "SYSTEM.endRunThatNeverStarted(job)" in main
    assert "endRunThatNeverStarted        = SYSTEM.endRunThatNeverStarted" in main
    assert "C.endRunThatNeverStarted({" in workflow
    assert 'T("worker_never_started")' in main and 'C.T("worker_never_started")' in workflow
    languages = (REAPER / "i18n/languages.lua").read_text(encoding="utf-8")
    assert languages.count("worker_never_started = ") == 3
