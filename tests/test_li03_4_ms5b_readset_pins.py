"""Behavioral contracts for L3 pin verification over one merged model registry.

L3 is the read-only integrity verification in `stemwerk_model_catalog.py`: `expected_sha256()`,
`expected_size()`, `verify_model_asset()` and `catalog_completeness()`. It resolves pins only
through `MODEL_CATALOG`, while the registry as the tooling assembles it is
`stemwerk_core_models.json` plus `MODEL_CATALOG` (`stemwerk_component_setup.py:25-28`). The two
views therefore disagree: `model_files("normal.fast")` is empty, a declared Demucs or DrumSep asset
has no pin through this module, and `verify_model_asset` answers `ok` for a file it never pinned --
while the provisioner rejects the same asset as `catalog_incomplete`. L3 could pass a file L3 cannot
pin, so verification was not fail-closed.

Every identity asserted here is derived from the sources themselves: the registry JSON, the catalog
descriptors, the loader's own alias map, the DrumSep helper's own constants and the stage
preflight's own projection. Nothing is written into this test as a recalled literal.

Two conditions the old implementation collapsed into `ok` must stay distinguishable: a declared
asset whose pin cannot be checked, and a file no declared identity owns. Unowned files stay outside
readiness and outside removal decisions, and the module stays strictly read-only and network-free
(`tests/test_model_catalog_slice1.py` pins the banned operations). Model selection, provisioning
eligibility, identity resolution and the registry data itself are unchanged; nothing here downloads,
writes, repairs or deletes.
"""

import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import pytest

from tests.test_b0_model_preflight import ROOT, _b0_source

INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
CAT_PATH = INTERNAL / "stemwerk_model_catalog.py"
CORE_MODELS_PATH = INTERNAL / "stemwerk_core_models.json"
DRUMSEP_HELPER_PATH = INTERNAL / "stemwerk_drumsep_process.py"
DEREVERB_WORKFLOW_PATH = INTERNAL / "STEMwerk_Dereverb_Workflow.lua"
PROCESS_PATH = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
CORE_SRC = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _named_constant(source: str, pattern: str) -> str:
    """A filename as the loader itself spells it, read from the loader's source."""
    match = re.search(pattern, source, re.MULTILINE)
    assert match, f"{pattern!r} not found in the loader source"
    return match.group(1)


cat = _load(CAT_PATH, "stemwerk_model_catalog_ms5b")
helper = _load(DRUMSEP_HELPER_PATH, "stemwerk_drumsep_process_ms5b")

for entry in (INTERNAL, CORE_SRC):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))
import stemwerk_component_setup as setup
from stemwerk_core.models import DEMUCS_AUDIO_SEPARATOR_MODEL_IDS

# The registry source, parsed independently of the module under test.
SOURCE = json.loads(CORE_MODELS_PATH.read_text(encoding="utf-8"))

# The download-verification metadata both loaders read at processing time. It is declared by no
# identity, so it can only ever be an unowned member of the model directory.
DOWNLOAD_CHECKS = _named_constant(
    PROCESS_PATH.read_text(encoding="utf-8"),
    r'def _runtime_download_checks_path\(model_cache_dir: Path\) -> Path:\n    return model_cache_dir / "([^"]+)"',
)
assert DOWNLOAD_CHECKS == _named_constant(
    DRUMSEP_HELPER_PATH.read_text(encoding="utf-8"),
    r'def _model_download_checks_path\(model_dir: Path\) -> Path:\n    return model_dir / "([^"]+)"',
), "the two loaders must read the same download-verification file"

FOXJOY_FILE = cat.MODEL_CATALOG["dereverb"]["primary_asset"]
DESCRIPTOR = SOURCE["normal.fast"]["primary_asset"]
UNTRUSTED_FIXTURE = "fixture_untrusted.ckpt"
UNDECLARED_FIXTURE = "fixture_undeclared.onnx"
UNTRUSTED_PIN = "not-a-checkable-pin"


def _view() -> dict:
    return cat.model_registry()


def _declared_by(logical_id: str):
    """Where a merged-view descriptor came from: the registry source, or the additive catalog."""
    return SOURCE[logical_id] if logical_id in SOURCE else cat.MODEL_CATALOG[logical_id]


def _owner(name: str):
    """The merged-registry identity that declares a loader-read file, or None when nothing owns it."""
    owners = [
        logical_id
        for logical_id, model in _view().items()
        if name in [asset["file"] for asset in model.get("assets", [])]
    ]
    assert len(owners) <= 1, f"{name} is declared by {owners}"
    return owners[0] if owners else None


def _trusted_pin() -> str:
    return hashlib.sha256(b"fixture bytes").hexdigest()


def _fixture_model(**over) -> dict:
    model = {
        "logical_id": "testmodel",
        "display_name": "Test Model",
        "optional": True,
        "default_selected": False,
        "verification": ["size", "sha256"],
        "credit": "test",
        "primary_asset": UNTRUSTED_FIXTURE,
        "assets": [
            {
                "file": UNTRUSTED_FIXTURE,
                "url": "https://example.invalid/fixture",
                "size": 13,
                "sha256": UNTRUSTED_PIN,
            }
        ],
    }
    model.update(over)
    return model


# --- one composition, one source -----------------------------------------------------------------


def test_the_merged_view_composes_the_existing_sources_and_redeclares_nothing():
    view = _view()
    assert cat.REGISTRY_SOURCE_PATH == CORE_MODELS_PATH
    assert set(view) == set(SOURCE) | set(cat.MODEL_CATALOG)

    # The catalog owns only its own descriptors: nothing from the registry source is re-declared,
    # and the merged view references the parsed source objects instead of copying them.
    assert all(logical_id not in cat.MODEL_CATALOG for logical_id in SOURCE)
    assert all(view[logical_id] is cat.core_models()[logical_id] for logical_id in SOURCE)
    assert all(view[logical_id] is cat.MODEL_CATALOG[logical_id] for logical_id in cat.MODEL_CATALOG)

    # The DrumSep helper reads the same source, so there is no second registry file either.
    assert helper.DRUMSEP_ASSET_MANIFEST == cat.REGISTRY_SOURCE_PATH


def test_the_setup_entry_point_consumes_the_same_composition():
    # The Setup UI's view is the same composition as L3's, from the same single source file.
    assert setup.CATALOG.REGISTRY_SOURCE_PATH == CORE_MODELS_PATH
    assert setup.MODELS == cat.model_registry() == {**SOURCE, **cat.MODEL_CATALOG}
    assert setup.LOCAL_ONLY == {
        logical_id for logical_id, model in cat.MODEL_CATALOG.items() if model.get("provisioning_source") == "local"
    }


def test_the_registry_source_is_read_when_pins_are_resolved_not_at_import(tmp_path):
    # Import does no I/O: the module loads with an unreadable source, and the failure happens when a
    # pin is resolved, so a present file is never reported verified without a resolvable pin.
    fresh = _load(CAT_PATH, "stemwerk_model_catalog_ms5b_unreadable")
    assert list(tmp_path.iterdir()) == [], "import must not create anything"
    fresh.REGISTRY_SOURCE_PATH = tmp_path / "absent-registry.json"
    fixture = tmp_path / FOXJOY_FILE
    fixture.write_bytes(b"ms5b-fixture-bytes")
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        fresh.model_registry()
    with pytest.raises(ValueError, match="model_registry_source_unreadable"):
        fresh.verify_model_asset(str(fixture), FOXJOY_FILE)
    assert list(tmp_path.iterdir()) == [fixture], "resolution must not create anything"


def test_the_read_of_the_registry_source_is_read_only(tmp_path):
    copy = tmp_path / "registry.json"
    copy.write_bytes(CORE_MODELS_PATH.read_bytes())
    parsed = json.loads(copy.read_text(encoding="utf-8"))
    assert parsed == SOURCE, "the registry source is read, never rewritten"

    view = _view()
    assert set(view) == set(parsed) | set(cat.MODEL_CATALOG)
    for logical_id, model in view.items():
        source_model = _declared_by(logical_id)
        for position, asset in enumerate(model["assets"]):
            source_asset = source_model["assets"][position]
            assert asset == source_asset, f"{logical_id} redeclares asset {asset['file']}"
            assert cat.expected_sha256(asset["file"]) == source_asset["sha256"]
            assert cat.expected_size(asset["file"]) == source_asset["size"]


def test_pins_resolve_through_the_single_merged_registry():
    for logical_id, model in _view().items():
        source_model = _declared_by(logical_id)
        assert cat.model_files(logical_id) == [a["file"] for a in model["assets"]], f"{logical_id}'s read-set"
        for asset in model["assets"]:
            source_asset = next(a for a in source_model["assets"] if a["file"] == asset["file"])
            assert cat.expected_size(asset["file"]) == source_asset["size"], f"{logical_id} cannot pin {asset['file']}"
            assert cat.expected_sha256(asset["file"]) == source_asset["sha256"], f"{logical_id} cannot pin {asset['file']}"
            assert cat.model_files(logical_id) == [a["file"] for a in model["assets"]], f"{logical_id}'s read-set"


def test_the_merged_view_reflects_live_descriptors_not_defensive_copies(monkeypatch):
    # Existing tests temporarily mutate a catalog descriptor's pin and expect verification to see
    # the mutation; the merged view must reference the same objects.
    asset = cat.MODEL_CATALOG["dereverb"]["assets"][0]
    monkeypatch.setitem(asset, "sha256", hashlib.sha256(b"probe").hexdigest())
    monkeypatch.setitem(cat.MODEL_CATALOG, "testmodel", _fixture_model())
    assert _view()["dereverb"] is cat.MODEL_CATALOG["dereverb"]
    assert cat.expected_sha256(FOXJOY_FILE) == asset["sha256"]
    assert "testmodel" in _view()


# --- the declared read-set is what the loaders actually read -------------------------------------


def test_the_declared_read_set_matches_what_the_demucs_loader_reads():
    projection = _preflight_projection()
    unqualified = []
    for alias, descriptor in sorted(DEMUCS_AUDIO_SEPARATOR_MODEL_IDS.items()):
        logical_id = _owner(descriptor)
        if logical_id is None:
            # The loader can name a model no identity declares: it has no pins, no completeness
            # obligation, and the stage preflight never requires it. The gap is derived here, so the
            # assertion holds whichever way that decision goes.
            unqualified.append(alias)
            assert alias not in projection, f"{alias} is required by the preflight but not declared"
            assert cat.model_files(alias) == [], f"{alias} unexpectedly has a declared read-set"
            continue
        declared = cat.model_files(logical_id)
        assert declared, f"L3 cannot name {logical_id}'s read-set"
        assert descriptor in declared, f"{descriptor} ({alias}) is not a declared asset of {logical_id}"
        assert projection.get(descriptor) == logical_id, f"{alias} ({descriptor}) is not covered by the projection"
        for name in declared:
            assert cat.expected_sha256(name), f"{logical_id}/{name} has no pin L3 can check"
            assert cat.expected_size(name), f"{logical_id}/{name} has no pin L3 can check"
    assert unqualified, "every loader alias is unexpectedly declared, so there is no gap left to account for"


def test_the_declared_read_set_matches_what_the_drumsep_helper_reads():
    logical_id = _owner(helper.DRUMSEP_MODEL_FILENAME)
    assert logical_id is not None, "the DrumSep checkpoint has no registry owner"
    declared = cat.model_files(logical_id)
    assert sorted(declared) == sorted([helper.DRUMSEP_MODEL_FILENAME, helper.DRUMSEP_MODEL_YAML])
    for name in declared:
        assert cat.expected_sha256(name), f"{logical_id}/{name} has no pin L3 can check"
        assert cat.expected_size(name), f"{logical_id}/{name} has no pin L3 can check"


def _preflight_projection() -> dict:
    block = _b0_source()
    table = block[block.index("B0_MODEL_REGISTRY_PRIMARY_ASSET = {"):]
    table = table[:table.index("}")]
    return dict(re.findall(r'\["([^"]+)"\] = "([^"]+)"', table))


def test_the_stage_preflight_projection_names_only_declared_pinned_assets():
    projection = _preflight_projection()
    for asset, identity in projection.items():
        assert identity in _view(), f"{identity} is not a merged-registry model"
        assert _view()[identity]["primary_asset"] == asset, f"{asset} is not {identity}'s primary asset"

    def names(function_name: str) -> set:
        source = _b0_source()
        body = source[source.index(f"function {function_name}("):]
        body = body[:body.index("\nend")]
        return set(re.findall(r'\{ name = "([^"]+)", minBytes = \d+ \}', body))

    read_by_stage = names("B0_requiredNormalModelAssets") | names("B0_directKitAssets")
    workflow = DEREVERB_WORKFLOW_PATH.read_text(encoding="utf-8")
    read_by_stage.add(_named_constant(workflow, r'^M\.MODEL_FILENAME = "([^"]+)"'))

    for name in read_by_stage:
        owner = _owner(name)
        assert owner is not None, f"the preflight reads {name}, which no identity declares"
        assert cat.expected_sha256(name), f"the preflight reads {name}, which L3 cannot pin"

    # Every identity a stage requirement can name is covered by the projection.
    for identity in ("normal.fast", "normal.quality", "normal.sixstem", "drumsep", "dereverb"):
        assert _view()[identity]["primary_asset"] in projection, f"{identity} is not covered"
    # The read-set never contains a file no identity owns.
    assert DOWNLOAD_CHECKS not in read_by_stage


# --- outcomes: verified, missing, invalid, unpinned, unowned -------------------------------------


def test_a_declared_asset_with_an_untrusted_pin_is_not_reported_verified(tmp_path, monkeypatch):
    monkeypatch.setitem(cat.MODEL_CATALOG, "testmodel", _fixture_model())
    path = tmp_path / UNTRUSTED_FIXTURE
    path.write_bytes(b"fixture bytes")
    assert cat.verify_model_asset(str(path), UNTRUSTED_FIXTURE) == "unpinned"


def test_a_file_no_identity_owns_is_reported_unowned_not_verified(tmp_path, monkeypatch):
    trusted = _fixture_model()
    trusted["assets"][0]["sha256"] = _trusted_pin()
    monkeypatch.setitem(cat.MODEL_CATALOG, "testmodel", trusted)

    unowned = tmp_path / DOWNLOAD_CHECKS
    original = b'{"unowned": true}\n'
    unowned.write_bytes(original)
    assert cat.verify_model_asset(str(unowned), DOWNLOAD_CHECKS) == "unowned"
    assert _owner(DOWNLOAD_CHECKS) is None, "download-verification metadata is not a declared asset"
    assert DOWNLOAD_CHECKS not in cat.model_files("testmodel")
    assert unowned.read_bytes() == original, "unowned files are never modified"

    # Presence is checked before ownership, so an absent file is `missing` either way; a present
    # unrelated file is `unowned`, never `ok`.
    assert cat.verify_model_asset(str(tmp_path / UNDECLARED_FIXTURE), UNDECLARED_FIXTURE) == "missing"
    assert cat.verify_model_asset(str(tmp_path / UNTRUSTED_FIXTURE), UNTRUSTED_FIXTURE) == "missing"
    other = tmp_path / UNDECLARED_FIXTURE
    other.write_bytes(b"unrelated bytes")
    assert cat.verify_model_asset(str(other), UNDECLARED_FIXTURE) == "unowned"


def test_an_untrusted_pin_and_an_unowned_file_are_different_conditions(tmp_path, monkeypatch):
    monkeypatch.setitem(cat.MODEL_CATALOG, "testmodel", _fixture_model())
    untrusted = tmp_path / UNTRUSTED_FIXTURE
    untrusted.write_bytes(b"fixture bytes")
    unowned = tmp_path / DOWNLOAD_CHECKS
    unowned.write_bytes(b"unrelated bytes")

    outcomes = {cat.verify_model_asset(str(untrusted), UNTRUSTED_FIXTURE),
                cat.verify_model_asset(str(unowned), DOWNLOAD_CHECKS)}
    assert outcomes == {"unpinned", "unowned"}, outcomes
    assert "ok" not in outcomes, "neither condition may be reported as verified"


def test_missing_and_invalid_keep_their_meaning_for_registry_only_assets(tmp_path):
    path = tmp_path / DESCRIPTOR
    path.write_bytes(b"too small to be the declared descriptor")
    assert cat.verify_model_asset(str(path), DESCRIPTOR) == "invalid"

    weight = next(a for a in SOURCE["normal.fast"]["assets"] if a["file"] != DESCRIPTOR)
    weight_path = tmp_path / weight["file"]
    weight_path.write_bytes(b"not the pinned checkpoint")
    assert cat.verify_model_asset(str(weight_path), weight["file"]) == "invalid"

    assert cat.verify_model_asset(str(tmp_path / "htdemucs_6s.yaml"), "htdemucs_6s.yaml") == "missing"
    assert cat.verify_model_asset(str(tmp_path / UNTRUSTED_FIXTURE), UNTRUSTED_FIXTURE) == "missing"


def test_l3_can_now_verify_a_registry_only_asset(tmp_path, monkeypatch):
    # The capability L3 did not have: a declared registry asset whose pin resolves through here.
    model = cat.core_models()["drumsep"]
    asset = model["assets"][0]
    fixture = b"ms5b-fixture-bytes"
    path = tmp_path / asset["file"]
    path.write_bytes(fixture)
    assert cat.expected_sha256(asset["file"]) == SOURCE["drumsep"]["assets"][0]["sha256"]
    assert cat.verify_model_asset(str(path), asset["file"]) == "invalid", "the pin resolves, so a mismatch is a mismatch"
    monkeypatch.setitem(asset, "sha256", hashlib.sha256(fixture).hexdigest())
    monkeypatch.setitem(asset, "size", len(fixture))
    assert cat.verify_model_asset(str(path), asset["file"]) == "ok"


def test_a_matching_pinned_asset_is_still_reported_verified(tmp_path):
    fixture = b"ms5b-fixture-bytes"
    path = tmp_path / FOXJOY_FILE
    path.write_bytes(fixture)
    asset = cat.MODEL_CATALOG["dereverb"]["assets"][0]
    orig_sha, orig_size = asset["sha256"], asset["size"]
    try:
        asset["sha256"] = hashlib.sha256(fixture).hexdigest()
        asset["size"] = len(fixture)
        assert cat.verify_model_asset(str(path), FOXJOY_FILE) == "ok"
    finally:
        asset["sha256"], asset["size"] = orig_sha, orig_size


def test_verification_stays_read_only_on_a_read_only_model_directory(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("directory permissions require an unprivileged POSIX user")
    models.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            (models / "write-probe").touch()
        assert cat.verify_model_asset(str(models / FOXJOY_FILE), FOXJOY_FILE) == "missing"
        # Presence is checked before ownership, so an absent file is `missing` whichever way its
        # ownership falls; `unowned` can only be reported for a file that is actually present, and
        # read-only verification cannot create one.
        assert cat.verify_model_asset(str(models / DOWNLOAD_CHECKS), DOWNLOAD_CHECKS) == "missing"
        assert set(models.iterdir()) == set(), "read-only verification must not create anything"
        assert models.stat().st_mode & 0o777 == 0o500, "verification must not change the directory mode"
    finally:
        models.chmod(0o700)


# --- completeness over every declared model ------------------------------------------------------


def test_completeness_covers_every_declared_model():
    report = cat.catalog_completeness()
    assert set(report) == set(SOURCE) | set(cat.MODEL_CATALOG)
    for logical_id, missing in report.items():
        assert missing == [], f"{logical_id} incomplete: {missing}"
    assert set(cat.MODEL_CATALOG) < set(report), "the catalog alone is not the whole registry"
    assert set(report) - set(cat.MODEL_CATALOG) == set(SOURCE), "registry-only models are not verified"


def test_completeness_and_verification_agree_on_an_untrusted_pin(tmp_path, monkeypatch):
    model = _fixture_model()
    monkeypatch.setitem(cat.MODEL_CATALOG, "testmodel", model)
    path = tmp_path / UNTRUSTED_FIXTURE
    path.write_bytes(b"fixture bytes")

    missing = cat.catalog_completeness()["testmodel"]
    assert missing == [f"{UNTRUSTED_FIXTURE}.sha256"], "completeness accepts a pin it cannot check"
    assert cat.verify_model_asset(str(path), UNTRUSTED_FIXTURE) == "unpinned", "L3 reports ok for the same pin"


def test_completeness_still_checks_the_catalog_owned_obligations(monkeypatch):
    model = _fixture_model()
    model["assets"][0]["sha256"] = _trusted_pin()
    model.pop("credit")
    model.pop("default_selected")
    monkeypatch.setitem(cat.MODEL_CATALOG, "testmodel", model)
    missing = cat.catalog_completeness()["testmodel"]
    assert set(missing) == {"credit", "default_selected"}, missing

    # The registry source carries no provenance or UI default, so completeness must not invent an
    # obligation those descriptors cannot meet: registry-only models are checked for pins, not here.
    for logical_id in SOURCE:
        assert "credit" not in cat.catalog_completeness()[logical_id]
        assert "default_selected" not in cat.catalog_completeness()[logical_id]


def test_a_broken_catalog_entry_is_still_flagged_over_the_merged_view(monkeypatch):
    broken = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cat.MODEL_CATALOG["dereverb"].items()}
    broken["assets"] = [dict(cat.MODEL_CATALOG["dereverb"]["assets"][0], urls=["https://example.invalid/other"])]
    broken.pop("credit")
    monkeypatch.setitem(cat.MODEL_CATALOG, "dereverb", broken)
    # The whole registry is reported, and the catalog-owned entry still reports its own gaps.
    report = cat.catalog_completeness()
    assert set(report) == set(SOURCE) | set(cat.MODEL_CATALOG)
    missing = report["dereverb"]
    assert "credit" in missing and any(m.endswith(".urls[0]") for m in missing), missing


# --- unchanged: selection, eligibility, unowned files, protected data ----------------------------


def test_model_selection_and_provisioner_eligibility_are_unchanged():
    # Selection and provisioning eligibility stay catalog-scoped, so the Setup card and the
    # provisioner see exactly the same models as before this change.
    assert cat.optional_model_ids() == tuple(
        logical_id for logical_id, model in cat.MODEL_CATALOG.items() if model.get("optional") is True
    )
    assert set(cat.required_model_ids()) == set(cat.MODEL_CATALOG)
    assert cat.model_disk_bytes("dereverb") == sum(a["size"] for a in cat.MODEL_CATALOG["dereverb"]["assets"])
    for alias, descriptor in sorted(DEMUCS_AUDIO_SEPARATOR_MODEL_IDS.items()):
        resolved = cat.resolve_model_identity(alias)
        assert resolved["resolved"] is False, f"{alias} is now resolved by the catalog"
        assert resolved["primary_asset"] == alias, "identity resolution must stay a catalog-only passthrough"
        owner = _owner(descriptor)
        if owner is not None:
            assert descriptor in cat.model_files(owner), f"{descriptor} ({alias}) is not the merged read-set"
        else:
            assert cat.model_files(alias) == [], f"{alias} unexpectedly has a declared read-set"


def test_unowned_files_stay_outside_readiness_and_removal(tmp_path, monkeypatch):
    cache = tmp_path / "models"
    cache.mkdir()
    unowned = cache / DOWNLOAD_CHECKS
    original = b'{"unowned": true}\n'
    unowned.write_bytes(original)
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")

    plan = setup.make_plan([], cache, "Linux", "x86_64")
    rows = setup.readiness(plan, {"main": {"cpu": True}})
    setup.retire_assets(cache, setup.removable(plan, setup.resolve([], "Linux", "x86_64"), set()))

    assert unowned.read_bytes() == original
    assert DOWNLOAD_CHECKS not in plan["assets"]
    assert DOWNLOAD_CHECKS not in setup.removable(plan, plan, set())
    assert all(DOWNLOAD_CHECKS not in cat.model_files(logical_id) for logical_id in _view())
    assert rows["normal_stems"]["cpu"] == "ready"
