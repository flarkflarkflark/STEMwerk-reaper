-- Headless verification of the run-boundary runtime-metadata reset.
-- Extracts the production resetMultiTrackRuntimeMetadata function verbatim
-- from scripts/reaper/STEMwerk.lua (that file has an unconditional main()
-- and cannot be dofile'd) and proves a queue carrying a previous run's
-- GPU/ROCm stage evidence comes out clean for a following CPU run.

local ROOT = arg and arg[0] and arg[0]:match("^(.*)/tests/support/[^/]+$") or "."
local source = assert(io.open(ROOT .. "/scripts/reaper/STEMwerk.lua", "r")):read("*a")

local body = source:match("function resetMultiTrackRuntimeMetadata%(queue%)(.-)\nend\n")
assert(body, "resetMultiTrackRuntimeMetadata not found in STEMwerk.lua")
local chunk = assert(load("return function(queue)" .. body .. "\nend", "reset_fn"))
local resetMultiTrackRuntimeMetadata = chunk()

-- A finished ROCm Kit Split run left stage and device evidence behind.
local queue = {
    runtimeSelected = "rocm",
    backendRuntime = "rocm",
    effectiveDevice = "cuda:0",
    drumsepHelperDeviceArg = "cuda:0",
    runtimeMetadataConfirmed = true,
    deviceName = "AMD Radeon RX 9070",
    cpuDeviceName = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics",
    stage1Runtime = "rocm",
    stage1DeviceName = "AMD Radeon RX 9070",
    stage2Runtime = "rocm",
    stage2DeviceName = "AMD Radeon RX 9070",
    stage2Status = "ok",
    -- Unrelated queue state must survive the reset.
    jobs = { { index = 1 } },
    sequentialMode = false,
    globalStartTime = 12345,
}
resetMultiTrackRuntimeMetadata(queue)

local CLEARED = {
    "runtimeSelected", "backendRuntime", "effectiveDevice", "drumsepHelperDeviceArg",
    "runtimeMetadataConfirmed", "deviceName", "cpuDeviceName",
    "stage1Runtime", "stage1DeviceName", "stage2Runtime", "stage2DeviceName", "stage2Status",
}
for _, key in ipairs(CLEARED) do
    assert(queue[key] == nil, "field not cleared: " .. key)
end
assert(queue.jobs and queue.jobs[1] and queue.jobs[1].index == 1, "unrelated state damaged")
assert(queue.sequentialMode == false and queue.globalStartTime == 12345, "unrelated state damaged")

-- The queue init site must call the reset for every new run.
assert(source:find("resetMultiTrackRuntimeMetadata(multiTrackQueue)", 1, true),
    "queue init does not call resetMultiTrackRuntimeMetadata")

print("OK: run-boundary runtime metadata reset")

local function loadGlobal(name, nextMarker)
    local first = assert(source:find("function " .. name .. "(", 1, true))
    local last = assert(source:find(nextMarker, first, true))
    assert(load(source:sub(first, last - 1), name))()
end
loadGlobal("executionBackendToken", "-- Keep the live polling")
loadGlobal("updateMultiTrackJobRuntimeMetadata", "-- Internal/dev-only")
local function readLog(text, workflowSource)
    local path = os.tmpname()
    local log = assert(io.open(path, "w"))
    log:write(text)
    log:close()
    local job = { logFile = path, workflowSource = workflowSource }
    updateMultiTrackJobRuntimeMetadata(job, true)
    os.remove(path)
    return job
end
local capability = readLog("STEMWERK_DIAG torch_version=2.9+rocm\ndrumsep_torch_hip=7.1\nnormal_workflow_backend_preview_device=cuda:0\n")
assert(not capability.runtimeMetadataConfirmed)
local selected = readLog("drumsep_runtime_selected=rocm\ndrumsep_helper_device_arg=cuda:0\n")
assert(selected.selectedBackend == "rocm" and not selected.runtimeMetadataConfirmed)
local cpu = readLog("drumsep_torch_hip=7.1\ngpu_device_name=AMD Radeon\ndrumsep_runtime_selected=cpu\ndrumsep_helper_device_arg=cpu\nbackend_runtime=cpu\n")
assert(cpu.runtimeSelected == "cpu" and cpu.deviceName ~= "AMD Radeon")
assert(cpu.stage2Runtime == nil)
local kit = readLog("dks_extract_stage1_runtime=normal\ndks_extract_stage1_effective_runtime=cpu\ndrumsep_runtime_selected=cpu\nbackend_runtime=cpu\n", "dks_extract")
assert(kit.stage1Runtime == "cpu" and kit.stage2Runtime == "cpu")
local gpu = readLog("runtime_selected=rocm\nbackend_runtime=rocm\nselected_device=cuda:0\n")
assert(gpu.runtimeSelected == "rocm")
local result = {}
applyMultiTrackResultRuntime(result, { jobs = { cpu, gpu } })
assert(result.observedBackends.cpu and result.observedBackends.rocm)
assert(result.stage1Runtime == nil and result.stage2Runtime == nil)
applyMultiTrackResultRuntime(result, { jobs = { kit } })
assert(result.observedBackends.cpu and not result.observedBackends.rocm)
assert(result.stage1Runtime == "cpu" and result.stage2Runtime == "cpu")
