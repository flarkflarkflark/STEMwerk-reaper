import re
import shutil
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
MAIN_LUA = REPO_ROOT / "scripts" / "reaper" / "STEMwerk.lua"
DEVICES_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_Devices.lua"
PROGRESS_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_Progress_Render.lua"
UI_DRAW_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_UI_Draw.lua"

LUA = shutil.which("lua5.4") or shutil.which("lua")
LUAC = shutil.which("luac")


def _run_lua(script: str) -> str:
    if not LUA:
        pytest.skip("lua5.4 / lua not available")
    completed = subprocess.run(
        [LUA, "-"], input=script, text=True, capture_output=True, timeout=20
    )
    assert completed.returncode == 0, (
        f"lua failed (rc={completed.returncode})\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    return completed.stdout.strip()


def _extract_lua_function(source: str, signature: str) -> str:
    start = source.index(signature)
    lines = source[start:].splitlines(keepends=True)
    depth = 0
    out = []
    for line in lines:
        out.append(line)
        stripped = re.sub(r"--.*$", "", line)
        depth += len(re.findall(r"\b(function|if|for|while|repeat)\b", stripped))
        depth -= len(re.findall(r"\b(end|until)\b", stripped))
        if depth == 0:
            break
    return "".join(out)


def _extract_lua_span(source: str, start_sig: str, end_sig: str) -> str:
    start = source.index(start_sig)
    end = source.index(end_sig, start)
    return source[start:end]


def _result_window_preamble(main_src: str) -> str:
    return "\n".join(
        [
            "reaper = { ValidatePtr = function() return false end, genGuid = function() return '{0000}' end }",
            "SETTINGS = { tooltips = true, darkMode = true, themePreset = 'classic', visualFX = false }",
            "THEME = { inputBg = {0.1,0.1,0.1}, border = {0.3,0.3,0.3}, text = {1,1,1} }",
            "local drawnLines = {}",
            "gfx = {",
            "    x = 0, y = 0, texth = 14, mouse_wheel = 0, mouse_x = 0, mouse_y = 0, mouse_cap = 0,",
            "    setfont = function() end,",
            "    set = function() end,",
            "    rect = function() end,",
            "    measurestr = function(s) return #tostring(s or '') * 7 end,",
            "    drawstr = function(s) drawnLines[#drawnLines + 1] = { x = gfx.x, y = gfx.y, text = tostring(s or ''), w = #tostring(s or '') * 7 } end,",
            "}",
            "function T(key) return nil end",
            "function trPlural(count, oneKey, manyKey, oneFallback, manyFallback) return count == 1 and oneFallback or manyFallback end",
            "function getThemeRadius(_, r) return r end",
            "function getThemeBorderWeight(_, w) return w end",
            "function drawThemeSurfaceBox() end",
            "function isDrumKitWorkflowActive() return false end",
            "function isDrumKitResultCopy() return false end",
            "function getRuntimeModeLabel() return 'Fast', '', '' end",
            "SW_LOG = { logExecResult = function() end }",
            "SOURCE_FIDELITY_NOTES = nil",
            "HELPERS = { takeStorageNoteLines = function() return {} end, isStorageNotice = function() return false end,"
            " noteLine = function(key) return T(key) end, translateNoteLines = function() end }",
            f"DEVICE_RUNTIME = dofile({str(DEVICES_LUA)!r})",
            f"UI_DRAW = dofile({str(UI_DRAW_LUA)!r})",
            "function _wrapTextToWidth(text, maxWidth, breakLongWords) return UI_DRAW._wrapTextToWidth(text, maxWidth, breakLongWords) end",
            _extract_lua_function(main_src, "function trSafeValue(key, fallback)"),
            _extract_lua_function(main_src, "function formatUserFacingProcessingDeviceLabel("),
            _extract_lua_function(main_src, "function renderResultMessageBox(ctx)"),
            _extract_lua_function(main_src, "function attachResultRuntimeMetadata(data)"),
            _extract_lua_span(main_src, "function sanitizeUserFacingMethodLabel(", "function resolveSingleTrackMethodLabel("),
            _extract_lua_function(main_src, "function resolveSingleTrackMethodLabel(data)"),
            _extract_lua_function(main_src, "function resultMethodReportingText(data)"),
            _extract_lua_function(main_src, "function formatFailedJobIndices(raw)"),
            _extract_lua_function(main_src, "function failedJobsLine(rawIndices)"),
            _extract_lua_function(main_src, "function buildResultMessageLines()"),
            _extract_lua_function(main_src, "function sourceFidelityNoteLines()"),
        ]
    )


def test_mixed_backend_and_incomplete_metadata_never_crash_or_fabricate_hardware():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    preamble = _result_window_preamble(main_src)
    script = f"""
{preamble}
local R = "AMD Radeon RX 9070"
local C = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"
local C_COMPACT = "AMD Ryzen 7 7840HS"

local function runComplete(data, hoverTarget, tooltipsEnabled, themePreset)
    SETTINGS.tooltips = tooltipsEnabled
    SETTINGS.themePreset = themePreset or "classic"
    SETTINGS.darkMode = (SETTINGS.themePreset ~= "reaper_native")
    progressState = nil
    resultWindowState = {{
        selectedStems = {{}},
        message = "fallback",
        messageData = data,
        messageScroll = 0,
    }}
    drawnLines = {{}}
    local ctx = {{ w = 840, h = 600, PS = function(v) return v end, mx = 0, my = 0 }}
    renderResultMessageBox(ctx)
    local joined = {{}}
    local targetRect = nil
    local otherRect = nil
    for _, item in ipairs(drawnLines) do
        joined[#joined + 1] = item.text
        if hoverTarget and item.text:find(hoverTarget, 1, true) then
            targetRect = item
        elseif not otherRect and item.text ~= "" then
            otherRect = item
        end
    end
    local tipOnTarget = nil
    if targetRect then
        local hoverCtx = {{ w = 840, h = 600, PS = function(v) return v end, mx = targetRect.x + 10, my = targetRect.y + 4 }}
        renderResultMessageBox(hoverCtx)
        tipOnTarget = hoverCtx.tooltipText
    end
    local tipOnOther = nil
    if otherRect then
        local adjCtx = {{ w = 840, h = 600, PS = function(v) return v end, mx = otherRect.x + 10, my = otherRect.y + 4 }}
        renderResultMessageBox(adjCtx)
        tipOnOther = adjCtx.tooltipText
    end
    return table.concat(joined, "\\n"), tipOnTarget, tipOnOther
end

local function base(extra)
    local d = {{ totalTimeSec = 87, workflowLabel = "Fast", workflowModel = "htdemucs",
        drumKitCopy = false, kind = "single", stemsCreated = 4, sourceCount = 1, sourceKind = "items" }}
    for k, v in pairs(extra or {{}}) do d[k] = v end
    return d
end

-- 1. CPU-only (named and unnamed)
for _, preset in ipairs({{ "classic", "reaper_native" }}) do
    local txt, tip, adj = runComplete(base({{ runtimeSelected = "cpu", backendRuntime = "cpu", cpuDeviceName = C }}), "Device:", true, preset)
    assert(txt:find("Method: CPU", 1, true), txt)
    assert(txt:find("Device: " .. C_COMPACT, 1, true), txt)
    assert(tip == C, "expected full CPU tip, got " .. tostring(tip))
    assert(adj == nil, "unexpected adjacent tip " .. tostring(adj))

    local txtOff, tipOff = runComplete(base({{ runtimeSelected = "cpu", backendRuntime = "cpu", cpuDeviceName = C }}), "Device:", false, preset)
    assert(txtOff:find("Device: " .. C_COMPACT, 1, true), txtOff)
    assert(tipOff == nil, "tooltips=false must suppress Complete hover")

    local txtEmpty, tipEmpty = runComplete(base({{ runtimeSelected = "cpu", backendRuntime = "cpu", cpuDeviceName = "" }}), "Device:", true, preset)
    assert(txtEmpty:find("Method: CPU", 1, true) and txtEmpty:find("Device: Generic CPU", 1, true), txtEmpty)
    assert(tipEmpty == nil, "missing CPU hardware must not emit tooltip, got " .. tostring(tipEmpty))
end

-- 2. GPU-only (named, missing, empty, generic)
do
    local txt, tip = runComplete(base({{ runtimeSelected = "rocm", backendRuntime = "rocm", deviceName = R }}), "Device:", true, "classic")
    assert(txt:find("Method: GPU", 1, true) and txt:find("Backend: AMD ROCm | Device: " .. R, 1, true), txt)
    assert(tip == R, tostring(tip))

    local badDevs = {{ false, "", "   ", "auto", "cpu", "gpu", "cuda:0", "directml:1" }}
    for i = 1, #badDevs do
        local badDev = badDevs[i] == false and nil or badDevs[i]
        local t, tp = runComplete(base({{ runtimeSelected = "rocm", backendRuntime = "rocm", deviceName = badDev }}), "Backend:", true, "reaper_native")
        assert(t:find("Method: GPU", 1, true) and t:find("Backend: AMD ROCm", 1, true), t)
        assert(not t:find("Device:", 1, true), "must not fabricate GPU device name: " .. t)
        assert(tp == nil, "must not invent GPU tooltip: " .. tostring(tp))
    end
end

-- 3. Two-stage GPU/CPU (reproduces R-1 reviewer fixture + variants)
do
    -- Both named
    local txtBoth, tipBoth = runComplete(base({{
        stage1Runtime = "rocm", stage2Runtime = "cpu",
        stage1DeviceName = R, deviceName = R, cpuDeviceName = C
    }}), "Device:", true, "classic")
    assert(txtBoth:find("Method: Mixed (GPU + CPU)", 1, true), txtBoth)
    assert(txtBoth:find("Backend: AMD ROCm + CPU | Device: " .. R .. " + " .. C_COMPACT, 1, true), txtBoth)
    assert(tipBoth == R .. " + " .. C, tostring(tipBoth))

    -- Exact R-1 failing fixture: GPU stage1DeviceName="" & deviceName="", CPU named
    local gpuAbsent = {{ false, "", "   ", "auto", "cuda:0" }}
    for i = 1, #gpuAbsent do
        local gpuName = gpuAbsent[i] == false and nil or gpuAbsent[i]
        local t, tp = runComplete(base({{
            stage1Runtime = "rocm", stage2Runtime = "cpu",
            stage1DeviceName = gpuName, deviceName = gpuName, cpuDeviceName = C
        }}), "Device:", true, "classic")
        assert(t:find("Method: Mixed (GPU + CPU)", 1, true), t)
        assert(t:find("Backend: AMD ROCm + CPU | Device: " .. C_COMPACT, 1, true), t)
        assert(not t:find(" + " .. C_COMPACT, 1, true), "must not emit leading + : " .. t)
        assert(tp == C, "must preserve CPU tooltip when GPU name absent, got " .. tostring(tp))
    end

    -- GPU named, CPU missing/empty
    local tNoCpu, tpNoCpu = runComplete(base({{
        stage1Runtime = "rocm", stage2Runtime = "cpu",
        stage1DeviceName = R, deviceName = R, cpuDeviceName = ""
    }}), "Device:", true, "reaper_native")
    assert(tNoCpu:find("Method: Mixed (GPU + CPU)", 1, true), tNoCpu)
    assert(tNoCpu:find("Backend: AMD ROCm + CPU | Device: " .. R .. " + CPU", 1, true), tNoCpu)
    assert(tpNoCpu == R, "must preserve GPU tooltip without inventing CPU model: " .. tostring(tpNoCpu))

    -- Both unnamed
    local tNone, tpNone = runComplete(base({{
        stage1Runtime = "rocm", stage2Runtime = "cpu",
        stage1DeviceName = "", deviceName = "", cpuDeviceName = ""
    }}), "Device:", true, "classic")
    assert(tNone:find("Backend: AMD ROCm + CPU | Device: CPU", 1, true), tNone)
    assert(tpNone == nil, "must not emit tooltip when both unnamed: " .. tostring(tpNone))
end

-- 4. Two-stage CPU/GPU
do
    local gpuAbsent = {{ false, "", "auto", "cuda:0" }}
    for i = 1, #gpuAbsent do
        local gpuName = gpuAbsent[i] == false and nil or gpuAbsent[i]
        local t, tp = runComplete(base({{
            stage1Runtime = "cpu", stage2Runtime = "rocm",
            stage2DeviceName = gpuName, deviceName = gpuName, cpuDeviceName = C
        }}), "Device:", true, "reaper_native")
        assert(t:find("Method: Mixed (GPU + CPU)", 1, true), t)
        assert(t:find("Backend: CPU + AMD ROCm | Device: " .. C_COMPACT, 1, true), t)
        assert(tp == C, tostring(tp))
    end

    local tFull, tpFull = runComplete(base({{
        stage1Runtime = "cpu", stage2Runtime = "rocm",
        stage2DeviceName = R, deviceName = R, cpuDeviceName = C
    }}), "Device:", true, "classic")
    assert(tFull:find("Backend: CPU + AMD ROCm | Device: " .. C_COMPACT .. " + " .. R, 1, true), tFull)
    assert(tpFull == C .. " + " .. R, tostring(tpFull))
end

-- 5. Two-stage GPU/GPU mixed backends
do
    local tS2Missing, tpS2Missing = runComplete(base({{
        stage1Runtime = "rocm", stage2Runtime = "directml",
        stage1DeviceName = R, stage2DeviceName = "", deviceName = ""
    }}), "Device:", true, "classic")
    assert(tS2Missing:find("Method: Mixed (GPU)", 1, true), tS2Missing)
    assert(tS2Missing:find("Backend: AMD ROCm + DirectML | Device: " .. R, 1, true), tS2Missing)
    assert(tpS2Missing == R, tostring(tpS2Missing))

    local tBothEmpty, tpBothEmpty = runComplete(base({{
        stage1Runtime = "rocm", stage2Runtime = "directml",
        stage1DeviceName = "", stage2DeviceName = "", deviceName = ""
    }}), "Backend:", true, "classic")
    assert(tBothEmpty:find("Method: Mixed (GPU)", 1, true), tBothEmpty)
    assert(tBothEmpty:find("Backend: AMD ROCm + DirectML", 1, true), tBothEmpty)
    assert(not tBothEmpty:find("Device:", 1, true), tBothEmpty)
    assert(tpBothEmpty == nil, tostring(tpBothEmpty))
end

-- 6. Incomplete result metadata & partial multi_new_tracks
do
    runComplete(nil, nil, true, "classic")
    runComplete({{}}, nil, true, "reaper_native")
    runComplete(base({{ observedBackends = {{}} }}), nil, true, "classic")
    local tObs, tpObs = runComplete(base({{ kind = "multi_new_tracks", observedBackends = {{ rocm = true, cpu = true }}, deviceName = "" }}), "Backend:", true, "classic")
    assert(tObs:find("Method: Mixed (GPU + CPU)", 1, true) and tObs:find("Backend: AMD ROCm + CPU", 1, true), tObs)
    assert(tpObs == nil, tostring(tpObs))

    -- Partial drumkit multi_new_tracks preserves lineTips for CPU detail
    local tPartial, tpPartial = runComplete({{
        kind = "multi_new_tracks", resultStatus = "partial", drumKitCopy = true,
        successfulJobs = 1, totalJobs = 2, actualOutputs = 5, expectedOutputs = 10,
        runtimeSelected = "cpu", backendRuntime = "cpu", cpuDeviceName = C,
    }}, "Device:", true, "classic")
    assert(tPartial:find("Device: " .. C_COMPACT, 1, true), tPartial)
    assert(tpPartial == C, "partial multi_new_tracks must preserve lineTips: " .. tostring(tpPartial))
end

print("OK")
"""
    assert _run_lua(script) == "OK"


def test_additive_return_value_paths_always_return_safe_non_nil_strings():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    preamble = _result_window_preamble(main_src)
    script = f"""
{preamble}
local pr = dofile({str(PROGRESS_LUA)!r})

-- 1. resolveResultDeviceName always returns 2 strings
local badInputs = {{ false, {{}}, {{ deviceName = "" }}, {{ deviceName = "   " }}, {{ deviceName = "auto" }},
    {{ deviceName = "cpu" }}, {{ deviceName = "gpu" }}, {{ deviceName = "directml" }},
    {{ deviceName = "cuda:0" }}, {{ deviceName = "directml:1" }}, {{ deviceName = "privateuseone:0" }},
    {{ deviceName = "GPU 0" }} }}
for i = 1, #badInputs do
    local inp = badInputs[i] == false and nil or badInputs[i]
    local n = select("#", resolveResultDeviceName(inp))
    local a, b = resolveResultDeviceName(inp)
    assert(n == 2, "expected 2 returns, got " .. tostring(n))
    assert(a == "" and b == "", "expected empty pair, got " .. tostring(a) .. "," .. tostring(b))
end

-- Even if formatter returns empty or nil, resolveResultDeviceName returns "", ""
local origFmt = DEVICE_RUNTIME.formatHardwareDisplayName
DEVICE_RUNTIME.formatHardwareDisplayName = function() return nil end
local fa, fb = resolveResultDeviceName({{ deviceName = "AMD Radeon RX 9070" }})
assert(fa == "" and fb == "", "expected empty pair on nil formatter output")
DEVICE_RUNTIME.formatHardwareDisplayName = origFmt

-- 2. resultMethodReportingText always returns 3 strings
local tripleInputs = {{ false, {{}}, {{ backendRuntime = "cpu" }}, {{ runtimeSelected = "rocm" }},
    {{ observedBackends = {{}} }}, {{ stage1Runtime = "rocm", stage2Runtime = "cpu", cpuDeviceName = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics" }} }}
for i = 1, #tripleInputs do
    local data = tripleInputs[i] == false and nil or tripleInputs[i]
    local n = select("#", resultMethodReportingText(data))
    local s, d, f = resultMethodReportingText(data)
    assert(n == 3, "expected 3 returns, got " .. tostring(n))
    assert(type(s) == "string" and type(d) == "string" and type(f) == "string")
end

-- Defense-in-depth: even if resolveResultDeviceName is stubbed to return a single value,
-- resolveResultReportingTriple must never concatenate nil in mixed-backend mode.
local origResolve = resolveResultDeviceName
resolveResultDeviceName = function(d)
    local dev = tostring((d and d.deviceName) or "")
    if dev == "" then return "" end
    return dev, dev
end
local mDef, bDef, dDef, fDef = resolveResultReportingTriple({{
    stage1Runtime = "rocm", stage2Runtime = "cpu",
    stage1DeviceName = "", deviceName = "",
    cpuDeviceName = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics",
}})
resolveResultDeviceName = origResolve
assert(mDef == "Mixed (GPU + CPU)" and bDef == "AMD ROCm + CPU" and type(dDef) == "string" and type(fDef) == "string")

-- 3. formatProcessingHardwareSummary safely handles empty/nil device resolution even with strict formatHardwareNameFn
local strictFmt = function(v) return tostring(v):gsub("%s+w/.*$", "") end
local s1, t1 = pr.formatProcessingHardwareSummary({{
    runtimeSelected = "rocm",
    resolveDeviceFn = function() return nil, nil end,
    formatHardwareNameFn = strictFmt,
}})
assert(s1 == "rocm", "must not stringify nil into 'nil': " .. tostring(s1))
assert(t1 == "", "expected empty tooltip, got " .. tostring(t1))

local s2, t2 = pr.formatProcessingHardwareSummary({{
    runtimeSelected = "cpu",
    cpuLabel = "CPU",
    sanitizeMethodFn = function(v) return v == "cpu" and "CPU" or v end,
    resolveDeviceFn = function() return "", nil end,
    formatHardwareNameFn = strictFmt,
}})
assert(s2 == "CPU" and t2 == "", tostring(s2) .. "|" .. tostring(t2))

-- 4. sourceFidelityNoteLines does not return undefined global lineTips
lineTips = "BAD_GLOBAL_LEAK"
SOURCE_FIDELITY_NOTES = {{ list = {{ "track_fx" }} }}
local origT = T
T = function(k) return tostring(k) end
local notesCount = select("#", sourceFidelityNoteLines())
SOURCE_FIDELITY_NOTES = {{ list = {{ "track_fx" }} }}
local notes, second = sourceFidelityNoteLines()
T = origT
assert(notesCount == 1 and #notes == 1 and second == nil, "unexpected second return: " .. tostring(second))

print("OK")
"""
    assert _run_lua(script) == "OK"


def test_progress_window_footer_hover_wiring_end_to_end():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    draw_single = _extract_lua_span(main_src, "function drawProgressWindow()", "\n-- Refactor flow helpers")
    draw_multi = _extract_lua_span(main_src, "function drawMultiTrackProgressWindow()", "\nfunction multiTrackProgressLoop(")
    derive_mt = _extract_lua_function(main_src, "function deriveMultiTrackRuntimeFooter(job)")

    script = f"""
local fullCpu = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"
local fullGpu = "AMD Radeon RX 9070"
local drawnTooltips = {{}}
local drawnStrings = {{}}

gfx = {{
    w = 840, h = 600, x = 0, y = 0, texth = 14,
    mouse_x = 0, mouse_y = 0, mouse_cap = 0, mouse_wheel = 0,
    setfont = function() end,
    set = function() end,
    rect = function() end,
    line = function() end,
    circle = function() end,
    update = function() end,
    getchar = function() return 0 end,
    measurestr = function(s) return #tostring(s or "") * 7 end,
    drawstr = function(s)
        local txt = tostring(s or "")
        drawnStrings[#drawnStrings + 1] = {{ x = gfx.x, y = gfx.y, text = txt, w = #txt * 7, h = gfx.texth }}
    end,
}}
reaper = {{
    GetMousePosition = function() return 0, 0 end,
    time_precise = function() return 100 end,
}}
SETTINGS = {{ tooltips = true, darkMode = true, themePreset = "classic", visualFX = false, language = "en" }}
THEME = {{
    inputBg = {{0.1,0.1,0.1}}, border = {{0.3,0.3,0.3}}, text = {{1,1,1}},
    textDim = {{0.7,0.7,0.7}}, textHint = {{0.6,0.6,0.6}}, accent = {{0.9,0.6,0.0}},
    bg = {{0.05,0.05,0.05}}, button = {{0.2,0.2,0.2}}, buttonHover = {{0.3,0.3,0.3}},
}}
GUI = {{ uiClickedThisFrame = false, activeControls = {{}} }}
proceduralArt = {{ time = 0 }}
STEMS = {{ {{ name = "vocals", selected = true, color = {{255, 200, 50}} }} }}
DRUMKIT_STEMS = STEMS
DKS_WORKFLOW = {{ SOURCE_DIRECT = "dks_direct", SOURCE_EXTRACT = "dks_extract", isDrumKitSource = function() return false end }}
DEREVERB_WORKFLOW = {{ plusSpec = function() return nil end }}
HELPERS = {{ getStemNamingContextForItem = function() return "Track 1", "Item 1" end }}
_sep = {{ getOverallProgress = function() return 40 end }}
DEVICE_RUNTIME = dofile({str(DEVICES_LUA)!r})
UI_DRAW = dofile({str(UI_DRAW_LUA)!r})
UI_PROGRESS = dofile({str(PROGRESS_LUA)!r})
UI_CONTROLS = {{ drawUtilityControls = function() end }}

function T(key) return nil end
function trSafeValue(key, fallback) return fallback end
function hardwareDisplayLabel(name) return DEVICE_RUNTIME.formatHardwareDisplayName(name) end
function sanitizeUserFacingMethodLabel(v)
    local m = {{ cpu = "CPU", rocm = "AMD ROCm", cuda = "NVIDIA CUDA", directml = "DirectML", mps = "Apple MPS" }}
    return m[tostring(v or ""):lower()] or tostring(v or "")
end
function resolveResultDeviceName(data)
    local name = tostring((data and data.deviceName) or ""):gsub("^%s+", ""):gsub("%s+$", "")
    if name == "" then return "", "" end
    return hardwareDisplayLabel(name), name
end
function isThemeUtilityMode() return SETTINGS.themePreset == "reaper_native" end
function getFxReadabilityOverlayAlpha() return 0.5 end
function drawProceduralArt() end
function drawThemeShadow() end
function drawLightSurfaceFinish() end
function drawThemeSurfaceBox() end
function getThemeRadius(_, r) return r end
function getThemeBorderWeight(_, w) return w end
function fitTextToBox(text) return tostring(text or "") end
function drawWavingStemwerkLogo() end
function measureStemwerkLogo() return 60 end
function updateControlsOpacity() return 1 end
function refreshProgressRuntimeMetadataFromLogFile() end
function getStemDisplayName(s) return s.name end
function getThemeToggleTooltip() return "theme" end
function isDrumKitWorkflowActive() return false end
function isExtractDrumKitWorkflowActive() return false end
function activeDrumKitWorkflowTitle() return "Kit Split" end
function activeDrumsepCpuFallbackLabel() return "" end
function effectiveRunModel() return "htdemucs" end
function isEffectiveRun6Stem() return false end
function isModelLoadingStage() return false end
function drawModelLoadNoteBox() return false end
function deriveResolvedRuntimeFooter(v) return v or "rocm" end
function buildProgressRouteSummary() return nil, nil end
function uiNow() return 100 end
function saveSettings() end
function updateTheme() end
function setLanguage() end
function generateNewArt() end
function getProcessingWindowTitle() return "Processing" end
function getMultiTrackWindowTitle() return "Multi-Track" end
function getRuntimeModeLabel() return "Fast", "", "" end
function estimateQueueEta() return 0 end
function drawTooltipStyled(text, x, y)
    if SETTINGS.tooltips ~= false then
        drawnTooltips[#drawnTooltips + 1] = tostring(text or "")
    end
end
UI_Window = {{ handleArtAdvance = function() end }}
UI_PACING = {{ terminalReadInterval = 1 }}

{derive_mt}
{draw_single}
{draw_multi}

local function findDrawn(needle)
    for _, item in ipairs(drawnStrings) do
        if item.text:find(needle, 1, true) then return item end
    end
    return nil
end

-- 1. Single-track footer hover (GPU + CPU)
progressState = {{
    startTime = os.time() - 10,
    percent = 40,
    stage = "Demucs segments 3/5",
    rawStage = "Demucs segments 3/5",
    showTerminal = false,
    _runtimeSelected = "rocm",
    _backendRuntime = "rocm",
    _deviceName = fullGpu,
    _cpuDeviceName = fullCpu,
    counter = {{ count = 3, total = 5, key = "Demucs:segments" }},
}}
multiTrackQueue = {{ active = false, jobs = {{}} }}
drawnStrings, drawnTooltips = {{}}, {{}}
gfx.mouse_x, gfx.mouse_y = 1, 1
drawProgressWindow()
local gpuTarget = findDrawn("RX 9070")
assert(gpuTarget, "expected RX 9070 in single-track footer")
drawnStrings, drawnTooltips = {{}}, {{}}
gfx.mouse_x = gpuTarget.x + gpuTarget.w - 10
gfx.mouse_y = gpuTarget.y + 4
drawProgressWindow()
assert(#drawnTooltips == 1 and drawnTooltips[1] == fullGpu, "expected Single-Track GPU tooltip, got " .. tostring(drawnTooltips[1]))

-- 2. Multi-track footer hover (CPU compacted name -> full CPU tooltip)
multiTrackQueue = {{
    active = true,
    globalStartTime = os.time() - 20,
    showTerminal = false,
    jobs = {{
        {{ index = 1, trackName = "Drums", audioDuration = 12, startTime = os.time() - 10, done = false,
           runtimeSelected = "cpu", deviceName = fullCpu, cpuDeviceName = fullCpu,
           stage = "Demucs segments 2/5", percent = 40 }},
    }},
}}
drawnStrings, drawnTooltips = {{}}, {{}}
gfx.mouse_x, gfx.mouse_y = 1, 1
drawMultiTrackProgressWindow()
local cpuTarget = findDrawn("7840HS")
assert(cpuTarget, "expected 7840HS in multi-track footer")
local pos = cpuTarget.text:find("7840HS", 1, true)
drawnStrings, drawnTooltips = {{}}, {{}}
gfx.mouse_x = cpuTarget.x + (pos - 1) * 7 + 10
gfx.mouse_y = cpuTarget.y + 4
drawMultiTrackProgressWindow()
assert(#drawnTooltips == 1 and drawnTooltips[1] == fullCpu, "expected Multi-Track CPU tooltip, got " .. tostring(drawnTooltips[1]))

-- 3. Multi-track footer hover suppressed when tooltips=false
SETTINGS.tooltips = false
drawnStrings, drawnTooltips = {{}}, {{}}
drawMultiTrackProgressWindow()
assert(#drawnTooltips == 0, "expected no tooltip when tooltips=false")

print("OK")
"""
    assert _run_lua(script) == "OK"
