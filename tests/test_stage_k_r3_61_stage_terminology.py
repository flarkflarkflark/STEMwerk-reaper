"""Stage K-R3 patch 61: processing-stage terminology is EN Stage, NL Fase, DE Stufe.

The shipped label functions run against the shipped language tables, so the checks
cover the text a user is shown for Single-Track, Multi-Track, Kit Split and Vocal
De-Reverb. Procedural "step" wording (setup counters, help steps) is a different
term and must stay Stap/Schritt.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")

MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
PROGRESS = ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua"
DEREVERB = ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua"
LANGUAGES = ROOT / "i18n/languages.lua"
SCRIPTS_LANGUAGES = ROOT / "scripts/reaper/i18n/languages.lua"

TERMS = {"en": "Stage", "nl": "Fase", "de": "Stufe"}


def _lua_function(source: str, name: str) -> str:
    start = source.index(f"\nfunction {name}(") + 1
    return source[start : source.index("\nend\n", start) + len("\nend\n")]


def _run(language: str, body: str) -> None:
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    term = TERMS[language]
    program = f"""
local L = dofile([[{LANGUAGES}]])
L = L.LANGUAGES or L
local values = L[ [[{language}]] ]
function T(key) return values[key] or key end
SETTINGS = {{ darkMode = true }}
local p = dofile([[{PROGRESS}]])
local dw = dofile([[{DEREVERB}]])
local TERM = [[{term}]]
local function eq(got, want)
    if got ~= want then error("got [" .. tostring(got) .. "] want [" .. tostring(want) .. "]", 2) end
end
local function source(name) p.configure({{ progressState = {{ workflowSource = name }} }}) end
local function noStageNumber(text)
    for _, word in ipairs({{ "Stage", "Fase", "Stufe", "Stap", "Schritt" }}) do
        if tostring(text):find(word .. " %d") then error("stage named for unknown stage: " .. text, 2) end
    end
end
{body}
print("PASS")
"""
    proc = subprocess.run([LUA, "-"], input=program, text=True, capture_output=True, timeout=30)
    assert proc.returncode == 0 and proc.stdout.strip().endswith("PASS"), proc.stdout + proc.stderr


@pytest.mark.parametrize("language", TERMS)
def test_single_and_multi_track_counter_labels(language):
    _run(language, """
local stage1 = "Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1"
local stage2 = "DrumSep batches 48/59"
for n, raw in ipairs({ stage1, stage2 }) do
    local counter = p.workCounterText(p.parseWorkCounter(raw))
    eq(p.composeStageLabel(counter, "dks_extract", nil, raw, 20), TERM .. " " .. n .. "/2 · " .. counter)
end
-- Multi-Track footer with exactly one active job, one case per stage and workflow.
for _, case in ipairs({
    { 1, "dks_extract", nil, stage1 },
    { 2, "dks_extract", nil, stage2 },
    { 1, "normal", "vocal_dereverb", "Stage 1/2 - Vocals HQ: ViperX chunks 6/10" },
    { 2, "normal", "vocal_dereverb", "Stage 2/2 - De-Reverb: FoxJoy chunks 3/7" },
}) do
    local job = { index = 2, startTime = 1, workflowSource = case[2], workflowMode = case[3],
        stage = case[4], counter = p.parseWorkCounter(case[4]) }
    local line = p.composeMultiTrackQueueSummary({ { index = 1, done = true }, job }, case[2], T)
    assert(line:find("#02: " .. TERM .. " " .. case[1] .. "/2 · ", 1, true), line)
end
-- Single-Track activity line keeps one stage designation elsewhere; the line itself
-- carries the localized Stage ETA term.
local eta = p.buildSingleActivityText({ counter = p.parseWorkCounter(stage2), counterEta = 42,
    elapsed = "0:18", etaFormatter = function() return "0:42" end })
local etaTerm = TERM == "Stufe" and "Stufen-ETA" or (TERM == "Fase" and "Fase-ETA" or "Stage ETA")
assert(eta:find(etaTerm, 1, true), eta)
""")


@pytest.mark.parametrize("language", TERMS)
def test_kit_split_and_direct_kit_stage_text(language):
    _run(language, """
source("dks_extract")
for n, raw in ipairs({ "Stage 1/2 - Extracting drums: Processing", "Stage 2/2 - Creating drum parts" }) do
    local text = p.normalizeProgressStage(raw)
    eq(text:sub(1, #TERM + 6), TERM .. " " .. n .. "/2: ")
    -- Already localized text is stable: the stage is neither lost nor doubled.
    eq(p.normalizeProgressStage(text), text)
end
-- Direct Kit is single stage: no stage prefix, from worker or localized input.
source("dks_direct")
local splitting = T("progress_stage_splitting_drum_kit")
eq(splitting:sub(1, #TERM + 6), TERM .. " 2/2: ")
local bare = splitting:sub(#TERM + 7)
eq(p.normalizeProgressStage(splitting), bare)
noStageNumber(p.normalizeProgressStage("Splitting drum kit"))
""")


@pytest.mark.parametrize("language", TERMS)
def test_vocal_dereverb_stage_text(language):
    _run(language, """
source("normal")
local raws = { "Stage 1/2 - Vocals HQ: ViperX chunks 6/10", "Stage 2/2 - De-Reverb: FoxJoy chunks 3/7" }
for n, raw in ipairs(raws) do
    local want = TERM .. " " .. n .. "/2"
    eq(dw.plusProgressLabel("vocal_dereverb", 20, T, raw):sub(1, #want), want)
    local counter = p.workCounterText(p.parseWorkCounter(raw))
    eq(p.composeStageLabel(counter, "normal", "vocal_dereverb", raw, 20), want .. " · " .. counter)
end
""")


@pytest.mark.parametrize("language", TERMS)
def test_unknown_stage_names_no_stage(language):
    _run(language, """
for _, name in ipairs({ "normal", "dks_extract", "dks_direct" }) do
    source(name)
    noStageNumber(p.normalizeProgressStage("Processing"))
    eq(p.composeStageLabel("x", name, nil, "Processing", 80), "x")
end
eq(p.composeStageLabel("x", "normal", "vocal_dereverb", "Processing", 80), "x")
eq(dw.plusProgressLabel("vocal_dereverb", 80, T, "Processing"), T("progress_stage_processing"))
local line = p.composeMultiTrackQueueSummary({ { index = 1, startTime = 1, stage = "Processing" } }, "dks_extract", T)
noStageNumber(line)
""")


@pytest.mark.parametrize("language", TERMS)
def test_main_window_footer_and_percentage_labels(language):
    # Patch 62: Single-Track Kit Split footer omits Stage 1/2 / 2/2 entirely (both
    # when stage is known and when stage is unknown at startup), while stage-indexed
    # percentage keys remain localized with the approved stage terminology.
    main = MAIN.read_text(encoding="utf-8")
    functions = _lua_function(main, "inferProgressStageIndex") + _lua_function(main, "buildProgressRouteSummary")
    _run(language, f"""
progressState = {{}}
function trSafeValue(key, fallback) return values[key] or fallback end
function isExtractDrumKitWorkflowActive() return true end
function activeDrumsepCpuFallbackLabel() return "" end
function activeProcessingRouteBadge() return "Kit Split" end
function buildDksFooterDeviceIntent() return "" end
{functions}
progressState.stage = "Starting backend..."
eq((buildProgressRouteSummary("")), "Kit Split")
for n, raw in ipairs({{ "Stage 1/2 - Extracting drums", "DrumSep batches 1/4" }}) do
    progressState.stage = raw
    eq((buildProgressRouteSummary("")), "Kit Split")
    eq(string.format(T("progress_stage_n_pct"), n, 60), TERM .. " " .. n .. ": 60%")
end
eq(string.format(T("progress_stage_pct"), 60), TERM .. " 60%")
""")
    assert 'trSafeValue("progress_stage_n_pct", "Stage %d: %d%%"), multiStageIdx' in main


def test_every_processing_stage_string_uses_the_approved_term():
    for language in ("nl", "de"):
        _run(language, """
local stem = TERM == "Fase" and "fase" or "stuf"
local checked = 0
for key, english in pairs(L.en) do
    local lower = tostring(english):lower()
    if lower:find("%f[%a]stage%f[%A]") then
        local value = tostring(values[key]):lower()
        assert(value:find(stem, 1, true), key .. ": " .. tostring(values[key]))
        assert(not value:find("%f[%a]stap%f[%A]") and not value:find("schritt", 1, true),
            key .. ": " .. tostring(values[key]))
        checked = checked + 1
    end
end
assert(checked >= 15, "only " .. checked .. " stage strings found")
""")


@pytest.mark.parametrize(
    "language, expected",
    [
        ("nl", {
            "components_step_counter": "Stap %d van %d",
            "help_native_steps": "Stappen",
            "help_quickstart_sub": "Volg deze simpele stappen om je audio te scheiden",
            # English says "first step" here, so the translations do too.
            "tooltip_main_kit_six_stem": "in de eerste stap",
        }),
        ("de", {
            "components_step_counter": "Schritt %d von %d",
            "help_native_steps": "Schritte",
            "help_quickstart_sub": "Folgen Sie diesen einfachen Schritten um Ihr Audio zu trennen",
            "help_quickstart_title": "Erste Schritte",
            "help_native_support_context": "die getesteten Schritte angeben",
            "tooltip_main_kit_six_stem": "im ersten Schritt",
        }),
    ],
)
def test_procedural_step_wording_is_unaffected(language, expected):
    checks = "\n".join(
        f"assert(values[ [[{key}]] ]:find([[{text}]], 1, true), [[{key}]] .. ': ' .. values[ [[{key}]] ])"
        for key, text in expected.items()
    )
    _run(language, checks)


def test_language_resources_stay_identical():
    assert LANGUAGES.read_bytes() == SCRIPTS_LANGUAGES.read_bytes()
