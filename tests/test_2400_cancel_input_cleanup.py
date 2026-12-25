"""A cancelled run must not leave a copy of the user's audio behind."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "scripts/reaper/_internal/STEMwerk_Helpers.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua5.3") or shutil.which("lua")
MARKER = "stemwerk_cancelled.marker"

pytestmark = pytest.mark.skipif(LUA is None, reason="no lua interpreter available")


def lua_string(value: object) -> str:
    return '"' + str(value).replace("\\", "/").replace('"', '\\"') + '"'


def run(temp: Path, statements: str, keep: bool = False) -> None:
    # reaper.EnumerateSubdirectories is the only REAPER call; serve it from disk.
    listing = []
    for folder in [temp, *[p for p in temp.rglob("*") if p.is_dir()]]:
        names = ", ".join(lua_string(p.name) for p in sorted(folder.iterdir()) if p.is_dir())
        listing.append(f"[{lua_string(folder)}] = {{ {names} }}")
    program = f"""
local listing = {{ {", ".join(listing)} }}
reaper = {{ EnumerateSubdirectories = function(dir, index)
    if index < 0 then return nil end
    return (listing[dir:gsub("\\\\", "/")] or {{}})[index + 1]
end }}
SETTINGS = {{ keepTempFiles = {"true" if keep else "false"} }}
HELPERS = {{}}
dofile({lua_string(HELPERS)})
local temp = {lua_string(temp)}
{statements}
"""
    result = subprocess.run([LUA, "-e", program], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def make_run(temp: Path, name: str, jobs: tuple[str, ...] = (), marked: bool = False) -> Path:
    folder = temp / name
    for directory in [folder, *[folder / job for job in jobs]]:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "input.wav").write_bytes(b"audio")
        (directory / "separation_log.txt").write_text("log", encoding="utf-8")
    if marked:
        (folder / MARKER).write_text("cancelled\n", encoding="utf-8")
    return folder


def inputs(folder: Path) -> list[Path]:
    return sorted(folder.rglob("input.wav"))


def test_cancel_removes_the_input_copy_and_keeps_the_logs(tmp_path: Path) -> None:
    single = make_run(tmp_path, "STEMwerk_10_20_1")
    queue = make_run(tmp_path, "STEMwerk_10_21_2", jobs=("item_1", "item_2"))
    run(tmp_path, f"""
assert(HELPERS.discardCancelledRun({lua_string(single)}, temp, "/") == true)
assert(HELPERS.discardCancelledRun({lua_string(queue / "item_2")}, temp, "/") == true)
""")
    assert inputs(single) == [] and inputs(queue) == []
    assert (single / "separation_log.txt").is_file()
    assert (queue / "item_1" / "separation_log.txt").is_file()
    assert not (single / MARKER).exists() and not (queue / MARKER).exists()


def test_folders_that_are_not_a_stemwerk_run_in_temp_are_never_touched(tmp_path: Path) -> None:
    temp = tmp_path / "temp"
    other = make_run(temp, "STEMwerk_notes", marked=True)
    nested = make_run(temp / "someone", "STEMwerk_10_20_1")
    outside = make_run(tmp_path / "elsewhere", "STEMwerk_10_20_1")
    run(temp, f"""
assert(HELPERS.discardCancelledRun({lua_string(other)}, temp, "/") == false)
assert(HELPERS.discardCancelledRun({lua_string(nested)}, temp, "/") == false)
assert(HELPERS.discardCancelledRun({lua_string(outside)}, temp, "/") == false)
HELPERS.sweepCancelledRuns(temp, "/")
""")
    assert inputs(other) and inputs(nested) and inputs(outside)


def test_the_next_run_sweeps_only_cancelled_runs(tmp_path: Path) -> None:
    left_over = make_run(tmp_path, "STEMwerk_10_20_1", marked=True)
    unmarked = make_run(tmp_path, "STEMwerk_10_22_3")
    run(tmp_path, 'HELPERS.sweepCancelledRuns(temp, "/")')
    assert inputs(left_over) == [] and not (left_over / MARKER).exists()
    assert inputs(unmarked), "a run without the marker may still be running"


@pytest.mark.skipif(os.name != "nt", reason="an open file blocks deletion only on Windows")
def test_a_locked_input_keeps_the_marker_for_a_later_run(tmp_path: Path) -> None:
    folder = make_run(tmp_path, "STEMwerk_10_20_1")
    with open(folder / "input.wav", "rb"):
        run(tmp_path, f'assert(HELPERS.discardCancelledRun({lua_string(folder)}, temp, "/") == false)')
        assert (folder / MARKER).is_file() and inputs(folder)
    run(tmp_path, 'HELPERS.sweepCancelledRuns(temp, "/")')
    assert inputs(folder) == [] and not (folder / MARKER).exists()


def test_keeping_work_files_is_respected(tmp_path: Path) -> None:
    folder = make_run(tmp_path, "STEMwerk_10_20_1")
    run(tmp_path, f'assert(HELPERS.discardCancelledRun({lua_string(folder)}, temp, "/") == false)', keep=True)
    assert inputs(folder) and not (folder / MARKER).exists()


def test_both_cancel_paths_and_both_run_starts_use_the_cleanup() -> None:
    main = (ROOT / "scripts/reaper/STEMwerk.lua").read_text(encoding="utf-8")
    workflow = (ROOT / "scripts/reaper/_internal/STEMwerk_Workflow.lua").read_text(encoding="utf-8")
    assert "if C.discardCancelledRun then C.discardCancelledRun(C.progressState.outputDir) end" in workflow
    assert "HELPERS.discardCancelledRun(job.trackDir, getTempDir(), PATH_SEP)" in main
    assert main.count("HELPERS.sweepCancelledRuns(getTempDir(), PATH_SEP)") == 2
