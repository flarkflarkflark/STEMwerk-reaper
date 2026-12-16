"""Regression gate for the deferred tests of the model-ownership inventory (decision register OD-7).

    python tests/od7_deferred_gate.py [--report FILE] [tests ...]

The deferred tests run like any other test and fail in every ordinary pytest run. This gate runs all
LI-03.4 tests and compares each deferred case with its own entry in od7_expected_failures.json:
node ID, phase, location, exception type and fingerprint of the normalized diagnostic.

It passes only if every listed case fails exactly as recorded and nothing else fails. A listed case that
passes, is skipped, is missing, fails differently, or also fails in setup or teardown fails the gate.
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
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name("od7_expected_failures.json")
FIELDS = ("phase", "at", "exception", "diagnostic_sha256")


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
        self.scratch, self.reports, self.collection = scratch, {}, []

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        report = yield
        report.od7_failure = describe(call.when, call.excinfo, self.scratch) if call.excinfo else None
        return report

    def pytest_runtest_logreport(self, report):
        outcome = "xfail/xpass" if hasattr(report, "wasxfail") else report.outcome
        self.reports.setdefault(report.nodeid, []).append((report.when, outcome, getattr(report, "od7_failure", None)))

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection.append(f"{report.nodeid}: collection failed\n{report.longreprtext}")


def evaluate(expected: dict, reports: dict) -> tuple[list[str], list[str]]:
    """Return the cases that failed exactly as recorded, and every problem."""
    matched, problems = [], []
    for nodeid, entry in expected.items():
        steps = reports.get(nodeid, [])
        outcomes = [(when, outcome) for when, outcome, _ in steps]
        if not steps:
            problems.append(f"{nodeid}: did not run")
        elif outcomes == [("setup", "passed"), ("call", "passed"), ("teardown", "passed")]:
            problems.append(f"{nodeid}: PASSED although its feature is deferred")
        elif outcomes != [("setup", "passed"), ("call", "failed"), ("teardown", "passed")]:
            problems.append(f"{nodeid}: not a plain call failure: {outcomes}" + "".join(
                f"\n  {failure['phase']}: {failure['exception']} at {failure['at']}\n  {failure['diagnostic']}" for *_, failure in steps if failure))
        else:
            failure = steps[1][2]
            wrong = [field for field in FIELDS if failure[field] != entry[field]]
            if wrong:
                problems.append(f"{nodeid}: failed in another way than recorded ({', '.join(wrong)})\n  expected: {entry}\n"
                                f"  observed: { {field: failure[field] for field in FIELDS} }\n  {failure['diagnostic']}")
            else:
                matched.append(nodeid)
    for nodeid in reports.keys() - expected.keys():
        problems += [f"{nodeid}: {outcome} in {when}, and not a deferred case" + (f"\n  {failure['exception']}: {failure['diagnostic']}" if failure else "")
                     for when, outcome, failure in reports[nodeid] if outcome not in ("passed", "skipped")]
    return matched, sorted(problems)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tests", nargs="*", help="what pytest runs; default: all LI-03.4 tests")
    parser.add_argument("--cases", type=Path, default=CASES, help="list of expected failures")
    parser.add_argument("--report", type=Path, help="write every observed result as JSON")
    parser.add_argument("-p", dest="plugins", action="append", default=[], help="pytest plugin, used by the gate's own controls")
    options = parser.parse_args(argv)
    expected = json.loads(options.cases.read_text(encoding="utf-8"))["cases"]
    tests = options.tests or sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test_li03_4*.py"))
    os.chdir(ROOT)
    with tempfile.TemporaryDirectory(prefix="od7-gate-", ignore_cleanup_errors=True) as scratch:
        scratch = os.path.realpath(scratch)
        recorder = Recorder(scratch)
        # Full diagnostics: pytest otherwise shortens them depending on path lengths and the CI variable.
        code = pytest.main(["-q", "--tb=no", "-rN", "-o", "verbosity_assertions=2", "-p", "no:cacheprovider", "--basetemp", f"{scratch}/pytest",
                            *(arg for plugin in options.plugins for arg in ("-p", plugin)), *tests], plugins=[recorder])
    matched, problems = evaluate(expected, recorder.reports)
    problems = recorder.collection + problems
    if code != (pytest.ExitCode.TESTS_FAILED if expected else pytest.ExitCode.OK):
        problems.insert(0, f"pytest ended with exit code {int(code)}")
    if options.report:
        options.report.write_text(json.dumps({"pytest_exit_code": int(code), "matched": matched, "problems": problems, "reports": recorder.reports},
                                             indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for problem in problems:
        print("GATE PROBLEM", problem)
    print(f"OD-7 deferral gate: {'FAIL' if problems else 'PASS'} -- {len(matched)} of {len(expected)} deferred cases failed exactly as recorded, "
          f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
