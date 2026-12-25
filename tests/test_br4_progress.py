"""ViperX progress and localized presentation without model inference."""

import io
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from tests.test_br1_plus_integration import worker  # noqa: F401
from tests.test_vocal_dereverb_fidelity import mdx  # noqa: F401


ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
INTERNAL = REAPER / "_internal"
LUA = shutil.which("lua5.4") or shutil.which("lua")


@pytest.mark.parametrize("device", ["cpu", "cuda:1"])
@pytest.mark.parametrize("ceiling", [48, 94])
def test_viperx_reports_only_observed_completed_chunks(worker, monkeypatch, device, ceiling):
    events = []
    monkeypatch.setattr(worker, "emit_progress", lambda *event: events.append(event))
    log = io.StringIO()
    monkeypatch.setattr(sys, "stderr", log)

    class Engine:
        def demix(self, mix):
            assert mix == "fixture"
            if device == "cpu":
                sys.stderr.write("\r  0%|          | 0/4 [00:00<?, ?it/s]")
                sys.stderr.write("\r 25%|██▌       | 1/4 [00:10<00:30, 10s/it]")
                sys.stderr.write("\r 25%|██▌       | 1/4 [00:10<00:30, 10s/it]")
                sys.stderr.write("other log: 3/4")
                sys.stderr.write("\r 50%|█████     | 2/4 [00:20<00:20, 10s/it]")
                sys.stderr.write("\r100%|██████████| 4/4 [00:40<00:00, 10s/it]")
            else:
                for n in (0, 1, 1, 2, 0, 4):
                    self.chunk_progress(n, 4)
            return "separated"

    assert worker._demix_viperx_with_progress(Engine(), "fixture", device, "Vocals HQ", ceiling) == "separated"
    assert events == [
        (15 + (ceiling - 15) * n // 4, f"Vocals HQ: ViperX chunks {n}/4")
        for n in (1, 2, 4)
    ]
    assert sys.stderr is log
    if device == "cpu":
        assert "other log: 3/4" in log.getvalue()


def test_foxjoy_reports_phases_and_completed_windows_instead_of_estimates(worker, monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(worker, "emit_progress", lambda *event: events.append(event))
    monkeypatch.setattr(worker, "_emit_normal_runtime_evidence", lambda _: None)
    monkeypatch.setattr(worker, "_extract_dereverb_stems", lambda *_: {"dry": "fixture.wav"})

    class Separator:
        def __init__(self, **kwargs):
            self.on_progress = None

        def separate(self, *_args, **_kwargs):
            assert self.on_progress is None
            self.on_phase("model_setup_start")
            self.on_phase("separate_start")
            for count in (1, 1, 2):
                self.on_local_mdx_chunk(count, 2)
            self.on_phase("separate_end")
            return SimpleNamespace(device_used="cpu")

    monkeypatch.setattr(worker, "StemSeparator", Separator, raising=False)
    assert worker._run_vocal_dereverb_foxjoy(
        "vocals.wav", tmp_path, {"primary": "foxjoy.onnx", "spec": {}}, "cpu",
    ) == {"dry": "fixture.wav"}
    assert [percent for percent, _ in events] == [52, 56, 75, 94, 98]
    assert all(message.startswith("Stage 2/2 - De-Reverb:") for _, message in events)
    assert events[2][1].endswith("FoxJoy chunks 1/2")


def test_foxjoy_local_loop_reports_each_completed_window_after_the_forward(mdx):
    from stemwerk_core.separator import _demix_local_mdx_reverb

    engine, forwards = mdx
    observed = []

    def completed(count, total):
        assert count == len(forwards)
        observed.append((count, total))

    engine.chunk_progress = completed
    _demix_local_mdx_reverb(engine, np.full((2, 555), 0.25, dtype=np.float32))
    assert len(forwards) > 1
    assert observed == [(index + 1, len(forwards)) for index in range(len(forwards))]


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_activity_and_footer_use_progress_event_and_active_workflow(tmp_path):
    program = r'''
local workflow = dofile(arg[1])
local i18n = dofile(arg[2])
local translations = dofile(arg[3])
local combined = {workflowMode="vocal_dereverb"}
local standalone = {workflowMode="vocals_hq"}
local initial = "Stage 1/2 - Vocals HQ: separating vocals and instrumental on CUDA:0"
local chunk = "Stage 1/2 - Vocals HQ: ViperX chunks 2/8"
local phaseTwo = "Stage 2/2 - De-Reverb: checking the vocal stem"
for _, language in ipairs({"en", "nl", "de"}) do
    assert(i18n.setLanguage(language))
    assert(workflow.plusRunTitle(standalone, i18n.T) == translations[language].workflow_vocals_hq_label)
    assert(workflow.plusRunTitle(combined, i18n.T) == translations[language].workflow_vocal_dereverb_label)
    assert(workflow.plusRunTitle(nil, i18n.T) == nil)
    local label = assert(translations[language].plus_progress_audio_active)
    assert(workflow.plusActivityText(combined, initial, 15, "0:01", i18n.T):find(label, 1, true))
    assert(workflow.plusActivityText(combined, initial, 15, "1:27", i18n.T):find("1:27", 1, true))
    assert(workflow.plusActivityText(combined, chunk, 23, "1:28", i18n.T):find("2/8", 1, true))
    local validating = assert(translations[language].plus_progress_validating)
    assert(workflow.plusActivityText(combined, phaseTwo, 50, "2:00", i18n.T):find(validating, 1, true))
    local published = "Stage 2/2 - De-Reverb: three outputs validated and published"
    assert(workflow.plusActivityText(combined, published, 100, "2:02", i18n.T):find(validating, 1, true))
    assert(workflow.plusActivityText(standalone, "Vocals HQ: outputs validated", 100, "1:00", i18n.T):find(validating, 1, true))
    local checking = "Stage 1/2 - Vocals HQ: checking the graphics card with the processor"
    assert(workflow.plusActivityText(combined, checking, 15, "0:20", i18n.T):find(translations[language].plus_progress_gpu_check, 1, true))
    local silent = "Stage 2/2 - De-Reverb: digital silence, writing silent vocal stems"
    assert(workflow.plusActivityText(combined, silent, 98, "2:01", i18n.T):find(translations[language].plus_progress_silence, 1, true))
    local foxjoy = "Stage 2/2 - De-Reverb: processing FoxJoy audio"
    assert(workflow.plusActivityText(combined, foxjoy, 56, "2:00", i18n.T):find(label, 1, true))
    local foxjoyChunk = "Stage 2/2 - De-Reverb: FoxJoy chunks 1/2"
    assert(workflow.plusActivityText(combined, foxjoyChunk, 75, "2:01", i18n.T):find("1/2", 1, true))
    assert(workflow.plusActivityText(nil, initial, 15, "0:01", i18n.T) == nil)
end

DEREVERB_WORKFLOW = workflow
SW_TIMING = nil
WORKFLOW = {}
dofile(arg[4])
local file = arg[5]
local progress = {stdoutFile=file, plusRun=combined, percent=0}
WORKFLOW.configure({progressState=progress, T=i18n.T})
local f = assert(io.open(file, "w"))
f:write("PROGRESS:15:", initial, "\nPROGRESS:38:", chunk, "\nPROGRESS:29:", chunk, "\n")
f:close()
WORKFLOW.updateProgressFromFile()
assert(progress.percent == 38 and progress.rawPercent == 29)
f = assert(io.open(file, "a"))
f:write("PROGRESS:50:", phaseTwo, "\n")
f:close()
WORKFLOW.updateProgressFromFile()
assert(progress.percent == 50 and progress.stage == i18n.T("plus_progress_stage2"))
'''
    result = subprocess.run(
        [LUA, "-", str(INTERNAL / "STEMwerk_Dereverb_Workflow.lua"),
         str(INTERNAL / "STEMwerk_I18N.lua"), str(REAPER / "i18n/languages.lua"),
         str(INTERNAL / "STEMwerk_Workflow.lua"), str(tmp_path / "stdout.txt")],
        input=program, text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not LUA, reason="Lua required")
def test_cancel_remains_available_during_viperx_plateau(tmp_path):
    stdout = tmp_path / "stdout.txt"
    stdout.write_text("PROGRESS:15:Vocals HQ: separating vocals and instrumental on CPU\n")
    program = r'''
DEREVERB_WORKFLOW = dofile(arg[1])
dofile(arg[2])
PATH_SEP, WINDOW_PROCESSING, isProcessingActive = "/", "Processing", true
UI_PACING = {progressPollInterval=0.1}
local function noop() end
function uiNow() return 1 end
function pacingFrameInterval() return 0.05 end
function debugLog() end
local stopped, state
gfx = {mouse_cap=0,getchar=function() return 27 end,quit=noop}
reaper = {defer=function() error("cancelled progress scheduled another poll") end}
SW_TIMING = {mark=noop,endJob=noop,endRun=noop}
SW_LOG = {
    preserveDiagnosticsForRun=noop,
    writeCurrentProcessingState=function(_, status) state=status end,
}
HELPERS = {killProcessFromPidFile=function(path) stopped=path end}
local progress = {
    stdoutFile=arg[3], outputDir=arg[4], pidFile="worker.pid",
    plusRun={workflowMode="vocals_hq"}, workflowMode="vocals_hq", runContext={run_id="fixture"},
    running=true, windowOpen=true, percent=15,
}
WORKFLOW.configure({
    progressState=progress,T=function(key) return key end,drawProgressWindow=noop,
    handleArtAdvance=noop,captureWindowGeometry=noop,saveSettings=noop,showMessage=noop,
})
WORKFLOW.progressLoop()
assert(progress.percent == 15)
assert(state == "cancelled" and stopped == "worker.pid")
assert(not isProcessingActive and not progress.running and not progress.windowOpen and not progress.plusRun)
'''
    result = subprocess.run(
        [LUA, "-", str(INTERNAL / "STEMwerk_Dereverb_Workflow.lua"),
         str(INTERNAL / "STEMwerk_Workflow.lua"), str(stdout), str(tmp_path)],
        input=program, text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
