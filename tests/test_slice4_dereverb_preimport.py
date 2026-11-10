"""Real disk fixtures for the read-only De-Reverb REAPER import gate."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts/reaper/_internal/stemwerk_wav_validation.py"
sys.path.insert(0, str(VALIDATOR.parent))
from stemwerk_wav_validation import validate_dereverb_preimport  # noqa: E402


@pytest.fixture
def run(tmp_path):
    root = tmp_path / "current_run"
    root.mkdir()
    child = root / "dereverb_123_1"
    child.mkdir()
    source = root / "input.wav"
    signal = np.zeros((4410, 2), dtype=np.float32)
    sf.write(source, signal, 44100, format="WAV", subtype="FLOAT")
    stems = {key: child / (key + ".wav") for key in ("dry", "reverb")}
    for path in stems.values():
        sf.write(path, signal, 44100, format="WAV", subtype="FLOAT")
    metadata = child / "dereverb_source_metadata.json"
    metadata.write_text(json.dumps({
        "schema": 1, "run_id": "run-123",
        "source": {"path": str(source.resolve()), "frames": 4410,
                   "duration_seconds": 0.1},
        "engine_output": {"format": "WAV", "samplerate": 44100,
                          "channels": 2, "frames": 4410},
    }))
    stdout = root / "stdout.txt"
    stdout.write_text("PROGRESS:100:Done\n" + json.dumps({k: str(v) for k, v in stems.items()}) + "\n")
    exit_file = root / "exit_code.txt"
    exit_file.write_text("0\n")
    done = root / "done.txt"
    done.write_text("DONE\n")
    return root, child, source, stems, metadata, stdout, exit_file, done


def check(run):
    root, _, source, _, _, stdout, exit_file, done = run
    return validate_dereverb_preimport(root, stdout, exit_file, done, source, "run-123")


def reject(run, code):
    with pytest.raises((ValueError, OSError), match=code):
        check(run)


def test_valid_real_wavs_and_cli(run):
    _, _, _, stems, _, _, _, _ = run
    assert check(run) == (str(stems["dry"]), str(stems["reverb"]))
    root, _, source, _, _, stdout, exit_file, done = run
    proc = subprocess.run([sys.executable, "-B", str(VALIDATOR), "--dereverb-preimport",
                           str(root), str(stdout), str(exit_file), str(done), str(source), "run-123"],
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0
    assert proc.stdout.startswith("OK:")


@pytest.mark.parametrize("interpreter", ["lua", "luajit"])
def test_real_completion_callback_with_real_wavs(run, interpreter):
    executable = shutil.which(interpreter)
    if not executable:
        pytest.skip("Lua interpreter unavailable")
    driver = ROOT / "tests/lua/test_dereverb_production_chain.lua"
    proc = subprocess.run([executable, str(driver), str(run[0]), sys.executable],
                          cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS real WAV callback created two attached sources" in proc.stdout


@pytest.mark.parametrize("mutation", ["corrupt", "symlink", "malformed",
                                      "duplicate", "stale", "exit", "done"])
def test_real_completion_callback_rejects_bad_run(run, mutation, tmp_path):
    if mutation == "corrupt":
        run[3]["dry"].write_bytes(b"RIFF garbage")
    elif mutation == "symlink":
        outside = tmp_path / "outside.wav"
        outside.write_bytes(run[3]["dry"].read_bytes())
        run[3]["dry"].unlink()
        run[3]["dry"].symlink_to(outside)
    elif mutation == "malformed":
        run[5].write_text('{"dry":1,}\n')
    elif mutation == "duplicate":
        run[5].write_text('{"dry":"x","dry":"y","reverb":"z"}\n')
    elif mutation == "stale":
        meta = json.loads(run[4].read_text())
        meta["run_id"] = "previous-run"
        run[4].write_text(json.dumps(meta))
    elif mutation == "exit":
        run[6].write_text("1")
    else:
        run[7].write_text("ERROR")
    driver = ROOT / "tests/lua/test_dereverb_production_chain.lua"
    proc = subprocess.run([shutil.which("lua"), str(driver), str(run[0]),
                           sys.executable, "reject"], cwd=ROOT, capture_output=True,
                          text=True, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS real WAV callback rejected invalid run before media creation" in proc.stdout


def test_corrupt_wav_rejected(run):
    run[3]["dry"].write_bytes(b"RIFF garbage")
    reject(run, "invalid_dry")


def test_outside_symlink_rejected(run, tmp_path):
    outside = tmp_path / "outside.wav"
    outside.write_bytes(run[3]["dry"].read_bytes())
    run[3]["dry"].unlink()
    run[3]["dry"].symlink_to(outside)
    reject(run, "output_layout")


@pytest.mark.parametrize("payload,reason", [
    ('{"dry":1,}', "Expecting"),
    ('{"dry":"a","dry":"b","reverb":"c"}', "duplicate_json_key"),
    ('{"dry":"a","reverb":"b","extra":1}', "output_keys_invalid"),
])
def test_bad_json_rejected_promptly(run, payload, reason):
    run[5].write_text(payload + "\n")
    reject(run, reason)


def test_stale_run_id_rejected(run):
    meta = json.loads(run[4].read_text())
    meta["run_id"] = "prior-run"
    run[4].write_text(json.dumps(meta))
    reject(run, "metadata_run_id_mismatch")


def test_mismatched_source_and_frames_rejected(run):
    meta = json.loads(run[4].read_text())
    meta["source"]["frames"] = 1
    run[4].write_text(json.dumps(meta))
    reject(run, "metadata_input_mismatch")


def test_nonfinite_and_duration_rejected(run):
    bad = np.zeros((4410, 2), dtype=np.float32)
    bad[1, 0] = np.nan
    sf.write(run[3]["dry"], bad, 44100, format="WAV", subtype="FLOAT")
    reject(run, "non_finite_samples")
    sf.write(run[3]["dry"], np.zeros((80000, 2), dtype=np.float32), 44100,
             format="WAV", subtype="FLOAT")
    reject(run, "duration_mismatch")


def test_unexpected_output_and_failed_markers(run):
    (run[1] / "extra.wav").write_bytes(b"x")
    reject(run, "unexpected_outputs")
    (run[1] / "extra.wav").unlink()
    run[6].write_text("1")
    reject(run, "exit_nonzero")
    run[6].write_text("0")
    run[7].write_text("ERROR")
    reject(run, "done_not_success")
