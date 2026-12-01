"""Test linked operation, job, and import evidence through the collector."""

import json

import pytest

from tests.test_stage_k_r1_support_summary import FIXTURE, summary


def test_linked_plus_jobs_keep_identity_counts_and_partial_operation(tmp_path):
    base = json.loads(FIXTURE.read_text())[-1]
    name = base["run"]
    jobs = []
    for index in (1, 2):
        record = dict(base, job=f"item_{index}")
        identity = {"run_id": "operation", "job_id": record["job"]}
        record["worker_context.json"] = json.dumps(dict(identity, schema=1, run_dir_name=name))
        record["timing_events.jsonl"] = "\n".join(map(json.dumps, [
            dict(identity, event="python_launch", time=100 + index, audio_dur=index * 4, mode="sequential"),
            dict(identity, event="import_end", time=200 + index, created=1 if index == 1 else 0),
        ]))
        jobs.append(record)
    marker = tmp_path / "current_processing"
    marker.mkdir()
    (marker / "operation.json").write_text(json.dumps({
        "schema": 1, "run_id": "operation", "run_dir_name": name,
        "status": "partial", "job_count": 2, "wall_clock_total": 101,
    }))
    result = summary(tmp_path, jobs)
    assert "operation_id: operation" in result
    assert "Status: PARTIAL" in result
    assert "jobs: 2" in result
    assert "imported_output_count: 1" in result
    assert "total_source_duration: 12.0s" in result
    assert "realtime_factor: 0.12x" in result
    assert "job: item_1 |" in result and "job: item_2 |" in result


def test_stale_running_marker_and_unmatched_import_count(tmp_path):
    run = json.loads(FIXTURE.read_text())[-1]
    record = {"schema": 1, "run_id": "real", "job_id": "single", "run_dir_name": run["run"]}
    run["worker_context.json"] = json.dumps(record)
    run["timing_events.jsonl"] = json.dumps({
        "run_id": "different", "job_id": "single", "event": "import_end", "time": 100, "created": 99,
    })
    marker = tmp_path / "current_processing"
    marker.mkdir()
    (marker / "real.json").write_text(json.dumps(dict(record, status="running", started_utc="2026-01-01T00:00:00Z")))
    result = summary(tmp_path, [run])
    assert "Status: PASS" in result
    assert "processing_marker: stale_running" in result
    assert "imported_output_count: unknown" in result


def test_vocal_dereverb_worker_health_uses_its_published_contract(tmp_path):
    run = dict(json.loads(FIXTURE.read_text())[-1], run="STEMwerk_1796011066_57572367_5")
    run["timing_events.jsonl"] = json.dumps({
        "job_dir": str(tmp_path / "runtime_runs" / run["run"] / "single"),
        "event": "python_launch", "time": 100,
    })
    result = summary(tmp_path, [run], health_job=(run["run"], "single"))
    assert result.splitlines()[-1] == "success\tjob_success_contract_met"


def test_installed_rocm_does_not_fill_unobserved_backend(tmp_path):
    result = summary(tmp_path, [{
        "run": "STEMwerk_1796011066_57572367_5",
        "separation_log.txt": "workflow_mode=vocals_hq\nrequested_device=auto\n",
    }], installed_backend="rocm")
    assert "installed_runtime_backend: rocm" in result
    assert "\nbackend: unknown" in result
    assert "Backend runtime: unknown" in result
    assert "Device: unknown" in result


@pytest.mark.parametrize(("terminal", "expected"), [
    ("completed", "PASS"), ("partial", "PARTIAL"), ("failed", "FAIL"),
    ("cancelled", "CANCELLED"), ("running", "FAIL"), (None, "FAIL"),
])
def test_correlated_terminal_status_precedes_exit_143(tmp_path, terminal, expected):
    job = {
        "run": "STEMwerk_1796011066_57572367_5",
        "exit_code.txt": "143", "separation_log.txt": "workflow_mode=vocal_dereverb\n",
    }
    identity = dict(schema=1, run_dir_name=job["run"], run_id="operation", job_id="single")
    job["worker_context.json"] = json.dumps(identity)
    if terminal:
        marker = tmp_path / "current_processing"
        marker.mkdir()
        (marker / "operation.json").write_text(json.dumps(dict(identity, status=terminal)))
    result = summary(tmp_path, [job])
    assert f"Status: {expected}" in result
    assert ("Reason: user_cancel" in result) == (expected == "CANCELLED")


@pytest.mark.parametrize("conflict", ["missing", "other_operation", "wrong_job"])
def test_unlinked_cancel_marker_does_not_supply_intent(tmp_path, conflict):
    run = "STEMwerk_1796011066_57572367_5"
    identity = dict(schema=1, run_dir_name=run, run_id="operation", job_id="item_1")
    first = {"run": run, "job": "item_1", "exit_code.txt": "143"}
    second = {"run": run, "job": "item_2", "exit_code.txt": "143"}
    if conflict != "missing":
        first["worker_context.json"] = json.dumps(identity)
        second["worker_context.json"] = json.dumps(dict(identity,
            run_id="other" if conflict == "other_operation" else "operation",
            job_id="item_2" if conflict == "other_operation" else "item_1"))
    marker = tmp_path / "current_processing"
    marker.mkdir()
    (marker / "operation.json").write_text(json.dumps(dict(identity, status="cancelled", job_count=2)))
    result = summary(tmp_path, [first, second])
    assert "Status: FAIL" in result
    assert "Reason: worker_terminated_143" in result
    assert "Reason: user_cancel" not in result


def test_historical_explicit_cancel_is_retained_without_a_marker(tmp_path):
    result = summary(tmp_path, [{"run": "STEMwerk_1796011066_57572367_5",
        "exit_code.txt": "143", "done.txt": "CANCELLED"}])
    assert "Status: CANCELLED" in result


@pytest.mark.parametrize("conflicting", [False, True])
def test_archived_single_plus_identity_correlates_terminal_marker(tmp_path, conflicting):
    run = "STEMwerk_1796011066_57572367_5"
    identity = dict(schema=1, run_dir_name=run, run_id="operation", job_id="single")
    marker = tmp_path / "current_processing"
    marker.mkdir()
    (marker / "operation.json").write_text(json.dumps(dict(identity, status="cancelled")))
    archived = tmp_path / "temp_logs" / run
    worker = archived / "vocals_hq_fixture"
    worker.mkdir(parents=True)
    (worker / "worker_context.json").write_text(json.dumps(identity))
    if conflicting:
        other = archived / "vocals_hq_other"
        other.mkdir()
        (other / "worker_context.json").write_text(json.dumps(dict(identity, run_id="other")))
    result = summary(tmp_path, [{"run": run, "exit_code.txt": "143", "done.txt": "ERROR"}])
    assert f"Status: {'FAIL' if conflicting else 'CANCELLED'}" in result
