"""Stage K-R3.05: explicit stage labels survive beside measured work counters.

Presentation only. Kit Split and Vocal De-Reverb displays keep the explicit
Stage 1/2 / Stage 2/2 label next to the measured segment, batch or chunk counter:
the Single-Track activity line, the Multi-Track job row and the Multi-Track footer
summary. The stage label comes from the stage metadata of the same job the display
is about (its workflow source/mode plus its own raw stage text), so two jobs in
different stages keep different labels and nothing is inferred from another job's
counters, percentages, model names or unrelated text. Counters, percentages,
elapsed time, the counter ETA observation window, stage transitions and the
indeterminate state are unchanged; a label is never added twice, and missing or
unknown stage metadata adds no label rather than a guess. Single-stage workflows
and single-stage Plus runs are unchanged. Native and flarkVisual draw through the
one shared row loop, so both themes show the same text. EN, NL and DE keep the
existing stage-label keys; no i18n key is added or changed.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")
LUAC = shutil.which("luac")

MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
PROGRESS = ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua"
LANGUAGES = ROOT / "i18n/languages.lua"
SCRIPTS_LANGUAGES = ROOT / "scripts/reaper/i18n/languages.lua"

ROW_PIN = (
    "if hasProgressActivity then\n"
    "                    stageText = UI_PROGRESS.workCounterText(job.counter) or normalizeProgressStage(job.stage)"
)
ROW_LABEL_CALL = (
    "if job.counter then\n"
    "                        stageText = UI_PROGRESS.composeStageLabel(stageText, workflowSource, "
    "job.workflowMode, job.stage, job.rawPercent)\n"
    "                    end"
)
FOOTER_LABEL_CALL = (
    "sourceJobText = sourceJobText .. \" · \" .. UI_PROGRESS.composeStageLabel(\n"
    "            UI_PROGRESS.workCounterText(currentSourceJob.counter),\n"
    "            tostring(currentSourceJob.workflowSource or multiTrackQueue.workflowSource or \"\"),\n"
    "            currentSourceJob.workflowMode, currentSourceJob.stage, currentSourceJob.rawPercent)"
)
SINGLE_LABEL_CALL = (
    "local out = composeStageLabel(counterText, progressWorkflowSource(),\n"
    "            opts.plusRun and opts.plusRun.workflowMode, opts.rawStage or opts.stage, opts.rawPercent)\n"
    "            .. \" · \" .. elapsed"
)
PLUS_LABEL_CALL = (
    "return composeStageLabel(plusText, progressWorkflowSource(), plusRun.workflowMode, rawStage, opts.rawPercent)"
)
PLUS_ROW_BRANCH = (
    "if job.plusRunOptions and job.startTime then\n"
    "                    stageText = DEREVERB_WORKFLOW.plusProgressLabel(job.workflowMode, job.rawPercent, T, job.stage)\n"
    "                    local work = UI_PROGRESS.workCounterText(job.counter)\n"
    "                    if work then stageText = stageText .. \" · \" .. work end"
)
SEPARATOR = " \u00b7 "

STUB_T = """T = function(key) return VALUES[key] or key end"""
DEFAULT_VALUES = {
    "progress_stage_label_1_of_2": "Stage 1/2",
    "progress_stage_label_2_of_2": "Stage 2/2",
    "progress_demucs_segments": "%s segments processed \u00b7 pass %d/%d",
    "progress_batches": "%s batches processed",
    "plus_progress_chunks": "%s chunks processed",
    "progress_stage_eta_short": "Stage ETA %s",
    "progress_stage_eta_estimating": "Stage ETA: estimating",
    "progress_stage_processing": "Processing",
    "mt_row_label": "%02d \u00b7 %s \u00b7 %.1f s",
    "mt_row_label_no_duration": "%02d \u00b7 %s",
}


def _read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _lua_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _values_lua(values: dict[str, str]) -> str:
    entries = ", ".join(f"{key}={_lua_string(value)}" for key, value in values.items())
    return f"VALUES = {{{entries}}}"


def _run_lua(program: str, module: Path = PROGRESS) -> str:
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    proc = subprocess.run(
        [LUA, "-e", program, str(module)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


def _harness(statements: list[str], values: dict[str, str] | None = None,
            module: Path = PROGRESS) -> str:
    program = "\n".join([
        "SETTINGS = {darkMode=true}",
        _values_lua(values or DEFAULT_VALUES),
        STUB_T,
        "local p = dofile(arg[0])",
        *statements,
        'print("PASS")',
    ])
    return _run_lua(program, module)


def _language_stage_values() -> dict[str, dict[str, str]]:
    text = _read_utf8(LANGUAGES)
    markers = [("en", text.index("en = {")), ("nl", text.index("nl = {")), ("de", text.index("de = {"))]
    blocks: dict[str, dict[str, str]] = {}
    for position, (language, start) in enumerate(markers):
        finish = markers[position + 1][1] if position + 1 < len(markers) else text.index("return LANGUAGES")
        block = text[start:finish]
        blocks[language] = {
            key: re.search(rf'^\s*{key} = "([^"]*)",?$', block, re.MULTILINE).group(1)
            for key in ("progress_stage_label_1_of_2", "progress_stage_label_2_of_2")
        }
    return blocks


def _multitrack_source() -> str:
    source = _read_utf8(MAIN)
    start = source.index("function drawMultiTrackProgressWindow()")
    finish = source.index("\nfunction multiTrackProgressLoop(", start)
    return source[start:finish]


def _row_loop() -> str:
    fn = _multitrack_source()
    start = fn.index("for i = visibleStart, visibleEnd do")
    finish = fn.index("if scrollNeeded then", start)
    return fn[start:finish]


def test_the_stage_label_composer_lives_in_the_shared_module_and_export():
    text = _read_utf8(PROGRESS)
    assert "local function composeStageLabel(displayText, workflowSource, workflowMode, rawStage, rawPercent)" in text
    assert re.search(r"M\.composeStageLabel\s+=\s+composeStageLabel", text)
    # The three display sites read the label through that one shared composer, so
    # native and flarkVisual (one row loop, no theme branch) and the footer show the
    # same text as the single activity line.
    row = _row_loop()
    assert ROW_PIN in row and ROW_LABEL_CALL in row
    assert FOOTER_LABEL_CALL in _multitrack_source()
    assert SINGLE_LABEL_CALL in text
    assert PLUS_LABEL_CALL in text
    # flarkVisual is a theme, not a second row loop: the row loop is shared.
    assert "for i = visibleStart, visibleEnd do" in row
    assert "flarkVisual" not in row and "isThemeUtilityMode" not in row


def test_stage_labels_survive_measured_counters_in_two_stage_workflows():
    statements = [
        "p.configure({ progressState = { workflowSource = 'dks_extract' } })",
        # Kit Split stage 1: segments counter keeps the explicit stage label.
        "local s1 = 'Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1'",
        "local c1 = p.parseWorkCounter(s1)",
        "assert(p.composeStageLabel(p.workCounterText(c1), 'dks_extract', nil, s1, 20) == "
        "'Stage 1/2 \u00b7 3/5 segments processed \u00b7 pass 1/1')",
        # Kit Split stage 2: batches counter, derived from the same stage metadata.
        "local s2 = 'DrumSep batches 48/59'",
        "local c2 = p.parseWorkCounter(s2)",
        "assert(p.composeStageLabel(p.workCounterText(c2), 'dks_extract', nil, s2, 60) == "
        "'Stage 2/2 \u00b7 48/59 batches processed')",
        # Vocal De-Reverb: chunk counters in both stages.
        "assert(p.composeStageLabel('6/10 chunks processed', '', 'vocal_dereverb', "
        "'Stage 1/2 - Vocals HQ: ViperX chunks 6/10', 30) == 'Stage 1/2 \u00b7 6/10 chunks processed')",
        "assert(p.composeStageLabel('3/7 chunks processed', '', 'vocal_dereverb', "
        "'Stage 2/2 - De-Reverb: FoxJoy chunks 3/7', 80) == 'Stage 2/2 \u00b7 3/7 chunks processed')",
        # The single activity line composes the same display from its own options.
        "local activity = p.buildSingleActivityText({ counter = c2, counterEta = 42, elapsed = '0:18', "
        "etaFormatter = function(sec) return string.format('%d:%02d', math.floor(sec/60), sec%60) end, "
        "rawStage = s2, rawPercent = 60 })",
        "assert(activity == 'Stage 2/2 \u00b7 48/59 batches processed \u00b7 0:18 \u00b7 Stage ETA 0:42', activity)",
    ]
    assert _harness(statements) == "PASS"


def test_the_label_follows_the_stage_metadata_of_the_same_job():
    statements = [
        "p.configure({ progressState = { workflowSource = 'dks_extract' } })",
        # Two concurrent jobs in different stages keep their own labels.
        "local a = p.parseWorkCounter('Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1')",
        "local b = p.parseWorkCounter('DrumSep batches 12/24')",
        "local la = p.composeStageLabel(p.workCounterText(a), 'dks_extract', nil, "
        "'Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1', 20)",
        "local lb = p.composeStageLabel(p.workCounterText(b), 'dks_extract', nil, 'DrumSep batches 12/24', 60)",
        "assert(la == 'Stage 1/2 \u00b7 3/5 segments processed \u00b7 pass 1/1', la)",
        "assert(lb == 'Stage 2/2 \u00b7 12/24 batches processed', lb)",
        # The label never follows a different job's metadata: the same counter text
        # takes job a's stage when read against job a's stage text and job b's stage
        # when read against job b's, so a row can never inherit another job's label.
        "local cross = p.composeStageLabel(p.workCounterText(b), 'dks_extract', nil, "
        "'Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1', 90)",
        "assert(cross == 'Stage 1/2 \u00b7 12/24 batches processed', cross)",
        "assert(cross ~= lb)",
        "assert(la:find('Stage 1/2', 1, true) == 1 and lb:find('Stage 2/2', 1, true) == 1)",
        # Model names and unrelated text never carry the label by themselves: the
        # stage label comes from the job's own stage metadata, not its model name.
        "assert(p.composeStageLabel(p.workCounterText(b), 'dks_extract', nil, 'DrumSep model loaded', 60) "
        "== '12/24 batches processed')",
        "assert(p.composeStageLabel(p.workCounterText(a), 'dks_extract', nil, 'ViperX model loaded', 20) "
        "== '3/5 segments processed \u00b7 pass 1/1')",
        # A stage transition moves the label with the job's own stage text.
        "local before = p.composeStageLabel('4/9 chunks processed', '', 'vocal_dereverb', "
        "'Stage 1/2 - Vocals HQ: ViperX chunks 4/9', 20)",
        "local after = p.composeStageLabel('5/9 chunks processed', '', 'vocal_dereverb', "
        "'Stage 2/2 - De-Reverb: FoxJoy chunks 5/9', 70)",
        "assert(before == 'Stage 1/2 \u00b7 4/9 chunks processed', before)",
        "assert(after == 'Stage 2/2 \u00b7 5/9 chunks processed', after)",
    ]
    assert _harness(statements) == "PASS"


def test_indeterminate_and_single_stage_displays_are_unchanged():
    statements = [
        # No measured counter: nothing to label, so no invented stage label.
        "p.configure({ progressState = { workflowSource = 'normal' } })",
        "assert(p.composeStageLabel('Processing', 'normal', nil, 'Processing (0:19) [RX 9070]', 0) == 'Processing')",
        "assert(p.buildSingleActivityText({ counter = nil, elapsed = '0:19', rawStage = 'Processing (0:19) [RX 9070]' }) "
        "== 'Processing \u00b7 0:19')",
        # Single-stage workflows keep the counter without a stage label.
        "local counter_gate = p.composeStageLabel('12/24 batches processed', 'normal', nil, 'DrumSep batches 12/24', 60)",
        "assert(counter_gate == '12/24 batches processed', counter_gate)",
        "assert(p.composeStageLabel('12/24 batches processed', 'dks_direct', nil, 'DrumSep batches 12/24', 60) "
        "== '12/24 batches processed')",
        # A standalone (single-stage) Plus run keeps its existing label path.
        "assert(p.composeStageLabel('4/8 chunks processed', '', 'vocals_hq', 'Vocals HQ: ViperX chunks 4/8', 30) "
        "== '4/8 chunks processed')",
        # Missing or unknown stage metadata adds nothing.
        "assert(p.composeStageLabel('3/5 segments processed \u00b7 pass 1/1', 'dks_extract', nil, nil, nil) "
        "== '3/5 segments processed \u00b7 pass 1/1')",
        "assert(p.composeStageLabel('', 'normal', nil, nil, 0) == '')",
    ]
    assert _harness(statements) == "PASS"


def test_the_stage_label_is_never_added_twice():
    statements = [
        "p.configure({ progressState = { workflowSource = 'dks_extract' } })",
        # Already labelled: unchanged, so the row cannot show the label twice.
        "assert(p.composeStageLabel('Stage 2/2 \u00b7 12/24 batches processed', 'dks_extract', nil, "
        "'DrumSep batches 12/24', 60) == 'Stage 2/2 \u00b7 12/24 batches processed')",
        "assert(p.composeStageLabel('Stage 1/2: Isolating drums\u2026', 'dks_extract', nil, "
        "'Stage 1/2 - Extracting drums: Processing', 20) == 'Stage 1/2: Isolating drums\u2026')",
        # A Plus stage label that already carries the stage is left alone.
        "assert(p.composeStageLabel('Stage 2/2 \u2014 De-Reverb', '', 'vocal_dereverb', "
        "'Stage 2/2 - De-Reverb: FoxJoy chunks 3/7', 80) == 'Stage 2/2 \u2014 De-Reverb')",
        # Localised labels are compared against their localised form.
        "VALUES['progress_stage_label_1_of_2'] = 'Stap 1/2'",
        "assert(p.composeStageLabel('Stap 1/2 \u00b7 3/5 segments processed \u00b7 pass 1/1', 'dks_extract', nil, "
        "'Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1', 20) == 'Stap 1/2 \u00b7 3/5 segments processed \u00b7 pass 1/1')",
    ]
    assert _harness(statements) == "PASS"


def test_counters_percentages_eta_and_row_identity_are_unchanged():
    statements = [
        "p.configure({ progressState = { workflowSource = 'normal' } })",
        # The counter text itself is exactly the existing contract.
        "assert(p.workCounterText(p.parseWorkCounter('Stage 1/2 - Vocals HQ: ViperX chunks 36/104')) == "
        "'36/104 chunks processed')",
        "assert(p.workCounterText(p.parseWorkCounter('DrumSep batches 12/24')) == '12/24 batches processed')",
        "assert(p.workCounterText(p.parseWorkCounter('Demucs segments 1/3 pass 1/2')) == "
        "'1/3 segments processed \u00b7 pass 1/2')",
        "assert(p.counterPercent(p.parseWorkCounter('DrumSep batches 12/24')) == 50)",
        # A counter display without stage metadata is byte-identical to before, so the
        # elapsed and ETA tails are untouched as well.
        "local fmt = function(sec) return string.format('%d:%02d', math.floor(sec/60), sec%60) end",
        "local c = p.parseWorkCounter('DrumSep batches 1/12')",
        "assert(p.buildSingleActivityText({ counter = c, counterEta = nil, elapsed = '0:06', etaFormatter = fmt }) "
        "== '1/12 batches processed \u00b7 0:06 \u00b7 Stage ETA: estimating')",
        "assert(p.buildSingleActivityText({ counter = c, counterEta = 42, elapsed = '0:18', etaFormatter = fmt }) "
        "== '1/12 batches processed \u00b7 0:18 \u00b7 Stage ETA 0:42')",
        # The counter ETA observation window is unchanged, including its reset on a
        # stage/total change.
        "local state = {}",
        "assert(p.observeCounterEta(state, c, 100) == nil)",
        "assert(p.observeCounterEta(state, p.parseWorkCounter('DrumSep batches 2/12'), 104) == nil)",
        "local eta = p.observeCounterEta(state, p.parseWorkCounter('DrumSep batches 3/12'), 112)",
        "assert(eta == 54, tostring(eta))",
        "assert(p.observeCounterEta(state, p.parseWorkCounter('DrumSep batches 3/18'), 113) == nil)",
        # Row identity formatting is untouched by the label composition.
        "local label, tip = p.formatProgressJobLabel({ index = 1, trackName = 'Yello - Timelab', audioDuration = 19.0 }, 40)",
        "assert(label == '01 \u00b7 Yello - Timelab \u00b7 19.0 s', label)",
        "assert(tip == nil)",
    ]
    assert _harness(statements) == "PASS"


def test_stage_labels_have_en_nl_and_de_parity():
    values = _language_stage_values()
    for key in ("progress_stage_label_1_of_2", "progress_stage_label_2_of_2"):
        for language in ("en", "nl", "de"):
            assert values[language][key], (language, key)
    for language, stage in (("en", "Stage"), ("nl", "Stap"), ("de", "Schritt")):
        statements = [
            "p.configure({ progressState = { workflowSource = 'dks_extract' } })",
            f"assert(p.composeStageLabel('3/5 segments processed \u00b7 pass 1/1', 'dks_extract', nil, "
            f"'Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1', 20) == "
            f"'{values[language]['progress_stage_label_1_of_2']} \u00b7 3/5 segments processed \u00b7 pass 1/1')",
            f"assert(p.composeStageLabel('48/59 batches processed', 'dks_extract', nil, 'DrumSep batches 48/59', 60) "
            f"== '{values[language]['progress_stage_label_2_of_2']} \u00b7 48/59 batches processed')",
            f"assert(p.composeStageLabel('6/10 chunks processed', '', 'vocal_dereverb', "
            f"'Stage 1/2 - Vocals HQ: ViperX chunks 6/10', 30) == "
            f"'{values[language]['progress_stage_label_1_of_2']} \u00b7 6/10 chunks processed')",
            f"assert(p.composeStageLabel('3/7 chunks processed', '', 'vocal_dereverb', "
            f"'Stage 2/2 - De-Reverb: FoxJoy chunks 3/7', 80) == "
            f"'{values[language]['progress_stage_label_2_of_2']} \u00b7 3/7 chunks processed')",
            # The stage label wording is the existing stage-label key, not a new key,
            # and the separator stays the shared middle dot.
            f"assert(p.composeStageLabel('x', 'dks_extract', nil, 'Stage 1/2 - Extracting drums', 20):find({SEPARATOR!r}, 1, true))",
            f"assert(p.composeStageLabel('x', 'dks_extract', nil, 'Stage 2/2 - Creating drum parts', 60):find({SEPARATOR!r}, 1, true))",
        ]
        assert _harness(statements, values[language]) == "PASS", language
    assert _read_utf8(LANGUAGES) == _read_utf8(SCRIPTS_LANGUAGES)


def test_render_sites_apply_the_label_only_when_a_counter_is_present():
    row = _row_loop()
    # The patch 52/53/54 row pins still hold verbatim.
    assert ROW_PIN in row
    assert "local hasProgressActivity = job.counter ~= nil" in row
    assert PLUS_ROW_BRANCH in row  # Plus rows already render their own stage label.
    assert 'stageText = T("progress_queued") or "Queued"' in row
    # The composer is reached only through the counter branch, so an indeterminate
    # row, a prestart row and a queued row cannot gain a stage label.
    branch = row[row.index(ROW_PIN):row.index("elseif isActiveDrumKitPrestart")]
    assert ROW_LABEL_CALL in branch
    assert branch.count("composeStageLabel") == 1
    assert "if job.counter then" in branch
    assert _multitrack_source().count("composeStageLabel") == 2  # row + footer
    assert "UI_PROGRESS.composeStageLabel" in _read_utf8(MAIN)
    # No new top-level Lua local may enter the main chunk.
    assert [line for line in _read_utf8(MAIN).splitlines() if line.startswith("local ")].__len__() == 199
    if LUAC:
        proc = subprocess.run([LUAC, "-p", str(MAIN)], capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0 and "too many local variables" not in (proc.stderr or proc.stdout), proc.stderr
        proc = subprocess.run([LUAC, "-p", str(PROGRESS)], capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0 and "too many local variables" not in (proc.stderr or proc.stdout), proc.stderr
