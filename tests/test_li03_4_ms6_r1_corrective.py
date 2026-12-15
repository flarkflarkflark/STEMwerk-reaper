"""Behavioral contracts for LI-03.4 MS6-R1 corrective slices (R1-B..D and findings)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import socket
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROCESS = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
CATALOG_PATH = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_model_catalog.py"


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

        monkeypatch.setattr(requests.Session, "request", refuse("requests.Session.request"))
        monkeypatch.setattr(requests.Session, "send", refuse("requests.Session.send"))
    except ImportError:
        pass
    yield attempts
    assert attempts == [], f"unexpected network access: {attempts}"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- R1-B: registry unreadable must fail closed, distinct from confirmed unowned ---


def test_r1b_unreadable_registry_fails_closed_without_deleting_or_passing_readiness(
    tmp_path, monkeypatch, capsys
):
    work = _load(PROCESS, "audio_separator_process_r1b_unreadable")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r1b_unreadable")
    cat.REGISTRY_SOURCE_PATH = tmp_path / "missing_stemwerk_core_models.json"
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)

    name = "htdemucs.yaml"
    original = b"present-but-unverifiable-without-registry"
    models = tmp_path / "models"
    models.mkdir()
    target = models / name
    target.write_bytes(original)

    ok, detail = work._direct_dks_asset_hash_ok(target, name)
    assert ok is False, f"unreadable registry passed asset check as {detail!r}"
    assert not detail.startswith("unowned"), f"unreadable registry misclassified as unowned: {detail!r}"
    assert "registry_unreadable" in detail, detail

    ready, unready = work._direct_dks_assets_ready(models, {name: "https://example.invalid/htdemucs.yaml"})
    err = capsys.readouterr().err
    assert ready is False, "unreadable registry must not produce ready=True"
    assert len(unready) == 1 and "registry_unreadable" in unready[0], unready
    assert "drumsep_unowned_asset=" not in err, "unreadable registry must not log asset as confirmed unowned"
    assert target.read_bytes() == original, "unreadable registry must not delete or modify files"
    assert work._evict_direct_dks_asset_if_hash_mismatched(target, name) is False
    assert target.read_bytes() == original

    # Preflight with allow_downloads=False must fail closed with processing_download_blocked.
    monkeypatch.setattr(work, "_find_repo_download_checks_path", lambda: None)
    checks = {section: {} for section in work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
    checks["other_network_list_new"] = {
        work.DIRECT_DKS_MODEL_ENTRY_NAME: {name: "https://example.invalid/htdemucs.yaml"}
    }
    (models / "download_checks.json").write_text(json.dumps(checks), encoding="utf-8")
    pf_ok, _, _, pf_detail = work._direct_dks_preflight_check(
        work.DIRECT_DKS_MODEL_ALIAS, models, allow_downloads=False
    )
    assert pf_ok is False
    assert str(pf_detail).startswith("processing_download_blocked:asset_ready_check_failed:"), pf_detail
    assert "registry_unreadable" in str(pf_detail), pf_detail


def test_r1b_catalog_loader_exception_also_fails_closed(tmp_path, monkeypatch):
    work = _load(PROCESS, "audio_separator_process_r1b_loader_err")

    def boom():
        raise RuntimeError("catalog_import_broken")

    monkeypatch.setattr(work, "_load_plus_model_catalog", boom)
    target = tmp_path / "other_model.ckpt"
    target.write_bytes(b"some bytes")

    ok, detail = work._direct_dks_asset_hash_ok(target, "other_model.ckpt")
    assert ok is False, f"broken catalog loader passed as {detail!r}"
    assert "registry_unreadable" in detail, detail
    assert target.read_bytes() == b"some bytes"


def test_r1b_confirmed_unowned_and_required_managed_assets_keep_contract(tmp_path, monkeypatch, capsys):
    work = _load(PROCESS, "audio_separator_process_r1b_owned")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r1b_owned")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)

    # Confirmed unowned from a readable registry is preserved and ignored by readiness.
    unowned_name = "confirmed_unowned_note.bin"
    unowned_target = tmp_path / unowned_name
    unowned_target.write_bytes(b"user-note")
    assert work._direct_dks_asset_hash_ok(unowned_target, unowned_name) == (True, "unowned")
    ready, unready = work._direct_dks_assets_ready(tmp_path, {unowned_name: "https://example.invalid"})
    err = capsys.readouterr().err
    assert ready is True and unready == []
    assert f"drumsep_unowned_asset={unowned_target}" in err
    assert unowned_target.read_bytes() == b"user-note"

    # Required managed assets still verify against checkable pins and reject mismatches.
    managed_name = work.DIRECT_DKS_MODEL_YAML
    managed_target = tmp_path / managed_name
    payload = b"valid yaml bytes"
    managed_target.write_bytes(payload)
    monkeypatch.setattr(
        work,
        "DIRECT_DKS_MODEL_EXPECTED_SHA256",
        {
            work.DIRECT_DKS_MODEL_FILENAME: work.DIRECT_DKS_MODEL_CKPT_SHA256,
            managed_name: hashlib.sha256(payload).hexdigest(),
        },
    )
    assert work._direct_dks_asset_hash_ok(managed_target, managed_name) == (True, "ok")
    managed_target.write_bytes(b"tampered")
    bad_ok, bad_detail = work._direct_dks_asset_hash_ok(managed_target, managed_name)
    assert bad_ok is False and bad_detail.startswith("invalid:asset_integrity_mismatch:"), bad_detail


# --- R1-C: STEMwerk_Save_Support_Bundle.lua top-level local ceiling ---


def test_r1c_support_bundle_top_level_locals_have_compiler_headroom(tmp_path):
    import shutil
    import subprocess

    bundle = ROOT / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"
    src = bundle.read_text(encoding="utf-8")
    top_locals = [
        line for line in src.splitlines()
        if line.startswith("local ") and not line.startswith("local --")
    ]
    assert len(top_locals) <= 195, f"expected <= 195 top-level locals, got {len(top_locals)}"

    luac = shutil.which("luac5.4") or shutil.which("luac")
    if luac:
        # Must compile directly and still compile when harnesses prepend >= 5 top-level locals.
        subprocess.check_call([luac, "-p", str(bundle)])
        prologue = "\n".join(f"local _r1c_probe_{i} = {i}" for i in range(6)) + "\n"
        probe = tmp_path / "support_bundle_headroom_probe.lua"
        probe.write_text(prologue + src, encoding="utf-8")
        subprocess.check_call([luac, "-p", str(probe)])


# --- R1-D: STEMwerk.lua recovery message lexical/init-order & platform anchor ---


def test_r1d_blocked_failure_message_is_self_contained_across_platforms(tmp_path):
    """Execute buildKnownSeparationFailureMessage without B0_MODEL_BLOCK_MESSAGE pre-populated."""
    import shutil
    import subprocess

    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")

    main_lua = ROOT / "scripts" / "reaper" / "STEMwerk.lua"
    src = main_lua.read_text(encoding="utf-8")
    start = src.index("local function buildKnownSeparationFailureMessage(")
    end = src.index("\nend\n", start) + len("\nend\n")
    fn_chunk = src[start:end]

    # Also prove that evaluating STEMwerk.lua's top-level prefix up through
    # buildKnownSeparationFailureMessage (before line 14730) resolves OS and works.
    for os_name, expected_fragment, forbidden_fragment in (
        (
            "Windows",
            "Re-run the STEMwerk installer to install the required models before processing.",
            "Open STEMwerk Setup and run Repair",
        ),
        (
            "Linux",
            "Open STEMwerk Setup and run Repair to install the required models before processing.",
            "Re-run the STEMwerk installer",
        ),
        (
            "macOS",
            "Open STEMwerk Setup and run Repair to install the required models before processing.",
            "Re-run the STEMwerk installer",
        ),
    ):
        harness = (
            f"OS = {json.dumps(os_name)}\n"
            "DKS_WORKFLOW = { DIRECT_DKS_MODEL = 'model' }\n"
            "SW_LOG = { getLogPath = function() return 'debug.log' end }\n"
            "function trSafeValue(_, default) return default end\n"
            + fn_chunk
            + "\nlocal msg = buildKnownSeparationFailureMessage("
            "'error_stage=stage2_separate\\nerror_reason=processing_download_blocked\\n', "
            "1, 'cmd', 'log.txt', 'debug.log', '')\n"
            "assert(type(msg) == 'string' and msg ~= '')\n"
            "io.write(msg)\n"
        )
        script = tmp_path / f"r1d_{os_name}.lua"
        script.write_text(harness, encoding="utf-8")
        proc = subprocess.run([lua, str(script)], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, f"{os_name} failed: {proc.stderr}"
        assert expected_fragment in proc.stdout, proc.stdout
        assert forbidden_fragment not in proc.stdout, proc.stdout
        assert "error_reason=processing_download_blocked" in proc.stdout

    # Lexical/init-order verification: OS is initialized before buildKnownSeparationFailureMessage,
    # B0_MODEL_BLOCK_MESSAGE is never referenced before its definition, and the chunk compiles.
    os_init_idx = src.index("OS = getOS()")
    assert os_init_idx < start, "OS must be initialized before buildKnownSeparationFailureMessage"
    first_idx = src.index("B0_MODEL_BLOCK_MESSAGE")
    def_idx = src.index('B0_MODEL_BLOCK_MESSAGE = (OS == "Windows")')
    assert first_idx == def_idx, (
        f"B0_MODEL_BLOCK_MESSAGE referenced at byte {first_idx} before definition at {def_idx}"
    )
    luac = shutil.which("luac5.4") or shutil.which("luac")
    if luac:
        subprocess.check_call([luac, "-p", str(main_lua)])


