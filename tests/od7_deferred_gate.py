"""Regression gate for the deferred tests of the model-ownership inventory (decision register OD-7).

    python tests/od7_deferred_gate.py [--report FILE] [tests ...]

The default gate requires exactly the test IDs in od7_expected_failures.json and od7_required_passes.json.
Every required case must be collected once and report setup, call and teardown. Deferred calls must fail
with their recorded signature. All other phases, including every phase of every required passing test,
must pass.

An alternate --cases file is for focused controls. Its cases and optional required_passes specify the
entire expected selection for that control.
There is deliberately no option that records new expectations: a changed failure has to be judged first.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name("od7_expected_failures.json")
REQUIRED_PASSES = Path(__file__).with_name("od7_required_passes.json")
FIELDS = ("phase", "at", "exception", "diagnostic_sha256")
PASS_PHASES = [("setup", "passed"), ("call", "passed"), ("teardown", "passed")]
DEFERRED_PHASES = [("setup", "passed"), ("call", "failed"), ("teardown", "passed")]


def normalize(text: str, scratch: str) -> str:
    """Remove only what depends on the machine or the run: folders, addresses, fractions of a second."""
    for path, label in ((scratch, "<scratch>"), (str(ROOT), "<repo>"), (sys.executable, "<python>"),
                        (shutil.which("lua5.4"), "<lua5.4>"), (shutil.which("luajit"), "<luajit>")):
        text = text.replace(path, label) if path else text
    text = re.sub(r"(?<!\\)[^\s:'\"\\]*/(?=full_bundle_\w+\.lua:)", "<scratch>/", text)  # Lua shortens long paths itself
    text = re.sub(r"'\n\s*[-+]\s+'", "", text)  # pytest wraps a long string in a diff depending on its length
    text = re.sub(r"\b0x[0-9a-f]+\b", "<address>", text)
    return re.sub(r"\b(\d+)\.\d{6,}\b", r"\1.<fraction>", text)


def describe(phase: str, excinfo, scratch: str) -> dict:
    """What identifies a failure. Chained exceptions are part of the diagnostic."""
    name = lambda error: f"{type(error).__module__}.{type(error).__qualname__}"
    at = [f"{Path(entry.path).relative_to(ROOT).as_posix()}:{entry.lineno + 1}"
          for entry in excinfo.traceback if Path(entry.path).is_relative_to(ROOT)]
    error, diagnostic = excinfo.value, str(excinfo.value)
    while error := error.__cause__ or (None if error.__suppress_context__ else error.__context__):
        diagnostic += f"\n--- while handling {name(error)}: {error}"
    diagnostic = normalize(diagnostic, scratch)
    return {"phase": phase, "at": at, "exception": name(excinfo.value),
            "diagnostic_sha256": hashlib.sha256(diagnostic.encode("utf-8", "backslashreplace")).hexdigest(), "diagnostic": diagnostic}


class Recorder:
    def __init__(self, scratch: str):
        self.scratch = scratch
        self.collected = []
        self.reports = {}
        self.problems = []

    def pytest_collection_finish(self, session):
        self.collected.extend(item.nodeid for item in session.items)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        report = yield
        report.od7_failure = describe(call.when, call.excinfo, self.scratch) if call.excinfo else None
        return report

    def pytest_runtest_logreport(self, report):
        outcome = "xfail/xpass" if hasattr(report, "wasxfail") else report.outcome
        self.reports.setdefault(report.nodeid, []).append((report.when, outcome, getattr(report, "od7_failure", None)))

    def pytest_collectreport(self, report):
        if report.failed or report.skipped:
            self.problems.append(f"{report.nodeid}: collection {report.outcome}\n{report.longreprtext}")

    def pytest_keyboard_interrupt(self, excinfo):
        self.problems.append(f"pytest interrupted: {excinfo.value}")

    def pytest_sessionfinish(self, session):
        if reason := session.shouldfail or session.shouldstop:
            self.problems.append(f"pytest stopped before completing the run: {reason}")


def check_collection(selection: set[str], collected: list[str]) -> list[str]:
    counts = Counter(collected)
    return (
        [f"{nodeid}: was not collected" for nodeid in sorted(selection - counts.keys())]
        + [f"{nodeid}: collected outside the expected selection" for nodeid in sorted(counts.keys() - selection)]
        + [f"{nodeid}: collected more than once ({count})" for nodeid, count in sorted(counts.items()) if count > 1]
    )


def evaluate(expected: dict, reports: dict, required_passes: set[str]) -> tuple[list[str], list[str]]:
    """Return matched deferred cases and problems for the entire expected selection."""
    matched, problems = [], []
    selection = expected.keys() | required_passes
    for nodeid in sorted(selection - reports.keys()):
        problems.append(f"{nodeid}: did not run")
    for nodeid in sorted(reports.keys() - selection):
        problems.append(f"{nodeid}: ran outside the expected selection")

    for nodeid in sorted(required_passes & reports.keys()):
        steps = reports[nodeid]
        outcomes = [(when, outcome) for when, outcome, _ in steps]
        if outcomes != PASS_PHASES or any(failure for _, _, failure in steps):
            problems.append(f"{nodeid}: required test did not pass all phases: {outcomes}")

    for nodeid, entry in expected.items():
        if nodeid not in reports:
            continue
        steps = reports[nodeid]
        outcomes = [(when, outcome) for when, outcome, _ in steps]
        if outcomes == PASS_PHASES:
            problems.append(f"{nodeid}: PASSED although its feature is deferred")
        elif outcomes != DEFERRED_PHASES or steps[0][2] or steps[2][2]:
            problems.append(f"{nodeid}: not a plain call failure: {outcomes}" + "".join(
                f"\n  {failure['phase']}: {failure['exception']} at {failure['at']}\n  {failure['diagnostic']}" for *_, failure in steps if failure))
        else:
            failure = steps[1][2]
            if not failure:
                problems.append(f"{nodeid}: failed without a recorded diagnostic")
                continue
            observed = {field: failure.get(field) for field in FIELDS}
            wrong = [field for field in FIELDS if observed[field] != entry[field]]
            if wrong:
                problems.append(f"{nodeid}: failed in another way than recorded ({', '.join(wrong)})\n  expected: {entry}\n"
                                f"  observed: {observed}\n  {failure.get('diagnostic', '')}")
            else:
                matched.append(nodeid)
    return matched, sorted(problems)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tests", nargs="*", help="what pytest runs; default: all LI-03.4 tests")
    parser.add_argument("--cases", type=Path, help="alternate selection for a focused control")
    parser.add_argument("--report", type=Path, help="write the selection, collection and results as JSON")
    parser.add_argument("-p", dest="plugins", action="append", default=[], help="pytest plugin, used by the gate's own controls")
    options = parser.parse_args(argv)
    config = json.loads((options.cases or CASES).read_text(encoding="utf-8"))
    expected = config["cases"]
    if options.cases is None:
        passing_ids = json.loads(REQUIRED_PASSES.read_text(encoding="utf-8"))["required_passes"]
    else:
        passing_ids = config.get("required_passes", [])
    if not isinstance(passing_ids, list) or not all(isinstance(nodeid, str) and nodeid for nodeid in passing_ids):
        parser.error("required_passes must be a list of test IDs")
    required_passes = set(passing_ids)
    if len(required_passes) != len(passing_ids) or expected.keys() & required_passes:
        parser.error("expected test IDs must be unique across deferred and passing cases")
    selection = expected.keys() | required_passes
    if not selection:
        parser.error("the expected test selection is empty")
    tests = options.tests or sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test_li03_4*.py"))
    os.chdir(ROOT)
    with tempfile.TemporaryDirectory(prefix="od7-gate-", ignore_cleanup_errors=True) as scratch:
        scratch = os.path.realpath(scratch)
        recorder = Recorder(scratch)
        # Full diagnostics: pytest otherwise shortens them depending on path lengths and the CI variable.
        code = pytest.main(["-q", "--tb=no", "-rN", "-o", "verbosity_assertions=2", "-p", "no:cacheprovider", "--basetemp", f"{scratch}/pytest",
                            *(arg for plugin in options.plugins for arg in ("-p", plugin)), *tests], plugins=[recorder])
    matched, problems = evaluate(expected, recorder.reports, required_passes)
    problems = recorder.problems + check_collection(selection, recorder.collected) + problems
    if code != (pytest.ExitCode.TESTS_FAILED if expected else pytest.ExitCode.OK):
        problems.insert(0, f"pytest ended with exit code {int(code)}")
    if options.report:
        options.report.write_text(json.dumps({
            "scope": "gate" if options.cases is None else "control",
            "expected_test_ids": sorted(selection),
            "collected_test_ids": recorder.collected,
            "pytest_exit_code": int(code),
            "matched": matched,
            "problems": problems,
            "reports": recorder.reports,
        }, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for problem in problems:
        print("GATE PROBLEM", problem)
    label = "gate" if options.cases is None else "control"
    print(f"OD-7 deferral {label}: {'FAIL' if problems else 'PASS'} -- {len(matched)} of {len(expected)} deferred cases failed exactly as recorded, "
          f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
