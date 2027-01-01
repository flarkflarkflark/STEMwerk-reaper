"""Behavioral U1a v4 regressions against the real script and existing sandbox."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
import shutil

import pytest

from .test_u1a_setup_consent import DEAD_PROXY_ENV, LUAS, needs_lua, provisioner_snapshot

ROOT = Path(__file__).resolve().parents[1]
CASES = ('first_run_no_recursive_scan', 'real_partial_cleanup', 'reopen_active_process', 'invalid_names_ignored', 'status_reopen', 'async_measurement', 'timeout', 'cancel', 'stale_owner', 'partial', 'changed_set', 'same_path_replacement', 'cleanup_success', 'cleanup_missing', 'cleanup_nonzero', 'cleanup_partial', 'cleanup_mismatched', 'cleanup_stale', 'cleanup_wrong_inode', 'cleanup_malformed', 'cleanup_running_evidence', 'cleanup_close_reopen', 'cleanup_mixed_outcomes', 'no_leftovers', 'measure_failure', 'measure_malformed', 'measure_mismatched_id', 'measure_late_result', 'measure_close', 'measure_diagnostic_fault', 'reentrant_poll', 'held_input_transition', 'status_scales', 'slow_process', 'interrupted_measurement', 'interrupted_cleanup')

@needs_lua
@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("platform", ("linux", "macos-arm", "macos-intel"))
@pytest.mark.parametrize("case", CASES)
def test_u1b_async_contract(lua, platform, case, tmp_path, provisioner_snapshot):
    # Optional root override supports mutation runs without altering the working source.
    repo = Path(os.environ.get("U1A_V4_REPO_ROOT", ROOT))
    prefix = (repo / "tests/support/run_u1a_setup_consent_headless.lua").read_text()
    delimiter = "\ntest01_openingConsentKeepsGfxWindow()\n"
    assert prefix.count(delimiter) == 1
    body = (ROOT / "tests/support/run_u1b_async_setup.lua").read_text()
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
    finally:
        # Release only this test's disposable gates even if an assertion/mutant fails.
        for name in ("du", "rm"):
            (gate / name).unlink(missing_ok=True)
    assert proc.returncode == 0, f"{case}:\n{proc.stdout}\n{proc.stderr}"
    assert f"PASS u1b-{case}" in proc.stdout
