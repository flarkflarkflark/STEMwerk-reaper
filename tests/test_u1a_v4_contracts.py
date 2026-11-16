"""Behavioral U1a v4 regressions against the real script and existing sandbox."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from .test_u1a_setup_consent import DEAD_PROXY_ENV, LUAS, needs_lua, provisioner_snapshot

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    "unknown_dispatch_audit_fault", "dispatch_formatting_fault",
    "false_after_dispatch", "false_without_evidence", "exception_without_evidence",
    "known_predispatch", "partial_unknown", "origin_retry", "origin_fallback",
    "logging_failure", "lease_unique", "lease_expired", "lease_replaced",
    "lease_release_failure", "lease_invalid", "lease_during_launch", "issuance_invalid",
    "legacy_lease", "no_leftover_writes",
    "refusal_and_no_retry", "same_menu_new_modal", "origin_changed_during_dispatch",
    "origin_changed_during_measurement", "origin_replacement_empty", "origin_owned_fallback", "release_readback_replaced",
    "expired_lease_active_cleanup", "clock_rollback", "refusal_release_fault", "launcher_ack_contract",
)


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("case", CASES)
def test_u1a_v4_contract(lua, case, tmp_path, provisioner_snapshot):
    # The optional override proves the same new contracts fail against untouched v3.
    repo = Path(os.environ.get("U1A_V4_REPO_ROOT", ROOT))
    prefix = (repo / "tests/support/run_u1a_setup_consent_headless.lua").read_text()
    delimiter = "\ntest01_openingConsentKeepsGfxWindow()\n"
    assert prefix.count(delimiter) == 1
    body = (ROOT / "tests/support/run_u1a_v4_contracts.lua").read_text()
    harness = tmp_path / "combined.lua"
    harness.write_text(prefix.split(delimiter)[0] + "\n" + body)
    for name in ("work", "home", "xdg", "cache"):
        (tmp_path / name).mkdir()
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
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
    proc = subprocess.run(
        [lua, str(harness), case], cwd=repo, capture_output=True,
        text=True, env=env, timeout=120,
    )
    assert proc.returncode == 0, f"{case}:\n{proc.stdout}\n{proc.stderr}"
    assert f"PASS u1a-v4-{case}" in proc.stdout
