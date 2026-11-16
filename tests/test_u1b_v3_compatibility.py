"""HOME compatibility and keeper regressions through the real Setup callbacks."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
import shutil

import pytest

from .test_u1a_setup_consent import DEAD_PROXY_ENV, LUAS, needs_lua, provisioner_snapshot

ROOT = Path(__file__).resolve().parents[1]
CASES = ('v3_home_canonical', 'v3_home_trailing', 'v3_home_repeated', 'v3_home_dot', 'v3_home_spaces', 'v3_home_double_leading', 'v3_home_triple_leading', 'v3_home_safety', 'v3_keeper_ack', 'v3_keeper_wire', 'v3_artifact_ownership', 'v3_term_phase', 'v3_unseen_enter', 'v3_missing_python')

@needs_lua
@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("platform", ("linux", "macos-arm", "macos-intel"))
@pytest.mark.parametrize("case", CASES)
def test_u1b_v3_contract(lua, platform, case, tmp_path, provisioner_snapshot):
    # Optional root override supports mutation runs without altering the working source.
    repo = Path(os.environ.get("U1A_V4_REPO_ROOT", ROOT))
    prefix = (repo / "tests/support/run_u1a_setup_consent_headless.lua").read_text()
    delimiter = "\ntest01_openingConsentKeepsGfxWindow()\n"
    assert prefix.count(delimiter) == 1
    body = "\n".join((ROOT / ("tests/support/" + name)).read_text().split("local name=assert(arg[1])")[0] for name in ("run_u1b_async_setup.lua", "run_u1b_v2_lifecycle.lua")) + "\n" + (ROOT / "tests/support/run_u1b_v3_compatibility.lua").read_text()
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
    if case == "v3_term_phase":
        (shim / "du").write_text('#!/bin/sh\ntrap \'printf "TERM\\n" > "$U1B_GATE/term"; exit 143\' TERM\necho $$ >> "$U1B_GATE/du.pids"\nwhile [ -e "$U1B_GATE/du" ]; do sleep 0.02; done\nexec /usr/bin/du "$@"\n')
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
    (tmp_path / "trace.log").write_text(proc.stdout + proc.stderr)
    assert proc.returncode == 0, f"{case}:\n{proc.stdout}\n{proc.stderr}"
    assert f"PASS u1b-{case}" in proc.stdout
