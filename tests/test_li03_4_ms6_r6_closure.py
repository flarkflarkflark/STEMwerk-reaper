"""LI-03.4 MS6-R6 -- the two defects left in the model-ownership lookup after MS6-R5.

  R6-A  The lookup printed bare file names between two marker lines. A declared file named like the
        end marker cut the list short, and text that was not a name counted as one, so files the
        registry declares were reported as unowned. The response is now a single frame with its
        own name count and length, and the names hex-encoded, so no name can look like part of it.
        The whole response has to match before any file is classified.
  R6-B  The deadline did not cover an interpreter that never gets as far as running the program.
        GNU timeout only sent TERM, which a launcher can ignore, and the macOS route had no limit
        outside the program. A shell now ends the launch from outside on both, and reports the exit
        status in the output, because LuaJIT's io.popen does not expose it.

Windows and macOS behaviour is simulated on this host; the Linux cases execute for real.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.test_li03_4_ms6_r5_closure import (
    INTERNAL, _collect, _empty_temp, _lua, _models, _registry_names, both_runtimes,
)


def _frame(*names: str, count=None, length=None) -> str:
    body = ",".join(name.encode().hex() for name in names)
    return (f"source=model_registry count={len(names) if count is None else count} "
            f"length={len(body) if length is None else length} names={body} end")


# --- R6-A: no declared name can be mistaken for framing --------------------------------------------


# Every token of the old and the new framing, separators, and characters special to some layer.
COLLISIONS = (
    "end=model_registry", "source=model_registry", "end", "source", "names=", "count=1", "length=0", ",", "a,b",
    "name end", _frame("htdemucs.yaml"), _frame(), "STEMWERK_EXEC_RC=0", "STEMWERK_EXEC_RC=timeout", "0", "6578",
    "%41%TEMP%", "quote'\"`$(id).bin", "back\\slash.bin", "café ünï 模型 🚲.ckpt",
)
NOT_LISTABLE = "line\nbreak\r\nend=model_registry\tx"  # legal in the registry; the folder listing here is line based


def _extended_registry(base: Path, names) -> Path:
    """The shipped catalog plus one model that declares the given files, all with a checkable pin."""
    internal = base / "extended" / "_internal"
    internal.mkdir(parents=True)
    shutil.copy(INTERNAL / "stemwerk_model_catalog.py", internal)
    registry = json.loads((INTERNAL / "stemwerk_core_models.json").read_text(encoding="utf-8"))
    pinned = registry["normal.fast"]["assets"][0]
    registry["extra"] = {"primary_asset": names[0], "assets": [{**pinned, "file": name} for name in names]}
    (internal / "stemwerk_core_models.json").write_text(json.dumps(registry), encoding="utf-8")
    return internal


@both_runtimes
@pytest.mark.parametrize("os_name", ["Linux", "Windows"])
def test_r6a_declared_names_are_never_read_as_framing(tmp_path, lua, os_name):
    models = _models(tmp_path)
    internal = _extended_registry(tmp_path, [*COLLISIONS, NOT_LISTABLE])
    for name in {*COLLISIONS, *_registry_names()}:
        (models / name).write_bytes(b"OWNED CONTENT")
    total = len(_registry_names()) + len(COLLISIONS) + 1
    # An interpreter that can only print ASCII must not lose or alter a name either.
    result = _collect(lua, tmp_path, os_name=os_name, internal=internal, temp=_empty_temp(tmp_path),
                      env={"PYTHONIOENCODING": "ascii"}, emulate=os_name == "Windows")
    assert f"ownership source: model_registry ({total} declared asset names)" in result.inventory, result.inventory
    reported = [line for line in result.inventory.splitlines() if " | report | " in line]
    assert len(reported) == 1 and "[MODEL_DIR]/stray.bin | unowned" in reported[0], result.inventory
    assert f"unowned=1 owned={total - 1}" in result.inventory, result.inventory
    result.assert_nothing_mutated_outside_the_report()


# --- R6-A: only a complete, well-formed response classifies anything -------------------------------


OWNED = "htdemucs.yaml"
GOOD = _frame(OWNED, "other.bin")
HEX = OWNED.encode().hex()
MALFORMED = {
    "old_protocol": f"source=model_registry\n{OWNED}\nend=model_registry\n",
    "old_protocol_no_final_newline": "source=model_registry\nother.bin\nend=model_registry",
    "text_before": "warning: something\n" + GOOD,
    "space_before": " " + GOOD,
    "text_after": GOOD + "\nunexpected diagnostic\n",
    "text_on_the_same_line": GOOD + " x",
    "two_line_ends": GOOD + "\n\n",
    "two_frames": GOOD + "\n" + GOOD,
    "text_inside": GOOD.replace(",", ",warning,"),
    "line_break_inside": GOOD.replace(",", ",\n"),
    "bare_name": f"source=model_registry count=1 length={len(OWNED)} names={OWNED} end",
    "count_too_low": _frame("other.bin", count=0),
    "count_too_high": _frame("other.bin", count=2),
    "count_missing": f"source=model_registry length={len(HEX)} names={HEX} end",
    "count_negative": _frame("other.bin", count=-1),
    "length_too_low": _frame("other.bin", length=2),
    "length_too_high": _frame("other.bin", length=99),
    "half_a_byte": f"source=model_registry count=1 length={len(HEX) - 1} names={HEX[:-1]} end",
    "empty_name": _frame("other.bin", ""),
    "only_empty_names": _frame("", ""),
    "no_names": _frame(),
    "name_dropped": f"source=model_registry count=2 length={len(HEX)} names={HEX} end",
    "wrong_source": GOOD.replace("model_registry", "somewhere_else"),
    "empty": "",
}


def _classify_each(lua, base: Path, responses: list[str], os_name="Linux") -> list[str]:
    """The report for each response, with a declared and an undeclared file in the model folder."""
    _models(base)
    many = "{" + ",".join(_lua(text) for text in responses) + "}"
    tail = (
        'local plain, real = getModelDirEntryStat, execCommand\n'
        'getModelDirEntryStat = function() return { ok = true, kind = "dir", epoch = 1 } end\n'
        f"for i, response in ipairs({many}) do\n"
        "    execCommand = function() return 0, response end\n"
        f"    local folder = {_lua(base)} .. '/r' .. i\n"
        "    ensureDir(folder)\n"
        f"    appendModelDirInventorySection({{}}, folder, {{ CORE_MODEL_CACHE_DIR = {_lua(base / 'models')} }}, 'python', 'internal')\n"
        "end\ngetModelDirEntryStat, execCommand = plain, real\n"
    )
    _collect(lua, base, os_name=os_name, temp=_empty_temp(base), tail=tail)
    return [(base / f"r{i}" / "model_dir_inventory.txt").read_text("utf-8") for i in range(1, len(responses) + 1)]


def _assert_unavailable(inventory: str, label) -> None:
    assert "\nownership source: unavailable (helper " in inventory, f"{label!r}: {inventory}"
    assert "not classified without the ownership source" in inventory, f"{label!r}: {inventory}"
    assert " | report | " not in inventory, f"{label!r}: {inventory}"


@both_runtimes
def test_r6a_malformed_responses_classify_nothing(tmp_path, lua):
    reports = _classify_each(lua, tmp_path, list(MALFORMED.values()))
    for label, inventory in zip(MALFORMED, reports, strict=True):
        _assert_unavailable(inventory, label)


@both_runtimes
def test_r6a_response_cut_short_at_any_byte_classifies_nothing(tmp_path, lua):
    cuts = [GOOD[:size] for size in range(len(GOOD))]
    for cut, inventory in zip(cuts, _classify_each(lua, tmp_path, cuts), strict=True):
        _assert_unavailable(inventory, cut)


@both_runtimes
@pytest.mark.parametrize("os_name", ["Linux", "Windows"])
def test_r6a_complete_response_classifies_with_or_without_a_line_end_added_by_the_transport(tmp_path, lua, os_name):
    """The frame proves by itself that it is complete; a line end behind it carries no information."""
    for inventory in _classify_each(lua, tmp_path, [GOOD, GOOD + "\n", GOOD + "\r\n"], os_name):
        assert "ownership source: model_registry (2 declared asset names)" in inventory, inventory
        assert "[MODEL_DIR]/stray.bin | unowned" in inventory, inventory
        assert f"[MODEL_DIR]/{OWNED} | " not in inventory, inventory


@both_runtimes
def test_r6a_text_mixed_into_a_real_response_makes_ownership_unavailable(tmp_path, lua):
    """The real program on the real route, with an interpreter that also prints something itself."""
    _models(tmp_path)
    python = tmp_path / "python"
    for before, after in (("echo noise >&2;", ""), ("", "; echo noise >&2")):
        python.write_text(f'#!/bin/sh\n{before} "{sys.executable}" "$@"{after}\n', encoding="utf-8")
        python.chmod(0o700)
        result = _collect(lua, tmp_path, python=python, temp=_empty_temp(tmp_path))
        result.assert_unavailable()
        assert "noise" not in result.inventory + result.diagnostics


# --- R6-B: the deadline also covers the launch -----------------------------------------------------


MACOS = 'getModelDirEntryStat = function() return { ok = true, kind = "dir", epoch = 1 } end\n'  # no BSD stat here
# REAPER always offers ExecProcess. After a timeout the lookup must not be repeated through it.
REAPER_API = 'reaper.ExecProcess = function(cmd) print("REPEATED=" .. cmd); return "-1005\\n" end\n'


def _launch(lua, base: Path, name: str, script: str, os_name="Linux", path=None):
    """Run the lookup with a shell script as the interpreter; also return what it left running."""
    base = base / name
    base.mkdir()
    _models(base)
    python = base / "python"
    python.write_text("#!/bin/sh\n" + script + "\n", encoding="utf-8")
    python.chmod(0o700)
    env = {"R6_RUN": str(base), **({"PATH": str(path)} if path else {})}
    result = _collect(lua, base, os_name=os_name, python=python, temp=_empty_temp(base), env=env,
                      tail=REAPER_API + (MACOS if os_name == "macOS" else ""))
    return result, _running(f"R6_RUN={base}")


def _running(marker: str) -> dict[int, str]:
    found = {}
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if marker.encode() in (proc / "environ").read_bytes().split(b"\0"):
                found[int(proc.name)] = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode()
        except OSError:
            pass
    return found


def _assert_timed_out(result) -> None:
    result.assert_unavailable()
    assert "helper timed out" in result.source, result.source
    assert "REPEATED=" not in result.stdout, "the timed-out lookup was started a second time"
    result.assert_nothing_mutated_outside_the_report()


STALLED = {
    "ignores_term": "trap '' TERM; exec sleep 40",
    "child_ignores_term": "trap '' TERM; sleep 40; exit 0",
    "nested_children": "trap '' TERM; (trap '' TERM; (sleep 40; :); :); exit 0",
    "stopped": "kill -STOP $$",
    "starts_printing_then_stalls": "printf 'source=model_registry count=1 '; trap '' TERM; exec sleep 40",
    "complete_response_then_stalls": f"echo '{GOOD}'; trap '' TERM; exec sleep 40",
}
# Its parent is gone, so it cannot be traced back to the lookup and is not ended, only not waited for.
DETACHED = f"echo '{GOOD}'; setsid sleep 40 & exit 0"


@both_runtimes
@pytest.mark.parametrize("os_name", ["Linux", "macOS"])
def test_r6b_stalled_launch_ends_on_time_and_leaves_nothing_running(tmp_path, lua, os_name):
    with ThreadPoolExecutor(len(STALLED) + 1) as pool:
        runs = {name: pool.submit(_launch, lua, tmp_path, name, script, os_name) for name, script in STALLED.items()}
        detached = pool.submit(_launch, lua, tmp_path, "detached", DETACHED, os_name)
    for pid in detached.result()[1]:
        os.kill(pid, signal.SIGKILL)
    for name, run in {**runs, "detached": detached}.items():
        result, left = run.result()
        _assert_timed_out(result)
        assert 13 < result.elapsed < 17, f"{name}: {result.elapsed:.1f}s"
        assert name == "detached" or left == {}, f"{name}: {left}"


@both_runtimes
def test_r6b_deadline_does_not_depend_on_tools_the_system_may_lack(tmp_path, lua):
    """Without ps the children cannot be found, but the export still continues on time."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("timeout", "sleep", "stat", "find", "sort", "mkdir"):
        (tools / name).symlink_to(shutil.which(name))
    result, left = _launch(lua, tmp_path, "no-ps", STALLED["child_ignores_term"], path=tools)
    for pid in left:
        os.kill(pid, signal.SIGKILL)
    _assert_timed_out(result)
    assert 13 < result.elapsed < 17, result.elapsed


@both_runtimes
def test_r6b_ended_from_outside_is_reported_as_a_timeout(tmp_path, lua):
    """If the outer `timeout` ends the lookup first, that is a timeout too, not a finished run."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "timeout").write_text(f'#!/bin/sh\nshift; exec {shutil.which("timeout")} 2 "$@"\n', encoding="utf-8")
    (tools / "timeout").chmod(0o700)
    result, left = _launch(lua, tmp_path, "outer", STALLED["child_ignores_term"], path=f"{tools}:{os.environ['PATH']}")
    _assert_timed_out(result)
    assert 1 < result.elapsed < 6, result.elapsed
    assert left == {}


@both_runtimes
@pytest.mark.parametrize("os_name", ["Linux", "macOS"])
def test_r6b_exit_status_is_reported_on_both_runtimes(tmp_path, lua, os_name):
    run = f'"{sys.executable}" "$@"'
    for name, script, reason in (
        ("failed-after-complete-response", f"{run}; exit 3", "helper exited with code 3"),
        ("failed-silently", "exit 7", "helper exited with code 7"),
        ("killed", f"{run}; kill -KILL $$", "helper exited with code 137"),
        ("not-a-program", "exec /nonexistent/python", "helper exited with code 127"),
    ):
        result, left = _launch(lua, tmp_path, name, script, os_name)
        result.assert_unavailable()
        assert reason in result.source, f"{name}: {result.source}"
        assert "REPEATED=" not in result.stdout, name
        assert left == {} and result.elapsed < 5, f"{name}: {result.elapsed:.1f}s {left}"


@both_runtimes
@pytest.mark.parametrize("os_name", ["Linux", "macOS"])
def test_r6b_normal_and_slow_launches_succeed_without_waiting_for_the_deadline(tmp_path, lua, os_name):
    # Signals a parent ignores stay ignored in its children, so the host must not be able to disturb this.
    ignoring = tmp_path / "lua"
    ignoring.write_text(f"#!/bin/sh\ntrap '' TERM HUP INT\nexec {lua} \"$@\"\n", encoding="utf-8")
    ignoring.chmod(0o700)
    for name, delay, host in (("normal", 0, lua), ("slow", 3, lua), ("host-ignores-signals", 0, str(ignoring))):
        result, left = _launch(host, tmp_path, name, f'sleep {delay}; exec "{sys.executable}" "$@"', os_name)
        result.assert_classified("stray.bin")
        assert delay <= result.elapsed < delay + 4, result.elapsed
        assert left == {}, f"the deadline timer or the interpreter is still running: {left}"


@both_runtimes
def test_r6b_response_without_an_exit_status_is_not_a_success(tmp_path, lua):
    """Everything arrived, but the line that reports how the program ended did not."""
    _models(tmp_path)
    tail = ("local original = io.popen\nio.popen = function(cmd, mode)\n"
            "    if not cmd:find('import sys', 1, true) then return original(cmd, mode) end\n"
            f"    return original(\"echo '{GOOD}'\", mode) end\n")
    result = _collect(lua, tmp_path, temp=_empty_temp(tmp_path), tail=REAPER_API + tail)
    result.assert_unavailable()
    assert "helper exited with code -1" in result.source, result.source
    assert "REPEATED=" not in result.stdout


@both_runtimes
def test_r6b_windows_route_passes_the_limit_to_reaper_and_names_its_timeout(tmp_path, lua):
    """Simulated: REAPER ends the process itself and returns -1005. The command stays the interpreter."""
    _models(tmp_path)
    tail = ('local emulated = reaper.ExecProcess\nreaper.ExecProcess = function(cmd, ms)\n'
            '    if not cmd:find(" \\"-c\\" ", 1, true) then return emulated(cmd, ms) end\n'
            '    print("LOOKUP=" .. ms .. " " .. cmd); return "-1005\\r\\n" end\n')
    result = _collect(lua, tmp_path, os_name="Windows", python="C:\\Python\\python.exe", tail=tail,
                      temp=_empty_temp(tmp_path), emulate=True)
    lookups = [line for line in result.stdout.splitlines() if line.startswith("LOOKUP=")]
    assert len(lookups) == 1 and lookups[0].startswith('LOOKUP=15000 "C:\\Python\\python.exe" "-c" "import sys'), lookups
    result.assert_unavailable()
    assert "helper timed out" in result.source, result.source
