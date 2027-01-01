"""Behavioral U1a v4 regressions against the real script and existing sandbox."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
import shutil
import time

import pytest

from .test_u1a_setup_consent import DEAD_PROXY_ENV, LUAS, needs_lua, provisioner_snapshot

ROOT = Path(__file__).resolve().parents[1]
CASES = ('v2_runtime_interpreter', 'v2_interrupted_retirement', 'v2_construction_exception', 'v2_worker_exception', 'v2_escape_completion', 'v2_unknown_identity', 'v2_newer_modal', 'v2_cancel_worker', 'v2_close_worker', 'v2_replace_worker', 'v2_deadline_worker', 'v2_five_workers', 'v2_descendants', 'v2_success_artifact', 'v2_unrelated_process', 'v2_restart_recovery', 'v2_unsafe_artifacts', 'v2_owner_exit', 'v2_visible_consent_escape', 'v2_activation_completion', 'v2_close_completion', 'v2_rapid_cancel', 'v2_active_cleanup_artifacts', 'v2_identity_refusal')

@needs_lua
@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("platform", ("linux", "macos-arm", "macos-intel"))
@pytest.mark.parametrize("case", CASES)
def test_u1b_v2_contract(lua, platform, case, tmp_path, provisioner_snapshot):
    # Optional root override supports mutation runs without altering the working source.
    repo = Path(os.environ.get("U1A_V4_REPO_ROOT", ROOT))
    prefix = (repo / "tests/support/run_u1a_setup_consent_headless.lua").read_text()
    delimiter = "\ntest01_openingConsentKeepsGfxWindow()\n"
    assert prefix.count(delimiter) == 1
    body = (ROOT / "tests/support/run_u1b_async_setup.lua").read_text().split("local name=assert(arg[1])")[0] + "\n" + (ROOT / "tests/support/run_u1b_v2_lifecycle.lua").read_text()
    harness = tmp_path / "combined.lua"
    harness.write_text(prefix.split(delimiter)[0] + "\n" + body)
    for name in ("work", "home", "xdg", "cache"):
        (tmp_path / name).mkdir()
    shim = tmp_path / "shim"
    shim.mkdir()
    # Deterministic gates in disposable subprocesses; never applied to real trees.
    for name in ("du", "rm"):
        executable = shutil.which(name)
        script = shim / name
        script.write_text('#!/bin/sh\n'
                          'if [ -e "$U1B_GATE/' + name + '" ]; then\n'
                          '  echo $$ > "$U1B_GATE/' + name + '.pid"\n'
                          '  echo $$ >> "$U1B_GATE/' + name + '.pids"\n'
                          '  while [ -e "$U1B_GATE/' + name + '" ]; do\n'
                          '    if [ -e "$U1B_GATE/' + name + '.interrupt" ]; then kill -TERM "$$"; fi\n'
                          '    sleep 0.02\n  done\nfi\n'
                          'exec "' + executable + '" "$@"\n')
        script.chmod(0o755)
    gate = tmp_path / "gate"
    gate.mkdir()
    if case in ("slow_process", "interrupted_measurement"):
        (gate / "du").touch()
    if case in ("interrupted_cleanup", "reopen_active_process"):
        (gate / "rm").touch()
    if case == "real_partial_cleanup":
        (shim / "rm").write_text('#!/bin/sh\nfor p in "$@"; do\ncase "$p" in -*) continue;; esac\n/bin/rm -f -- "$p/sub/f.bin"\ndone\nexit 0\n')
    if case == "v2_descendants":
        (shim / "du").write_text('#!/bin/sh\ntrap "" TERM\necho $$ >> "$U1B_GATE/du.pids"\necho $$ > "$U1B_GATE/du.pid"\n( trap "" TERM; while [ -e "$U1B_GATE/du" ]; do sleep 0.02; done ) &\necho $! > "$U1B_GATE/descendant.pid"\nwait\n')
    env = {
        "PATH": str(shim) + ":" + os.environ.get("PATH", "/usr/bin:/bin"),
        "U1B_GATE": str(gate),
        "HOME": str(tmp_path / "home"),
        "XDG_DATA_HOME": "",
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "U1A_REPO_ROOT": str(repo),
        "U1A_TMP": str(tmp_path / "work"),
        "U1A_EXECPROC": str(repo / "tests/support/execprocess_model.py"),
        "U1A_PYTHON": sys.executable,
        "U1A_LIST_OUT": str(provisioner_snapshot["list"]),
        "U1A_STATUS_MISSING": str(provisioner_snapshot["missing"]),
    }
    env.update(DEAD_PROXY_ENV)
    try:
        proc = subprocess.run(
            [lua, str(harness), case, platform], cwd=repo, capture_output=True,
            text=True, env=env, timeout=120,
        )
        if case == "v2_owner_exit" and proc.returncode == 0:
            owned_dir = Path((gate / "owner-exit").read_text())
            deadline = time.monotonic() + 3
            while owned_dir.exists() and time.monotonic() < deadline:
                time.sleep(0.025)
            assert not owned_dir.exists(), "artifact survived actual Lua-owner termination"
    finally:
        # Release only this test's disposable gates even if an assertion/mutant fails.
        for name in ("du", "rm"):
            (gate / name).unlink(missing_ok=True)
    (tmp_path / "trace.log").write_text(proc.stdout + proc.stderr)
    assert proc.returncode == 0, f"{case}:\n{proc.stdout}\n{proc.stderr}"
    assert f"PASS u1b-{case}" in proc.stdout
