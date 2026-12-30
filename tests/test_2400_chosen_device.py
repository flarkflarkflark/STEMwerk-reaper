"""A chosen graphics card never runs on the CPU without a word, and the CPU is never shown as a card."""
import subprocess
from pathlib import Path

import pytest

from tests.test_dependency_constraints import _load_audio_separator_process_module
from tests.test_linux_amd_drumsep_cpu_reporting import T_STUB, _extract_lua_function

ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "scripts/reaper/STEMwerk.lua").read_text(encoding="utf-8")
DEVICES = (ROOT / "scripts/reaper/_internal/STEMwerk_Devices.lua").read_text(encoding="utf-8")
CARDS = ["cuda", "cuda:0", "cuda:1", "rocm", "directml", "directml:0", "mps"]


def lua(code):
    result = subprocess.run(["lua", "-"], input=code, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.mark.parametrize("device", CARDS)
def test_the_cpu_runtime_is_refused_for_a_chosen_card(device):
    module = _load_audio_separator_process_module()
    module._explicit_gpu_selector_backend = lambda _device: "cuda"
    python, kind, _ = module._refuse_quiet_cpu(device, Path("/rt/python"), "cpu", {})
    assert python is None and kind == ("cuda_unavailable" if device.startswith("cuda") else "broken")


@pytest.mark.parametrize("device, kind", [("auto", "cpu"), ("", "cpu"), ("cpu", "cpu"), ("cuda:0", "cuda"),
                                          ("cuda:0", "rocm"), ("directml:0", "directml"), ("mps", "mps")])
def test_every_other_choice_is_kept(device, kind):
    module = _load_audio_separator_process_module()
    given = (Path("/rt/python"), kind, {"detail": "ok"})
    assert module._refuse_quiet_cpu(device, *given) == given


def run_worker(tmp_path, monkeypatch, source, device, preview):
    module = _load_audio_separator_process_module()
    calls = []
    (tmp_path / "in.wav").write_bytes(b"RIFF")
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(tmp_path / "models"))
    module._require_core = lambda: None
    module._emit_source_contamination_diagnostics = lambda: None
    module._resolve_normal_runtime_device = lambda d: (d, d, preview, ["auto", "cpu"])
    module._explicit_gpu_selector_backend = lambda _device: "cuda"

    def select(*args, **kwargs):
        calls.append("select")
        return Path("/rt/python"), "cpu", {}

    module._select_drumsep_runtime = select
    module._direct_dks_preflight_check = lambda *a, **k: pytest.fail("the run went on")
    monkeypatch.setattr(module.sys, "argv", [
        "worker", str(tmp_path / "in.wav"), str(tmp_path / "out"), "--model", "htdemucs", "--device", device,
        "--workflow-mode", "drumkit", "--workflow-source", source])
    return module.main(), calls


@pytest.mark.parametrize("device", ["cuda:0", "directml:0", "mps"])
def test_kit_split_refuses_a_chosen_card_that_is_gone_in_its_first_stage(tmp_path, monkeypatch, capsys, device):
    code, calls = run_worker(tmp_path, monkeypatch, "dks_extract", device, "cpu|CPU")
    assert code != 0 and calls == []
    assert "Runtime device fallback blocked" in capsys.readouterr().err


@pytest.mark.parametrize("source", ["dks_direct", "dks_extract"])
def test_the_drum_stage_refuses_the_cpu_for_a_chosen_card(tmp_path, monkeypatch, capsys, source):
    code, calls = run_worker(tmp_path, monkeypatch, source, "cuda:0", "cuda:0|Card")
    err = capsys.readouterr().err
    assert code != 0 and calls == ["select"]
    assert "drumsep_requested_device_unavailable=cuda:0" in err and "error_reason=drumsep_cuda_unavailable" in err


@pytest.mark.parametrize("os_name, arch, expected", [("macOS", "arm64", "mps"), ("macOS", "x86_64", "cpu"), ("Linux", "x86_64", "cpu")])
@pytest.mark.parametrize("devices", ["nil", '{{id="auto"},{id="cpu"}}', '{{id="cpu"},{id="mps"}}'])
def test_a_chosen_mps_reaches_the_worker_also_without_a_device_list(os_name, arch, expected, devices):
    platform = _extract_lua_function(DEVICES, "isAppleSiliconMpsPlatform")
    normalize = _extract_lua_function(DEVICES, "DEVICE_RUNTIME.normalizeRequestedDeviceForRuntime")
    assert lua(f"""OS, ARCH, C, DEVICE_RUNTIME, RUNTIME_DEVICES = "{os_name}", "{arch}", {{}}, {{}}, {devices}
{platform}
{normalize}
print(DEVICE_RUNTIME.normalizeRequestedDeviceForRuntime("mps"))""") == expected


NAMES = {
    "Intel(R) Core(TM) i7-4750HQ CPU @ 2.00GHz": "CPU", "Intel Core i7-4750HQ": "CPU", "Intel(R) Xeon(R) E5-2680 v4": "CPU",
    "AMD Ryzen 7 8700G w/ Radeon 780M Graphics": "CPU", "AMD Ryzen 9 7950X 16-Core Processor": "CPU",
    "AMD EPYC 7763": "CPU", "Intel(R) UHD Graphics 620": "GPU", "Intel(R) Arc(TM) A770 Graphics": "GPU",
    "AMD Radeon RX 9070": "GPU", "NVIDIA GeForce RTX 3060 Laptop GPU": "NVIDIA CUDA",
}


@pytest.mark.parametrize("name", NAMES)
def test_the_name_of_a_processor_is_not_a_graphics_card(name):
    code = T_STUB + _extract_lua_function(MAIN, "formatUserFacingProcessingDeviceLabel")
    assert lua(code + f'\nprint(formatUserFacingProcessingDeviceLabel("", "{name}"))') == NAMES[name]


FOOTER = ["executionBackendToken", "parseRuntimeMetadataFromLogFile", "formatUserFacingProcessingDeviceLabel",
          "sanitizeUserFacingMethodLabel", "preferredRuntimeSelection", "refreshProgressRuntimeMetadataFromLogFile",
          "inferProgressStageIndex", "activeDrumsepCpuFallbackLabel", "buildDksFooterDeviceIntent",
          "deriveResolvedRuntimeFooter", "hasRuntimeSchedulerDeviceType"]


@pytest.mark.parametrize("devices, expected", [
    ('{{id="auto"},{id="cpu"}}', "Auto [CPU]|"),
    ('{{id="auto"},{id="cpu"},{id="cuda:0",type="cuda"}}', "Auto [CPU]|CPU fallback"),
])
def test_only_a_computer_with_a_card_can_fall_back(tmp_path, devices, expected):
    log = tmp_path / "log.txt"
    log.write_text("normalized_device_request=auto\ndrumsep_runtime_selected=cpu\ndrumsep_runtime_selection_policy=fallback_cpu\n"
                   "drumsep_gpu_capable=no\ncpu_device_name=Intel(R) Core(TM) i7-4750HQ CPU @ 2.00GHz\n"
                   "drumsep_helper_backend_runtime=cpu\ndrumsep_helper_device_arg=cpu\nbackend_runtime=cpu\neffective_device=cpu\n")
    code = T_STUB + f"""
SETTINGS, UI_PROGRESS, RUNTIME_DEVICES = {{device = "auto"}}, {{}}, {devices}
progressState = {{logFile = "{log}", rawStage = "DrumSep batches", stage = ""}}
function isDrumKitWorkflowActive() return true end
""" + "\n".join(_extract_lua_function(MAIN, name) for name in FOOTER) + """
refreshProgressRuntimeMetadataFromLogFile(false)
print(buildDksFooterDeviceIntent(deriveResolvedRuntimeFooter(nil)) .. "|" .. activeDrumsepCpuFallbackLabel())"""
    assert lua(code) == expected


def test_a_run_on_the_cpu_names_its_device_from_the_start(tmp_path):
    log = tmp_path / "log.txt"
    log.write_text("device=cpu\nbackend=cpu\n")
    code = T_STUB + "\n".join(_extract_lua_function(MAIN, name) for name in FOOTER[:2])
    assert lua(code + f'\nprint(parseRuntimeMetadataFromLogFile("{log}", 400).previewRuntime)') == "cpu"
    log.write_text("device=cuda:0\nbackend=gpu\nnormal_workflow_device_in_use=cuda|Card\n")
    assert lua(code + f'\nprint(parseRuntimeMetadataFromLogFile("{log}", 400).previewRuntime)') == "cuda"


def test_items_are_counted_on_their_own_track():
    """Two items on the first track and two on the second gave [3/2] and [4/2]."""
    start = MAIN.index("                    -- original_selection_order counts over all tracks")
    body = MAIN[start:MAIN.index("                end\n\n                table.insert(trackJobs", start)]
    assert lua(f"""for _, track in ipairs({{{{"a", "b"}}, {{"c", "d"}}}}) do
  for _, item in ipairs(track) do
    local trackName, selectedItems, displayTrackName = "T", track, nil
{body}
    io.write(displayTrackName, " ")
  end
end""") == "T [1/2] T [2/2] T [1/2] T [2/2]"


@pytest.mark.parametrize("chosen, saved", [("cuda:0", "cuda:0"), ("mps", "mps"), ("directml:0", "directml:0"),
                                           ("auto", "auto"), ("cpu", "cpu")])
@pytest.mark.parametrize("found", ["nil", '{ { id = "auto" }, { id = "cpu", name = "CPU", type = "cpu" } }'])
def test_a_second_click_on_a_toolbar_button_still_asks_for_the_chosen_card(tmp_path, chosen, saved, found):
    """The list of devices replaced the setting, so only the first click was refused."""
    path = tmp_path / "devices.lua"
    path.write_text(DEVICES, encoding="utf-8")
    code = f"""
OS, ARCH = "Linux", "x86_64"
debugLog = function() end
SETTINGS = {{ device = "{chosen}" }}
local stored = "{chosen}"
saveSettings = function() stored = SETTINGS.device end
isGpuLikeDevice = function() return false end
local D = dofile("{path}")
D.configure({{ OS = OS, ARCH = ARCH, PATH_SEP = "/", getHome = function() return "{tmp_path}" end,
  debugLog = debugLog, T = function(k) return k end, DEVICES = {{}} }})
D.applyFreshDeviceProbeCache = function() return false end
D.refreshRuntimeDevices = function() D.applyRuntimeDevicesFromParsed({found}, nil, 1, {{ skipQuickBench = true }}) end
for click = 1, 2 do
  D.refreshRuntimeDevicesForRun(SETTINGS.device)
  print(SETTINGS.device, stored)
end
SETTINGS.device = "{chosen}"
D.refreshRuntimeDevices()
print(SETTINGS.device)"""
    words = lua(code).split()
    assert words[:4] == [saved] * 4
    assert words[4] == ("cpu" if chosen == "cpu" else "cpu" if chosen == "mps" and found != "nil" else "auto")
