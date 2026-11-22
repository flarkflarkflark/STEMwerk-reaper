from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from tools import release_gate


ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = (
    "STEMwerk_De-Reverb.lua",
    "_internal/STEMwerk_Dereverb_Import.lua",
    "_internal/STEMwerk_Dereverb_Workflow.lua",
    "_internal/stemwerk_model_catalog.py",
    "_internal/stemwerk_model_provision.py",
    "_internal/stemwerk_wav_validation.py",
)
RAW_PREFIX = "https://raw.githubusercontent.com/flarkflarkflark/STEMwerk-reaper/"


def test_p5_reapack_has_one_version_and_no_duplicate_sources() -> None:
    tree = ET.parse(ROOT / "index.xml")
    versions = tree.findall(".//version")
    assert len(versions) == 1
    assert versions[0].get("name") == (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert versions[0].findall("source") == tree.findall(".//source")

    sources, warnings = release_gate.collect_sources(tree)
    assert not warnings
    for paths in ([source.file_attr for source in sources], [source.repo_path for source in sources]):
        duplicates = {path: count for path, count in Counter(paths).items() if count > 1}
        assert not duplicates, duplicates

    wheel_parity = release_gate.check_vendor_wheel_index_parity(ROOT, sources)
    assert wheel_parity.status == "PASS", wheel_parity.messages


def test_p5_reapack_registers_all_six_files_with_immutable_refs() -> None:
    tree = ET.parse(ROOT / "index.xml")
    sources = {source.get("file"): source for source in tree.findall(".//source")}
    expected = {f"../{path}" for path in PAYLOAD}
    missing = sorted(expected - sources.keys())
    assert not missing, f"missing ReaPack sources: {missing}"

    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    for path in PAYLOAD:
        source = sources[f"../{path}"]
        url = (source.text or "").strip()
        match = re.fullmatch(re.escape(RAW_PREFIX) + r"([^/]+)/" + re.escape(f"scripts/reaper/{path}"), url)
        assert match, url
        ref = match[1]
        assert ref != "v2.3.1.3", f"{path} is absent from the v2.3.1.3 payload"
        assert re.fullmatch(r"[0-9a-fA-F]{40}", ref) or ref == f"v{version}", url

        if path == "STEMwerk_De-Reverb.lua":
            assert source.get("type") == "script" and source.get("main") == "main"
        else:
            assert source.get("type") == "file" and source.get("main") is None


def test_p5_production_contract_requires_all_six_files_as_common() -> None:
    contract = release_gate.parse_production_payload_contract(release_gate.PRODUCTION_PAYLOAD_CONTRACT)
    assert {f"scripts/reaper/{path}" for path in PAYLOAD} <= contract.required["common"]


def test_p5_native_manifests_ship_all_six_files_at_matching_destinations() -> None:
    windows = (ROOT / "installer/windows/STEMwerk_Windows_Payload.iss").read_text(encoding="utf-8")
    windows_mappings = re.findall(r'^Source: "([^"]+)"; DestDir: "([^"]+)";', windows, re.MULTILINE)
    macos = (ROOT / "installer/macos/payload-manifest.txt").read_text(encoding="utf-8")
    macos_mappings = [
        line.split("\t") for line in macos.splitlines() if line and not line.startswith("#")
    ]

    for path in PAYLOAD:
        macos_source = f"scripts/reaper/{path}"
        assert [dest for source, dest in macos_mappings if source == macos_source] == [path], macos_source

        windows_source = "..\\..\\scripts\\reaper\\" + path.replace("/", "\\")
        windows_parent = Path(path).parent
        windows_dest = r"{app}\_internal" if windows_parent.name == "_internal" else "{app}"
        assert [dest for source, dest in windows_mappings if source == windows_source] == [windows_dest], windows_source
