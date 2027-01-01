from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WINDOWS_DIR = ROOT / "installer" / "windows"
ISS = WINDOWS_DIR / "STEMwerk.iss"
PAYLOAD_ISS = WINDOWS_DIR / "STEMwerk_Windows_Payload.iss"
BOOTSTRAP = ROOT / "scripts" / "reaper" / "STEMwerk_Bootstrap_Windows.ps1"
LICENSE = WINDOWS_DIR / "STEMwerk_License_Agreement.txt"
INSTALLER = WINDOWS_DIR / "STEMwerk_Installer_Windows.ps1"

SOURCE_RE = re.compile(
    r'^Source: "(?P<source>[^"]+)"; DestDir: "(?P<dest>[^"]+)";',
    re.MULTILINE,
)


def _extract_powershell_function(text: str, name: str) -> str:
    start = text.index(f"function {name}")
    brace = text.index("{", start)
    depth = 0
    in_single = False
    in_double = False
    for index in range(brace, len(text)):
        char = text[index]
        previous = text[index - 1] if index else ""
        if char == "'" and not in_double and previous != "`":
            in_single = not in_single
        elif char == '"' and not in_single and previous != "`":
            in_double = not in_double
        elif not in_single and not in_double:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return text[start : index + 1]
    raise AssertionError(f"unterminated PowerShell function: {name}")


def _run_policy_harness(tmp_path: Path, effective: str, list_throws: bool) -> list[str]:
    function = _extract_powershell_function(
        BOOTSTRAP.read_text(encoding="utf-8-sig"), "LogExecutionPolicyStatus"
    )
    list_behavior = (
        'throw "scope probe unavailable"'
        if list_throws
        else "return @([pscustomobject]@{Scope='Process'; ExecutionPolicy='Undefined'})"
    )
    harness = tmp_path / "policy-harness.ps1"
    harness.write_text(
        f"""
$script:Events = [System.Collections.Generic.List[string]]::new()
function LogProgress([string]$Message) {{ $script:Events.Add('PROGRESS=' + $Message) }}
function LogLine([string]$Message) {{ $script:Events.Add('LOG=' + $Message) }}
function LogStatusDetail([string]$Message) {{ $script:Events.Add('DETAIL=' + $Message) }}
function Set-Status([string]$State, [string]$Reason) {{ $script:Events.Add('STATUS=' + $State + ':' + $Reason) }}
function Get-ExecutionPolicy {{
  param([switch]$List)
  if ($List) {{ {list_behavior} }}
  return '{effective}'
}}
{function}
LogExecutionPolicyStatus
$script:Events
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-File", str(harness)],
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.splitlines()


def _current_payload_names() -> set[str]:
    mappings = SOURCE_RE.finditer(PAYLOAD_ISS.read_text(encoding="utf-8"))
    return {match["source"].rsplit("\\", 1)[-1] for match in mappings}


def _install_delete_rules() -> list[tuple[str, str]]:
    section = ISS.read_text(encoding="utf-8").split("[InstallDelete]", 1)[1].split("[Files]", 1)[0]
    return re.findall(r'^Type: (\w+); Name: "\{app\}\\([^"]+)"', section, re.MULTILINE)


def _simulate_owned_root_upgrade(root: Path, bundled: bool) -> None:
    # Mirrors the installer contract: apply the real [InstallDelete] rules to the
    # app root, then stage the current manifest. Runtime/models live outside it.
    for kind, pattern in _install_delete_rules():
        for child in list(root.glob(pattern)):
            if child.is_dir() and kind == "filesandordirs":
                shutil.rmtree(child)
            elif child.is_file():
                child.unlink()
    for name in _current_payload_names():
        (root / name).write_text("current", encoding="utf-8")
    if bundled:
        bundled_root = root / "_bundled"
        (bundled_root / "python").mkdir(parents=True)
        (bundled_root / "ffmpeg").mkdir(parents=True)
        (bundled_root / "python" / "python-3.11.8-amd64.exe").write_bytes(b"python")
        (bundled_root / "ffmpeg" / "ffmpeg-release-essentials.zip").write_bytes(b"ffmpeg")


def test_installer_replaces_only_the_owned_application_root(tmp_path: Path) -> None:
    text = ISS.read_text(encoding="utf-8")
    rules = _install_delete_rules()
    assert rules
    # Never a catch-all: /DIR= can point {app} at a folder with other scripts.
    assert not [pattern for _, pattern in rules if pattern.startswith("*")]
    install_delete = text.split("[InstallDelete]", 1)[1].split("[Files]", 1)[0]
    assert install_delete.count("Check: IsOwnedAppDir") == len(rules)
    uninstall_delete = text.split("[UninstallDelete]", 1)[1].split("[Icons]", 1)[0]
    app_rules = [line for line in uninstall_delete.splitlines() if "{app}\\" in line]
    assert app_rules and all(line.endswith("Check: IsOwnedAppDir") for line in app_rules)
    assert 'Type: filesandordirs; Name: "{userappdata}\\REAPER\\Scripts\\*"' not in text

    app = tmp_path / "STEMwerk-reaper"
    (app / "Data").mkdir(parents=True)
    (app / "my_own_script.lua").write_text("user", encoding="utf-8")
    (app / "Data" / "notes.ini").write_text("user", encoding="utf-8")
    (app / "_internal").mkdir()
    (app / "_internal" / "STEMwerk_Old_Module.lua").write_text("stale", encoding="utf-8")
    _simulate_owned_root_upgrade(app, bundled=False)

    assert (app / "my_own_script.lua").read_text(encoding="utf-8") == "user"
    assert (app / "Data" / "notes.ini").exists()
    assert not (app / "_internal" / "STEMwerk_Old_Module.lua").exists()


def test_online_upgrade_removes_legacy_platform_files_and_stale_bundle(tmp_path: Path) -> None:
    app = tmp_path / "REAPER" / "Scripts" / "STEMwerk-reaper"
    app.mkdir(parents=True)
    for stale in (
        "STEMwerk_Bootstrap_Linux.sh",
        "STEMwerk_Bootstrap_Linux_Launcher.sh",
        "STEMwerk_Bootstrap_macOS.sh",
    ):
        (app / stale).write_text("legacy", encoding="utf-8")
    (app / "_bundled" / "ffmpeg").mkdir(parents=True)
    (app / "_bundled" / "ffmpeg" / "ffmpeg-release-essentials.zip").write_bytes(b"old")

    _simulate_owned_root_upgrade(app, bundled=False)

    assert not (app / "STEMwerk_Bootstrap_Linux.sh").exists()
    assert not (app / "STEMwerk_Bootstrap_Linux_Launcher.sh").exists()
    assert not (app / "STEMwerk_Bootstrap_macOS.sh").exists()
    assert not (app / "_bundled").exists()
    assert (app / "STEMwerk_Bootstrap_Windows.ps1").exists()


def test_bundled_upgrade_replaces_the_old_bundle(tmp_path: Path) -> None:
    app = tmp_path / "REAPER" / "Scripts" / "STEMwerk-reaper"
    (app / "_bundled" / "obsolete").mkdir(parents=True)
    (app / "_bundled" / "obsolete" / "2.3.0.4.txt").write_text("old", encoding="utf-8")

    _simulate_owned_root_upgrade(app, bundled=True)

    assert not (app / "_bundled" / "obsolete").exists()
    assert (app / "_bundled" / "python" / "python-3.11.8-amd64.exe").is_file()
    assert (app / "_bundled" / "ffmpeg" / "ffmpeg-release-essentials.zip").is_file()


def test_runtime_and_model_cache_are_outside_owned_application_cleanup(tmp_path: Path) -> None:
    app = tmp_path / "AppData" / "Roaming" / "REAPER" / "Scripts" / "STEMwerk-reaper"
    models = tmp_path / "AppData" / "Local" / "STEMwerk" / "models"
    app.mkdir(parents=True)
    models.mkdir(parents=True)
    checkpoint = models / "cached-model.ckpt"
    checkpoint.write_bytes(b"preserve-me")

    _simulate_owned_root_upgrade(app, bundled=False)

    assert checkpoint.read_bytes() == b"preserve-me"


def test_clean_runtime_remains_opt_in() -> None:
    text = ISS.read_text(encoding="utf-8")
    assert 'Name: "cleanup_runtime"' in text
    assert "if WizardIsTaskSelected('cleanup_runtime') then" in text
    assert "Result := Result + ' -CleanRuntime'" in text


def test_normal_windows_install_offers_no_model_purge_option() -> None:
    # 2.3.1.1 policy cleanup: normal Windows Setup/Repair must never offer to
    # remove cached models. The whole feature (task checkbox, its label in
    # all three languages, the code that turned the checkbox into a
    # -CleanModels argument, and the finished-page summary line) must be
    # completely absent from the source -- not merely unchecked by default --
    # so neither the online/thin nor the bundled Inno preprocessor branch can
    # possibly define or activate it.
    text = ISS.read_text(encoding="utf-8")
    assert 'cleanup_models' not in text
    assert 'CleanModels' not in text
    assert 'TaskCleanupModels' not in text
    assert 'remove cached models' not in text.lower()


def test_online_and_bundled_iss_variants_cannot_activate_the_old_task() -> None:
    # The removed task was previously the only thing gated by
    # "#if BundleRuntime != \"1\"" (online/thin only); that whole conditional
    # branch is gone now, which on its own proves neither variant can define
    # it. Assert both facts explicitly: the dispatch call is gone, and the
    # bundled-only branch (still needed for the bundled runtime payload
    # itself) is untouched, so this isn't a case of the whole preprocessor
    # mechanism having been accidentally deleted.
    text = ISS.read_text(encoding="utf-8")
    assert "WizardIsTaskSelected('cleanup_models')" not in text
    assert '#if BundleRuntime != "1"' not in text
    assert '#if BundleRuntime == "1"' in text


def test_windows_installer_powershell_has_no_hidden_model_purge_equivalent() -> None:
    text = INSTALLER.read_text(encoding="utf-8")
    assert "CleanModels" not in text
    assert "STEMWERK_CLEAN_MODELS" not in text
    assert '"models"' not in text


def test_normal_pre_setup_cleanup_preserves_models() -> None:
    # cleanup_runtime ("Before setup: clean previous runtime state/logs/.venv/cache")
    # is the only remaining pre-setup cleanup task. Its target list, both in
    # the Inno [Code] helper and in the PowerShell installer, must never
    # include "models".
    iss_text = ISS.read_text(encoding="utf-8")
    start = iss_text.index("procedure CleanupRuntimeArtifacts(RemoveModels: Boolean);")
    end = iss_text.index("\nend;", start)
    cleanup_fn = iss_text[start:end]
    unconditional_part, _, guarded_part = cleanup_fn.partition("if RemoveModels")
    assert "'\\models'" not in unconditional_part
    assert "'\\models'" in guarded_part

    installer_text = INSTALLER.read_text(encoding="utf-8")
    targets_match = re.search(r'\$runtimeTargets = @\(([^)]*)\)', installer_text)
    assert targets_match, "expected $runtimeTargets list in STEMwerk_Installer_Windows.ps1"
    targets = targets_match.group(1)
    assert '"models"' not in targets
    assert 'state' in targets and '.venv' in targets


def test_uninstaller_full_reset_behavior_is_not_accidentally_removed() -> None:
    # Separate, explicit full-uninstall model-removal path (distinct from the
    # normal Setup/Repair flow above) must remain untouched by the 2.3.1.1
    # Setup UX/policy cleanup.
    text = ISS.read_text(encoding="utf-8")
    assert "UninstallCleanupModels: Boolean;" in text
    assert "UninstallCleanupModels := False;" in text
    assert "procedure CleanupRuntimeArtifacts(RemoveModels: Boolean);" in text
    assert "CleanupRuntimeArtifacts(UninstallCleanupModels);" in text
    assert "function InitializeUninstall: Boolean;" in text
    assert "procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);" in text


def test_online_bootstrap_uses_download_when_no_current_bundle_exists() -> None:
    text = BOOTSTRAP.read_text(encoding="utf-8-sig")
    assert '$bundledFfmpegZip = Join-NormalizedWindowsPath $bundledRuntimeDir' in text
    assert 'if ($bundledRuntimeMode -and (Test-Path -LiteralPath $bundledFfmpegZip))' in text
    assert '} elseif ($bundledRuntimeMode) {' in text
    assert 'LogProgress "FFMPEG_SOURCE=download"' in text


def test_effective_bypass_remains_success_when_scope_list_probe_fails(tmp_path: Path) -> None:
    events = _run_policy_harness(tmp_path, "Bypass", list_throws=True)
    assert "PROGRESS=PowerShell execution policy (effective): Bypass" in events
    assert "PROGRESS=EXECUTION_POLICY_STATUS=ok" in events
    assert not [event for event in events if event.startswith("STATUS=failed")]
    assert "LOG=Execution policy check failed" not in events


def test_genuinely_blocking_policy_fails_closed(tmp_path: Path) -> None:
    events = _run_policy_harness(tmp_path, "Restricted", list_throws=False)
    assert "PROGRESS=EXECUTION_POLICY_STATUS=failed" in events
    assert "STATUS=failed:execution_policy_restricted" in events
    assert any("PowerShell policy is restrictive (Restricted)" in event for event in events)


def test_installer_date_is_compile_time_metadata_not_a_stale_license_literal() -> None:
    iss_text = ISS.read_text(encoding="utf-8")
    license_text = LICENSE.read_text(encoding="utf-8")
    assert "GetDateTimeString('yyyy-mm-dd'" in iss_text
    assert "VersionInfoDescription=" in iss_text
    assert "{#MyBuildDate}" in iss_text
    assert not re.search(r"(?m)^Date: 2026-07-11$", license_text)


def test_upgrade_contract_keeps_windows_payload_allowlist_narrow() -> None:
    text = PAYLOAD_ISS.read_text(encoding="utf-8").lower()
    assert "stemwerk_bootstrap_windows.ps1" in text
    assert "stemwerk_bootstrap_linux" not in text
    assert "stemwerk_bootstrap_macos" not in text
    assert "update-patch" not in text
    assert "allmodels" not in text


def test_uninstall_keeps_models_and_user_data(tmp_path: Path) -> None:
    """Apply the real [UninstallDelete] rules: only what STEMwerk can recreate goes."""
    text = ISS.read_text(encoding="utf-8")
    # The 2.3.1.3 uninstall log deletes the whole runtime folder; appending to it would keep that rule.
    assert re.search(r"^UninstallLogMode=overwrite\s*$", text, re.M)
    # Model files carried by an installer go to the app folder; Setup copies them into the model folder itself,
    # so no uninstall log ever lists a file there.
    assert not [line for line in text.splitlines()
                if 'DestDir: "{localappdata}\\STEMwerk' in line and "uninsneveruninstall" not in line]
    assert 'DestDir: "{app}\\_bundled\\models"' in text

    roots = {"{localappdata}": tmp_path / "local", "{userappdata}": tmp_path / "roaming", "{app}": tmp_path / "app"}
    runtime = roots["{localappdata}"] / "STEMwerk"
    keep = [runtime / "models" / "model.ckpt", runtime / "state" / "model_dir.txt", runtime / "my-notes.txt",
            runtime / "presets" / "mine.txt", roots["{app}"] / "my_script.lua"]
    drop = [runtime / ".venv" / "python.exe", runtime / "state" / "bootstrap.env",
            runtime / "state" / "components.json", runtime / "logs" / "bootstrap.log",
            runtime / "installer" / "STEMwerk-Setup.exe",
            roots["{app}"] / "_internal" / "helper.lua"]
    for path in keep + drop:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")

    section = text.split("[UninstallDelete]", 1)[1].split("[Icons]", 1)[0]
    rules = re.findall(r'^Type: (\w+); Name: "([^"]+)"', section, re.M)
    assert rules
    for kind, name in rules:
        token = name.split("}", 1)[0] + "}"
        relative = name[len(token):].strip("\\").replace("\\", "/")
        base = roots[token]
        matches = list(base.glob(relative)) if relative else [base]
        for match in matches:
            if kind == "filesandordirs" and match.is_dir():
                shutil.rmtree(match)
            elif kind in ("files", "filesandordirs") and match.is_file():
                match.unlink()
            elif kind == "dirifempty" and match.is_dir() and not any(match.iterdir()):
                match.rmdir()

    assert [path for path in keep if not path.is_file()] == []
    assert [path for path in drop if path.exists()] == []

    cleanup = text[text.index("procedure CleanupRuntimeArtifacts(RemoveModels: Boolean);"):]
    cleanup = cleanup[: cleanup.index("\nend;")]
    assert "'\\state'" not in cleanup
