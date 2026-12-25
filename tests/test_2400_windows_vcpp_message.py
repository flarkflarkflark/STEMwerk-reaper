"""What the installer learns from the bootstrap: a missing Visual C++ runtime, and the set-up version."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "scripts" / "reaper" / "STEMwerk_Bootstrap_Windows.ps1"
INSTALLER = ROOT / "installer" / "windows" / "STEMwerk.iss"
INSTALLER_SCRIPT = ROOT / "installer" / "windows" / "STEMwerk_Installer_Windows.ps1"
powershell = pytest.mark.skipif(shutil.which("powershell") is None, reason="Windows PowerShell unavailable")

EXTRACT = r"""
function Get-FunctionText([string]$Path, [string]$Name) {{
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$null, [ref]$null)
    $ast.Find({{ param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $Name
    }}, $true).Extent.Text
}}
"""


def run_powershell(tmp_path, *arguments, script=None):
    if script is not None:
        driver = tmp_path / "driver.ps1"
        driver.write_text(script, encoding="utf-8-sig")
        arguments = ("-File", str(driver))
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                             *arguments], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@powershell
@pytest.mark.parametrize("registry,expected", [
    ("throw 'absent'", "missing"),
    ("[pscustomobject]@{Installed = 1; Version = 'v14.29.30133.00'}", "stale"),
    ("[pscustomobject]@{Installed = 1; Version = 'v14.51.36231.00'}", None),
])
def test_runtime_problem_reaches_the_installer_result(tmp_path, registry, expected):
    result = tmp_path / "installer_result.env"
    script = EXTRACT.format() + f"""
Invoke-Expression (Get-FunctionText '{BOOTSTRAP}' 'LogVisualCppRuntimeStatus')
Invoke-Expression (Get-FunctionText '{INSTALLER_SCRIPT}' 'Write-InstallerResult')
function LogProgress($Message) {{ }}
function LogStatusDetail($Message) {{ }}
function Get-ItemProperty {{ {registry} }}
LogVisualCppRuntimeStatus
$script:vcppStatus = $script:VcppRuntimeStatus
$resultFile = '{result}'
Write-InstallerResult 'failed' 'component_failed' @() @('normal_stems:verify_failed') 'directml'
"""
    run_powershell(tmp_path, script=script)
    lines = result.read_text(encoding="utf-8").splitlines()
    assert "STATUS=failed" in lines
    recorded = [line for line in lines if line.startswith("VCPP_RUNTIME_STATUS=")]
    assert recorded == ([f"VCPP_RUNTIME_STATUS={expected}"] if expected else [])


def test_every_installer_run_checks_the_runtime_and_reports_it():
    bootstrap = BOOTSTRAP.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    ensure = bootstrap[bootstrap.index('if ($Mode -eq "ensure-python") {'):
                       bootstrap.index('if ($Mode -eq "measure-footprint") {')]
    assert "LogVisualCppRuntimeStatus" in ensure and '"STEMWERK_VCPP="' in ensure
    script = INSTALLER_SCRIPT.read_text(encoding="utf-8-sig")
    assert 'if ($line -like "STEMWERK_VCPP=*")' in script

    text = INSTALLER.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    body = text[text.index("procedure ReportVisualCppRuntime;"):text.index("procedure CurStepChanged(")]
    for expected in ("ReadInstallerResult('VCPP_RUNTIME_STATUS')", "'missing'", "'stale'", "SuppressibleMsgBox",
                     "https://aka.ms/vs/17/release/vc_redist.x64.exe", "missing or outdated",
                     "ontbreekt of is verouderd", "fehlt oder ist veraltet"):
        assert expected in body
    step = text[text.index("procedure CurStepChanged("):text.index("function IsBootstrapSucceeded")]
    assert "if not BootstrapSucceeded then\n      ReportVisualCppRuntime;" in step


@powershell
def test_footprint_step_records_the_version_that_set_up_the_runtime(tmp_path):
    app, base = tmp_path / "app", tmp_path / "runtime"
    app.mkdir()
    (base / "state").mkdir(parents=True)
    shutil.copy2(BOOTSTRAP, app / BOOTSTRAP.name)
    (app / "VERSION").write_text("9.8.7.6\n", encoding="ascii")
    state = base / "state" / "bootstrap.env"
    state.write_text("STATUS=ok\nSTEMWERK_SETUP_VERSION=2.3.1.3\n", encoding="ascii")
    out = run_powershell(tmp_path, "-File", str(app / BOOTSTRAP.name), "-RuntimeBase", str(base),
                         "-StateFile", str(state), "-LogFile", str(tmp_path / "log.txt"), "-Mode", "measure-footprint")
    assert "STEMWERK_VERDICT=ok" in out
    lines = state.read_text(encoding="ascii").splitlines()
    assert "STATUS=ok" in lines
    assert [line for line in lines if line.startswith("STEMWERK_SETUP_VERSION=")] == ["STEMWERK_SETUP_VERSION=9.8.7.6"]
