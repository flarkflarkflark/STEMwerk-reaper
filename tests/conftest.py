import json
import os
import sys

import pytest

# Ensure project root is on sys.path so tests can import local modules
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def pytest_collection_modifyitems(items):
    """Mark the tests of the deferred model-ownership inventory (OD-7).

    They still run. Strict means that a pass fails the suite, so the list cannot outlive the deferral.
    """
    path = os.path.join(os.path.dirname(__file__), "od7_deferred_tests.json")
    with open(path, encoding="utf-8") as stream:
        deferred = json.load(stream)["tests"]
    for item in items:
        entry = deferred.get(f"{item.path.name}::{getattr(item, 'originalname', item.name)}")
        if entry:
            item.add_marker(pytest.mark.xfail(strict=True, reason="OD-7 deferred: " + entry["reason"]))
