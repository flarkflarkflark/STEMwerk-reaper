"""Stage J2: regression tests for truthful progress, ETA, RTF, device reporting, and uniform Complete."""
from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua") or shutil.which("lua5.4")
PROGRESS = ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua"
DEREVERB_WORKFLOW = ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua"
WORKFLOW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_Workflow.lua"
MAIN_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
AUDIO_PROC = ROOT / "scripts/reaper/audio_separator_process.py"
LANG_ROOT = ROOT / "i18n/languages.lua"
LANG_PKG = ROOT / "scripts/reaper/i18n/languages.lua"
FIXTURES_AMD = ROOT / "tests/fixtures/amd_rocm_logs"


def _load_audio_proc():
    spec = importlib.util.spec_from_file_location("stemwerk_audio_proc_j2", AUDIO_PROC)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _extract_lua_function(source: str, signature: str) -> str:
    start = source.index(f"function {signature}")
    pos = start
    while True:
        match = re.search(r"\nend(?:\r?\n|\Z)", source[pos:])
        if not match:
            raise ValueError(f"Could not find closing end for function {signature}")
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


def run_lua(program: str, arg0: Path = PROGRESS) -> list[str]:
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    result = subprocess.run(
        [LUA, "-e", program, str(arg0)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()


def test_actual_work_units_and_stage_reset():
    lines = run_lua(r'''
        SETTINGS = {darkMode=true}
        T = function(key) return ({
            plus_progress_chunks="%s chunks processed",
            progress_batches="%s batches processed",
            progress_stage_eta_short="Stage ETA %s",
            progress_stage_eta_estimating="Stage ETA: estimating",
        })[key] or key end
        local p = dofile(arg[0])
        local a = p.parseWorkCounter("Stage 1/2 - Vocals HQ: ViperX chunks 36/104")
        local b = p.parseWorkCounter("Stage 2/2 - De-Reverb: FoxJoy chunks 2/5")
        local c = p.parseWorkCounter("DrumSep batches 12/24")
        assert(a.key ~= b.key and b.key ~= c.key)
        assert(p.workCounterText(a) == "36/104 chunks processed")
        assert(p.workCounterText(c) == "12/24 batches processed")
        assert(p.counterPercent(a) == 34)
        assert(p.counterPercent(p.parseWorkCounter("DrumSep batches 24/24")) == 100)
        assert(p.parseWorkCounter("Processing (1:20) [CUDA:0]") == nil)
        assert(p.parseWorkCounter("Stage 1/2 - Extracting drums: Processing (0:14) [AMD Radeon RX 9070]") == nil)
        assert(p.counterPercent(nil) == nil)
        assert(p.parseWorkCounter("DrumSep batches 25/24") == nil)
        assert(p.parseWorkCounter("ViperX chunks 1/0") == nil)
        local state = {}
        assert(p.observeCounterEta(state, p.parseWorkCounter("ViperX chunks 1/10"), 0) == nil)
        assert(p.observeCounterEta(state, p.parseWorkCounter("ViperX chunks 2/10"), 5) == nil)
        assert(p.observeCounterEta(state, p.parseWorkCounter("ViperX chunks 3/10"), 10) == 35)
        assert(p.observeCounterEta(state, p.parseWorkCounter("ViperX chunks 3/10"), 40) == nil)
        assert(p.observeCounterEta(state, b, 41) == nil)
        assert(p.observeCounterEta(state, p.parseWorkCounter("FoxJoy chunks 1/5"), 42) == nil)
        assert(p.observeCounterEta(state, nil, 43) == nil)
        assert(state.counterEtaId == nil)
        print("PASS")
    ''')
    assert lines == ["PASS"]


def test_demucs_eta_covers_every_pass_like_the_percentage():
    """htdemucs_ft runs four passes: the estimate is for all of them, not the running one."""
    lines = run_lua(r'''
        SETTINGS = {darkMode=true}; T = function(k) return k end
        local p = dofile(arg[0])
        local function at(count, pass)
            return p.parseWorkCounter("Demucs segments " .. count .. "/40 pass " .. pass .. "/4 (pass-local)")
        end
        local s = {}
        assert(p.observeCounterEta(s, at(10, 1), 0) == nil)
        assert(p.observeCounterEta(s, at(20, 1), 10) == nil)
        -- One second a segment: 10 left in this pass and three more passes of 40.
        assert(p.observeCounterEta(s, at(30, 1), 20) == 130)
        -- The next pass continues the measurement instead of starting over
        -- (110 remain, smoothed with the 130 before it).
        assert(p.observeCounterEta(s, at(10, 2), 40) == 126)
        assert(p.observeCounterEta(s, at(40, 4), 160) == nil)
        -- A new run starts again.
        assert(p.observeCounterEta(s, at(1, 1), 200) == nil)
        assert(s.counterEtaObservations == 1)
        -- One pass (Fast, 6-Stem) is as before.
        local one = {}
        local function single(count)
            return p.parseWorkCounter("Demucs segments " .. count .. "/42 pass 1/1 (pass-local)")
        end
        assert(p.observeCounterEta(one, single(2), 0) == nil)
        assert(p.observeCounterEta(one, single(7), 5) == nil)
        assert(p.observeCounterEta(one, single(12), 10) == 30)
        print("PASS")
    ''')
    assert lines == ["PASS"]


def test_invalid_time_and_unknown_totals_never_estimate():
    lines = run_lua(r'''
        SETTINGS = {darkMode=true}; T = function(k) return k end
        local p = dofile(arg[0])
        local c = p.parseWorkCounter("DrumSep batches 1/8")
        local s = {}
        assert(p.observeCounterEta(s, c, 10) == nil)
        assert(p.observeCounterEta(s, p.parseWorkCounter("DrumSep batches 2/8"), 9) == nil)
        assert(p.observeCounterEta(s, c, 0/0) == nil)
        assert(p.parseWorkCounter("DrumSep batches 1/?") == nil)
        print("PASS")
    ''')
    assert lines == ["PASS"]


def test_single_activity_preserves_elapsed_and_estimating_eta_across_workflows():
    lines = run_lua(r'''
        SETTINGS = {darkMode=true}
        T = function(k) return ({
            plus_progress_chunks="%s chunks processed",
            progress_batches="%s batches processed",
            progress_stage_eta_short="Stage ETA %s",
            progress_stage_eta_estimating="Stage ETA: estimating",
            progress_stage_processing="Processing",
            progress_stage_label_1_of_2="Stage 1/2",
            progress_stage_extracting_drums="Isolating drums…",
        })[k] or k end
        local p = dofile(arg[0])
        p.configure({ progressState = { workflowSource = "normal" } })
        local fmt = function(sec) return string.format("%d:%02d", math.floor(sec/60), sec%60) end

        -- Counter present without ETA yet -> preserves elapsed and honest estimating state
        local c = p.parseWorkCounter("DrumSep batches 1/12")
        local txt = p.buildSingleActivityText({
            counter = c, counterEta = nil, elapsed = "0:06", etaFormatter = fmt
        })
        assert(txt == "1/12 batches processed · 0:06 · Stage ETA: estimating", txt)

        -- Counter present with ETA -> includes elapsed + Stage ETA
        local txt2 = p.buildSingleActivityText({
            counter = c, counterEta = 42, elapsed = "0:18", etaFormatter = fmt
        })
        assert(txt2 == "1/12 batches processed · 0:18 · Stage ETA 0:42", txt2)

        -- Normal unmeasured Processing -> keeps phase & elapsed, no invented % or ETA
        local txt3 = p.buildSingleActivityText({
            counter = nil, rawStage = "Processing (0:19) [AMD Radeon RX 9070]", elapsed = "0:20"
        })
        assert(txt3 == "Processing · 0:19", txt3)

        -- Kit Split Stage 1 -> preserves stage prefix and elapsed
        p.configure({ progressState = { workflowSource = "dks_extract" } })
        assert(p.normalizeProgressStage("Stage 1/2 - Extracting drums: Processing (0:12) [RX 9070]") == "Stage 1/2: Isolating drums…")
        local txt4 = p.buildSingleActivityText({
            counter = nil, rawStage = "Stage 1/2 - Extracting drums: Processing (0:12) [RX 9070]", elapsed = "0:13"
        })
        assert(txt4:find("0:12", 1, true), txt4)

        -- Plus stage detection independent of arbitrary 50% threshold
        assert(p.inferPlusStageIndex("vocal_dereverb", "Stage 2/2 - De-Reverb: FoxJoy chunks 1/4", 20) == 2)
        assert(p.inferPlusStageIndex("vocal_dereverb", "Stage 1/2 - Vocals HQ: ViperX chunks 4/4", 60) == 1)
        print("PASS")
    ''')
    assert lines == ["PASS"]


def test_recorded_logs_and_mixed_stage_uniform_complete(tmp_path: Path):
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    mixed_log = tmp_path / "kit_split_mixed.log"
    mixed_log.write_text(
        "\n".join([
            "workflow_mode=drumkit",
            "workflow_source=dks_extract",
            "dks_extract_stage1_runtime=normal",
            "dks_extract_stage1_device=cuda:0",
            "dks_extract_stage1_device_name=AMD Radeon RX 9070",
            "dks_extract_stage1_effective_runtime=rocm",
            "dks_extract_stage1_effective_device=cuda:0",
            "dks_extract_stage1_effective_device_name=AMD Radeon RX 9070",
            "dks_extract_stage2_runtime=drumsep",
            "dks_extract_stage2_device=cpu",
            "drumsep_runtime_selected=cpu",
            "drumsep_gpu_capable=no",
            "drumsep_device_names=AMD Radeon RX 9070|AMD Radeon 780M Graphics",
            "backend_runtime=cpu",
            "effective_device=cpu",
        ]) + "\n",
        encoding="utf-8",
    )
    silence_vd_log = tmp_path / "vd_silence.log"
    silence_vd_log.write_text(
        "\n".join([
            "runtime_selected=rocm",
            "backend_runtime=rocm",
            "selected_device=cuda:0",
            "selected_device_name=AMD Radeon RX 9070",
            "vocal_dereverb_stage1_runtime=rocm",
            "vocal_dereverb_stage1_device=cuda:0",
            "vocal_dereverb_foxjoy_inference=skipped_digital_silence",
            "vocal_dereverb_stage2_runtime=skipped_digital_silence",
        ]) + "\n",
        encoding="utf-8",
    )

    harness = "\n".join([
        'function trPlural(count, _one, _many, oneFb, manyFb) return count == 1 and oneFb or manyFb end',
        'function T(k) return nil end',
        'function isDrumKitWorkflowActive() return false end',
        'function isDrumKitResultCopy() return false end',
        'function getRuntimeModeLabel(data) return (data.sequentialMode and "Sequential" or "Parallel"), "", "" end',
        'progressState = {}',
        'resultWindowState = { selectedStems = {} }',
        _extract_lua_function(main_src, "trSafeValue"),
        _extract_lua_function(main_src, "formatUserFacingProcessingDeviceLabel"),
        _extract_lua_function(main_src, "executionBackendToken"),
        _extract_lua_function(main_src, "parseRuntimeMetadataFromLogFile"),
        _extract_lua_function(main_src, "attachResultRuntimeMetadata"),
        _extract_lua_span(main_src, "sanitizeUserFacingMethodLabel", "resolveSingleTrackMethodLabel"),
        _extract_lua_function(main_src, "resultMethodReportingText"),
        _extract_lua_function(main_src, "formatFailedJobIndices"),
        _extract_lua_function(main_src, "failedJobsLine"),
        _extract_lua_function(main_src, "buildResultMessageLines"),
        f'''
        -- 1. Recorded fixture: direct_kit_cpu_via_rocm.log -> must never show RX 9070 on CPU
        local cpuInfo = parseRuntimeMetadataFromLogFile({str(FIXTURES_AMD / "direct_kit_cpu_via_rocm.log")!r}, 0)
        assert(cpuInfo.runtimeSelected == "cpu", tostring(cpuInfo.runtimeSelected))
        local mCpu, bCpu, dCpu = resolveResultReportingTriple({{
            runtimeSelected = cpuInfo.runtimeSelected,
            backendRuntime = cpuInfo.backendRuntime,
            effectiveDevice = cpuInfo.effectiveDevice,
            deviceName = cpuInfo.devName,
        }})
        assert(mCpu == "CPU" and bCpu == "" and dCpu == "", mCpu .. "|" .. bCpu .. "|" .. dCpu)

        -- 2. Recorded fixture: direct_kit_gpu_rocm.log -> resolves RX 9070 from ROCm cuda:0
        local gpuInfo = parseRuntimeMetadataFromLogFile({str(FIXTURES_AMD / "direct_kit_gpu_rocm.log")!r}, 0)
        assert(gpuInfo.runtimeSelected == "rocm")
        local mGpu, bGpu, dGpu = resolveResultReportingTriple({{
            runtimeSelected = gpuInfo.runtimeSelected,
            backendRuntime = gpuInfo.backendRuntime,
            effectiveDevice = gpuInfo.effectiveDevice,
            deviceName = gpuInfo.devName,
        }})
        assert(mGpu == "GPU" and bGpu == "AMD ROCm" and dGpu == "AMD Radeon RX 9070", mGpu .. "|" .. bGpu .. "|" .. dGpu)

        -- 3. Mixed-stage Kit Split (Stage 1 ROCm RX 9070, Stage 2 CPU) -> reports both stages
        local mixInfo = parseRuntimeMetadataFromLogFile({str(mixed_log)!r}, 0)
        resultWindowState.messageData = {{
            kind = "single",
            drumKitCopy = true,
            stemsCreated = 3,
            sourceCount = 1,
            sourceKind = "items",
            generatedOutputs = 6,
            sourceJobsSucceeded = 1,
            sourceJobsTotal = 1,
            workflowLabel = "Kit Split",
            workflowModel = "htdemucs + DrumSep",
            outputModeKey = "result_output_mode_new_tracks",
            sourceHandlingKey = "result_source_kept",
            totalTimeSec = 25,
            realtimeFactor = 1.6,
            runtimeSelected = mixInfo.runtimeSelected,
            backendRuntime = mixInfo.backendRuntime,
            effectiveDevice = mixInfo.effectiveDevice,
            deviceName = mixInfo.devName,
            stage1Runtime = mixInfo.stage1Runtime,
            stage1DeviceName = mixInfo.stage1DeviceName,
            stage2Runtime = mixInfo.stage2Runtime,
            stage2DeviceName = mixInfo.stage2DeviceName,
        }}
        local mixLines = table.concat(buildResultMessageLines(), "\\n")
        assert(mixLines:find("Method: Mixed (GPU + CPU)", 1, true), mixLines)
        assert(mixLines:find("Backend: AMD ROCm + CPU", 1, true), mixLines)
        assert(mixLines:find("Workflow: Kit Split (htdemucs + DrumSep)", 1, true), mixLines)
        assert(mixLines:find("Generated: 6 | Imported: 3 | Jobs: 1/1", 1, true), mixLines)
        assert(mixLines:find("Stage 1: AMD ROCm (AMD Radeon RX 9070) | Stage 2: CPU", 1, true), mixLines)

        -- 4. Vocal De-Reverb skipped digital silence Stage 2 (must NOT report Mixed)
        local vdInfo = parseRuntimeMetadataFromLogFile({str(silence_vd_log)!r}, 0)
        resultWindowState.messageData = {{
            kind = "single",
            drumKitCopy = false,
            stemsCreated = 2,
            sourceCount = 1,
            sourceKind = "items",
            generatedOutputs = 3,
            sourceJobsSucceeded = 1,
            sourceJobsTotal = 1,
            workflowLabel = "Vocal De-Reverb",
            workflowModel = "ViperX + FoxJoy",
            outputModeKey = "result_output_mode_new_tracks",
            sourceHandlingKey = "result_track_muted",
            totalTimeSec = 10,
            realtimeFactor = 3.0,
            runtimeSelected = vdInfo.runtimeSelected,
            backendRuntime = vdInfo.backendRuntime,
            effectiveDevice = vdInfo.effectiveDevice,
            deviceName = vdInfo.devName,
            stage1Runtime = vdInfo.stage1Runtime,
            stage1DeviceName = vdInfo.stage1DeviceName,
            stage2Runtime = vdInfo.stage2Runtime,
            stage2DeviceName = vdInfo.stage2DeviceName,
            stage2Status = vdInfo.stage2Status,
        }}
        local vdLines = table.concat(buildResultMessageLines(), "\\n")
        assert(vdLines:find("Method: GPU", 1, true), vdLines)
        assert(vdLines:find("Backend: AMD ROCm | Device: AMD Radeon RX 9070", 1, true), vdLines)
        assert(vdLines:find("Generated: 3 | Imported: 2 | Jobs: 1/1", 1, true), vdLines)
        assert(vdLines:find("Stage 1: AMD ROCm (AMD Radeon RX 9070) | Stage 2: Skipped (digital silence)", 1, true), vdLines)

        -- 5. Partial multi-track failure keeps partial status and failed job IDs distinct
        resultWindowState.messageData = {{
            kind = "multi_new_tracks",
            drumKitCopy = true,
            resultStatus = "partial",
            successfulJobs = 1,
            totalJobs = 2,
            actualOutputs = 6,
            expectedOutputs = 12,
            failedJobIndices = "2",
            generatedOutputs = 6,
            stemsCreated = 6,
            workflowLabel = "Kit Split",
            workflowModel = "htdemucs + DrumSep",
        }}
        local pLines = table.concat(buildResultMessageLines(), "\\n")
        assert(pLines:find("1 of 2 sources processed", 1, true), pLines)
        assert(pLines:find("Failed job: #2", 1, true), pLines)
        print("PASS")
        ''',
    ])
    proc = subprocess.run([LUA, "-"], input=harness, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "PASS"


def test_python_chunk_granularity_and_plus_cpu_evidence(monkeypatch):
    mod = _load_audio_proc()
    # Chunk progress emits on every chunk count increment for long tracks
    progress_events = []
    monkeypatch.setattr(mod, "emit_progress", lambda pct, detail: progress_events.append((pct, detail)))
    class _FakeEngine:
        def demix(self, mix):
            for c in range(1, 105):
                pct = c * 100 // 104
                print(f"{pct:3d}%|###| {c}/104 [00:01<00:01, 5.0it/s]", file=sys.stderr)
            return {"vocals": mix, "instrumental": mix}
    import numpy as np
    mod._demix_viperx_with_progress(_FakeEngine(), np.zeros((2, 32), dtype=np.float32), "cpu", "Stage 1/2 - Vocals HQ", 48)
    chunks = [d for _, d in progress_events if "ViperX chunks " in d]
    assert len(chunks) == 104
    assert chunks[0].endswith("1/104") and chunks[-1].endswith("104/104")

    # _resolve_plus_device CPU path reports explicit CPU evidence to stderr
    monkeypatch.setattr(mod, "_split_list", lambda s: [x for x in str(s).split(",") if x])
    monkeypatch.setattr(mod, "_plus_cpu_qualified", lambda: True)
    err_buf = io.StringIO()
    with redirect_stderr(err_buf):
        dev, backend = mod._resolve_plus_device("cpu", "", "vocals_hq", report=True)
    assert (dev, backend) == ("cpu", "cpu")
    err_text = err_buf.getvalue()
    assert "runtime_selected=cpu" in err_text
    assert "selected_device_name=CPU" in err_text


def test_check_separation_done_gate_and_i18n_symmetry():
    root_bytes = LANG_ROOT.read_bytes()
    pkg_bytes = LANG_PKG.read_bytes()
    assert root_bytes == pkg_bytes
    text = root_bytes.decode("utf-8")
    new_keys = (
        "progress_stage_pct",
        "progress_stage_n_pct",
        "progress_stage_eta_short",
        "progress_stage_eta_estimating",
        "progress_overall_jobs_pct",
        "progress_queue_eta",
        "mt_footer_est_speed_line",
        "result_workflow_model_line",
        "result_workflow_only_line",
        "result_output_mode_part",
        "result_output_mode_new_tracks",
        "result_output_mode_in_place_takes",
        "result_output_mode_in_place_exploded",
        "result_output_mode_time_selection",
        "result_source_handling_part",
        "result_source_kept",
        "result_generated_outputs_part",
        "result_imported_stems_part",
        "result_source_jobs_part",
        "result_stages_line",
        "result_stage2_skipped_silence",
        "result_method_mixed_gpu_cpu",
        "result_method_mixed_gpu",
        "result_device_generic_cpu",
        "progress_backend_initializing",
        "plus_stage_dereverb_short",
    )
    for key in new_keys:
        matches = re.findall(rf"^\s*{re.escape(key)}\s*=\s*\"([^\"]*)\"", text, flags=re.MULTILINE)
        assert len(matches) == 3, f"expected EN/NL/DE translations for {key}, found {len(matches)}"
        specs = [re.findall(r"%(?:\.\d+)?[dfs]", m) for m in matches]
        assert specs[0] == specs[1] == specs[2], f"placeholder mismatch across languages for {key}: {specs}"

    # Verify stage-local 100% never triggers checkSeparationDone without done.txt or exit_code.txt
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    wf_src = WORKFLOW_LUA.read_text(encoding="utf-8")
    check_fn = _extract_lua_function(wf_src, "WORKFLOW.checkSeparationDone")
    script = "\n".join([
        'PATH_SEP = "/"',
        'WORKFLOW = {}',
        'C = { progressState = { outputDir = "/tmp/nonexistent-j2-gate-check", percent = 100 } }',
        check_fn,
        'assert(WORKFLOW.checkSeparationDone() == false)',
        'print("PASS")',
    ])
    proc = subprocess.run([LUA, "-"], input=script, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "PASS"


def test_j2_r1_plus_legends_cpu_identity_mixed_and_processing_visibility(tmp_path, monkeypatch):
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    main_src = MAIN_LUA.read_text(encoding="utf-8")
    mod_path = str(ROOT / "scripts/reaper/_internal/STEMwerk_Progress_Render.lua")
    dereverb_wf_path = str(ROOT / "scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua")
    lang_path = str(LANG_PKG)

    cpu_log = tmp_path / "cpu_verified.log"
    cpu_log.write_text(
        "\n".join([
            "runtime_selected=cpu",
            "backend=cpu",
            "selected_device=cpu",
            "selected_device_name=CPU",
            "cpu_device_name=AMD Ryzen 9 7950X 16-Core Processor",
        ]) + "\n",
        encoding="utf-8",
    )
    vd_mixed_log = tmp_path / "vd_mixed.log"
    vd_mixed_log.write_text(
        "\n".join([
            "runtime_selected=rocm",
            "backend=rocm",
            "selected_device=cuda:0",
            "selected_device_name=AMD Radeon RX 9070",
            "vocal_dereverb_stage1_runtime=rocm",
            "vocal_dereverb_stage1_device=cuda:0",
            "vocal_dereverb_stage2_runtime=cpu",
            "vocal_dereverb_stage2_device=cpu",
            "cpu_device_name=AMD Ryzen 9 7950X 16-Core Processor",
        ]) + "\n",
        encoding="utf-8",
    )

    display_start = main_src.index("local STEM_NAME_KEY_BY_ID")
    display_end = main_src.index("\nend\n", display_start) + 5
    display_block = main_src[display_start:display_end]

    harness = "\n".join([
        'gfx = { w = 720, h = 500, measurestr = function() return 40 end, setfont = function() end, set = function() end, rect = function() end, drawstr = function() end }',
        'reaper = {}',
        'SETTINGS = { darkMode = true, visualFX = false, language = "en" }',
        'THEME = { text = {1,1,1}, textDim = {0.8,0.8,0.8}, inputBg = {0.1,0.1,0.1}, border = {0.4,0.4,0.4} }',
        f'local LANGS = dofile({lang_path!r})',
        'function T(k) local tbl = LANGS[SETTINGS.language] or LANGS.en; return tbl[k] end',
        'function trPlural(count, _one, _many, oneFb, manyFb) return count == 1 and oneFb or manyFb end',
        'function isDrumKitWorkflowActive() return false end',
        'function isDrumKitResultCopy() return false end',
        'function getRuntimeModeLabel(data) return (data.sequentialMode and "Sequential" or "Parallel"), "", "" end',
        'progressState = {}',
        'resultWindowState = { selectedStems = {} }',
        f'local UI_PROGRESS = dofile({mod_path!r})',
        f'local DEREVERB_WF = dofile({dereverb_wf_path!r})',
        _extract_lua_function(main_src, "trSafeValue"),
        _extract_lua_function(main_src, "formatUserFacingProcessingDeviceLabel"),
        _extract_lua_function(main_src, "executionBackendToken"),
        _extract_lua_function(main_src, "parseRuntimeMetadataFromLogFile"),
        _extract_lua_function(main_src, "attachResultRuntimeMetadata"),
        _extract_lua_span(main_src, "sanitizeUserFacingMethodLabel", "resolveSingleTrackMethodLabel"),
        _extract_lua_function(main_src, "resultMethodReportingText"),
        _extract_lua_function(main_src, "formatFailedJobIndices"),
        _extract_lua_function(main_src, "failedJobsLine"),
        display_block,
        _extract_lua_function(main_src, "buildResultMessageLines"),
        f'''
        -- 1. Plus Complete stem display names in EN/NL/DE, with and without .name field
        for _, lang in ipairs({{ "en", "nl", "de" }}) do
            SETTINGS.language = lang
            for _, mode in ipairs({{ "vocals_hq", "vocal_dereverb" }}) do
                local stems = DEREVERB_WF.plusStemSet(mode, function(k) return T(k) or k end)
                assert(#stems >= 2)
                for _, stem in ipairs(stems) do
                    local lbl = getStemDisplayName(stem)
                    assert(lbl and lbl ~= "", "Empty Plus stem label for " .. mode .. "/" .. lang .. "/" .. tostring(stem.id))
                    local nameless = {{ id = stem.id, labelKey = stem.labelKey, file = stem.file, color = stem.color, selected = true }}
                    local lbl2 = getStemDisplayName(nameless)
                    assert(lbl2 == lbl, "Missing nameless label fallback for " .. mode .. "/" .. lang .. "/" .. tostring(stem.id))
                    local idOnly = {{ id = stem.id, color = stem.color, selected = true }}
                    local lbl3 = getStemDisplayName(idOnly)
                    assert(lbl3 and lbl3 ~= "" and lbl3 ~= stem.id, "ID-only stem fallback failed for " .. mode .. "/" .. lang .. "/" .. tostring(stem.id) .. " got " .. tostring(lbl3))
                end
            end
        end
        SETTINGS.language = "en"

        -- 2. Verified CPU identity on CPU Complete (without leaking GPU or breaking triple contract)
        local cpuInfo = parseRuntimeMetadataFromLogFile({str(cpu_log)!r}, 0)
        assert(cpuInfo.cpuDeviceName == "AMD Ryzen 9 7950X 16-Core Processor", tostring(cpuInfo.cpuDeviceName))
        resultWindowState.messageData = {{
            kind = "single",
            drumKitCopy = false,
            stemsCreated = 6,
            sourceCount = 1,
            sourceKind = "items",
            generatedOutputs = 6,
            sourceJobsSucceeded = 1,
            sourceJobsTotal = 1,
            workflowLabel = "6-Stem",
            workflowModel = "htdemucs_6s",
            outputModeKey = "result_output_mode_new_tracks",
            sourceHandlingKey = "result_source_kept",
            totalTimeSec = 18,
            realtimeFactor = 0.85,
            runtimeSelected = cpuInfo.runtimeSelected,
            backendRuntime = cpuInfo.backendRuntime,
            effectiveDevice = cpuInfo.effectiveDevice,
            deviceName = cpuInfo.devName,
            cpuDeviceName = cpuInfo.cpuDeviceName,
        }}
        local cpuRendered = table.concat(buildResultMessageLines(), "\\n")
        assert(cpuRendered:find("Method: CPU", 1, true), cpuRendered)
        assert(cpuRendered:find("Backend: CPU | Device: AMD Ryzen 9 7950X 16-Core Processor", 1, true), cpuRendered)
        assert(not cpuRendered:find("RX 9070", 1, true), cpuRendered)

        -- Generic CPU fallback when verified CPU model is unavailable
        resultWindowState.messageData.cpuDeviceName = ""
        local cpuGeneric = table.concat(buildResultMessageLines(), "\\n")
        assert(cpuGeneric:find("Backend: CPU | Device: Generic CPU", 1, true), cpuGeneric)

        -- 3. Vocal De-Reverb mixed execution (Stage 1 ROCm + Stage 2 CPU)
        local vdmInfo = parseRuntimeMetadataFromLogFile({str(vd_mixed_log)!r}, 0)
        resultWindowState.messageData = {{
            kind = "single",
            drumKitCopy = false,
            stemsCreated = 3,
            sourceCount = 1,
            sourceKind = "items",
            generatedOutputs = 3,
            sourceJobsSucceeded = 1,
            sourceJobsTotal = 1,
            workflowLabel = "Vocal De-Reverb",
            workflowModel = "ViperX + FoxJoy",
            outputModeKey = "result_output_mode_new_tracks",
            sourceHandlingKey = "result_track_muted",
            totalTimeSec = 14,
            realtimeFactor = 1.8,
            runtimeSelected = vdmInfo.runtimeSelected,
            backendRuntime = vdmInfo.backendRuntime,
            effectiveDevice = vdmInfo.effectiveDevice,
            deviceName = vdmInfo.devName,
            cpuDeviceName = vdmInfo.cpuDeviceName,
            stage1Runtime = vdmInfo.stage1Runtime,
            stage1DeviceName = vdmInfo.stage1DeviceName,
            stage2Runtime = vdmInfo.stage2Runtime,
            stage2DeviceName = vdmInfo.stage2DeviceName,
        }}
        local vdmRendered = table.concat(buildResultMessageLines(), "\\n")
        assert(vdmRendered:find("Method: Mixed (GPU + CPU)", 1, true), vdmRendered)
        assert(vdmRendered:find("Backend: AMD ROCm + CPU", 1, true), vdmRendered)
        assert(vdmRendered:find("Stage 1: AMD ROCm (AMD Radeon RX 9070) | Stage 2: CPU (AMD Ryzen 9 7950X 16-Core Processor)", 1, true), vdmRendered)

        -- 4. Processing hardware visibility (actual backend/device, never predicted Auto)
        local hwInit = UI_PROGRESS.formatProcessingHardwareSummary({{
            normalizedDeviceRequest = "auto",
            footerDeviceDetail = "",
            sanitizeMethodFn = sanitizeUserFacingMethodLabel,
            resolveDeviceFn = resolveResultDeviceName,
        }})
        assert(hwInit == "Backend: initializing...", tostring(hwInit))
        assert(not hwInit:lower():find("auto", 1, true), tostring(hwInit))

        local hwPlusGpu = UI_PROGRESS.formatProcessingHardwareSummary({{
            stageIdx = 1,
            stage1Runtime = "rocm",
            stage1DeviceName = "AMD Radeon RX 9070",
            runtimeSelected = "rocm",
            deviceName = "AMD Radeon RX 9070",
            sanitizeMethodFn = sanitizeUserFacingMethodLabel,
            resolveDeviceFn = resolveResultDeviceName,
        }})
        assert(hwPlusGpu == "AMD ROCm · AMD Radeon RX 9070", tostring(hwPlusGpu))

        local hwPlusStage2Cpu = UI_PROGRESS.formatProcessingHardwareSummary({{
            stageIdx = 2,
            stage1Runtime = "rocm",
            stage1DeviceName = "AMD Radeon RX 9070",
            stage2Runtime = "cpu",
            cpuDeviceName = "AMD Ryzen 9 7950X 16-Core Processor",
            runtimeSelected = "cpu",
            sanitizeMethodFn = sanitizeUserFacingMethodLabel,
            resolveDeviceFn = resolveResultDeviceName,
        }})
        assert(hwPlusStage2Cpu == "CPU · AMD Ryzen 9 7950X 16-Core Processor", tostring(hwPlusStage2Cpu))
        print("PASS")
        ''',
    ])
    proc = subprocess.run([LUA, "-"], input=harness, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "PASS"

    # 5. Python _emit_cpu_device_identity and _resolve_plus_device CPU identity emission
    mod = _load_audio_proc()
    monkeypatch.setattr(mod, "_resolve_verified_cpu_device_name", lambda: "AMD Ryzen Test CPU")
    monkeypatch.setattr(mod, "_split_list", lambda s: [x for x in str(s).split(",") if x])
    monkeypatch.setattr(mod, "_plus_cpu_qualified", lambda: True)
    err_buf = io.StringIO()
    with redirect_stderr(err_buf):
        mod._resolve_plus_device("cpu", "", "vocals_hq", report=True)
    assert "cpu_device_name=AMD Ryzen Test CPU" in err_buf.getvalue()

