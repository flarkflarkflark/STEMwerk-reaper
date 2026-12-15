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


# --- Additional findings: malformed digest, RECORD basename ambiguity, Win scratch cleanup, workspace order ---


def test_add_record_digest_and_pin_reject_malformed_values():
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r1_digest")

    assert cat._record_digest("") is None
    assert cat._record_digest("sha256=") is None
    assert cat._record_digest("sha256=AQID") is None  # 3 bytes != 32 bytes
    assert cat._record_digest("sha512=" + ("a" * 64)) is None
    assert cat._record_digest("md5=" + ("0" * 32)) is None
    assert cat._record_digest("sha256=" + ("a" * 64) + "\n") is None
    assert cat._record_digest(("a" * 64) + "\n") is None
    assert cat._record_digest("sha256=not!valid@b64") is None

    # Valid forms remain accepted: lowercase 64-hex and 32-byte urlsafe-base64 sha256=.
    import base64

    digest_bytes = bytes(range(32))
    expected_hex = digest_bytes.hex()
    b64_nopad = base64.urlsafe_b64encode(digest_bytes).decode("ascii").rstrip("=")
    assert cat._record_digest(f"sha256={b64_nopad}") == expected_hex
    assert cat._record_digest(expected_hex) == expected_hex

    # _pin_is_checkable must reject bool size and newline-suffixed digests.
    assert cat._pin_is_checkable({"size": True, "sha256": expected_hex}) is False
    assert cat._pin_is_checkable({"size": 100, "sha256": expected_hex + "\n"}) is False
    assert cat._pin_is_checkable({"size": 100, "sha256": expected_hex}) is True


def test_add_manifest_row_rejects_ambiguous_basenames_and_mismatched_subdirs(monkeypatch):
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r1_manifest")
    monkeypatch.setattr(
        cat,
        "manifest_rows",
        lambda: {
            "pkg_a/__init__.py": ("pkg_a/__init__.py", 10, "a" * 64),
            "pkg_b/__init__.py": ("pkg_b/__init__.py", 20, "b" * 64),
            "audio_separator/models.json": ("audio_separator/models.json", 30, "c" * 64),
        },
    )

    assert cat.manifest_row("__init__.py") is None
    assert cat.manifest_row("other_pkg/models.json") is None
    assert cat.manifest_row("models.json") == ("audio_separator/models.json", 30, "c" * 64)
    assert cat.manifest_row("audio_separator/models.json") == ("audio_separator/models.json", 30, "c" * 64)
    assert cat.manifest_row("pkg_b/__init__.py") == ("pkg_b/__init__.py", 20, "b" * 64)


def test_add_windows_scratch_dir_cleanup_falls_back_when_os_remove_fails(tmp_path):
    import shutil
    import subprocess

    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")

    bundle = ROOT / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"
    src = bundle.read_text(encoding="utf-8")
    start = src.index("local function collectModelOwnershipNames(")
    end = src.index("\n    local modelDir = resolveModelDir(", start)
    fn_src = src[start:end]

    # Simulate Windows where os.remove refuses directories (returns nil, "Permission denied").
    harness = (
        f'OS = "Windows"\n'
        "local rd_calls = {}\n"
        "local real_remove = os.remove\n"
        "local sandbox = " + json.dumps(str(tmp_path)) + "\n"
        "local seq = 0\n"
        "function trim(s) return (tostring(s or ''):gsub('^%s+', ''):gsub('%s+$', '')) end\n"
        "function joinPath(a, b) return a .. '/' .. b end\n"
        "function getTempBase() return sandbox end\n"
        "function writeFile(p, c, m) local f = io.open(p, m or 'wb'); if not f then return false end; f:write(c); f:close(); return true end\n"
        "function ensureDir(p) return os.execute('mkdir -p ' .. string.format('%q', p)) == true end\n"
        "function execCommand(cmd, args, _timeout)\n"
        "  if cmd == 'cmd' and args[1] == '/c' and args[2] == 'rd' then\n"
        "    rd_calls[#rd_calls + 1] = args[3]\n"
        "    return 0, ''\n"
        "  end\n"
        "  return 0, 'source=model_registry\\nhtdemucs.yaml\\n'\n"
        "end\n"
        "local orig_remove = os.remove\n"
        "function os.remove(p)\n"
        "  if not tostring(p):match('%.py$') then return nil, 'Permission denied' end\n"
        "  return orig_remove(p)\n"
        "end\n"
        + fn_src
        + "\nlocal names, reason = collectModelOwnershipNames(sandbox .. '/python.exe', sandbox .. '/_internal')\n"
        "assert(names and #names == 1 and names[1] == 'htdemucs.yaml', tostring(reason))\n"
        "assert(#rd_calls == 1, 'expected Windows rd fallback once, got ' .. tostring(#rd_calls))\n"
        "io.write('rd_target=' .. rd_calls[1] .. '\\n')\n"
    )
    script = tmp_path / "win_scratch_cleanup.lua"
    script.write_text(harness, encoding="utf-8")
    proc = subprocess.run([lua, str(script)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "rd_target=" in proc.stdout


def test_add_extract_dks_rejected_request_creates_no_stage_workspace(tmp_path, monkeypatch):
    work = _load(PROCESS, "audio_separator_process_r1_extract_ws")
    cat = _load(CATALOG_PATH, "stemwerk_model_catalog_r1_extract_ws")
    monkeypatch.setattr(work, "_load_plus_model_catalog", lambda: cat)

    wav = tmp_path / "input.wav"
    wav.write_bytes(b"RIFF" + b"\x00" * 40)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    models = tmp_path / "models"
    models.mkdir()
    checks = {section: {} for section in work.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
    checks["other_network_list_new"] = {
        work.DIRECT_DKS_MODEL_ENTRY_NAME: {
            work.DIRECT_DKS_MODEL_FILENAME: "https://example.invalid/drumsep.ckpt",
            work.DIRECT_DKS_MODEL_YAML: "https://example.invalid/drumsep.yaml",
        }
    }
    (models / "download_checks.json").write_text(json.dumps(checks), encoding="utf-8")

    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(models))
    monkeypatch.setenv("STEMWERK_ALLOW_MODEL_DOWNLOADS", "0")
    monkeypatch.setattr(work, "_find_repo_download_checks_path", lambda: None)
    monkeypatch.setattr(work, "_require_core", lambda: None)
    monkeypatch.setattr(work, "_emit_source_contamination_diagnostics", lambda: None)
    monkeypatch.setattr(work, "_resolve_normal_runtime_device", lambda pref: ("cpu", "cpu", "cpu|CPU", []))
    monkeypatch.setattr(
        work,
        "_select_drumsep_runtime",
        lambda device_pref, model_cache=None: ("/usr/bin/python3", "cpu", {"versions": {}, "device_names": []}),
    )
    monkeypatch.setattr(
        work,
        "Separator",
        lambda *a, **k: pytest.fail("must not instantiate Separator on blocked preflight"),
        raising=False,
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "audio_separator_process.py",
            str(wav),
            str(out_dir),
            "--model",
            work.DIRECT_DKS_MODEL_ALIAS,
            "--workflow-mode",
            "drumkit",
            "--workflow-source",
            "dks_extract",
            "--device",
            "cpu",
        ],
    )

    rc = work.main()
    assert rc != 0
    assert not (out_dir / "stage1_normal").exists(), "rejected extract-DKS created stage1_normal before preflight"
    assert not (out_dir / "stage2_drumsep").exists(), "rejected extract-DKS created stage2_drumsep before preflight"



