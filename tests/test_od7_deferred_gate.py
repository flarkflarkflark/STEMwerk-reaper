"""Controls for od7_deferred_gate.py: only the recorded OD-7 failure counts as expected.

The faults are injected into real deferred tests, through the real gate.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import od7_deferred_gate as gate

TESTS = Path(__file__).parent
EXPECTED = json.loads(gate.CASES.read_text(encoding="utf-8"))["cases"]
MISSING_FUNCTION = "tests/test_li03_4_ms5c_unowned_reporting.py::test_existing_invariants_are_not_broken"
ASSERTION = "tests/test_li03_4_ms5c_unowned_reporting.py::test_readme_describes_the_new_category"
REQUIRED_PASS = "tests/test_li03_4_ms6_r7_inventory_deferral.py::test_r7_no_dormant_code_of_the_inventory_remains"

FAULTS = '''
import os
import pytest
from _pytest.runner import runtestprotocol

FAULT = os.environ["OD7_GATE_FAULT"]

def pytest_collection_modifyitems(items):
    if FAULT == "deselected":
        items.clear()
    if FAULT == "broad xfail mark":
        for item in items:
            item.add_marker(pytest.mark.xfail(strict=True))
    if FAULT == "duplicate collection":
        items.append(items[-1])

@pytest.hookimpl(tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    if FAULT == "missing teardown report" and item.name == "test_r7_no_dormant_code_of_the_inventory_remains":
        for report in runtestprotocol(item, log=False, nextitem=nextitem):
            if report.when != "teardown":
                item.ihook.pytest_runtest_logreport(report=report)
        return True

def pytest_runtest_logfinish(nodeid):
    if FAULT == "interrupted":
        pytest.exit("unrelated interruption", returncode=1)

@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    if FAULT == "setup hook":
        raise RuntimeError("unrelated")

@pytest.fixture(autouse=True)
def fault():
    if FAULT == "fixture setup":
        raise RuntimeError("unrelated")
    assert FAULT != "fixture assertion", "unrelated"
    yield
    if FAULT == "fixture teardown":
        raise RuntimeError("unrelated")

@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_call(item):
    if FAULT == "error before the test body":
        raise RuntimeError("unrelated")
    assert FAULT != "assertion before the test body", "unrelated"
    if FAULT == "skipped":
        pytest.skip("unrelated")
    if FAULT == "required pass skipped" and item.name == "test_r7_no_dormant_code_of_the_inventory_remains":
        pytest.skip("unrelated")
    if FAULT == "test passes":
        item.obj = lambda **arguments: None
    try:
        return (yield)
    except AssertionError as error:
        if FAULT == "same place and type, other diagnostic":
            error.args = ("unrelated",)
        if FAULT == "failure during handling of another":
            error.__context__ = RuntimeError("unrelated")
        raise
'''


def _gate(tmp_path: Path, nodeid: str, fault: str, *arguments: str,
          required_passes: tuple[str, ...] = (), addopts: str = "") -> tuple[int, str]:
    (tmp_path / "od7_gate_faults.py").write_text(FAULTS, encoding="utf-8")
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps({"cases": {nodeid: EXPECTED[nodeid]}, "required_passes": required_passes}), encoding="utf-8")
    env = {**os.environ, "OD7_GATE_FAULT": fault, "PYTHONPATH": str(tmp_path), "PYTEST_ADDOPTS": addopts}
    proc = subprocess.run([sys.executable, "-B", gate.__file__, "--cases", str(cases), "-p", "od7_gate_faults", *(arguments or [nodeid])],
                          capture_output=True, text=True, timeout=120, env=env)
    return proc.returncode, proc.stdout + proc.stderr


@pytest.mark.parametrize("nodeid", [MISSING_FUNCTION, ASSERTION])
def test_the_recorded_failure_is_accepted(tmp_path, nodeid):
    code, out = _gate(tmp_path, nodeid, "none")
    assert code == 0 and "OD-7 deferral control: PASS -- 1 of 1" in out and "1 failed" in out, out


@pytest.mark.parametrize("fault, reported", [
    ("setup hook", "not a plain call failure"),
    ("fixture setup", "not a plain call failure"),
    ("fixture assertion", "not a plain call failure"),
    ("fixture teardown", "not a plain call failure"),
    ("error before the test body", "failed in another way than recorded (at, exception, diagnostic_sha256)"),
    ("assertion before the test body", "failed in another way than recorded (at, diagnostic_sha256)"),
    ("same place and type, other diagnostic", "failed in another way than recorded (diagnostic_sha256)"),
    ("failure during handling of another", "failed in another way than recorded (diagnostic_sha256)"),
    ("test passes", "PASSED although its feature is deferred"),
    ("skipped", "not a plain call failure"),
    ("broad xfail mark", "not a plain call failure"),
    ("deselected", "did not run"),
])
def test_anything_else_fails_the_gate(tmp_path, fault, reported):
    code, out = _gate(tmp_path, ASSERTION, fault)
    assert code == 1 and "FAIL -- 0 of 1" in out, out
    assert f"GATE PROBLEM {ASSERTION}: {reported}" in out, out


def test_a_failure_outside_the_list_fails_the_gate(tmp_path):
    code, out = _gate(tmp_path, ASSERTION, "none", ASSERTION, MISSING_FUNCTION, required_passes=(MISSING_FUNCTION,))
    assert code == 1 and "1 of 1 deferred cases" in out, out
    assert f"GATE PROBLEM {MISSING_FUNCTION}: required test did not pass all phases" in out, out


def test_a_file_that_cannot_be_collected_fails_the_gate(tmp_path):
    broken = tmp_path / "test_broken.py"
    broken.write_text("import no_such_module\n", encoding="utf-8")
    code, out = _gate(tmp_path, ASSERTION, "none", ASSERTION, str(broken))
    assert code == 1 and "collection failed" in out, out


@pytest.mark.parametrize("fault, addopts, problem", [
    ("none", "--maxfail=1", "did not run"),
    ("required pass skipped", "", "required test did not pass all phases"),
    ("missing teardown report", "", "required test did not pass all phases"),
    ("none", "-k test_readme_describes_the_new_category", "was not collected"),
])
def test_a_required_pass_cannot_disappear_or_report_only_some_phases(tmp_path, fault, addopts, problem):
    code, out = _gate(tmp_path, ASSERTION, fault, ASSERTION, REQUIRED_PASS,
                      required_passes=(REQUIRED_PASS,), addopts=addopts)
    assert code == 1 and "FAIL -- 1 of 1" in out, out
    assert f"GATE PROBLEM {REQUIRED_PASS}: {problem}" in out, out


def test_a_test_outside_the_selection_is_rejected_even_if_it_passes(tmp_path):
    code, out = _gate(tmp_path, ASSERTION, "none", ASSERTION, REQUIRED_PASS)
    assert code == 1 and "FAIL -- 1 of 1" in out, out
    assert f"GATE PROBLEM {REQUIRED_PASS}: collected outside the expected selection" in out, out
    assert f"GATE PROBLEM {REQUIRED_PASS}: ran outside the expected selection" in out, out


def test_a_duplicate_collection_is_rejected(tmp_path):
    code, out = _gate(tmp_path, ASSERTION, "duplicate collection")
    assert code == 1 and "FAIL" in out, out
    assert f"GATE PROBLEM {ASSERTION}: collected more than once" in out, out


def test_an_interruption_is_rejected_even_if_its_exit_code_matches(tmp_path):
    code, out = _gate(tmp_path, ASSERTION, "interrupted")
    assert code == 1 and "FAIL -- 1 of 1" in out, out
    assert "pytest interrupted: unrelated interruption" in out, out


@pytest.mark.parametrize("field", gate.FIELDS)
def test_every_recorded_field_is_compared(field):
    observed = {**EXPECTED[ASSERTION], "diagnostic": "text"}
    steps = lambda failure: {ASSERTION: [("setup", "passed", None), ("call", "failed", failure), ("teardown", "passed", None)]}
    expected = {ASSERTION: EXPECTED[ASSERTION]}
    assert gate.evaluate(expected, steps(observed), set()) == ([ASSERTION], [])
    matched, problems = gate.evaluate(expected, steps({**observed, field: "changed"}), set())
    assert not matched and len(problems) == 1 and f"than recorded ({field})" in problems[0], problems


def test_normalization_keeps_everything_that_is_not_machine_dependent():
    text = "/s/a/full_bundle_probe.lua:7453: expected 2 probes, got 1 at 0x7f00 after 12.0123456 s in /other/place 14.5"
    assert gate.normalize(text, "/s") == "<scratch>/full_bundle_probe.lua:7453: expected 2 probes, got 1 at <address> after 12.<fraction> s in /other/place 14.5"


def test_the_list_is_exact_and_belongs_to_the_deferral_list():
    ledger = json.loads((TESTS / "od7_deferred_tests.json").read_text(encoding="utf-8"))["tests"]
    assert len(EXPECTED) == 154
    assert {nodeid.removeprefix("tests/").split("[")[0] for nodeid in EXPECTED} == set(ledger)
    for nodeid, entry in EXPECTED.items():
        assert tuple(entry) == gate.FIELDS and entry["phase"] == "call" and len(entry["diagnostic_sha256"]) == 64, nodeid
        assert entry["at"][0].startswith(nodeid.split("::")[0] + ":"), nodeid


def test_pytest_itself_does_not_know_the_deferral():
    """No conversion to xfail: in an ordinary run a deferred test fails like any other test."""
    source = (TESTS / "conftest.py").read_text(encoding="utf-8")
    assert "od7" not in source.lower() and "xfail" not in source
    for name in {nodeid.split("::")[0] for nodeid in EXPECTED}:
        tree = ast.parse((gate.ROOT / name).read_text(encoding="utf-8"))
        assert not [node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "xfail"], name
