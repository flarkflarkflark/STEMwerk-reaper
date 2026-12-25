"""Component Setup and the Windows installer: defects found in the 2.4.0.0 review."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INTERNAL = REPO / "scripts/reaper/_internal"
INSTALLER_DIR = REPO / "installer/windows"
INSTALLER_SCRIPT = INSTALLER_DIR / "STEMwerk_Installer_Windows.ps1"
POWERSHELL = shutil.which("powershell")

sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup  # noqa: E402

windows_only = pytest.mark.skipif(os.name != "nt" or not POWERSHELL, reason="Windows PowerShell required")

GIB = 1024 ** 3


# --- Radeon RX memory: Setup and processing use one rule ---------------------

def test_a_radeon_with_unreadable_memory_is_not_offered_the_plus_models_on_directml():
    # No card with this name exists, so its memory cannot be read on any host.
    record = setup.windows_adapter_record("AMD Radeon RX 0000 (test adapter)")
    assert record["plus_qualified"] is False


@pytest.mark.parametrize("memory,qualified", [(8 * GIB, False), (12 * GIB - GIB // 2, True), (16 * GIB, True)])
def test_setup_applies_the_memory_limit_of_the_processing_rule(monkeypatch, memory, qualified):
    name = "AMD Radeon RX 7600"
    monkeypatch.setattr(setup.device_policy(), "dxgi_dedicated_memory", lambda: [(name, memory)])
    assert setup.windows_adapter_record(name)["plus_qualified"] is qualified


def test_a_small_radeon_sets_up_the_plus_models_on_the_cpu(monkeypatch, tmp_path):
    name = "AMD Radeon RX 6600"
    monkeypatch.setattr(setup.device_policy(), "dxgi_dedicated_memory", lambda: [(name, 8 * GIB)])
    plan = setup.resolve(["vocals_hq", "vocal_dereverb"], "Windows", "AMD64")
    plan["assets"] = {}
    probes = {"platform": "windows", "main": {"cpu": True, "directml": True},
              "viperx": {"cpu": True, "directml": False}, "foxjoy": {"cpu": True, "directml": False}}
    result = setup.readiness(plan, probes, None, [setup.windows_adapter_record(name)])
    for component in ("vocals_hq", "vocal_dereverb"):
        assert result[component]["backend_map"]["directml"] == "cpu"
        assert result[component]["cpu"] == "ready"


# --- Cleaning the runtime keeps the user's choices ----------------------------

STUB_BOOTSTRAP = """param([string]$RuntimeBase, [string]$StateFile, [string]$LogFile, [string]$Mode)
if ($Mode -eq "ensure-python") { "STEMWERK_VERDICT=" + $env:STEMWERK_TEST_PYTHON }
exit 0
"""

STUB_SETUP = """import json, os, sys
with open(os.environ["STEMWERK_TEST_CALLS"], "a", encoding="utf-8") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
result = {"event": "result", "ok": True}
if sys.argv[1] == "plan":
    result.update(plan_id="a" * 64, effective_backend="cpu", verify_only=False,
                  storage_estimate={"model_download_bytes": 0})
print(json.dumps(result))
"""


@windows_only
def test_cleaning_the_runtime_keeps_the_model_folder_and_the_chosen_components(tmp_path):
    app = tmp_path / "app"
    (app / "_internal").mkdir(parents=True)
    shutil.copy(INSTALLER_SCRIPT, app)
    (app / "STEMwerk_Bootstrap_Windows.ps1").write_text(STUB_BOOTSTRAP, encoding="utf-8")
    (app / "_internal/stemwerk_component_setup.py").write_text(STUB_SETUP, encoding="utf-8")
    base = tmp_path / "runtime"
    custom = tmp_path / "my models"
    custom.mkdir()
    state = base / "state"
    state.mkdir(parents=True)
    selection = '{"schema": 1, "selected": ["normal_stems", "vocals_hq", "vocal_dereverb"]}\n'
    (state / "model_dir.txt").write_text(str(custom), encoding="utf-8")
    (state / "components.json").write_text(selection, encoding="utf-8")
    (state / "bootstrap.env").write_text("STATUS=ok\n", encoding="ascii")
    (base / ".venv").mkdir()
    (base / ".venv/marker").write_text("x")
    calls = tmp_path / "calls.jsonl"

    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(app / INSTALLER_SCRIPT.name),
         "-RuntimeBase", str(base), "-CleanRuntime"],
        env={**os.environ, "STEMWERK_TEST_PYTHON": sys.executable, "STEMWERK_TEST_CALLS": str(calls)},
        capture_output=True, text=True, errors="replace", timeout=300, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
    plan = json.loads(calls.read_text(encoding="utf-8").splitlines()[0])
    options = dict(zip(plan[1::2], plan[2::2]))
    assert options["--models"] == str(custom)
    assert options["--selected"] == "normal_stems,vocals_hq,vocal_dereverb"
    assert (state / "model_dir.txt").read_text(encoding="utf-8") == str(custom)
    assert (state / "components.json").read_text(encoding="utf-8") == selection
    assert not (base / ".venv").exists()
    assert not (state / "bootstrap.env").exists()


# --- Models carried by an installer are used, and downloads are announced -----

def _model_payload_destination():
    text = (INSTALLER_DIR / "STEMwerk.iss").read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if "payload\\{#ModelPayloadSubdir}" in line]
    assert len(lines) == 1
    return re.search(r'DestDir: "([^"]+)"', lines[0]).group(1)


@pytest.mark.parametrize("folder", ["default", "custom"])
def test_bundled_models_are_found_where_the_installer_puts_them(tmp_path, monkeypatch, folder):
    roots = {"{app}": tmp_path / "app", "{localappdata}": tmp_path / "local"}
    destination = _model_payload_destination()
    token = destination.split("}", 1)[0] + "}"
    installed = roots[token].joinpath(*destination[len(token):].strip("\\").split("\\"))
    installed.mkdir(parents=True)
    cache = roots["{localappdata}"] / "STEMwerk/models" if folder == "default" else tmp_path / "my models"
    for name in setup.make_plan(["normal_stems"], cache, "Windows", "AMD64")["assets"]:
        (installed / name).write_bytes(b"x")
    monkeypatch.setattr(setup, "HERE", roots["{app}"] / "_internal")
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "ok" if Path(path).is_file() else "missing")

    plan = setup.make_plan(["normal_stems"], cache, "Windows", "AMD64")

    assert plan["download_bytes"] == 0
    missing = [asset for asset in plan["assets"].values() if asset["state"] != "ok"]
    assert all(asset["source"] == "bundled" for asset in missing)


def test_the_wizard_skips_only_downloads_of_files_the_installer_carries():
    wizard = (INSTALLER_DIR / "STEMwerk_Wizard_Components.iss").read_text(encoding="utf-8")
    planned = wizard.split("procedure PlannedModelTransfers", 1)[1].split("\nfunction ", 1)[0]
    assert "FileIsBundled(Name)" in planned
    assert "ComponentIsBundled" not in wizard


def _iscc():
    candidates = [os.environ.get("STEMWERK_TEST_ISCC"), shutil.which("ISCC")]
    candidates += [str(Path(os.environ.get(variable, "")) / relative) for variable, relative in (
        ("LOCALAPPDATA", "Programs/Inno Setup 6/ISCC.exe"), ("ProgramFiles(x86)", "Inno Setup 6/ISCC.exe"))]
    return next((path for path in candidates if path and Path(path).is_file()), None)


@pytest.mark.parametrize("subdir,expected", [("models", "|a.th|b.yaml|"), ("__none__", "|"), ("", "|")])
def test_the_bundled_file_list_is_what_the_payload_folder_holds(tmp_path, subdir, expected):
    compiler = _iscc()
    if not compiler or os.name != "nt":
        pytest.skip("Inno Setup compiler required")
    payload = tmp_path / "payload" / "models"
    payload.mkdir(parents=True)
    for name in ("b.yaml", "a.th"):
        (payload / name).write_bytes(b"x")
    include = tmp_path / "STEMwerk_Bundled_Model_Files.iss"
    shutil.copy(INSTALLER_DIR / include.name, include)
    script = tmp_path / "probe.iss"
    script.write_text(
        f'#define ModelPayloadSubdir "{subdir}"\n#define DrumsepModelPayloadSubdir ""\n'
        f'#include "{include}"\n'
        '#pragma message "BUNDLED=" + BundledModelFiles\n'
        "[Setup]\nAppName=probe\nAppVersion=1\nDefaultDirName={tmp}\n", encoding="utf-8")

    result = subprocess.run([compiler, "/O-", str(script)], capture_output=True, text=True,
                            errors="replace", timeout=120, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert any(line.rstrip().endswith("BUNDLED=" + expected) for line in result.stdout.splitlines()), result.stdout


# --- A new model folder is remembered only once it holds a working component ---

STUB_SETUP_OUTCOME = """import json, os, sys
result = {"event": "result", "ok": True}
if sys.argv[1] == "plan":
    result.update(plan_id="a" * 64, effective_backend="cpu", verify_only=False,
                  storage_estimate={"model_download_bytes": 0})
else:
    outcome = os.environ["STEMWERK_TEST_OUTCOME"]
    if outcome == "failed":
        result.update(ok=False, reason="components_failed", errors={"normal_stems": "model_download_invalid"})
    if outcome == "cancelled":
        result.update(ok=False, reason="cancelled")
    if outcome == "partly":
        print(json.dumps({"event": "component_ready", "component": "normal_stems"}))
        result.update(ok=False, reason="components_failed", errors={"vocals_hq": "verification_failed"})
print(json.dumps(result))
"""


@windows_only
@pytest.mark.parametrize("installed,outcome,remembered", [
    (True, "ok", "new"), (True, "partly", "new"), (True, "failed", "old"), (True, "cancelled", "old"),
    # A first installation has no folder to lose; the next run offers the chosen one again.
    (False, "failed", "new"),
])
def test_setup_keeps_the_working_model_folder_until_the_new_one_is_usable(tmp_path, installed, outcome, remembered):
    app = tmp_path / "app"
    (app / "_internal").mkdir(parents=True)
    shutil.copy(INSTALLER_SCRIPT, app)
    (app / "STEMwerk_Bootstrap_Windows.ps1").write_text(STUB_BOOTSTRAP, encoding="utf-8")
    (app / "_internal/stemwerk_component_setup.py").write_text(STUB_SETUP_OUTCOME, encoding="utf-8")
    base = tmp_path / "runtime"
    old, new = tmp_path / "old models", tmp_path / "new models"
    old.mkdir()
    new.mkdir()
    state = base / "state"
    state.mkdir(parents=True)
    if installed:
        (state / "model_dir.txt").write_text(str(old), encoding="utf-8")
        (state / "components.json").write_text('{"schema": 1, "selected": ["normal_stems"]}\n', encoding="utf-8")

    subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(app / INSTALLER_SCRIPT.name),
         "-RuntimeBase", str(base), "-ModelDir", str(new)],
        env={**os.environ, "STEMWERK_TEST_PYTHON": sys.executable, "STEMWERK_TEST_OUTCOME": outcome},
        capture_output=True, text=True, errors="replace", timeout=300, check=False)

    saved = (state / "model_dir.txt").read_text(encoding="utf-8")
    assert saved == str(new if remembered == "new" else old)


# --- The shared separator says why it keeps the original progress once -------

def test_the_progress_adapter_reason_is_reported_once(monkeypatch, capsys):
    sys.path.insert(0, str(REPO / "scripts/reaper/vendor/stemwerk-core/src"))
    try:
        from stemwerk_core import separator
    finally:
        sys.path.pop(0)
    monkeypatch.setattr(separator, "_pkg_version", lambda _name: "9.9.9")
    original = object()
    assert separator._demucs_progress_separator(original, lambda *a, **k: None) is original
    assert capsys.readouterr().err.strip() == (
        "STEMWERK_DIAG demucs_progress_adapter=original reason=audio_separator_version:9.9.9")
