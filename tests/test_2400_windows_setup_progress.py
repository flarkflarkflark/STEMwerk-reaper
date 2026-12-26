"""Windows installer progress page: four true steps, chosen components, real megabytes, safe cancel."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INTERNAL = REPO / "scripts/reaper/_internal"
INSTALLER = REPO / "installer/windows/STEMwerk_Installer_Windows.ps1"
WIZARD = REPO / "installer/windows/STEMwerk.iss"
BOOTSTRAP = REPO / "scripts/reaper/STEMwerk_Bootstrap_Windows.ps1"
POWERSHELL = shutil.which("powershell")

sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup  # noqa: E402

windows_only = pytest.mark.skipif(os.name != "nt" or not POWERSHELL, reason="Windows PowerShell required")


def _plus_apply(tmp_path, monkeypatch, download, events):
    """Apply Vocals HQ and De-Reverb on a stand-in runtime with a stubbed transport."""
    base, cache = tmp_path / "runtime", tmp_path / "models"
    plan = setup.resolve(["vocals_hq", "vocal_dereverb"], "Linux", "x86_64")
    monkeypatch.setattr(setup, "runtime_probes", lambda *args: {"main": {"cpu": True}})
    monkeypatch.setattr(setup.wheel_cache, "is_offline_env", lambda: False)
    monkeypatch.setattr(setup, "asset_status", lambda path, entry:
                        "missing" if entry["model"] in ("vocals_hq", "dereverb") and not path.is_file() else "ok")
    monkeypatch.setattr(setup, "bootstrap", lambda *args: pytest.fail("no runtime work before a stop"))
    monkeypatch.setattr(setup.provision, "_download_once", download)
    cancel = tmp_path / "cancel.flag"
    monkeypatch.setenv("STEMWERK_CANCEL_FILE", str(cancel))

    def run():
        return setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cpu", None, events.append)

    return base, cache, cancel, run


def test_stop_during_a_model_download_removes_the_partial_file_and_keeps_the_state(tmp_path, monkeypatch):
    events = []

    def download(url, part, size, *, opener, timeout, on_progress):
        # Normal stems is verified without a download; the first transfer is Vocals HQ.
        Path(part).write_bytes(b"partial")
        cancel.write_text("cancel")
        on_progress(size // 2)
        pytest.fail("the progress report must stop the download")

    base, cache, cancel, run = _plus_apply(tmp_path, monkeypatch, download, events)
    monkeypatch.setattr(setup, "ensure_runtime", lambda *args, **kwargs: None)
    original = setup.readiness
    monkeypatch.setattr(setup, "readiness", lambda *args, **kwargs: {
        cid: {"cpu": "ready"} for cid in original(*args, **kwargs)})
    with pytest.raises(setup.SetupCancelled):
        run()
    assert not list(cache.glob("*")), "no model file and no .part left behind"
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert state["selected"] == ["normal_stems"], "the finished component stays, the stopped one is not added"
    assert "vocals_hq" not in state.get("component_verification", {}), "not recorded as a failure"


def test_stop_before_a_component_starts_touches_nothing(tmp_path, monkeypatch):
    events = []
    base, cache, cancel, run = _plus_apply(tmp_path, monkeypatch, lambda *a, **k: pytest.fail("no download"), events)
    cancel.write_text("cancel")
    with pytest.raises(setup.SetupCancelled):
        run()
    assert not [e for e in events if e.get("event") == "component_start"]


def test_only_the_chosen_components_are_announced_with_a_counter(tmp_path, monkeypatch):
    events = []
    base, cache = tmp_path / "runtime", tmp_path / "models"
    plan = setup.resolve(["vocals_hq"], "Linux", "x86_64")
    monkeypatch.setattr(setup, "runtime_probes", lambda *args: {"main": {"cpu": True}})
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *args: None)
    monkeypatch.setattr(setup, "ensure_runtime", lambda *args, **kwargs: None)
    setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cpu", None, events.append)
    started = [(e["component"], e["index"], e["count"]) for e in events if e.get("event") == "component_start"]
    assert started == [("normal_stems", 1, 2), ("vocals_hq", 2, 2)]
    assert not [e for e in events if e.get("component") == "drum_separation"]


def test_a_stop_request_is_only_read_from_the_named_file(tmp_path):
    assert not setup.cancel_requested({})
    flag = tmp_path / "flag"
    assert not setup.cancel_requested({"STEMWERK_CANCEL_FILE": str(flag)})
    flag.write_text("x")
    assert setup.cancel_requested({"STEMWERK_CANCEL_FILE": str(flag)})


def _installer_functions(tmp_path, body):
    """Run the progress functions of the installer script on stand-in folders."""
    script = tmp_path / "case.ps1"
    script.write_text(
        '$ErrorActionPreference = "Stop"\n'
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:STEMWERK_TEST_SCRIPT, [ref]$null, [ref]$null)\n"
        "foreach ($f in $ast.FindAll({ param($n) $n -is "
        "[System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) { . ([scriptblock]::Create($f.Extent.Text)) }\n"
        "$logDir = $env:STEMWERK_TEST_DIR\n"
        '$logFile = Join-Path $logDir "bootstrap.log"\n'
        "$source = Get-Content -LiteralPath $env:STEMWERK_TEST_SCRIPT -Raw -Encoding UTF8\n"
        '$start = $source.IndexOf(\'$progressFile = \')\n'
        "$end = $source.IndexOf('function Save-SetupProgress')\n"
        ". ([scriptblock]::Create($source.Substring($start, $end - $start)))\n" + body, encoding="utf-8-sig")
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={**os.environ, "STEMWERK_TEST_SCRIPT": str(INSTALLER), "STEMWERK_TEST_DIR": str(tmp_path)},
        capture_output=True, text=True, errors="replace", timeout=120, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _progress(tmp_path):
    lines = (tmp_path / "installer_progress.env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line)


@windows_only
def test_download_progress_counts_a_shared_file_once_and_never_goes_back(tmp_path):
    body = (
        'Enter-SetupStage 3 "Components" 15\n'
        "$script:progress.TOTAL_BYTES = [int64]1000\n"
        'function e($json) { Write-ProgressEvent ($json | ConvertFrom-Json) }\n'
        'e \'{"event":"component_start","component":"vocals_hq","index":1,"count":2}\'\n'
        'e \'{"event":"stage","stage":"model_download","component":"vocals_hq"}\'\n'
        'e \'{"event":"progress","file":"shared.ckpt","bytes":600}\'\n'
        'e \'{"event":"progress","file":"shared.ckpt","bytes":900}\'\n'
        'e \'{"event":"component_ready","component":"vocals_hq"}\'\n'
        '"first=$($script:progress.PERCENT)"\n'
        'e \'{"event":"component_start","component":"vocal_dereverb","index":2,"count":2}\'\n'
        'e \'{"event":"stage","stage":"model_download","component":"vocal_dereverb"}\'\n'
        'e \'{"event":"progress","file":"fox.onnx","bytes":100}\'\n'
    )
    out = _installer_functions(tmp_path, body)
    progress = _progress(tmp_path)
    assert progress["STAGE"] == "3" and progress["COMPONENT"] == "vocal_dereverb"
    assert (progress["INDEX"], progress["COUNT"], progress["ACTIVITY"]) == ("2", "2", "download")
    assert (progress["DONE_BYTES"], progress["TOTAL_BYTES"]) == ("1000", "1000")
    assert int(progress["PERCENT"]) >= int(out.split("first=")[1].split()[0])
    log = (tmp_path / "bootstrap.log").read_text(encoding="ascii")
    assert "[3/4] Components" in log
    assert "Vocals De-Reverb (2 of 2): downloading model files" in log
    assert "Drum" not in log


@windows_only
def test_a_stopped_setup_keeps_installed_components_out_of_the_failed_list(tmp_path):
    body = (
        "$resultFile = Join-Path $logDir 'installer_result.env'\n"
        "$cancelFile = Join-Path $logDir 'installer_cancel.flag'\n"
        "Set-Content -LiteralPath $cancelFile -Value x\n"
        '$selection = @("normal_stems", "vocals_hq", "vocal_dereverb")\n'
        '$installedBefore = @("normal_stems")\n'
        'Stop-Cancelled @("vocals_hq") "directml"\n'
    )
    script = tmp_path / "case.ps1"
    with pytest.raises(AssertionError):
        _installer_functions(tmp_path, body)  # Stop-Cancelled ends the script with exit code 1
    result = (tmp_path / "installer_result.env").read_text(encoding="utf-8")
    assert "STATUS=cancelled" in result and "COMPONENTS_FAILED=vocal_dereverb:cancelled" in result
    assert not (tmp_path / "installer_cancel.flag").exists() and script.exists()


def test_the_installer_page_has_four_translated_steps_and_no_drum_step():
    text = WIZARD.read_text(encoding="utf-8")
    page = WIZARD.with_name("STEMwerk_Setup_Page.iss").read_text(encoding="utf-8")
    for label in ("LText('Preparing', 'Voorbereiden', 'Vorbereiten')",
                  "LText('Python and FFmpeg', 'Python en FFmpeg', 'Python und FFmpeg')",
                  "LText('Components', 'Onderdelen', 'Komponenten')",
                  "LText('Finishing up', 'Afronden', 'Abschließen')"):
        assert label in page
    assert "StepLabelW" not in text and "5. Drum Kit" not in text + page and "4. Core packages" not in text + page
    assert "Name := ComponentCopy(Id);" in page
    assert "WizardForm.CancelButton.OnClick := @InstallCancelClick;" in text
    assert "if FailureCode = 'cancelled' then" in text


def test_ffmpeg_is_prepared_in_the_step_that_names_it():
    installer = INSTALLER.read_text(encoding="utf-8-sig")
    second = installer.split('Enter-SetupStage 2 "Python and FFmpeg"', 1)[1].split('Enter-SetupStage 3', 1)[0]
    assert '"ensure-python"' in second and '"ensure-ffmpeg"' in second
    assert 'if ($Mode -eq "ensure-ffmpeg") {' in BOOTSTRAP.read_text(encoding="utf-8-sig")


def test_cancel_and_the_title_bar_cross_ask_the_same_question():
    page = WIZARD.read_text(encoding="utf-8")
    wizard = (REPO / "installer/windows/STEMwerk_Wizard_Components.iss").read_text(encoding="utf-8")
    # Setup disables its whole window while a script runs; a lit button alone ignores the mouse.
    assert "EnableWindow(WizardForm.Handle, True);" in page
    assert "if CancelAsking or CancelRequested or not CanCancelNow then" in page
    handler = wizard.split("procedure CancelButtonClick(", 1)[1].split("\nend;", 1)[0]
    assert "(CurPageID = wpInstalling) and CancelHooked" in handler
    assert "Cancel := False;" in handler and "InstallCancelClick(" in handler
    assert "' (' + Reason + ')'" not in wizard, "reason codes stay in the log"


def test_the_log_on_the_page_names_steps_and_components_like_the_bars():
    page = WIZARD.read_text(encoding="utf-8")
    translate = page.split("function LocalizedSetupLog(", 1)[1].split("procedure UpdateLogMemo;", 1)[0]
    installer = INSTALLER.read_text(encoding="utf-8-sig")
    # Every phrase the page translates is one the script really writes.
    for title in ("Preparing", "Python and FFmpeg", "Components", "Finishing up"):
        assert f'"{title}"' in installer and f"] {title}'" in translate
    for name in ("Stem Split", "Kit Split", "Vocals HQ", "Vocals De-Reverb"):
        assert f'"{name}"' in installer and f"'{name}'" in translate
    for words in ("checking", "verifying", "downloading model files", "copying model files from your folder",
                  "installing the software", "ready"):
        assert f'"{words}"' in installer and f"'): {words}'" in translate
    assert "VisibleText := LocalizedSetupLog(FilterVisibleLogText(Text));" in page


def test_the_title_names_the_component_that_is_installed_after_the_audio_engine():
    page = (Path(__file__).resolve().parents[1] / "installer/windows/STEMwerk_Setup_Page.iss").read_text(encoding="utf-8-sig")
    step = page[page.index("else if Activity = 'runtime' then"):page.index("else if Activity = 'verify' then")]
    assert step.index("SpPartState('engine') = 'installing'") < step.index("Installing the audio engine") < step.index("Installing %s")
