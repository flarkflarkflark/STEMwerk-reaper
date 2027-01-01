"""Waiting that Flark reported on 28 December 2026: the device list, the start of Stem Split, the Setup window."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_stage_k_r3_65_behavioral_adequacy as window  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
INTERNAL = REAPER / "_internal"
LUA = shutil.which("lua5.4") or shutil.which("lua")
pytestmark = pytest.mark.skipif(LUA is None, reason="needs Lua")


def lua(script):
    done = subprocess.run([LUA, "-"], input=script, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


# --- device list ------------------------------------------------------------

DEVICES = r"""
OS = "Windows"
PYTHON_PATH, SEPARATOR_SCRIPT = "C:/py.exe", "C:/sep.py"
SETTINGS = { device = "%(device)s" }
function saveSettings() end
function debugLog() end
local clock = 1800000000
os.time = function() return clock end
os.getenv = function() return "%(state)s" end
local asked, started = 0, 0
reaper = { ExecProcess = function() started = started + 1 end, time_precise = function() return started end,
    RecursiveCreateDirectory = function(path) os.execute('mkdir -p "' .. path .. '"'); return 1 end }
local ANSWER = 'STEMWERK_ENV_JSON {"cuda_count": 1}\nSTEMWERK_CUDA_DEVICE\tcuda:0\tNVIDIA GeForce RTX 3060 Laptop GPU\n'
local D = dofile("%(internal)s/STEMwerk_Devices.lua")
D.configure({
    PATH_SEP = "/", script_path = "%(state)s/", repo_root = "", T = function(key) return key end,
    getRuntimePaths = function() return { runtimeState = "%(state)s" } end,
    quoteArg = function(value) return '"' .. value .. '"' end, fileExists = function() return false end,
    getFlatpakTempBase = function() end, getHome = function() return "%(state)s" end, isAbsolutePath = function() return true end,
    exec_capture = function() asked = asked + 1; return 0, ANSWER end,
})
local function ids()
    local list = {}
    for _, device in ipairs(RUNTIME_DEVICES or {}) do list[#list + 1] = device.id end
    return table.concat(list, ",")
end
%(body)s
print("asked", asked); print("started", started); print("ids", ids())
"""


def devices(tmp_path, body, device="auto"):
    rows = lua(DEVICES % {"state": tmp_path.as_posix(), "internal": INTERNAL.as_posix(), "body": body, "device": device})
    return dict(row.split("\t", 1) for row in rows)


def test_a_run_shortly_after_a_check_does_not_ask_again(tmp_path):
    body = "D.refreshRuntimeDevicesForRun('auto'); clock = clock + 500\n" \
           "D.refreshRuntimeDevicesForRun('auto'); D.refreshRuntimeDevicesForRun('cuda:0')"
    result = devices(tmp_path, body)
    assert result["asked"] == "1" and "cuda:0" in result["ids"]


def test_an_old_check_or_an_unknown_card_asks_again(tmp_path):
    result = devices(tmp_path, "D.refreshRuntimeDevicesForRun('auto'); clock = clock + 700\n"
                               "D.refreshRuntimeDevicesForRun('auto'); D.refreshRuntimeDevicesForRun('cuda:1')")
    assert result["asked"] == "3"


def test_the_cpu_needs_no_question(tmp_path):
    assert devices(tmp_path, "D.refreshRuntimeDevicesForRun('cpu')")["asked"] == "0"


def test_the_last_known_list_is_shown_at_once(tmp_path):
    body = "D.refreshRuntimeDevices(true); RUNTIME_DEVICES = nil; clock = clock + 90000\n" \
           "print('fresh', D.applyFreshDeviceProbeCache()); print('last', D.applyLastKnownDevices())"
    result = devices(tmp_path, body)
    assert result["fresh"].startswith("false") and result["last"] == "true" and "cuda:0" in result["ids"]


def test_another_python_does_not_get_the_old_list(tmp_path):
    body = "D.refreshRuntimeDevices(true); RUNTIME_DEVICES = nil; PYTHON_PATH = 'D:/other.exe'\n" \
           "print('last', D.applyLastKnownDevices())"
    assert devices(tmp_path, body)["last"] == "false"


def test_closing_setup_leads_to_one_new_check_only(tmp_path):
    body = "D.refreshRuntimeDevices(true); local mark = tostring(clock + 5) .. ':123'; clock = clock + 6\n" \
           "D.refreshDevicesAfterSetup(mark); local first = started; RUNTIME_DEVICE_PROBE.active = false\n" \
           "clock = clock + 10; D.refreshRuntimeDevices(true)\n" \
           "clock = clock + 60; D.refreshDevicesAfterSetup(mark); print('first', first)"
    result = devices(tmp_path, body)
    assert result["first"] == "1" and result["started"] == "1"


def test_the_window_uses_these_routes():
    main = (REAPER / "STEMwerk.lua").read_text(encoding="utf-8")
    assert main.count("DEVICE_RUNTIME.refreshDevicesAfterSetup(lastCompRefresh)") == 2
    dialog = main[main.index("showStemSelectionDialog = function()"):main.index("-- Unique temp folder helper")]
    # Vocals HQ and De-Reverb start a check when the list is empty, so the list comes first.
    assert dialog.index("applyLastKnownDevices()") < dialog.index("restoreDialogWorkflowSelection()")
    workflow = (INTERNAL / "STEMwerk_Workflow.lua").read_text(encoding="utf-8")
    assert "C.refreshRuntimeDevicesForRun(requestedUiDevice)" in workflow
    assert "refreshRuntimeDevicesForRun   = DEVICE_RUNTIME.refreshRuntimeDevicesForRun" in main


# --- name of the card while processing ---------------------------------------

def cut(source, start, end):
    first = source.index(start)
    return source[first:source.index(end, first)]


def test_the_progress_window_knows_the_card_from_the_start(tmp_path):
    main = (REAPER / "STEMwerk.lua").read_text(encoding="utf-8")
    log = tmp_path / "log.txt"
    log.write_text("backend=gpu\nSTEMWERK_DIAG effective_device=cuda:0\n"
                   "normal_workflow_device_in_use=cuda|NVIDIA GeForce RTX 3060 Laptop GPU\n", encoding="utf-8")
    body = cut(main, "function executionBackendToken(value)", "-- Keep the live polling path")
    rows = lua(body + f'\nlocal i = parseRuntimeMetadataFromLogFile("{log.as_posix()}", 400)\n'
               "print(i.previewRuntime); print(i.previewDeviceName); print(i.observedBackend)")
    assert rows == ["cuda", "NVIDIA GeForce RTX 3060 Laptop GPU", "nil"]  # announced, not yet proven
    live = cut(main, "UI_PROGRESS.formatProcessingHardwareSummary({\n                stageIdx", "})")
    assert "progressState._runtimeSelected or progressState._previewRuntime" in live
    assert "progressState._deviceName or progressState._previewDeviceName" in live
    completion = cut(main, "function resolveResultReportingTriple(data)", "function resolveSingleTrackMethodLabel")
    assert "review" not in completion


# --- Setup window --------------------------------------------------------------

def test_the_setup_window_opens_with_the_last_result_and_keeps_checking():
    window._run(window._cs_program(r"""
local last = { ok = true, backend_mode = "cuda", supported_backends = {"cpu", "cuda"}, runtime_present = true,
    state = { selected = {"normal_stems", "drum_separation"} }, readiness = {}, plan = {}, operations = {} }
local answer, asked = nil, 0
ctx.canApply, ctx.openInstaller, ctx.reason = false, function() end, tostring
ctx.launch = function(action) asked = asked + 1; return { action = action } end
ctx.poll = function() if answer then return answer, nil, true end return nil, nil, false end
ctx.lastView = function() return last end

deferQueue = {}
sc.open(ctx)
local f = frames[#frames]
assert(asked == 1 and f.job == "inspect", "the check runs")
assert(f.selected == "normal_stems,drum_separation" and f.backend == "cuda", "last result shown")
assert(next(f.actions or {}) == nil, "nothing can be changed with an old result")
answer = { ok = true, backend_mode = "cpu", supported_backends = {"cpu"}, runtime_present = true,
    state = { selected = {"normal_stems"} }, readiness = {}, plan = {}, operations = {} }
f = step(10, 10, 0, 0)
assert(f.job == nil and f.selected == "normal_stems" and f.backend == "cpu", "the new result wins")

-- A check that fails does not leave the old result standing.
answer, deferQueue = nil, {}
sc.open(ctx)
answer = { ok = false, reason = "helper_failed" }
f = step(10, 10, 0, 0)
assert(f.statusKind == "error", "error shown: " .. tostring(f.statusKind))
""", str(INTERNAL)))


VIEW = r"""
OS, PATH_SEP, SETUP_VERSION, OptionalModels = "Windows", "/", "2.4.0.0", {}
local OM = OptionalModels
%(json)s
local runtime = { runtimeState = "%(state)s" }
%(text)s
%(view)s
saveLastView('{"event": "stage"}\n{"event": "result", "ok": true, "backend_mode": "cuda"}\n')
local first = readLastView()
print("same", first and first.backend_mode)
SETUP_VERSION = "2.4.0.1"; print("version", readLastView()); SETUP_VERSION = "2.4.0.0"
local f = io.open("%(state)s/components.json", "wb"); f:write("changed"); f:close()
print("changed", readLastView())
"""


def test_the_last_result_counts_only_for_an_unchanged_installation(tmp_path):
    setup = (INTERNAL / "STEMwerk_Setup_Internal.lua").read_text(encoding="utf-8")
    (tmp_path / "components.json").write_text("{}", encoding="utf-8")
    script = VIEW % {
        "state": tmp_path.as_posix(),
        "json": cut(setup, "function OM.decodeJson(", "-- --- talking to the provisioner"),
        "text": cut(setup, "    local function readComponentText(path, tail)", "    function startModularComponentSetup("),
        "view": cut(setup, "        local lastViewPath =", "        local function summarizeProgress("),
    }
    assert lua(script) == ["same\tcuda", "version\tnil", "changed\tnil"]
