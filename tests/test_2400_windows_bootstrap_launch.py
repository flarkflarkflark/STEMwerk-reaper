"""Behaviour of the Windows bootstrap process launcher and status latch.

Runs the script's own functions in Windows PowerShell, the host the installer uses.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BOOTSTRAP = Path(__file__).resolve().parents[1] / "scripts" / "reaper" / "STEMwerk_Bootstrap_Windows.ps1"
POWERSHELL = shutil.which("powershell")

pytestmark = pytest.mark.skipif(os.name != "nt" or POWERSHELL is None, reason="Windows PowerShell required")

LOAD_FUNCTIONS = r"""
$ErrorActionPreference = "Stop"
$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:STEMWERK_TEST_SCRIPT, [ref]$null, [ref]$null)
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {
    . ([scriptblock]::Create($f.Extent.Text))
}
$RuntimeBase = ""
$installerMode = $false
$LogFile = Join-Path $env:STEMWERK_TEST_DIR "bootstrap.log"
$StateFile = Join-Path $env:STEMWERK_TEST_DIR "bootstrap.env"
$status = "ok"
$statusReason = ""
"""


def run_powershell(tmp_path: Path, body: str, **env: str) -> subprocess.CompletedProcess:
    script = tmp_path / "case.ps1"
    script.write_text(LOAD_FUNCTIONS + body, encoding="utf-8-sig")
    return subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={**os.environ, "STEMWERK_TEST_SCRIPT": str(BOOTSTRAP), "STEMWERK_TEST_DIR": str(tmp_path),
             "STEMWERK_TEST_PYTHON": sys.executable, **env},
        capture_output=True, text=True, errors="replace", timeout=120, check=False,
    )


def test_multi_line_python_probe_runs_with_unicode_quotes_and_exit_code(tmp_path):
    body = r"""
$probe = @'
import os
from pathlib import Path
target = Path(os.environ["STEMWERK_TEST_DIR"]) / "result \u6f22.txt"
quoted = "a \"quoted\" value \\ tail"
target.write_text(quoted + "|LITERAL", encoding="utf-8")
raise SystemExit(7)
'@
$probe = $probe.Replace("LITERAL", [string][char]0x6F22 + [char]0x00E9)
$rc = RunHidden $env:STEMWERK_TEST_PYTHON @("-c", $probe) "Multi-line probe"
"rc=$rc last=$LASTEXITCODE"
"""
    result = run_powershell(tmp_path, body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "rc=7 last=7" in result.stdout
    written = (tmp_path / "result \u6f22.txt").read_text(encoding="utf-8")
    assert written == 'a "quoted" value \\ tail|\u6f22\u00e9'


def test_single_line_code_and_arguments_still_travel_on_the_command_line(tmp_path):
    body = r"""
$rc = RunHidden $env:STEMWERK_TEST_PYTHON @("-c", "import sys; sys.exit(len(sys.argv[1]))", "a b c") "One line"
"rc=$rc"
"""
    result = run_powershell(tmp_path, body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "rc=5" in result.stdout


def test_launch_failure_is_logged_instead_of_silently_returning_one(tmp_path):
    body = r"""
$rc = RunHidden (Join-Path $env:STEMWERK_TEST_DIR "missing.exe") @("x") "Missing tool"
"rc=$rc"
"""
    result = run_powershell(tmp_path, body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "rc=1" in result.stdout
    assert "Process launch failed (Missing tool)" in (tmp_path / "bootstrap.log").read_text(errors="replace")


def test_first_failure_status_survives_the_function_scope(tmp_path):
    body = r"""
Set-Status "deps_failed" "core_model_prefetch_failed"
Set-Status "deps_failed" "drumsep_ready_runtime_failed"
"final=$status reason=$statusReason"
"""
    result = run_powershell(tmp_path, body)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "final=deps_failed reason=core_model_prefetch_failed" in result.stdout
    state = (tmp_path / "bootstrap.env").read_text(errors="replace")
    assert "STATUS=deps_failed" in state
    assert "STATUS_REASON=core_model_prefetch_failed" in state
