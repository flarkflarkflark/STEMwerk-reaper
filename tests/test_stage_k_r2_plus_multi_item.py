"""K-R2 Plus multi-item operation: unified queue, coordinated import, one Undo.

Vocals HQ / Vocal De-Reverb multi-item runs used to execute as independent
single-job runs: a Single-Track window per job, elapsed time restarting per
job, each job's stems imported immediately with its own Undo block, and a
combined Complete screen at the end. Two items needed two Undo operations.

The operation now runs on the shared multi-track queue (sequential, cap=1 --
parallel Plus inference is not qualified), with per-job telemetry, cumulative
elapsed, per-job output validation through the same authoritative gate the
single path uses, one coordinated import in one logical Undo transaction, and
defined cancellation/partial-failure semantics.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LUA_IMPORT_CHAIN = ROOT / "tests/lua/test_stage_k_r2_plus_multi_import.lua"

LUA = shutil.which("lua5.4") or shutil.which("lua5.3") or shutil.which("lua")
pytestmark = pytest.mark.skipif(LUA is None, reason="no lua interpreter available")


def test_plus_multi_import_transaction_chain() -> None:
    result = subprocess.run([LUA, str(LUA_IMPORT_CHAIN)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "K-R2 PLUS MULTI IMPORT: 15 passed, 0 failed" in result.stdout



def test_plus_validator_rejects_sibling_worker_identity(tmp_path):
    import json
    import sys
    import wave

    operation = tmp_path / "operation"
    job = operation / "item_1"
    job.mkdir(parents=True)
    input_file = job / "input.wav"
    with wave.open(str(input_file), "wb") as wave_file:
        wave_file.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        wave_file.writeframes(b"\0" * 4096)
    launcher = ROOT / "tests/support/run_stage_k_r2_plus_native.py"
    subprocess.run([sys.executable, "-B", str(launcher), str(input_file), str(job), "vocals_hq",
                    "operation-id", "item_1", operation.name], check=True)
    exit_path, done = job / "exit_code.txt", job / "done.txt"
    exit_path.write_text("0")
    done.write_text("DONE")
    validator = ROOT / "scripts/reaper/_internal/stemwerk_wav_validation.py"
    cmd = [sys.executable, "-B", str(validator), "--plus-preimport", "vocals_hq",
           str(job), str(job / "stdout.txt"), str(exit_path), str(done), str(input_file),
           "operation-id", "item_1"]
    good = subprocess.run(cmd, capture_output=True, text=True)
    assert good.returncode == 0, good.stdout + good.stderr
    path = job / "worker_context.json"
    identity = json.loads(path.read_text())
    path.write_text(json.dumps(dict(identity, job_id="item_2")))
    bad = subprocess.run(cmd, capture_output=True, text=True)
    assert bad.returncode == 2 and "worker_context_identity_mismatch" in bad.stdout
    path.write_text(json.dumps(identity))
    sidecar = next(job.glob("vocals_hq_*/vocals_hq_source_metadata.json"))
    meta = json.loads(sidecar.read_text())
    sidecar.write_text(json.dumps(dict(meta, job_id="item_2")))
    bad_result = subprocess.run(cmd, capture_output=True, text=True)
    assert bad_result.returncode == 2 and "metadata_job_id_mismatch" in bad_result.stdout
