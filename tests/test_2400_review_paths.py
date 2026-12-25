"""Windows paths with non-ASCII letters and [ ] in state, log and progress files."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INSTALLER_DIR = REPO / "installer/windows"
INSTALLER_SCRIPT = INSTALLER_DIR / "STEMwerk_Installer_Windows.ps1"
BOOTSTRAP = REPO / "scripts/reaper/STEMwerk_Bootstrap_Windows.ps1"
POWERSHELL = shutil.which("powershell")

windows_only = pytest.mark.skipif(os.name != "nt" or not POWERSHELL, reason="Windows PowerShell required")

USER = "Jörg [x]"

STUB_SETUP = """import json, os, sys
with open(os.environ["STEMWERK_TEST_CALLS"], "a", encoding="utf-8") as calls:
    calls.write(json.dumps({"python": sys.executable, "args": sys.argv[1:]}) + "\\n")
result = {"event": "result", "ok": True}
if sys.argv[1] == "plan":
    result.update(plan_id="a" * 64, effective_backend="cpu", verify_only=False,
                  storage_estimate={"model_download_bytes": 0})
print(json.dumps(result))
"""


def _installation(tmp_path):
    """A user profile with non-ASCII letters and brackets, whose runtime uses a Python inside it."""
    profile = tmp_path / USER
    app = profile / "scripts"
    (app / "_internal").mkdir(parents=True)
    shutil.copy(INSTALLER_SCRIPT, app)
    shutil.copy(BOOTSTRAP, app)
    (app / "_internal/stemwerk_component_setup.py").write_text(STUB_SETUP, encoding="utf-8")
    interpreter = profile / "py"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(interpreter)], check=True, timeout=120)
    base = profile / "STEMwerk"
    (base / ".venv").mkdir(parents=True)
    (base / ".venv/pyvenv.cfg").write_text(f"home = {interpreter / 'Scripts'}\n", encoding="utf-8")
    (base / "state").mkdir()
    return profile, app, base, interpreter


@windows_only
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="without FFmpeg on PATH the bootstrap would install one")
def test_setup_runs_and_records_its_state_under_such_a_profile(tmp_path):
    profile, app, base, interpreter = _installation(tmp_path)
    models = profile / "my models"
    models.mkdir()
    tool = str(base / "bin/ffmpeg.exe")
    (base / "state/bootstrap.env").write_text(f"STATUS=ok\nFFMPEG_PATH={tool}\n", encoding="utf-8")
    calls = tmp_path / "calls.jsonl"

    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(app / INSTALLER_SCRIPT.name),
         "-RuntimeBase", str(base), "-ModelDir", str(models), "-Components", "normal_stems", "-Backend", "cpu"],
        env={**os.environ, "STEMWERK_TEST_CALLS": str(calls)},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=240, check=False)

    logs = "".join(path.read_text(encoding="utf-8", errors="replace") for path in sorted((base / "logs").glob("*")))
    assert result.returncode == 0, result.stdout + result.stderr + logs
    runs = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    # The interpreter path travelled through the bootstrap's verdict unchanged.
    assert {os.path.normcase(run["python"]) for run in runs} == {os.path.normcase(interpreter / "Scripts/python.exe")}
    assert runs[0]["args"][runs[0]["args"].index("--models") + 1] == str(models)
    assert (base / "state/installer_result.env").read_text(encoding="utf-8").startswith("STATUS=ok")
    assert (base / "state/model_dir.txt").read_text(encoding="utf-8") == str(models)
    assert str(base) in (base / "logs/bootstrap.log").read_text(encoding="utf-8")
    assert "STAGE=4" in (base / "logs/installer_progress.env").read_text(encoding="utf-8")
    state = (base / "state/bootstrap.env").read_text(encoding="utf-8").splitlines()
    assert f"FFMPEG_PATH={tool}" in state
    assert any(line.startswith("INSTALLED_SCRIPTS_BYTES=") for line in state)


def run_bootstrap_functions(tmp_path, base, body):
    """Run functions of the bootstrap on a stand-in runtime folder."""
    script = tmp_path / "case.ps1"
    script.write_text(
        '$ErrorActionPreference = "Stop"\n'
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile("
        "$env:STEMWERK_TEST_SCRIPT, [ref]$null, [ref]$null)\n"
        "foreach ($f in $ast.FindAll({ param($n) $n -is "
        "[System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {\n"
        "    . ([scriptblock]::Create($f.Extent.Text))\n"
        "}\n"
        "$RuntimeBase = $env:STEMWERK_TEST_DIR\n"
        '$StateFile = Join-Path $RuntimeBase "state\\bootstrap.env"\n'
        '$LogFile = Join-Path $RuntimeBase "logs\\components.log"\n'
        "$installerMode = $true\n" + body, encoding="utf-8-sig")
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={**os.environ, "STEMWERK_TEST_SCRIPT": str(BOOTSTRAP), "STEMWERK_TEST_DIR": str(base)},
        capture_output=True, text=True, errors="replace", timeout=120, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


@windows_only
def test_bootstrap_state_and_log_files_keep_the_path(tmp_path):
    base = tmp_path / USER / "STEMwerk"
    (base / "state").mkdir(parents=True)
    (base / "logs").mkdir()
    run_bootstrap_functions(
        tmp_path, base,
        'LogLine ("first " + $RuntimeBase)\n'
        'LogLine ("second " + $RuntimeBase)\n'
        'WriteState "ok" ""\n'
        'WriteBootstrapGuard "ok" "completed"\n'
        'if (-not (TestRuntimeWritable (Join-Path $RuntimeBase "bin"))) { throw "not writable" }\n')
    log = (base / "logs/components.log").read_bytes()
    assert not log.startswith(b"\xef\xbb\xbf")
    assert log.decode("utf-8").splitlines() == [f"first {base}", f"second {base}"]
    state = (base / "state/bootstrap.env").read_bytes()
    assert state.startswith(b"STATUS=ok") and f"RUNTIME_BASE={base}" in state.decode("utf-8").splitlines()
    assert (base / "state/bootstrap.guard").read_bytes().startswith(b"STATUS=ok")
    assert (base / "bin").is_dir() and not list((base / "bin").iterdir())


@windows_only
def test_the_bundled_ffmpeg_archive_unpacks_under_such_a_profile(tmp_path):
    base = tmp_path / USER / "STEMwerk"
    (base / "ffmpeg").mkdir(parents=True)
    (base / "logs").mkdir()
    archive = base.parent / "ffmpeg-release-essentials.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("ffmpeg-7/bin/ffmpeg.exe", "x")
        handle.writestr("ffmpeg-7/bin/ffprobe.exe", "y")
    run_bootstrap_functions(
        tmp_path, base,
        "$bundledRuntimeMode = $true\n"
        f"$bundledFfmpegZip = '{archive}'\n"
        "function TestFfmpegArchive([string]$Path) { return $true }\n"
        "function TestFfmpegPair([string]$Path) { return @{ Status = 'ok'; FfmpegPath = $Path; FfprobePath = $Path } }\n"
        "$found = InstallFfmpegDirect\n"
        'if (-not $found -or -not (Test-Path -LiteralPath $found)) { throw "not unpacked: $found" }\n')
    assert (base / "ffmpeg/ffmpeg-7/bin/ffmpeg.exe").read_text() == "x"


def test_no_script_writes_state_or_logs_as_ascii_or_with_wildcard_paths():
    for script in (BOOTSTRAP, INSTALLER_SCRIPT):
        text = script.read_text(encoding="utf-8-sig")
        assert "-Encoding ascii" not in text, script.name
        for line in text.splitlines():
            for cmdlet in ("Test-Path", "Remove-Item", "Move-Item", "Copy-Item", "Get-Content", "Add-Content",
                           "Set-Content", "Out-File", "Get-Item ", "Get-ChildItem", "Expand-Archive"):
                if cmdlet in line and "Env:" not in line and not line.lstrip().startswith("#"):
                    assert "-LiteralPath" in line, f"{script.name}: {line.strip()}"


def test_the_installer_pages_read_these_files_as_utf8():
    text = (INSTALLER_DIR / "STEMwerk.iss").read_text(encoding="utf-8")
    for name in ("function ReadBootstrapStatus", "function ReadBootstrapValue", "procedure ReadProgressFile",
                 "function ReadLogTail"):
        body = text.split(name, 1)[1].split("\nfunction ", 1)[0].split("\nprocedure ", 1)[0]
        assert "DecodeText(" in body and "String(" not in body, name


SYSTEM = REPO / "scripts/reaper/_internal/STEMwerk_System.lua"

WORKER = """import os, sys
print("progress Jörg input_found=%s" % os.path.isfile(sys.argv[1]), flush=True)
print("warning Jörg", file=sys.stderr, flush=True)
sys.exit(3 if sys.argv[1].endswith("fail.wav") else 0)
"""


def lua_bytes(data):
    return '"' + "".join(f"\\{byte:03d}" for byte in data) + '"'


@windows_only
@pytest.mark.skipif(not shutil.which("lua"), reason="lua is not installed")
@pytest.mark.parametrize("folder", ["plain", "Jörg", "with [x]", USER])
@pytest.mark.parametrize("source,code", [("in.wav", 0), ("fail.wav", 3)])
def test_the_worker_writes_its_progress_files_under_such_a_folder(tmp_path, folder, source, code):
    """REAPER follows a run through these files. Measured inside REAPER: paths from os.getenv
    (the temp folder) are ANSI bytes, paths from REAPER itself (scripts, media) are UTF-8."""
    profile = tmp_path / folder
    job = profile / "track_1"
    job.mkdir(parents=True)
    worker = profile / "worker.py"
    worker.write_text(WORKER, encoding="utf-8")
    (profile / source).write_bytes(b"x")
    from_reaper = {"separatorScript": worker, "inputFile": profile / source}
    from_environment = {
        "outputDir": job, "stdoutFile": job / "stdout.txt", "stderrFile": job / "stderr.txt",
        "pidFile": job / "pid.txt", "doneFile": job / "done.txt", "exitCodeFile": job / "exit.txt",
        "execLogPath": job / "exec.log", "psPath": job / "launch.ps1", "vbsPath": job / "launch.vbs",
    }
    plain = {"pythonPath": sys.executable, "model": "htdemucs", "device": "cpu", "jobTag": "tag",
             "runId": "run", "jobId": "1", "runDirName": "run", "runStartedUtc": "now", "wait": "yes"}
    table = [f"{key}={lua_bytes(str(value).encode('utf-8'))}" for key, value in {**from_reaper, **plain}.items()]
    table += [f"{key}={lua_bytes(str(value).encode('mbcs'))}" for key, value in from_environment.items()]
    script = tmp_path / "make.lua"
    script.write_text(
        'OS="Windows"\nreaper={GetOS=function() return "Win64" end}\n'
        f"local M=dofile({lua_bytes(str(SYSTEM).encode('mbcs'))})\n"
        f"assert(M.writeWindowsProcessLauncher({{{','.join(table)}}}))\n", encoding="utf-8")
    subprocess.run(["lua", str(script)], check=True, capture_output=True, timeout=60)

    # The route REAPER takes: Windows Script Host starts the PowerShell script, hidden.
    subprocess.run(["wscript.exe", "//B", "//Nologo", str(from_environment["vbsPath"])],
                   capture_output=True, timeout=120, env={**os.environ, "PYTHONUTF8": "1"}, check=True)

    assert (job / "done.txt").read_text().strip() == ("DONE" if code == 0 else "ERROR"), (
        (job / "stderr.txt").read_text(encoding="utf-8", errors="replace") if (job / "stderr.txt").exists() else "")
    assert (job / "exit.txt").read_text().strip() == str(code)
    assert (job / "pid.txt").read_text().strip().isdigit()
    assert (job / "stdout.txt").read_text(encoding="utf-8").strip() == "progress Jörg input_found=True"
    assert (job / "stderr.txt").read_text(encoding="utf-8").strip() == "warning Jörg"


@windows_only
@pytest.mark.parametrize("folder", [
    "D:\\", "C:\\shared models\\", "\\\\nas\\share\\", "C:\\O'Neil\\models", "C:\\Jörg [x]\\new\\tmp",
])
def test_a_model_folder_reaches_the_python_checks_unchanged(tmp_path, folder):
    """A drive root ends in a backslash, which a Python r"..." string cannot."""
    captured = tmp_path / "check.py"
    script = tmp_path / "case.ps1"
    script.write_text(
        '$ErrorActionPreference = "Stop"\n'
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:CASE_SCRIPT, [ref]$null, [ref]$null)\n"
        "foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {\n"
        "    . ([scriptblock]::Create($f.Extent.Text))\n"
        "}\n"
        '$drumsepModelFileName = "model.ckpt"\n'
        'function ResolveWindowsFfmpegPath { param([switch]$AllowInstall) return "ffmpeg.exe" }\n'
        "function InvokeWithResolvedFfmpegEnvironment($Path, $Action) { & $Action }\n"
        "function RunHidden($Exe, $Arguments, $Label) {\n"
        "    [IO.File]::WriteAllText($env:CASE_CODE, $Arguments[1], (New-Object Text.UTF8Encoding($false)))\n"
        "    $global:LASTEXITCODE = 0\n"
        "}\n"
        "Write-Output (VerifyDrumsepCpuLoad $env:ComSpec)\n", encoding="utf-8-sig")
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={**os.environ, "CASE_SCRIPT": str(BOOTSTRAP), "CASE_CODE": str(captured),
             "STEMWERK_COMPONENT_MODEL_DIR": folder},
        capture_output=True, text=True, errors="replace", timeout=120)
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stdout + result.stderr

    fake = tmp_path / "audio_separator"
    fake.mkdir()
    (fake / "__init__.py").write_text("", encoding="ascii")
    (fake / "separator.py").write_text(
        "class Separator:\n"
        "    def __init__(self, model_file_dir, **options):\n"
        "        print(model_file_dir.encode('unicode_escape').decode())\n"
        "    def load_model(self, name):\n"
        "        pass\n", encoding="ascii")
    run = subprocess.run([sys.executable, "-c", captured.read_text(encoding="utf-8")], capture_output=True,
                         text=True, env={**os.environ, "PYTHONPATH": str(tmp_path)}, timeout=60)
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == folder.encode("unicode_escape").decode()


def test_no_folder_is_pasted_into_a_python_raw_string():
    assert 'r"$' not in BOOTSTRAP.read_text(encoding="utf-8")
