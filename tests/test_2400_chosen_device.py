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


HEAD = """
debugLog = function() end
local ext, stored = {}, nil
reaper = { GetExtState = function(_, k) return ext[k] or "" end, SetExtState = function(_, k, v) ext[k] = v end }
isGpuLikeDevice = function(d) return d.type == "cuda" or d.type == "directml" or d.type == "mps" end
buildRuntimeGpuUiLabel = function(d) return d.name end
saveSettings = function() stored = SETTINGS.device end
local function card(id, name) return { id = id, name = name, type = id:match("^%a+") } end
"""


def scenario(tmp_path, body, os_name="Windows", arch="x86_64"):
    path = tmp_path / "devices.lua"
    path.write_text(DEVICES, encoding="utf-8")
    return lua(f"""OS, ARCH = "{os_name}", "{arch}"
{HEAD}
local D = dofile("{path}")
D.configure({{ OS = OS, ARCH = ARCH, PATH_SEP = "/", getHome = function() return "{tmp_path}" end,
  T = function(k) return k end, DEVICES = {{}} }})
local found = {{}}
D.applyFreshDeviceProbeCache = function() return false end
D.refreshRuntimeDevices = function()
  local list = nil
  if found then list = {{}} for i, d in ipairs(found) do list[i] = card(d.id, d.name) end end
  D.applyRuntimeDevicesFromParsed(list, '{{"mps_available": true}}', 1, {{ skipQuickBench = true }})
end
{body}""").split("\n")


BOTH = '{ card("directml:0", "AMD Radeon RX 9070"), card("directml:1", "AMD Radeon 780M Graphics") }'


@pytest.mark.parametrize("chosen, name, now, device", [
    # two cards, and one of them is gone: the other one gets the name "directml"
    ("directml:0", "AMD Radeon RX 9070", '{ card("directml", "AMD Radeon 780M Graphics") }', None),
    ("directml:1", "AMD Radeon 780M Graphics", '{ card("directml", "AMD Radeon RX 9070") }', None),
    ("directml:0", "AMD Radeon RX 9070", '{ card("directml", "AMD Radeon RX 9070") }', "directml"),
    ("directml", "AMD Radeon 780M Graphics", BOTH, "directml:1"),  # the same card, another number
    ("directml:1", "AMD Radeon 780M Graphics", BOTH, "directml:1"),
    ("cuda:1", "NVIDIA GeForce RTX 3060", '{ card("cuda:0", "NVIDIA GeForce RTX 4090") }', None),
    ("cuda:0", "NVIDIA GeForce RTX 3060", '{ card("cuda:0", "NVIDIA GeForce RTX 4090") }', None),
    ("cuda:0", "AMD Radeon RX 9070", '{ card("cuda:0", "AMD Radeon RX 9070 XT") }', None),
    ("cuda:0", "AMD Radeon RX 9070", "{}", None),
    ("cuda:0", "AMD Radeon RX 9070", "nil", None),  # the check itself failed
    # a name that says nothing is no reason to refuse
    ("directml:0", "AMD Radeon RX 9070", '{ card("directml", "DirectML GPU 0") }', "directml"),
    ("cuda:0", "", '{ card("cuda:0", "NVIDIA GeForce RTX 3060 Laptop GPU") }', "cuda:0"),
    ("directml:1", "", '{ card("directml", "AMD Radeon RX 9070") }', None),  # a choice of an earlier version
])
def test_a_run_needs_the_very_card_that_was_chosen(tmp_path, chosen, name, now, device):
    """Each run is a click on a toolbar button: also the second one is refused, and nothing is changed for good."""
    os_name = "Windows" if chosen.startswith("directml") else "Linux"
    remember = f'D.rememberChosenDevice("{chosen}", "{name}")' if name else ""
    out = scenario(tmp_path, f"""SETTINGS = {{ device = "{chosen}" }}
{remember}
found = {now}
for click = 1, 2 do local missing = D.missingChosenDevice(false); print(missing and "missing" or SETTINGS.device) end
D.missingChosenDevice(false)
found = {{ card("{chosen}", "{name}") }}
print(D.missingChosenDevice(false) and "missing" or SETTINGS.device)""", os_name)
    assert out[:2] == [device or "missing"] * 2
    if device is None:
        assert out[2] == chosen  # connected again: it is used again


@pytest.mark.parametrize("choice", ["auto", "cpu"])
def test_auto_and_cpu_never_stop_a_run(tmp_path, choice):
    assert scenario(tmp_path, f"""SETTINGS = {{ device = "{choice}" }}
D.rememberChosenDevice("{choice}", "x")
found = nil
print(D.missingChosenDevice(false), SETTINGS.device)""") == [f"nil\t{choice}"]


def test_a_new_choice_ends_the_refusal(tmp_path):
    assert scenario(tmp_path, """SETTINGS = { device = "directml:0" }
D.rememberChosenDevice("directml:0", "AMD Radeon RX 9070")
print(D.missingChosenDevice(false))
D.rememberChosenDevice("auto", "Auto")
print(D.missingChosenDevice(false))""") == ["AMD Radeon RX 9070", "nil"]


def test_direct_kit_goes_by_its_own_list_unless_the_card_is_another_one(tmp_path):
    out = scenario(tmp_path, """SETTINGS = { device = "cuda:0" }
D.rememberChosenDevice("cuda:0", "AMD Radeon RX 9070")
print(D.missingChosenDevice(true))
RUNTIME_DEVICES = { { id = "cpu" } }
print(D.missingChosenDevice(true))
RUNTIME_DEVICES = { card("cuda:0", "AMD Radeon 780M Graphics") }
print(D.missingChosenDevice(true))
RUNTIME_DEVICES = { card("cuda:0", "AMD Radeon RX 9070") }
print(D.missingChosenDevice(true))
SETTINGS.device = "auto"
print(D.missingChosenDevice(true))""", "Linux")
    assert out == ["nil", "nil", "AMD Radeon RX 9070", "nil", "AMD Radeon RX 9070"]


@pytest.mark.parametrize("requested, present, sent", [
    ("directml:1", "directml", "directml:1"), ("directml:0", "directml", "directml"),
    ("directml:1", "directml:0", "directml:1"), ("directml", "directml:0", "directml:0"),
    ("cuda:1", "cuda:0", "cuda:1"), ("cuda:0", "cuda:0", "cuda:0"), ("cuda", "cuda:0", "cuda:0"),
])
def test_the_worker_gets_the_number_that_was_chosen(tmp_path, requested, present, sent):
    assert scenario(tmp_path, f"""SETTINGS = {{ device = "auto" }}
RUNTIME_DEVICES = {{ card("{present}", "x") }}
print(D.normalizeRequestedDeviceForRuntime("{requested}"))""") == [sent]


@pytest.mark.parametrize("requested, effective, other", [
    ("cuda:1", "cuda:0", True), ("directml:1", "directml", True), ("directml:0", "directml:1", True),
    ("cuda:0", "cpu", True), ("mps", "cpu", True), ("directml:0", "directml", False), ("cuda:1", "cuda:1", False),
    ("cuda", "cuda:0", False), ("directml", "directml:0", False), ("auto", "cuda:1", False), ("cpu", "cpu", False),
])
def test_the_worker_refuses_another_card(requested, effective, other):
    assert _load_audio_separator_process_module()._is_another_device(requested, effective) is other


def test_kit_split_refuses_another_card_in_its_first_stage(tmp_path, monkeypatch, capsys):
    code, calls = run_worker(tmp_path, monkeypatch, "dks_extract", "cuda:1", "cuda:0|Other card")
    assert code != 0 and calls == []


@pytest.mark.parametrize("device, requested, variable, value", [
    ("cuda", "cuda:1", "CUDA_VISIBLE_DEVICES", "1"), ("rocm", "cuda:1", "HIP_VISIBLE_DEVICES", "1"),
    ("cuda", "cuda:0", "CUDA_VISIBLE_DEVICES", None), ("rocm", "auto", "HIP_VISIBLE_DEVICES", None),
    ("cpu", "cpu", "CUDA_VISIBLE_DEVICES", ""),
])
def test_the_drum_helper_sees_only_a_second_card_that_was_chosen(tmp_path, monkeypatch, device, requested, variable, value):
    module = _load_audio_separator_process_module()
    seen = {}
    monkeypatch.setattr(module, "_emit_drumsep_subprocess_env_diagnostics", lambda _diag: None)
    real = module.build_drumsep_subprocess_env

    def build(*args):
        env, diag = real(*args)
        seen["env"] = env
        return env, diag

    monkeypatch.setattr(module, "build_drumsep_subprocess_env", build)
    monkeypatch.setattr(module, "_drumsep_launcher_path", lambda: tmp_path / "missing.py")
    ok, _, reason, _ = module._run_direct_dks_drumsep_helper(
        tmp_path / "in.wav", tmp_path, str(tmp_path), Path("/rt/bin/python"), "m", "m",
        device=device, requested_device=requested)
    assert not ok and reason == "drumsep_helper_failed"
    assert seen["env"].get(variable) == value


def test_the_run_is_stopped_before_anything_is_read_or_written():
    body = MAIN[MAIN.index("function runSeparationWorkflow("):]
    stop = body.index("DEVICE_RUNTIME.missingChosenDevice(isDirectDKS)")
    assert stop < body.index("getComponentReadiness") and "not plusSpec and" in body[stop - 40:stop]
    for name in ("i18n/languages.lua", "scripts/reaper/i18n/languages.lua"):
        assert (ROOT / name).read_text(encoding="utf-8").count("chosen_device_missing = ") == 3


@pytest.mark.parametrize("found, missing", [('{ card("mps", "Apple MPS") }', False), ("{}", True)])
def test_a_chosen_mps_is_kept_or_refused(tmp_path, found, missing):
    out = scenario(tmp_path, f"""SETTINGS = {{ device = "mps" }}
D.rememberChosenDevice("mps", "Apple MPS")
found = {found}
print(D.missingChosenDevice(true), SETTINGS.device)
print(D.missingChosenDevice(false), SETTINGS.device)""", "macOS", "arm64")
    assert [line.startswith("Apple MPS") for line in out] == [missing] * 2
    if not missing:
        assert out == ["nil\tmps"] * 2


def test_the_documents_name_what_was_tested():
    readme, notes = ((ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "docs/RELEASE_2.4.0.0.md"))
    for text in (readme, notes):
        assert "brew install ffmpeg" in text and "not signed or notarized" in text
        assert "15.7.9" in text and "26.7.3" in text and "RTX 3060 Laptop" in text
    for language in ("", ".nl", ".de"):
        guide = (ROOT / f"installer/windows/STEMwerk_Windows_Setup_Guide{language}.md").read_text(encoding="utf-8-sig")
        section = guide[guide.index("Vocals De-Reverb\n\n- "):]
        assert section.index("NVIDIA: ") < section.index("6 GB") < section.index("RTX 3060 Laptop")
