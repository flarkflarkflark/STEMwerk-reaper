"""Stage K-R3 patch 65: behavioral test adequacy for patches 63 (model identity) and 64 (scrollbars).

Test-only slice. Each test here exists because an independent reviewer's mutant of the
production code survived the patch 63/64 suites (see the patch 65 report for the
mutant-by-mutant matrix). Assertion messages carry a "K65:<behavior>" tag so the mutation
driver can prove that a mutant is detected for the intended behavioral reason (and not by
a syntax error, a broken fixture or an unrelated assertion).

Covered behaviors:
- real worker log lines (recorded AMD logs) -> parser -> single/job state -> rendered identity
- observed-model state is reset between operations (single-track and queue job)
- per-job model independence, stage-transition identity, hover hit regions
- scrollbar press/drag never activates Cancel / art advance / buttons; tooltips cleared while dragging
- region ownership of the wheel (Help, Component Setup inner panel vs outer page)
- keyboard scrolling in Help, Diagnostics stick-to-bottom, Linux console button guard
- shared controller contract: reversed mode, stuck-drag reset, clamping
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

try:  # package import (tests/__init__.py exists)
    from .test_stage_k_r3_63_active_model_info import _build_render_harness
    from .test_stage_k_r3_64_scrollbars import _build_main_window_harness, _extract_lua_function
except ImportError:  # pragma: no cover - direct execution
    from test_stage_k_r3_63_active_model_info import _build_render_harness
    from test_stage_k_r3_64_scrollbars import _build_main_window_harness, _extract_lua_function

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")
INTERNAL = ROOT / "scripts/reaper/_internal"
MAIN_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
UI_DRAW_LUA = INTERNAL / "STEMwerk_UI_Draw.lua"
UI_WINDOW_LUA = INTERNAL / "STEMwerk_UI_Window.lua"
PROGRESS_LUA = INTERNAL / "STEMwerk_Progress_Render.lua"
WORKFLOW_LUA = INTERNAL / "STEMwerk_Workflow.lua"
SETUP_COMP_LUA = INTERNAL / "STEMwerk_Setup_Components.lua"
SETUP_INT_LUA = INTERNAL / "STEMwerk_Setup_Internal.lua"
FIXTURES = ROOT / "tests/fixtures/amd_rocm_logs"

pytestmark = pytest.mark.skipif(LUA is None, reason="Lua interpreter unavailable")


def _run(program: str) -> str:
    proc = subprocess.run([LUA, "-"], input=program, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0 and proc.stdout.strip().endswith("PASS"), (
        f"Lua failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout.strip()


# ---------------------------------------------------------------------------
# Shared controller contract (UI_Draw.handleVerticalScrollbar)
# ---------------------------------------------------------------------------

_CONTROLLER_PREFIX = f"""
gfx = {{ set = function() end, rect = function() end }}
local UI = dofile([[{UI_DRAW_LUA}]])
local function sb(o)
    o.track = o.track or {{ x = 100, y = 0, w = 6, h = 100 }}
    o.maxScroll = o.maxScroll or 100
    o.contentRatio = o.contentRatio or 0.2
    o.thumbMinH = o.thumbMinH or 8
    o.pageStep = o.pageStep or 30
    o.mx = o.mx or -1
    o.my = o.my or -1
    return UI.handleVerticalScrollbar(o)
end
"""


def test_controller_reversed_mode_page_click_and_drag_direction():
    _run(_CONTROLLER_PREFIX + r"""
-- reversed (bottom-origin): scroll 0 puts the thumb at the BOTTOM of the track
local state = { dragging = false, dragOffset = 0 }
local s, g = sb{ state = state, scroll = 0, reversed = true }
assert(g.thumbY == 80, "K65:reversed-thumb-at-bottom got " .. tostring(g and g.thumbY))
-- press above the thumb: toward larger scroll (older content) in reversed mode
s = sb{ state = state, scroll = 0, reversed = true, mx = 103, my = 10, mouseDown = true, wasMouseDown = false }
assert(s == 30, "K65:reversed-page-click-direction expected 30 got " .. tostring(s))
-- reversed drag: grab bottom thumb, drag to top => max scroll
state = { dragging = false, dragOffset = 0 }
sb{ state = state, scroll = 0, reversed = true, mx = 103, my = 90, mouseDown = true, wasMouseDown = false }
assert(state.dragging, "K65:reversed-drag-engaged")
s = sb{ state = state, scroll = 0, reversed = true, mx = 40, my = 0, mouseDown = true, wasMouseDown = true }
assert(s == 100, "K65:reversed-drag-fraction expected 100 got " .. tostring(s))
-- non-reversed control: same drag to the top = 0
state = { dragging = false, dragOffset = 0 }
sb{ state = state, scroll = 50, mx = 103, my = 50, mouseDown = true, wasMouseDown = false }
s = sb{ state = state, scroll = 50, mx = 40, my = 0, mouseDown = true, wasMouseDown = true }
assert(s == 0, "K65:forward-drag-top expected 0 got " .. tostring(s))
print("PASS")
""")


def test_controller_drag_state_cleared_without_overflow_and_wheel_clamped():
    _run(_CONTROLLER_PREFIX + r"""
local state = { dragging = true, dragOffset = 7 }
local s, g, active = sb{ state = state, scroll = 5, maxScroll = 0 }
assert(s == 0 and g == nil and active == false, "K65:no-overflow-result")
assert(state.dragging == false and state.dragOffset == 0, "K65:stuck-drag-cleared-when-content-fits")
-- wheel is clamped to [0, max] and ignored when not hovering / while dragging
local st2 = { dragging = false, dragOffset = 0 }
local s2 = sb{ state = st2, scroll = 90, wheelHover = true, wheelDelta = 500 }
assert(s2 == 100, "K65:wheel-clamp-max got " .. tostring(s2))
s2 = sb{ state = st2, scroll = 10, wheelHover = true, wheelDelta = -500 }
assert(s2 == 0, "K65:wheel-clamp-min got " .. tostring(s2))
s2 = sb{ state = st2, scroll = 10, wheelHover = false, wheelDelta = 40 }
assert(s2 == 10, "K65:wheel-ignored-outside-region got " .. tostring(s2))
-- a press that begins OUTSIDE the track and drifts into it never grabs/pages
local st3 = { dragging = false, dragOffset = 0 }
local s3 = sb{ state = st3, scroll = 10, mx = 103, my = 90, mouseDown = true, wasMouseDown = true }
assert(s3 == 10 and not st3.dragging, "K65:drag-from-outside-does-not-capture")
print("PASS")
""")


# ---------------------------------------------------------------------------
# Patch 63: real worker log lines -> parser -> state -> rendered identity
# ---------------------------------------------------------------------------

def _fx(name: str) -> str:
    path = FIXTURES / name
    assert path.is_file(), path
    return str(path)


def test_real_amd_worker_logs_are_parsed_and_propagated_to_single_and_job_state():
    body = r"""
local FX = { normal = "@@NORMAL@@", direct = "@@DIRECT@@", split = "@@SPLIT@@" }
-- parser on recorded real worker output (no pre-populated fields)
local n = parseRuntimeMetadataFromLogFile(FX.normal, 0)
assert(n.modelName == "htdemucs" and n.modelId == nil, "K65:parse-model_name got " .. tostring(n.modelName))
local d = parseRuntimeMetadataFromLogFile(FX.direct, 0)
assert(d.modelId == "MDX23C-DrumSep-aufr33-jarredou.ckpt" and d.modelName == nil, "K65:parse-model_id got " .. tostring(d.modelId))
local k = parseRuntimeMetadataFromLogFile(FX.split, 0)
assert(k.modelId == "MDX23C-DrumSep-aufr33-jarredou.ckpt" and k.modelName == nil, "K65:parse-model_id-kit-split")
-- the live poller only reads the first 400 lines: the recorded lines must be inside that window
local live = parseRuntimeMetadataFromLogFile(FX.split, 400)
assert(live.modelId == k.modelId, "K65:parse-within-live-window")

-- single-track propagation through the production refresh path
progressState.logFile = FX.normal
progressState._observedModel = nil
progressState._deviceInfoLastAt = nil
assert(refreshProgressRuntimeMetadataFromLogFile(true), "K65:refresh-ran")
assert(progressState._observedModel == "htdemucs", "K65:single-state-from-model_name got " .. tostring(progressState._observedModel))
progressState.logFile = FX.split
refreshProgressRuntimeMetadataFromLogFile(true)
assert(progressState._observedModel == "MDX23C-DrumSep-aufr33-jarredou.ckpt", "K65:single-state-from-model_id")

-- queue-job propagation through the production per-job path; jobs are independent
local jobA = { logFile = FX.normal, workflowMode = "stems" }
local jobB = { logFile = FX.direct, workflowMode = "drumkit" }
local jobC = { logFile = "/nonexistent/none.log", workflowMode = "stems" }
updateMultiTrackJobRuntimeMetadata(jobA, true)
updateMultiTrackJobRuntimeMetadata(jobB, true)
updateMultiTrackJobRuntimeMetadata(jobC, true)
assert(jobA.observedModel == "htdemucs", "K65:job-state-from-model_name got " .. tostring(jobA.observedModel))
assert(jobB.observedModel == "MDX23C-DrumSep-aufr33-jarredou.ckpt", "K65:job-state-from-model_id")
assert(jobC.observedModel == nil, "K65:job-state-independent-when-missing")
-- a later poll with an empty/unreadable log keeps the last observed value (no flicker to nil)
jobA.logFile = "/nonexistent/none.log"
updateMultiTrackJobRuntimeMetadata(jobA, false)
assert(jobA.observedModel == "htdemucs", "K65:job-state-kept-when-log-unreadable")
""".replace("@@NORMAL@@", _fx("normal_stems_cpu.log")).replace("@@DIRECT@@", _fx("direct_kit_gpu_rocm.log")).replace("@@SPLIT@@", _fx("kit_split_cpu_via_rocm.log"))
    _run(_build_render_harness(body))


def test_model_identity_follows_stage_with_real_log_and_plus_workflows_derive_from_stage():
    body = r"""
local FX = "@@SPLIT@@"
progressState.logFile = FX
progressState._observedModel = nil
progressState._deviceInfoLastAt = nil
refreshProgressRuntimeMetadataFromLogFile(true)
local obs = progressState._observedModel
assert(obs == "MDX23C-DrumSep-aufr33-jarredou.ckpt", "K65:kit-split-observed-from-log")
local R = UI_PROGRESS.resolveActiveModelInfo
local function info(o)
    o.trFn = trSafeValue
    o.workflowMode, o.workflowSource = "drumkit", "dks_extract"
    o.configuredModel, o.requestedStage2Model = "htdemucs_ft", DKS_WORKFLOW.DIRECT_DKS_MODEL
    o.observedModel, o.started = obs, true
    return R(o)
end
-- the pre-flight model_id line (present from startup) must not leak DrumSep into stage 1.
-- K-R3.08 status model: a worker-printed identifier is only "reported" (it is printed BEFORE the model loads);
-- "active" requires measured work progress (a counter) for the stage.
local s1 = info{ stageIndex = 1, rawStage = "Stage 1/2 - Extracting drums: Demucs segments 3/5" }
assert(s1.label == "htdemucs_ft" and s1.state == "reported", "K65:stage1-shows-stage1-model got " .. tostring(s1.label) .. "/" .. tostring(s1.state))
local s1c = info{ stageIndex = 1, rawStage = "Stage 1/2 - Extracting drums: Demucs segments 3/5", counter = UI_PROGRESS.parseWorkCounter("Demucs segments 3/5 pass 1/1 (pass-local)") }
assert(s1c.label == "htdemucs_ft" and s1c.state == "active", "K65:stage1-with-counter-is-active")
local s2 = info{ stageIndex = 2, rawStage = "DrumSep batches 12/59" }
assert(s2.label == "DrumSep" and s2.full == "MDX23C-DrumSep-aufr33-jarredou.ckpt" and s2.state == "reported", "K65:stage2-shows-drumsep-model")
local s2c = info{ stageIndex = 2, rawStage = "DrumSep batches 12/59", counter = UI_PROGRESS.parseWorkCounter("DrumSep batches 12/59") }
assert(s2c.label == "DrumSep" and s2c.state == "active", "K65:stage2-with-counter-is-active")
local s2l = info{ stageIndex = 2, rawStage = "Loading drum model..." }
assert(s2l.state == "loading" and s2l.tooltip:find("Loading model", 1, true), "K65:stage2-loading-is-loading-not-active")
local st = info{ rawStage = "Starting backend..." }
assert(st.label:find("→", 1, true) and st.state ~= "active", "K65:startup-is-configured-not-active")
assert(not st.tooltip:find("Active model", 1, true), "K65:startup-tooltip-never-says-active")
local done = info{ done = true, rawStage = "Complete" }
assert(done.label:find("htdemucs_ft", 1, true), "K65:done-label")
local queued = R{ workflowMode = "drumkit", workflowSource = "dks_extract", configuredModel = "htdemucs_ft", requestedStage2Model = DKS_WORKFLOW.DIRECT_DKS_MODEL, started = false, trFn = trSafeValue }
assert(queued.state == "configured", "K65:queued-not-started-is-configured")

-- Normal workflow: the observed model line wins over the configured model
local n = R{ workflowMode = "stems", workflowSource = "normal", configuredModel = "htdemucs", observedModel = "htdemucs_ft", started = true, rawStage = "Separating", trFn = trSafeValue }
assert(n.label == "htdemucs_ft" and n.state == "reported", "K65:normal-observed-wins")
local n0 = R{ workflowMode = "stems", workflowSource = "normal", configuredModel = "htdemucs", started = true, rawStage = "Starting backend...", trFn = trSafeValue }
assert(n0.label == "htdemucs" and n0.state == "configured", "K65:normal-without-model-line-is-configured")

-- Vocals HQ / Vocal De-Reverb workers emit no model_id/model_name: identity derives from workflow/stage only
for _, wf in ipairs({ "vocals_hq", "vocal_dereverb" }) do
    progressState.logFile = "/nonexistent/none.log"
    progressState._observedModel = nil
end
local v1 = R{ workflowMode = "vocal_dereverb", workflowSource = "normal", started = true, stageIndex = 1, rawStage = "Stage 1/2 - Vocals", trFn = trSafeValue }
local v2 = R{ workflowMode = "vocal_dereverb", workflowSource = "normal", started = true, stageIndex = 2, rawStage = "Stage 2/2 - De-Reverb", trFn = trSafeValue }
assert(v1.label:find("ViperX", 1, true) and not v1.label:find("FoxJoy", 1, true), "K65:vdr-stage1-viperx")
assert(v2.label:find("FoxJoy", 1, true) and not v2.label:find("ViperX", 1, true), "K65:vdr-stage2-foxjoy")
local hq = R{ workflowMode = "vocals_hq", workflowSource = "normal", started = true, rawStage = "Starting backend...", trFn = trSafeValue }
assert(hq.label:find("ViperX", 1, true) and hq.state == "configured", "K65:vocals-hq-configured-until-progress")
""".replace("@@SPLIT@@", _fx("kit_split_cpu_via_rocm.log"))
    _run(_build_render_harness(body))


def test_per_job_hover_tooltips_show_each_jobs_own_observed_model():
    body = r"""
local FXA, FXB = "@@NORMAL@@", "@@DIRECT@@"
local function job(i, log, mode, source, model)
    return { index = i, trackName = "Track " .. i, audioDuration = 10, startTime = 9900, done = false,
        workflowMode = mode, workflowSource = source, model = model, logFile = log, rawStage = "Separating",
        stage = "Separating", rawPercent = 40, percent = 40 }
end
multiTrackQueue = { active = true, workflowMode = "stems", workflowSource = "normal", jobs = {
    job(1, FXA, "stems", "normal", "htdemucs_ft"),
    job(2, FXB, "drumkit", "dks_direct", "htdemucs"),
}, globalStartTime = 9900, elapsedStartedAt = 90 }
for _, j in ipairs(multiTrackQueue.jobs) do updateMultiTrackJobRuntimeMetadata(j, true) end
assert(multiTrackQueue.jobs[1].observedModel == "htdemucs" and multiTrackQueue.jobs[2].observedModel == "MDX23C-DrumSep-aufr33-jarredou.ckpt", "K65:jobs-have-own-observed-models")
local items = renderMulti(1, 1)
local labels = {}
for _, it in ipairs(items) do
    if it.s == "htdemucs" or it.s == "DrumSep" then labels[#labels + 1] = it end
end
assert(#labels == 2, "K65:two-labels-visible got " .. #labels)
table.sort(labels, function(a, b) return a.y < b.y end)
local _, tips1 = renderMulti(labels[1].x + labels[1].w / 2, labels[1].y + 3)
assert(#tips1 == 1 and tips1[1]:find("Reported model: htdemucs - Fastest", 1, true), "K65:job1-tooltip-is-its-own-model got " .. tostring(tips1[1]))
local _, tips2 = renderMulti(labels[2].x + labels[2].w / 2, labels[2].y + 3)
assert(#tips2 == 1 and tips2[1]:find("MDX23C-DrumSep-aufr33-jarredou.ckpt", 1, true) and not tips2[1]:find("htdemucs", 1, true), "K65:job2-tooltip-is-its-own-model got " .. tostring(tips2[1]))
""".replace("@@NORMAL@@", _fx("normal_stems_cpu.log")).replace("@@DIRECT@@", _fx("direct_kit_gpu_rocm.log"))
    _run(_build_render_harness(body))


def test_model_label_hit_region_hidden_label_rectangle_and_preference():
    body = r"""
local info = UI_PROGRESS.resolveActiveModelInfo{ workflowMode = "stems", workflowSource = "normal", configuredModel = "htdemucs", observedModel = "htdemucs", started = true, trFn = trSafeValue }
local function draw(o)
    o.info = info; o.xRight = o.xRight or 400; o.y = o.y or 100; o.maxW = o.maxW or 300; o.fontSize = 10
    drawnItems = {}
    return UI_PROGRESS.drawRightAlignedModelLabel(o)
end
local w = gfx.measurestr("htdemucs")
local left = 400 - w
-- inside the label rectangle: tooltip
local tip = draw{ mx = left + 2, my = 103 }
assert(tip and tip:find("Reported model", 1, true), "K65:hit-inside-label")
-- same row but LEFT of the label (e.g. over the progress bar start / counters): no tooltip
assert(draw{ mx = left - 6, my = 103 } == nil, "K65:hit-left-of-label-no-tooltip")
-- right of the label and above/below: no tooltip
assert(draw{ mx = 400 + 6, my = 103 } == nil, "K65:hit-right-of-label-no-tooltip")
assert(draw{ mx = left + 2, my = 95 } == nil, "K65:hit-above-label-no-tooltip")
assert(draw{ mx = left + 2, my = 130 } == nil, "K65:hit-below-label-no-tooltip")
-- preference handling
SETTINGS.tooltips = false
assert(draw{ mx = left + 2, my = 103 } == nil, "K65:tooltips-off-no-tooltip")
SETTINGS.tooltips = true
-- existing tooltip text is passed through when the pointer is elsewhere
local passthru = draw{ mx = 5, my = 5, tooltipText = "other" }
assert(passthru == "other", "K65:existing-tooltip-preserved")

-- hidden label: whole hit rectangle (the progress bar) owns the tooltip, nothing is drawn
local hr = { x = 120, y = 90, w = 280, h = 14 }
local t1 = draw{ hideLabel = true, hitRect = hr, mx = 130, my = 95 }
assert(t1 and t1:find("Reported model", 1, true), "K65:hidden-label-bar-hover-shows-tooltip")
assert(#drawnItems == 0, "K65:hidden-label-not-drawn")
assert(draw{ hideLabel = true, hitRect = hr, mx = 130, my = 120 } == nil, "K65:hidden-label-outside-bar-no-tooltip")
-- hidden label with a pointer that WOULD hit the (undrawn) label rectangle but is outside the bar
assert(draw{ hideLabel = true, hitRect = hr, mx = 399, my = 117 } == nil, "K65:hidden-label-does-not-use-label-rectangle")
-- hidden label without a hit rectangle never produces a tooltip
assert(draw{ hideLabel = true, mx = 130, my = 95 } == nil, "K65:hidden-label-needs-hit-rect")
"""
    _run(_build_render_harness(body))


def test_model_label_is_truncated_unicode_safely_to_the_available_width():
    body = r"""
local info = UI_PROGRESS.resolveActiveModelInfo{ workflowMode = "vocal_dereverb", workflowSource = "normal", started = true, rawStage = "Starting backend...", trFn = trSafeValue }
assert(info.label:find("→", 1, true), "K65:scenario-label-has-unicode-arrow")
local function draw(maxW)
    drawnItems = {}
    UI_PROGRESS.drawRightAlignedModelLabel{ info = info, xRight = 400, y = 100, maxW = maxW, fontSize = 10, mx = -1, my = -1 }
    return drawnItems[1]
end
local full = draw(1000)
assert(full and full.s == info.label, "K65:label-not-truncated-when-it-fits")
local narrow = draw(60)
assert(narrow and narrow.s ~= info.label, "K65:label-truncated-when-narrow")
assert(narrow.w <= 60, "K65:truncated-label-fits-width got " .. tostring(narrow.w))
assert(utf8.len(narrow.s) ~= nil, "K65:truncated-label-is-valid-utf8")
assert(narrow.s:sub(-3) == "…", "K65:truncated-label-has-ellipsis")
assert(narrow.x + narrow.w <= 400 + 0.5, "K65:truncated-label-right-aligned")
"""
    _run(_build_render_harness(body))


def _workflow_program(body: str) -> str:
    return f"""
OS = "Linux"; PATH_SEP = "/"; PYTHON_PATH = "python3"; SEPARATOR_SCRIPT = "/nonexistent/sep.py"
function debugLog() end
SW_LOG = {{ getLogPath = function() return "" end, logExecResult = function() end, writeExitCode = function() end }}
SW_TIMING = {{ mark = function() end, beginJob = function() end }}
SETTINGS = {{ model = "htdemucs", device = "auto" }}
dofile([[{WORKFLOW_LUA}]])
local outDir = os.tmpname(); os.remove(outDir); os.execute("mkdir -p '" .. outDir .. "'")
{body}
os.execute("rm -rf '" .. outDir .. "'")
print("PASS")
"""


def test_single_track_start_resets_observed_model_between_operations():
    _run(_workflow_program(r"""
local ps = { _observedModel = "htdemucs_6s", stage = "old", stageIndex = 2, rawStage = "DrumSep batches 1/9" }
WORKFLOW.configure({ progressState = ps, T = function(k) return k end, refreshPythonPathFromExtState = function() end })
-- operation 2 starts (input missing -> returns right after the state initialisation)
WORKFLOW.startSeparationProcess("/nonexistent/in.wav", outDir, "htdemucs", nil, nil)
assert(ps._observedModel == nil, "K65:single-start-resets-observed-model got " .. tostring(ps._observedModel))
assert(ps.stageIndex == nil and ps.rawStage == nil, "K65:single-start-resets-stage-state")
-- queue launches use a private state and must not touch the single-track state
ps._observedModel = "keep"
WORKFLOW.startSeparationProcess("/nonexistent/in.wav", outDir, "htdemucs", nil, { index = 3, jobId = "item_3" })
assert(ps._observedModel == "keep", "K65:queue-start-does-not-touch-single-state")
"""))


def test_queue_job_start_resets_observed_model_between_operations():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    start = main_src.index("_sep.startSeparationProcessForJob = function(job, segmentSize)")
    end = main_src.index("\nend\n", start) + 5
    # the function body ends at its first column-0 'end'
    fn = main_src[start:end]
    assert subprocess.run(["luac5.4", "-p", "-"], input=fn, capture_output=True, text=True).returncode == 0
    _run(f"""
OS = "Linux"; PATH_SEP = "/"; PYTHON_PATH = "python3"; SEPARATOR_SCRIPT = "/nonexistent/sep.py"
_sep = {{}}
WORKFLOW = {{ quotePosixShellArg = function(s) return "'" .. tostring(s) .. "'" end }}
function debugLog() end
function fileExists() return false end
function getTrustedWindowsRuntimeState() end
function applyTrustedWindowsRuntimeState() end
function T(k) return k end
SETTINGS = {{ model = "htdemucs", device = "auto" }}
SW_LOG = {{ getLogPath = function() return "" end, logExecResult = function() end, writeExitCode = function() end }}
SW_TIMING = {{ beginJob = function() end }}
multiTrackQueue = {{ sequentialMode = false }}
progressState = {{}}
{fn}
local dir = os.tmpname(); os.remove(dir); os.execute("mkdir -p '" .. dir .. "'")
local jobA = {{ index = 1, trackName = "A", trackDir = dir, inputFile = "/nonexistent/a.wav", observedModel = "htdemucs_6s", stageIndex = 2, rawStage = "x" }}
local jobB = {{ index = 2, trackName = "B", trackDir = dir, inputFile = "/nonexistent/b.wav", observedModel = "MDX23C-DrumSep-aufr33-jarredou.ckpt" }}
_sep.startSeparationProcessForJob(jobA, 25)
assert(jobA.observedModel == nil, "K65:job-start-resets-observed-model got " .. tostring(jobA.observedModel))
assert(jobA.stageIndex == nil and jobA.rawStage == nil, "K65:job-start-resets-stage-state")
-- starting job A must not alter job B (independence)
assert(jobB.observedModel == "MDX23C-DrumSep-aufr33-jarredou.ckpt", "K65:job-start-independent-of-other-jobs")
os.execute("rm -rf '" .. dir .. "'")
print("PASS")
""")


# ---------------------------------------------------------------------------
# Patch 64: Multi-Track scrollbar interaction safety (actual draw-function return value)
# ---------------------------------------------------------------------------

_MT_HELPERS = r"""
local function makeJobs(n)
    local jobs = {}
    for i = 1, n do
        jobs[i] = {
            index = i, trackName = string.format("Track %02d", i), audioDuration = 10 + i,
            startTime = 9900 + i, done = false, workflowMode = "drumkit", workflowSource = "dks_extract",
            model = "htdemucs_ft", stageIndex = 1, rawStage = "Stage 1/2 - Extracting drums: Demucs segments 2/5 pass 1/1 (pass-local)",
            stage = "Stage 1/2 - Extracting drums: Demucs segments 2/5 pass 1/1 (pass-local)",
            counter = UI_PROGRESS.parseWorkCounter("Demucs segments 2/5 pass 1/1 (pass-local)"),
        }
    end
    return jobs
end
local function setup(n, w, h)
    gfx.w, gfx.h = w, h
    gfx.mouse_cap, gfx.mouse_wheel = 0, 0
    multiTrackQueue = { active = true, workflowMode = "drumkit", workflowSource = "dks_extract", jobs = makeJobs(n), globalStartTime = 9900, elapsedStartedAt = 90 }
    return renderMT(1, 1, 0, 0)
end
local function findText(items, s) for _, it in ipairs(items) do if it.s == s then return it end end end
local function findThumb(rects, w)
    local best
    for _, r in ipairs(rects) do
        if r.w <= 6 and r.h >= 12 and r.x > w * 0.85 and r.h < gfx.h * 0.7 then
            if not best or r.h < best.h then best = r end
        end
    end
    return best
end
"""


# K-R3.09: the viewport now ends above Cancel at every usable size, so the scroll track can only reach Cancel height in
# extremely small windows (the viewport keeps at least one bar). The guard is still required there.
@pytest.mark.parametrize("size", [(420, 160), (360, 165)])
def test_multitrack_scroll_track_press_at_cancel_height_never_cancels(size):
    w, h = size
    body = _MT_HELPERS + f"""
local items = setup(16, {w}, {h})
local cancel = findText(items, "Cancel")
assert(cancel, "K65:cancel-button-present")
local thumb
for _, r in ipairs(drawnRects) do if r.w <= 8 and r.h >= 3 and r.x > {w} * 0.85 and (not thumb or r.h > thumb.h) then thumb = r end end
assert(thumb, "K65:scroll-thumb-present")
local cy = math.floor(cancel.y + cancel.h / 2)
local tx = math.floor(thumb.x + thumb.w / 2)
-- the scroll track overlaps the Cancel button's height and column only in these extremely small windows
assert(cy >= thumb.y and cy <= thumb.y + thumb.h, "K65:scenario-track-at-cancel-height")
renderMT(tx, cy, 0, 0)  -- hover, button up
local _, _, _, cancelled = renderMT(tx, cy, 1, 0)  -- press edge on the scroll track
assert(not cancelled, "K65:cancel-not-activated-by-scroll-track-press")
local _, _, _, cancelledHeld = renderMT(tx, cy, 1, 0)
assert(not cancelledHeld, "K65:cancel-not-activated-while-held")
local _, _, _, cancelledRel = renderMT(tx, cy, 0, 0)
assert(not cancelledRel, "K65:cancel-not-activated-on-release-frame")
-- POSITIVE CONTROL: a deliberate click directly on Cancel still cancels
setup(16, {w}, {h})
local px, py = math.floor(cancel.x + cancel.w / 2), cy
renderMT(px, py, 0, 0)
local _, _, _, cancelledDirect = renderMT(px, py, 1, 0)
assert(cancelledDirect == "cancel", "K65:direct-cancel-click-still-works got " .. tostring(cancelledDirect))
"""
    _run(_build_main_window_harness(body))


def test_multitrack_scroll_press_does_not_regenerate_art_and_clears_tooltips_while_dragging():
    body = r"""
-- use the REAL art-advance state machine: art is regenerated on a background click release
UI_Window = dofile([[@@UIWIN@@]])
local artRegens = 0
function generateNewArt() artRegens = artRegens + 1 end
""".replace("@@UIWIN@@", str(UI_WINDOW_LUA)) + _MT_HELPERS + r"""
local items = setup(16, 840, 600)
local thumb = findThumb(drawnRects, 840)
assert(thumb, "K65:scroll-thumb-present")
-- K-R3.08: the model label is visible beneath every bar; hovering the label shows the model tooltip
local lab
for _, it in ipairs(items) do if it.s == "htdemucs_ft" then lab = it; break end end
assert(lab, "K65:row1-model-label-visible")
local rowY = math.floor(lab.y + lab.h / 2)
local labX = math.floor(lab.x + lab.w / 2)
local _, _, tips = renderMT(labX, rowY, 0, 0)
assert(#tips == 1 and tips[1]:find(" model: ", 1, true), "K65:bar-hover-shows-model-tooltip got " .. tostring(tips[1]))
-- POSITIVE CONTROL: a click on the plain background still regenerates the art on release
renderMT(10, 10, 0, 0)
renderMT(10, 10, 1, 0)
renderMT(10, 10, 0, 0)
assert(artRegens == 1, "K65:background-click-still-regenerates-art got " .. artRegens)
-- press the thumb, drag over the first bar while holding, release over the bar
local tx, ty = math.floor(thumb.x + thumb.w / 2), math.floor(thumb.y + 4)
renderMT(tx, ty, 0, 0)
renderMT(tx, ty, 1, 0)
assert(multiTrackQueue.listScrollDragging == true, "K65:thumb-press-engages-drag")
local _, _, dragTips = renderMT(labX, rowY, 1, 0)
assert(#dragTips == 0, "K65:no-stale-tooltip-while-dragging got " .. tostring(dragTips[1]))
renderMT(labX, rowY, 1, 0)
local _, _, relTips = renderMT(labX, rowY, 0, 0)
assert(multiTrackQueue.listScrollDragging == false, "K65:release-ends-drag")
assert(#relTips == 1, "K65:tooltip-returns-after-release")
assert(artRegens == 1, "K65:scroll-press-not-forwarded-to-art-advance (art regenerated by scrollbar interaction: " .. artRegens .. ")")
"""
    _run(_build_main_window_harness(body))


# ---------------------------------------------------------------------------
# Patch 64: Result window drag must not advance art; Native Help wheel scope + keyboard
# ---------------------------------------------------------------------------

def test_result_window_scrollbar_drag_does_not_regenerate_art_or_activate_buttons():
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    draw_result = _extract_lua_function(main_src, "drawResultWindow()")
    body = r"""
UI_TOKENS = { result = {} }
UI_Window = dofile([[@@UIWIN@@]])
local artRegens = 0
function generateNewArt() artRegens = artRegens + 1 end
THEME.button = {0.25, 0.25, 0.25}; THEME.buttonPrimary = {0.3, 0.5, 0.3}; THEME.buttonHover = {0.4, 0.4, 0.4}; THEME.accent = {0.3, 0.7, 0.9}
function drawResultWindowControls() end
function renderResultTitleArea() end
function getCompleteWindowTitle() return "t" end
function PS_dummy() end
for i = 1, 60 do resultMsgLines[i] = "Result detail line #" .. i .. " verifying complete window scroll" end
""".replace("@@UIWIN@@", str(UI_WINDOW_LUA)) + draw_result + r"""
gfx.w, gfx.h = 640, 420
resultWindowState = { messageScroll = 0, selectedStems = STEMS, focus = 1, wasMouseDown = false, msgBoxWasDown = false }
local function frame(mx, my, cap)
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = mx, my, cap
    drawnRects = {}
    return drawResultWindow()
end
local a = frame(1, 1, 0)
assert(a == false or a == nil, "K65:idle-frame-keeps-window-open")
-- POSITIVE CONTROL: a click on the plain art background regenerates the art on release
frame(1, 1, 1)
frame(1, 1, 0)
assert(artRegens == 1, "K65:background-click-still-regenerates-art got " .. artRegens)
local thumb
for _, r in ipairs(drawnRects) do if r.w <= 5 and r.h >= 8 and r.h < 200 and r.x > 500 then thumb = r end end
assert(thumb, "K65:result-thumb-present")
local tx, ty = math.floor(thumb.x + thumb.w / 2), math.floor(thumb.y + 2)
frame(tx, ty, 0)
local act = frame(tx, ty, 1)
assert(resultWindowState.msgScrollDrag.dragging == true, "K65:result-thumb-press-engages-drag")
-- drag over the button row (bottom centre) while holding, then release there
local act2 = frame(260, 383, 1)
assert(artRegens == 1, "K65:result-drag-not-forwarded-to-art-advance")
assert(not act2, "K65:result-drag-over-buttons-no-action got " .. tostring(act2))
assert(resultWindowState.messageScroll > 0, "K65:result-drag-scrolls")
local act3 = frame(260, 383, 0)
assert(not act3, "K65:result-release-over-buttons-no-action got " .. tostring(act3))
assert(resultWindowState.msgScrollDrag.dragging == false, "K65:result-release-ends-drag")
assert(artRegens == 1, "K65:result-drag-release-does-not-regenerate-art got " .. artRegens)
-- positive control: an actual press on a button still returns its action
frame(260, 383, 0)
local direct = frame(260, 383, 1)
assert(direct == "back" or direct == "dismiss", "K65:result-direct-button-click-still-works got " .. tostring(direct))
"""
    _run(_build_main_window_harness(body))


_HELP_PREFIX = f"""
local drawnRects = {{}}
local keyQueue = {{}}
gfx = {{
    w = 600, h = 340, x = 0, y = 0, texth = 16,
    mouse_x = 300, mouse_y = 200, mouse_cap = 0, mouse_wheel = 0,
    setfont = function(_, _, sz) gfx.texth = math.max(10, math.floor((sz or 14) * 1.2 + 0.5)) end,
    set = function() end,
    rect = function(x, y, w, h, f) drawnRects[#drawnRects + 1] = {{ x = x, y = y, w = w, h = h, f = f }} end,
    line = function() end, circle = function() end,
    measurestr = function(s) return #tostring(s or "") * 8 end,
    getchar = function() return table.remove(keyQueue, 1) or 0 end,
    update = function() end,
    drawstr = function() end,
}}
SETTINGS = {{ darkMode = true, tooltips = true }}
UI_DRAW = dofile([[{UI_DRAW_LUA}]])
UI_CONTROLS = {{ drawUtilityControls = function() end }}
helpState = {{ currentTab = 5, scrollOffset = 0, targetScroll = 0, maxScroll = 0, clickAction = nil, mouseDown = false, wasMouseDown = false }}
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
{_extract_lua_function(MAIN_LUA.read_text(encoding="utf-8"), "drawUtilityNativeHelpWindow")}
local function frame(mx, my, cap, wheel, key)
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = mx, my, cap
    if wheel ~= nil then gfx.mouse_wheel = wheel end
    if key then keyQueue[#keyQueue + 1] = key end
    return drawUtilityNativeHelpWindow()
end
"""


def test_native_help_wheel_region_ownership_and_keyboard_scrolling():
    _run(_HELP_PREFIX + r"""
frame(300, 200, 0, 0)  -- baseline frame (sets the wheel baseline)
assert(helpState.nativeScroll == 0)
-- wheel over the TAB ROW / header must not scroll (region ownership), even with plenty of room to scroll
frame(300, 10, 0, -480)
assert((helpState.nativeScroll or 0) == 0, "K65:help-wheel-outside-content-ignored got " .. tostring(helpState.nativeScroll))
frame(300, 10, 0, 480)
assert((helpState.nativeScroll or 0) == 0, "K65:help-wheel-outside-content-ignored-up")
-- wheel over the content scrolls in the right direction
frame(300, 200, 0, -720)
local down = helpState.nativeScroll
assert(down > 0, "K65:help-wheel-down-over-content")
frame(300, 200, 0, -480)
assert(helpState.nativeScroll < down, "K65:help-wheel-up-over-content-direction got " .. tostring(helpState.nativeScroll))
-- keyboard: Down/Up (line), PageDown/PageUp (page) with clamping
helpState.nativeScroll = 0
frame(300, 200, 0, nil, 1685026670)   -- Down
local d1 = helpState.nativeScroll
assert(d1 > 0, "K65:help-key-down")
frame(300, 200, 0, nil, 30064)        -- Up
assert(helpState.nativeScroll < d1, "K65:help-key-up")
helpState.nativeScroll = 0
frame(300, 200, 0, nil, 1885824110)   -- PageDown
local p1 = helpState.nativeScroll
assert(p1 > 0, "K65:help-key-pagedown-scrolls got " .. tostring(p1))
frame(300, 200, 0, nil, 1885824110)
frame(300, 200, 0, nil, 1885824110)
frame(300, 200, 0, nil, 1885824110)
frame(300, 200, 0, nil, 1885824110)
frame(300, 200, 0, nil, 1885824110)
local maxS = helpState.nativeScroll
assert(maxS >= p1, "K65:help-key-pagedown-accumulates")
frame(300, 200, 0, nil, 1885824110)
assert(helpState.nativeScroll == maxS, "K65:help-key-pagedown-clamps-at-bottom")
frame(300, 200, 0, nil, 1885828464)   -- PageUp
assert(helpState.nativeScroll < maxS, "K65:help-key-pageup")
-- a press on the scroll track while the pointer is over the Back button region never closes the window
helpState.nativeScroll = 0
frame(300, 200, 0, 0)
local thumb
for _, r in ipairs(drawnRects) do if r.w >= 4 and r.w <= 8 and r.h >= 18 and r.h < 220 and r.x > 550 then thumb = r end end
assert(thumb, "K65:help-thumb-present")
drawnRects = {}
frame(thumb.x + 2, thumb.y + 4, 1, 0)
local rel = frame(300, 300, 1, 0)   -- drag over the Back button (bottom centre)
assert(rel == nil, "K65:help-drag-over-back-no-close got " .. tostring(rel))
local rel2 = frame(300, 300, 0, 0)  -- release over Back
assert(rel2 == nil, "K65:help-release-over-back-no-close got " .. tostring(rel2))
print("PASS")
""")


# ---------------------------------------------------------------------------
# Patch 64: Component Setup region ownership and Diagnostics stick-to-bottom
# ---------------------------------------------------------------------------

def _cs_program(body: str, internal_dir: str) -> str:
    return f"""
local frames, rects, deferQueue = {{}}, {{}}, {{}}
local closed = false
gfx = {{
    w = 700, h = 360, x = 0, y = 0, texth = 14,
    mouse_x = 10, mouse_y = 10, mouse_cap = 0, mouse_wheel = 0,
    setfont = function(_, _, sz) gfx.texth = math.max(9, math.floor((sz or 12) * 1.25 + 0.5)) end,
    set = function() end,
    rect = function(x, y, w, h, f) rects[#rects + 1] = {{ x = x, y = y, w = w, h = h, f = f }} end,
    line = function() end, circle = function() end,
    measurestr = function(s) return #tostring(s or "") * 7 end,
    init = function() end, quit = function() closed = true end, update = function() end,
    getchar = function() return 0 end, drawstr = function() end,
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
local longLines = {{}}
for i = 1, 60 do longLines[i] = "Diagnostic detail line #" .. i .. " with extra text for wrapping and overflow testing" end
local view = function() return {{
    backend = "rocm",
    hardware = {{ gpu = "AMD Radeon RX 9070", cpu = "AMD Ryzen 7 7840HS" }},
    components = {{ normal_stems = {{ installed = true, ready = true }}, drum_separation = {{ installed = false, ready = false }} }},
    readiness = {{ normal_stems = {{ cpu = "models_invalid", invalid = longLines }} }},
    plan = {{ download_bytes = 1000, model_bytes = 2000, steps = longLines }},
    storage_estimate = {{ model_storage_delta_bytes = 2000, cached_wheel_bytes = 500, disk_free_bytes = 50000000000 }},
}} end
local ctx = {{
    internalDir = [[{internal_dir}/]], version = "2.3.1.3", canApply = true, initialSource = "",
    text = function(k) if k == "components_normal_stems_benefits" then return table.concat(longLines, " ") end return k end,
    theme = function() return "classic" end, cycleTheme = function() end, toggleAppearance = function() end,
    color = function(_, fb) return fb or {{0.5, 0.5, 0.5}} end,
    defer = function(fn) deferQueue[#deferQueue + 1] = fn end,
    launch = function() return {{ ok = true, result = view() }} end,
    poll = function() return {{ ok = true, result = view() }}, nil, true end,
    close = function() closed = true end,
    registry = {{ components = {{
        {{ id = "normal_stems", required = true, labelKey = "comp_normal", sizeLabel = "100 MB" }},
        {{ id = "drum_separation", required = false, labelKey = "comp_drum" }},
    }} }},
    allowed = function() return true end,
    probe = view,
    onFrame = function(snap) frames[#frames + 1] = snap end,
}}
sc.open(ctx)
local function step(mx, my, cap, wheel)
    rects = {{}}
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = mx or gfx.mouse_x, my or gfx.mouse_y, cap or 0
    if wheel ~= nil then gfx.mouse_wheel = wheel end
    local fn = table.remove(deferQueue, 1)
    assert(fn, "expected deferred tick")
    fn()
    return frames[#frames]
end
local function target(f, id) for _, t in ipairs(f.targets or {{}}) do if t.id == id then return t end end end
{body}
print("PASS")
"""


def test_component_setup_wheel_ownership_inner_panel_vs_outer_page():
    _run(_cs_program(r"""
gfx.w, gfx.h = 700, 360
local f0 = step(10, 10, 0, 0)
assert(f0.pageMax > 0 and f0.panelMax > 0, "K65:scenario-both-scrollbars pageMax=" .. tostring(f0.pageMax) .. " panelMax=" .. tostring(f0.panelMax))
local overPanelY = math.floor((f0.documentTop + f0.documentBottom) / 2)
assert(f0.documentBottom > f0.documentTop + 4, "K65:scenario-panel-visible")
-- wheel over the INNER panel scrolls the panel and must NOT leak into the outer page
local f1 = step(300, overPanelY, 0, -240)
assert(f1.panelScroll > 0, "K65:inner-wheel-scrolls-panel")
assert(f1.pageScroll == 0, "K65:inner-wheel-does-not-leak-to-page got " .. tostring(f1.pageScroll))
-- wheel over the outer page (outside the panel) scrolls the page and not the panel
local panelBefore = f1.panelScroll
local f2 = step(20, f0.midTop + 8, 0, -720)
assert(f2.pageScroll > 0, "K65:outer-wheel-scrolls-page")
assert(f2.panelScroll == panelBefore, "K65:outer-wheel-does-not-scroll-panel")
-- wheel in the header (above the middle region) scrolls neither
local pg, pn = f2.pageScroll, f2.panelScroll
local f3 = step(20, 5, 0, -1200)
assert(f3.pageScroll == pg and f3.panelScroll == pn, "K65:header-wheel-ignored")
""", str(INTERNAL)))


def _diag_internal_dir() -> str:
    """A copy of the internal dir whose Setup_Model pre-seeds the Diagnostics log (80 lines)
    and exposes the live log so a test can append lines as a running operation would."""
    tmp = tempfile.mkdtemp(prefix="k65-internal-")
    dst = Path(tmp) / "i"
    shutil.copytree(INTERNAL, dst, ignore=shutil.ignore_patterns("__pycache__"))
    real = dst / "STEMwerk_Setup_Model_real.lua"
    (dst / "STEMwerk_Setup_Model.lua").rename(real)
    (dst / "STEMwerk_Setup_Model.lua").write_text(
        f'local m = dofile([[{real}]])\n'
        'local orig = m.newLog\n'
        'm.newLog = function(n)\n'
        '  local l = orig(n)\n'
        '  for i = 1, 80 do m.logPush(l, "detail", "seeded diagnostics line " .. i) end\n'
        '  K65_LOG, K65_PUSH = l, function(t) m.logPush(l, "detail", t) end\n'
        '  return l\n'
        'end\n'
        'return m\n',
        encoding="utf-8",
    )
    return str(dst)


def test_component_setup_diagnostics_stick_to_bottom_follows_only_while_at_bottom():
    internal = _diag_internal_dir()
    try:
        _run(_cs_program(r"""
gfx.w, gfx.h = 960, 640
local f0 = step(10, 10, 0, 0)
local diag = target(f0, "tab_diagnostics")
assert(diag, "K65:diagnostics-tab-present")
step(diag.x + diag.w / 2, diag.y + diag.h / 2, 1, 0)
local f1 = step(diag.x + diag.w / 2, diag.y + diag.h / 2, 0, 0)
assert(f1.viewMode == "diagnostics" and f1.panelMax > 0, "K65:diagnostics-scrollable")
assert(f1.panelScroll == f1.panelMax, "K65:diagnostics-opens-at-bottom")
local midY = math.floor((f1.documentTop + f1.documentBottom) / 2)
-- a new log line while at the bottom follows the tail
K65_PUSH("tail line A")
local f2 = step(10, 10, 0, 0)
assert(f2.panelMax > f1.panelMax and f2.panelScroll == f2.panelMax, "K65:diagnostics-follows-tail-at-bottom")
-- the user scrolls UP with the wheel: following stops
local f3 = step(300, midY, 0, 240)
assert(f3.panelScroll < f3.panelMax, "K65:diagnostics-wheel-up-leaves-bottom")
local held = f3.panelScroll
K65_PUSH("tail line B")
local f4 = step(10, 10, 0, 0)
assert(f4.panelMax > f3.panelMax and f4.panelScroll == held, "K65:diagnostics-does-not-snap-back-after-manual-scroll got " .. tostring(f4.panelScroll) .. " held " .. tostring(held))
-- scrolling back down to the bottom resumes following
local wv = 0
local f5
for _ = 1, 40 do wv = wv - 120; f5 = step(300, midY, 0, wv) end
assert(f5.panelScroll == f5.panelMax, "K65:diagnostics-wheel-down-reaches-bottom")
K65_PUSH("tail line C")
local f6 = step(10, 10, 0, 0)
assert(f6.panelScroll == f6.panelMax and f6.panelMax > f4.panelMax, "K65:diagnostics-resumes-follow-at-bottom")
""", internal))
    finally:
        shutil.rmtree(Path(internal).parent, ignore_errors=True)


def test_component_setup_scrollbar_press_over_overlapping_button_does_not_activate_it():
    """In a compact window the outer-page scrollbar hit zone touches the right-hand edge column of the
    Details buttons (one shared pixel column at 500x300). The press belongs to the scrollbar: the button must not fire."""
    _run(_cs_program(r"""
gfx.w, gfx.h = 500, 300
local f0 = step(10, 10, 0, 0)
assert(f0.pageMax > 0, "K65:scenario-page-scrollbar-present")
local det = target(f0, "details_normal_stems")
assert(det and f0.viewMode == "plan", "K65:scenario-details-button-present")
local th
for _, r in ipairs(rects) do if r.w >= 3 and r.w <= 9 and r.x > gfx.w - 12 and r.h >= 15 and (not th or r.h < th.h) then th = r end end
assert(th, "K65:scenario-page-thumb-present")
local zoneStart = th.x - math.floor(6 * f0.scale + 0.5)
local px = det.x + det.w                    -- last pixel column of the button == first column of the page-scrollbar hit zone
assert(px >= zoneStart and px >= det.x and px <= det.x + det.w, "K65:scenario-column-overlaps-button")
local py = math.floor(det.y + det.h / 2)
step(px, py, 0, 0)
local f1 = step(px, py, 1, 0)               -- press edge on the overlap
assert(f1.viewMode == "plan", "K65:setup-button-not-activated-by-scrollbar-press got " .. tostring(f1.viewMode))
local f2 = step(px, py, 0, 0)               -- release frame
assert(f2.viewMode == "plan" and not closed, "K65:setup-button-not-activated-on-release")
-- POSITIVE CONTROL: the same button pressed away from the scrollbar still opens the component details
-- (the page press scrolled the page, so re-locate the button first)
step(10, 5, 0, -100000)
local det2 = target(step(10, 5, 0, 0), "details_normal_stems")
local f2b = step(10, 5, 0, 0)
local wv = 0
for _ = 1, 30 do wv = wv + 120; f2b = step(20, f2b.midTop + 4, 0, wv) end   -- wheel up to the top of the page
det2 = target(f2b, "details_normal_stems")
assert(det2 and f2b.pageScroll == 0, "K65:scenario-page-back-at-top")
local cx, cy = math.floor(det2.x + det2.w / 3), math.floor(det2.y + det2.h / 2)
step(cx, cy, 0, 0)
step(cx, cy, 1, 0)
local f3 = step(cx, cy, 0, 0)
assert(f3.viewMode == "component", "K65:direct-details-click-still-works got " .. tostring(f3.viewMode))
""", str(INTERNAL)))


# ---------------------------------------------------------------------------
# Patch 64: Classic Setup console buttons must not fire during scrollbar interaction
# ---------------------------------------------------------------------------

def test_classic_setup_console_buttons_do_not_fire_during_scrollbar_interaction():
    src = SETUP_INT_LUA.read_text(encoding="utf-8")
    start = src.index("    gfx.update()\n    local prevCap = (LINUX_SETUP and LINUX_SETUP.lastMouseCap) or 0")
    end = src.index("    local key = gfx.getchar()", start)
    segment = src[start:end]
    program = f"""
gfx = {{ mouse_x = 0, mouse_y = 0, mouse_cap = 0, update = function() end, quit = function() end }}
OS = "Linux"
local function clamp(v, lo, hi) return math.max(lo, math.min(hi, v)) end
local function isMouseIn(x, y, w, h) return gfx.mouse_x >= x and gfx.mouse_x <= x + w and gfx.mouse_y >= y and gfx.mouse_y <= y + h end
local copied = 0
local function copyToClipboard() copied = copied + 1 end
local function openPath() end
local function openCapabilitiesPath() end
local function openActionList() end
local function runSupportBundleAction() end
local function runSetFfmpegPathAction() end
local function launchMainStemwerkScript() end
local function startLinuxSetup() end
local function startWindowsSetup() end
reaper = {{ defer = function() end }}
LINUX_SETUP = {{
    finalized = true,
    scrollbarRect = {{ x = 580, y = 100, w = 8, h = 200 }},
    totalLogLines = 80, visibleLogLines = 20, logScroll = 0, followTail = true,
    -- a button deliberately placed over the scrollbar track (compact console window)
    buttons = {{ {{ x = 560, y = 140, w = 60, h = 24, action = "copy_summary" }}, {{ x = 100, y = 240, w = 60, h = 24, action = "copy_log" }} }},
    summaryText = "s", logFile = "l",
}}
local function setLinuxLogScrollManual(target, total, visible)
    local maxS = math.max(0, total - visible)
    LINUX_SETUP.logScroll = clamp(target, 0, maxS)
    LINUX_SETUP.followTail = (LINUX_SETUP.logScroll == 0)
end
local function tick(mx, my, cap)
    gfx.mouse_x, gfx.mouse_y, gfx.mouse_cap = mx, my, cap
    local function seg()
        local state, logLines, pidAlive, pid
{segment}
    end
    seg()
end
-- press on the scroll track where a button overlaps it: the scrollbar owns the click
tick(584, 150, 0)
tick(584, 150, 1)
assert(copied == 0, "K65:console-button-not-fired-by-scrollbar-press copied=" .. copied)
assert(LINUX_SETUP.logScroll ~= 0, "K65:console-track-press-scrolled got " .. tostring(LINUX_SETUP.logScroll))
tick(584, 150, 0)
assert(copied == 0, "K65:console-button-not-fired-on-release")
-- grab the thumb and drag it away over the other button, then release there
LINUX_SETUP.logScroll = 0
LINUX_SETUP.lastMouseCap = 0
tick(584, 285, 0)
tick(584, 285, 1)
assert(LINUX_SETUP.logScrollDrag and LINUX_SETUP.logScrollDrag.dragging, "K65:console-thumb-press-engages-drag")
tick(120, 250, 1)
tick(120, 250, 0)
assert(copied == 0, "K65:console-drag-release-over-button-no-activation copied=" .. copied)
assert(LINUX_SETUP.logScrollDrag == nil, "K65:console-release-ends-drag")
-- positive control: a real press on a button away from the track still activates it
tick(120, 250, 0)
tick(120, 250, 1)
assert(copied == 1, "K65:console-direct-button-click-still-works copied=" .. copied)
print("PASS")
"""
    _run(program)
