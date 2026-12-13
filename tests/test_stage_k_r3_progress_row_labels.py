"""Stage K-R3.03: duplicate Multi-Track Progress rows keep a stable visual identity.

Presentation only. The row label renders the stable job number and the actual
selected audio duration from existing job identity/metadata (job.index,
job.trackName, job.audioDuration); nothing is recalculated from the overall time
selection. The number and duration segments are never shortened, so jobs sharing
a track name stay distinguishable even when a long name is truncated; whenever
the visible label was shortened, the full label is preserved as the row tooltip.
Native and flarkVisual draw through the one shared row loop, sequential and
parallel queues iterate the same jobs list, and all seven workflows label from
job identity/metadata only. Bar geometry, stage text, the right-hand percent
column and the tooltip drawing path are untouched.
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
LANG_PKG = ROOT / "scripts/reaper/i18n/languages.lua"
ROOT_LANG = ROOT / "i18n/languages.lua"

# Keys as they appear in every language block (EN/NL/DE carry the identical
# locale-neutral templates; the formatter must resolve them through T()).
FORMAT_KEYS = {
    "mt_row_label": "%02d · %s · %.1f s",
    "mt_row_label_no_duration": "%02d · %s",
}


def _read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _extract_lua_function(source: str, declaration: str) -> str:
    start = source.index(declaration)
    pos = start
    while True:
        match = re.search(r"\nend(?:\r?\n|\Z)", source[pos:])
        if not match:
            raise ValueError(f"Could not find closing end for {declaration}")
        end_pos = pos + match.end()
        candidate = source[start:end_pos]
        if LUAC is None:
            return candidate
        proc = subprocess.run(["luac", "-p", "-"], input=candidate, capture_output=True, text=True)
        if proc.returncode == 0:
            return candidate
        pos = end_pos


def _run_lua(program: str) -> str:
    proc = subprocess.run([LUA, "-"], input=program, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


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


def _formatter_source() -> str:
    text = _read_utf8(PROGRESS)
    return "\n".join([
        _extract_lua_function(text, "local function progressUiLabel(key, fallback)"),
        _extract_lua_function(text, "local function formatProgressJobLabel(job, availableW)"),
    ])


def _lua_job(fields: dict[str, str]) -> str:
    return "{" + ", ".join(f"{key} = {value}" for key, value in fields.items()) + "}"


def _harness(t_stub: str, statements: list[str]) -> str:
    program = "\n".join([
        t_stub,
        'gfx = { measurestr = function(s) return #s end }',
        _formatter_source(),
        *statements,
        'print("PASS")',
    ])
    return _run_lua(program)


def test_formatter_lives_in_the_shared_progress_render_module_and_export():
    text = _read_utf8(PROGRESS)
    assert "local function formatProgressJobLabel(job, availableW)" in text
    assert re.search(r"M\.formatProgressJobLabel\s+=\s+formatProgressJobLabel", text)
    assert "UI_PROGRESS.formatProgressJobLabel(job, tBarX - barX)" in _row_loop()


def test_number_and_duration_segments_survive_long_names():
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    name = '"Super Long Track Name For Testing 1234567890"'
    job = _lua_job({"index": "1", "trackName": name, "audioDuration": "19.0"})
    statements = [
        f"local label, tip = formatProgressJobLabel({job}, 20)",
        # Number and duration segments stay intact; only the name segment (n bytes
        # + "..") is cut to fit. With the width stub measuring one unit per
            # byte, the fixed parts cost 6 + 10 bytes (the middle dot counts as its
            # two UTF-8 bytes), leaving 4 for the name: 2 bytes + "..".
        'assert(label == "01 · Su.. · 19.0 s", label)',
        'assert(#label <= 20, label)',
        # The tooltip keeps the full name (the full label) whenever shortened.
        'assert(tip == "01 · ' + name.strip('"') + ' · 19.0 s", tip)',
    ]
    assert _harness("function T(key) return nil end", statements) == "PASS"


def test_number_stays_visible_even_when_the_label_cannot_fit_at_all():
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    name = '"Super Long Track Name For Testing 1234567890"'
    job = _lua_job({"index": "2", "trackName": name, "audioDuration": "19.0"})
    statements = [
        f"local label, tip = formatProgressJobLabel({job}, 14)",
        # Stage K-R3 Patch 58: when fixed segments exceed availableW, drop
        # lower-priority duration first and never return an oversized label.
        'assert(#label <= 14 and label:sub(1, 2) == "02", label)',
        'assert(tip == "02 · ' + name.strip('"') + ' · 19.0 s", tip)',
        f"local labelNarrow, tipNarrow = formatProgressJobLabel({job}, 4)",
        'assert(labelNarrow == "02", labelNarrow)',
        'assert(tipNarrow == tip, tipNarrow)',
    ]
    assert _harness("function T(key) return nil end", statements) == "PASS"


def test_duplicate_names_stay_distinguishable_with_equal_and_unequal_durations():
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    name = '"Yello – Timelab"'
    short = _lua_job({"index": "1", "trackName": name, "audioDuration": "19.0"})
    long = _lua_job({"index": "2", "trackName": name, "audioDuration": "24.5"})
    equal = _lua_job({"index": "3", "trackName": name, "audioDuration": "19.0"})
    statements = [
        f"local a = formatProgressJobLabel({short}, 40)",
        f"local b = formatProgressJobLabel({long}, 40)",
        f"local c = formatProgressJobLabel({equal}, 40)",
        'assert(a == "01 · Yello – Timelab · 19.0 s", a)',
        'assert(b == "02 · Yello – Timelab · 24.5 s", b)',
        # Equal durations: the stable job number alone still distinguishes the rows.
        'assert(c == "03 · Yello – Timelab · 19.0 s", c)',
        'assert(a ~= b and a ~= c and b ~= c)',
        # Three-digit job numbers keep the fixed-width field when they exceed 99.
        'assert(formatProgressJobLabel(' + _lua_job({"index": "120", "trackName": name, "audioDuration": "19.0"}) + ', 40) == "120 · Yello – Timelab · 19.0 s")',
    ]
    assert _harness("function T(key) return nil end", statements) == "PASS"


def test_missing_duration_metadata_falls_back_to_number_and_name():
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    job = _lua_job({"index": "3", "trackName": '"Yello – Timelab"'})
    statements = [
        f"local label, tip = formatProgressJobLabel({job}, 40)",
        'assert(label == "03 · Yello – Timelab", label)',
        # No shortening happened, so no tooltip is required.
        'assert(tip == nil)',
        # A long name with missing duration still keeps the number visible
            # (width stub: 6 fixed bytes + name part must fit 20).
        'local l2, t2 = formatProgressJobLabel(' + _lua_job({"index": "4", "trackName": '"Super Long Track Name For Testing 1234567890"'}) + ', 20)',
        'assert(l2 == "04 · Super Long T..", l2)',
        'assert(#l2 <= 20, l2)',
        'assert(t2 == "04 · Super Long Track Name For Testing 1234567890", t2)',
    ]
    assert _harness("function T(key) return nil end", statements) == "PASS"


def test_labels_are_stable_across_job_state_transitions():
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    base = {"index": "1", "trackName": '"Yello – Timelab"', "audioDuration": "19.0"}
    transitions = [
        base,
        dict(base, stage='"Processing"', done="true", workerFailed="false"),
        dict(base, stage='"Extracting drums"', counter="{ done = 3, total = 12 }"),
        dict(base, done="true", workerFailed="true"),
    ]
    statements = [
        'local first = formatProgressJobLabel(' + _lua_job(base) + ', 20)',
    ]
    for variant in transitions[1:]:
        statements.append(
            f"assert(formatProgressJobLabel({_lua_job(variant)}, 20) == first)"
        )
    # Tooltip text is likewise identity-only.
    statements.append(
        'local _, tip = formatProgressJobLabel(' + _lua_job(dict(base, done="true")) + ', 20)'
    )
    statements.append('assert(tip == "01 · Yello – Timelab · 19.0 s", tip)')
    assert _harness("function T(key) return nil end", statements) == "PASS"


def test_labels_use_job_identity_and_metadata_not_workflow_or_time_selection():
    body = _formatter_source()
    for token in ("job.index", "job.trackName", "job.audioDuration"):
        assert token in body, f"formatter must read {token} from the existing job metadata"
    # Duration comes from job metadata only; nothing is recalculated from the
    # overall time selection, and no scheduler/workflow/stage state is consulted.
    for forbidden in ("workflow", "counter", "stage", "selStart", "selEnd", "itemLen", "multiTrackQueue"):
        assert forbidden not in body, f"formatter must not read {forbidden}"
    # All seven workflows (Fast, Quality, 6-Stem, Direct Kit, Kit Split,
    # Vocals HQ, Vocal De-Reverb) pass the same identity through the row loop;
    # equal identity fields must produce equal labels regardless of the workflow
    # fields the jobs carry.
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    identities = ["fast", "quality", "6_stem", "dks_direct", "dks_extract", "vocals_hq", "vocal_dereverb"]
    statements = [
        'local expected = "07 · Yello – Timelab · 19.0 s"',
    ]
    for mode in identities:
        job = _lua_job({
            "index": "7",
            "trackName": '"Yello – Timelab"',
            "audioDuration": "19.0",
            "workflowMode": f'"{mode}"',
            "workflowSource": f'"{mode}"',
            "plusRunOptions": "{ selectedCount = 2 }",
        })
        statements.append(f'assert(formatProgressJobLabel({job}, 40) == expected)')
    assert _harness("function T(key) return nil end", statements) == "PASS"


def test_localization_resolves_through_t_with_fallback_and_en_nl_de_parity():
    text = _read_utf8(LANG_PKG)
    root_text = _read_utf8(ROOT_LANG)
    assert text == root_text, "the two languages.lua copies must stay byte-identical"
    for key, template in FORMAT_KEYS.items():
        line = f'        {key} = "{template}",'
        assert text.count(line) == 3, f"{key} must appear in the EN, NL and DE blocks"
    # Placeholder parity across languages: the templates are locale-neutral.
    for key, placeholders in (("mt_row_label", ("%02d", "%s", "%.1f")),
                              ("mt_row_label_no_duration", ("%02d", "%s"))):
        for line in text.splitlines():
            if line.startswith(f'        {key} = "'):
                for placeholder in placeholders:
                    assert placeholder in line, f"{placeholder} missing in {line}"

    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    # The formatter must take the templates from T(), not hard-code them: a
    # distinct stub template changes the rendered label.
    t_stub = (
        'function T(key)\n'
        '    local keys = { mt_row_label = "%02d – %s (sec %.1f)", mt_row_label_no_duration = "%02d %s" }\n'
        '    return keys[key]\n'
        'end'
    )
    statements = [
        'assert(formatProgressJobLabel(' + _lua_job({"index": "1", "trackName": '"Yello"', "audioDuration": "19.0"}) + ', 40) == "01 – Yello (sec 19.0)")',
        'assert(formatProgressJobLabel(' + _lua_job({"index": "1", "trackName": '"Yello"'}) + ', 40) == "01 Yello")',
    ]
    assert _harness(t_stub, statements) == "PASS"
    # Untranslated keys fall back to the documented templates.
    assert _harness(
        "function T(key) return key end",
        [
            'assert(formatProgressJobLabel(' + _lua_job({"index": "1", "trackName": '"Yello"', "audioDuration": "19.0"}) + ', 40) == "01 · Yello · 19.0 s")',
        ],
    ) == "PASS"


def test_row_tooltip_shows_the_full_label_only_when_shortened():
    if LUA is None:
        pytest.skip("Lua interpreter unavailable")
    short_job = _lua_job({"index": "1", "trackName": '"Yello – Timelab"', "audioDuration": "19.0"})
    long_job = _lua_job({"index": "1", "trackName": '"Super Long Track Name For Testing 1234567890"', "audioDuration": "19.0"})
    statements = [
        f"local label, tip = formatProgressJobLabel({short_job}, 40)",
        'assert(tip == nil, "no tooltip when the full label fits")',
        f"local label2, tip2 = formatProgressJobLabel({long_job}, 20)",
        'assert(tip2 == "01 · Super Long Track Name For Testing 1234567890 · 19.0 s", tip2)',
    ]
    assert _harness("function T(key) return nil end", statements) == "PASS"
    loop = _row_loop()
    # The row hover keeps the full label whenever shortening happened, drawn
    # through the existing window tooltip path.
    assert "if rowLabelTooltip and mx >= barX and mx <= tBarX and my >= yPos and my <= yPos + trackSpacing then" in loop
    assert "tooltipText = rowLabelTooltip" in loop
    assert "tooltipX, tooltipY = mx + PS(10), my + PS(15)" in loop
    fn = _multitrack_source()
    assert "drawTooltipStyled(tooltipText, tooltipX, tooltipY, w, h, padding, lineH, maxTextW)" in fn


def test_native_flarkvisual_and_both_execution_modes_share_the_single_row_loop():
    fn = _multitrack_source()
    # One row loop for every execution mode; sequential and parallel queues
    # iterate the same multiTrackQueue.jobs through it.
    assert fn.count("for i = visibleStart, visibleEnd do") == 1
    loop = _row_loop()
    assert "multiTrackQueue.jobs[i]" in loop
    assert loop.count("UI_PROGRESS.formatProgressJobLabel(job, tBarX - barX)") == 1
    # Native (utility) mode gates fill colours only; the label call site sits at
    # the top level of the loop, outside every theme branch.
    call_line = next(line for line in loop.splitlines() if "formatProgressJobLabel" in line)
    assert call_line.startswith("            local displayName"), call_line
    for line in loop.splitlines():
        if "formatProgressJobLabel" in line or "rowLabelTooltip" in line:
            assert "utilityMode" not in line
    # No execution-mode or workflow branch may build a second row label.
    assert "executionMode" not in loop
    assert "parallelJobLimit" not in loop
    assert "workflow" not in loop.split("gfx.drawstr(displayName)")[0]


def test_row_label_geometry_stage_and_percent_columns_are_unchanged():
    loop = _row_loop()
    # The label area stays the existing PS(120) field the formatter measures
    # against; bar geometry, stage text and the right-hand percent column are
    # untouched by the label change.
    assert "local tBarX = barX + PS(120)" in loop
    assert "local tBarW = barW - PS(150)" in loop
    assert "local tBarH = math.max(PS(14), math.min(PS(18), trackSpacing - PS(6)))" in loop
    assert "UI_PROGRESS.counterPercent(job.counter)" in loop
    assert 'rowDetPct ~= nil and string.format("%d%%", rowDetPct) or "…"' in loop
    # The superseded fixed-byte rule is gone from the row loop.
    assert "if #displayName > 20" not in loop
    # Terminal view remains a separate display path without row labels.
    fn = _multitrack_source()
    assert "if terminalViewActive then" in fn


def test_no_new_top_level_locals_in_the_main_chunk():
    count = sum(1 for line in _read_utf8(MAIN).splitlines() if line.startswith("local "))
    assert count == 199, (
        f"STEMwerk.lua has {count} top-level local declarations; the pinned "
        "main-chunk budget (199 lines / 207 locals) must not change"
    )
    if LUAC is None:
        pytest.skip("luac not available")
    for path in (MAIN, PROGRESS, LANG_PKG):
        proc = subprocess.run([LUAC, "-p", str(path)], capture_output=True, text=True)
        assert proc.returncode == 0, f"{path}: {proc.stderr}"
    # Function-level additions inside the row loop (displayName + the tooltip
    # result) stay well under the 200-slot per-function ceiling.
    proc = subprocess.run([LUAC, "-l", str(MAIN)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    block = proc.stdout
    main_slots = int(re.search(r"(\d+) slots", block).group(1))
    assert main_slots == 205, f"main chunk slots changed: {main_slots}"
