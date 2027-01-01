"""Bounded, cancellable transport for the existing Plus WAV validator."""

from pathlib import Path
import runpy
import sys
from threading import Timer

VALIDATOR = Path(__file__).resolve().parents[1] / "scripts/reaper/_internal/stemwerk_wav_validation.py"
module = runpy.run_path(str(VALIDATOR))
supervise = module["_supervise_plus_validation"]


def test_validator_timeout_stops_child_and_publishes_failure(tmp_path):
    assert module["_PLUS_VALIDATOR_TIMEOUT_SECONDS"] == 120
    receipt = tmp_path / "validator.receipt"
    late_output = tmp_path / "child-was-not-stopped"
    command = [sys.executable, "-c",
               f"import time; from pathlib import Path; time.sleep(2); Path({str(late_output)!r}).touch()"]
    supervise(command, receipt, timeout=0.1)
    assert receipt.read_bytes() == b"2\nERROR:validator_timeout"
    assert not late_output.exists()
    assert not receipt.with_suffix(".receipt.tmp").exists()


def test_validator_cancel_stops_pending_child_without_receipt(tmp_path):
    receipt = tmp_path / "validator.receipt"
    cancel = receipt.with_suffix(".receipt.cancel")
    with_timeout = Timer(0.1, cancel.touch)
    with_timeout.start()
    try:
        supervise([sys.executable, "-c", "import time; time.sleep(5); print('OK:too late')"], receipt, timeout=2)
    finally:
        with_timeout.join()
    assert not receipt.exists()


def test_validator_only_publishes_completed_child_output(tmp_path):
    receipt = tmp_path / "validator.receipt"
    supervise([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'OK:2:xx2:yy')"], receipt)
    assert receipt.read_bytes() == b"0\nOK:2:xx2:yy"
    missing = tmp_path / "failure.receipt"
    supervise([str(tmp_path / "missing")], missing)
    assert missing.read_bytes() == b"2\nERROR:validator_launch_failed"
