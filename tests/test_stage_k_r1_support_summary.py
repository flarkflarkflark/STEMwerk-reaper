"""Replay sanitized K1 processing evidence through the production summary."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
COLLECTOR = ROOT / "scripts/reaper/STEMwerk_Save_Support_Bundle.lua"
FIXTURE = ROOT / "tests/support/fixtures/stage_k_r1_plus_logs.json"
LUA = shutil.which("lua5.4") or shutil.which("lua")


def summary(tmp_path, runs, health_job=None, installed_backend=None):
    if not LUA:
        pytest.skip("Lua interpreter unavailable")
    folders = {}
    for run in runs:
        root = tmp_path / "runtime_runs"
        run_dir = root / run["run"]
        job = run_dir / run.get("job", "single")
        job.mkdir(parents=True)
        folders.setdefault(str(root), set()).add(run_dir.name)
        folders.setdefault(str(run_dir), set()).add(job.name)
        for name, data in run.items():
            if name.endswith((".txt", ".jsonl", ".json")):
                (job / name).write_text(data)
    for directory in (tmp_path / "temp_logs").rglob("*"):
        if directory.is_dir():
            folders.setdefault(str(directory.parent), set()).add(directory.name)
    table = ", ".join(
        "[" + json.dumps(path) + "] = {" + ", ".join(map(json.dumps, sorted(names))) + "}"
        for path, names in folders.items()
    )
    capabilities = f'{{ BACKEND = {json.dumps(installed_backend)} }}' if installed_backend else "{}"
    src = COLLECTOR.read_text()
    assert src.endswith("runWithBusyWindow(...)\n")
    probe = tmp_path / "summary.lua"
    probe.write_text(f"""local folders = {{{table}}}
reaper = {{
    EnumerateSubdirectories = function(path, index) return (folders[path] or {{}})[index + 1] end,
    EnumerateFiles = function(path, index)
        if path == {json.dumps(str(tmp_path / "current_processing"))} then
            return ({{ {', '.join(json.dumps(path.name) for path in sorted((tmp_path / "current_processing").glob("*.json")))} }})[index + 1]
        end
    end,
}}
""" + src.removesuffix("runWithBusyWindow(...)\n")
        + f"print(table.concat(buildProcessingSummary({json.dumps(str(tmp_path))}, {capabilities}, {{}}), '\\n'))\n")
    if health_job:
        run, job = health_job
        job_dir = tmp_path / "runtime_runs" / run / job
        call = ", ".join(map(json.dumps, (str(job_dir), run, job)))
        with probe.open("a") as handle:
            handle.write(f"print(classifyWorkerJob(probeWorkerJobEvidence({call})))\n")
    return subprocess.check_output([LUA, str(probe)], text=True)


def test_recorded_workflows(tmp_path):
    result = summary(tmp_path, json.loads(FIXTURE.read_text()))
    for workflow in ("Fast", "Quality", "6-Stem", "Direct Kit", "Kit Split", "Vocals HQ", "Vocals De-Reverb"):
        assert f"PASS | {workflow} |" in result
    latest = result.split("\nRun 1\n")[0]
    assert "Workflow: Vocals De-Reverb" in latest
    assert "ViperX" in latest and "Reverb_HQ_By_FoxJoy.onnx" in latest
    assert "Outputs: 3/3" in latest
    assert "Requested device: unknown" in latest
    assert "Output validation: ok" in latest
    assert "reconstruction_validation: ok" in result
    assert "found_stems: dry_vocal,vocal_reverb,instrumental" in result
    assert "found_stems: vocals,instrumental" in result


def test_silence_skip_and_partial_failure(tmp_path):
    dereverb = json.loads(FIXTURE.read_text())[-1]
    dereverb["job"] = "1"
    dereverb["separation_log.txt"] = (
        "workflow_mode=vocal_dereverb\n"
        "vocal_dereverb_stage1_runtime=rocm\nvocal_dereverb_stage1_device=cuda:0\n"
        "vocal_dereverb_stage2_runtime=skipped_digital_silence\n"
        "vocal_dereverb_foxjoy_inference=skipped_digital_silence\n"
        "vocal_dereverb_reconstruction_max_abs=0 tolerance=0\n"
    )
    loser = {
        "run": dereverb["run"], "job": "2", "exit_code.txt": "2",
        "separation_log.txt": "workflow_mode=vocal_dereverb\nERROR: failed\n",
    }
    result = summary(tmp_path, [dereverb, loser])
    assert "Status: PARTIAL" in result
    assert "expected_stems: 6" in result
    assert "3 (partial: 1/2 jobs reported)" in result
    assert "stage2_runtime: skipped_digital_silence" in result
    assert "Output validation: partial" in result


def test_mixed_runtime_and_explicit_import_evidence(tmp_path):
    run = json.loads(FIXTURE.read_text())[-1]
    run["separation_log.txt"] += (
        "vocal_dereverb_stage2_runtime=cpu\nvocal_dereverb_stage2_device=cpu\n"
        "plus_imported_track_count=2\n"
    )
    result = summary(tmp_path, [run])
    assert "Backend runtime: mixed" in result
    assert "imported_output_count: 2" in result
    assert "Outputs: 3/3" in result


def test_failed_and_cancelled_logs_never_gain_successful_validation(tmp_path):
    run = json.loads(FIXTURE.read_text())[-1]
    run["done.txt"] = "CANCELLED"
    run["exit_code.txt"] = "1"
    run["separation_log.txt"] += "\nSTEMWERK_ERROR_CLASS=vocal_dereverb_cancelled\n"
    result = summary(tmp_path, [run])
    assert "Status: CANCELLED" in result
    assert "Output validation: unknown" in result


def test_kit_split_prefers_actual_stage_backend_and_device(tmp_path):
    run = json.loads(FIXTURE.read_text())[4]
    run["separation_log.txt"] += (
        "dks_extract_stage1_effective_runtime=cpu\n"
        "dks_extract_stage1_effective_device=cpu\n"
        "drumsep_helper_backend_runtime=rocm\n"
    )
    result = summary(tmp_path, [run])
    assert "Backend runtime: mixed" in result
    assert "stage1_device: CPU" in result
    assert "stage1_effective_backend: cpu" in result
    assert "stage2_effective_backend: rocm" in result
