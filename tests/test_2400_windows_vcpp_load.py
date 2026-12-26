"""The Visual C++ runtime is judged by loading its files, not by the registry."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Windows.ps1"
SETUP = ROOT / "installer/windows/STEMwerk.iss"
FILES = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "vcomp140.dll")
windows = pytest.mark.skipif(os.name != "nt", reason="loads Windows libraries")


def _check(tmp_path: Path, folder: Path) -> dict:
    answer = tmp_path / "vcpp.env"
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BOOTSTRAP), "-Mode", "vcpp-check",
         "-RuntimeBase", str(tmp_path / "runtime"), "-StateFile", str(answer), "-LogFile", str(tmp_path / "log.txt")],
        check=True, capture_output=True, timeout=120, env={**os.environ, "STEMWERK_VCPP_DIR": str(folder)},
    )
    return dict(line.split("=", 1) for line in answer.read_text(encoding="utf-8").splitlines())


def _copy_runtime(folder: Path) -> Path:
    folder.mkdir()
    system = Path(os.environ["SystemRoot"]) / "System32"
    for name in FILES:
        if not (system / name).is_file():
            pytest.skip("this computer has no Visual C++ runtime to copy")
        shutil.copy2(system / name, folder / name)
    return folder


@windows
def test_files_that_load_are_accepted(tmp_path):
    result = _check(tmp_path, _copy_runtime(tmp_path / "good"))
    assert result["STATE"] in ("ok", "old") and result["FILES"] == ""


@windows
def test_files_filled_with_zeros_are_damaged_whatever_the_registry_says(tmp_path):
    folder = _copy_runtime(tmp_path / "zeros")
    for name in FILES:
        (folder / name).write_bytes(b"\0" * (folder / name).stat().st_size)
    result = _check(tmp_path, folder)
    assert result["STATE"] == "damaged"
    assert sorted(result["FILES"].split(",")) == sorted(FILES)


def _library(size: int = 4096) -> bytes:
    data = bytearray(size)
    data[0:2], data[60:64], data[128:132] = b"MZ", (128).to_bytes(4, "little"), b"PE\0\0"
    return bytes(data)


@pytest.mark.skipif(os.name == "nt" or shutil.which("pwsh") is None, reason="needs PowerShell without Windows' loader")
@pytest.mark.parametrize("content,state", [(_library(), "old"), (bytes(4096), "damaged"), (b"", "damaged"), (None, "missing")])
def test_files_are_still_judged_when_the_load_test_cannot_run(tmp_path, content, state):
    """26 December 2026, in a VM: the load test could not start, and Setup went on with damaged files."""
    folder = tmp_path / "files"
    folder.mkdir()
    for name in FILES if content is not None else ():
        (folder / name).write_bytes(content)
    subprocess.run(
        ["pwsh", "-NoProfile", "-File", str(BOOTSTRAP), "-Mode", "vcpp-check", "-RuntimeBase", "runtime",
         "-StateFile", "vcpp.env", "-LogFile", "log.txt"],
        check=True, capture_output=True, timeout=120, cwd=tmp_path, env={**os.environ, "STEMWERK_VCPP_DIR": str(folder)},
    )
    result = dict(line.split("=", 1) for line in (tmp_path / "vcpp.env").read_text(encoding="utf-8").splitlines())
    # These stand-ins carry no version, so a sound one counts as old.
    assert result["STATE"] == state
    assert len([name for name in result["FILES"].split(",") if name]) == (0 if state == "old" else len(FILES))
    assert "load test could not run" in (tmp_path / "log.txt").read_text(encoding="utf-8")


def test_the_check_does_not_need_a_compiler():
    text = BOOTSTRAP.read_text(encoding="utf-8-sig")
    check = text[text.index("function New-LibraryLoader"):text.index("function Get-VisualCppRegistryVersion")]
    assert "Add-Type -" not in check
    # The installation step itself runs in a 32-bit PowerShell and must look at the 64-bit files.
    assert '"Sysnative"' in check and '"unknown"' not in check


def test_a_failed_setup_names_damaged_visual_cpp_files():
    wizard = SETUP.with_name("STEMwerk_Wizard_Components.iss").read_text(encoding="utf-8-sig")
    code = wizard[wizard.index("function FailureCode: string;"):wizard.index("function FailureCauseText: string;")]
    assert "ReadInstallerResult('VCPP_RUNTIME_STATUS') <> ''" in code and "Result := 'vcpp_files'" in code
    page = SETUP.with_name("STEMwerk_Setup_Result.iss").read_text(encoding="utf-8-sig")
    assert page.count("Code = 'vcpp_files'") == 2 and wizard.count("Code = 'vcpp_files'") == 1
    bootstrap = BOOTSTRAP.read_text(encoding="utf-8-sig")
    # Both places that ask the registry also ask the files, and the files have the last word.
    assert bootstrap.count("LogVisualCppRuntimeStatus\n    LogVisualCppFileStatus") == 1
    assert bootstrap.count("\nLogVisualCppRuntimeStatus\nLogVisualCppFileStatus") == 1


@windows
def test_absent_files_are_missing(tmp_path):
    (tmp_path / "empty").mkdir()
    result = _check(tmp_path, tmp_path / "empty")
    assert result["STATE"] == "missing" and len(result["FILES"].split(",")) == len(FILES)


HARNESS = """
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{bootstrap}', [ref]$null, [ref]$null)
$f = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Install-LocalVisualCpp" }}, $true)
Invoke-Expression $f.Extent.Text
$msvcRuntimeVersion = "1.2.3"
function LogLine($m) {{ "LINE $m" }}
function LogProgress($m) {{ "LINE $m" }}
function Test-VisualCppRuntime {{ return @{{ State = "{state}" }} }}
function InstallWithPipAllowOnlineFallback($python, $arguments, $what) {{
    [IO.File]::WriteAllText("{root}/pip.txt", ($arguments -join " "))
    if ({works}) {{ [IO.File]::WriteAllText("{root}/msvcp140.dll", "x") }}
    return {works}
}}
Install-LocalVisualCpp "{root}/Scripts/python.exe" | Out-Host
"""


@pytest.mark.skipif(shutil.which("pwsh") is None and os.name != "nt", reason="needs PowerShell")
@pytest.mark.parametrize("state,works,fetched,used", [
    ("ok", "$true", False, False),
    ("damaged", "$true", True, True),
    ("missing", "$true", True, True),
    ("old", "$true", True, True),
    ("damaged", "$false", True, False),
])
def test_stemwerk_gets_its_own_files_only_when_windows_has_none_that_work(tmp_path, state, works, fetched, used):
    root = tmp_path / "venv"
    site = root / "Lib" / "site-packages"
    site.mkdir(parents=True)
    script = tmp_path / "local.ps1"
    script.write_text(HARNESS.format(bootstrap=BOOTSTRAP, root=root.as_posix(), state=state, works=works), encoding="utf-8-sig")
    shell = "powershell" if os.name == "nt" else "pwsh"
    subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                   check=True, capture_output=True, timeout=120)
    assert (root / "pip.txt").is_file() == fetched
    if fetched:
        assert "msvc-runtime==1.2.3" in (root / "pip.txt").read_text()
    line = site / "stemwerk_msvc.pth"
    assert line.is_file() == used
    if used:
        # Python runs a line of such a file only when it starts with "import".
        assert line.read_bytes() == b"import os, sys; os.add_dll_directory(sys.prefix)\r\n"


def test_every_runtime_gets_the_files_before_its_packages():
    text = BOOTSTRAP.read_text(encoding="utf-8-sig")
    assert text.count("    Install-LocalVisualCpp $drumsepPython\n    InstallWithPip $drumsepPython") == 3
    assert text.count("        Install-LocalVisualCpp $python\n        $pipBootstrap =") == 1


def test_setup_does_not_need_administrator_rights_for_visual_cpp():
    for name in ("STEMwerk.iss", "STEMwerk_Wizard_Components.iss"):
        text = SETUP.with_name(name).read_text(encoding="utf-8-sig")
        assert "vcpp-install" not in text and "VcppInstalling" not in text
    assert "vc_redist" not in BOOTSTRAP.read_text(encoding="utf-8-sig")


def test_files_used_before_the_installation_come_first_in_the_archive():
    """With solid compression Setup unpacks everything in front of a file to reach it."""
    setup = SETUP.read_text(encoding="utf-8-sig")
    files = setup[setup.index("\n[Files]"):setup.index("\n[UninstallDelete]")]
    first_payload = files.index("STEMwerk_Windows_Payload.iss")
    for name in ("STEMwerk_Detect_Gpu.ps1", "STEMwerk_Setup_Support.ps1", "STEMwerk_Bootstrap_Windows.ps1"):
        assert files.count(f'{name}"; Flags: dontcopy') == 1
        assert files.index(f'{name}"; Flags: dontcopy') < first_payload
