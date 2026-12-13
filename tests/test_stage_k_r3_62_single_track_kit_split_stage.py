"""Stage K-R3 patch 62: Single-Track Kit Split stage presentation and truthful detection.

Behavioral regression tests covering R-3 (no repeated stage labels across the
progress bar, percentage, activity line, and footer), R-4 (never assume Stage 2/2
when stage is unknown), language-independent authoritative stage resolution, and
non-regression of Vocal De-Reverb, Direct Kit, Normal, and Multi-Track paths.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")

MAIN_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
PROGRESS_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua"
WORKFLOW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Workflow.lua"
DEREVERB_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua"
UI_DRAW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_UI_Draw.lua"
DEVICES_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Devices.lua"
DKS_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_DrumKit_Workflow.lua"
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
        proc = subprocess.run(["luac", "-p", "-"], input=candidate, capture_output=True, text=True)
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
        _extract_lua_function(main_src, "drawProgressWindow"),
        _extract_lua_function(wf_src, "WORKFLOW.updateProgressFromFile"),
    ])
    return f"""
local drawnStrings = {{}}
local drawnTooltips = {{}}
gfx = {{
    w = 840, h = 600, x = 0, y = 0, texth = 14, mouse_x = 1, mouse_y = 1, mouse_cap = 0,
    setfont = function() end,
    set = function() end,
    rect = function() end,
    circle = function() end,
    line = function() end,
    measurestr = function(s) return #tostring(s or "") * 7 end,
    drawstr = function(s)
        local txt = tostring(s or "")
        if txt ~= "" then
            drawnStrings[#drawnStrings + 1] = {{ text = txt, x = gfx.x, y = gfx.y, w = #txt * 7 }}
        end
    end,
    update = function() end,
}}
reaper = {{}}
local LANGS = dofile({str(LANG_LUA)!r})
LANGS = LANGS.LANGUAGES or LANGS
SETTINGS = {{ darkMode = true, visualFX = false, themePreset = "classic", tooltips = true, language = "en", model = "htdemucs", device = "auto", workflowMode = "", workflowSource = "" }}
THEME = {{
    text = {{1,1,1}}, textDim = {{0.8,0.8,0.8}}, textHint = {{0.6,0.6,0.6}},
    inputBg = {{0.1,0.1,0.1}}, border = {{0.4,0.4,0.4}}, accent = {{0.9,0.6,0}},
}}
GUI = {{ uiClickedThisFrame = false, activeControls = {{}} }}
proceduralArt = {{ time = 0 }}
progressState = {{}}
multiTrackQueue = {{ active = false, jobs = {{}} }}
STEMS = {{ {{ name = "Vocals", selected = true, color = {{255, 100, 100}} }} }}
DRUMKIT_STEMS = {{ {{ name = "Kick", selected = true, color = {{230, 120, 70}} }}, {{ name = "Snare", selected = true, color = {{240, 190, 80}} }} }}
DKS_WORKFLOW = dofile({str(DKS_LUA)!r})
DEVICE_RUNTIME = dofile({str(DEVICES_LUA)!r})
UI_DRAW = dofile({str(UI_DRAW_LUA)!r})
UI_PROGRESS = dofile({str(PROGRESS_LUA)!r})
DEREVERB_WORKFLOW = dofile({str(DEREVERB_LUA)!r})
UI_CONTROLS = {{ drawUtilityControls = function() end }}
UI_PACING = {{ terminalReadInterval = 10 }}
function T(k) local tbl = LANGS[SETTINGS.language] or LANGS.en; return tbl[k] end
function hardwareDisplayLabel(name) return DEVICE_RUNTIME.formatHardwareDisplayName(name) end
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
function updateControlsOpacity() return 1 end
function refreshProgressRuntimeMetadataFromLogFile() end
function getStemDisplayName(s) return s.name end
function getThemeToggleTooltip() return "theme" end
function isDrumKitWorkflowActive() return tostring(SETTINGS.workflowMode or progressState.workflowMode or "") == "drumkit" end
function effectiveRunModel() return SETTINGS.model or "htdemucs" end
function isEffectiveRun6Stem() return false end
function drawModelLoadNoteBox() drawnStrings[#drawnStrings + 1] = {{ text = "__MODEL_LOAD_NOTE__", x = 0, y = 0, w = 10 }}; return false end
function uiNow() return 100 end
function saveSettings() end
function updateTheme() end
function setLanguage(l) SETTINGS.language = l end
function generateNewArt() end
function getProcessingWindowTitle() return "Processing" end
function drawTooltipStyled(text) if SETTINGS.tooltips ~= false then drawnTooltips[#drawnTooltips + 1] = tostring(text or "") end end
HELPERS = {{ getStemNamingContextForItem = function() return "Track 1", "Item 1" end }}
WORKFLOW = {{}}
local C = {{
    progressState = progressState,
    T = T,
    parseWorkCounter = UI_PROGRESS.parseWorkCounter,
    observeCounterEta = UI_PROGRESS.observeCounterEta,
    normalizeProgressPercent = UI_PROGRESS.normalizeMultiTrackProgress,
    resolveStageIndex = UI_PROGRESS.resolveStageIndex,
}}
function markSingleProgressMilestones() end
function touchProgressActivity() end

{helpers}

UI_PROGRESS.configure({{ progressState = progressState, getProcessingWindowTitle = getProcessingWindowTitle }})

local tmpOut = os.tmpname()
local function feedProgressLine(pct, stageText)
    local fh = assert(io.open(tmpOut, "w"))
    if pct ~= nil and stageText ~= nil then
        fh:write("PROGRESS:" .. tostring(pct) .. ":" .. tostring(stageText) .. "\\n")
    end
    fh:close()
    progressState.stdoutFile = tmpOut
    WORKFLOW.updateProgressFromFile()
end

local function resetSingleState(mode, source, plus)
    SETTINGS.workflowMode = mode or ""
    SETTINGS.workflowSource = source or ""
    setWorkflowContextForRun({{ workflowMode = mode or "", workflowSource = source or "" }})
    if plus then
        progressState.plusRun = {{ workflowMode = mode, workflowSource = source or "normal" }}
    end
    progressState.running = true
    progressState.windowOpen = true
    progressState.showTerminal = false
    progressState.startTime = os.time() - 32
    progressState.percent = 0
    progressState.rawPercent = nil
    progressState.rawStage = nil
    progressState.stageIndex = nil
    progressState.counter = nil
    progressState.counterEta = nil
    progressState.stage = T("progress_starting_backend") or "Starting backend..."
    progressState._runtimeSelected = "rocm"
    progressState._backendRuntime = "rocm"
    progressState._deviceName = "AMD Radeon RX 9070"
    progressState._cpuDeviceName = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"
    progressState._stage1Runtime = "rocm"
    progressState._stage2Runtime = "cpu"
    progressState._stage1DeviceName = "AMD Radeon RX 9070"
end

local function renderSingle(w, h)
    gfx.w = w or 540
    gfx.h = h or 420
    drawnStrings, drawnTooltips = {{}}, {{}}
    drawProgressWindow()
    local lines = {{}}
    local deduped = {{}}
    for _, item in ipairs(drawnStrings) do
        local isShadow = false
        for _, prev in ipairs(deduped) do
            if prev.text == item.text
                and math.abs(prev.x - item.x) <= 2
                and math.abs(prev.y - item.y) <= 2
            then
                isShadow = true
                break
            end
        end
        if not isShadow then
            deduped[#deduped + 1] = item
            lines[#lines + 1] = item.text
        end
    end
    return lines, deduped
end

local function countStageDesignations(lines)
    local hits = {{}}
    for _, s in ipairs(lines) do
        if s:find("Stage %d") or s:find("Fase %d") or s:find("Stufe %d")
            or s:find("Stap %d") or s:find("Schritt %d")
        then
            hits[#hits + 1] = s
        end
    end
    return #hits, hits
end

local function hasAnyText(lines, needle)
    for _, s in ipairs(lines) do
        if s:find(needle, 1, true) then return true end
    end
    return false
end

{body}

os.remove(tmpOut)
print("PASS")
"""


def test_single_track_kit_split_shows_stage_once_and_never_guesses_stage2_across_languages():
    script = _build_render_harness(r"""
local terms = { en = "Stage", nl = "Fase", de = "Stufe" }
local isolating = { en = "Isolating drums…", nl = "Drums isoleren…", de = "Drums werden isoliert…" }
local creating = { en = "Creating drum parts…", nl = "Drumpartijen maken…", de = "Drum-Parts werden erstellt…" }
local loadingDrum = { en = "Loading drum model...", nl = "Drummodel laden...", de = "Drum-Modell wird geladen..." }
local startingBackend = { en = "Starting backend...", nl = "Backend starten...", de = "Backend wird gestartet..." }
local stageEta = { en = "Stage ETA", nl = "Fase-ETA", de = "Stufen-ETA" }

for _, lang in ipairs({ "en", "nl", "de" }) do
    for _, preset in ipairs({ "classic", "reaper_native" }) do
        SETTINGS.language = lang
        SETTINGS.themePreset = preset
        SETTINGS.darkMode = (preset == "classic")
        local term = terms[lang]

        -- 1. Startup with unknown stage (before first authoritative worker PROGRESS line)
        resetSingleState("drumkit", "dks_extract")
        local lStart = renderSingle()
        local nStart, hitsStart = countStageDesignations(lStart)
        assert(nStart == 0, lang .. " startup invented stage: " .. table.concat(hitsStart, " | "))
        assert(not hasAnyText(lStart, isolating[lang]), lang .. " startup claimed isolating drums prematurely")
        assert(hasAnyText(lStart, startingBackend[lang]), lang .. " startup missing neutral status: " .. table.concat(lStart, " | "))
        assert(hasAnyText(lStart, "Kit Split · Auto"), lang .. " startup footer missing Kit Split · Auto")

        -- 2. Worker preflight before Stage 1 ("Checking Drum Kit backend...")
        feedProgressLine(0, "Checking Drum Kit backend...")
        local lCheck = renderSingle()
        local nCheck, hitsCheck = countStageDesignations(lCheck)
        assert(nCheck == 0, lang .. " checking backend invented stage: " .. table.concat(hitsCheck, " | "))
        assert(hasAnyText(lCheck, startingBackend[lang]), lang .. " checking backend missing neutral status")

        -- 3. Confirmed Stage 1/2 with counter -> stage shown ONCE across bar, percentage, activity, footer
        feedProgressLine(30, "Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1 (pass-local)")
        local lS1 = renderSingle()
        local nS1, hitsS1 = countStageDesignations(lS1)
        assert(nS1 == 1, lang .. " Stage 1 counter expected 1 stage designation, got " .. nS1 .. ": " .. table.concat(hitsS1, " | "))
        assert(hitsS1[1] == term .. " 1/2: " .. isolating[lang], "unexpected S1 label: " .. tostring(hitsS1[1]))
        assert(hasAnyText(lS1, "60%"), lang .. " missing 60% percentage")
        assert(not hasAnyText(lS1, term .. " 1: 60%"), lang .. " repeated stage in percentage")
        assert(hasAnyText(lS1, "3/5") and hasAnyText(lS1, stageEta[lang]), lang .. " counter/ETA missing")
        assert(hasAnyText(lS1, "Kit Split · Auto") and not hasAnyText(lS1, "Kit Split · " .. term), lang .. " stage repeated in footer")

        -- 4. Confirmed Stage 1/2 without counter (model loading and plain separation)
        feedProgressLine(0, "Stage 1/2 - Extracting drums: Loading model...")
        local lS1Load = renderSingle()
        local nS1Load, hitsS1Load = countStageDesignations(lS1Load)
        assert(nS1Load == 1, lang .. " Stage 1 loading expected 1 stage designation, got " .. nS1Load)
        assert(hitsS1Load[1]:find(term .. " 1/2: " .. isolating[lang], 1, true) == 1, lang .. " S1 loading wrong bar label: " .. tostring(hitsS1Load[1]))
        assert(hasAnyText(lS1Load, "__MODEL_LOAD_NOTE__"), lang .. " loading model note missing")

        -- 5. Transition from Stage 1 -> Stage 2 (no stale Stage 1 label, Stage 2 shown once)
        feedProgressLine(50, "Starting Drum Kit runtime [Stage 2]...")
        local lTrans = renderSingle()
        local nTrans, hitsTrans = countStageDesignations(lTrans)
        assert(nTrans == 1, lang .. " Stage 2 transition expected 1 stage designation, got " .. nTrans .. ": " .. table.concat(hitsTrans, " | "))
        assert(hitsTrans[1] == term .. " 2/2: " .. creating[lang], "unexpected S2 transition label: " .. tostring(hitsTrans[1]))
        assert(not hasAnyText(lTrans, term .. " 1/2"), lang .. " stale Stage 1/2 label after transition")

        -- 6. Stage 2 loading drum model (F-1: distinct from creating drum parts; preserves first-load note)
        feedProgressLine(0, "Loading drum model...")
        local lS2Load = renderSingle()
        local nS2Load, hitsS2Load = countStageDesignations(lS2Load)
        assert(nS2Load == 1, lang .. " Stage 2 loading expected 1 stage designation, got " .. nS2Load)
        assert(hitsS2Load[1]:find(term .. " 2/2: " .. loadingDrum[lang], 1, true) == 1, lang .. " S2 loading wrong bar label: " .. tostring(hitsS2Load[1]))
        assert(hasAnyText(lS2Load, "__MODEL_LOAD_NOTE__"), lang .. " S2 loading model note missing")

        -- 7. Confirmed Stage 2/2 with counter
        feedProgressLine(80, "DrumSep batches 48/59")
        local lS2 = renderSingle()
        local nS2, hitsS2 = countStageDesignations(lS2)
        assert(nS2 == 1, lang .. " Stage 2 counter expected 1 stage designation, got " .. nS2 .. ": " .. table.concat(hitsS2, " | "))
        assert(hitsS2[1] == term .. " 2/2: " .. creating[lang], "unexpected S2 label: " .. tostring(hitsS2[1]))
        assert(hasAnyText(lS2, "81%"), lang .. " missing 81% percentage")
        assert(hasAnyText(lS2, "48/59") and hasAnyText(lS2, stageEta[lang]), lang .. " batches/ETA missing")

        -- 8. Confirmed Stage 2/2 without counter (Splitting drum kit) -> activity line must NOT repeat Stage 2/2!
        feedProgressLine(60, "Splitting drum kit")
        local lS2Plain = renderSingle()
        local nS2Plain, hitsS2Plain = countStageDesignations(lS2Plain)
        assert(nS2Plain == 1, lang .. " Stage 2 no-counter expected 1 stage designation, got " .. nS2Plain .. ": " .. table.concat(hitsS2Plain, " | "))
        assert(hasAnyText(lS2Plain, creating[lang] .. " · "), lang .. " activity missing meaningful phase description")

        -- 9. Missing / ambiguous stage with high rawPercent (80) -> NEVER infer Stage 2/2!
        feedProgressLine(80, "Processing")
        local lAmb = renderSingle()
        local nAmb, hitsAmb = countStageDesignations(lAmb)
        assert(nAmb == 0, lang .. " ambiguous high-% invented stage: " .. table.concat(hitsAmb, " | "))

        -- 10. Drum isolation wording before explicit stage -> neutral/phase without invented Stage 2/2, and narrow window preserves 1 stage label
        feedProgressLine(45, "Extracting drums...")
        local lNarrow = renderSingle(420, 380)
        local nNarrow, hitsNarrow = countStageDesignations(lNarrow)
        assert(nNarrow <= 1, lang .. " narrow width repeated stage: " .. table.concat(hitsNarrow, " | "))
        assert(not hasAnyText(lNarrow, term .. " 2/2"), lang .. " drum isolation at 45% or narrow width must not guess Stage 2/2")
    end
    gfx.w = 540
    gfx.h = 420
end
""")
    _run_lua(script)


def test_authoritative_stage_detection_and_startup_consistency_en_nl_de():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    start_fn = _extract_lua_function(main_src, "_sep.startSeparationProcessForJob") if "function _sep.startSeparationProcessForJob" in main_src else ""
    if not start_fn:
        idx = main_src.index("_sep.startSeparationProcessForJob = function(")
        end_idx = main_src.index("\nend\n", idx) + 5
        start_fn = main_src[idx:end_idx]

    # Verify Multi-Track job launch does not inject "Preparing Kit Split stage 2..." into job.stage
    assert "progress_stage_starting_drum_kit_runtime" not in start_fn, (
        "Multi-Track job startup must not assign Stage 2 wording before worker output arrives"
    )
    assert "job.rawStage = nil" in start_fn and "job.stageIndex = nil" in start_fn

    script = _build_render_harness(r"""
-- Counter-based stage resolution works even without textual "Stage 1/2" / "Stage 2/2"
assert(UI_PROGRESS.resolveStageIndex({ workflowSource = "dks_extract", counter = { key = "Demucs:segments" }, rawStage = "custom", rawPercent = 90 }) == 1)
assert(UI_PROGRESS.resolveStageIndex({ workflowSource = "dks_extract", counter = { key = "DrumSep:batches" }, rawStage = "custom", rawPercent = 10 }) == 2)
assert(UI_PROGRESS.resolveStageIndex({ workflowMode = "vocal_dereverb", counter = { key = "ViperX:chunks" }, rawStage = "custom", rawPercent = 90 }) == 1)
assert(UI_PROGRESS.resolveStageIndex({ workflowMode = "vocal_dereverb", counter = { key = "FoxJoy:chunks" }, rawStage = "custom", rawPercent = 10 }) == 2)

-- Unknown / ambiguous stage never guesses from rawPercent >= 50
assert(UI_PROGRESS.resolveStageIndex({ workflowSource = "dks_extract", rawStage = "Processing", rawPercent = 90 }) == nil)
assert(UI_PROGRESS.resolveStageIndex({ workflowSource = "dks_extract", rawStage = "", rawPercent = 80 }) == nil)
assert(UI_PROGRESS.resolveStageIndex({ workflowMode = "vocal_dereverb", rawStage = "Processing", rawPercent = 90 }) == nil)

-- Direct Kit and Normal are single-stage and never produce stage 1/2 or 2/2
assert(UI_PROGRESS.resolveStageIndex({ workflowSource = "dks_direct", rawStage = "DrumSep batches 12/24", rawPercent = 80 }) == nil)
assert(UI_PROGRESS.resolveStageIndex({ workflowSource = "normal", rawStage = "Demucs segments 3/5", rawPercent = 80 }) == nil)

-- Startup consistency across EN, NL, DE for deriveMultiTrackRuntimeFooter
for _, lang in ipairs({ "en", "nl", "de" }) do
    SETTINGS.language = lang
    local job = {
        index = 1,
        workflowMode = "drumkit",
        workflowSource = "dks_extract",
        stage = T("progress_starting_backend") or "Starting backend...",
        rawStage = nil,
        stageIndex = nil,
        stage1Runtime = "rocm",
        stage1DeviceName = "AMD Radeon RX 9070",
        stage2Runtime = "cpu",
        cpuDeviceName = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics",
        runtimeSelected = "rocm",
        deviceName = "AMD Radeon RX 9070",
    }
    local hw, tip = deriveMultiTrackRuntimeFooter(job)
    assert(hw == "AMD ROCm · AMD Radeon RX 9070", lang .. " startup multi footer mismatched: " .. tostring(hw))
    assert(tip == "AMD Radeon RX 9070", lang)
end

-- Consistency of "Loading drum model..." between STEMwerk.lua and STEMwerk_Progress_Render.lua
assert(UI_PROGRESS.inferDrumKitStageIndex("Loading drum model...") == 2)
assert(inferProgressStageIndex("Loading drum model...") == 2)
""")
    _run_lua(script)


def test_non_kit_split_workflows_preserve_existing_stage_and_footer_behavior():
    script = _build_render_harness(r"""
-- 1. Direct Kit: single-stage, no Stage 1/2 or Stage 2/2 anywhere
SETTINGS.language = "en"
resetSingleState("drumkit", "dks_direct")
feedProgressLine(40, "DrumSep batches 2/9")
local lDirect = renderSingle()
assert(hasAnyText(lDirect, "Direct Kit · Auto"))
assert(hasAnyText(lDirect, "Stage 22%"))
assert(not hasAnyText(lDirect, "1/2") and not hasAnyText(lDirect, "2/2"))

-- 2. Normal single-stage separation: no Stage 1/2 or Stage 2/2
resetSingleState("", "normal")
feedProgressLine(40, "Demucs segments 3/5 pass 1/1 (pass-local)")
local lNorm = renderSingle()
assert(hasAnyText(lNorm, "Stage 60%"))
assert(hasAnyText(lNorm, "Method: GPU"))
assert(not hasAnyText(lNorm, "1/2") and not hasAnyText(lNorm, "2/2"))

-- 3. Vocal De-Reverb preserves Stage 1/2, Stage 2/2, and neutral Processing when unknown (F-2: no duplicate stage in percentage)
resetSingleState("vocal_dereverb", "normal", true)
feedProgressLine(30, "Stage 1/2 - Vocals HQ: ViperX chunks 6/10")
local lVdr1 = renderSingle()
assert(hasAnyText(lVdr1, "Stage 1/2 — Vocals HQ"))
assert(hasAnyText(lVdr1, "60%") and not hasAnyText(lVdr1, "Stage 1: 60%"))

feedProgressLine(70, "Stage 2/2 - De-Reverb: FoxJoy chunks 3/7")
local lVdr2 = renderSingle()
assert(hasAnyText(lVdr2, "Stage 2/2 — De-Reverb"))
assert(hasAnyText(lVdr2, "42%") and not hasAnyText(lVdr2, "Stage 2: 42%"))

feedProgressLine(80, "Starting backend")
local lVdrUnk = renderSingle()
assert(hasAnyText(lVdrUnk, "Processing"))
assert(not hasAnyText(lVdrUnk, "Stage 1/2") and not hasAnyText(lVdrUnk, "Stage 2/2"))
""")
    _run_lua(script)
