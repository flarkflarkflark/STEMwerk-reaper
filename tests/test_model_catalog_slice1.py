"""Slice 1 model-catalog tests (STEMwerk 2.3.2.x).

Hermetic: no network, no torch/audio_separator, no model download. Exercises
the stdlib-only ``stemwerk_model_catalog`` module added by Slice 1, the
packaging manifests that must ship it, and the release gate.

Coverage:
  * catalog completeness and identity resolution
  * SHA-256 / size / URL metadata vs the verified STEMwerkPLUS contract
  * existing-catalog compatibility (Demucs / DrumSep not shadowed)
  * optional-model behaviour: absent assets do not fail; missing YAML with CKPT
  * offline, read-only integrity verification
  * packaging manifests ship the module (Windows/macOS); Linux auto-includes
  * ReaPack index ships the catalog module on an immutable ref
  * tools/release_gate.py --check passes on the patched tree
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_model_catalog.py"


def _load_catalog_module():
    spec = importlib.util.spec_from_file_location("stemwerk_model_catalog_slice1", MODULE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cat = _load_catalog_module()


# ---------------------------------------------------------------------------
# 1. Catalog completeness & identity resolution
# ---------------------------------------------------------------------------

def test_catalog_is_complete():
    # Completeness is one check over the shared registry -- the registry source plus the additive
    # catalog (MS5B) -- not the catalog alone. The catalog-owned ids must still be in the report.
    report = cat.catalog_completeness()
    assert set(report.keys()) == set(cat.model_registry())
    assert {"vocals_hq", "dereverb"} <= set(report.keys())
    for logical_id, missing in report.items():
        assert missing == [], f"{logical_id} missing metadata: {missing}"


def test_required_model_ids_are_known():
    for logical_id in cat.required_model_ids():
        assert cat.get_model(logical_id) is not None


def test_logical_id_resolves_to_primary_asset():
    assert cat.resolve_model_identity("vocals_hq")["primary_asset"] == "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    assert cat.resolve_model_identity("dereverb")["primary_asset"] == "Reverb_HQ_By_FoxJoy.onnx"


def test_legacy_filename_resolves_back_to_logical_id():
    assert cat.resolve_model_identity("model_bs_roformer_ep_317_sdr_12.9755.ckpt")["logical_id"] == "vocals_hq"
    assert cat.resolve_model_identity("model_bs_roformer_ep_317_sdr_12.9755.yaml")["logical_id"] == "vocals_hq"
    assert cat.resolve_model_identity("Reverb_HQ_By_FoxJoy.onnx")["logical_id"] == "dereverb"


def test_unknown_name_passes_through_unresolved():
    resolved = cat.resolve_model_identity("some_unknown_model.onnx")
    assert resolved["resolved"] is False
    assert resolved["primary_asset"] == "some_unknown_model.onnx"


def test_required_assets_cover_all_catalog_files():
    assert cat.model_files("vocals_hq") == [
        "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        "model_bs_roformer_ep_317_sdr_12.9755.yaml",
    ]
    assert cat.model_files("dereverb") == ["Reverb_HQ_By_FoxJoy.onnx"]


# ---------------------------------------------------------------------------
# 2. SHA-256 / size / URL metadata (values from STEMwerkPLUS contract)
# ---------------------------------------------------------------------------

def test_sha256_metadata_matches_verified_contract():
    assert cat.expected_sha256("model_bs_roformer_ep_317_sdr_12.9755.ckpt") == (
        "5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa")
    assert cat.expected_sha256("model_bs_roformer_ep_317_sdr_12.9755.yaml") == (
        "2bfdd16c656bd9519aba757cc4f8834b7ede675eb1e00ec4772d74ae1c41af7f")
    assert cat.expected_sha256("Reverb_HQ_By_FoxJoy.onnx") == (
        "233bb5c6aaa365e568659a0a81211746fa881f8f47f82d9e864fce1f7692db80")


def test_size_metadata_matches_verified_contract():
    assert cat.expected_size("model_bs_roformer_ep_317_sdr_12.9755.ckpt") == 639331213
    assert cat.expected_size("model_bs_roformer_ep_317_sdr_12.9755.yaml") == 2273
    assert cat.expected_size("Reverb_HQ_By_FoxJoy.onnx") == 66780123


def test_url_metadata_matches_verified_contract():
    assert cat.VOCALS_HQ_MODEL["assets"][0]["url"] == (
        "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt")
    assert cat.VOCALS_HQ_MODEL["assets"][1]["url"] == (
        "https://raw.githubusercontent.com/TRvlvr/application_data/22b79fc01ada8f3b9e3526ad0ed645af414a7cde/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml")
    assert cat.DEREVERB_MODEL["assets"][0]["url"] == (
        "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/Reverb_HQ_By_FoxJoy.onnx")


def test_unknown_filename_has_no_metadata():
    assert cat.expected_sha256("nope.ckpt") is None
    assert cat.expected_size("nope.ckpt") is None


# ---------------------------------------------------------------------------
# 3. Existing catalog compatibility (Demucs / DrumSep preserved)
# ---------------------------------------------------------------------------

def test_catalog_does_not_shadow_existing_model_identities():
    for existing in ("htdemucs", "htdemucs_ft", "htdemucs_6s",
                     "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"):
        assert cat.resolve_model_identity(existing)["resolved"] is False


def test_existing_demucs_resolver_is_unchanged():
    core_src = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
    sys.path.insert(0, str(core_src))
    try:
        from stemwerk_core.models import resolve_model_name
        assert resolve_model_name("htdemucs") == "htdemucs"
        assert resolve_model_name("htdemucs_ft") == "htdemucs_ft"
    finally:
        if str(core_src) in sys.path:
            sys.path.remove(str(core_src))


# ---------------------------------------------------------------------------
# 4. Optional-model behaviour: absent assets never fail core; read-only verify
# ---------------------------------------------------------------------------

def test_absent_optional_asset_reports_missing_not_error(tmp_path):
    target = tmp_path / "Reverb_HQ_By_FoxJoy.onnx"
    # Missing optional assets must surface as "missing" (a status), never an
    # exception or core failure, and must never be created/repaired by verify.
    assert cat.verify_model_asset(str(target), "Reverb_HQ_By_FoxJoy.onnx") == "missing"
    assert not target.exists(), "verify_model_asset must be strictly read-only"


def test_missing_yaml_with_existing_ckpt(tmp_path):
    ckpt_name = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    yaml_name = "model_bs_roformer_ep_317_sdr_12.9755.yaml"
    fixture = b"ckpt-fixture"
    ckpt = tmp_path / ckpt_name
    ckpt.write_bytes(fixture)
    asset = cat.VOCALS_HQ_MODEL["assets"][0]
    orig_sha, orig_size = asset["sha256"], asset["size"]
    try:
        asset["sha256"] = hashlib.sha256(fixture).hexdigest()
        asset["size"] = len(fixture)
        assert cat.verify_model_asset(str(ckpt), ckpt_name) == "ok"
        assert cat.verify_model_asset(str(tmp_path / yaml_name), yaml_name) == "missing"
    finally:
        asset["sha256"], asset["size"] = orig_sha, orig_size


# ---------------------------------------------------------------------------
# 5. Offline, read-only integrity verification
# ---------------------------------------------------------------------------

def test_verify_module_never_performs_network_io():
    src = MODULE_PATH.read_text(encoding="utf-8")
    for banned in ("urllib", "requests", "socket", "http.client", "urlopen"):
        assert banned not in src, f"catalog module must not do network I/O (found {banned})"


def test_verify_module_never_writes_or_deletes():
    src = MODULE_PATH.read_text(encoding="utf-8")
    for banned in ('"w"', "'w'", '"wb"', "'wb'", '"a"', "'a'", "os.remove", "unlink", "shutil", "os.replace"):
        assert banned not in src, f"catalog module must be read-only (found {banned})"


def test_wrong_size_reports_invalid(tmp_path):
    p = tmp_path / "model_bs_roformer_ep_317_sdr_12.9755.yaml"
    p.write_bytes(b"tiny")
    assert cat.verify_model_asset(str(p),
                                  "model_bs_roformer_ep_317_sdr_12.9755.yaml") == "invalid"


def test_wrong_hash_reports_invalid(tmp_path):
    filename = "Reverb_HQ_By_FoxJoy.onnx"
    fixture = b"wrong-content"
    p = tmp_path / filename
    p.write_bytes(fixture)
    asset = cat.DEREVERB_MODEL["assets"][0]
    orig_sha, orig_size = asset["sha256"], asset["size"]
    try:
        asset["size"] = len(fixture)                       # size check passes
        asset["sha256"] = hashlib.sha256(b"other").hexdigest()  # hash check fails
        assert cat.verify_model_asset(str(p), filename) == "invalid"
    finally:
        asset["sha256"], asset["size"] = orig_sha, orig_size


def test_correct_hash_reports_ok(tmp_path):
    filename = "Reverb_HQ_By_FoxJoy.onnx"
    fixture = b"slice1-fixture-bytes"
    p = tmp_path / filename
    p.write_bytes(fixture)
    asset = cat.DEREVERB_MODEL["assets"][0]
    orig_sha, orig_size = asset["sha256"], asset["size"]
    try:
        asset["sha256"] = hashlib.sha256(fixture).hexdigest()
        asset["size"] = len(fixture)
        assert cat.verify_model_asset(str(p), filename) == "ok"
    finally:
        asset["sha256"], asset["size"] = orig_sha, orig_size


# ---------------------------------------------------------------------------
# 6. Packaging: Windows/macOS ship the module; ReaPack deferred; gate passes
# ---------------------------------------------------------------------------

def test_packaging_manifests_reference_module():
    manifests = [
        ROOT / "installer" / "windows" / "STEMwerk_Windows_Payload.iss",
        ROOT / "installer" / "macos" / "payload-manifest.txt",
    ]
    for p in manifests:
        assert p.exists(), f"missing packaging manifest: {p}"
        assert "stemwerk_model_catalog.py" in p.read_text(encoding="utf-8"), \
            f"{p.name} does not ship stemwerk_model_catalog.py"


def test_reapack_index_ships_catalog_on_immutable_ref():
    index = ET.parse(ROOT / "index.xml")
    source = index.find(".//source[@file='../_internal/stemwerk_model_catalog.py']")
    assert source is not None
    url = (source.text or "").strip()
    match = re.fullmatch(
        r"https://raw\.githubusercontent\.com/[^/]+/[^/]+/([^/]+)/"
        r"scripts/reaper/_internal/stemwerk_model_catalog\.py",
        url,
    )
    assert match, url
    ref = match[1]
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert ref != "v2.3.1.3", url
    assert re.fullmatch(r"[0-9a-fA-F]{40}", ref) or ref == f"v{version}", url


def test_release_gate_passes_on_patched_tree():
    # Exercises the exact release-gate CLI (offline; no --network) the
    # release process runs: python tools/release_gate.py --check.
    import subprocess
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "release_gate.py"), "--check"],
        capture_output=True, text=True, cwd=str(ROOT), timeout=120,
    )
    assert proc.returncode == 0, (
        f"release gate failed (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    )


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
