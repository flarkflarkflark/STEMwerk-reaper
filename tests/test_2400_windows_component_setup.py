"""Windows adapter of the shared Component Setup."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "scripts" / "reaper"
INTERNAL = ROOT / "_internal"
BOOTSTRAP = ROOT / "STEMwerk_Bootstrap_Windows.ps1"
sys.path.insert(0, str(INTERNAL))

import stemwerk_component_setup as setup  # noqa: E402

POWERSHELL = shutil.which("powershell")
windows_only = pytest.mark.skipif(os.name != "nt" or POWERSHELL is None, reason="Windows required")

RX = "AMD Radeon RX 9070"
IGPU = "AMD Radeon 780M Graphics"
ALL = ["normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb"]


@pytest.fixture(autouse=True)
def reference_video_memory(monkeypatch):
    """The reference card's memory: the host's own card differs, and Linux has no DXGI."""
    monkeypatch.setattr(setup.device_policy(), "dxgi_dedicated_memory", lambda: [(RX, 16 * 1024 ** 3)])


def hardware(*names):
    return [record for record in map(setup.windows_adapter_record, names) if record]


def test_windows_offers_every_component():
    plan = setup.resolve(ALL, "Windows", "AMD64")
    assert plan["components"] == ALL
    assert setup.DRUM_INSTALL_MODES["directml"] == "drumsep-directml-runtime"


def test_adapter_records_follow_the_bootstrap_classification():
    records = hardware(IGPU + "\x00", RX, "Microsoft Basic Display Adapter", "NVIDIA GeForce RTX 3060 Laptop GPU")
    assert [(r["name"], r["backend"]) for r in records] == [
        (IGPU, "directml"), (RX, "directml"), ("NVIDIA GeForce RTX 3060 Laptop GPU", "cuda")]
    assert [r.get("plus_qualified") for r in records] == [False, True, False]  # the card's memory is not known here


NVIDIA = "NVIDIA GeForce RTX 3060 Laptop GPU"


@pytest.mark.parametrize("memory,fits", [(6143 << 20, True), (12 << 30, True), (4 << 30, False), (None, False)])
def test_an_nvidia_card_with_enough_memory_runs_every_component(tmp_path, monkeypatch, memory, fits):
    monkeypatch.setattr(setup.device_policy(), "dedicated_video_memory", lambda _name: memory)
    ready = {"cpu": True, "directml": False, "cuda": True}
    plus = {**ready, "cuda": fits}
    probes = {"platform": "windows", "main": ready, "viperx": plus, "foxjoy": plus}
    plan = ready_plan(["normal_stems", "vocals_hq", "vocal_dereverb"])
    # The AMD chip in the same laptop must not change the answer.
    rows = setup.readiness(plan, probes, tmp_path, hardware(NVIDIA, IGPU))
    for cid in setup.DIRECTML_PLUS_COMPONENTS:
        assert setup.component_backend(rows, cid, "cuda") == ("cuda" if fits else "cpu")
        assert rows[cid]["cuda"] == ("ready" if fits else "unsupported")
        assert rows[cid]["directml"] == "unsupported"


def test_setup_gives_kit_split_the_nvidia_card_on_windows():
    assert setup.drum_target("cuda", setup.drum_runtime_preference({}, system="Windows")) == "cuda"
    assert setup.drum_target("cpu", setup.drum_runtime_preference({}, system="Windows")) == "cpu"
    assert setup.drum_target("directml", setup.drum_runtime_preference({}, system="Windows")) == "directml"
    # On Linux it stays the user's choice.
    assert setup.drum_runtime_preference({}, system="Linux") == "cpu"


@pytest.mark.parametrize("source,prefix", [("cpu", "DRUMSEP_"), ("cuda", "DRUMSEP_CUDA_"), ("directml", "DRUMSEP_DIRECTML_")])
def test_setup_reads_back_the_kit_split_state_that_windows_writes(tmp_path, monkeypatch, source, prefix):
    """On 28 December 2026 a passed check on an RTX 3060 was refused: Setup read other names than Windows wrote."""
    script = (ROOT / "STEMwerk_Bootstrap_Windows.ps1").read_text(encoding="utf-8-sig")
    writer = {"cpu": "WriteDrumsepState", "cuda": "WriteDrumsepCudaState", "directml": "WriteDrumsepDirectmlState"}[source]
    body = script[script.index("function " + writer + "("):]
    body = body[:body.index("\n}")]
    keys = re.findall(r'"([A-Z_]+)=', body)
    assert {prefix + "MODEL_STATUS", prefix + "PYTHON", "STATUS"} <= set(keys)
    python = setup.drum_python(tmp_path, source)
    python.parent.mkdir(parents=True)
    python.write_text("")
    (tmp_path / "state").mkdir()
    values = {key: "ok" if key.endswith("STATUS") else "" for key in keys} | {prefix + "PYTHON": str(python)}
    marker = setup.drum_marker_path(tmp_path, source)
    marker.write_text("".join(f"{key}={value}\n" for key, value in values.items()))
    monkeypatch.setattr(setup, "drum_identity", lambda *a, **k: "a" * 64)
    state = {"drum_verification": {source: {"status": "ok", "source": source, "identity": "a" * 64}}}
    probes = {"drum_sources": {source: {"cpu": True, source: True}}}
    assert setup.drum_readiness(tmp_path, tmp_path, probes, state, source) == (True, None)
    marker.write_text(marker.read_text().replace(prefix + "MODEL_STATUS=ok", prefix + "MODEL_STATUS=missing"))
    assert setup.drum_readiness(tmp_path, tmp_path, probes, state, source)[0] is False


def test_the_nvidia_memory_limit_is_the_same_in_setup_and_processing():
    text = (ROOT.parents[1] / "installer/windows/STEMwerk_Detect_Gpu.ps1").read_text(encoding="utf-8-sig")
    limit = re.search(r"\$plusNvidiaMinimumBytes = ([0-9.]+)GB", text)[1]
    assert float(limit) * 1024 ** 3 == setup.device_policy().PLUS_CUDA_MIN_DEDICATED_BYTES


@pytest.mark.parametrize("names,expected", [
    ((RX, IGPU), "directml"),
    ((IGPU,), "directml"),
    ((RX, "NVIDIA GeForce RTX 3060 Laptop GPU"), "cuda"),
    (("Microsoft Basic Display Adapter",), "cpu"),
    ((), "cpu"),
])
def test_backend_choices_and_automatic_resolution(names, expected):
    rows = hardware(*names)
    offered = setup.supported_backends_for_host("Windows", rows)
    assert offered == ["auto", "cpu"] + ([expected] if expected != "cpu" else [])
    assert setup.resolve_backend("auto", "Windows", rows) == expected
    assert setup.resolve_backend("cpu", "Windows", rows) == "cpu"


def test_explicit_directml_is_never_substituted():
    with pytest.raises(ValueError, match="backend_unverified"):
        setup.resolve_backend("directml", "Windows", [])
    with pytest.raises(ValueError, match="backend_unverified"):
        setup.resolve_backend("directml", "Linux", hardware(RX))


def windows_probes(**main):
    value = {"cpu": True, "directml": True, "cuda": False, **main}
    return {"platform": "windows", "main": value, "viperx": value, "foxjoy": value}


def ready_plan(components):
    plan = setup.resolve(components, "Windows", "AMD64")
    for asset in plan["assets"].values():
        asset["state"] = "ok"
    return plan


def test_plus_workflows_need_a_discrete_radeon_on_directml(tmp_path):
    plan = ready_plan(["normal_stems", "vocals_hq", "vocal_dereverb"])
    rows = setup.readiness(plan, windows_probes(), tmp_path, hardware(IGPU))
    assert rows["normal_stems"]["directml"] == "ready"
    for cid in setup.DIRECTML_PLUS_COMPONENTS:
        assert rows[cid]["directml"] == "unsupported"
        assert rows[cid]["cpu"] == "ready"
    rows = setup.readiness(plan, windows_probes(), tmp_path, hardware(RX, IGPU))
    assert all(rows[cid]["directml"] == "ready" for cid in plan["components"])
    assert rows["normal_stems"]["rocm"] == "unsupported"


@pytest.mark.parametrize("names,backend,plus_on", [
    ((IGPU,), "directml", "cpu"),
    (("AMD Radeon 680M",), "directml", "cpu"),
    ((RX, IGPU), "directml", "directml"),
    (("NVIDIA GeForce RTX 3060 Laptop GPU",), "cuda", "cpu"),
])
def test_plus_components_are_set_up_on_the_cpu_when_no_gpu_can_run_them(tmp_path, names, backend, plus_on):
    """The installer offers all four components on every PC; the Plus ones must not fail there."""
    plan = ready_plan(["normal_stems", "vocals_hq", "vocal_dereverb"])
    on_cpu_only = plus_on == "cpu"
    value = {"cpu": True, "directml": backend == "directml", "cuda": backend == "cuda"}
    plus = {"cpu": True, "directml": backend == "directml" and not on_cpu_only, "cuda": False}
    probes = {"platform": "windows", "main": value, "viperx": plus, "foxjoy": plus}
    rows = setup.readiness(plan, probes, tmp_path, hardware(*names))
    assert setup.component_backend(rows, "normal_stems", backend) == backend
    for cid in setup.DIRECTML_PLUS_COMPONENTS:
        assert setup.component_backend(rows, cid, backend) == plus_on
        assert rows[cid][plus_on] == "ready"
    # A CPU-verified component must not ask for the GPU runtime to be reinstalled on every run.
    operations = setup.planned_operations(tmp_path, plan, plan, {"selected": []}, backend, probes, rows,
                                          verify_only=False, system="Windows")
    assert not set(operations["runtime"]) & setup.DIRECTML_PLUS_COMPONENTS


def test_missing_runtime_is_reported_as_not_installed(tmp_path):
    plan = ready_plan(["normal_stems"])
    rows = setup.readiness(plan, {"platform": "windows"}, tmp_path, hardware(RX))
    assert rows["normal_stems"]["cpu"] == rows["normal_stems"]["directml"] == "not_installed"


def test_windows_profile_accepts_the_directml_onnxruntime_distribution():
    assert setup._expected_main_pins(profile="windows-directml") == {"audio-separator": "0.24.4"}
    report = setup.evaluate_main_runtime_dependencies(
        profile="windows-directml", check_imports=False, distributions=[])
    assert "missing_required_distribution:onnxruntime-directml" in report["errors"]
    assert "missing_required_distribution:onnxruntime" not in report["errors"]


class Installed:
    _path = None

    def __init__(self, name, version, *requires):
        self.metadata, self.version, self.requires = {"Name": name}, version, list(requires)


def cuda_runtime(torch="2.7.1+cu128", onnxruntime="onnxruntime"):
    """What the installer puts in the NVIDIA runtime, seen on an RTX 3060 laptop on 28 December 2026."""
    have = {"audio-separator": ("0.24.4", "torch (<2.5,>=2.3)", "onnxruntime (>=1.17) ; extra == 'cpu'",
                                "onnxruntime-gpu (>=1.17) ; extra == 'gpu'"),
            "julius": ("0.2.7", "torch<2.5,>=2.3"), "torch": (torch,), onnxruntime: ("1.32.0",)}
    for name in setup.MAIN_REQUIRED_DISTRIBUTIONS:
        if name != "onnxruntime":
            have.setdefault(name, ("1.0",))
    return [Installed(name, *row) for name, row in have.items()]


def cuda_errors(profile="windows-cuda", **changes):
    report = setup.evaluate_main_runtime_dependencies(
        profile=profile, check_imports=False, distributions=cuda_runtime(**changes))
    return [error for error in report["errors"] if error.startswith(("conflicting_", "missing_required_"))]


def test_the_nvidia_runtime_that_setup_installs_passes_its_own_check():
    assert cuda_errors() == []


def test_only_the_exact_nvidia_pytorch_is_accepted():
    for torch in ("2.7.1+cu121", "2.8.0+cu128", "2.7.1"):
        assert len(cuda_errors(torch=torch)) == 2
    # The other runtimes keep the version these packages ask for.
    assert len([e for e in cuda_errors(profile="windows-cpu") if e.startswith("conflicting_")]) == 2


def test_check_and_installer_name_the_same_nvidia_packages():
    text = (ROOT / "STEMwerk_Bootstrap_Windows.ps1").read_text(encoding="utf-8-sig")
    version = re.search(r'\$torchCudaVersion = "([^"]+)"', text)[1] + re.search(r'\$torchCudaSuffix = "([^"]+)"', text)[1]
    assert version == setup.WINDOWS_CUDA_TORCH
    assert '"torchvision==$torchVisionCudaVersion$torchCudaSuffix", "onnxruntime")' in text


def test_a_refused_component_leaves_its_reason_in_the_log(tmp_path):
    (tmp_path / "logs").mkdir()
    setup.log_failed_check(tmp_path, "normal_stems", "cuda", {
        "cuda": "backend_unverified", "runtime_details": {"cuda": "dependency_consistency_failed"}},
        {"dependency_consistency": {"ok": False, "errors": ["missing_required_distribution:example"]}})
    log = (tmp_path / "logs/components.log").read_text(encoding="utf-8")
    assert "COMPONENT_CHECK=normal_stems backend=cuda state=backend_unverified" in log
    assert "COMPONENT_CHECK_ERROR=missing_required_distribution:example" in log
    for name in ("STEMwerk_Setup_Result.iss", "STEMwerk_Wizard_Components.iss"):
        assert "= 'verification_failed') then" in (ROOT.parents[1] / "installer/windows" / name).read_text(encoding="utf-8-sig")


def test_drum_runtime_paths_use_the_host_venv_layout(tmp_path):
    relative = setup.drum_python(tmp_path, "directml").relative_to(tmp_path).as_posix()
    tail = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    assert relative == ".venv-drumsep-directml/" + tail


@windows_only
def test_junctions_count_as_links(tmp_path):
    (tmp_path / "real").mkdir()
    link = tmp_path / "junction"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(tmp_path / "real")],
                   check=True, capture_output=True)
    assert setup.is_link(link)
    assert not setup.is_link(tmp_path / "real")
    assert not setup.is_link(tmp_path / "absent")


def test_setup_lock_excludes_a_second_process(tmp_path):
    child = ("import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path\n"
             "import stemwerk_component_setup as s\n"
             "try:\n"
             "    with s.setup_lock(Path(sys.argv[2])): print('acquired')\n"
             "except ValueError as exc: print(exc)\n")

    def attempt():
        return subprocess.run([sys.executable, "-B", "-c", child, str(INTERNAL), str(tmp_path)],
                              capture_output=True, text=True, timeout=60, check=True).stdout.strip()

    with setup.setup_lock(tmp_path):
        assert attempt() == "operation_in_progress"
    assert attempt() == "acquired"


class FakeRun:
    def __init__(self, returncode, output):
        self.returncode, self.output, self.args = returncode, output, None

    def __call__(self, args, **kwargs):
        self.args, self.env = args, kwargs["env"]
        kwargs["stdout"].write(self.output.encode("utf-8"))
        kwargs["stdout"].flush()
        return subprocess.CompletedProcess(args, self.returncode)


@pytest.mark.parametrize("returncode,output,expected", [
    (0, "noise\r\nSTEMWERK_VERDICT=ok\r\nSTEMWERK_VERDICT=verify_failed\r\n", "verify_failed"),
    (0, "STEMWERK_VERDICT=ok\r\nSTEMWERK_VERDICT=ok\r\n", "ok"),
    (1, "STEMWERK_VERDICT=model_load_failed\r\n", ValueError("model_load_failed")),
    (1, "STEMWERK_VERDICT=torch_directml_no_device\r\n", ValueError("verify_failed")),
    (0, "nothing\r\n", ValueError("verify_failed")),
])
def test_windows_verification_verdicts(tmp_path, monkeypatch, returncode, output, expected):
    fake = FakeRun(returncode, output)
    monkeypatch.setattr(setup.subprocess, "run", fake)

    def call():
        return setup._windows_bootstrap_process(
            tmp_path, tmp_path / "models", "drumsep-verify-only", "directml",
            drum_source="directml", verify_cpu=True)

    if isinstance(expected, ValueError):
        with pytest.raises(ValueError, match=str(expected)):
            call()
    else:
        assert call() == expected
    assert fake.args[fake.args.index("-DrumsepSource") + 1] == "directml"
    assert "-VerifyDrumsepCpu" in fake.args
    assert fake.env["STEMWERK_COMPONENT_MODEL_DIR"] == str(tmp_path / "models")
    assert "AUDIO_SEPARATOR_MODEL_DIR" not in fake.env


def run_powershell_functions(tmp_path, body):
    script = tmp_path / "case.ps1"
    script.write_text(
        '$ErrorActionPreference = "Stop"\n'
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile("
        "$env:STEMWERK_TEST_SCRIPT, [ref]$null, [ref]$null)\n"
        "foreach ($f in $ast.FindAll({ param($n) $n -is "
        "[System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) {\n"
        "    . ([scriptblock]::Create($f.Extent.Text))\n"
        "}\n"
        '$LogFile = Join-Path $env:STEMWERK_TEST_DIR "bootstrap.log"\n'
        "$RuntimeBase = $env:STEMWERK_TEST_DIR\n" + body, encoding="utf-8-sig")
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env={**os.environ, "STEMWERK_TEST_SCRIPT": str(BOOTSTRAP), "STEMWERK_TEST_DIR": str(tmp_path)},
        capture_output=True, text=True, errors="replace", timeout=120, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@windows_only
def test_download_checks_update_keeps_entries_of_other_components(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    checks = models / "download_checks.json"
    checks.write_text(json.dumps({
        "roformer_download_list": {"Other Roformer": {"other.ckpt": "other.yaml"}},
        "mdx_download_list": {"Other MDX": "other.onnx"},
        "current_version": "kept",
        "custom_key": [1, 2],
    }), encoding="utf-8")
    body = ('$drumsepModelEntryName = "DrumSep"; $drumsepModelFileName = "drum.ckpt"\n'
            '$drumsepModelYamlName = "drum.yaml"; $drumsepModelCkptUrl = "u1"; $drumsepModelYamlUrl = "u2"\n'
            '[void](EnsureSharedModelDownloadChecks (Join-Path $env:STEMWERK_TEST_DIR "models"))\n'
            '[void](EnsureSharedModelDownloadChecks (Join-Path $env:STEMWERK_TEST_DIR "models"))\n')
    run_powershell_functions(tmp_path, body)
    merged = json.loads(checks.read_text(encoding="utf-8"))
    assert merged["roformer_download_list"] == {"Other Roformer": {"other.ckpt": "other.yaml"}}
    assert merged["mdx_download_list"] == {"Other MDX": "other.onnx"}
    assert merged["current_version"] == "kept" and merged["custom_key"] == [1, 2]
    assert merged["mdx23c_download_list"] == {"DrumSep": {"drum.ckpt": "drum.yaml"}}
    assert "Demucs v4: htdemucs" in merged["demucs_download_list"]
    assert not list(models.glob("*.tmp")) and not list(models.glob("*.invalid-*"))


@windows_only
def test_unreadable_download_checks_is_preserved(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "download_checks.json").write_text("{broken", encoding="utf-8")
    body = ('$drumsepModelEntryName = "D"; $drumsepModelFileName = "d.ckpt"; $drumsepModelYamlName = "d.yaml"\n'
            '$drumsepModelCkptUrl = "u1"; $drumsepModelYamlUrl = "u2"\n'
            '[void](EnsureSharedModelDownloadChecks (Join-Path $env:STEMWERK_TEST_DIR "models"))\n')
    run_powershell_functions(tmp_path, body)
    assert json.loads((models / "download_checks.json").read_text(encoding="utf-8"))
    preserved = list(models.glob("download_checks.json.invalid-*"))
    assert len(preserved) == 1 and preserved[0].read_text(encoding="utf-8") == "{broken"


@windows_only
def test_runtime_removal_does_not_follow_junctions(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    runtime = tmp_path / ".venv"
    (runtime / "lib").mkdir(parents=True)
    (runtime / "lib" / "module.py").write_text("x", encoding="utf-8")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(runtime / "lib" / "linked"), str(outside)],
                   check=True, capture_output=True)
    run_powershell_functions(tmp_path, 'Remove-RuntimeTree (Join-Path $env:STEMWERK_TEST_DIR ".venv")\n')
    assert not runtime.exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"


@windows_only
@pytest.mark.parametrize("selected,deselected", [
    (["normal_stems"], True), (["normal_stems", "drum_separation"], False), (None, False)])
def test_drum_selection_is_read_from_component_state(tmp_path, selected, deselected):
    if selected is not None:
        (tmp_path / "state").mkdir()
        (tmp_path / "state" / "components.json").write_text(
            json.dumps({"schema": 1, "selected": selected}), encoding="utf-8")
    out = run_powershell_functions(tmp_path, '"result=$(Test-DrumSeparationDeselected)"\n')
    assert f"result={deselected}" in out


@windows_only
def test_drum_identity_of_a_windows_runtime_is_available(tmp_path):
    # A CRLF checkout must not turn a verified runtime into "runtime_changed".
    scripts = tmp_path / ".venv-drumsep-directml" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / "python.exe").write_bytes(b"")
    (scripts.parent / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    assert setup.drum_identity(tmp_path, tmp_path / "models", "directml")


@windows_only
@pytest.mark.parametrize("action", ["inspect", "plan"])
def test_read_only_actions_report_an_empty_windows_runtime(tmp_path, monkeypatch, capsys, action):
    monkeypatch.setattr(setup, "detected_windows", lambda: hardware(RX, IGPU))
    monkeypatch.setattr(sys, "argv", [
        "setup", action, "--base", str(tmp_path / "base"), "--models", str(tmp_path / "models"),
        "--selected", "normal_stems", "--backend", "auto"])

    assert setup.main() == 0

    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result["ok"] and result["runtime_present"] is False
    assert result["effective_backend"] == "directml"


@windows_only
@pytest.mark.parametrize("custom_models", [False, True])
def test_footprint_is_remeasured_after_all_components(tmp_path, custom_models):
    base = tmp_path / "runtime"
    (base / "state").mkdir(parents=True)
    (base / "models").mkdir()
    (base / "models" / "a.ckpt").write_bytes(b"m" * 200)
    (base / "models" / "added_later.ckpt").write_bytes(b"m" * 300)
    state = base / "state" / "bootstrap.env"
    state.write_text("STATUS=ok\nINSTALLED_MODELS_BYTES=200\nINSTALLED_TOTAL_BYTES=200\n", encoding="ascii")
    environment = dict(os.environ)
    environment.pop("STEMWERK_COMPONENT_MODEL_DIR", None)
    if custom_models:
        environment["STEMWERK_COMPONENT_MODEL_DIR"] = str(tmp_path / "shared")

    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BOOTSTRAP),
         "-RuntimeBase", str(base), "-StateFile", str(state),
         "-LogFile", str(base / "logs" / "footprint.log"), "-Mode", "measure-footprint"],
        capture_output=True, text=True, env=environment, timeout=300)

    assert result.returncode == 0, result.stdout + result.stderr
    values = dict(line.split("=", 1) for line in state.read_text(encoding="ascii").splitlines() if "=" in line)
    assert values["STATUS"] == "ok"
    assert int(values["INSTALLED_RUNTIME_BYTES"]) > 0
    if custom_models:
        assert "INSTALLED_MODELS_BYTES" not in values and "INSTALLED_TOTAL_BYTES" not in values
    else:
        assert values["INSTALLED_MODELS_BYTES"] == "500"


def test_disk_space_preflight_covers_every_selected_component():
    """A clean install of all four components took 5,789 MiB plus 403 MiB pip cache."""
    iss = (ROOT.parents[1] / "installer" / "windows" / "STEMwerk.iss").read_text(encoding="utf-8")
    wizard = (ROOT.parents[1] / "installer" / "windows" / "STEMwerk_Wizard_Components.iss").read_text(encoding="utf-8")
    assert "RequiredMB := RequiredMB + AddedComponentsMB;" in iss
    floor = int(re.findall(r'#define MinimumFreeSpaceMB "(\d+)"', iss)[-1])
    body = wizard.split("function AddedComponentsMB", 1)[1].split("\nfunction ", 1)[0]
    extras = [int(value) for value in re.findall(r"Result \+ (\d+);", body)]
    assert floor + sum(extras) >= 5789 + 403


@pytest.mark.skipif(shutil.which("lua") is None, reason="Lua interpreter required")
@pytest.mark.parametrize("script", ["_internal/STEMwerk_Setup_Internal.lua", "STEMwerk_Save_Support_Bundle.lua"])
def test_lua_model_folder_follows_the_windows_setup_choice(tmp_path, script):
    source = (ROOT / script).read_text(encoding="utf-8").replace("\r\n", "\n")
    body = source.split("local function getModelCacheDir()", 1)[1].split("\nend\n", 1)[0]
    probe = tmp_path / "probe.lua"
    probe.write_text(
        'local OS = "Windows"\n'
        'local function getHome() return arg[1] end\n'
        'local function normalizePlatformPath(path) return path end\n'
        'os.getenv = function(name) if name == "LOCALAPPDATA" then return arg[1] end end\n'
        # The Windows branch joins with backslashes; other hosts need their own separator to read it.
        'local open, sep = io.open, package.config:sub(1, 1)\n'
        'io.open = function(path, mode) return open((path:gsub("\\\\", sep)), mode) end\n'
        "local function getModelCacheDir()" + body + "\nend\nio.write(getModelCacheDir())\n",
        encoding="utf-8",
    )

    def resolved():
        return subprocess.run([shutil.which("lua"), str(probe), str(tmp_path)], capture_output=True,
                              text=True, encoding="utf-8", check=True).stdout

    assert resolved() == str(tmp_path) + "\\STEMwerk\\models"
    saved = tmp_path / "STEMwerk" / "state" / "model_dir.txt"
    saved.parent.mkdir(parents=True)
    saved.write_text("D:\\Shared Models\r\n", encoding="utf-8-sig")
    assert resolved() == "D:\\Shared Models"


INSTALLER_DIR = ROOT.parents[1] / "installer" / "windows"
INSTALLER_SCRIPT = INSTALLER_DIR / "STEMwerk_Installer_Windows.ps1"


def finished_plan(**changes):
    selected = ["drum_separation", "normal_stems"]
    plan = {
        "event": "result", "ok": True, "verify_only": False, "effective_backend": "directml",
        "operations": {"runtime": {}, "models": {}, "remove_components": [], "remove_assets": []},
        "state": {"selected": selected},
        "readiness": {cid: {"directml": "ready"} for cid in selected},
    }
    for path, value in changes.items():
        node = plan
        *parents, leaf = path.split("__")
        for key in parents:
            node = node[key]
        node[leaf] = value
    return plan


@windows_only
def test_close_is_only_offered_for_a_proven_empty_plan(tmp_path):
    cases = {
        "empty": finished_plan(),
        "model": finished_plan(operations__models={"a.th": {"state": "missing"}}),
        "runtime": finished_plan(operations__runtime={"normal_stems": {"mode": "component-main"}}),
        "remove": finished_plan(operations__remove_components=["vocals_hq"]),
        "asset": finished_plan(operations__remove_assets=["a.th"]),
        "verify": finished_plan(verify_only=True),
        "failed": finished_plan(ok=False),
        "not_ready": finished_plan(readiness__normal_stems__directml="runtime_unverified"),
        "selection": finished_plan(state__selected=["normal_stems"]),
        "no_operations": finished_plan(operations=None),
    }
    for name, plan in cases.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(plan), encoding="utf-8")
    names = ",".join(f"'{name}'" for name in cases)
    out = run_powershell_functions(
        tmp_path,
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile("
        f"'{INSTALLER_SCRIPT}', [ref]$null, [ref]$null)\n"
        "foreach ($f in $ast.FindAll({ param($n) $n -is "
        "[System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-NothingToChange' }, $true)) {\n"
        "    . ([scriptblock]::Create($f.Extent.Text))\n"
        "}\n"
        f"foreach ($name in {names}) {{\n"
        '    $plan = Get-Content -LiteralPath (Join-Path $env:STEMWERK_TEST_DIR "$name.json") -Raw | ConvertFrom-Json\n'
        '    "$name=$(Test-NothingToChange $plan @(\'normal_stems\', \'drum_separation\'))"\n'
        "}\n",
    )
    assert dict(line.split("=") for line in out.split()) == {
        name: str(name == "empty") for name in cases
    }


@windows_only
def test_plan_only_mode_writes_nothing(tmp_path):
    base = tmp_path / "runtime"
    for name in ("state/installer_result.env", "logs/bootstrap.log", ".venv/marker", "bin/marker"):
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("STATUS=ok\n", encoding="ascii")

    def snapshot():
        return sorted((str(p.relative_to(base)), p.stat().st_mtime_ns) for p in base.rglob("*"))

    before = snapshot()
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALLER_SCRIPT),
         "-RuntimeBase", str(base), "-CleanRuntime", "-PlanOnly", "-PlanOutput", str(tmp_path / "plan.jsonl"),
         "-Components", "normal_stems", "-ModelDir", str(base / "models")],
        capture_output=True, text=True, errors="replace", timeout=120, check=False)
    assert result.returncode == 10, result.stdout + result.stderr
    assert snapshot() == before


def test_only_the_same_build_is_asked_whether_anything_would_change():
    """An older installed script ignores -PlanOnly and would run a full installation."""
    wizard = (INSTALLER_DIR / "STEMwerk_Wizard_Components.iss").read_text(encoding="utf-8")
    unchanged = wizard.split("function ChoicesUnchanged", 1)[1].split("\nfunction ", 1)[0]
    assert "GetPreviousData('StemBuild', '') <> '{#SetupBuildStamp}'" in unchanged
    assert "SetPreviousData(PreviousDataKey, 'StemBuild', '{#SetupBuildStamp}');" in wizard
    assert "NothingToChange := Result and ChoicesUnchanged;" in wizard
    assert wizard.count("InstalledPlanIsEmpty;") == 1
    iss = (INSTALLER_DIR / "STEMwerk.iss").read_text(encoding="utf-8")
    # Inno ignores WizardForm.Close while Cancel is hidden.
    assert "CancelButton.Visible := False" not in iss


@windows_only
def test_apply_keeps_the_verification_only_flag_of_the_plan(tmp_path):
    """Without it the applied plan differs from the confirmed one and Setup fails."""
    out = run_powershell_functions(
        tmp_path,
        "$ast = [System.Management.Automation.Language.Parser]::ParseFile("
        f"'{INSTALLER_SCRIPT}', [ref]$null, [ref]$null)\n"
        "foreach ($f in $ast.FindAll({ param($n) $n -is "
        "[System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in 'Get-VerifyOnlyArguments','Test-PlanAgain' }, $true)) {\n"
        "    . ([scriptblock]::Create($f.Extent.Text))\n"
        "}\n"
        "$verify = [pscustomobject]@{ plan_id = 'abc'; verify_only = $true }\n"
        "$install = [pscustomobject]@{ plan_id = 'abc'; verify_only = $false }\n"
        "$failed = [pscustomobject]@{ ok = $false; reason = '' }\n"
        "$changed = [pscustomobject]@{ ok = $false; reason = 'replan_required' }\n"
        "\"verify=$(@(Get-VerifyOnlyArguments $verify) -join ' ')\"\n"
        "\"install=$(@(Get-VerifyOnlyArguments $install).Count)\"\n"
        "\"failed-verify=$(Test-PlanAgain 1 $verify $failed)\"\n"
        "\"failed-install=$(Test-PlanAgain 1 $install $failed)\"\n"
        "\"changed=$(Test-PlanAgain 1 $install $changed)\"\n"
        "\"second-time=$(Test-PlanAgain 2 $verify $changed)\"\n"
        "\"passed=$(Test-PlanAgain 1 $verify ([pscustomobject]@{ ok = $true }))\"\n",
    )
    assert dict(line.split("=", 1) for line in out.splitlines() if line) == {
        "verify": "--verify-only", "install": "0",
        "failed-verify": "True", "failed-install": "False", "changed": "True",
        "second-time": "False", "passed": "False",
    }


@windows_only
def test_component_setup_runs_on_the_python_of_the_existing_runtime(tmp_path):
    """Processing checks DrumSep receipts inside .venv; they differ between Python versions."""
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text(
        "home = C:\\Py311\nversion = 3.11.0\nexecutable = C:\\Py311\\python.exe\n", encoding="utf-8")
    out = run_powershell_functions(
        tmp_path,
        '"base=$(Get-RuntimeBasePython $RuntimeBase)"\n'
        '"none=$(Get-RuntimeBasePython (Join-Path $RuntimeBase \'missing\'))"\n'
        "\"store=$(IsWindowsStorePython 'C:\\Users\\a\\AppData\\Local\\Microsoft\\WindowsApps\\python.exe')\"\n"
        "\"real=$(IsWindowsStorePython 'C:\\Py311\\python.exe')\"\n",
    )
    assert out.split() == ["base=C:\\Py311\\python.exe", "none=", "store=True", "real=False"]
    source = BOOTSTRAP.read_text(encoding="utf-8-sig")
    ensure = source.split('if ($Mode -eq "ensure-python") {', 1)[1].split("\n}\n", 1)[0]
    assert "@(Get-RuntimeBasePython $RuntimeBase) + $candidates" in ensure


@pytest.mark.skipif(shutil.which("lua") is None, reason="Lua required")
def test_german_component_rows_keep_the_noun_capitalised(tmp_path):
    repo = ROOT.parents[1]
    output = tmp_path / "de.svg"
    subprocess.run([shutil.which("lua"), str(repo / "tests/support/run_modular_setup_headless.lua"),
                    str(repo), "de", "reaper_native", "dark", str(output), ""], check=True, capture_output=True)
    drawn = output.read_text(encoding="utf-8")
    assert "Modell-Download" in drawn and "modell-download" not in drawn


def test_disk_space_counts_the_two_cuda_environments():
    """A first installation with NVIDIA needs about 20 GB, not 5 (measured on 28 December 2026)."""
    wizard = (ROOT.parents[1] / "installer/windows/STEMwerk_Wizard_Components.iss").read_text(encoding="utf-8")
    body = wizard.split("function AddedComponentsMB", 1)[1].split("\nfunction ", 1)[0]
    assert "Nvidia := (ChosenBackend <> 'cpu') and (Pos('nvidia', Lowercase(GpuStem)) > 0);" in body
    assert "'\\.venv\\Scripts\\python.exe') then\n    Result := Result + 6144;" in body
    assert "'\\.venv-drumsep-cuda\\Scripts\\python.exe') then\n      Result := Result + 7680;" in body
    assert 5120 + 6144 + 7680 + 768 > 19 * 1024
