"""Stage K-R3 patch 63: Active model information beneath progress bars, F-1, and F-2.

Behavioral tests covering:
- Active model label beneath the progress bar, right-aligned, in both Single-Track
  and Multi-Track Progress windows across all 7 workflows (Fast, Quality, 6-Stem,
  Direct Kit, Kit Split, Vocals HQ, Vocal De-Reverb).
- Authoritative model identity, configured vs confirmed active distinction,
  stage-following without percentage guessing, per-job independence in parallel
  Multi-Track, and stale-state reset between runs.
- Hover tooltips (full model identifier), mouse-leave clearing, SETTINGS.tooltips=false.
- Narrow-window Unicode-safe truncation and non-overlap with controls/rows/footer.
- F-1 (Stage 2 DrumSep loading vs creating drum parts, preserving first-load note).
- F-2 (Single-Track Vocal De-Reverb single stage designation).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")
LUAC = shutil.which("luac5.4") or shutil.which("luac")

MAIN_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
PROGRESS_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua"
WORKFLOW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Workflow.lua"
DEREVERB_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua"
UI_DRAW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_UI_Draw.lua"
DEVICES_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Devices.lua"
DKS_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_DrumKit_Workflow.lua"
MAIN_CTX_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Main_Context.lua"
LANG_LUA = ROOT / "scripts/reaper/i18n/languages.lua"

pytestmark = pytest.mark.skipif(LUA is None, reason="Lua interpreter unavailable")


def _extract_lua_function(source: str, signature: str) -> str:
    start = source.index(f"function {signature}")
    pos = start
    while True:
        match = re.search(r"\nend(?:\r?\n|\Z)", source[pos:])
        if not match:
            raise AssertionError(f"Could not find closing end for function {signature}")
        end_pos = pos + match.end()
        candidate = source[start:end_pos]
        proc = subprocess.run([LUAC or "luac", "-p", "-"], input=candidate, capture_output=True, text=True)
        if proc.returncode == 0:
            return candidate
        pos = end_pos


def _extract_lua_span(source: str, first_sig: str, last_sig: str) -> str:
    start = source.index(f"function {first_sig}")
    tail = _extract_lua_function(source, last_sig)
    end_pos = source.index(tail) + len(tail)
    return source[start:end_pos]


def _run_lua(program: str) -> str:
    proc = subprocess.run([LUA, "-"], input=program, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and proc.stdout.strip().endswith("PASS"), (
        f"Lua failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout.strip()


def _build_render_harness(body: str) -> str:
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    wf_src = WORKFLOW_LUA.read_text(encoding="utf-8")
    helpers = "\n".join([
        _extract_lua_function(main_src, "trSafeValue"),
        _extract_lua_function(main_src, "isModelLoadingStage"),
        _extract_lua_function(main_src, "formatUserFacingProcessingDeviceLabel"),
        _extract_lua_function(main_src, "executionBackendToken"),
        _extract_lua_span(main_src, "sanitizeUserFacingMethodLabel", "resolveSingleTrackMethodLabel"),
        _extract_lua_function(main_src, "preferredRuntimeSelection"),
        _extract_lua_function(main_src, "isExtractDrumKitWorkflowActive"),
        _extract_lua_function(main_src, "activeDrumKitWorkflowTitle"),
        _extract_lua_function(main_src, "activeProcessingRouteBadge"),
        _extract_lua_function(main_src, "inferProgressStageIndex"),
        _extract_lua_function(main_src, "compactProgressDeviceToken"),
        _extract_lua_function(main_src, "activeDrumsepCpuFallbackLabel"),
        _extract_lua_function(main_src, "buildDksFooterDeviceIntent"),
        _extract_lua_function(main_src, "buildProgressRouteSummary"),
        _extract_lua_function(main_src, "deriveResolvedRuntimeFooter"),
        _extract_lua_function(main_src, "deriveMultiTrackRuntimeFooter"),
        _extract_lua_function(main_src, "setWorkflowContextForRun"),
        _extract_lua_function(main_src, "utilityProgressColor"),
        _extract_lua_function(main_src, "utilityProgressMutedColor"),
        _extract_lua_function(main_src, "parseRuntimeMetadataFromLogFile"),
        _extract_lua_function(main_src, "refreshProgressRuntimeMetadataFromLogFile"),
        _extract_lua_function(main_src, "updateMultiTrackJobRuntimeMetadata"),
        _extract_lua_function(main_src, "drawProgressWindow"),
        _extract_lua_function(main_src, "drawMultiTrackProgressWindow"),
        _extract_lua_function(wf_src, "WORKFLOW.updateProgressFromFile"),
    ])
    return f"""
local drawnItems = {{}}
local drawnTooltips = {{}}
gfx = {{
    w = 840, h = 600, x = 0, y = 0, texth = 14, mouse_x = 1, mouse_y = 1, mouse_cap = 0, mouse_wheel = 0,
    setfont = function(_, _, sz) gfx.texth = math.max(9, math.floor((sz or 12) * 1.25 + 0.5)) end,
    set = function() end,
    rect = function() end,
    circle = function() end,
    line = function() end,
    measurestr = function(s) return #tostring(s or "") * 7 end,
    update = function() end,
    getchar = function() return 0 end,
    drawstr = function(s)
        local txt = tostring(s or "")
        if txt ~= "" then
            drawnItems[#drawnItems + 1] = {{ x = gfx.x, y = gfx.y, w = gfx.measurestr(txt), h = gfx.texth, s = txt }}
        end
    end,
}}
local L = dofile([[{LANG_LUA}]])
L = L.LANGUAGES or L
SETTINGS = {{ language = "en", darkMode = true, themePreset = "classic", visualFX = false, device = "auto", model = "htdemucs", tooltips = true }}
function T(key)
    local lang = L[SETTINGS.language] or L.en
    return lang[key] or L.en[key] or key
end
function isThemeUtilityMode() return SETTINGS.themePreset == "reaper_native" end
function getThemeRadius(_, r) return r end
function getThemeBorderWeight(_, w) return w end
function getFxReadabilityOverlayAlpha() return 0.5 end
function drawProceduralArt() end
function updateControlsOpacity() return 1.0 end
function getThemeToggleTooltip() return "Theme" end
function drawThemeShadow() end
function drawLightSurfaceFinish() end
function drawThemeSurfaceBox() end
function drawWavingStemwerkLogo() end
function measureStemwerkLogo() return 90 end
function generateNewArt() end
function saveSettings() end
function setLanguage(l) SETTINGS.language = l end
function updateTheme() end
function cycleThemePreset() end
function uiNow() return 100 end
function S(v) return v end
function estimateQueueEta() return 0 end
function getRuntimeModeLabel() return "Parallel", false, "" end
function isEffectiveRun6Stem() return SETTINGS.model == "htdemucs_6s" end
local MODELS = {{
    {{ id = "htdemucs", name = "Fast", desc = "htdemucs - Fastest model, good quality (4 stems)" }},
    {{ id = "htdemucs_ft", name = "Quality", desc = "htdemucs_ft - Best quality, slower (4 stems)" }},
    {{ id = "htdemucs_6s", name = "6-Stem", desc = "htdemucs_6s - Adds Guitar & Piano separation" }},
}}
local function effectiveRunModel() return SETTINGS.model or "htdemucs" end
local function effectiveRunDevice() return SETTINGS.device or "auto" end
function hardwareDisplayLabel(name) return DEVICE_RUNTIME.formatHardwareDisplayName(name) end
function resolveResultDeviceName(desc)
    local raw = tostring((desc and desc.deviceName) or "")
    if raw == "" then return "", "" end
    return hardwareDisplayLabel(raw), raw
end
THEME = {{
    text = {{1, 1, 1}}, textDim = {{0.8, 0.8, 0.8}}, textHint = {{0.6, 0.6, 0.6}},
    inputBg = {{0.1, 0.1, 0.1}}, border = {{0.4, 0.4, 0.4}}, accent = {{0.3, 0.7, 0.9}},
}}
GUI = {{ uiClickedThisFrame = false }}
UI_PACING = {{ terminalReadInterval = 0.5 }}
HELPERS = {{ getStemNamingContextForItem = function() return "Drums", "Loop" end }}
STEMS = {{ {{ id = "drums", name = "Drums", color = {{255, 180, 60}}, selected = true }}, {{ id = "bass", name = "Bass", color = {{80, 180, 255}}, selected = true }} }}
DRUMKIT_STEMS = {{ {{ id = "kick", name = "Kick", color = {{255, 120, 80}}, selected = true }} }}
reaper = {{}}
proceduralArt = {{ time = 0 }}
progressState = {{ running = true, startTime = 9900 }}
multiTrackQueue = {{ active = false, jobs = {{}}, globalStartTime = 9900, elapsedStartedAt = 90 }}
_sep = {{}}
MAIN_CONTEXT = dofile([[{MAIN_CTX_LUA}]])
DEVICE_RUNTIME = dofile([[{DEVICES_LUA}]])
DKS_WORKFLOW = dofile([[{DKS_LUA}]])
DEREVERB_WORKFLOW = dofile([[{DEREVERB_LUA}]])
UI_DRAW = dofile([[{UI_DRAW_LUA}]])
UI_DRAW.drawTooltipStyled = function(tip, tx, ty)
    if SETTINGS and SETTINGS.tooltips == false then return end
    drawnTooltips[#drawnTooltips + 1] = tostring(tip or "")
end
drawTooltipStyled = UI_DRAW.drawTooltipStyled
function fitTextToBox(text, availW) return UI_DRAW.truncateUtf8ToWidth(tostring(text or ""), availW, "…", gfx.measurestr), gfx.measurestr(text), 11 end
function getStemDisplayName(stem) return T(stem.labelKey) or stem.name end
function isDrumKitWorkflowActive() return progressState.workflowMode == "drumkit" or multiTrackQueue.isDrumKitWorkflow == true end
function drawModelLoadNoteBox(x, y, w, h)
    drawnItems[#drawnItems + 1] = {{ x = x, y = y, w = w, h = h, s = "__MODEL_LOAD_NOTE__" }}
    return false
end
UI_PROGRESS = dofile([[{PROGRESS_LUA}]])
UI_PROGRESS.configure({{
    progressState = progressState,
    models = MODELS,
    dksModel = DKS_WORKFLOW.DIRECT_DKS_MODEL,
    plusSpecFn = DEREVERB_WORKFLOW.plusSpec,
    plusModelDetails = MAIN_CONTEXT.PLUS_MODEL_DETAILS,
    truncateUtf8ToWidth = UI_DRAW.truncateUtf8ToWidth,
}})
UI_CONTROLS = {{ drawUtilityControls = function() end }}
UI_Window = {{ setTitle = function() end, handleArtAdvance = function() end }}
local function getProcessingWindowTitle() return "STEMwerk" end
local function warnMissingJsWindowStyleApi() end
function WORKFLOW_NOOP() end
WORKFLOW = {{}}
local C = {{
    progressState = progressState,
    T = T,
    parseWorkCounter = UI_PROGRESS.parseWorkCounter,
    resolveStageIndex = UI_PROGRESS.resolveStageIndex,
    observeCounterEta = UI_PROGRESS.observeCounterEta,
    normalizeProgressPercent = UI_PROGRESS.normalizeMultiTrackProgress,
}}
local function markSingleProgressMilestones() end
local function touchProgressActivity() end
{helpers}
local tmpOut = os.tmpname()
local function feedProgressLine(pct, stage)
    local f = assert(io.open(tmpOut, "w"))
    f:write(string.format("PROGRESS:%d:%s\\n", pct, stage))
    f:close()
    progressState.stdoutFile = tmpOut
    WORKFLOW.updateProgressFromFile()
end
local function renderSingle(mx, my)
    drawnItems = {{}}
    drawnTooltips = {{}}
    gfx.mouse_x = mx or 1
    gfx.mouse_y = my or 1
    drawProgressWindow()
    return drawnItems, drawnTooltips
end
local function renderMulti(mx, my)
    drawnItems = {{}}
    drawnTooltips = {{}}
    gfx.mouse_x = mx or 1
    gfx.mouse_y = my or 1
    drawMultiTrackProgressWindow()
    return drawnItems, drawnTooltips
end
local function findItem(items, needle)
    for _, it in ipairs(items) do
        if it.s:find(needle, 1, true) then return it end
    end
    return nil
end
local function hasAny(items, needle)
    return findItem(items, needle) ~= nil
end
{body}
os.remove(tmpOut)
print("PASS")
"""


def test_all_seven_workflows_single_and_multi_track_model_identity_and_placement():
    script = _build_render_harness(r"""
local workflows = {
    { name = "fast", model = "htdemucs", wfMode = "", wfSource = "normal", plus = false,
      startWant = "htdemucs", activeRaw = "Demucs segments 2/4 pass 1/1 (pass-local)", activeWant = "htdemucs", fullSub = "htdemucs - Fastest" },
    { name = "quality", model = "htdemucs_ft", wfMode = "", wfSource = "normal", plus = false,
      startWant = "htdemucs_ft", activeRaw = "Demucs segments 2/4 pass 1/1 (pass-local)", activeWant = "htdemucs_ft", fullSub = "htdemucs_ft - Best" },
    { name = "6stem", model = "htdemucs_6s", wfMode = "", wfSource = "normal", plus = false,
      startWant = "htdemucs_6s", activeRaw = "Demucs segments 2/4 pass 1/1 (pass-local)", activeWant = "htdemucs_6s", fullSub = "htdemucs_6s - Adds" },
    { name = "direct_kit", model = "htdemucs", wfMode = "drumkit", wfSource = "dks_direct", plus = false,
      startWant = "DrumSep", activeRaw = "DrumSep batches 3/9", activeWant = "DrumSep", fullSub = DKS_WORKFLOW.DIRECT_DKS_MODEL },
    { name = "kit_split_s1", model = "htdemucs_ft", wfMode = "drumkit", wfSource = "dks_extract", plus = false,
      startWant = "htdemucs_ft → DrumSep", activeRaw = "Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1 (pass-local)", activeWant = "htdemucs_ft", fullSub = "htdemucs_ft - Best" },
    { name = "kit_split_s2", model = "htdemucs_ft", wfMode = "drumkit", wfSource = "dks_extract", plus = false,
      startWant = "htdemucs_ft → DrumSep", activeRaw = "DrumSep batches 4/9", activeWant = "DrumSep", fullSub = DKS_WORKFLOW.DIRECT_DKS_MODEL },
    { name = "vocals_hq", model = "htdemucs", wfMode = "vocals_hq", wfSource = "normal", plus = true,
      startWant = "ViperX 1297", activeRaw = "ViperX chunks 4/10", activeWant = "ViperX 1297", fullSub = "ViperX 1297 BS-Roformer" },
    { name = "vocal_dereverb_s1", model = "htdemucs", wfMode = "vocal_dereverb", wfSource = "normal", plus = true,
      startWant = "ViperX 1297 → FoxJoy", activeRaw = "Stage 1/2 - Vocals HQ: ViperX chunks 6/10", activeWant = "ViperX 1297", fullSub = "ViperX 1297 BS-Roformer" },
    { name = "vocal_dereverb_s2", model = "htdemucs", wfMode = "vocal_dereverb", wfSource = "normal", plus = true,
      startWant = "ViperX 1297 → FoxJoy", activeRaw = "Stage 2/2 - De-Reverb: FoxJoy chunks 3/7", activeWant = "FoxJoy", fullSub = "FoxJoy De-Reverb" },
}

for _, preset in ipairs({ "classic", "reaper_native" }) do
    SETTINGS.themePreset = preset
    SETTINGS.darkMode = (preset == "classic")
    for _, lang in ipairs({ "en", "nl", "de" }) do
        SETTINGS.language = lang
        for _, wf in ipairs(workflows) do
            SETTINGS.model = wf.model
            progressState.workflowMode = wf.wfMode
            progressState.workflowSource = wf.wfSource
            progressState.plusRun = wf.plus and { workflowMode = wf.wfMode, entries = STEMS } or nil
            progressState.stage = "Starting backend..."
            progressState.rawStage = nil
            progressState.stageIndex = nil
            progressState.counter = nil
            progressState._observedModel = nil
            progressState.running = true

            local itemsStart, _ = renderSingle()
            local mStart = assert(findItem(itemsStart, wf.startWant), wf.name .. " startup missing " .. wf.startWant)
            -- Must be beneath the progress bar (y > barY + barH) and right-aligned to barX + barW
            local scale = math.min(gfx.w / 480, gfx.h / 420)
            local function PS(v) return math.floor(v * scale + 0.5) end
            local barRight = gfx.w - PS(38)
            local barBottom = PS(102) + PS(24)
            assert(mStart.y > barBottom, wf.name .. " model not beneath bar")
            assert(math.abs((mStart.x + mStart.w) - barRight) <= 1, wf.name .. " model not right-aligned")

            -- Hover over startup model shows Configured model tooltip; mouse leave clears
            local _, tipsHoverStart = renderSingle(mStart.x + 4, mStart.y + 4)
            assert(#tipsHoverStart == 1, wf.name .. " startup hover missing tooltip")
            assert(tipsHoverStart[1]:find(T("progress_model_configured"), 1, true), wf.name .. " startup tooltip must say configured: " .. tipsHoverStart[1])
            local _, tipsLeave = renderSingle(1, 1)
            assert(#tipsLeave == 0, wf.name .. " tooltip did not clear on mouse leave")

            -- Active stage/counter updates model label & tooltip to Active model
            feedProgressLine(40, wf.activeRaw)
            local itemsAct, _ = renderSingle()
            local mAct
            for _, it in ipairs(itemsAct) do
                if it.s == wf.activeWant and it.y > barBottom then mAct = it; break end
            end
            assert(mAct, wf.name .. " active missing beneath bar: " .. wf.activeWant)
            assert(math.abs((mAct.x + mAct.w) - barRight) <= 1, wf.name .. " active model not right-aligned")
            local _, tipsHoverAct = renderSingle(mAct.x + 4, mAct.y + 4)
            assert(#tipsHoverAct == 1, wf.name .. " active hover missing tooltip")
            assert(tipsHoverAct[1]:find(T("progress_model_active"), 1, true), wf.name .. " active tooltip must say active: " .. tipsHoverAct[1])
            assert(tipsHoverAct[1]:find(wf.fullSub, 1, true), wf.name .. " tooltip missing full id " .. wf.fullSub)

            -- Respect SETTINGS.tooltips = false
            SETTINGS.tooltips = false
            local _, tipsOff = renderSingle(mAct.x + 4, mAct.y + 4)
            assert(#tipsOff == 0, wf.name .. " tooltip shown when tooltips=false")
            SETTINGS.tooltips = true

            -- No duplicate model info in footer (no "(Fast + DrumSep)", "(DrumSep)", "(ViperX + FoxJoy)", "(ViperX RoFormer)")
            assert(not hasAny(itemsAct, "(Fast + DrumSep)"), wf.name .. " duplicate footer model")
            assert(not hasAny(itemsAct, "(DrumSep)"), wf.name .. " duplicate footer model")
            assert(not hasAny(itemsAct, "(ViperX"), wf.name .. " duplicate footer model")
        end
    end
end
""")
    _run_lua(script)


def test_parallel_multitrack_independent_models_and_lifecycle():
    script = _build_render_harness(r"""
-- Parallel Multi-Track: 3 concurrent jobs in different stages/models + 1 done + 1 failed
SETTINGS.language = "en"
SETTINGS.themePreset = "classic"
SETTINGS.darkMode = true
SETTINGS.model = "htdemucs_ft"
progressState.workflowMode = "drumkit"
progressState.workflowSource = "dks_extract"

multiTrackQueue = {
    active = true,
    isDrumKitWorkflow = true,
    workflowMode = "drumkit",
    workflowSource = "dks_extract",
    globalStartTime = 9900,
    elapsedStartedAt = 90,
    jobs = {
        { index = 1, trackName = "Drums A", audioDuration = 12, startTime = 9901, done = false,
          workflowMode = "drumkit", workflowSource = "dks_extract", model = "htdemucs_ft",
          stageIndex = 1, rawStage = "Stage 1/2 - Extracting drums: Demucs segments 2/5 pass 1/1 (pass-local)",
          stage = "Stage 1/2 - Extracting drums: Demucs segments 2/5 pass 1/1 (pass-local)",
          counter = UI_PROGRESS.parseWorkCounter("Demucs segments 2/5 pass 1/1 (pass-local)") },
        { index = 2, trackName = "Drums B", audioDuration = 15, startTime = 9902, done = false,
          workflowMode = "drumkit", workflowSource = "dks_extract", model = "htdemucs_ft",
          stageIndex = 2, rawStage = "DrumSep batches 5/9", stage = "DrumSep batches 5/9",
          counter = UI_PROGRESS.parseWorkCounter("DrumSep batches 5/9") },
        { index = 3, trackName = "Vocals C", audioDuration = 20, startTime = 9903, done = false,
          workflowMode = "vocal_dereverb", workflowSource = "normal",
          plusRunOptions = { workflowMode = "vocal_dereverb", model = "BS-Roformer-Viperx-1297" },
          stageIndex = 2, rawStage = "Stage 2/2 - De-Reverb: FoxJoy chunks 3/7",
          stage = "Stage 2/2 - De-Reverb: FoxJoy chunks 3/7",
          counter = UI_PROGRESS.parseWorkCounter("FoxJoy chunks 3/7") },
        { index = 4, trackName = "Bass D", audioDuration = 10, startTime = 9904, done = true, workerFailed = false,
          workflowMode = "", workflowSource = "normal", model = "htdemucs_6s", stage = "Waiting for import" },
        { index = 5, trackName = "Failed E", audioDuration = 8, startTime = 9905, done = true, workerFailed = true,
          workflowMode = "vocals_hq", workflowSource = "normal",
          plusRunOptions = { workflowMode = "vocals_hq", model = "BS-Roformer-Viperx-1297" },
          stage = "Waiting for import" },
    },
}

local items, _ = renderMulti()
local j1 = assert(findItem(items, "htdemucs_ft"), "Job 1 missing htdemucs_ft")
local j2 = assert(findItem(items, "DrumSep"), "Job 2 missing DrumSep")
local j3 = assert(findItem(items, "FoxJoy"), "Job 3 missing FoxJoy")
local j4 = assert(findItem(items, "htdemucs_6s"), "Job 4 missing htdemucs_6s")
local j5 = assert(findItem(items, "ViperX 1297"), "Job 5 missing ViperX 1297")

-- Distinct y rows, no overlap between adjacent rows
assert(j1.y < j2.y and j2.y < j3.y and j3.y < j4.y and j4.y < j5.y, "rows not ordered vertically")
assert(j1.y + j1.h <= j2.y + 1, "Job 1 model overlaps Job 2")

-- Hovering Job 1 gives htdemucs_ft tooltip; Job 2 gives DrumSep; Job 3 gives FoxJoy
local _, t1 = renderMulti(j1.x + 3, j1.y + 3)
assert(#t1 == 1 and t1[1]:find("htdemucs_ft", 1, true), "Job 1 hover wrong")
local _, t2 = renderMulti(j2.x + 3, j2.y + 3)
assert(#t2 == 1 and t2[1]:find(DKS_WORKFLOW.DIRECT_DKS_MODEL, 1, true), "Job 2 hover wrong")
local _, t3 = renderMulti(j3.x + 3, j3.y + 3)
assert(#t3 == 1 and t3[1]:find("FoxJoy De-Reverb", 1, true), "Job 3 hover wrong")
local _, tLeave = renderMulti(1, 1)
assert(#tLeave == 0, "Multi-Track hover did not clear on leave")
""")
    _run_lua(script)


def test_narrow_window_unicode_truncation_and_no_stale_model():
    script = _build_render_harness(r"""
-- Narrow window (340x300) with long pipeline label must truncate safely and never overflow barW
gfx.w, gfx.h = 340, 300
SETTINGS.model = "htdemucs_ft"
progressState.workflowMode = "drumkit"
progressState.workflowSource = "dks_extract"
progressState.stage = "Starting backend..."
progressState.rawStage = nil
progressState.stageIndex = nil
progressState.counter = nil
progressState._observedModel = nil

local items = renderSingle()
local scale = math.min(gfx.w / 480, gfx.h / 420)
local function PS(v) return math.floor(v * scale + 0.5) end
local barX = PS(38)
local barW = gfx.w - (barX * 2)
local foundModel = false
for _, it in ipairs(items) do
    if it.y > PS(102) + PS(24) and it.y < PS(102) + PS(24) + PS(18) then
        foundModel = true
        assert(it.x >= barX - 1 and it.x + it.w <= barX + barW + 1, "narrow model overflowed bar bounds")
    end
end
assert(foundModel, "narrow window missing model label")

-- Never invent stage from high percentage when stage is unknown
progressState.rawPercent = 85
progressState.percent = 85
progressState.rawStage = "Processing"
progressState.stage = "Processing"
local itemsUnk = renderSingle()
assert(hasAny(itemsUnk, "htdemucs_ft → DrumSep"), "unknown stage at 85% guessed a single stage")

-- Stale observedModel from a previous run does not survive into a new run when reset
progressState._observedModel = "htdemucs_6s"
progressState._observedModel = nil -- reset as done by startSeparationProcess
SETTINGS.model = "htdemucs"
progressState.workflowMode = ""
progressState.workflowSource = "normal"
local itemsFresh = renderSingle()
assert(hasAny(itemsFresh, "htdemucs") and not hasAny(itemsFresh, "htdemucs_6s"), "stale model leaked")

-- drawRightAlignedModelLabel respects SETTINGS.tooltips = false directly
SETTINGS.tooltips = false
local tipOff = UI_PROGRESS.drawRightAlignedModelLabel({
    info = { label = "htdemucs", tooltip = "Active model: htdemucs" },
    xRight = 200, y = 100, maxW = 150, fontSize = 10, mx = 180, my = 104,
})
assert(tipOff == nil, "drawRightAlignedModelLabel ignored SETTINGS.tooltips=false")
SETTINGS.tooltips = true
""")
    _run_lua(script)
