"""LI-03.4 MS6-R6 -- the two defects left in the model-ownership lookup after MS6-R5.

  R6-A  The lookup printed bare file names between two marker lines. A declared file named like the
        end marker cut the list short, and text that was not a name counted as one, so files the
        registry declares were reported as unowned. The response is now a single frame with its
        own name count and length, and the names hex-encoded, so no name can look like part of it.
        The whole response has to match before any file is classified.

Windows and macOS behaviour is simulated on this host; the Linux cases execute for real.
"""

from __future__ import annotations

import json
import shutil
import sys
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
