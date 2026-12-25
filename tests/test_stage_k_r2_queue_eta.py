"""Queue ETA must follow concurrent workers' measured remaining work."""

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua")
pytestmark = pytest.mark.skipif(LUA is None, reason="Lua is required")


def test_queue_eta_uses_the_active_critical_path():
    source = (ROOT / "scripts/reaper/STEMwerk.lua").read_text()
    start = source.index("function estimateQueueEta(")
    finish = source.index("\nend", start) + len("\nend")
    script = source[start:finish] + r'''
        local function active(eta, unit, stage, mode, route, pass, passes)
            return {
                startTime = 1, counterEta = eta, stage = stage,
                workflowMode = mode, workflowSource = route,
                counter = { key = unit, pass = pass, passes = passes, count = 1, total = 4 },
            }
        end
        local done = { done = true, audioDuration = 4 }
        local short = active(23, "Demucs:segments", "Demucs segments", nil, nil, 1, 1)
        local long = active(77, "Demucs:segments", "Demucs segments", nil, nil, 1, 1)
        short.audioDuration, long.audioDuration = 4, 13
        assert(estimateQueueEta({ short, long }) == 77)
        assert(estimateQueueEta({ done, long }) == 77)
        long.counterEta = 29
        assert(estimateQueueEta({ done, long }) == 29)
        assert(estimateQueueEta({ done, long, {} }) == 0)
        assert(estimateQueueEta({ done, { startTime = 1 } }) == 0)
        assert(estimateQueueEta({ done, active(12, "Demucs:segments", "", nil, nil, 2, 4) }) == 0)
        assert(estimateQueueEta({ done, active(12, "Demucs:segments", "", nil, "dks_extract", 1, 1) }) == 0)
        assert(estimateQueueEta({ done, active(66, "ViperX:chunks", "", "vocal_dereverb") }) == 0)
        assert(estimateQueueEta({ done, active(22, "FoxJoy:chunks", "", "vocal_dereverb") }) == 22)
        assert(estimateQueueEta({ done, active(19, "DrumSep:batches", "", nil, "dks_extract") }) == 19)
        assert(estimateQueueEta({ done, active(0, "DrumSep:batches", "", nil, "dks_extract") }) == 0)
        assert(estimateQueueEta({ done }) == 0)
        -- A pass-local estimate covers the passes still to come, so it counts in any pass.
        local early = active(90, "Demucs:segments", "", nil, nil, 1, 4)
        early.counter.passLocal = true
        assert(estimateQueueEta({ done, early }) == 90)
    '''
    result = subprocess.run([LUA, "-"], input=script, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
