"""2.4.0.0: Setup does the DirectML first-block check, so the first processing in REAPER need not."""

import json
import os
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(ROOT / "scripts" / "reaper"))

INSTALLER = ROOT / "installer/windows/STEMwerk_Installer_Windows.ps1"
WIZARD = ROOT / "installer/windows/STEMwerk.iss"
POWERSHELL = shutil.which("powershell")
windows_only = pytest.mark.skipif(os.name != "nt" or not POWERSHELL, reason="Windows PowerShell required")


# --- the worker ------------------------------------------------------------------------------------

@pytest.fixture
def card(tmp_path, monkeypatch):
    """A stand-in graphics card: the real check and the real remembered file, small stand-in networks."""
    torch = pytest.importorskip("torch")
    pytest.importorskip("soundfile")
    import audio_separator_process as worker
    from stemwerk_core import separator

    class Network(torch.nn.Module):
        def __init__(self, offset=0.0):
            super().__init__()
            self.offset = offset

        def forward(self, block):
            return block * 0.5 + self.offset

        def __deepcopy__(self, memo):
            return Network(0.0)  # the processor's copy is always right

    state = types.SimpleNamespace(loaded=[], offset=0.0, adapters=["AMD Radeon RX 9070"], version="2.4.0.0 abc",
                                  file=tmp_path / "runtime/state/directml_selfcheck.json", worker=worker)

    def network(key, device):
        state.loaded.append((key[0], device))
        return separator._directml_network(Network(state.offset), lambda model: model, *key, device)

    def load_local_roformer(cache_dir, assets, *, device="cpu", cuda_adapter=""):
        engine = types.SimpleNamespace(model_run=network(separator.local_roformer_selfcheck_key(assets), device))
        return engine, 4096

    def foxjoy(vocals, stage_dir, model, device, **options):
        assert Path(vocals).is_file() and Path(stage_dir).is_dir()
        block = torch.from_numpy(worker._directml_test_signal(4096))[None]
        network(separator.local_mdx_selfcheck_key(model["primary"], model["spec"]), device)(block)

    spec = worker._load_plus_model_catalog().local_mdx_spec("dereverb")
    monkeypatch.setenv("STEMWERK_RUNTIME_BASE", str(tmp_path / "runtime"))
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    monkeypatch.setattr(worker, "_plus_directml_device_records", lambda: [
        (workflow, f"directml:{index}", name, "directml", "identity")
        for workflow in ("vocals_hq", "vocal_dereverb") for index, name in enumerate(state.adapters)])
    monkeypatch.setattr(worker, "_verify_vocal_dereverb_foxjoy",
                        lambda cache: {"primary": "Reverb_HQ_By_FoxJoy.onnx", "spec": spec})
    monkeypatch.setattr(worker, "_run_vocal_dereverb_foxjoy", foxjoy)
    monkeypatch.setattr(worker, "_plus_directml_qualified", lambda: True)
    monkeypatch.setattr(separator, "load_local_roformer", load_local_roformer)
    monkeypatch.setattr("stemwerk_core.devices.directml_adapters", lambda: list(state.adapters))
    monkeypatch.setattr(separator, "_windows_driver_version", lambda adapter: "32.0.1")
    monkeypatch.setattr(separator, "_windows_build", lambda: "26200")
    monkeypatch.setattr(separator, "_installed_version", lambda name: "1.0")
    monkeypatch.setattr(separator, "_stemwerk_version", lambda: state.version)
    separator._pending_directml_checks.clear()

    def run(workflows="vocals_hq,vocal_dereverb"):
        state.loaded.clear()
        monkeypatch.setattr(sys, "argv", ["audio_separator_process.py", "--directml-selfcheck", workflows])
        return worker._remember_directml_selfchecks(worker.main())

    state.run = run
    state.entries = lambda: sorted(json.loads(state.file.read_text(encoding="utf-8"))["entries"])
    return state


def test_each_model_is_checked_once_and_remembered_for_processing(card, capsys):
    assert card.run() == 0
    assert card.loaded == [("local_roformer", "directml:0"), ("local_mdx", "directml:0")]
    assert [name.split("|")[0] for name in card.entries()] == ["local_mdx", "local_roformer"]
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert [(e["component"], e["index"], e["count"]) for e in events if e["event"] == "graphics_check"] == [
        ("vocals_hq", 1, 2), ("vocal_dereverb", 2, 2)]


def test_a_check_that_is_still_valid_is_skipped_and_an_update_repeats_it(card):
    assert card.run() == 0
    assert card.run() == 0 and card.loaded == []
    card.version = "2.4.0.1 def"
    assert card.run() == 0 and len(card.loaded) == 2


def test_a_later_added_component_checks_only_what_is_new(card):
    assert card.run("vocals_hq") == 0 and card.loaded == [("local_roformer", "directml:0")]
    assert card.run() == 0 and card.loaded == [("local_mdx", "directml:0")]


def test_a_card_that_computes_wrong_audio_is_not_remembered(card):
    card.offset = 0.3
    assert card.run() != 0
    assert not card.file.exists()


def test_a_card_stemwerk_does_not_offer_is_not_checked(card):
    card.adapters = []  # the records leave out the 780M
    assert card.run() == 0 and card.loaded == [] and not card.file.exists()


def _outcomes(capsys):
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return {e["component"]: e["outcome"] for e in events if e["event"] == "graphics_check_result"}


def test_the_worker_says_what_happened_to_each_component(card, capsys):
    assert card.run("vocals_hq") == 0
    assert _outcomes(capsys) == {"vocals_hq": "checked"}
    assert card.run() == 0
    assert _outcomes(capsys) == {"vocals_hq": "still_valid", "vocal_dereverb": "checked"}
    assert card.run() == 0
    assert _outcomes(capsys) == {"vocals_hq": "still_valid", "vocal_dereverb": "still_valid"}


def test_no_offered_card_is_said_so(card, capsys):
    card.adapters = []
    assert card.run() == 0
    assert _outcomes(capsys) == {"vocals_hq": "no_card", "vocal_dereverb": "no_card"}


@pytest.mark.parametrize("fault", ["driver unreadable", "file unwritable"])
def test_a_check_that_cannot_be_remembered_is_said_so(card, capsys, monkeypatch, fault):
    from stemwerk_core import separator

    if fault == "file unwritable":
        card.file.mkdir(parents=True)  # a folder where the file belongs
    else:
        monkeypatch.setattr(separator, "_windows_driver_version", lambda adapter: "")
    assert card.run() == 0
    assert _outcomes(capsys) == {"vocals_hq": "not_remembered", "vocal_dereverb": "not_remembered"}


def test_a_python_that_cannot_check_is_not_taken_for_a_pc_without_a_card(card, monkeypatch):
    card.adapters = []
    monkeypatch.setattr(card.worker, "_plus_directml_qualified", lambda: False)
    assert card.run() != 0


def test_the_test_signal_is_fixed_and_loud_enough_to_be_compared():
    import audio_separator_process as worker
    np = pytest.importorskip("numpy")

    first, second = worker._directml_test_signal(4096), worker._directml_test_signal(4096)
    assert first.shape == (2, 4096) and first.dtype == np.float32 and np.array_equal(first, second)
    assert float(np.sqrt(np.mean(first.astype(np.float64) ** 2))) > 0.05 and float(np.abs(first).max()) < 1.0


def test_setup_and_processing_name_a_check_in_one_place():
    source = (CORE / "stemwerk_core" / "separator.py").read_text(encoding="utf-8")
    assert source.count("*local_roformer_selfcheck_key(assets)") == 1
    assert source.count("*local_mdx_selfcheck_key(name, spec)") == 1


# --- the installer ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def runtime(tmp_path_factory):
    """A runtime folder with its own .venv, as Component Setup leaves it."""
    base = tmp_path_factory.mktemp("runtime")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(base / ".venv")], check=True, timeout=120)
    return base


def _installer(tmp_path, runtime, worker_body, body):
    """Run the installer's check function with a stand-in worker."""
    worker = tmp_path / "audio_separator_process.py"
    worker.write_text(worker_body, encoding="utf-8")
    script = tmp_path / "case.ps1"
    script.write_text(
        '$ErrorActionPreference = "Stop"\n'
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile($env:STEMWERK_TEST_SCRIPT, [ref]$null, [ref]$null)\n"
        "foreach ($f in $ast.FindAll({ param($n) $n -is "
        "[System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) { . ([scriptblock]::Create($f.Extent.Text)) }\n"
        "$logDir = $env:STEMWERK_TEST_DIR\n"
        '$logFile = Join-Path $logDir "bootstrap.log"\n'
        "$cancelFile = Join-Path $logDir 'installer_cancel.flag'\n"
        "$RuntimeBase = $env:STEMWERK_TEST_RUNTIME; $ModelDir = Join-Path $logDir 'models'\n"
        "$source = Get-Content -LiteralPath $env:STEMWERK_TEST_SCRIPT -Raw -Encoding UTF8\n"
        "$start = $source.IndexOf('$progressFile = ')\n"
        "$end = $source.IndexOf('function Save-SetupProgress')\n"
        ". ([scriptblock]::Create($source.Substring($start, $end - $start)))\n" + body, encoding="utf-8-sig")
    started = time.monotonic()
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={**os.environ, "STEMWERK_TEST_SCRIPT": str(INSTALLER), "STEMWERK_TEST_DIR": str(tmp_path),
             "STEMWERK_TEST_PYTHON": sys.executable, "STEMWERK_TEST_WORKER": str(worker),
             "STEMWERK_TEST_RUNTIME": str(runtime)},
        capture_output=True, text=True, errors="replace", timeout=120, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    log = (tmp_path / "bootstrap.log").read_text(encoding="utf-8", errors="replace")
    progress = dict(line.split("=", 1) for line in
                    (tmp_path / "installer_progress.env").read_text(encoding="utf-8").splitlines() if line)
    return log, progress, time.monotonic() - started


def _call(seconds=60):
    return ('Enter-SetupStage 4 "Final check" 92\n'
            "Invoke-GraphicsCheck $env:STEMWERK_TEST_WORKER "
            f"@('vocals_hq','vocal_dereverb') {seconds}\n"
            "'still here'\n")


# The installer's own lines at the end of a run, with $python as "ensure-python" leaves it: a base interpreter.
CALL_SITE = (
    'Enter-SetupStage 4 "Final check" 92\n'
    "$python = $env:STEMWERK_TEST_PYTHON; $scriptRoot = $logDir; $effectiveBackend = 'directml'\n"
    "$selection = @('normal_stems','vocals_hq','vocal_dereverb'); $ready = @(); $result = @{ ok = $true }\n"
    "$start = $source.IndexOf('$plusChosen = @(')\n"
    "$end = $source.IndexOf('Remove-Item -LiteralPath $cancelFile', $start)\n"
    ". ([scriptblock]::Create($source.Substring($start, $end - $start)))\n"
    "'still here'\n")


def _reporting(outcomes, code=0, before=""):
    """A stand-in worker that reports these outcomes and leaves with this exit code."""
    lines = ["import json, sys", before]
    for component, outcome in outcomes.items():
        event = {"event": "graphics_check_result", "component": component, "outcome": outcome}
        lines.append(f"print(json.dumps({event!r}), flush=True)")
    return "\n".join(lines + [f"sys.exit({code})"]) + "\n"


PASSING = (
    "import json, os, sys, time\n"
    "open(os.path.join(os.path.dirname(__file__), 'called.txt'), 'w', encoding='utf-8').write(\n"
    "    json.dumps([sys.argv[1:], os.environ['AUDIO_SEPARATOR_MODEL_DIR'], sys.prefix]))\n"
    "print(json.dumps({'event': 'graphics_check', 'component': 'vocal_dereverb', 'index': 2, 'count': 2}), flush=True)\n"
    "time.sleep(1.5)\n"
    "for component, outcome in (('vocals_hq', 'still_valid'), ('vocal_dereverb', 'checked')):\n"
    "    print(json.dumps({'event': 'graphics_check_result', 'component': component, 'outcome': outcome}))\n")


@windows_only
def test_setup_runs_the_check_and_shows_which_one(tmp_path, runtime):
    log, progress, _seconds = _installer(tmp_path, runtime, PASSING, _call())
    arguments, models, _prefix = json.loads((tmp_path / "called.txt").read_text(encoding="utf-8"))
    assert arguments == ["--directml-selfcheck", "vocals_hq,vocal_dereverb"] and models.endswith("models")
    assert (progress["ACTIVITY"], progress["COMPONENT"], progress["INDEX"], progress["COUNT"]) == (
        "gpu_check", "vocal_dereverb", "2", "2")
    assert "Graphics card check passed" in log


@windows_only
def test_setup_checks_with_the_runtimes_python_not_the_base_one(tmp_path, runtime):
    log, _progress, _seconds = _installer(tmp_path, runtime, PASSING, CALL_SITE)
    _arguments, _models, prefix = json.loads((tmp_path / "called.txt").read_text(encoding="utf-8"))
    assert Path(prefix).resolve() == (runtime / ".venv").resolve()
    assert "Graphics card check passed" in log


@windows_only
def test_a_runtime_without_its_python_is_logged_and_setup_carries_on(tmp_path):
    empty = tmp_path / "no-venv"
    empty.mkdir()
    log, _progress, _seconds = _installer(tmp_path, empty, PASSING, CALL_SITE)
    assert not (tmp_path / "called.txt").exists()
    assert "Graphics card check could not run" in log and "Graphics card check passed" not in log


@windows_only
@pytest.mark.parametrize("outcomes,code,words", [
    ({}, 0, "no result reported"),
    ({"vocals_hq": "checked"}, 0, "Vocals De-Reverb: no result reported"),
    ({"vocals_hq": "no_card", "vocal_dereverb": "no_card"}, 0, "no suitable graphics card"),
    ({"vocals_hq": "checked", "vocal_dereverb": "not_remembered"}, 0, "could not be remembered"),
    ({"vocals_hq": "checked", "vocal_dereverb": "checked"}, 1, "did not pass"),
], ids=["nothing", "one-missing", "no-card", "not-remembered", "exit-code"])
def test_only_a_check_of_every_component_is_logged_as_passed(tmp_path, runtime, outcomes, code, words):
    log, _progress, _seconds = _installer(tmp_path, runtime, _reporting(outcomes, code), CALL_SITE)
    assert "Graphics card check passed" not in log
    assert words in log


@windows_only
def test_the_log_says_how_each_component_came_out(tmp_path, runtime):
    outcomes = {"vocals_hq": "still_valid", "vocal_dereverb": "checked"}
    log, _progress, _seconds = _installer(tmp_path, runtime, _reporting(outcomes), CALL_SITE)
    assert "Vocals HQ: still valid from earlier" in log and "Vocals De-Reverb: checked now" in log
    assert "Graphics card check passed" in log


@windows_only
def test_a_step_without_a_component_is_not_logged_as_one(tmp_path, runtime):
    body = ('Enter-SetupStage 3 "Components" 15\n'
            "Write-ProgressEvent ([pscustomobject]@{ event = 'stage'; stage = 'verify' })\n"
            "Write-ProgressEvent ([pscustomobject]@{ event = 'component_start'; component = 'vocals_hq'; index = 1; count = 1 })\n")
    log, _progress, _seconds = _installer(tmp_path, runtime, PASSING, body)
    assert "(0 of 0)" not in log and "Vocals HQ (1 of 1): checking" in log


def _running(pid):
    listed = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=True)
    return str(pid) in listed.stdout.split()


@windows_only
@pytest.mark.parametrize("case", ["timeout", "cancel", "failure"])
def test_a_check_that_does_not_finish_never_fails_the_installation(tmp_path, runtime, case):
    # The runtime's python.exe starts a second process: stopping the check must stop that one too.
    body = ("import os, sys, time\n"
            "here = os.path.dirname(__file__)\n"
            "open(os.path.join(here, 'pid.txt'), 'w').write(str(os.getpid()))\n")
    if case == "cancel":
        body += "open(os.path.join(here, 'installer_cancel.flag'), 'w').write('cancel')\n"
    body += "time.sleep(90)\n" if case != "failure" else "sys.exit(1)\n"
    log, _progress, seconds = _installer(tmp_path, runtime, body, _call(5 if case == "timeout" else 60))
    assert seconds < 45
    pid = int((tmp_path / "pid.txt").read_text())
    for _ in range(50):
        if not _running(pid):
            break
        time.sleep(0.1)
    assert not _running(pid), "the worker is still running"
    assert "Graphics card check passed" not in log
    assert "the first processing in REAPER does it" in log
    assert not (tmp_path / "installer_result.env").exists(), "the check reports no installation result"


def test_the_installation_ends_with_the_check_on_directml_only():
    source = INSTALLER.read_text(encoding="utf-8-sig")
    tail = source.split('"-Mode", "measure-footprint"', 1)[1]
    assert tail.index("Invoke-GraphicsCheck") < tail.index("Write-InstallerResult")
    assert tail.index("Invoke-GraphicsCheck") < tail.index("Remove-Item -LiteralPath $cancelFile")
    assert '$effectiveBackend -eq "directml"' in tail.split("Invoke-GraphicsCheck", 1)[0]
    plan_only = source.split("if ($PlanOnly) {", 1)[1].split("exit 10\n}", 1)[0]
    assert "Invoke-GraphicsCheck" not in plan_only


def test_the_installer_page_names_the_check_in_three_languages_and_lets_you_skip_it():
    text = WIZARD.read_text(encoding="utf-8")
    page = WIZARD.with_name("STEMwerk_Setup_Page.iss").read_text(encoding="utf-8")
    for words in ("Testing your graphics card", "Je videokaart testen", "Deine Grafikkarte wird getestet"):
        assert words in page
    for words in ("Skip the graphics card check?", "De videokaartcontrole overslaan?",
                  "Die Prüfung der Grafikkarte überspringen?"):
        assert words in text
    assert "(ProgressStage < 4) or (ProgressValue('ACTIVITY') = 'gpu_check')" in text
    assert "if CancelAsking or CancelRequested or not CanCancelNow then" in text
