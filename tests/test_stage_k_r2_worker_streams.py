"""Regression tests for the worker stdout/stderr single-writer contract.

The POSIX launcher redirects the worker process's stdout and stderr straight
into the job's stdout.txt/separation_log.txt. Opening a second independent
handle to the same file gave two writers with separate offsets; any direct
print() that bypassed emit_progress desynchronized them into the concatenated,
truncated PROGRESS records observed in the Kit Split multi-item evidence.
"""

from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "scripts/reaper/audio_separator_process.py"


def _run_driver(source: str, cwd: Path) -> subprocess.CompletedProcess:
    driver = cwd / "driver.py"
    driver.write_text(textwrap.dedent(source), encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-B", str(driver)],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def test_progress_records_stay_intact_when_stdout_is_already_redirected(tmp_path):
    """Simulates the POSIX launcher: fd 1 already points at stdout.txt."""
    job = tmp_path / "item_1"
    job.mkdir()
    result = _run_driver(
        f"""
        import os
        import sys
        from pathlib import Path

        job = Path({str(job)!r})
        sys.path.insert(0, {str(WORKER.parent)!r})
        import audio_separator_process as worker

        fd = os.open(job / "stdout.txt", os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        os.dup2(fd, 1)
        os.close(fd)
        sys.stdout = os.fdopen(1, "w", encoding="utf-8", buffering=1)

        worker._setup_reaper_io(str(job))
        assert worker._progress_file is None, "stdout already targets stdout.txt"
        # Mixed emitters: emit_progress plus a direct print, as in the
        # Drum Kit Split stage-1/stage-2 transition.
        worker.emit_progress(0, "Stage 1/2 - Extracting drums: Loading model...")
        print("PROGRESS:0:Checking Drum Kit backend...", flush=True)
        worker.emit_progress(16, "Stage 1/2 - Extracting drums: Demucs segments 1/3 pass 1/1")
        worker.emit_progress(33, "Stage 1/2 - Extracting drums: Demucs segments 2/3 pass 1/1")
        print("PROGRESS:50:Starting Drum Kit runtime [Stage 2]...", flush=True)
        worker.emit_progress(95, "Writing drum tracks...")
        """,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    lines = (job / "stdout.txt").read_text(encoding="utf-8").splitlines()
    assert lines == [
        "PROGRESS:0:Stage 1/2 - Extracting drums: Loading model...",
        "PROGRESS:0:Checking Drum Kit backend...",
        "PROGRESS:16:Stage 1/2 - Extracting drums: Demucs segments 1/3 pass 1/1",
        "PROGRESS:33:Stage 1/2 - Extracting drums: Demucs segments 2/3 pass 1/1",
        "PROGRESS:50:Starting Drum Kit runtime [Stage 2]...",
        "PROGRESS:95:Writing drum tracks...",
    ]


def test_progress_file_written_when_stdout_is_not_redirected(tmp_path):
    """The non-redirected (e.g. Windows) launch keeps its own file writer."""
    job = tmp_path / "item_1"
    job.mkdir()
    result = _run_driver(
        f"""
        import sys
        from pathlib import Path

        job = Path({str(job)!r})
        sys.path.insert(0, {str(WORKER.parent)!r})
        import audio_separator_process as worker

        worker._setup_reaper_io(str(job))
        assert worker._progress_file is not None, "no shell redirect: the worker writes the file"
        worker.emit_progress(42, "Stage text")
        worker._progress_file.close()
        """,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert (job / "stdout.txt").read_text(encoding="utf-8").splitlines() == [
        "PROGRESS:42:Stage text"
    ]


def test_stderr_tee_skipped_when_stderr_is_already_redirected(tmp_path):
    job = tmp_path / "item_1"
    job.mkdir()
    result = _run_driver(
        f"""
        import os
        import sys
        from pathlib import Path

        job = Path({str(job)!r})
        sys.path.insert(0, {str(WORKER.parent)!r})
        import audio_separator_process as worker

        fd = os.open(job / "separation_log.txt", os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
        os.dup2(fd, 2)
        os.close(fd)
        sys.stderr = os.fdopen(2, "w", encoding="utf-8", buffering=1)

        worker._setup_reaper_io(str(job))
        original_writes = []

        class Probe:
            def write(self, text):
                original_writes.append(text)
                return len(text)
            def flush(self):
                pass

        # The original stderr must not be replaced by a tee when it already
        # is the log file.
        assert not hasattr(sys.stderr, "streams") and not type(sys.stderr).__name__.startswith("_Tee"), type(sys.stderr)
        print("marker_line", file=sys.stderr, flush=True)
        """,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert (job / "separation_log.txt").read_text(encoding="utf-8").splitlines() == ["marker_line"]
