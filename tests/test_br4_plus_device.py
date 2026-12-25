"""Exercise Plus device selection through the production picker and Process path."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")

HARNESS = r"""
local mainPath, preferences, action, target, cpuChoice = arg[1], arg[2], arg[3], arg[4], arg[5]
local backend, adapterName, shownName = arg[6], arg[7], arg[8]
local disk = {device = "cpu", language = "en"}
local saved = io.open(preferences, "r")
if saved then
    for line in saved:lines() do
        local key, value = line:match("^([^\t]+)\t(.*)$")
        disk[key] = value
    end
    saved:close()
end

local ext = {}
for key, value in pairs(disk) do ext[key] = value end

local item, take = {}, {}
local clock = 0
reaper = setmetatable({
    GetOS = function() return "Other" end,
    GetExtState = function(_, key) return ext[key] or "" end,
    SetExtState = function(_, key, value, persist)
        ext[key] = value
        if persist then disk[key] = value end
    end,
    DeleteExtState = function(_, key, persist)
        ext[key] = nil
        if persist then disk[key] = nil end
    end,
    GetSet_LoopTimeRange = function() return 0, 0 end,
    GetSet_LoopTimeRange2 = function() return 0, 0 end,
    CountSelectedMediaItems = function() return 1 end,
    CountSelectedTracks = function() return 0 end,
    CountTracks = function() return 0 end,
    GetSelectedMediaItem = function() return item end,
    GetActiveTake = function() return take end,
    TakeIsMIDI = function() return false end,
    GetMediaItemInfo_Value = function(_, key)
        return ({D_POSITION = 10.0, D_LENGTH = 0.02})[key]
    end,
    GetPlayState = function() return 0 end,
    ValidatePtr = function(ptr, kind) return ptr == item and kind == "MediaItem*" end,
    time_precise = function()
        clock = clock + 0.001
        return clock
    end,
    RecursiveCreateDirectory = function(path)
        local ok = os.execute("mkdir -p '" .. path:gsub("'", "'\\''") .. "'")
        return ok and 1 or 0
    end,
}, {__index = function() return function() end end})
local function noop() end
local drawn = {}
gfx = setmetatable({
    texth = 12,
    measurestr = function(text) return #text * 7 end,
    drawstr = function(text) drawn[#drawn + 1] = text end,
}, {__index = function() return noop end})

local mainFile = assert(io.open(mainPath, "r"))
local main = mainFile:read("*a")
mainFile:close()
local boot, substitutions = main:gsub("%s*main%(%)%s*$", "\n" .. [[
return {
    draw = drawDeviceColumn,
    text = T,
    accept = canStartProcessingFromDialog,
    replaceUi = function(radio, notice, tooltip)
        drawRadio = radio
        drawColumnHeader = function() end
        setTooltip = tooltip
        showMessage = notice
    end,
}
]])
assert(substitutions == 1, "the GUI entry point could not be removed")
local ui = assert(load(boot, "@" .. mainPath))()

local shown, clicked, warnings, attempts, tips, labelsAtY = {}, nil, {}, {}, {}, {}
local function radio(_, y, selected, label)
    labelsAtY[y] = label
    shown[label] = not not selected
    return label == clicked
end
ui.replaceUi(radio, function(_, text) warnings[#warnings + 1] = text end,
    function(_, y, _, _, text)
        local label = labelsAtY[y]
        if label then tips[label] = text end
    end)
WORKFLOW.runSeparationWithProgress = function(_, _, _, run)
    attempts[#attempts + 1] = run
    WORKFLOW.finishPlusRun("failed")
end

local refreshes = 0
DEVICE_RUNTIME.startRuntimeDeviceProbeAsync = function(force)
    assert(force == true)
    refreshes = refreshes + 1
end

SETTINGS.device = "cpu"
SETTINGS.createNewTracks = true
SETTINGS.stemFileDestination = "temp"
SETTINGS.deleteOriginal = false
SETTINGS.deleteOriginalTrack = false
SETTINGS.deleteSelection = false
SETTINGS.muteOriginal = false
SETTINGS.muteOriginalTrack = false
SETTINGS.muteSelection = false

local cpu = {id = "cpu", identity = "cpu", type = "cpu", name = "CPU"}
local gpuName = adapterName ~= "" and adapterName or (backend == "cuda" and "NVIDIA RTX Fixture" or "AMD Radeon RX 9070")
local gpu = {id = "cuda:0", identity = string.rep("f", 64), type = backend, name = gpuName}
local other = {id = "cuda:0", identity = string.rep("a", 64), type = backend, name = "Other adapter"}
local otherWorkflow = target == "vocals_hq" and "vocal_dereverb" or "vocals_hq"
local autoCpu = ui.text("plus_auto_cpu")
local gpuLabel = shownName ~= "" and shownName or (backend == "cuda" and "RTX Fixture" or "RX 9070")
local autoGpu = "Auto (" .. gpuLabel .. ")"
local refresh = ui.text("plus_refresh_devices")

local function publish(rows)
    local out = assert(io.open("probe.txt", "w"))
    out:write("STEMWERK_DEVICE\tcpu\tCPU\tcpu\n")
    for _, mode in ipairs({"vocals_hq", "vocal_dereverb"}) do
        for _, row in ipairs(mode == target and rows or {cpu, gpu}) do
            out:write(table.concat({"STEMWERK_PLUS_DEVICE", mode, row.id, row.type, row.identity, row.name}, "\t"), "\n")
        end
    end
    out:close()
    assert(io.open("probe.done", "w")):close()
    RUNTIME_DEVICE_PROBE = {active = true, outFile = "probe.txt", doneFile = "probe.done"}
    assert(DEVICE_RUNTIME.pollRuntimeDeviceProbe())
end

local function draw(choice)
    shown, clicked, drawn, tips, labelsAtY = {}, choice, {}, {}, {}
    ui.draw(0, 180, 0, 20, 12, 14)
end

local function process(mode)
    DEREVERB_WORKFLOW.selectPlusWorkflow(mode)
    runSeparationWorkflow({project = {}})
end

local function expectDevice(id, identity, count)
    assert(#attempts == count, "unexpected number of accepted processing requests")
    local run = attempts[count]
    assert(run.device == id and run.deviceIdentity == identity,
        "the selected device was lost or resolved to the wrong adapter")
end

if action == "choose" then
    publish({cpu, gpu})
    DEREVERB_WORKFLOW.selectPlusWorkflow(target)
    draw(gpuLabel)
    draw()
    assert(shown[gpuLabel] and shown[autoGpu] == false and shown[cpu.name] == false,
        "the picker did not offer GPU, Auto and CPU with the GPU selected")
    -- Exercise the settings save that happens when the dialog starts a job or closes.
    saveSettings()
    assert(ext.device == "cpu", "Plus rewrote the legacy device preference")
    local file = assert(io.open(preferences, "w"))
    for key, value in pairs(disk) do
        file:write(key, "\t", tostring(value), "\n")
    end
    file:close()
elseif action == "cuda-only" then
    publish({gpu})
    DEREVERB_WORKFLOW.selectPlusWorkflow(target)
    draw()
    assert(shown[autoGpu] == true and shown[cpu.name] == nil and shown[gpuLabel] == false)
    assert(ui.accept())
    process(target)
    expectDevice("auto", gpu.identity, 1)
    draw(gpuLabel)
    assert(ui.accept())
    process(target)
    expectDevice(gpu.id, gpu.identity, 2)
elseif action == "first-use" then
    publish({cpu, gpu})
    DEREVERB_WORKFLOW.selectPlusWorkflow(target)
    draw()
    assert(shown[autoGpu] and shown[cpu.name] == false and shown[gpuLabel] == false,
        "first use did not offer all qualified devices with the predicted adapter selected through Auto")
    process(target)
    expectDevice("auto", gpu.identity, 1)
elseif action == "unsupported-only" or action == "unsupported-explicit" or action == "beside-rx" then
    local lowmem = backend and backend:find("^directml_unavailable") ~= nil
    local igpu = {id = "directml:1", identity = string.rep("7", 64),
                  type = lowmem and backend or "directml_unavailable",
                  name = lowmem and adapterName or "AMD Radeon 780M Graphics"}
    local short = lowmem and shownName or "780M Graphics"
    local reasonKey = not lowmem and "plus_780m_unavailable"
        or (backend:find("low_memory", 1, true) and "plus_low_memory_unavailable" or "plus_memory_unknown_unavailable")
    local rx = {id = "directml:0", identity = string.rep("9", 64), type = "directml", name = "AMD Radeon RX 9070"}
    publish(action == "beside-rx" and {cpu, rx, igpu} or {cpu, igpu})
    DEREVERB_WORKFLOW.selectPlusWorkflow(target)
    draw()
    local text = table.concat(drawn, " ")
    local flat = text:gsub("%s+", "")  -- the reason wraps over several lines
    assert(flat:find((string.format(ui.text("plus_row_unavailable"), short):gsub("%s+", "")), 1, true),
        "the adapter is not shown as unavailable: " .. text)
    assert(flat:find((ui.text(reasonKey):gsub("%s+", "")), 1, true), "no reason is visible: " .. text)
    for label in pairs(shown) do
        assert(not label:find(lowmem and shownName or "780M", 1, true), "the unavailable adapter is clickable: " .. label)
    end
    if action == "beside-rx" then
        assert(shown["Auto (RX 9070)"], "Auto did not pick the discrete card")
        process(target)
        expectDevice("auto", rx.identity, 1)
    elseif action == "unsupported-only" then
        assert(shown[autoCpu] and tips[autoCpu] == ui.text("plus_auto_cpu_unsupported_desc"),
            "Auto does not say that it uses the CPU and why")
        process(target)
        expectDevice("auto", "cpu", 1)
        draw(autoCpu)
        assert(ext["plus_device_" .. target]:match("^auto\t"), "the choice is not stored as Auto")
        process(target)
        expectDevice("auto", "cpu", 2)
    else
        assert(not shown[autoCpu] and not shown[cpu.name], "a substitute device is marked selected")
        assert(not ui.accept(), "Process accepted the unavailable adapter")
        process(target)
        assert(#attempts == 0, "the explicit request was silently moved")
        assert(warnings[1]:find(ui.text(reasonKey), 1, true), "the refusal gives no reason: " .. warnings[1])
        assert(ext["plus_device_" .. target]:match("^directml:1\t"), "the stored choice was rewritten")
    end
elseif action == "unavailable" then
    publish({cpu})
    DEREVERB_WORKFLOW.selectPlusWorkflow(target)
    draw()
    assert(table.concat(drawn, " "):find(ui.text("plus_device_unavailable_short"), 1, true),
        "missing adapter did not render an unavailable state")
    assert(not ui.accept(), "the dialog accepted Process with a disappeared GPU")
    process(target)
    assert(#attempts == 0, "the disappeared GPU was silently replaced")
    assert(#warnings == 1 and warnings[1] ~= "", "Process did not report the unavailable selection")
    assert(not shown[autoCpu] and not shown[cpu.name], "the picker marked a substitute device selected")
    local previousRefreshes = refreshes
    draw(refresh)
    assert(refreshes == previousRefreshes + 1, "refresh did not start a device probe")
    process(target)
    assert(#attempts == 0, "refresh replaced the missing explicit selection")
    draw(cpuChoice == "auto" and autoCpu or cpu.name)
    assert(ui.accept(), "the dialog rejected the explicitly chosen visible device")
    process(target)
    expectDevice(cpuChoice, "cpu", 1)
elseif action == "long-name" then
    publish({cpu, gpu})
    DEREVERB_WORKFLOW.selectPlusWorkflow(target)
    draw(shownName)
    draw()
    assert(shown[shownName] and shown[gpu.name] == nil and shown[autoGpu] == false,
        "the long adapter name was not shortened to a readable, selected model label")
    assert(tips[shownName]:find(gpu.name, 1, true) and tips[autoGpu]:find(gpu.name, 1, true),
        "Auto and explicit GPU tooltips must retain the full adapter name: " .. tostring(tips[autoGpu]) .. " / " .. tostring(tips[shownName]))
    assert(ui.accept(), "the dialog rejected the selected GPU")
    process(target)
    expectDevice(gpu.id, gpu.identity, 1)
    assert(attempts[1].deviceName == gpu.name, "the run lost the full adapter name")
elseif action == "reappeared" then
    gpu.id = "cuda:3"
    publish({cpu, other, gpu})
    DEREVERB_WORKFLOW.selectPlusWorkflow(otherWorkflow)
    draw()
    assert(shown[autoGpu] and not shown[cpu.name], "the GPU preference leaked into the other Plus workflow")
    DEREVERB_WORKFLOW.selectPlusWorkflow(target)
    draw()
    process(target)
    expectDevice(gpu.id, gpu.identity, 1)
    assert(shown[gpuLabel] and not shown[other.name] and not shown["Auto (Other adapter)"],
        "the picker did not restore the matching physical adapter")
end
assert(ext.device == "cpu" and disk.device == "cpu", "Plus changed the legacy device preference")
"""


def run_picker(tmp_path, action, workflow, cpu_choice="", *, backend="rocm", name="", shown=""):
    state_dir = tmp_path / "data/STEMwerk/state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / "data/STEMwerk/.venv/bin").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data/STEMwerk/.venv/bin/python").write_text("#!/bin/sh\n")
    (state_dir / "components.json").write_text(
        '{"schema": 1, "selected": ["normal_stems", "vocals_hq", "vocal_dereverb"], "ambiguous": []}'
    )
    model_dir = tmp_path / "data/STEMwerk/models"
    model_dir.mkdir(parents=True, exist_ok=True)
    for fname, size, hdr in (
        ("955717e8-8726e21a.th", 84141911, b"PK\x03\x04"),
        ("htdemucs.yaml", 21, b"models: ['htdemucs']\n"),
        ("model_bs_roformer_ep_317_sdr_12.9755.ckpt", 639331213, b"PK\x03\x04"),
        ("model_bs_roformer_ep_317_sdr_12.9755.yaml", 2273, b"audio:\n"),
        ("Reverb_HQ_By_FoxJoy.onnx", 66780123, b"\x08\x07\x12\x07pyto"),
    ):
        with (model_dir / fname).open("wb") as mf:
            mf.write(hdr)
            mf.truncate(size)
    result = subprocess.run(
        [
            LUA,
            "-",
            str(ROOT / "scripts/reaper/STEMwerk.lua"),
            str(tmp_path / "extstate.tsv"),
            action,
            workflow,
            cpu_choice,
            backend,
            name,
            shown,
        ],
        cwd=tmp_path,
        env={
            **os.environ,
            "TMPDIR": str(tmp_path),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "XDG_DATA_HOME": str(tmp_path / "data"),
        },
        input=HARNESS,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr


pytestmark = pytest.mark.skipif(not LUA, reason="Lua 5.3+ is required for the REAPER entry point")


@pytest.mark.parametrize("workflow", ["vocals_hq", "vocal_dereverb"])
def test_first_use_selects_auto_gpu_when_qualified(tmp_path, workflow):
    run_picker(tmp_path, "first-use", workflow)


@pytest.mark.parametrize("explicit_choice", ["auto", "cpu"])
@pytest.mark.parametrize("workflow", ["vocals_hq", "vocal_dereverb"])
@pytest.mark.parametrize("backend", ["rocm", "cuda"])
def test_reopened_picker_refuses_a_missing_adapter_until_explicit_selection(tmp_path, workflow, explicit_choice, backend):
    run_picker(tmp_path, "choose", workflow, backend=backend)
    run_picker(tmp_path, "unavailable", workflow, explicit_choice, backend=backend)


@pytest.mark.parametrize("workflow", ["vocals_hq", "vocal_dereverb"])
@pytest.mark.parametrize("backend", ["rocm", "cuda"])
def test_reopened_picker_remaps_a_returning_adapter_by_identity(tmp_path, workflow, backend):
    run_picker(tmp_path, "choose", workflow, backend=backend)
    run_picker(tmp_path, "reappeared", workflow, backend=backend)


@pytest.mark.parametrize("workflow", ["vocals_hq", "vocal_dereverb"])
def test_cuda_only_roster_offers_auto_and_explicit_gpu(tmp_path, workflow):
    run_picker(tmp_path, "cuda-only", workflow, backend="cuda")


@pytest.mark.parametrize("workflow", ["vocals_hq", "vocal_dereverb"])
@pytest.mark.parametrize("backend,name,shown", [
    ("cuda", "NVIDIA GeForce RTX 3060 Laptop GPU", "RTX 3060"),
    ("rocm", "AMD Radeon RX 9070 XT Graphics Adapter", "RX 9070 XT"),
])
def test_long_adapter_names_keep_the_model_readable(tmp_path, workflow, backend, name, shown):
    run_picker(tmp_path, "long-name", workflow, backend=backend, name=name, shown=shown)


@pytest.mark.parametrize("workflow", ["vocals_hq", "vocal_dereverb"])
@pytest.mark.parametrize("action", ["unsupported-only", "beside-rx", "unsupported-explicit"])
def test_unsupported_adapter_is_shown_with_its_reason(tmp_path, workflow, action):
    if action == "unsupported-explicit":
        (tmp_path / "extstate.tsv").write_text(
            f"device\tcpu\nplus_device_{workflow}\tdirectml:1\t{'7' * 64}\tAMD Radeon 780M Graphics\n")
    run_picker(tmp_path, action, workflow)


@pytest.mark.parametrize("workflow", ["vocals_hq", "vocal_dereverb"])
@pytest.mark.parametrize("kind", ["directml_unavailable_low_memory", "directml_unavailable_memory_unknown"])
@pytest.mark.parametrize("action", ["unsupported-only", "unsupported-explicit"])
def test_radeon_without_enough_memory_is_shown_with_its_reason(tmp_path, workflow, kind, action):
    if action == "unsupported-explicit":
        (tmp_path / "extstate.tsv").write_text(
            f"device\tcpu\nplus_device_{workflow}\tdirectml:1\t{'7' * 64}\tAMD Radeon RX 7600\n")
    run_picker(tmp_path, action, workflow, backend=kind, name="AMD Radeon RX 7600", shown="RX 7600")
