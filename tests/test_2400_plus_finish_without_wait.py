"""2.4.0.0: Vocals HQ and De-Reverb are done when the worker is done.

REAPER started Python twice more to check the published files, which on a real PC cost about 5 s. The
worker now runs the same check before it leaves and writes the same answer; REAPER still requires exit
code 0 and the DONE marker, and checks the files itself when that answer is missing.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
WORKER = ROOT / "scripts/reaper/audio_separator_process.py"
sys.path.insert(0, str(ROOT / "tests"))

pytest.importorskip("soundfile")
from test_br1_plus_integration import prepare_run, validate  # noqa: E402

RUN_ID = "run-br1"
RECEIPT = "plus_validation_worker_run-br1.receipt"


def load_worker():
    spec = importlib.util.spec_from_file_location("finish_worker", WORKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def approve(worker, monkeypatch, root, mode, job=""):
    monkeypatch.setenv("STEMWERK_RUN_ID", RUN_ID)
    monkeypatch.setenv("STEMWERK_JOB_ID", job)
    worker._approve_plus_outputs(mode, root, str(root / "input.wav"))


@pytest.mark.parametrize("folder", ["run", "r\u00fan caf\u00e9"])
@pytest.mark.parametrize("mode", ["vocals_hq", "vocal_dereverb"])
def test_the_worker_writes_the_answer_of_the_check(tmp_path, monkeypatch, mode, folder):
    root = tmp_path / folder
    _, stems, _ = prepare_run(root, mode)
    assert validate(root, mode).returncode == 0
    # The launcher writes these only after the worker has left.
    (root / "exit_code.txt").unlink()
    (root / "done.txt").unlink()
    approve(load_worker(), monkeypatch, root, mode, job="single")
    # The lengths count UTF-8 bytes, so the paths must be written as UTF-8 too.
    answer = "OK:" + "".join(f"{len(str(p).encode('utf-8'))}:{p}" for p in stems.values())
    assert (root / RECEIPT).read_bytes() == b"0\n" + answer.encode("utf-8")


def test_a_bad_output_gets_no_answer_and_does_not_fail_the_worker(tmp_path, monkeypatch, capsys):
    root = tmp_path / "run"
    _, stems, _ = prepare_run(root, "vocals_hq")
    stems["vocals"].write_bytes(b"not a wav file")
    approve(load_worker(), monkeypatch, root, "vocals_hq")
    assert not (root / RECEIPT).exists()
    assert "plus_worker_validation_skipped" in capsys.readouterr().err


@pytest.mark.parametrize("route", ["_run_vocals_hq_route", "_run_vocal_dereverb_route"])
def test_both_routes_check_before_they_report_that_python_is_done(route):
    source = WORKER.read_text(encoding="utf-8")
    body = source[source.index(f"def {route}("):]
    body = body[:body.index('emit_phase("python_done")')]
    assert body.index("print(json.dumps(final)") < body.index("_approve_plus_outputs(")


# ---------------------------------------------------------------------------- REAPER's side

LUA = r'''
package.path = ""
local internal, root, python, job = arg[1], arg[2], arg[3], arg[4] ~= "" and arg[4] or nil
local dispatched = 0
local module = dofile(internal .. "/STEMwerk_Dereverb_Import.lua")
module.configure({
    validationToken = function() return "0123ABCD" end,
    dispatchValidation = function() dispatched = dispatched + 1; return true end,
})
local function quote(s) return '"' .. s .. '"' end
local validation = module.startPlusValidation({
    outputDir = root, stdoutFile = root .. "/stdout.txt", exitCodeFile = root .. "/exit_code.txt",
    doneFile = root .. "/done.txt", inputFile = root .. "/input.wav", runId = "{run-br1}", jobId = job,
    pythonPath = python, validatorScript = internal .. "/stemwerk_wav_validation.py", quoteArg = quote,
    plusRun = { workflowMode = "vocals_hq", entries = { { id = "vocals" }, { id = "instrumental" } } },
}, 100)
assert(validation, "no validation")
local approved, reason, stems = module.pollPlusValidation(validation, 101)
print(dispatched, tostring(approved), tostring(reason), stems and stems.vocals or "")
'''


def reaper_side(tmp_path, root, job=""):
    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    script = tmp_path / "case.lua"
    script.write_text(LUA, encoding="utf-8")
    done = subprocess.run([lua, str(script), str(INTERNAL), str(root), sys.executable, job],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    dispatched, approved, _, vocals = done.stdout.rstrip("\n").split("\t")
    return int(dispatched), approved, vocals


def finished_run(tmp_path, receipt=RECEIPT, exit_code="0\r\n", done="DONE\r\n"):
    root = tmp_path / "run"
    root.mkdir()
    (root / "exit_code.txt").write_bytes(exit_code.encode())
    (root / "done.txt").write_bytes(done.encode())
    path = str(root / "outputs" / "vocals.wav")
    other = str(root / "outputs" / "instrumental.wav")
    answer = "OK:" + "".join(f"{len(p.encode())}:{p}" for p in (path, other))
    if receipt:
        (root / receipt).write_bytes(b"0\n" + answer.encode())
    return root, path


def test_reaper_takes_the_workers_answer_without_starting_python(tmp_path):
    root, vocals = finished_run(tmp_path)
    assert reaper_side(tmp_path, root) == (0, "true", vocals)


@pytest.mark.parametrize("case", [
    {"receipt": None},
    {"exit_code": "1\r\n"},
    {"done": "ERROR\r\n"},
    {"receipt": "plus_validation_worker_run-old.receipt"},
], ids=["no-answer", "exit-code", "not-done", "other-run"])
def test_reaper_checks_the_files_itself_otherwise(tmp_path, case):
    root, _ = finished_run(tmp_path, **case)
    assert reaper_side(tmp_path, root)[:2] == (1, "nil")


def test_an_answer_for_a_queued_job_must_name_that_job(tmp_path):
    root, _ = finished_run(tmp_path)
    assert reaper_side(tmp_path, root, job="item_2")[0] == 1
    (root / RECEIPT).rename(root / "plus_validation_worker_run-br1_item2.receipt")
    assert reaper_side(tmp_path, root, job="item_2")[0] == 0


# --------------------------------------------------- REAPER's own check, when the worker left no answer

# REAPER's own reader of that answer.
ACCEPT = r'''
package.path = ""
local module = dofile(arg[1] .. "/STEMwerk_Dereverb_Import.lua")
local approved, reason = module.pollPlusValidation(
    { keys = { "vocals", "instrumental" }, receipt = arg[2], deadline = 2 }, 1)
io.write(tostring(approved), " ", tostring(reason))
'''


def reaper_accepts(tmp_path, receipt):
    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    script = tmp_path / "accept.lua"
    script.write_text(ACCEPT, encoding="utf-8")
    # Lua on Windows opens files through the code page: it gets the path relative to the run folder.
    done = subprocess.run([lua, str(script), str(INTERNAL), receipt.name], cwd=receipt.parent,
                          capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout.decode()


@pytest.mark.parametrize("folder", ["r\u00fan caf\u00e9", "\u0141\u00f3d\u017a \u97f3\u697d"], ids=["ansi", "not-ansi"])
def test_the_fallback_check_accepts_good_stems_outside_ascii(tmp_path, monkeypatch, folder):
    root = tmp_path / folder
    _, stems, _ = prepare_run(root, "vocals_hq")
    # A console-less Python on Windows writes in the ANSI code page; the lengths count UTF-8 bytes.
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    receipt = root / "plus_validation_0123ABCD.receipt"
    subprocess.run([sys.executable, "-B", str(INTERNAL / "stemwerk_wav_validation.py"),
                    "--plus-preimport-background", str(receipt), "vocals_hq", str(root), str(root / "stdout.txt"),
                    str(root / "exit_code.txt"), str(root / "done.txt"), str(root / "input.wav"), "run-br1"],
                   check=True, timeout=120)
    answer = "OK:" + "".join(f"{len(str(p).encode('utf-8'))}:{p}" for p in stems.values())
    assert receipt.read_bytes() == b"0\n" + answer.encode("utf-8")
    assert reaper_accepts(tmp_path, receipt) == "true ok"


@pytest.mark.parametrize("folder", ["r\u00fan caf\u00e9"])
def test_the_direct_check_answers_in_utf8_too(tmp_path, monkeypatch, folder):
    root = tmp_path / folder
    _, stems, _ = prepare_run(root, "vocals_hq")
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    done = subprocess.run([sys.executable, "-B", str(INTERNAL / "stemwerk_wav_validation.py"), "--plus-preimport",
                           "vocals_hq", str(root), str(root / "stdout.txt"), str(root / "exit_code.txt"),
                           str(root / "done.txt"), str(root / "input.wav"), "run-br1"],
                          capture_output=True, timeout=120)
    answer = "OK:" + "".join(f"{len(str(p).encode('utf-8'))}:{p}" for p in stems.values())
    assert (done.returncode, done.stdout) == (0, answer.encode("utf-8"))


# ---------------------------------------------------------------------------- leaving Python

LEAVE = r'''
import atexit, importlib.util, sys, types
spec = importlib.util.spec_from_file_location("leave_worker", sys.argv[1])
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class Teardown:
    def __del__(self, write=sys.__stdout__.write):
        write("teardown ")


keep = Teardown()
if sys.argv[2] == "directml":
    sys.modules["torch_directml"] = types.ModuleType("torch_directml")
atexit.register(lambda: print("exit-handler", end=" "))
print("result", end=" ")
worker._leave(3)
'''


@pytest.mark.parametrize("runtime", ["directml", "other"])
def test_only_the_interpreter_teardown_is_skipped_with_directml(tmp_path, runtime):
    script = tmp_path / "leave.py"
    script.write_text(LEAVE, encoding="utf-8")
    done = subprocess.run([sys.executable, "-B", str(script), str(WORKER), runtime],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 3, done.stderr
    assert "result" in done.stdout and "exit-handler" in done.stdout
    skipped = runtime == "directml" and sys.platform == "win32"
    assert ("teardown" not in done.stdout) is skipped
