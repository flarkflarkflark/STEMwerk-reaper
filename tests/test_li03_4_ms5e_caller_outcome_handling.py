"""LI-03.4 MS5E micro-slice E1: the callers of L3's outcome vocabulary must handle all five outcomes.

L3 (`stemwerk_model_catalog.verify_model_asset`, landed in MS5B) answers
ok / missing / invalid / unpinned / unowned. The vocabulary is read from that function's own returns here,
never restated as a literal. Two production callers answer the same question and neither handles it:

Red state on the untouched tip (a8ee28dd900584c1ea337f74566d7e4971fd55b9):

  - `_resolve_dereverb_model` is the only production caller of `verify_model_asset`. It maps `missing` to
    `dereverb_model_missing` and every other non-ok outcome to `dereverb_model_invalid`, so `unpinned` (a
    declared asset whose pin cannot be checked, which the provisioner refuses as `catalog_incomplete`) and
    `unowned` (a filename no declared identity owns) both arrive as a content mismatch. The caller cannot
    tell "the registry pin must be repaired" from "this file is not a registry member", which is exactly the
    distinction L3 was made to express.
  - `_direct_dks_asset_hash_ok` never tests whether a pin in its own table is checkable, so this caller
    reports as verified a declared member whose pin it cannot judge, and disagrees with L3 and with the
    provisioner on that same file.
  - Those are behavioural, not cosmetic: `_evict_direct_dks_asset_if_hash_mismatched` makes a removal
    decision for a member whose content cannot be judged, and `_direct_dks_assets_ready` lists a
    present-but-unpinnable file in the same list as a genuinely missing one, so the detail the worker
    returns cannot name the condition it found.

Green contract (one concern: the callers handle the vocabulary):

  - Each non-ok outcome reaches the De-Reverb caller as its own reason under the established
    `dereverb_model_` prefix, and `ok` still means verified and still proceeds to the MD5 binding step that
    binds the file to the pinned MDX parameters.
  - The DrumSep caller never passes a member its own table pins as verified when that pin cannot be checked:
    a table entry that is not a checkable pin is `unpinned`. On the members it is responsible for, it answers
    the same file the way L3 defines it.
  - A removal decision requires a checkable pin: a mismatch against one is still evicted; an unpinnable file
    is preserved byte-identical.
  - Readiness fails closed on every answer that is not a pass, and the detail names the condition while
    keeping the documented `processing_download_blocked:asset_ready_check_failed:` prefix and the existing
    mismatch detail.

Scope left open, not asserted here: a filename the DrumSep table does not carry is outside that caller's
scope and keeps its existing behaviour. Settling `unowned` for it through the merged registry was tested
first and rejected, because it changes accepted behaviour the fixture-bytes preflight tests in
`test_dependency_constraints.py` depend on by neutralising the pin table; it needs a decision, so it is
recorded at the gate rather than asserted. No existing test asserted the unpinnable-pin path, so that change
is free. The six fixture-bypass tests stay green because presence is answered before the pin, which is L3's
order: an absent fixture still reaches the step each test is about, and no verification is bypassed to satisfy
them.

Nothing here changes the vocabulary, the registry data, or any pin value, and the managed pair behaves
exactly as before -- both of its table pins are checkable. Pins are the modules' own tables with test-only
injection into the live catalog view; no network, no download, no repair, no write, no new identity.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import re
import socket
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROCESS = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
CATALOG_PATH = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_model_catalog.py"

READY_PREFIX = "asset_ready_check_failed"
BLOCK_PREFIX = "processing_download_blocked"
UNTRUSTED_PIN = "not-a-checkable-pin"
UNOWNED_NAME = "fixture_unowned_member.onnx"


class NetworkAttempt(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def network_attempts(monkeypatch):
    attempts = []

    def refuse(name):
        def _refuse(*args, **kwargs):
            attempts.append((name, repr(args)[:200]))
            raise NetworkAttempt(f"network attempt during verification: {name}")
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
    assert attempts == [], f"verification attempted network access: {attempts}"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cat = _load(CATALOG_PATH, "stemwerk_model_catalog_ms5e")
work = _load(PROCESS, "audio_separator_process_ms5e")


def _vocabulary() -> set[str]:
    """The outcomes as L3 itself defines them: the strings `verify_model_asset` can return."""
    return {m.group(1) for m in re.finditer(r'return "([a-z_]+)"', inspect.getsource(cat.verify_model_asset))}


def _word(answer: str) -> str:
    """The outcome word, as both callers report it: the answer before any detail."""
    return str(answer).split(":", 1)[0]


def _fixture_descriptor(pin: str, filename: str, *, owned: bool = True) -> dict:
    """A test-only descriptor injected into the live catalog view, never into the registry data."""
    return {
        "logical_id": "fixturemodel",
        "display_name": "MS5E fixture",
        "optional": True,
        "default_selected": False,
        "verification": ["size", "sha256"],
        "credit": "test",
        "primary_asset": filename,
        "assets": [{"file": filename, "url": "", "size": 13, "sha256": pin}] if owned else [],
    }


def _reason(cache: Path, monkeypatch, *, pin: str, filename: str, owned: bool,
           payload: bytes | None) -> str:
    """Drive the real De-Reverb caller with one condition and return the reason it reports."""
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    # The fixture takes the place of the live descriptor for the logical id the caller already resolves,
    # so the caller's own lookup is exercised unchanged.
    monkeypatch.setitem(cat.MODEL_CATALOG, work.DEREVERB_MODEL_LOGICAL_ID,
                        _fixture_descriptor(pin, filename, owned=owned))
    # Test-only stand-ins for the steps after the integrity check, so the reason the caller reports is the
    # answer to the integrity question and nothing else.
    monkeypatch.setattr(cat, "local_mdx_spec", lambda name: {})
    monkeypatch.setattr(cat, "verify_local_mdx_model", lambda path, logical_id: "hash_mismatch")
    if payload is not None:
        cache.mkdir(parents=True, exist_ok=True)
        (cache / filename).write_bytes(payload)
    try:
        work._resolve_dereverb_model(str(cache))
    except RuntimeError as exc:
        return str(exc).split(":", 1)[0]
    raise AssertionError("the caller reported no reason")


def _observed_prefix(tmp_path, monkeypatch) -> str:
    """The established reason shape, taken from the condition the caller already reports correctly."""
    reason = _reason(tmp_path / "prefix", monkeypatch,
                     pin=hashlib.sha256(b"fixture bytes").hexdigest(),
                     filename="fixture_prefix.ckpt", owned=True, payload=None)
    assert reason.endswith("missing"), reason
    return reason[: -len("missing")]


def _dks_caller(monkeypatch, pins: dict[str, str]):
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)
    monkeypatch.setattr(work, "DIRECT_DKS_MODEL_EXPECTED_SHA256", dict(pins))
    return work


# --- the De-Reverb caller ------------------------------------------------------------------------


def test_the_de_reverb_caller_reports_an_unpinnable_pin_as_its_own_reason(tmp_path, monkeypatch):
    cache = tmp_path / "models"
    original = b"fixture bytes"
    reason = _reason(cache, monkeypatch, pin=UNTRUSTED_PIN, filename="fixture_untrusted.ckpt",
                     owned=True, payload=original)
    prefix = _observed_prefix(tmp_path, monkeypatch)
    assert reason == f"{prefix}unpinned", reason
    assert reason != f"{prefix}invalid", "a pin that cannot be checked is not a content mismatch"
    assert "hash_mismatch" not in reason, "the binding step is not reached for a member that cannot be pinned"
    assert (cache / "fixture_untrusted.ckpt").read_bytes() == original, "nothing is repaired"


def test_the_de_reverb_caller_reports_a_file_no_identity_owns_as_its_own_reason(tmp_path, monkeypatch):
    cache = tmp_path / "models"
    original = b"unrelated bytes"
    reason = _reason(cache, monkeypatch, pin=hashlib.sha256(original).hexdigest(), filename=UNOWNED_NAME,
                     owned=False, payload=original)
    prefix = _observed_prefix(tmp_path, monkeypatch)
    assert reason == f"{prefix}unowned", reason
    assert reason != f"{prefix}invalid", "an unrelated file is not a pin mismatch"
    assert "hash_mismatch" not in reason, "the binding step is not reached for a non-member"
    assert (cache / UNOWNED_NAME).read_bytes() == original, "unowned files are never modified"


def test_the_de_reverb_caller_covers_every_outcome_of_the_vocabulary_with_one_reason_each(tmp_path, monkeypatch):
    vocabulary = _vocabulary()
    assert "ok" in vocabulary and len(vocabulary) >= 5, vocabulary
    prefix = _observed_prefix(tmp_path, monkeypatch)
    fixture = "fixture_covered.ckpt"
    trusted = hashlib.sha256(b"fixture bytes").hexdigest()
    reasons = {}
    for outcome, payload, pin, owned in (
        ("missing", None, trusted, True),
        ("invalid", b"different bytes", trusted, True),
        ("unpinned", b"fixture bytes", UNTRUSTED_PIN, True),
        ("unowned", b"fixture bytes", trusted, False),
    ):
        reasons[outcome] = _reason(tmp_path / outcome, monkeypatch, pin=pin, filename=fixture,
                                   owned=owned, payload=payload)
        assert reasons[outcome] == f"{prefix}{outcome}", (outcome, reasons[outcome])
    assert len(set(reasons.values())) == len(reasons), "each condition needs its own reason"
    # `ok` is still reserved for a member that was pinned and matched: the caller passes it on to the
    # binding step instead of reporting a reason of its own.
    ok_reason = _reason(tmp_path / "ok", monkeypatch, pin=trusted, filename=fixture,
                        owned=True, payload=b"fixture bytes")
    assert ok_reason == f"{prefix}hash_mismatch", ok_reason


# --- the DrumSep caller ----------------------------------------------------------------------------


def test_the_direct_dks_caller_does_not_pass_a_member_it_cannot_pin(tmp_path, monkeypatch):
    name = work.DIRECT_DKS_MODEL_FILENAME
    table = dict(work.DIRECT_DKS_MODEL_EXPECTED_SHA256)
    table[name] = UNTRUSTED_PIN
    caller = _dks_caller(monkeypatch, table)
    original = b"fixture bytes"
    target = tmp_path / name
    target.write_bytes(original)

    ok, answer = caller._direct_dks_asset_hash_ok(target, name)
    assert ok is False, "a pin this caller cannot check must never be reported verified"
    assert _word(answer) == "unpinned", answer
    assert target.read_bytes() == original, "an unpinnable member is preserved, not repaired"


def test_the_direct_dks_caller_and_l3_answer_a_declared_asset_the_same_way(tmp_path, monkeypatch):
    pair = work.DIRECT_DKS_MODEL_FILENAME
    # The caller's table is a copy of the registry pin for the managed pair; the copy must not drift.
    assert work.DIRECT_DKS_MODEL_EXPECTED_SHA256[pair] == cat.expected_sha256(pair), "two sources of one pin"

    # One name, one pin value, seen through both callers on a declared asset: the disagreement can only be
    # about the rule, not the data. A filename this table does not carry is left out, because that is the
    # case the caller's documented scope does not answer and whose behaviour cannot move here.
    name = "fixture_untrusted.ckpt"
    caller = _dks_caller(monkeypatch, {name: UNTRUSTED_PIN})
    monkeypatch.setitem(cat.MODEL_CATALOG, "fixturemodel", _fixture_descriptor(UNTRUSTED_PIN, name))
    target = tmp_path / name
    target.write_bytes(b"fixture bytes")
    assert (_word(caller._direct_dks_asset_hash_ok(target, name)[1]), cat.verify_model_asset(str(target), name)) \
        == ("unpinned", "unpinned")

    pin = hashlib.sha256(b"fixture bytes").hexdigest()
    monkeypatch.setattr(work, "DIRECT_DKS_MODEL_EXPECTED_SHA256", {name: pin})
    monkeypatch.setitem(cat.MODEL_CATALOG, "fixturemodel", _fixture_descriptor(pin, name))
    assert (_word(caller._direct_dks_asset_hash_ok(target, name)[1]), cat.verify_model_asset(str(target), name)) \
        == ("ok", "ok")

    target.write_bytes(b"different bytes")
    answer = caller._direct_dks_asset_hash_ok(target, name)[1]
    assert _word(answer) == "invalid" and work.DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON in answer, answer
    assert cat.verify_model_asset(str(target), name) == "invalid"

    target.unlink()
    assert (_word(caller._direct_dks_asset_hash_ok(target, name)[1]), cat.verify_model_asset(str(target), name)) \
        == ("missing", "missing")


def test_the_removal_decision_requires_a_checkable_pin_and_the_mismatch_eviction_still_happens(tmp_path, monkeypatch):
    name = work.DIRECT_DKS_MODEL_FILENAME
    caller = _dks_caller(monkeypatch, dict(work.DIRECT_DKS_MODEL_EXPECTED_SHA256))

    # Preserved behaviour: a mismatch against a checkable pin is deleted, never silently reused.
    pin = hashlib.sha256(b"the-real-expected-bytes").hexdigest()
    table = dict(work.DIRECT_DKS_MODEL_EXPECTED_SHA256)
    table[name] = pin
    monkeypatch.setattr(work, "DIRECT_DKS_MODEL_EXPECTED_SHA256", table)
    stale = tmp_path / "mismatch" / name
    stale.parent.mkdir()
    stale.write_bytes(b"stale-corrupted-cache-contents")
    assert caller._evict_direct_dks_asset_if_hash_mismatched(stale, name) is False
    assert not stale.exists(), "mismatched cached content is still evicted"

    # A member without a checkable pin cannot be judged, so it is never removed.
    table[name] = UNTRUSTED_PIN
    monkeypatch.setattr(work, "DIRECT_DKS_MODEL_EXPECTED_SHA256", table)
    unpinnable = tmp_path / "unpinned" / name
    unpinnable.parent.mkdir()
    unpinnable.write_bytes(b"unpinnable content")
    assert caller._evict_direct_dks_asset_if_hash_mismatched(unpinnable, name) is False
    assert unpinnable.read_bytes() == b"unpinnable content", "no removal decision without a checkable pin"


def test_the_readiness_check_fails_closed_on_an_unpinnable_member_and_keeps_the_file(tmp_path, monkeypatch):
    name = work.DIRECT_DKS_MODEL_FILENAME
    table = dict(work.DIRECT_DKS_MODEL_EXPECTED_SHA256)
    table[name] = UNTRUSTED_PIN
    declared_absent = "fixture_declared_absent.onnx"
    table[declared_absent] = hashlib.sha256(b"unpinnable content").hexdigest()
    caller = _dks_caller(monkeypatch, table)
    models = tmp_path / "models"
    models.mkdir()
    present = models / name
    present.write_bytes(b"unpinnable content")

    ready, unready = caller._direct_dks_assets_ready(models, {name: "https://example.invalid",
                                                              declared_absent: "https://example.invalid"})
    assert ready is False, "a member this caller cannot pin is not ready"
    assert len(unready) == 2, unready
    conditions = {}
    for entry in unready:
        target, condition = entry.split(":", 1) if ":" in entry else (entry, "")
        target = Path(target)
        conditions[target.name] = condition
        if condition == "unpinned":
            assert target.exists() and target.read_bytes() == b"unpinnable content", \
                "nothing is removed by a decision that cannot be made"
        elif condition == "missing":
            assert not target.exists(), "the check does not create the file it reports absent"
    assert conditions == {name: "unpinned", declared_absent: "missing"}, conditions


def test_the_ready_detail_names_the_condition_and_keeps_the_documented_prefix(tmp_path, monkeypatch):
    name = work.DIRECT_DKS_MODEL_FILENAME
    table = dict(work.DIRECT_DKS_MODEL_EXPECTED_SHA256)
    table[name] = UNTRUSTED_PIN
    caller = _dks_caller(monkeypatch, table)
    models = tmp_path / "models"
    models.mkdir()
    # The read-set member the loaders read is present as the caller's own pin table carries it.
    monkeypatch.setattr(work, "_find_repo_download_checks_path", lambda: None)
    data = {section: {} for section in work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
    data["other_network_list_new"] = {
        work.DIRECT_DKS_MODEL_ENTRY_NAME: {
            name: "https://example.invalid",
            work.DIRECT_DKS_MODEL_YAML: "https://example.invalid",
        }
    }
    (models / "download_checks.json").write_text(json.dumps(data), encoding="utf-8")
    (models / name).write_bytes(b"unpinnable content")

    ok, _, _, detail = caller._direct_dks_preflight_check(work.DIRECT_DKS_MODEL_ALIAS, models,
                                                           allow_downloads=False)
    assert ok is False
    detail = str(detail)
    assert detail.startswith(f"{BLOCK_PREFIX}:{READY_PREFIX}:"), detail
    assert "unpinned" in detail, "the detail must name the condition found, not report a present file as missing"

    # A genuinely absent member keeps its own word.
    absent = tmp_path / "absent"
    absent.mkdir()
    (absent / "download_checks.json").write_text(json.dumps(data), encoding="utf-8")
    ok2, _, _, detail2 = caller._direct_dks_preflight_check(work.DIRECT_DKS_MODEL_ALIAS, absent,
                                                             allow_downloads=False)
    assert ok2 is False and "missing" in str(detail2), detail2
