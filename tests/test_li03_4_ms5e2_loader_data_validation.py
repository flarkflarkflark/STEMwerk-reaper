"""LI-03.4 MS5E micro-slice E2: loader-read data is bound by schema at the point of consumption, and
package data through the installed distribution's own declaration.

Basis: the accepted P1-D / L3 / L6 contract rows and OD-7, as recorded in
`evidence/LI-03.4/ms5a-readset-inventory.md` §3 items 2/4/5 and §4. OD-7's recommended half -- pin the
data files as assets -- cannot be satisfied for content that changes between runs, so what a loader may do
is bounded by schema, never by a whole-file hash. Every value asserted below is the source's own: read from
the modules, from the installed distribution, or decoded from its manifest, never restated as a literal.

Red state on the accepted tip (e1d2dd5d162378a8d2a32eb020c36201e80efe29):

  - The shape gate checks that seven named sections are dicts, and the field the loader indexes is not one
    of them, so a catalog can be reported complete while the field actually consumed cannot express a
    name -> value pair: any value that is not already a string is stringified into a nonsense URL and the
    lookup answers `ok`.
  - The DrumSep helper has no schema rule on the field it consumes at all, so it trusts a malformed file and
    reports a resolution built from a value it cannot express.
  - `verify_model_asset` answers `unowned` for every data file the installed distribution declares and pins,
    including the one data file a package route reads and the two source files the version gate pins, so the
    contract's L3 clause has no executable check for package-owned data even though the distribution itself
    declares those files.

Green contract (one concern: how loader-read data is validated):

  - A consumed entry is used only when it can express the pair: a mapping of names to strings. A present
    entry that cannot is named as a condition instead of being stringified, at each point of consumption.
    Emptiness is not content and keeps its own answer, so the seven-section gate, its names, the
    empty-entry answer and the fallbacks are unchanged.
  - The installed distribution's RECORD declaration is the only identity a package data file has, so it is
    consulted only when no declared identity owns the filename -- the registry stays the authority. It is
    read on first use, never at import, read-only, and answers nothing when the distribution or its manifest
    cannot be read. A digest row is urlsafe-base64, so it is decoded rather than compared as text. A manifest
    row proves the installed tree matches what that distribution declared -- its self-declaration, not an
    independent proof of an upstream source -- so `unowned` stays the answer for content no distribution
    declares.
  - The two hash bases are stated, not merged: the manifest hashes the bytes as installed, the source guard
    hashes CRLF-normalised bytes, and the two can differ on a Windows checkout.

Scope left open, not asserted here: the version gate returns the original separator for any version other
than the one its pins name without naming the condition, and no accepted test covers that return; whether it
should refuse is an E3 decision. So are `unowned` for the DrumSep caller through the merged registry, L6
integration, the support-bundle disclosure, and the four MS5C obligations. `hdemucs_mmi` stays unsupported:
nothing here registers or substitutes it. Nothing writes into the package, which is mounted read-only in the
namespaced run.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.metadata as metadata
import importlib.util
import json
import re
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROCESS = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
HELPER = INTERNAL / "stemwerk_drumsep_process.py"
CATALOG = INTERNAL / "stemwerk_model_catalog.py"
CORE_SRC = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
CORE_SEPARATOR = CORE_SRC / "stemwerk_core" / "separator.py"

# The condition E2 names: a present entry that cannot hold a name -> value pair. It lives under the existing
# `catalog_` prefix so the caller's classification rule needs no new branch.
UNUSABLE = "catalog_entry_unusable"
UNEXPRESSIBLE = {"nested": "not a name -> value pair"}

# The distribution the read-set is bound to, taken from the version gate's own test rather than restated.
SEPARATOR_SOURCE = CORE_SEPARATOR.read_text(encoding="utf-8")
GATE_SOURCE = SEPARATOR_SOURCE[SEPARATOR_SOURCE.index("def _demucs_progress_separator("):]
DIST_NAME, GATE_VERSION = re.search(r'_pkg_version\("([^"]+)"\) != "([^"]+)"', GATE_SOURCE).groups()


def _field(source: str, function_name: str) -> str:
    """The section a function actually indexes, read from its own source."""
    body = source[source.index(f"def {function_name}("):]
    return re.search(r'(?:"|\')([^"\']+)(?:"|\')', body[body.index(".get(") + 4:]).group(1)


LOADER_FIELD = _field(PROCESS.read_text(encoding="utf-8"), "_resolve_direct_dks_model_catalog_entry")
HELPER_FIELD = _field(HELPER.read_text(encoding="utf-8"), "_resolve_model_yaml_path")


class NetworkAttempt(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def network_attempts(monkeypatch):
    attempts = []

    def refuse(name):
        def _refuse(*args, **kwargs):
            attempts.append((name, repr(args)[:200]))
            raise NetworkAttempt(f"network attempt during validation: {name}")
        return _refuse

    monkeypatch.setattr(socket, "getaddrinfo", refuse("socket.getaddrinfo"))
    monkeypatch.setattr(socket, "create_connection", refuse("socket.create_connection"))
    monkeypatch.setattr(socket.socket, "connect", refuse("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", refuse("socket.socket.connect_ex"))
    monkeypatch.setattr(urllib.request, "urlopen", refuse("urllib.request.urlopen"))
    try:
        import requests

        # requests.get() reaches Session.send, not Session.request, so both are guarded.
        monkeypatch.setattr(requests.Session, "request", refuse("requests.Session.request"))
        monkeypatch.setattr(requests.Session, "send", refuse("requests.Session.send"))
    except ImportError:
        pass
    yield attempts
    assert attempts == [], f"validation attempted network access: {attempts}"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


work = _load(PROCESS, "ms5e2_work")
helper = _load(HELPER, "ms5e2_helper")
cat = _load(CATALOG, "ms5e2_cat")


def _route():
    route = getattr(cat, "manifest_row", None)
    assert route is not None, "L3 must have a route to the installed distribution's own declaration"
    return route


def _distribution():
    try:
        return metadata.distribution(DIST_NAME)
    except metadata.PackageNotFoundError:
        pytest.skip(f"{DIST_NAME} is not installed, so its declaration cannot be read")


def _declared(name: str) -> str:
    """A name the installed distribution declares, taken from its own manifest rather than restated."""
    route = _route()
    row = route(name)
    assert row is not None, f"{name} is not the distribution's own declaration"
    return row[0]


def _catalog(section: str, entry: dict) -> dict:
    data = {name: {} for name in work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
    data[section] = {work.DIRECT_DKS_MODEL_ENTRY_NAME: entry}
    return data


# --- the shape rule applies to the field actually consumed -----------------------------------------

def test_the_shape_rule_binds_the_field_the_loader_consumes(tmp_path):
    gate = work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS
    assert LOADER_FIELD not in gate, "the gate names seven sections; the field the loader indexes is not one"

    data = _catalog(LOADER_FIELD, {"name": UNEXPRESSIBLE})
    assert work._catalog_has_required_audio_separator_sections(data), "the gate is shape-only and stays so"
    checks = tmp_path / "download_checks.json"
    checks.write_text(json.dumps(data), encoding="utf-8")
    _, assets, source, _, status = work._resolve_direct_dks_model_catalog_entry(
        work.DIRECT_DKS_MODEL_FILENAME, tmp_path)
    assert status == UNUSABLE, f"the lookup answered {status} for an entry that cannot express a pair"
    assert assets == {}, f"a value that is not a string was passed on as a URL: {assets}"
    assert source == checks, "the condition names the file it was read from"

    # A well-shaped entry is still content, and an entry with nothing consumable is still its own condition.
    good = _catalog(LOADER_FIELD, {work.DIRECT_DKS_MODEL_FILENAME: "https://example.invalid/model"})
    checks.write_text(json.dumps(good), encoding="utf-8")
    _, good_assets, _, _, good_status = work._resolve_direct_dks_model_catalog_entry(
        work.DIRECT_DKS_MODEL_FILENAME, tmp_path)
    assert good_status == "ok" and good_assets == {work.DIRECT_DKS_MODEL_FILENAME: "https://example.invalid/model"}

    checks.write_text(json.dumps(_catalog(LOADER_FIELD, {})), encoding="utf-8")
    _, _, _, _, empty_status = work._resolve_direct_dks_model_catalog_entry(
        work.DIRECT_DKS_MODEL_FILENAME, tmp_path)
    assert empty_status == "catalog_entry_empty", f"emptiness is not content, and is not this condition: {empty_status}"

    for bad_blank in (
        {work.DIRECT_DKS_MODEL_FILENAME: ""},
        {work.DIRECT_DKS_MODEL_FILENAME: "   "},
        {"": "https://example.invalid/model"},
    ):
        checks.write_text(json.dumps(_catalog(LOADER_FIELD, bad_blank)), encoding="utf-8")
        _, bad_assets, _, _, bad_status = work._resolve_direct_dks_model_catalog_entry(
            work.DIRECT_DKS_MODEL_FILENAME, tmp_path)
        assert bad_status == UNUSABLE, f"blank key/value must be unusable, got {bad_status}"
        assert bad_assets == {}

    # The gate is shape-only over its seven named sections; the field the loader consumes is not one of
    # them, which is why the rule has to live at the consumption point.
    broken = _catalog(LOADER_FIELD, {})
    broken[gate[0]] = "not a dict"
    assert not work._catalog_has_required_audio_separator_sections(broken), "the gate stays shape-only"


def test_the_helper_reports_the_condition_for_the_entry_it_consumes(tmp_path):
    checks = tmp_path / "download_checks.json"
    checks.write_text(json.dumps({HELPER_FIELD: {"Entry": {helper.DRUMSEP_MODEL_FILENAME: UNEXPRESSIBLE}}}),
                      encoding="utf-8")
    path, resolution = helper._resolve_model_yaml_path(tmp_path, helper.DRUMSEP_MODEL_FILENAME)
    assert resolution == UNUSABLE, f"the helper resolved an entry it cannot express as {resolution}"
    assert path is None, f"a value that is not a name was turned into a path: {path}"

    # The resolutions it already had are unchanged.
    checks.write_text(json.dumps({HELPER_FIELD: {"Entry": {helper.DRUMSEP_MODEL_FILENAME: "model.yaml"}}}),
                      encoding="utf-8")
    assert helper._resolve_model_yaml_path(tmp_path, helper.DRUMSEP_MODEL_FILENAME) == (
        tmp_path / "model.yaml", "download_checks")
    checks.write_text(json.dumps({HELPER_FIELD: {"Entry": {}}}), encoding="utf-8")
    (tmp_path / "only.yaml").write_text("audio:\n", encoding="utf-8")
    assert helper._resolve_model_yaml_path(tmp_path, "requested.model")[1] == "single_yaml_fallback"
    other = tmp_path / "other"
    other.mkdir()
    checks.write_text(json.dumps({HELPER_FIELD: {"Entry": {}}}), encoding="utf-8")
    # Two yamls present, so the single-candidate fallback cannot answer and the name it can match does.
    (other / "requested.yaml").write_text("audio:\n", encoding="utf-8")
    (other / "another.yaml").write_text("audio:\n", encoding="utf-8")
    assert helper._resolve_model_yaml_path(other, "requested.model")[1] == "named_fallback"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert helper._resolve_model_yaml_path(empty, "requested.model")[1] == "missing"
    (empty / "download_checks.json").write_text(json.dumps({HELPER_FIELD: {"Entry": {}}}), encoding="utf-8")
    assert helper._resolve_model_yaml_path(empty, "requested.model")[1] == "missing"
    (empty / "download_checks.json").write_text(json.dumps({HELPER_FIELD: {"Entry": {"": ""}}}), encoding="utf-8")
    assert helper._resolve_model_yaml_path(empty, "requested.model") == (None, UNUSABLE)


def test_the_two_consumers_apply_the_same_rule_to_the_same_entry(tmp_path):
    entry = {"name": UNEXPRESSIBLE}
    checks = tmp_path / "download_checks.json"
    both = _catalog(LOADER_FIELD, entry)
    both[HELPER_FIELD] = {"Entry": {helper.DRUMSEP_MODEL_FILENAME: UNEXPRESSIBLE}}
    checks.write_text(json.dumps(both), encoding="utf-8")

    _, _, _, _, loader_status = work._resolve_direct_dks_model_catalog_entry(
        work.DIRECT_DKS_MODEL_FILENAME, tmp_path)
    _, helper_resolution = helper._resolve_model_yaml_path(tmp_path, helper.DRUMSEP_MODEL_FILENAME)
    assert loader_status == helper_resolution, (
        f"the same entry is answered two different ways: {loader_status} / {helper_resolution}")
    assert loader_status == UNUSABLE, f"neither consumer named the condition it found: {loader_status}"

    # Neither module can import the other, so the rule is stated at each point of consumption; the words
    # they produce must still agree for the same entry -- the pattern E1 used for a mirrored pin rule.
    assert "import stemwerk_model_catalog" not in HELPER.read_text(encoding="utf-8"), (
        "the helper stays standalone, so the rule cannot be imported by it")
    assert "import stemwerk_drumsep_process" not in PROCESS.read_text(encoding="utf-8"), (
        "the worker does not import the helper either, so the rule has no single importable home")


def test_the_condition_reaches_the_caller_through_the_existing_mapping(tmp_path):
    checks = tmp_path / "download_checks.json"
    checks.write_text(json.dumps(_catalog(LOADER_FIELD, {"name": UNEXPRESSIBLE})), encoding="utf-8")
    _, _, _, _, status = work._resolve_direct_dks_model_catalog_entry(work.DIRECT_DKS_MODEL_FILENAME, tmp_path)
    assert status == UNUSABLE, f"the condition must be the word the caller receives, not {status}"
    assert status.startswith("catalog_"), "the word lives under the prefix the caller already classifies"
    reason = work._classify_direct_dks_preflight_reason(status)
    assert reason == work._classify_direct_dks_preflight_reason("catalog_entry_empty"), (
        "the mapping is unchanged, so no existing reason moves")
    assert reason == "drumsep_model_missing"
    assert work._classify_direct_dks_preflight_reason("unsupported_requested_model") == "drumsep_model_missing"
    assert "asset_integrity_mismatch" in work.DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON


# --- package data is verified through the installed distribution's own declaration -----------------

def test_the_manifest_route_is_the_installed_distributions_own_declaration(monkeypatch):
    route = _route()
    assert getattr(cat, "MANIFEST_DISTRIBUTION", None) == DIST_NAME, (
        "the route must read the distribution the version gate names")

    declared = "audio_separator/models.json"
    row = route(declared)
    assert row is not None, "the installed distribution declares and pins this data file"
    path, size, digest = row
    dist = _distribution()
    assert dist.version == GATE_VERSION, "the pins name the installed distribution's version"
    installed = Path(str(dist.locate_file(path)))
    assert size == installed.stat().st_size, "the declared size must match the file as installed"
    assert digest == hashlib.sha256(installed.read_bytes()).hexdigest(), "the declared digest must match"

    # The RECORD form is urlsafe-base64, so a digest is decoded rather than compared as text.
    package_dir = Path(str(dist.locate_file("audio_separator")))
    before = sorted(p.name for p in package_dir.iterdir())
    record = next(f for f in dist.files if f.name == "RECORD")
    field = [line.split(",")[1] for line in record.read_text(encoding="utf-8").splitlines()
            if line.split(",")[0] == path][0]
    assert field != digest and not re.fullmatch(r"[0-9a-f]{64}", field), (
        f"the manifest form is not a hash as written: {field}")
    value = field.split("=", 1)[1] if field.startswith("sha256=") else field
    assert base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).hex() == digest, (
        "the route decodes the declared digest instead of comparing it as text")

    # Read on first use, never at import, and cached after that.
    reads = []
    real = metadata.distribution

    def counting(name):
        reads.append(name)
        return real(name)

    monkeypatch.setattr(metadata, "distribution", counting)
    fresh = _load(CATALOG, "ms5e2_cat_fresh")
    assert reads == [], "the route must not read the manifest at import"
    fresh.manifest_row(declared)
    assert reads == [DIST_NAME], f"the manifest is read on first use: {reads}"
    fresh.manifest_row(declared)
    assert reads == [DIST_NAME], f"the parsed rows are cached, not re-read per call: {reads}"

    # It fails closed: an unreadable declaration answers nothing rather than answering verified.
    def missing(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", missing)
    closed = _load(CATALOG, "ms5e2_cat_closed")
    assert closed.manifest_row(declared) is None, "an unreadable manifest answers nothing"
    assert sorted(p.name for p in package_dir.iterdir()) == before, (
        "the route writes nothing into the package, which is read-only in the namespaced run")


def test_l3_answers_for_declared_package_data_and_keeps_undeclared_data_unowned(tmp_path, monkeypatch):
    route = _route()
    declared = _declared("audio_separator/models.json")
    installed = Path(str(_distribution().locate_file(declared)))
    assert cat.verify_model_asset(str(installed), declared) == "ok", (
        "a file the distribution declares is not outside L3's scope")

    # The package route the loader has is a bare name, so the row is also matched by its final component.
    assert cat.verify_model_asset(str(installed), "models.json") == "ok"

    # Content that does not match the declaration is a mismatch, not an unowned file.
    copy = tmp_path / "models.json"
    copy.write_text(installed.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert cat.verify_model_asset(str(copy), declared) == "invalid"
    wrong_size = tmp_path / "models.size.json"
    wrong_size.write_bytes(installed.read_bytes() + b" ")
    assert cat.verify_model_asset(str(wrong_size), declared) == "invalid", "a declared size is checked too"

    # What no distribution declares keeps `unowned`: the mutable file two loaders read, the runtime-fetched
    # data, and the declared-but-never-read file. None of them is a package file.
    for name in ("download_checks.json", "vr_model_data.json", "mdx_model_data.json", "models-scores.json"):
        assert route(name) is None, f"{name} is not the distribution's own declaration"
        fixture = tmp_path / name
        fixture.write_text("{}", encoding="utf-8")
        assert cat.verify_model_asset(str(fixture), name) == "unowned", f"{name} is not bound by a manifest row"

    # The registry stays the authority for a declared asset: the manifest answers only when nothing owns it.
    fixture = {
        "logical_id": "fixturemodel",
        "primary_asset": "models.json",
        "assets": [{"file": declared, "url": "", "size": 7, "sha256": "not-checkable"}],
    }
    monkeypatch.setitem(cat.MODEL_CATALOG, "fixturemodel", fixture)
    assert cat.verify_model_asset(str(installed), declared) == "unpinned", (
        "a declared asset with an uncheckable pin is still unpinned, not judged from the declaration")
    fixture["assets"][0]["sha256"] = hashlib.sha256(installed.read_bytes()).hexdigest()
    assert cat.verify_model_asset(str(installed), declared) == "invalid", (
        "a declared pin wins over the declaration it disagrees with")


def test_the_source_pins_are_the_rows_they_name_and_the_two_hash_bases_differ(tmp_path):
    route = _route()
    if str(CORE_SRC) not in sys.path:
        sys.path.insert(0, str(CORE_SRC))
    import stemwerk_core.separator as core

    rows = {}
    for pin in (core._DEMUCS_APPLY_SHA256, core._DEMUCS_ARCH_SHA256):
        matches = [name for name in (_declared("audio_separator/separator/uvr_lib_v5/demucs/apply.py"),
                                     _declared("audio_separator/separator/architectures/demucs_separator.py"))
                   if route(name) and route(name)[2] == pin]
        assert len(matches) == 1, f"pin {pin} corresponds to {len(matches)} declared rows, not exactly one"
        rows[pin] = matches[0]
        answer = cat.verify_model_asset(str(_distribution().locate_file(matches[0])), matches[0])
        assert answer == "ok", f"the file the guard pins is answered by L3 as {answer}"

    # The bases differ, so they are stated rather than merged: the manifest hashes the bytes as installed,
    # the guard hashes CRLF-normalised bytes. They agree for a file stored with LF and can diverge on a
    # Windows checkout.
    fixture = tmp_path / "crlf.py"
    fixture.write_bytes(b"line\r\nsecond\r\n")
    raw = hashlib.sha256(fixture.read_bytes()).hexdigest()
    normalised = hashlib.sha256(fixture.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert raw != normalised, "the two bases are different conditions, not the same one"
    guard = type("f", (), {"__code__": type("c", (), {"co_filename": str(fixture)})()})
    assert core._demucs_source_matches(guard, normalised), "the guard hashes the normalised bytes"
    assert not core._demucs_source_matches(guard, raw), "the guard does not hash the bytes as installed"
    for pin, name in rows.items():
        installed = Path(str(_distribution().locate_file(name)))
        assert hashlib.sha256(installed.read_bytes()).hexdigest() == pin, (
            f"the installed tree does not match the declaration for {name}")
        assert b"\r\n" not in installed.read_bytes(), "on this host the two bases agree for the pinned files"
