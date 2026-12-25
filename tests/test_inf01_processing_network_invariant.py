"""INF-01: processing must never touch the network or write the model cache.

Every test runs under a guard that records (and refuses) any network *attempt*
-- socket resolution/connection audit events plus urllib/requests/torch.hub
entry points -- so a request is detected even where a sandbox would have
blocked it. The real-library tests use the pinned audio-separator 0.23.0.
"""
import importlib.util
import json
import os
import re
import socket
import stat
import sys
import types
import urllib.request
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
CORE_SRC = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
PROCESS_SCRIPT = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
MODELS_MANIFEST = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_core_models.json"

if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from stemwerk_core import separator as core

DEMUCS = {"htdemucs": "955717e8", "htdemucs_ft": "f7e0c4bc", "htdemucs_6s": "5c90dfd2"}
CATALOG_URL = "https://raw.githubusercontent.com/TRvlvr/application_data/main/filelists/download_checks.json"


class NetworkAttempt(RuntimeError):
    pass


_ACTIVE = []
_AUDIT_EVENTS = {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex",
                 "socket.gethostbyaddr", "socket.sendto", "urllib.Request"}


def _audit(event, args):
    if _ACTIVE and event in _AUDIT_EVENTS:
        _ACTIVE[-1].append((event, repr(args)[:200]))
        raise NetworkAttempt(f"network attempt during processing: {event}")


sys.addaudithook(_audit)


@pytest.fixture(autouse=True)
def restore_download_policy():
    """The worker's main() sets the policy in this process; it must not outlive the test.

    monkeypatch.delenv on a variable that is not set records nothing to undo."""
    before = os.environ.get("STEMWERK_PROCESSING_MAY_DOWNLOAD")
    yield
    if before is None:
        os.environ.pop("STEMWERK_PROCESSING_MAY_DOWNLOAD", None)
    else:
        os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = before


@pytest.fixture(autouse=True)
def network_attempts(monkeypatch):
    attempts = []

    def refuse(name):
        def _refuse(*args, **kwargs):
            attempts.append((name, repr(args)[:200]))
            raise NetworkAttempt(f"network attempt during processing: {name}")
        return _refuse

    monkeypatch.setattr(socket, "getaddrinfo", refuse("socket.getaddrinfo"))
    monkeypatch.setattr(socket, "create_connection", refuse("socket.create_connection"))
    monkeypatch.setattr(socket.socket, "connect", refuse("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", refuse("socket.socket.connect_ex"))
    monkeypatch.setattr(urllib.request, "urlopen", refuse("urllib.request.urlopen"))
    try:
        import requests

        monkeypatch.setattr(requests.Session, "request", refuse("requests.Session.request"))
    except ImportError:
        pass
    _ACTIVE.append(attempts)
    yield attempts
    _ACTIVE.remove(attempts)
    assert attempts == [], f"processing attempted network access: {attempts}"


def _snapshot(directory: Path):
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in directory.iterdir()}


def _read_only(directory: Path):
    directory.chmod(stat.S_IRUSR | stat.S_IXUSR)
    return directory


def _write_catalog(models: Path, valid=True):
    if valid:
        data = {section: {} for section in (
            "vr_download_list", "mdx_download_list", "mdx_download_vip_list", "mdx23c_download_list",
            "mdx23c_download_vip_list", "roformer_download_list")}
        data["demucs_download_list"] = {
            f"Demucs v4: {name}": {f"{name}.yaml": f"https://example.invalid/{name}.yaml"} for name in DEMUCS
        }
        (models / "download_checks.json").write_text(json.dumps(data), encoding="utf-8")
    else:
        (models / "download_checks.json").write_text("{not json", encoding="utf-8")


def _load_worker():
    spec = importlib.util.spec_from_file_location("audio_separator_process_inf01", PROCESS_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- vendored stemwerk_core -------------------------------------------------------------------


@pytest.mark.parametrize("catalog", ["absent", "valid", "invalid"])
@pytest.mark.parametrize("alias", sorted(DEMUCS))
def test_demucs_alias_resolution_never_consults_the_catalog(tmp_path, alias, catalog):
    models = tmp_path / "models"
    models.mkdir()
    (models / f"{alias}.yaml").write_text(f"models: ['{DEMUCS[alias]}']\n", encoding="utf-8")
    if catalog != "absent":
        _write_catalog(models, valid=catalog == "valid")
    before = _snapshot(_read_only(models))
    calls = []

    class Sep:
        model_file_dir = str(models)

        def list_supported_model_files(self):
            calls.append("list_supported_model_files")
            raise AssertionError("catalog consulted during processing")

    assert core._resolve_audio_separator_model_name(Sep(), alias) == f"{alias}.yaml"
    assert core._resolve_audio_separator_model_name(Sep(), f"{alias}.yaml") == f"{alias}.yaml"
    assert calls == []
    assert _snapshot(models) == before


def test_core_processing_source_never_calls_the_catalog():
    source = (CORE_SRC / "stemwerk_core" / "separator.py").read_text(encoding="utf-8")
    assert not re.search(r"\.list_supported_model_files\(", source)


def test_processing_hook_blocks_audio_separator_network_sink(tmp_path):
    present = tmp_path / "present.json"
    present.write_text("{}", encoding="utf-8")
    missing = tmp_path / "download_checks.json"
    original = []

    class Sep:
        def download_model_files(self, name):
            original.append(name)

        def download_file_if_not_exists(self, url, output_path):
            original.append(url)

    sep = Sep()
    core._disable_separator_downloads(sep)
    assert sep.download_file_if_not_exists(CATALOG_URL, str(present)) is None
    with pytest.raises(RuntimeError, match=r"processing_download_blocked: required setup file download_checks.json"):
        sep.download_file_if_not_exists(CATALOG_URL, str(missing))
    with pytest.raises(RuntimeError, match="processing_download_blocked"):
        sep.download_model_files("missing.th")
    assert original == []
    assert not missing.exists()


@pytest.mark.parametrize("value,disabled", [("no", True), ("0", True), ("false", True), ("", False), ("yes", False)])
def test_processing_policy_values(monkeypatch, value, disabled):
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", value)
    assert core._processing_downloads_disabled() is disabled


# --- real audio-separator 0.23.0 ----------------------------------------------------------------


@pytest.fixture
def real_audio_separator():
    pytest.importorskip("torch")
    asep = pytest.importorskip("audio_separator.separator")
    import importlib.metadata as md

    if md.version("audio-separator") != "0.23.0":
        pytest.skip("pinned audio-separator 0.23.0 not installed")
    return asep


def _real_core_separator(monkeypatch, models: Path, model="htdemucs"):
    monkeypatch.setattr(core, "_default_model_cache_dir", lambda: str(models))
    core._SEPARATOR_CACHE.clear()
    stem = core.StemSeparator(model=model, device="cpu")
    separator, _fresh, _device, _dml = stem._get_separator(model, "cpu", False)
    return stem, separator


def test_guard_detects_the_unpatched_library_catalog_fetch(monkeypatch, tmp_path, real_audio_separator, network_attempts):
    """Positive control: the guard sees the request NV-05 made (blocked, never sent)."""
    models = tmp_path / "models"
    models.mkdir()
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    _stem, separator = _real_core_separator(monkeypatch, models)
    with pytest.raises(Exception):
        separator.list_supported_model_files()
    assert network_attempts, "guard failed to observe the catalog request"
    assert not (models / "download_checks.json").exists()
    network_attempts.clear()


@pytest.mark.parametrize("catalog", ["absent", "valid"])
def test_real_library_catalog_lookup_is_local_only_under_policy(monkeypatch, tmp_path, real_audio_separator, catalog):
    models = tmp_path / "models"
    models.mkdir()
    if catalog == "valid":
        _write_catalog(models)
    before = _snapshot(_read_only(models))
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    _stem, separator = _real_core_separator(monkeypatch, models)
    if catalog == "valid":
        assert "Demucs v4: htdemucs" in str(separator.list_supported_model_files())
    else:
        with pytest.raises(RuntimeError, match="processing_download_blocked"):
            separator.list_supported_model_files()
    assert _snapshot(models) == before


@pytest.mark.parametrize("policy", ["explicit_no", "unset"])
@pytest.mark.parametrize("catalog", ["absent", "valid"])
@pytest.mark.parametrize("alias", sorted(DEMUCS))
def test_real_core_separate_flow_is_offline_and_leaves_read_only_models_untouched(
    monkeypatch, tmp_path, real_audio_separator, alias, catalog, policy
):
    """Production StemSeparator.separate() with the real library up to the model's own demix,
    which is stubbed (no weights are loaded, no inference)."""
    from audio_separator.separator.architectures import demucs_separator

    models = tmp_path / "models"
    models.mkdir()
    (models / f"{alias}.yaml").write_text(f"models: ['{DEMUCS[alias]}']\n", encoding="utf-8")
    if catalog == "valid":
        _write_catalog(models)
    before = _snapshot(_read_only(models))
    if policy == "explicit_no":
        monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    else:
        monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    loaded = []

    def fake_demix(self, audio_file_path):
        loaded.append((self.model_name, self.model_path))
        outputs = []
        for name in ("vocals", "drums", "bass", "other"):
            path = Path(self.output_dir) / f"{name}.wav"
            path.write_bytes(b"")
            outputs.append(str(path))
        return outputs

    monkeypatch.setattr(demucs_separator.DemucsSeparator, "separate", fake_demix)
    monkeypatch.setattr(core, "_default_model_cache_dir", lambda: str(models))
    core._SEPARATOR_CACHE.clear()
    source = tmp_path / "in.wav"
    source.write_bytes(b"RIFF")
    result = core.StemSeparator(model=alias, device="cpu").separate(source, tmp_path / "out")

    assert loaded == [(alias, str((models / f"{alias}.yaml").resolve()))]
    assert set(result.stems) == {"vocals", "drums", "bass", "other"}
    assert _snapshot(models) == before
    assert not (models / "download_checks.json").exists() or catalog == "valid"


def test_real_core_missing_setup_asset_is_actionable_and_offline(monkeypatch, tmp_path, real_audio_separator):
    models = tmp_path / "models"
    models.mkdir()
    before = _snapshot(_read_only(models))
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    monkeypatch.setattr(core, "_default_model_cache_dir", lambda: str(models))
    core._SEPARATOR_CACHE.clear()
    source = tmp_path / "in.wav"
    source.write_bytes(b"RIFF")
    with pytest.raises(RuntimeError, match="processing_download_blocked.*run STEMwerk Setup Repair"):
        core.StemSeparator(model="htdemucs", device="cpu").separate(source, tmp_path / "out")
    assert _snapshot(models) == before


@pytest.mark.parametrize("case", ["missing", "corrupt"])
def test_real_demucs_checkpoint_integrity_is_preserved_and_offline(tmp_path, real_audio_separator, case):
    from audio_separator.separator.uvr_lib_v5.demucs.pretrained import get_model
    from audio_separator.separator.uvr_lib_v5.demucs.repo import ModelLoadingError

    models = tmp_path / "models"
    models.mkdir()
    (models / "htdemucs.yaml").write_text("models: ['955717e8']\n", encoding="utf-8")
    if case == "corrupt":
        (models / "955717e8-8726e21a.th").write_bytes(b"not the pinned checkpoint")
    before = _snapshot(_read_only(models))
    expected = "Invalid checksum" if case == "corrupt" else "Could not find pre-trained model"
    with pytest.raises(ModelLoadingError, match=expected):
        get_model(name="htdemucs", repo=models)
    assert _snapshot(models) == before


def test_setup_manifest_still_pins_every_normal_stems_asset():
    manifest = json.loads(MODELS_MANIFEST.read_text(encoding="utf-8"))
    for key in ("normal.fast", "normal.quality", "normal.sixstem"):
        assets = manifest[key]["assets"]
        assert assets and all(len(a["sha256"]) == 64 and a["size"] > 0 for a in assets)
        assert {"size", "sha256"} <= set(manifest[key]["verification"])


# --- worker -------------------------------------------------------------------------------------


def _stub_normal_route(monkeypatch, module, tmp_path, seen):
    class FakeStemSeparator:
        def __init__(self, model, device):
            seen.append(os.environ.get("STEMWERK_PROCESSING_MAY_DOWNLOAD"))
            self.on_progress = None

        def separate(self, _input, output_dir, stems=None):
            path = Path(output_dir) / "vocals.wav"
            path.write_bytes(b"")
            return SimpleNamespace(stems={"vocals": path}, device_used="cpu", elapsed=0.0)

    for name, value in {
        "_setup_reaper_io": lambda _out: None,
        "_write_worker_context": lambda _out: None,
        "_require_core": lambda: None,
        "emit_phase": lambda *_a, **_k: None,
        "_configure_ffmpeg_runtime": lambda: (None, None, None),
        "_configure_model_cache_runtime": lambda: str(tmp_path / "models"),
        "_emit_source_contamination_diagnostics": lambda: None,
        "_resolve_normal_runtime_device": lambda req: (req, req, f"{req}|Preview", [req]),
        "_emit_runtime_diagnostics": lambda _device: {},
        "_configure_mps_runtime_fallback": lambda *_a, **_k: None,
        "_apply_mps_experimental_policy": lambda _r, device, _m: device,
        "_enable_torch_weights_only_compat": lambda *_a, **_k: None,
        "_emit_normal_runtime_evidence": lambda _sep: None,
        "_working_directory": lambda _p: nullcontext(),
        "StemSeparator": FakeStemSeparator,
        "stemwerk_core_file": str(CORE_SRC / "stemwerk_core" / "__init__.py"),
    }.items():
        monkeypatch.setattr(module, name, value)


@pytest.mark.parametrize("launcher_value", [None, "", "yes", "no"])
@pytest.mark.parametrize("device", ["cpu", "cuda:0", "rocm:0", "directml", "mps"])
def test_worker_processing_always_runs_under_no_download_policy(monkeypatch, tmp_path, launcher_value, device):
    module = _load_worker()
    if launcher_value is None:
        monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    else:
        monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", launcher_value)
    seen = []
    _stub_normal_route(monkeypatch, module, tmp_path, seen)
    source = tmp_path / "in.wav"
    source.write_bytes(b"RIFF")
    monkeypatch.setattr(sys, "argv", ["audio_separator_process.py", str(source), str(tmp_path / "out"),
                                      "--model", "htdemucs", "--device", device])
    assert module.main() == 0
    assert seen == ["no"]


def test_worker_setup_queries_do_not_set_the_processing_policy(monkeypatch):
    module = _load_worker()
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.setattr(module, "_setup_reaper_io", lambda _out: None)
    monkeypatch.setattr(module, "_write_worker_context", lambda _out: None)
    monkeypatch.setattr(module, "emit_phase", lambda *_a, **_k: None)
    monkeypatch.setattr(module, "_configure_ffmpeg_runtime", lambda: (None, None, None))
    monkeypatch.setattr(module, "_configure_model_cache_runtime", lambda: "/nonexistent")
    monkeypatch.setattr(module, "list_devices_machine", lambda _skip: None)
    monkeypatch.setattr(sys, "argv", ["audio_separator_process.py", "--list-devices-machine"])
    assert module.main() == 0
    assert "STEMWERK_PROCESSING_MAY_DOWNLOAD" not in os.environ


def _forbid_dks_network(monkeypatch, module):
    def forbidden(*_a, **_k):
        raise AssertionError("DrumSep catalog/asset acquisition reached during processing")

    monkeypatch.setattr(module, "_fetch_authoritative_audio_separator_catalog", forbidden)
    monkeypatch.setattr(module, "_download_direct_dks_assets", forbidden)


@pytest.mark.parametrize("allow_downloads", [True, False])
def test_dks_preflight_never_acquires_catalog_or_assets_under_policy(monkeypatch, tmp_path, allow_downloads):
    module = _load_worker()
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    _forbid_dks_network(monkeypatch, module)
    monkeypatch.setattr(module, "_find_repo_download_checks_path", lambda: None)
    models = tmp_path / "models"
    models.mkdir()
    before = _snapshot(_read_only(models))
    ok, _req, _res, detail = module._direct_dks_preflight_check(
        module.DIRECT_DKS_MODEL_ALIAS, models, allow_downloads=allow_downloads,
    )
    assert ok is False
    assert detail.startswith("processing_download_blocked:asset_ready_check_failed:")
    assert _snapshot(models) == before


def test_dks_preflight_setup_mode_still_acquires_catalog_when_policy_allows(monkeypatch, tmp_path):
    module = _load_worker()
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.setattr(module, "_find_repo_download_checks_path", lambda: None)
    sections = {s: {} for s in module.AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS}
    monkeypatch.setattr(module, "_fetch_authoritative_audio_separator_catalog", lambda: dict(sections))
    downloads = []
    monkeypatch.setattr(module, "_download_direct_dks_assets",
                        lambda _d, assets: (downloads.append(sorted(assets)), (False, "stubbed"))[1])
    models = tmp_path / "models"
    models.mkdir()
    ok, _req, _res, detail = module._direct_dks_preflight_check(module.DIRECT_DKS_MODEL_ALIAS, models)
    assert (ok, detail) == (False, "stubbed")
    assert downloads == [sorted([module.DIRECT_DKS_MODEL_FILENAME, module.DIRECT_DKS_MODEL_YAML])]
    assert module.DIRECT_DKS_MODEL_ENTRY_NAME in (models / "download_checks.json").read_text(encoding="utf-8")
