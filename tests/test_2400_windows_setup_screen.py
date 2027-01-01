"""Windows Setup inside REAPER shows the shared component screen and installs nothing."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests/support/run_windows_setup_screen_headless.lua"
HELPER = ROOT / "scripts/reaper/_internal/stemwerk_component_setup.py"
IDS = ("normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb")
LUA = shutil.which("lua")

windows_screen = pytest.mark.skipif(sys.platform != "win32" or not LUA, reason="needs Windows and lua")


def helper_result(drum_state):
    """The fields the screen reads from a Windows DirectML `inspect`."""
    readiness = {
        cid: {"cpu": "ready", "directml": "ready", "models_ready": True} for cid in IDS
    }
    readiness["drum_separation"] = {"cpu": drum_state, "directml": drum_state, "models_ready": True}
    return {
        "event": "result", "ok": True, "readiness": readiness,
        "state": {"selected": ["normal_stems", "drum_separation"], "ambiguous": [],
                  "backend": "directml", "backend_mode": "auto"},
        "hardware": [{"name": "AMD Radeon RX 9070", "label": "AMD Radeon RX 9070",
                      "vendor": "amd", "backend": "directml"}],
        "supported_backends": ["auto", "cpu", "directml"], "recommended_backend": "directml",
        "preferred_backend": "auto", "backend_mode": "auto", "effective_backend": "directml",
        "runtime_present": True, "removable_count": 0, "verify_only": False,
        "operations": {"runtime": {}, "models": {}, "remove_components": [], "remove_assets": []},
        "plan": {"components": ["normal_stems", "drum_separation"], "download_bytes": 0,
                 "local_bytes": 0, "model_bytes": 0, "assets": {}, "runtimes": {}},
        "estimates": {cid: {"download_bytes": 0, "local_bytes": 0, "model_bytes": 0} for cid in IDS},
    }


def run_screen(tmp_path, scenario, *, drum_state="ready", runtime=True, saved_installer=False, language="en",
               windowless=True):
    base = tmp_path / "runtime (x86) é"
    local = tmp_path / "local"
    work = tmp_path / "work"
    for folder in (base / "state", local / "STEMwerk", work, tmp_path / "temp"):
        folder.mkdir(parents=True, exist_ok=True)
    if runtime:
        python = base / ".venv/Scripts/python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"")
        if windowless:
            python.with_name("pythonw.exe").write_bytes(b"")
    if saved_installer:
        (local / "STEMwerk/installer").mkdir()
        (local / "STEMwerk/installer/STEMwerk-Setup.exe").write_bytes(b"MZ")
    fixture = tmp_path / "result.json"
    fixture.write_text(json.dumps(helper_result(drum_state)) + "\n", encoding="utf-8")
    env = dict(os.environ, LOCALAPPDATA=str(local), TEMP=str(tmp_path / "temp"), TMP=str(tmp_path / "temp"))
    done = subprocess.run(
        [LUA, str(HARNESS), str(ROOT), str(base), str(work), language, scenario, str(fixture)],
        env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    report = {}
    for line in done.stdout.splitlines():
        name, _, value = line.partition("\t")
        report.setdefault(name, []).append(value)
    report["SCREEN"] = "\n".join(report.get("SCREEN", []))
    report["AFTER"] = "\n".join(report.get("AFTER", []))
    report.setdefault("COMMAND", [])
    return report


def helper_commands(report):
    return [command for command in report["COMMAND"] if "--job-prefix" in command]


@windows_screen
@pytest.mark.parametrize("language", ["en", "nl", "de"])
def test_shared_screen_with_verified_components(tmp_path, language):
    report = run_screen(tmp_path, "enter", language=language)
    screen = report["SCREEN"]
    assert "DirectML" in screen and "AMD Radeon RX 9070" in screen
    assert report["TITLE_INSTALL_BUTTON"] == ["true"]
    # Everything ready: the green Close has the default focus, so Enter closes.
    assert report["CLOSED_BY_ENTER"] == ["true"]
    commands = helper_commands(report)
    assert len(commands) == 1 and '"inspect"' in commands[0] and '"apply"' not in commands[0]
    assert " -I -B " in commands[0]


@windows_screen
def test_selecting_a_component_changes_and_installs_nothing(tmp_path):
    report = run_screen(tmp_path, "toggle")
    commands = helper_commands(report)
    assert len(commands) == 1 and '"inspect"' in commands[0]
    assert len(report["COMMAND"]) == 1


@windows_screen
def test_change_or_repair_opens_the_saved_installer(tmp_path):
    report = run_screen(tmp_path, "open_installer", drum_state="runtime_unverified", saved_installer=True)
    opened = [command for command in report["COMMAND"] if command.startswith("explorer.exe")]
    assert len(opened) == 1 and opened[0].endswith('\\STEMwerk\\installer\\STEMwerk-Setup.exe"')
    assert "The STEMwerk installer is opening" in report["AFTER"]
    assert not any('"apply"' in command for command in report["COMMAND"])


@windows_screen
def test_without_a_saved_installer_the_download_page_opens(tmp_path):
    report = run_screen(tmp_path, "open_installer", drum_state="runtime_unverified")
    assert 'explorer.exe "https://github.com/flarkflarkflark/STEMwerk-reaper/releases/latest"' in report["COMMAND"]
    assert "download page" in report["AFTER"]


@windows_screen
def test_without_a_runtime_nothing_is_started(tmp_path):
    report = run_screen(tmp_path, "open_installer", runtime=False)
    assert helper_commands(report) == []
    assert "runtime is not installed" in report["SCREEN"]
    assert any(command.startswith("explorer.exe") for command in report["COMMAND"])


def test_windows_dispatch_uses_the_shared_screen():
    setup = (ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Internal.lua").read_text(encoding="utf-8")
    assert re.search(r'if OS == "Linux" or OS == "macOS" or OS == "Windows" then\s+'
                     r'startModularComponentSetup\(runtime, separatorScript\)', setup)


def run_job(tmp_path, action, extra=()):
    prefix = tmp_path / "job dir é" / "run"
    prefix.parent.mkdir()
    base, models = tmp_path / "base", tmp_path / "models"
    base.mkdir()
    models.mkdir()
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(HELPER), "--job-prefix", str(prefix), action,
         "--base", str(base), "--models", str(models), *extra],
        capture_output=True, text=True, timeout=120)

    def read(name):
        path = Path(f"{prefix}.{name}")
        return path.read_text(encoding="utf-8") if path.exists() else None

    return done, read, base


@pytest.mark.parametrize("action", ["apply", "recover-drum", "migrate-drum-receipts", "verify-models"])
def test_job_mode_refuses_every_action_that_can_change_something(tmp_path, action):
    done, read, base = run_job(tmp_path, action, ["--consent"])
    assert done.returncode == 2 and read("done") == "2"
    assert "read-only" in read("errors")
    assert read("events") == "" and list(base.iterdir()) == []


def test_job_mode_writes_the_result_and_exit_code(tmp_path):
    done, read, base = run_job(tmp_path, "inspect", ["--progress-events"])
    assert done.stdout == "" and read("pid").isdigit()
    assert read("done") == str(done.returncode)
    result = json.loads(read("events").strip().splitlines()[-1])
    assert result["event"] == "result"
    assert list(base.iterdir()) == []


@windows_screen
@pytest.mark.parametrize("windowless", [True, False])
def test_helper_starts_without_a_console_window(tmp_path, windowless):
    report = run_screen(tmp_path, "enter", windowless=windowless)
    command = helper_commands(report)[0]
    expected = "pythonw.exe" if windowless else "python.exe"
    assert command.split('"')[1].endswith("\\.venv\\Scripts\\" + expected)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console windows")
def test_programs_started_by_a_job_get_no_console_window(tmp_path):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        pytest.skip("this Python has no pythonw.exe")
    out = tmp_path / "window.txt"
    child = "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"
    parent = (
        "import pathlib, subprocess, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import stemwerk_component_setup as helper\n"
        "with helper.hidden_child_windows():\n"
        "    done = subprocess.run([sys.argv[2], '-c', sys.argv[3]], capture_output=True, text=True)\n"
        "pathlib.Path(sys.argv[4]).write_text(done.stdout.strip())\n"
    )
    python = Path(sys.executable).with_name("python.exe")
    subprocess.run([str(pythonw), "-B", "-c", parent, str(HELPER.parent), str(python), child, str(out)],
                   check=True, timeout=120)
    assert out.read_text() == "0"
