from __future__ import annotations

import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PAYLOAD_ISS = ROOT / "installer" / "windows" / "STEMwerk_Windows_Payload.iss"
MANIFEST = ROOT / "installer" / "macos" / "payload-manifest.txt"
WINDOWS_DIR = PAYLOAD_ISS.parent

SOURCE_RE = re.compile(
    r'^Source: "(?P<source>[^"]+)"; DestDir: "(?P<dest>[^"]+)"; Flags: (?P<flags>.+)$',
    re.MULTILINE,
)

# Every runtime component of the De-Reverb route, as (repository path, path
# relative to the installed scripts root). The P3a provisioner is shipped next to
# the catalog but is never loaded by the route itself.
DEREVERB_COMPONENTS = [
    ("scripts/reaper/STEMwerk_De-Reverb.lua", "STEMwerk_De-Reverb.lua"),
    ("scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua", "_internal/STEMwerk_Dereverb_Workflow.lua"),
    ("scripts/reaper/_internal/STEMwerk_Dereverb_Import.lua", "_internal/STEMwerk_Dereverb_Import.lua"),
    ("scripts/reaper/_internal/stemwerk_model_catalog.py", "_internal/stemwerk_model_catalog.py"),
    ("scripts/reaper/_internal/stemwerk_model_provision.py", "_internal/stemwerk_model_provision.py"),
    ("scripts/reaper/_internal/stemwerk_wav_validation.py", "_internal/stemwerk_wav_validation.py"),
]
IDS = [Path(source).name for source, _ in DEREVERB_COMPONENTS]


def windows_entries() -> set[tuple[str, str, str]]:
    text = PAYLOAD_ISS.read_text(encoding="utf-8")
    return {
        (match["source"], match["dest"], match["flags"].strip())
        for match in SOURCE_RE.finditer(text)
    }


def macos_entries() -> set[tuple[str, str]]:
    entries = set()
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        source, destination = line.split("\t", 1)
        entries.add((source, destination))
    return entries


@pytest.mark.parametrize("source,relative", DEREVERB_COMPONENTS, ids=IDS)
def test_dereverb_component_is_in_windows_payload(source: str, relative: str) -> None:
    directory = relative.rpartition("/")[0]
    expected_source = "..\\..\\" + source.replace("/", "\\")
    expected_dest = "{app}\\" + directory if directory else "{app}"
    assert (expected_source, expected_dest, "ignoreversion") in windows_entries()
    assert (WINDOWS_DIR / Path(expected_source.replace("\\", "/"))).resolve().is_file()


@pytest.mark.parametrize("source,relative", DEREVERB_COMPONENTS, ids=IDS)
def test_dereverb_component_is_in_macos_manifest(source: str, relative: str) -> None:
    assert (source, relative) in macos_entries()
    assert (ROOT / source).is_file()
