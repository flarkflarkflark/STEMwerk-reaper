"""Ready and Finished pages of the Windows installer."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = ROOT / "installer/windows"
ISS = (WINDOWS / "STEMwerk.iss").read_text(encoding="utf-8")
WIZARD = (WINDOWS / "STEMwerk_Wizard_Components.iss").read_text(encoding="utf-8")


def routine(text: str, name: str) -> str:
    start = re.search(rf"^(?:function|procedure) {name}\b", text, re.MULTILINE).start()
    return text[start:text.index("\nend;", start)]


def test_our_button_captions_fit_the_standard_wizard_button():
    """Inno sizes the buttons for its own captions, the longest being about thirteen characters."""
    page = routine(ISS, "CurPageChanged")
    captions = re.findall(r"NextButton\.Caption := LText\('([^']*)', '([^']*)', '([^']*)'\)", page)
    assert len(captions) == 3
    for english, dutch, german in captions:
        assert max(len(english), len(dutch), len(german)) <= 10
    assert page.index("LText('Repair', 'Herstellen', 'Reparieren')") < page.index("NameTheReadyButton;")


def test_the_ready_text_names_the_button_that_is_shown():
    body = routine(ISS, "NameTheReadyButton")
    assert "ButtonText := WizardForm.NextButton.Caption;" in body
    assert body.count("%s") == 3 and "[ButtonText]" in body


def test_every_setup_failure_code_has_its_own_sentence():
    installer = (WINDOWS / "STEMwerk_Installer_Windows.ps1").read_text(encoding="utf-8")
    worker = (ROOT / "scripts/reaper/_internal/stemwerk_component_setup.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'Stop-Installer "([a-z_]+)"', installer))
    codes |= set(re.findall(r'"(model_[a-z_]+)"', re.search(r"DOWNLOAD_FAILURES = \{[^}]*\}", worker).group()))
    codes |= {"model_download_offline", "local_source_invalid", "insufficient_space", "operation_in_progress"}
    cause = routine(WIZARD, "FailureCauseText")
    named = set(re.findall(r"Code = '([a-z_]+)'", cause))
    # These two have no cause of their own to name: the log does.
    assert codes - named == {"plan_failed", "unsafe_setup_path"}
    assert "The setup log names the cause." in cause
    for english, dutch, german in re.findall(r"LText\('([^']*)',\s*'([^']*)',\s*'([^']*)'\)", cause):
        assert english and dutch and german


def test_the_failure_page_shows_the_cause_and_the_file_names():
    assert "FailureCauseText + #13#10" in routine(ISS, "BuildFinishedFailureSummaryText")
    assert "ComponentImportFiles(Entry)" in routine(WIZARD, "FailedImportNames")
    assert "Result := Result + FailedImportNames;" in routine(WIZARD, "FailureCauseText")


def test_the_setup_log_is_preselected_only_after_a_failure():
    entries = [line for line in ISS.splitlines() if 'Description: "{cm:RunOpenLog}"' in line]
    assert len(entries) == 2
    success, failure = entries
    assert "unchecked" in success and "Check: IsBootstrapSucceeded" in success
    assert "unchecked" not in failure and "Check: IsBootstrapFailed" in failure


def test_component_sizes_do_not_count_the_shared_model_twice():
    wizard = WIZARD
    size = wizard.split("function ComponentSizeText(", 1)[1].split("\nend;", 1)[0]
    assert "RemainingDownloadBytes(Id)" in size
    remaining = wizard.split("function RemainingDownloadBytes(", 1)[1].split("\nend;", 1)[0]
    assert "Result := Result - ComponentDownloadBytes('vocals_hq')" in remaining
    assert "%s and %s is counted once" in wizard and "De-Reverb delen" not in wizard


def test_a_failed_setup_shows_only_the_log_folder_and_setup_does_not_wait_for_notepad():
    page = ISS
    assert "Shown := BootstrapSucceeded or (i = 3);" in page
    for line in page.splitlines():
        if line.startswith('Filename: "{sys}\\notepad.exe"'):
            assert " nowait;" in line, line
