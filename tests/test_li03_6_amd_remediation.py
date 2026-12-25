"""Regressions found by the LI-03.6 qualification on an AMD RX 9070.

R13: a clean ROCm or CPU installation resolved the CUDA build of torch.
R10/R11: the inspection ran its independent checks one after the other.
Q49: the reason why a component is unavailable did not reach Setup.
R25: generated support-bundle reports contained the home path and computer name.
Also: a check that ran out of time was reported as a broken runtime, and Kit Split
imported into a folder named "Direct Kit".
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
sys.path.insert(0, str(REAPER / "_internal"))
import stemwerk_component_setup as setup  # noqa: E402

LUA = shutil.which("lua5.4") or shutil.which("lua") or shutil.which("luajit")
needs_lua = pytest.mark.skipif(LUA is None, reason="no lua interpreter")
BUILDS = ("cpu", "rocm7.0", "cu128")


# --- R13: every backend resolves its own torch build ---------------------------------


def constraint_lines(tmp_path, version):
    """Run the bootstrap's own version-pin block against a stand-in torch."""
    boot = (REAPER / "STEMwerk_Bootstrap_Linux.sh").read_text()
    block = boot[boot.index('echo "librosa==0.11.0"'):boot.index('} > "${CONSTRAINTS_FILE}"')]
    code = re.search(r"<<'PY'[^\n]*\n(.*?)\nPY\n", block, re.S).group(1)
    for name in ("torch", "torchvision", "torchaudio"):
        (tmp_path / f"{name}.py").write_text(f"__version__ = {version!r}\n")
    return subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(tmp_path)}, check=True).stdout.splitlines()


@pytest.mark.parametrize("version", ["2.5.1+cpu", "2.5.1", "2.10.0+rocm7.0", "2.10.0+cu128"])
def test_constraints_name_the_installed_build(tmp_path, version):
    assert constraint_lines(tmp_path, version) == [f"{name}=={version}" for name in ("torch", "torchvision", "torchaudio")]


@pytest.mark.parametrize("slug", BUILDS)
def test_real_resolver_takes_the_build_of_the_selected_backend(tmp_path, slug):
    from tests.test_stage_i3_modular_provisioning import _build_wheel

    index = tmp_path / "pypi"
    index.mkdir()
    audio = _build_wheel(index, "audio-separator", "0.23.0", "py3", "none", "any")
    with zipfile.ZipFile(audio) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files[next(name for name in files if name.endswith("/METADATA"))] += b"Requires-Dist: torch\n"
    with zipfile.ZipFile(audio, "w") as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    _build_wheel(index, "torch", "2.10.0", "py3", "none", "any")  # the PyPI build: CUDA
    for build in BUILDS:
        _build_wheel(tmp_path / build, "torch", f"2.10.0+{build}", "py3", "none", "any")

    def resolve(pin, bucket):
        out = tmp_path / f"out-{pin}-{bool(bucket)}"
        (tmp_path / "constraints").write_text(f"torch=={pin}\n")
        command = [sys.executable, "-m", "pip", "download", "--no-index", "--no-cache-dir", "--find-links", str(index),
                   "-c", str(tmp_path / "constraints"), "--dest", str(out), "audio-separator==0.23.0"]
        if bucket:
            command += ["--find-links", str(tmp_path / slug)]
        subprocess.run(command, capture_output=True, text=True,
                       env={**os.environ, "PIP_CONFIG_FILE": os.devnull, "PIP_DISABLE_PIP_VERSION_CHECK": "1"})
        return sorted(path.name.split("-")[1] for path in out.glob("torch-*.whl"))

    assert resolve(f"2.10.0+{slug}", True) == [f"2.10.0+{slug}"]
    assert resolve(f"2.10.0+{slug}", False) == []
    assert resolve("2.10.0", False) == ["2.10.0"]  # the defect: the PyPI build satisfies a public pin


# --- an unfinished check is inconclusive, not broken ---------------------------------


def make_python(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


@pytest.mark.skipif(os.name != "posix", reason="needs a POSIX shell")
def test_a_probe_that_runs_out_of_time_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "PROBE_TIMEOUT_SECONDS", 0.3)
    assert setup.run_probe(make_python(tmp_path / "slow", "exec sleep 20\n"), "") == {"probe_timeout": True}
    assert setup.run_probe(make_python(tmp_path / "broken", "exit 1\n"), "") == {}


def rows(probes, components, monkeypatch, tmp_path, drum=(True, None)):
    for venv in (".venv", ".venv-drumsep", ".venv-drumsep-rocm"):
        make_python(tmp_path / venv / "bin/python", "exit 0\n")
    monkeypatch.setattr(setup, "drum_readiness", lambda *args: drum)
    plan = setup.resolve(components, "Linux", "x86_64")
    for asset in plan["assets"].values():
        asset["state"] = "ok"
    hardware = [{"device": "0x7550", "arch": "gfx1201", "simd_count": 112}]
    return setup.readiness(plan, probes, tmp_path, hardware, cache=tmp_path, state={})


def test_setup_names_an_unfinished_check(tmp_path, monkeypatch):
    result = rows({"probe_timeout": True}, ["normal_stems"], monkeypatch, tmp_path)["normal_stems"]
    assert result["rocm"] == "backend_unverified"
    assert result["runtime_details"] == {"cpu": "runtime_check_timeout", "rocm": "runtime_check_timeout"}


def test_an_unfinished_drum_check_offers_verification_not_repair(tmp_path, monkeypatch):
    ready = {"cpu": True, "rocm": True}
    result = rows({"main": ready, "drum_timeouts": ["rocm", "cpu"]}, ["normal_stems", "drum_separation"],
                  monkeypatch, tmp_path, drum=(False, None))
    assert result["normal_stems"]["rocm"] == "ready"
    assert result["drum_separation"]["runtime_details"]["rocm"] == "runtime_check_timeout"
    plan = {"components": ["normal_stems", "drum_separation"], "model_bytes": 0}
    assert setup.can_verify_drum_only(plan, {"selected": plan["components"]}, result, "rocm")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="managed Linux route")
def test_a_run_reports_an_unfinished_drum_check_as_a_timeout(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("li036_process", REAPER / "audio_separator_process.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    answer = {"probe_timeout": True}

    class Fake:
        DRUM_PROBE, PROBE_TIMEOUT_SECONDS = "", 120
        load_state = staticmethod(lambda *args: {"selected": ["drum_separation"]})
        verified_drum_source = staticmethod(lambda *args: ("rocm", None))
        drum_python = staticmethod(lambda base, source: base / "python")
        run_probe = staticmethod(lambda *args: answer)

    monkeypatch.setattr(module, "_load_internal_module", lambda *args: Fake)
    monkeypatch.setattr(module, "_main_torch_gpu_build", lambda: "rocm")
    python, kind, info = module._select_modular_drumsep_runtime(tmp_path, tmp_path, "gpu", "cuda:0", True, False)
    assert python is None
    assert info["rocm_detail"] == "verify_timeout:120s"
    assert module._drumsep_runtime_unavailable_reason(kind, info, "cuda:0") == "drumsep_runtime_verify_timeout"
    answer = {}
    python, kind, info = module._select_modular_drumsep_runtime(tmp_path, tmp_path, "gpu", "cuda:0", True, False)
    assert module._drumsep_runtime_unavailable_reason(kind, info, "cuda:0") == "drumsep_runtime_broken"


# --- R10/R11 -------------------------------------------------------------------------


def test_runtime_probes_run_side_by_side(tmp_path, monkeypatch):
    together = threading.Barrier(1 + len(setup.DRUM_VENVS), timeout=10)

    def probe(python, code, *args):
        together.wait()
        return {"main": {"cpu": True}} if code == setup.MAIN_PROBE else {"drum": {"cpu": True}}

    monkeypatch.setattr(setup, "run_probe", probe)
    ffmpeg = make_python(tmp_path / "bin/ffmpeg", "exit 0\n")
    assert ffmpeg.is_file()
    probes = setup.runtime_probes(tmp_path, "Linux")
    assert probes["main"] == {"cpu": True}
    assert probes["drum_sources"] == {source: {"cpu": True} for source in setup.DRUM_VENVS}
    assert set(setup.DRUM_VENVS) == {"cpu", "rocm", "cuda", "directml"}


# --- Q49 -----------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["cpu", "rocm"])
def test_setup_names_the_missing_component_dependency(tmp_path, monkeypatch, backend):
    ready, blocked = {"cpu": True, "rocm": True}, {"cpu": False, "rocm": False}
    reason = "component_dependency_missing:roformer:rotary-embedding-torch"
    probes = {
        "main": ready, "viperx": blocked, "foxjoy": ready,
        "dependency_consistency": {"ok": True, "errors": []},
        "component_dependency_consistency": {
            "demucs": {"ok": True, "errors": []}, "foxjoy": {"ok": True, "errors": []},
            "roformer": {"ok": False, "errors": [
                "a_component_import_failed:roformer:rotary_embedding_torch:No module named 'x'", reason]},
        },
    }
    result = rows(probes, ["normal_stems", "vocals_hq", "vocal_dereverb"], monkeypatch, tmp_path)
    assert result["normal_stems"][backend] == "ready"
    assert "runtime_details" not in result["normal_stems"]
    for component in ("vocals_hq", "vocal_dereverb"):
        assert result[component][backend] in {"runtime_unverified", "backend_unverified"}
        assert result[component]["runtime_details"][backend] == reason


def test_setup_shows_the_reason_for_every_backend():
    source = (REAPER / "_internal/STEMwerk_Setup_Components.lua").read_text()
    for backend in ("cpu", "cuda", "rocm"):
        assert f"if runtimeDetails.{backend} then" in source
    row = source[source.index('local parts = { "CPU: "'):source.index('subStatus = table.concat(parts, " · ")')]
    assert 'rowState.runtime_details[model.componentBackend(view, id, effectiveBackend())]' in row
    assert 'reason:find("^component_") or reason == "runtime_check_timeout"' in row


# --- Lua: folder name and support-bundle privacy ---------------------------------------


def lua(code, **env):
    result = subprocess.run([LUA, "-"], input=code, capture_output=True, text=True, env={**os.environ, **env})
    assert result.returncode == 0, result.stderr
    return result.stdout.rstrip("\n")


@needs_lua
@pytest.mark.parametrize("source, expected", [("dks_extract", "Kit Split"), ("dks_direct", "Direct Kit")])
def test_folder_is_named_after_the_workflow_that_ran(source, expected):
    script = (REAPER / "STEMwerk.lua").read_text()
    body = script[script.index("function activeDrumKitFolderSuffix()"):script.index("function activeDrumKitCompleteTitle()")]
    # In the released script this helper cannot see the run state and answers false.
    assert lua("function isExtractDrumKitWorkflowActive() return false end\n"
               "function trSafeValue(_, fallback) return fallback end\n"
               'DKS_WORKFLOW = { SOURCE_EXTRACT = "dks_extract" }\n'
               f'progressState = {{ workflowSource = "{source}" }}\n{body}\nprint(activeDrumKitFolderSuffix())') == expected


def test_shared_folder_of_several_items_uses_the_same_name():
    script = (REAPER / "STEMwerk.lua").read_text()
    assert ('local folderLabel = (multiTrackQueue.isDrumKitWorkflow or isDrumKitWorkflowActive()) '
            'and activeDrumKitFolderSuffix() or "Stems"') in script


def redact(text, home="/home/jan.smit"):
    source = (REAPER / "STEMwerk_Save_Support_Bundle.lua").read_text()
    trim = source[source.index("local function trim("):]
    trim = trim[:trim.index("\nend\n") + 5]
    body = source[source.index("local function redactIdentity("):source.index("local function sanitizeTextContent(")]
    return lua(f"{trim}{body}io.write(redactIdentity([====[{text}]====]))", HOME=home, USERPROFILE="", HOMEPATH="")


@needs_lua
@pytest.mark.parametrize("text, expected", [
    ("Runtime: /home/jan.smit/.local/share/STEMwerk", "Runtime: [HOME_DIR]/.local/share/STEMwerk"),
    ("PATH=/usr/bin:/home/jan.smit/bin:/bin", "PATH=/usr/bin:[HOME_DIR]/bin:/bin"),
    ("file:///home/jan.smit/a b", "file://[HOME_DIR]/a b"),
    ("home=/home/jan.smit", "home=[HOME_DIR]"),
    ("/Users/eva/Library and C:\\Users\\eva\\x and C:\\\\Users\\\\eva\\\\x",
     "[HOME_DIR]/Library and [HOME_DIR]\\x and [HOME_DIR]\\\\x"),
    ("/data/home-studio/x https://example.org/home/page", "/data/home-studio/x https://example.org/home/page"),
    ("runs/a/vocals.wav temp/STEMwerk_1_2", "runs/a/vocals.wav temp/STEMwerk_1_2"),
    ("INFO - separator - System: Linux Node: studio-pc Release: 6.1 Machine: x",
     "INFO - separator - System: Linux Node: [HOST_NAME] Release: 6.1 Machine: x"),
    ("uname -a: Linux studio-pc 6.18.64-1-lts #1 SMP", "uname -a: Linux [HOST_NAME] 6.18.64-1-lts #1 SMP"),
])
def test_reports_hide_home_and_computer_name_and_nothing_else(text, expected):
    assert redact(text) == expected


@needs_lua
def test_custom_home_with_spaces_and_pattern_characters():
    assert redact("x=/srv/Jan (studio)-1/a /srv/Jan (studio)-12/b", home="/srv/Jan (studio)-1") == \
        "x=[HOME_DIR]/a /srv/Jan (studio)-12/b"


def test_every_generated_report_goes_through_the_redaction():
    source = (REAPER / "STEMwerk_Save_Support_Bundle.lua").read_text()
    assembly = source[source.index("local function performBundleCollection()\n"):]
    assembly = assembly[:assembly.index("\nend\n")]
    wrapper = "local writeFile = function(path, data, mode) return writeFile(path, redactIdentity(data), mode) end"
    assert assembly.count("local writeFile") == 1
    # Before the first write, so no report in this function can bypass it.
    assert wrapper in assembly[:assembly.index('"support_bundle_timings.txt"')]
    for name in ("README.txt", "temp_inventory.txt", "processing_summary.txt", "platform_details.txt",
                 "python_diagnostics.txt", "diagnostics.txt", "drumsep_runtime_status.txt", "support_bundle_result.txt"):
        assert f'joinPath(bundleDir, "{name}")' in assembly
    assert 'writeFile(evidenceManifest, readFile(evidenceManifest), "wb")' in assembly


@pytest.mark.parametrize("onnxruntime, early, final", [(False, True, False), (True, True, True)])
def test_audio_separator_is_accepted_before_onnxruntime_is_installed(tmp_path, onnxruntime, early, final):
    """The installer checks audio-separator first and adds onnxruntime after that check passes."""
    names = {"audio_separator", "stemwerk_core", *setup.AUDIO_SEPARATOR_RUNTIME_IMPORTS, *setup.MAIN_RUNTIME_IMPORTS}
    for name in names - {"onnxruntime"} | ({"onnxruntime"} if onnxruntime else set()):
        package = tmp_path / name.replace(".", "/")
        package.mkdir(parents=True, exist_ok=True)
        for folder in (package, *package.parents):
            if folder == tmp_path:
                break
            (folder / "__init__.py").touch()
    # As in audio-separator 0.23.0, where separator.py starts with this import.
    (tmp_path / "audio_separator/separator/__init__.py").write_text("import onnxruntime\n")
    for name, version in {"audio-separator": "0.23.0", "numpy": "1.26.4", "onnx2torch": "1.5.15"}.items():
        info = tmp_path / f"{name.replace('-', '_')}-{version}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    code = ("import json, sys; sys.path[:0] = sys.argv[1:]; import stemwerk_component_setup as s; r = {}\n"
            "for scope in ('audio_separator', 'main'):\n"
            "    d = s.evaluate_main_runtime_dependencies(scope=scope, check_metadata=False)\n"
            "    r[scope] = d['ok'] and all(g['ok'] for g in d['component_dependencies'].values())\n"
            "print(json.dumps(r))")
    out = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(tmp_path), str(REAPER / "_internal")],
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == {"audio_separator": early, "main": final}
