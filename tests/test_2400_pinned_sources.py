"""Files whose exact content a DrumSep receipt depends on.

On Linux, Kit Split and Direct Kit are refused as soon as one of these files differs from its
reviewed hash, also when only a text changed. The other tests notice that on Linux only; this
one fails on every platform.
"""
import hashlib
import json
from pathlib import Path

import pytest


REAPER = Path(__file__).resolve().parents[1] / "scripts/reaper"
REGISTRY = json.loads((REAPER / "_internal/stemwerk_components.json").read_text(encoding="utf-8"))
PINNED = REGISTRY["nvidia_provisioning_identity"]


def test_the_registry_still_pins_both_files():
    assert set(PINNED) == {"STEMwerk_Bootstrap_Linux.sh", "stemwerk_drumsep_process.py"}


@pytest.mark.parametrize("name", sorted(PINNED))
def test_a_pinned_file_has_its_reviewed_content(name):
    (path,) = [p for p in (REAPER / name, REAPER / "_internal" / name) if p.is_file()]
    # A Windows checkout may carry CRLF; the reviewed content is LF.
    content = path.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(content).hexdigest() == PINNED[name]["current_sha256"], (
        f"{name} changed: Kit Split and Direct Kit would be refused on Linux")
