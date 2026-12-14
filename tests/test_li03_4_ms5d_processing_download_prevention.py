"""LI-03.4 MS5D: the Drum Kit Split helper must acquire nothing at processing time.

Approved plan LI-03.4 scope row "processing must not download"; runtime contract SS5 and decision
register OD-7 keep the processing route local-only, and docs/INF-01-RCA.md:67 records this as residual
risk R2: the DrumSep helper is the one processing route whose model acquisition is not self-enforcing.

Red state on the untouched tip (6b2b7cb626df8fbf19d75dc076bce4bce87e2616):

  - `_configure_managed_drumsep_checkpoint` (:98-113) keeps the library's real `download_model_files`
    as `original_download_model_files` and returns it for every name outside the managed pair. That is
    the catalog+download sink: `list_supported_model_files()` fetches download_checks.json through
    `download_file_if_not_exists()` when it is not cached (a network request and a model-cache write),
    then fetches the model files.
  - `run()` installs the patch only when `model_resolution.action != "none"` (:989-991), so a name
    outside the managed pair keeps the library's real sink and `load_model()` reaches it directly.
  - The DKS worker cannot reach it (`audio_separator_process.py:1514` returns
    `unsupported_requested_model` before invoking the helper), so a standalone helper invocation with a
    `--model` outside the managed pair is the reachable path, and nothing in the helper refuses it.

Green contract: the helper's own sink is the whole acquisition boundary. It is installed for every
constructed Separator, resolves only the managed DrumSep pair from local files, and refuses any other
name before the library can request anything or write the cache -- with the established vocabulary
(`processing_download_blocked`, "run STEMwerk Setup Repair", as core `_disable_separator_downloads`
uses it at vendor/stemwerk-core/src/stemwerk_core/separator.py:744-766) so the result JSON reports the
truthful reason instead of a generic model-load failure. Refusing a name is not a substitution: no
model is swapped in and no device or route fallback runs, and the refusal does not depend on the
`STEMWERK_PROCESSING_MAY_DOWNLOAD` value because this helper is a processing-only route. Authorized
Setup provisioning is untouched: this change touches nothing in the provisioner or the core policy, and
the helper still contains no network client of its own.

Every test runs under a guard that records and refuses network attempts, so a request is detected even
where the sandbox would have blocked it. The real-library tests use the pinned audio-separator 0.23.0.
"""

import hashlib
import importlib.metadata as md
import importlib.util
import json
import socket
import stat
import sys
import types
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
DRUMSEP_HELPER = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_drumsep_process.py"

# A name outside the managed pair, i.e. one that only the upstream catalog can resolve.
FOREIGN_MODEL = "model_mel_band_roformer_ep_3005_sdr_11.4360.ckpt"
BLOCK_REASON = "processing_download_blocked"
REPAIR_ACTION = "run STEMwerk Setup Repair"
STEM_FILENAMES = {
    "kick": "kick.wav",
    "snare": "snare.wav",
    "toms": "toms.wav",
    "hihat": "hi-hat.wav",
    "ride": "ride.wav",
    "crash": "crash.wav",
}


class NetworkAttempt(RuntimeError):
    pass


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

        # requests.get() reaches Session.send, not Session.request, so both are guarded.
        monkeypatch.setattr(requests.Session, "request", refuse("requests.Session.request"))
        monkeypatch.setattr(requests.Session, "send", refuse("requests.Session.send"))
    except ImportError:
        pass
    yield attempts
    assert attempts == [], f"processing attempted network access: {attempts}"


def _load_helper():
    spec = importlib.util.spec_from_file_location("stemwerk_drumsep_process_ms5d", DRUMSEP_HELPER)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def real_audio_separator():
    pytest.importorskip("torch")
    asep = pytest.importorskip("audio_separator.separator")
    if md.version("audio-separator") != "0.23.0":
        pytest.skip("pinned audio-separator 0.23.0 not installed")
    return asep


def _snapshot(directory: Path):
    return {p.name: (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()) for p in directory.iterdir()}


def _read_only(directory: Path) -> Path:
    directory.chmod(stat.S_IRUSR | stat.S_IXUSR)
    return directory


def _write_catalog(models: Path, entry_name: str):
    sections = {
        "vr_download_list": {},
        "mdx_download_list": {},
        "mdx_download_vip_list": {},
        "mdx23c_download_list": {},
        "mdx23c_download_vip_list": {},
        # Every key 0.23.0's `list_supported_model_files()` indexes, so a cached catalog is read
        # as the library reads it and the only thing left to do is fetch the model file.
        "demucs_download_list": {},
        "roformer_download_list": {"MS5D probe": {entry_name: f"https://example.invalid/{entry_name}"}},
    }
    (models / "download_checks.json").write_text(json.dumps(sections), encoding="utf-8")


def _fake_audio_separator_package(separator_class, monkeypatch):
    fake_module = types.ModuleType("audio_separator.separator")
    fake_module.Separator = separator_class
    fake_package = types.ModuleType("audio_separator")
    fake_package.separator = fake_module
    # monkeypatch.setitem (not a bare sys.modules[...] = ...) so this fake is torn down after
    # the test instead of leaking into later tests in the same pytest session that import the
    # real audio_separator.separator.
    monkeypatch.setitem(sys.modules, "audio_separator", fake_package)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", fake_module)


class CatalogStandIn:
    """Stand-in for the library's catalog+download sink, the boundary MS5D must own.

    It records that it was reached and returns the tuple shape the real 0.23.0
    `download_model_files` returns after a catalog lookup, so a run that reaches it continues
    into separation exactly as the tip does.
    """

    def __init__(self, **kwargs):
        self.reached = []
        self.output_dir = Path(kwargs["output_dir"])
        self.model_file_dir = Path(kwargs["model_file_dir"])
        self.amplification_threshold = 0.6
        self.torch_device = "cpu"
        self.model_instance = None

    def download_model_files(self, model_filename):
        self.reached.append(model_filename)
        name = Path(str(model_filename or "")).name
        return (name, "Roformer", "MS5D probe", str(self.model_file_dir / name), None)

    def load_model(self, model_filename):
        self.download_model_files(model_filename)

    def separate(self, _input_path):
        outputs = []
        for stem_name, filename in STEM_FILENAMES.items():
            path = self.output_dir / filename
            path.write_bytes(stem_name.encode("ascii"))
            outputs.append(str(path))
        return outputs


def _run_args(helper, tmp_path, model):
    return SimpleNamespace(
        input=str(tmp_path / "input.wav"),
        output_dir=str(tmp_path / "out"),
        model_dir=str(tmp_path / "models"),
        model=model,
        result_json=str(tmp_path / "result.json"),
        log_file="",
        route="wrapper",
        device="cpu",
        requested_device="cpu",
        backend_runtime="cpu",
    )


def _run_and_payload(helper, tmp_path, model, monkeypatch, fake_class=None):
    monkeypatch.setattr(helper, "_probe_gpu_device", lambda device: (True, "not_requested", {}))
    if fake_class is not None:
        _fake_audio_separator_package(fake_class, monkeypatch)
    (tmp_path / "input.wav").write_bytes(b"RIFF")
    exit_code = helper.run(_run_args(helper, tmp_path, model))
    return exit_code, json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))


def _managed_pair(helper, tmp_path, monkeypatch):
    """A managed pair whose pins are the ones the test writes, so verification can pass."""
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    manifest = tmp_path / "manifest.json"
    assets = []
    for filename in (helper.DRUMSEP_MODEL_FILENAME, helper.DRUMSEP_MODEL_YAML):
        content = b"managed checkpoint" if filename.endswith(".ckpt") else b"training: {}\n"
        (model_dir / filename).write_bytes(content)
        assets.append({"file": filename, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()})
    manifest.write_text(json.dumps({"drumsep": {"assets": assets}}), encoding="utf-8")
    monkeypatch.setattr(helper, "DRUMSEP_ASSET_MANIFEST", manifest, raising=False)
    return _read_only(model_dir)


def _stand_in(helper, model_dir):
    class StandIn:
        def __init__(self):
            self.reached = []

        def download_model_files(self, model_filename):
            self.reached.append(model_filename)
            raise AssertionError("the catalog+download sink must not run during processing")

    separator = StandIn()
    helper._configure_managed_drumsep_checkpoint(
        separator,
        helper.ManagedDrumSepResolution(
            FOREIGN_MODEL, model_dir / FOREIGN_MODEL, model_dir / helper.DRUMSEP_MODEL_YAML, "none"
        ),
    )
    return separator


# --- the helper's own acquisition boundary --------------------------------------------------


def test_local_only_sink_never_delegates_outside_the_managed_pair(tmp_path, network_attempts):
    helper = _load_helper()
    separator = _stand_in(helper, tmp_path)

    try:
        result = separator.download_model_files(FOREIGN_MODEL)
    except helper.DirectDemixValidationError as exc:
        assert exc.reason == BLOCK_REASON
    else:
        pytest.fail(f"the helper delegated {FOREIGN_MODEL} to the library sink and returned {result}")

    assert separator.reached == [], f"the helper delegated to the library sink: {separator.reached}"
    assert network_attempts == []


def test_refusal_uses_the_established_processing_block_vocabulary(tmp_path):
    helper = _load_helper()
    separator = _stand_in(helper, tmp_path)

    with pytest.raises(helper.DirectDemixValidationError) as exc_info:
        separator.download_model_files(FOREIGN_MODEL)

    assert exc_info.value.reason == BLOCK_REASON
    assert REPAIR_ACTION in str(exc_info.value), f"the refusal must name the approved remediation: {exc_info.value}"


def test_refusal_names_the_requested_model_and_never_substitutes_the_managed_pair(tmp_path):
    helper = _load_helper()
    separator = _stand_in(helper, tmp_path)
    resolution = helper._resolve_managed_drumsep_checkpoint(tmp_path, FOREIGN_MODEL)

    with pytest.raises(helper.DirectDemixValidationError) as exc_info:
        separator.download_model_files(FOREIGN_MODEL)

    assert FOREIGN_MODEL in str(exc_info.value), f"the refusal must name what was requested: {exc_info.value}"
    assert helper.DRUMSEP_MODEL_FILENAME not in str(exc_info.value), (
        "the helper must not quietly load the managed pair in place of the requested model"
    )
    assert resolution.model_name == FOREIGN_MODEL, "no substitution may happen at resolution either"


def test_refusal_runs_before_any_model_cache_write(tmp_path):
    helper = _load_helper()
    models = tmp_path / "models"
    models.mkdir()
    _read_only(models)
    before = _snapshot(models)
    separator = _stand_in(helper, models)

    with pytest.raises(helper.DirectDemixValidationError):
        separator.download_model_files(FOREIGN_MODEL)

    assert separator.reached == []
    assert _snapshot(models) == before
    assert not (models / "download_checks.json").exists()
    assert not (models / FOREIGN_MODEL).exists()
    assert stat.S_IMODE(models.stat().st_mode) == stat.S_IRUSR | stat.S_IXUSR


@pytest.mark.parametrize("policy", ["no", "", "yes"])
def test_refusal_is_not_relaxed_by_the_download_policy(tmp_path, monkeypatch, policy):
    """The helper is a processing-only route, so it is never an authorized provisioning path.

    Provisioning authorization lives in Setup (the provisioner and the repair route), not in this
    helper; no existing provisioning test was changed for this decision.
    """
    helper = _load_helper()
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", policy)
    separator = _stand_in(helper, tmp_path)

    with pytest.raises(helper.DirectDemixValidationError) as exc_info:
        separator.download_model_files(FOREIGN_MODEL)
    assert exc_info.value.reason == BLOCK_REASON


# --- the boundary is installed for every constructed Separator -------------------------------


def test_the_sink_is_replaced_for_every_constructed_separator(tmp_path, monkeypatch):
    helper = _load_helper()
    exit_code, payload = _run_and_payload(helper, tmp_path, FOREIGN_MODEL, monkeypatch, CatalogStandIn)

    assert exit_code == 1
    assert payload.get("error_reason") == BLOCK_REASON, f"reported: {payload}"
    assert FOREIGN_MODEL in payload["message"]
    assert "MS5D probe" not in json.dumps(payload), "the catalog stand-in must not answer for a refused model"
    assert payload.get("actual_drum_outputs", 0) == 0


def test_the_result_json_reports_the_refused_model_not_a_generic_load_failure(tmp_path, monkeypatch):
    helper = _load_helper()
    exit_code, payload = _run_and_payload(helper, tmp_path, FOREIGN_MODEL, monkeypatch, CatalogStandIn)

    assert exit_code == 1
    assert payload["error_reason"] == BLOCK_REASON
    assert payload["error_stage"] == "stage2_model_load"
    assert REPAIR_ACTION in payload["message"]
    assert "drumsep_model_load_failed" not in payload["error_reason"]


def test_no_separation_runs_after_a_refused_model_name(tmp_path, monkeypatch):
    helper = _load_helper()
    exit_code, _payload = _run_and_payload(helper, tmp_path, FOREIGN_MODEL, monkeypatch, CatalogStandIn)

    assert exit_code == 1
    stems = {p.name for p in (tmp_path / "out").iterdir()}
    assert stems == set(), f"a refused model must not produce stems: {sorted(stems)}"


def test_the_verify_route_shares_the_same_local_only_sink(tmp_path, monkeypatch):
    helper = _load_helper()
    models = _managed_pair(helper, tmp_path, monkeypatch)
    before = _snapshot(models)

    class VerifyingStandIn:
        def __init__(self):
            self.reached = []
            self.resolution = None

        def download_model_files(self, model_filename):
            self.reached.append(model_filename)
            raise AssertionError("the catalog+download sink must not run during verification")

        def load_model(self, model_filename):
            self.resolution = self.download_model_files(model_filename)

    separator = VerifyingStandIn()
    helper.load_verified_drumsep_model(separator, models)

    # The managed pair itself stays local-only and resolvable; only a foreign name is refused.
    assert separator.reached == []
    assert separator.resolution == (
        helper.DRUMSEP_MODEL_FILENAME,
        "MDXC",
        "STEMwerk managed DrumSep 6stem",
        str(models / helper.DRUMSEP_MODEL_FILENAME),
        str((models / helper.DRUMSEP_MODEL_YAML).resolve()),
    )

    with pytest.raises(helper.DirectDemixValidationError) as exc_info:
        separator.download_model_files(FOREIGN_MODEL)
    assert exc_info.value.reason == BLOCK_REASON
    assert separator.reached == []
    assert _snapshot(models) == before


# --- real audio-separator 0.23.0 -------------------------------------------------------------


@pytest.mark.parametrize("catalog", ["absent", "contains_requested_name"])
def test_real_library_run_refuses_a_foreign_name_before_any_network_attempt(
    tmp_path, monkeypatch, real_audio_separator, network_attempts, catalog
):
    helper = _load_helper()
    models = tmp_path / "models"
    models.mkdir()
    if catalog == "contains_requested_name":
        _write_catalog(models, FOREIGN_MODEL)
    before = _snapshot(_read_only(models))

    exit_code, payload = _run_and_payload(helper, tmp_path, FOREIGN_MODEL, monkeypatch)

    assert network_attempts == [], f"the helper reached the network through the library sink: {network_attempts}"
    assert exit_code == 1
    assert payload["error_reason"] == BLOCK_REASON, f"reported: {payload}"
    assert _snapshot(models) == before
    if catalog == "absent":
        assert not (models / "download_checks.json").exists(), "the catalog fetch must never write the cache"


def test_real_library_managed_pair_still_resolves_locally_and_refuses_other_names(tmp_path, real_audio_separator, network_attempts):
    helper = _load_helper()
    models = tmp_path / "models"
    models.mkdir()
    before = _snapshot(_read_only(models))
    separator = real_audio_separator.Separator(model_file_dir=str(models), output_dir=str(tmp_path / "out"))
    helper._configure_managed_drumsep_checkpoint(
        separator,
        helper.ManagedDrumSepResolution(
            helper.DRUMSEP_MODEL_FILENAME,
            models / helper.DRUMSEP_MODEL_FILENAME,
            models / helper.DRUMSEP_MODEL_YAML,
            "use_canonical",
        ),
    )

    resolved = separator.download_model_files(helper.DRUMSEP_MODEL_ALIAS)
    assert resolved == (
        helper.DRUMSEP_MODEL_FILENAME,
        "MDXC",
        "STEMwerk managed DrumSep 6stem",
        str(models / helper.DRUMSEP_MODEL_FILENAME),
        str((models / helper.DRUMSEP_MODEL_YAML).resolve()),
    )

    with pytest.raises(helper.DirectDemixValidationError) as exc_info:
        separator.download_model_files(FOREIGN_MODEL)
    assert exc_info.value.reason == BLOCK_REASON

    assert network_attempts == []
    assert _snapshot(models) == before
    assert not (models / "download_checks.json").exists()
