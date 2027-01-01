import re
import shutil
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
PROGRESS_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_Progress_Render.lua"
DEREVERB_LUA = REPO_ROOT / "scripts" / "reaper" / "_internal" / "STEMwerk_Dereverb_Workflow.lua"
LANG_ROOT = REPO_ROOT / "i18n" / "languages.lua"
LANG_REAPER = REPO_ROOT / "scripts" / "reaper" / "i18n" / "languages.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua")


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


def test_patch59_single_track_no_redundant_stage_and_truthful_inference():
    script = f"""
function T(k)
    if k == "plus_progress_audio_active" then return "Processing audio" end
    return nil
end
local p = dofile({str(PROGRESS_LUA)!r})
local dw = dofile({str(DEREVERB_LUA)!r})
local tr = function(k)
    local map = {{
        plus_progress_stage1 = "Stage 1/2 — Vocals HQ",
        plus_progress_stage2 = "Stage 2/2 — De-Reverb",
        plus_progress_audio_active = "Processing audio",
        plus_progress_chunks = "%s chunks processed",
        progress_stage_processing = "Processing",
        workflow_vocals_hq_label = "Vocals HQ",
    }}
    return map[k] or k
end

-- 1. Single-Track Kit Split counter activity does NOT repeat "Stage 1/2"
p.configure({{ progressState = {{ workflowSource = "dks_extract" }} }})
local c1 = p.parseWorkCounter("Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1")
local a1 = p.buildSingleActivityText({{
    counter = c1, counterEta = nil, elapsed = "0:33",
    rawStage = "Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1", rawPercent = 30,
}})
assert(not a1:find("Stage 1/2", 1, true), "unexpected repeated stage in activity: " .. a1)
assert(a1:find("3/5 segments processed", 1, true) and a1:find("0:33", 1, true), a1)

-- 2. Single-Track Vocal De-Reverb no-counter activity does NOT repeat "Stage 1/2"
p.configure({{ progressState = {{ workflowSource = "normal" }} }})
local aPlus = p.buildSingleActivityText({{
    counter = nil, elapsed = "0:12",
    rawStage = "separating vocals and instrumental on ", rawPercent = 25,
    plusRun = {{ workflowMode = "vocal_dereverb" }},
    plusActivityText = dw.plusActivityText,
}})
assert(aPlus == "Processing audio · 0:12", "got " .. tostring(aPlus))

-- 3. Stage inference does NOT invent Stage 1 or Stage 2 from rawPercent >= 50 alone
assert(p.inferPlusStageIndex("vocal_dereverb", "Starting backend", 80) == nil)
assert(p.inferPlusStageIndex("vocal_dereverb", "", 0) == nil)
assert(p.inferPlusStageIndex("vocal_dereverb", "Stage 1/2 - Vocals HQ", 80) == 1)
assert(p.inferPlusStageIndex("vocal_dereverb", "Stage 2/2 - FoxJoy", 10) == 2)
assert(dw.plusProgressLabel("vocal_dereverb", 85, tr, "Working...") == "Processing")
assert(dw.plusProgressLabel("vocal_dereverb", 10, tr, "Stage 2/2 - FoxJoy") == "Stage 2/2 — De-Reverb")

-- 4. Multi-Track queue summary:
-- Mixed-stage parallel queue (2 active): strictly queue-level, never prints job 1's stage
local mixed = p.composeMultiTrackQueueSummary({{
    {{ index = 1, startTime = 10, counter = c1, workflowSource = "dks_extract", stage = "Stage 1/2 - Extracting drums: Demucs segments 3/5 pass 1/1", rawPercent = 30 }},
    {{ index = 2, startTime = 10, counter = p.parseWorkCounter("DrumSep batches 48/59"), workflowSource = "dks_extract", stage = "DrumSep batches 48/59", rawPercent = 80 }},
}}, "dks_extract")
assert(mixed == "0/2 source jobs finished", "got " .. tostring(mixed))

-- Sequential / single active job remaining (1 active): explicitly identifies job #02
local oneActive = p.composeMultiTrackQueueSummary({{
    {{ index = 1, done = true, startTime = 10 }},
    {{ index = 2, startTime = 15, counter = p.parseWorkCounter("DrumSep batches 48/59"), workflowSource = "dks_extract", stage = "DrumSep batches 48/59", rawPercent = 80 }},
}}, "dks_extract")
assert(oneActive == "1/2 source jobs finished · #02: Stage 2/2 · 48/59 batches processed", "got " .. tostring(oneActive))

-- Completed / queued / cancelled / failed (0 active): strictly queue-level
local idle = p.composeMultiTrackQueueSummary({{
    {{ index = 1, done = true }},
    {{ index = 2, done = false }},
}}, "dks_extract")
assert(idle == "1/2 source jobs finished", "got " .. tostring(idle))

print("OK")
"""
    assert _run_lua(script) == "OK"


def test_patch59_nl_de_stage_terminology_consistent_and_synced():
    root_text = LANG_ROOT.read_text(encoding="utf-8")
    reaper_text = LANG_REAPER.read_text(encoding="utf-8")
    assert root_text == reaper_text, "i18n/languages.lua and scripts/reaper/i18n/languages.lua drifted"

    nl_block = re.search(r"\bnl\s*=\s*\{(.*?)\n    \},\n", root_text, re.S)
    de_block = re.search(r"\bde\s*=\s*\{(.*?)\n    \},?\n", root_text, re.S)
    assert nl_block and de_block

    for key in (
        "progress_stage_eta",
        "progress_stage_pct",
        "progress_stage_n_pct",
        "progress_stage_label_1_of_2",
        "progress_stage_label_2_of_2",
        "progress_stage_splitting_drum_kit",
        "progress_stage1_footer_summary",
        "progress_stage2_footer_summary",
    ):
        nl_m = re.search(rf'\b{key}\s*=\s*"([^"]+)"', nl_block.group(1))
        de_m = re.search(rf'\b{key}\s*=\s*"([^"]+)"', de_block.group(1))
        assert nl_m and "Stap" not in nl_m.group(1) and "stap" not in nl_m.group(1), f"NL {key}={nl_m and nl_m.group(1)}"
        assert de_m and "Schritt" not in de_m.group(1), f"DE {key}={de_m and de_m.group(1)}"
