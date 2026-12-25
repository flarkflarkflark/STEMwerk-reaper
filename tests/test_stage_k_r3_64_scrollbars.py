"""Stage K-R3 patch 64: Interactive scrollbars and mousewheel across STEMwerk UI.

Covers:
- Shared vertical scrollbar helper (UI_DRAW.handleVerticalScrollbar / drawVerticalScrollbar)
- Multi-Track Progress list scrolling (mousewheel, thumb drag, track click, release outside,
  clamping, resize, content growth/shrinkage, scroll stability across progress updates,
  no unintended button/art activation or stale tooltips while dragging)
- Component Setup inner panel (Plan / Component Details / Diagnostics) & outer page scrollbars
- Result / Complete message box scrollbar & Native Help overflowing content scrollbar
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
DEREVERB_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua"
UI_DRAW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_UI_Draw.lua"
DEVICES_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Devices.lua"
DKS_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_DrumKit_Workflow.lua"
MAIN_CTX_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Main_Context.lua"
SETUP_COMP_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Components.lua"
SETUP_MODEL_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Model.lua"
LANG_LUA = ROOT / "scripts/reaper/i18n/languages.lua"

pytestmark = pytest.mark.skipif(LUA is None, reason="Lua interpreter unavailable")


def _extract_lua_function(source: str, signature: str) -> str:
    idx = source.find(f"local function {signature}")
    if idx < 0:
        idx = source.find(f"function {signature}")
    if idx < 0:
        raise ValueError(f"Function {signature} not found")
    line_start = source.rfind("\n", 0, idx) + 1
    indent = source[line_start:idx]
    if indent and not indent.isspace():
        indent = ""
    pos = idx
    end_re = re.compile(rf"\n{re.escape(indent)}end(?:\r?\n|\Z)")
    while True:
        match = end_re.search(source[pos:])
        if not match:
            raise AssertionError(f"Could not find closing end for function {signature}")
        end_pos = pos + match.end()
        candidate = source[idx:end_pos]
        proc = subprocess.run([LUAC or "luac", "-p", "-"], input=candidate, capture_output=True, text=True)
        if proc.returncode == 0:
            return candidate
        pos = end_pos


def _run_lua(program: str) -> str:
    proc = subprocess.run([LUA, "-"], input=program, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and proc.stdout.strip().endswith("PASS"), (
        f"Lua failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout.strip()


def _build_main_window_harness(body: str) -> str:
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    helpers = "\n".join([
        _extract_lua_function(main_src, "trSafeValue"),
        _extract_lua_function(main_src, "isModelLoadingStage"),
        _extract_lua_function(main_src, "formatUserFacingProcessingDeviceLabel"),
        _extract_lua_function(main_src, "executionBackendToken"),
        _extract_lua_function(main_src, "sanitizeUserFacingMethodLabel"),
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
        _extract_lua_function(main_src, "utilityProgressColor"),
        _extract_lua_function(main_src, "utilityProgressMutedColor"),
        _extract_lua_function(main_src, "renderResultMessageBox"),
        _extract_lua_function(main_src, "drawMultiTrackProgressWindow"),
    ])
    return f"""
local drawnItems = {{}}
local drawnRects = {{}}
local drawnTooltips = {{}}
gfx = {{
    w = 840, h = 600, x = 0, y = 0, texth = 14, mouse_x = 1, mouse_y = 1, mouse_cap = 0, mouse_wheel = 0,
    setfont = function(_, _, sz) gfx.texth = math.max(9, math.floor((sz or 12) * 1.25 + 0.5)) end,
    set = function() end,
    rect = function(x, y, w, h, filled)
        drawnRects[#drawnRects + 1] = {{ x = x, y = y, w = w, h = h, filled = filled }}
    end,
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
local artAdvanceCalls = 0
GUI = {{ uiClickedThisFrame = false }}
UI_Window = {{ setTitle = function() end, handleArtAdvance = function() if not GUI.uiClickedThisFrame then artAdvanceCalls = artAdvanceCalls + 1 end end }}
UI_PACING = {{ terminalReadInterval = 0.5 }}
HELPERS = {{ getStemNamingContextForItem = function() return "Drums", "Loop" end,
    isStorageNotice = function() return false end }}
STEMS = {{ {{ id = "drums", name = "Drums", color = {{255, 180, 60}}, selected = true }} }}
DRUMKIT_STEMS = {{ {{ id = "kick", name = "Kick", color = {{255, 120, 80}}, selected = true }} }}
reaper = {{}}
proceduralArt = {{ time = 0 }}
progressState = {{ running = true, startTime = 9900 }}
multiTrackQueue = {{ active = false, jobs = {{}}, globalStartTime = 9900, elapsedStartedAt = 90 }}
resultWindowState = {{ messageScroll = 0, selectedStems = STEMS }}
local resultMsgLines = {{}}
local function buildResultMessageLines()
    local tips = {{}}
    return resultMsgLines, tips
end
_sep = {{}}
MAIN_CONTEXT = dofile([[{MAIN_CTX_LUA}]])
DEVICE_RUNTIME = dofile([[{DEVICES_LUA}]])
DKS_WORKFLOW = dofile([[{DKS_LUA}]])
DEREVERB_WORKFLOW = dofile([[{DEREVERB_LUA}]])
UI_DRAW = dofile([[{UI_DRAW_LUA}]])
local _wrapTextToWidth = UI_DRAW._wrapTextToWidth
UI_DRAW.drawTooltipStyled = function(tip)
    if SETTINGS and SETTINGS.tooltips == false then return end
    drawnTooltips[#drawnTooltips + 1] = tostring(tip or "")
end
drawTooltipStyled = UI_DRAW.drawTooltipStyled
function fitTextToBox(text, availW) return UI_DRAW.truncateUtf8ToWidth(tostring(text or ""), availW, "…", gfx.measurestr), gfx.measurestr(text), 11 end
function getStemDisplayName(stem) return T(stem.labelKey) or stem.name end
function isDrumKitWorkflowActive() return progressState.workflowMode == "drumkit" or multiTrackQueue.isDrumKitWorkflow == true end
function drawModelLoadNoteBox() return false end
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
{helpers}
local function renderMT(mx, my, cap, wheel)
    drawnItems = {{}}
    drawnRects = {{}}
    drawnTooltips = {{}}
    if mx ~= nil then gfx.mouse_x = mx end
    if my ~= nil then gfx.mouse_y = my end
    if cap ~= nil then gfx.mouse_cap = cap end
    if wheel ~= nil then gfx.mouse_wheel = wheel end
    local cancelled = drawMultiTrackProgressWindow()
    return drawnItems, drawnRects, drawnTooltips, cancelled
end
{body}
print("PASS")
"""


def test_shared_vertical_scrollbar_helper_contract():
    program = f"""
gfx = {{ measurestr = function(s) return #tostring(s or "") * 7 end, set = function() end, rect = function() end }}
local ui = dofile([[{UI_DRAW_LUA}]])
assert(type(ui.handleVerticalScrollbar) == "function", "missing UI_DRAW.handleVerticalScrollbar")
assert(type(ui.drawVerticalScrollbar) == "function", "missing UI_DRAW.drawVerticalScrollbar")

local st = {{ dragging = false, dragOffset = 0 }}
-- Content fits (maxScroll=0) -> no scrollbar, scroll=0
local s0, g0, act0 = ui.handleVerticalScrollbar({{
    state = st, scroll = 5, maxScroll = 0, pageStep = 4,
    track = {{ x = 100, y = 20, w = 5, h = 200 }}, hitPadX = 6, thumbMinH = 18, contentRatio = 1,
    mx = 102, my = 50, mouseDown = true, wasMouseDown = false,
}})
assert(s0 == 0 and g0 == nil and not act0)

-- Track click below thumb -> page down; click above thumb -> page up
local s1, g1 = ui.handleVerticalScrollbar({{
    state = st, scroll = 0, maxScroll = 20, pageStep = 5,
    track = {{ x = 100, y = 20, w = 5, h = 200 }}, hitPadX = 6, thumbMinH = 18, contentRatio = 0.25,
    mx = 102, my = 180, mouseDown = true, wasMouseDown = false,
}})
assert(s1 == 5 and g1 ~= nil, "track click below thumb failed: " .. tostring(s1))

-- Thumb drag down, including horizontal drift outside track, and release outside
local s2, g2, act2 = ui.handleVerticalScrollbar({{
    state = st, scroll = 5, maxScroll = 20, pageStep = 5,
    track = {{ x = 100, y = 20, w = 5, h = 200 }}, hitPadX = 6, thumbMinH = 18, contentRatio = 0.25,
    mx = 102, my = g1.thumbY + 10, mouseDown = true, wasMouseDown = false,
}})
assert(st.dragging and act2, "thumb press did not start dragging")
local s3 = ui.handleVerticalScrollbar({{
    state = st, scroll = s2, maxScroll = 20, pageStep = 5,
    track = {{ x = 100, y = 20, w = 5, h = 200 }}, hitPadX = 6, thumbMinH = 18, contentRatio = 0.25,
    mx = 250, my = 220, mouseDown = true, wasMouseDown = true,
}})
assert(s3 == 20, "thumb drag outside horizontal track did not reach bottom: " .. tostring(s3))
local s4, _, act4 = ui.handleVerticalScrollbar({{
    state = st, scroll = s3, maxScroll = 20, pageStep = 5,
    track = {{ x = 100, y = 20, w = 5, h = 200 }}, hitPadX = 6, thumbMinH = 18, contentRatio = 0.25,
    mx = 250, my = 220, mouseDown = false, wasMouseDown = true,
}})
assert(not st.dragging and not act4 and s4 == 20, "mouse release outside failed to stop drag")
print("PASS")
"""
    _run_lua(program)


def test_multitrack_mousewheel_drag_track_resize_and_stability():
    script = _build_main_window_harness(r"""
local function makeJobs(n)
    local jobs = {}
    for i = 1, n do
        jobs[i] = {
            index = i, trackName = string.format("Track %02d", i), audioDuration = 10 + i,
            startTime = 9900 + i, done = false, workflowMode = "drumkit", workflowSource = "dks_extract",
            model = "htdemucs_ft", stageIndex = (i % 2 == 0) and 2 or 1,
            rawStage = (i % 2 == 0) and "DrumSep batches 4/9" or "Stage 1/2 - Extracting drums: Demucs segments 2/5 pass 1/1 (pass-local)",
            stage = (i % 2 == 0) and "DrumSep batches 4/9" or "Stage 1/2 - Extracting drums: Demucs segments 2/5 pass 1/1 (pass-local)",
            counter = UI_PROGRESS.parseWorkCounter((i % 2 == 0) and "DrumSep batches 4/9" or "Demucs segments 2/5 pass 1/1 (pass-local)"),
        }
    end
    return jobs
end

local function hasText(items, pat)
    for _, it in ipairs(items) do
        if it.s:find(pat, 1, true) then return true end
    end
    return false
end

-- 1. Small queue (4 jobs) at 840x600: all jobs fit, NO scrollbar drawn
multiTrackQueue = { active = true, workflowMode = "drumkit", workflowSource = "dks_extract", jobs = makeJobs(4), globalStartTime = 9900, elapsedStartedAt = 90 }
local items4 = renderMT(300, 250, 0, 0)
assert(not hasText(items4, "wheel"), "4-job queue should not show scrollbar hint")
assert(multiTrackQueue.listScroll == 0)

-- 2. Overflow queue (16 jobs) at 840x600: mousewheel down & up inside list area, clamped, ignored outside list area
multiTrackQueue = { active = true, workflowMode = "drumkit", workflowSource = "dks_extract", jobs = makeJobs(16), globalStartTime = 9900, elapsedStartedAt = 90 }
local items16 = renderMT(300, 250, 0, 0)
-- K-R3.08: the visible row count follows the readable row pitch (font metrics), not a fixed 9
local VIS
for _, it in ipairs(items16) do local n = it.s:match("^1%-(%d+)/16") if n then VIS = tonumber(n) end end
assert(VIS and VIS >= 3 and VIS < 16, "expected a 1-N/16 visible range, got " .. tostring(VIS))
local MAXS = 16 - VIS

-- Mousewheel outside list area (footer y=580) must NOT scroll
renderMT(300, 580, 0, -240)
assert(multiTrackQueue.listScroll == 0, "mousewheel outside list area scrolled unexpectedly: " .. tostring(multiTrackQueue.listScroll))

-- Mousewheel DOWN (-240 delta -> -480 cumulative) inside list area must scroll down 2 rows
local itemsScrolled = renderMT(300, 250, 0, -480)
assert(multiTrackQueue.listScroll == 2, "mousewheel down failed, listScroll=" .. tostring(multiTrackQueue.listScroll))
assert(hasText(itemsScrolled, string.format("3-%d/16", 2 + VIS)), "visible range did not advance")

-- Mousewheel UP (+120 delta -> -360 cumulative) scrolls up 1 row
renderMT(300, 250, 0, -360)
assert(multiTrackQueue.listScroll == 1, "mousewheel up failed, listScroll=" .. tostring(multiTrackQueue.listScroll))

-- Top and bottom clamping via mousewheel
renderMT(300, 250, 0, 1200)
assert(multiTrackQueue.listScroll == 0, "top clamp failed")
renderMT(300, 250, 0, -2400)
assert(multiTrackQueue.listScroll == MAXS, "bottom clamp failed: " .. tostring(multiTrackQueue.listScroll))

-- 3. Progress update while scrolled must NOT jump viewport
multiTrackQueue.listScroll = 4
multiTrackQueue.jobs[1].rawPercent = 80
multiTrackQueue.jobs[5].counter = UI_PROGRESS.parseWorkCounter("Demucs segments 4/5 pass 1/1 (pass-local)")
renderMT(300, 250, 0, -2400)
assert(multiTrackQueue.listScroll == 4, "progress update jumped listScroll to " .. tostring(multiTrackQueue.listScroll))

-- 4. Thumb dragging in both directions + release outside scrollbar + no Cancel/art/tooltip leak
-- Scrollbar track x is displayX + displayW - PS(5); at 840x600 (scale=1.42857), PS(15)=21, displayW=798, scrollTrackX=812
multiTrackQueue.listScroll = 0
renderMT(1, 1, 0, -2400)
local trackX, thumbTopY
for _, r in ipairs(drawnRects) do
    if r.w == 4 and r.h > 40 and r.x > 800 then
        if not trackX or r.h < 200 then thumbTopY = r.y; trackX = r.x end
    end
end
assert(trackX and thumbTopY, "could not locate rendered Multi-Track scrollbar thumb")
-- Press on thumb
renderMT(trackX + 1, thumbTopY + 5, 1, -2400)
assert(multiTrackQueue.listScrollDragging == true, "thumb press did not engage dragging")
-- Drag horizontally outside scrollbar down to bottom of track (y=460)
local _, _, dragTips = renderMT(20, 460, 1, -2400)
assert(multiTrackQueue.listScroll == MAXS, "thumb drag down failed: " .. tostring(multiTrackQueue.listScroll))
assert(#dragTips == 0, "stale tooltip shown during scrollbar drag")
-- Drag back up to top (y=180)
renderMT(20, 180, 1, -2400)
assert(multiTrackQueue.listScroll == 0, "thumb drag up failed: " .. tostring(multiTrackQueue.listScroll))
-- Release outside scrollbar over Cancel/art area must clear drag and NOT trigger art/cancel
local _, _, _, cancelledOnRelease = renderMT(780, 500, 0, -2400)
assert(not multiTrackQueue.listScrollDragging, "release outside did not clear listScrollDragging")
assert(not cancelledOnRelease, "releasing scrollbar drag triggered Cancel")

-- 5. Track click below thumb pages down; above thumb pages up
renderMT(trackX + 1, 450, 1, -2400)
assert(multiTrackQueue.listScroll > 0, "track click below thumb did not page down")
renderMT(trackX + 1, 450, 0, -2400)
local afterDown = multiTrackQueue.listScroll
renderMT(trackX + 1, 180, 1, -2400)
assert(multiTrackQueue.listScroll < afterDown, "track click above thumb did not page up")
renderMT(trackX + 1, 180, 0, -2400)

-- 6. Resize while scrolled & content shrinkage
multiTrackQueue.listScroll = 7
gfx.w, gfx.h = 1200, 900
renderMT(10, 10, 0, -2400)
-- At 1200x900, 16 jobs all fit or maxScroll shrinks, must clamp cleanly
assert(multiTrackQueue.listScroll <= 7)
multiTrackQueue.jobs = makeJobs(2)
renderMT(10, 10, 0, -2400)
assert(multiTrackQueue.listScroll == 0, "shrinking jobs to 2 did not reset listScroll")
""")
    _run_lua(script)


def test_component_setup_scrollbars_drag_track_and_isolation():
    program = f"""
local frames = {{}}
local rects = {{}}
local closed = false
local wheelVal, mxVal, myVal, capVal = 0, 10, 10, 0
local deferQueue = {{}}
gfx = {{
    w = 960, h = 640, x = 0, y = 0, texth = 14,
    mouse_x = 10, mouse_y = 10, mouse_cap = 0, mouse_wheel = 0,
    setfont = function(_, _, sz) gfx.texth = math.max(9, math.floor((sz or 12) * 1.25 + 0.5)) end,
    set = function() end,
    rect = function(x, y, w, h, f) rects[#rects + 1] = {{ x = x, y = y, w = w, h = h, f = f }} end,
    line = function() end,
    circle = function() end,
    measurestr = function(s) return #tostring(s or "") * 7 end,
    init = function() end,
    quit = function() closed = true end,
    update = function() end,
    getchar = function() return 0 end,
    drawstr = function() end,
}}
SETTINGS = {{ language = "en", darkMode = true, themePreset = "classic", tooltips = true }}
GUI = {{}}
THEME = {{
    bg = {{0.1, 0.1, 0.1}}, panel = {{0.2, 0.2, 0.2}}, text = {{0.9, 0.9, 0.9}},
    textDim = {{0.6, 0.6, 0.6}}, accent = {{0.8, 0.6, 0.1}}, border = {{0.3, 0.3, 0.3}},
    button = {{0.25, 0.25, 0.25}}, buttonHover = {{0.35, 0.35, 0.35}},
}}
function T(k) return k end
function saveSettings() end
function cycleLanguageSetting() end
local sc = dofile([[{SETUP_COMP_LUA}]])
local model = dofile([[{SETUP_MODEL_LUA}]])

local longLines = {{}}
for i = 1, 60 do longLines[i] = "Diagnostic detail line #" .. i .. " with extra text for wrapping and overflow testing" end

local compClicks = 0
local ctx = {{
    internalDir = [[{ROOT / 'scripts/reaper/_internal'}/]],
    version = "2.3.1.3",
    canApply = true,
    initialSource = "",
    text = function(k)
        if k == "components_normal_stems_benefits" then
            return table.concat(longLines, " ")
        end
        return k
    end,
    theme = function() return "classic" end,
    cycleTheme = function() end,
    toggleAppearance = function() end,
    color = function(_, fb) return fb or {{0.5, 0.5, 0.5}} end,
    defer = function(fn) deferQueue[#deferQueue + 1] = fn end,
    launch = function() return {{ ok = true, result = {{
        backend = "rocm",
        hardware = {{ gpu = "AMD Radeon RX 9070", cpu = "AMD Ryzen 7 7840HS" }},
        components = {{
            normal_stems = {{ installed = true, ready = true }},
            drum_separation = {{ installed = false, ready = false }},
        }},
        readiness = {{
            normal_stems = {{ cpu = "models_invalid", invalid = longLines }},
        }},
        plan = {{ download_bytes = 1000, model_bytes = 2000, steps = longLines }},
        storage_estimate = {{ model_storage_delta_bytes = 2000 }},
    }} }} end,
    poll = function() return {{ ok = true, result = {{
        backend = "rocm",
        hardware = {{ gpu = "AMD Radeon RX 9070", cpu = "AMD Ryzen 7 7840HS" }},
        components = {{
            normal_stems = {{ installed = true, ready = true }},
            drum_separation = {{ installed = false, ready = false }},
        }},
        readiness = {{
            normal_stems = {{ cpu = "models_invalid", invalid = longLines }},
        }},
        plan = {{ download_bytes = 1000, model_bytes = 2000, steps = longLines }},
        storage_estimate = {{ model_storage_delta_bytes = 2000 }},
    }} }}, nil, true end,
    close = function() closed = true end,
    registry = {{
        components = {{
            {{ id = "normal_stems", required = true, labelKey = "comp_normal", sizeLabel = "100 MB" }},
            {{ id = "drum_separation", required = false, labelKey = "comp_drum" }},
            {{ id = "extra_1", required = false, labelKey = "comp_extra_1" }},
            {{ id = "extra_2", required = false, labelKey = "comp_extra_2" }},
        }},
    }},
    allowed = function() return true end,
    probe = function() return {{
        backend = "rocm",
        hardware = {{ gpu = "AMD Radeon RX 9070", cpu = "AMD Ryzen 7 7840HS" }},
        components = {{
            normal_stems = {{ installed = true, ready = true }},
            drum_separation = {{ installed = false, ready = false }},
            extra_1 = {{ installed = false, ready = false }},
            extra_2 = {{ installed = false, ready = false }},
        }},
        readiness = {{
            normal_stems = {{ cpu = "models_invalid", invalid = longLines }},
        }},
        plan = {{ download_bytes = 1000, model_bytes = 2000, steps = longLines }},
        storage_estimate = {{
            model_storage_delta_bytes = 2000,
            cached_wheel_bytes = 500,
            runtime_needed = true,
            runtime_download_unknown = true,
            disk_free_bytes = 50000000000,
        }},
    }} end,
    onFrame = function(snap) frames[#frames + 1] = snap end,
}}

sc.open(ctx)
local function step(mx, my, cap, wheel)
    rects = {{}}
    gfx.mouse_x = mx or gfx.mouse_x
    gfx.mouse_y = my or gfx.mouse_y
    gfx.mouse_cap = cap or 0
    if wheel ~= nil then gfx.mouse_wheel = wheel end
    local fn = table.remove(deferQueue, 1)
    assert(fn, "expected deferred tick")
    fn()
    return frames[#frames]
end

-- Step once to paint initial inspected state (plan view overflows panelMax > 0)
gfx.h = 720
local f0 = step(400, 400, 0, 0)
assert(f0.panelMax > 0, "expected overflowing plan panelMax > 0, got " .. tostring(f0.panelMax))

-- Locate inner panel scrollbar thumb
local panelThumb
for _, r in ipairs(rects) do
    if r.w >= 3 and r.w <= 9 and r.x >= 900 and r.h >= 18 and r.h < (f0.documentBottom - f0.documentTop) then
        panelThumb = r
    end
end
assert(panelThumb, "missing Component Setup inner panel scrollbar thumb")

-- Mousewheel down inside panel scrolls inner panel
local fWheel = step(400, (f0.documentTop + f0.documentBottom) / 2, 0, -240)
assert((fWheel.panelScroll or 0) > 0, "wheel inside panel did not scroll panelScroll")

-- Mousewheel outside middle region (footer/header y=10) does NOT scroll panel or page
local fOutWheel = step(400, 10, 0, -480)
assert(fOutWheel.panelScroll == fWheel.panelScroll, "wheel in header unexpectedly scrolled panelScroll")
assert(fOutWheel.pageScroll == fWheel.pageScroll, "wheel in header unexpectedly scrolled pageScroll")

-- Track click below thumb scrolls further, then track click above thumb returns to top
local prevScroll = fWheel.panelScroll
step(panelThumb.x + 2, f0.documentBottom - 2, 1, -480)
step(panelThumb.x + 2, f0.documentBottom - 2, 0, -480)
local fBelow = step(400, 400, 0, -480)
assert(fBelow.panelScroll > prevScroll, "track click below thumb should advance panelScroll")
step(panelThumb.x + 2, f0.documentTop + 2, 1, -480)
step(panelThumb.x + 2, f0.documentTop + 2, 0, -480)
local fTop = step(panelThumb.x + 2, f0.documentTop + 4, 1, -480)
local fDrag = step(50, f0.documentBottom - 5, 1, -480)
assert(fDrag.panelScroll > prevScroll, "dragging panel thumb down failed: " .. tostring(fDrag.panelScroll) .. " <= " .. tostring(prevScroll))
-- While dragging, hovering footer/button region must not leave a stale tooltip or close window
assert(GUI.tooltip == nil or GUI.tooltip == "", "tooltip should stay cleared while dragging panel thumb")
assert(not closed, "dragging should not trigger Close button")
local fDragUp = step(50, f0.documentTop + 6, 1, -480)
assert(fDragUp.panelScroll < fDrag.panelScroll, "dragging panel thumb back up failed")
local fRel = step(50, f0.documentTop + 6, 0, -480)
assert(fRel.panelScroll == fDragUp.panelScroll, "release outside changed scroll unexpectedly")

-- Switch to Component Details tab via target button and verify long description/diagnostics scroll cleanly
local function findTarget(snap, id)
    for _, t in ipairs(snap.targets or {{}}) do
        if t.id == id then return t end
    end
end
local detBtn = findTarget(fRel, "details_normal_stems")
assert(detBtn, "missing details_normal_stems target")
step(detBtn.x + detBtn.w / 2, detBtn.y + detBtn.h / 2, 1, -480)
step(detBtn.x + detBtn.w / 2, detBtn.y + detBtn.h / 2, 0, -480)
local fDet = step(400, (f0.documentTop + f0.documentBottom) / 2, 0, -720)
assert(fDet.viewMode == "component" and fDet.panelMax > 0 and fDet.panelScroll > 0, "Component Details tab should scroll")

-- Switch to Diagnostics tab and check stickLog behavior on wheel up
local diagBtn = findTarget(fDet, "tab_diagnostics")
assert(diagBtn, "missing tab_diagnostics target")
step(diagBtn.x + diagBtn.w / 2, diagBtn.y + diagBtn.h / 2, 1, -720)
step(diagBtn.x + diagBtn.w / 2, diagBtn.y + diagBtn.h / 2, 0, -720)
local fDiag = step(400, (f0.documentTop + f0.documentBottom) / 2, 0, -720)
assert(fDiag.viewMode == "diagnostics", "expected diagnostics viewMode")

-- Short window triggers outer page scrollbar (pageMax > 0): test wheel + thumb drag on page scrollbar
gfx.w, gfx.h = 700, 360
local fShort = step(20, f0.midTop + 10, 0, -960)
assert(fShort.pageMax > 0, "expected pageMax > 0 on short 700x360 window")
assert((fShort.pageScroll or 0) > 0, "wheel inside mid area did not scroll pageScroll")
step(20, f0.midTop + 10, 0, -480) -- reset to 0 via wheel up
local pageTrackX = 700 - 7
local pageThumb
for _, r in ipairs(rects) do
    if math.abs(r.x - pageTrackX) <= 2 and r.h >= 24 and r.h < (fShort.midBot - fShort.midTop) then
        pageThumb = r
    end
end
assert(pageThumb, "missing Component Setup outer page scrollbar thumb")
step(pageThumb.x + 2, pageThumb.y + 5, 1, -480)
local fPageDrag = step(200, fShort.midBot - 4, 1, -480)
assert(fPageDrag.pageScroll > 0, "dragging page scrollbar thumb failed: " .. tostring(fPageDrag.pageScroll))
assert(not closed, "dragging page thumb should not trigger buttons")
local fPageRel = step(200, fShort.midBot - 4, 0, -480)
assert(fPageRel.pageScroll == fPageDrag.pageScroll and fPageRel.pageMax == fShort.pageMax, "pageMax/pageScroll must stay stable after release")

-- Growing window removes outer page scrollbar cleanly
gfx.w, gfx.h = 960, 820
local fTall = step(100, 100, 0, -480)
assert(fTall.pageMax == 0 and fTall.pageScroll == 0, "tall window should eliminate pageMax and clamp pageScroll")
print("PASS")
"""
    _run_lua(program)


def test_result_message_box_scrollbar_drag_and_wheel():
    script = _build_main_window_harness(r"""
for i = 1, 30 do
    resultMsgLines[i] = "Result detail line #" .. i .. " verifying complete window scroll"
end
local ctx = { w = 640, h = 420, PS = function(v) return v end, mx = 320, my = 260, mouseDown = false }
resultWindowState = { messageScroll = 0, selectedStems = STEMS }
drawnRects = {}
renderResultMessageBox(ctx)
-- Mousewheel inside message box scrolls down
gfx.mouse_wheel = -240
renderResultMessageBox(ctx)
assert(resultWindowState.messageScroll >= 2, "result box wheel failed: " .. tostring(resultWindowState.messageScroll))

-- Mousewheel outside message box (y=10) does NOT scroll
ctx.my = 10
gfx.mouse_wheel = -240
local beforeOut = resultWindowState.messageScroll
renderResultMessageBox(ctx)
assert(resultWindowState.messageScroll == beforeOut, "result box wheel scrolled outside box")

-- Thumb drag on result message box scrollbar
resultWindowState.messageScroll = 0
drawnRects = {}
ctx.mx, ctx.my, ctx.mouseDown = 320, 260, false
renderResultMessageBox(ctx)
local thumb
for _, r in ipairs(drawnRects) do
    if r.w == 3 and r.h >= 8 and r.h < 200 and r.x > 600 then thumb = r end
end
assert(thumb, "missing result box scrollbar thumb")
ctx.mx, ctx.my, ctx.mouseDown = thumb.x + 1, thumb.y + 3, true
renderResultMessageBox(ctx)
assert(resultWindowState.msgScrollDrag and resultWindowState.msgScrollDrag.dragging == true, "expected msgScrollDrag.dragging during thumb press")
ctx.mx, ctx.my, ctx.mouseDown = 100, 370, true
renderResultMessageBox(ctx)
assert(resultWindowState.messageScroll > 5, "result box thumb drag failed: " .. tostring(resultWindowState.messageScroll))
ctx.mouseDown = false
renderResultMessageBox(ctx)
assert(not (resultWindowState.msgScrollDrag and resultWindowState.msgScrollDrag.dragging), "release outside did not clear msgScrollDrag.dragging")

-- Fitting lines hide scrollbar and clamp messageScroll back to 0
resultMsgLines = { "Single line fits completely" }
renderResultMessageBox(ctx)
assert(resultWindowState.messageScroll == 0, "shrinking result lines did not clamp messageScroll to 0")
""")
    _run_lua(script)


def test_native_help_overflow_scrollbar_and_tab_reset():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    draw_help_fn = _extract_lua_function(main_src, "drawUtilityNativeHelpWindow")
    program = f"""
local drawnRects = {{}}
local drawnText = {{}}
gfx = {{
    w = 720, h = 420, x = 0, y = 0, texth = 16,
    mouse_x = 300, mouse_y = 200, mouse_cap = 0, mouse_wheel = 0,
    setfont = function(_, _, sz) gfx.texth = math.max(10, math.floor((sz or 14) * 1.2 + 0.5)) end,
    set = function() end,
    rect = function(x, y, w, h, f) drawnRects[#drawnRects + 1] = {{ x = x, y = y, w = w, h = h, f = f }} end,
    line = function() end,
    circle = function() end,
    measurestr = function(s) return #tostring(s or "") * 8 end,
    getchar = function() return 0 end,
    update = function() end,
    drawstr = function(s) drawnText[#drawnText + 1] = tostring(s or "") end,
}}
SETTINGS = {{ darkMode = true, tooltips = true }}
UI_DRAW = dofile([[{UI_DRAW_LUA}]])
UI_CONTROLS = {{ drawUtilityControls = function() end }}
helpState = {{
    currentTab = 1, scrollOffset = 0, targetScroll = 0, maxScroll = 0,
    clickAction = nil, mouseDown = false, wasMouseDown = false,
}}
local function getUtilityCanvasColors()
    return {{0.1, 0.1, 0.1}}, {{0.2, 0.2, 0.2}}, {{0.9, 0.9, 0.9}}, {{0.6, 0.6, 0.6}}, {{0.3, 0.3, 0.3}}, {{0.8, 0.6, 0.1}}
end
local function HS(v) return v end
local function col() end
local function tr(k, fb) return fb or k end
local function setUtilityTooltip() end
local function _wrapTextToWidth(s, w)
    if #tostring(s) * 8 <= w then return {{ s }} end
    return {{ tostring(s):sub(1, 20), tostring(s):sub(21) }}
end
local function drawUtilityBackButton() return false end
local shortLines = {{ "Short line 1", "Short line 2" }}
local longLines = {{}}
for i = 1, 45 do longLines[i] = "Help instruction line #" .. i .. " describing STEMwerk controls" end
local function getHelpTabContent_Welcome() return shortLines end
local function getHelpTabContent_Workflow() return longLines end
local function getHelpTabContent_WorkflowTwoCol() return {{ __columns = true, left = function() return longLines end, right = function() return shortLines end }} end
local function getHelpTabContent_Stems() return longLines end
local function getHelpTabContent_Modes() return shortLines end
local function getHelpTabContent_Shortcuts() return shortLines end
{draw_help_fn}

-- 1. Content that fits at comfortable height (720x560) must not draw a scrollbar
gfx.w, gfx.h = 720, 560
helpState.currentTab = 1
drawnRects = {{}}
drawUtilityNativeHelpWindow()
local thumb1
for _, r in ipairs(drawnRects) do
    if r.w >= 4 and r.w <= 8 and r.h >= 18 and r.h < 420 and r.x > 650 then thumb1 = r end
end
assert(thumb1 == nil, "fitting native help tab must not draw scrollbar")
assert((helpState.nativeScroll or 0) == 0, "fitting native help tab should keep scroll=0")

-- 2. Overflowing tab at compact height (600x340) draws scrollbar, supports wheel, thumb drag, and tab switch reset
gfx.w, gfx.h = 600, 340
helpState.currentTab = 5
drawnRects = {{}}
drawUtilityNativeHelpWindow()
local thumb2
for _, r in ipairs(drawnRects) do
    if r.w >= 4 and r.w <= 8 and r.h >= 18 and r.h < 220 and r.x > 550 then thumb2 = r end
end
assert(thumb2 ~= nil, "overflowing native help tab must draw scrollbar thumb")

-- Mousewheel down inside content area scrolls
gfx.mouse_x, gfx.mouse_y, gfx.mouse_wheel = 300, 200, -240
drawUtilityNativeHelpWindow()
assert((helpState.nativeScroll or 0) > 0, "native help mousewheel down failed")
local afterWheel = helpState.nativeScroll

-- Mousewheel outside content area (y=10 header) does NOT scroll
gfx.mouse_y = 10
gfx.mouse_wheel = -480
drawUtilityNativeHelpWindow()
assert(helpState.nativeScroll == afterWheel, "native help mousewheel scrolled outside content area")

-- Thumb drag down and release outside
helpState.nativeScroll = 0
drawnRects = {{}}
gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = 300, 200, 0
drawUtilityNativeHelpWindow()
thumb2 = nil
for _, r in ipairs(drawnRects) do
    if r.w >= 4 and r.w <= 8 and r.h >= 18 and r.h < 220 and r.x > 550 then thumb2 = r end
end
gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = thumb2.x + 2, thumb2.y + 4, 1
drawUtilityNativeHelpWindow()
gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = 50, 280, 1
drawUtilityNativeHelpWindow()
assert(helpState.nativeScroll > 25, "native help thumb drag down failed: " .. tostring(helpState.nativeScroll))
gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = 50, thumb2.y + 2, 1
drawUtilityNativeHelpWindow()
assert(helpState.nativeScroll < 25, "native help thumb drag back up failed: " .. tostring(helpState.nativeScroll))
gfx.mouse_cap = 0
drawUtilityNativeHelpWindow()

-- Taller window shrinks overflow and clamps scroll; switching tabs resets scroll to 0
gfx.h = 1600
drawUtilityNativeHelpWindow()
assert(helpState.nativeScroll == 0, "tall window resize did not clamp nativeScroll to 0")
helpState.nativeScroll = 80
gfx.w, gfx.h = 600, 420
-- Click tab 1 in tab bar (pad=12, topH=58, tabY=70..106 -> x=50, y=82)
gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = 50, 82, 1
drawUtilityNativeHelpWindow()
assert(helpState.currentTab == 1 and helpState.nativeScroll == 0, "switching native help tab did not reset scroll")
print("PASS")
"""
    _run_lua(program)


def test_setup_internal_log_scrollbar_drag_and_track_click():
    setup_int = (ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Internal.lua").read_text(encoding="utf-8")
    assert "local prevCap = (LINUX_SETUP and LINUX_SETUP.lastMouseCap) or 0" in setup_int
    assert "local function updateLinuxLogScrollbar()" in setup_int
    assert "setLinuxLogScrollManual" in setup_int
    fn_src = _extract_lua_function(setup_int, "updateLinuxLogScrollbar")
    program = f"""
gfx = {{ mouse_x = 0, mouse_y = 0, mouse_cap = 0 }}
local function clamp(v, lo, hi) return math.max(lo, math.min(hi, v)) end
local function isMouseIn(x, y, w, h)
    return gfx.mouse_x >= x and gfx.mouse_x <= x + w and gfx.mouse_y >= y and gfx.mouse_y <= y + h
end
local LINUX_SETUP = {{
    scrollbarRect = {{ x = 580, y = 100, w = 8, h = 200 }},
    totalLogLines = 80,
    visibleLogLines = 20,
    logScroll = 0,
    followTail = true,
}}
local function setLinuxLogScrollManual(target, total, visible)
    local maxS = math.max(0, total - visible)
    LINUX_SETUP.logScroll = clamp(target, 0, maxS)
    LINUX_SETUP.followTail = (LINUX_SETUP.logScroll == 0)
end
local mouseDownNow, wasMouseDown, mouseClicked = false, false, false
{fn_src}

-- Track click above bottom-origin thumb scrolls up toward older lines
gfx.mouse_x, gfx.mouse_y, mouseDownNow, wasMouseDown, mouseClicked = 584, 110, true, false, true
assert(updateLinuxLogScrollbar(), "track click should be handled")
assert(LINUX_SETUP.logScroll == 19, "track click above bottom thumb expected +19 lines, got " .. tostring(LINUX_SETUP.logScroll))
assert(LINUX_SETUP.followTail == false, "manual scroll must disable followTail")

-- Grab thumb near current thumb position and drag up toward top (release outside)
mouseDownNow, wasMouseDown, mouseClicked = false, true, false
updateLinuxLogScrollbar()
gfx.mouse_x, gfx.mouse_y, mouseDownNow, wasMouseDown, mouseClicked = 584, 210, true, false, true
assert(updateLinuxLogScrollbar(), "thumb press should start drag")
assert(LINUX_SETUP.logScrollDrag and LINUX_SETUP.logScrollDrag.dragging, "expected logScrollDrag active")
gfx.mouse_x, gfx.mouse_y, mouseDownNow, wasMouseDown, mouseClicked = 50, 105, true, true, false
assert(updateLinuxLogScrollbar(), "drag outside track horizontally must continue scrolling")
assert(LINUX_SETUP.logScroll > 40, "dragging thumb up expected > 40, got " .. tostring(LINUX_SETUP.logScroll))
local heldScroll = LINUX_SETUP.logScroll
mouseDownNow, wasMouseDown, mouseClicked = false, true, false
updateLinuxLogScrollbar()
assert(LINUX_SETUP.logScrollDrag == nil, "release outside did not clear logScrollDrag")
assert(LINUX_SETUP.logScroll == heldScroll, "release changed scroll unexpectedly")
print("PASS")
"""
    _run_lua(program)
