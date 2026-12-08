"""Slice 3 (v2) tests: the Python-only De-Reverb route against the REAL vendored core.

What is real here
  * ``audio_separator_process.py`` route code and dispatch.
  * The vendored ``stemwerk_core.separator.StemSeparator`` (real ``_get_separator``,
    real ``separate()``, real output mapping, real local-only MDX loader).
  * The Slice 1 catalog and Slice 2/3 WAV validation modules (loaded from disk).
  * soundfile WAV I/O wherever a test needs audio (those tests skip only when
    soundfile is genuinely absent).

What is faked
  * Only the inference engine: a stand-in for ``audio_separator`` whose API
    mirrors 0.23.0/0.24.4 (including ``mdx_params`` being replaced by
    StemSeparator, relative output writes into the working directory, the
    real ``<input>_(<label>)_<model>.wav`` naming and the engine's real
    44.1 kHz stereo output). Any call into the upstream download / load_model
    / UVR-JSON paths fails the test.
  * One optional tier loads the real installed audio-separator MDX class with a
    synthetic ONNX file; it skips unless that runtime is present.

No real model is downloaded or run, and no inference happens.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import sys
import types
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE_SRC = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
SCRIPT = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
VAL_PATH = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_wav_validation.py"
CAT_PATH = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_model_catalog.py"

sys.path.insert(0, str(CORE_SRC))
import stemwerk_core.separator as core  # noqa: E402

MODEL_FILE = "Reverb_HQ_By_FoxJoy.onnx"
MODEL_STEM = "Reverb_HQ_By_FoxJoy"
PINNED_MD5 = "cd5b2989ad863f116c855db1dfe24e39"
PINNED_MODEL_DATA = {
    "compensate": 1.035,
    "mdx_dim_f_set": 3072,
    "mdx_dim_t_set": 9,
    "mdx_n_fft_scale_set": 6144,
    "primary_stem": "Reverb",
}
# audio-separator 0.23.0 / 0.24.4 Separator.__init__ default (read from source).
LIBRARY_MDX_DEFAULTS = {"hop_length": 1024, "segment_size": 256, "overlap": 0.25, "batch_size": 1, "enable_denoise": False}


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load("stemwerk_audio_separator_process_slice3", SCRIPT)
val = _load("stemwerk_wav_validation_slice3", VAL_PATH)
real_catalog = _load("stemwerk_model_catalog_slice3_real", CAT_PATH)


# ===========================================================================
# Catalog: pinned MDX parameters (H1)
# ===========================================================================

def test_pinned_mdx_parameters_are_exactly_the_verified_upstream_values():
    spec = real_catalog.local_mdx_spec("dereverb")
    assert spec["md5"] == PINNED_MD5
    assert spec["model_data"] == PINNED_MODEL_DATA
    assert spec["stem_identities"] == {"reverb": "reverb", "no reverb": "dry"}
    assert spec["engine_output"] == {"samplerate": 44100, "channels": 2}


def test_pinned_spec_is_a_copy_and_unknown_ids_have_none():
    spec = real_catalog.local_mdx_spec("dereverb")
    spec["model_data"]["compensate"] = 99.0
    assert real_catalog.local_mdx_spec("dereverb")["model_data"]["compensate"] == 1.035
    assert real_catalog.local_mdx_spec("vocals_hq") is None
    assert real_catalog.local_mdx_spec("nope") is None
    assert real_catalog.verify_local_mdx_model("/nonexistent", "vocals_hq") == "unsupported"


@pytest.mark.parametrize("size", [10, 5000, 10_240_000, 10_240_001, 10_300_123])
def test_model_md5_matches_uvr_and_audio_separator_method(tmp_path, size):
    # UVR.py get_model_hash / audio-separator Separator.get_model_hash: md5 of the
    # last 10000*1024 bytes, or of the whole file when it is smaller.
    data = (bytes(range(256)) * (size // 256 + 1))[:size]
    path = tmp_path / "m.onnx"
    path.write_bytes(data)
    expected = hashlib.md5(data[-10_240_000:] if size > 10_240_000 else data).hexdigest()
    assert real_catalog.model_md5(str(path)) == expected
    assert core._model_file_md5(path) == expected


# ===========================================================================
# Core: strict spec validation and the local-only loader (H1)
# ===========================================================================

def _good_spec():
    return real_catalog.local_mdx_spec("dereverb")


@pytest.mark.parametrize("mutate", [
    lambda s: s.update(md5="XYZ"),
    lambda s: s.update(md5="CD5B2989AD863F116C855DB1DFE24E39"),
    lambda s: s.update(md5=None),
    lambda s: s["model_data"].pop("compensate"),
    lambda s: s["model_data"].update(extra_key=1),
    lambda s: s["model_data"].update(compensate=float("nan")),
    lambda s: s["model_data"].update(compensate=float("inf")),
    lambda s: s["model_data"].update(compensate=0),
    lambda s: s["model_data"].update(compensate=True),
    lambda s: s["model_data"].update(mdx_dim_f_set=3072.0),
    lambda s: s["model_data"].update(mdx_dim_f_set=-1),
    lambda s: s["model_data"].update(mdx_dim_t_set=40),
    lambda s: s["model_data"].update(primary_stem=""),
    lambda s: s.update(model_data=None),
    lambda s: s.update(stem_identities={}),
    lambda s: s.update(stem_identities={"reverb": ""}),
    lambda s: s.pop("stem_identities"),
])
def test_invalid_local_mdx_specs_fail_closed(mutate):
    spec = _good_spec()
    mutate(spec)
    with pytest.raises(ValueError, match="local_mdx_spec_invalid"):
        core._validate_local_mdx_spec(spec)
    with pytest.raises(ValueError, match="local_mdx_spec_invalid"):
        core.StemSeparator(model=MODEL_FILE, device="cpu", local_mdx_models={MODEL_FILE: spec})


def test_valid_spec_validates_and_default_stemseparator_has_no_local_models():
    md5, data, identities = core._validate_local_mdx_spec(_good_spec())
    assert md5 == PINNED_MD5 and data == PINNED_MODEL_DATA
    assert identities == {"reverb": "reverb", "no reverb": "dry"}
    # Opt-in only: every existing route constructs StemSeparator without it.
    assert core.StemSeparator(model="htdemucs").local_mdx_models == {}


def test_existing_core_stem_mapping_is_unchanged_without_opt_in():
    ident = core._separator_output_stem_identity
    assert ident("Song_(Vocals)_htdemucs.wav") == "vocals"
    assert ident("Song_(Other)_htdemucs.wav") == "other"
    assert ident("drums.wav") == "drums"
    # De-Reverb labels are NOT recognised unless a caller opts in.
    assert ident("Song_(Reverb)_m.wav") is None
    assert ident("Song_(No Reverb)_m.wav") is None
    mapped = core._map_separator_output_files(
        ["Song_(Vocals)_m.wav", "Song_(Reverb)_m.wav"], Path("/out")
    )
    assert list(mapped) == ["vocals"]


_EXTRA = {"reverb": "reverb", "no reverb": "dry"}


@pytest.mark.parametrize("filename,expected", [
    ("Song_(No Reverb)_Reverb_HQ_By_FoxJoy.wav", "dry"),
    ("Song_(Reverb)_Reverb_HQ_By_FoxJoy.wav", "reverb"),
    ("Song_(NO REVERB)_Reverb_HQ_By_FoxJoy.wav", "dry"),
    # Misleading words in the SOURCE name must never influence the identity.
    ("Foundry_(No Reverb)_Reverb_HQ_By_FoxJoy.wav", "dry"),
    ("Foundry_(Reverb)_Reverb_HQ_By_FoxJoy.wav", "reverb"),
    ("Laundry_(Reverb)_Reverb_HQ_By_FoxJoy.wav", "reverb"),
    ("dry take 3_(Reverb)_Reverb_HQ_By_FoxJoy.wav", "reverb"),
    ("My Song (no reverb)_(Reverb)_Reverb_HQ_By_FoxJoy.wav", "reverb"),
    ("Song_(Reverb)_(No Reverb)_Reverb_HQ_By_FoxJoy.wav", "dry"),
    ("Song_(No Reverb)_(Reverb)_Reverb_HQ_By_FoxJoy.wav", "reverb"),
    # Not an exact label -> not an identity (substring matching is gone).
    ("Dryden_(Whatever)_Reverb_HQ_By_FoxJoy.wav", None),
    ("Song_(Reverb Plus)_Reverb_HQ_By_FoxJoy.wav", None),
    ("Song_(Dry)_Reverb_HQ_By_FoxJoy.wav", None),
    ("Reverb_HQ_By_FoxJoy.wav", None),
    ("dry.wav", None),
])
def test_exact_label_identity_not_substring(filename, expected):
    assert core._separator_output_stem_identity(filename, _EXTRA) == expected


def test_mapping_rejects_duplicates_and_missing_required_labels():
    names = ["a_(No Reverb)_m.wav", "a_(Reverb)_m.wav"]
    ok = core._map_separator_output_files(names, Path("/o"), required_stems=("dry", "reverb"), extra_identities=_EXTRA)
    assert sorted(ok) == ["dry", "reverb"]
    with pytest.raises(ValueError, match="Duplicate"):
        core._map_separator_output_files(names + ["b_(Reverb)_m.wav"], Path("/o"), extra_identities=_EXTRA)
    with pytest.raises(RuntimeError, match="Missing required"):
        core._map_separator_output_files(names[:1], Path("/o"), required_stems=("dry", "reverb"), extra_identities=_EXTRA)
    # An unknown third label is dropped by the core; the route's sibling scan catches the file.
    kept = core._map_separator_output_files(names + ["a_(Other)_m.wav"], Path("/o"), required_stems=("dry", "reverb"), extra_identities=_EXTRA)
    assert sorted(kept) == ["dry", "reverb"]


# ===========================================================================
# Fake inference engine mirroring audio-separator 0.23.0 / 0.24.4
# ===========================================================================

class _Plan:
    """Per-test behaviour of the fake MDX engine (defaults = a correct run)."""

    def __init__(self, **kw):
        self.dry_value = 0.2
        self.reverb_value = -0.2
        self.sr = 44100
        self.channels = 2
        self.frame_delta_reverb = 0
        self.truncate_to = None
        self.nan_dry = False
        self.flac_dry = False
        self.skip_reverb = False
        self.third_label = False
        self.extras = []          # names of extra files to create in the working dir
        self.extra_dirs = []
        self.symlink_dry_to = None
        self.hardlink_reverb_from = None
        self.raise_exc = None
        self.__dict__.update(kw)


class _Recorder:
    def __init__(self):
        self.separator_inits = []
        self.mdx_inits = []
        self.forbidden_calls = []
        self.plan = _Plan()


def _install_engine(monkeypatch, tmp_path, plan=None, version="0.23.0"):
    """Install the stand-in audio_separator + stub torch; return a recorder."""
    sf = pytest.importorskip("soundfile")
    rec = _Recorder()
    rec.plan = plan or _Plan()

    class FakeLogger:
        def info(self, *_a, **_k):
            return None

        debug = warning = error = info

    class FakeMDXSeparator:
        def __init__(self, common_config, arch_config):
            rec.mdx_inits.append((dict(common_config), dict(arch_config)))
            assert all(arch_config.get(k) is not None for k in ("hop_length", "segment_size", "overlap")), (
                "MDX arch params must not be None (real MDXSeparator would crash)"
            )
            model_data = common_config["model_data"]
            self.compensate = model_data["compensate"]
            self.dim_f = model_data["mdx_dim_f_set"]
            self.dim_t = 2 ** model_data["mdx_dim_t_set"]
            self.n_fft = model_data["mdx_n_fft_scale_set"]
            self.primary_stem_name = model_data.get("primary_stem", "Vocals")
            self.secondary_stem_name = "No " + self.primary_stem_name   # CommonSeparator.secondary_stem
            self.model_name = common_config["model_name"]
            self.output_format = common_config["output_format"]

        def separate(self, audio_file_path):
            plan = rec.plan
            if plan.raise_exc is not None:
                raise plan.raise_exc
            base = os.path.splitext(os.path.basename(audio_file_path))[0]
            info = sf.info(audio_file_path)
            # Real engine: librosa.load(sr=44100) + mono->stereo; duration preserved.
            n_out = int(round(info.frames * 44100.0 / info.samplerate))
            sr, ch = plan.sr, plan.channels
            if plan.truncate_to is not None:
                n_out = plan.truncate_to

            def block(value, n):
                return np.full((n, ch), value, np.float32)

            names = []
            dry_name = "%s_(%s)_%s.wav" % (base, self.secondary_stem_name, self.model_name)
            rev_name = "%s_(%s)_%s.wav" % (base, self.primary_stem_name, self.model_name)
            dry = block(plan.dry_value, n_out)
            if plan.nan_dry:
                dry[3, 0] = np.nan
            # relative paths: written into the process working directory (real use_soundfile writer)
            if plan.symlink_dry_to is not None:
                os.symlink(plan.symlink_dry_to, dry_name)
            elif plan.flac_dry:
                sf.write(dry_name, dry, sr, format="FLAC")
            elif plan.nan_dry:
                sf.write(dry_name, dry, sr, subtype="FLOAT")      # int16 would clamp the NaN away
            else:
                sf.write(dry_name, dry, sr)
            names.append(dry_name)                      # real MDX writes the secondary stem first
            if not plan.skip_reverb:
                if plan.hardlink_reverb_from is not None:
                    os.link(plan.hardlink_reverb_from, rev_name)
                else:
                    sf.write(rev_name, block(plan.reverb_value, n_out + plan.frame_delta_reverb), sr)
                names.append(rev_name)
            if plan.third_label:
                sf.write("%s_(Other)_%s.wav" % (base, self.model_name), block(0.1, n_out), sr)
                names.append("%s_(Other)_%s.wav" % (base, self.model_name))
            for extra in plan.extras:
                if extra.lower().endswith((".flac", ".mp3")):
                    # soundfile cannot always write mp3; the bytes only need to exist with that extension
                    with open(extra, "wb") as handle:
                        handle.write(b"fake-audio-bytes")
                else:
                    sf.write(extra, block(0.1, 100), sr)
            for d in plan.extra_dirs:
                os.mkdir(d)
            return names

    class FakeSeparator:
        def __init__(self, output_dir=None, output_format="WAV", normalization_threshold=0.9, log_level=10,
                     mdx_params={"hop_length": 1024, "segment_size": 256, "overlap": 0.25, "batch_size": 1, "enable_denoise": False},
                     model_file_dir=None, use_soundfile=False, demucs_params=None, use_directml=False):
            rec.separator_inits.append({"mdx_params": mdx_params, "model_file_dir": model_file_dir, "use_soundfile": use_soundfile})
            self.logger = FakeLogger()
            self.log_level = log_level
            self.output_dir = output_dir
            self.output_format = output_format
            self.output_bitrate = None
            self.normalization_threshold = normalization_threshold
            self.amplification_threshold = 0.6
            self.output_single_stem = None
            self.invert_using_spec = False
            self.sample_rate = 44100
            self.use_soundfile = use_soundfile
            self.model_file_dir = model_file_dir
            self.torch_device = "cpu"
            self.torch_device_cpu = "cpu"
            self.torch_device_mps = None
            self.onnx_execution_provider = ["CPUExecutionProvider"]
            # Real Separator: StemSeparator's mdx_params={"device": ...} REPLACES the defaults.
            self.arch_specific_params = {"MDX": mdx_params}
            self.model_instance = None
            self.model_friendly_name = ""

        # Everything the real library would use to reach the network / UVR JSON:
        def download_model_files(self, name):
            rec.forbidden_calls.append(("download_model_files", name))
            raise AssertionError("download_model_files must never be used for the local-only route")

        def list_supported_model_files(self):
            rec.forbidden_calls.append(("list_supported_model_files",))
            raise AssertionError("list_supported_model_files must never be used")

        def download_file_if_not_exists(self, *a, **k):
            rec.forbidden_calls.append(("download_file_if_not_exists",))
            raise AssertionError("download_file_if_not_exists must never be used")

        def load_model(self, name):
            rec.forbidden_calls.append(("load_model", name))
            self.download_model_files(name)   # what the real load_model does first

        def separate(self, audio_file_path):
            return self.model_instance.separate(audio_file_path)

    arch = types.ModuleType("audio_separator.separator.architectures")
    mdx = types.ModuleType("audio_separator.separator.architectures.mdx_separator")
    mdx.MDXSeparator = FakeMDXSeparator
    arch.mdx_separator = mdx
    sep_pkg = types.ModuleType("audio_separator.separator")
    sep_pkg.Separator = FakeSeparator
    sep_pkg.architectures = arch
    top = types.ModuleType("audio_separator")
    top.separator = sep_pkg
    for name, module in (
        ("audio_separator", top),
        ("audio_separator.separator", sep_pkg),
        ("audio_separator.separator.architectures", arch),
        ("audio_separator.separator.architectures.mdx_separator", mdx),
    ):
        monkeypatch.setitem(sys.modules, name, module)

    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(
        device=lambda name: name, cuda=types.SimpleNamespace(set_device=lambda _i: None)))
    monkeypatch.setattr(core, "select_device", lambda requested: ("cpu", "CPU"))
    monkeypatch.setattr(core, "_pkg_version", lambda name: version if name == "audio-separator" else None)
    monkeypatch.setattr(core, "_patch_audio_separator_soundfile_writer", lambda: None)
    monkeypatch.setattr(core, "_default_model_cache_dir", lambda: str(tmp_path / "models"))
    for key in ("CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "AUDIO_SEPARATOR_MODEL_DIR"):
        monkeypatch.setenv(key, "x")
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")   # exactly what the Lua launchers set
    core._SEPARATOR_CACHE.clear()
    return rec


def _stand_in_model(tmp_path):
    """A stand-in model file plus a catalog whose pinned metadata describes it.

    The real route/catalog code paths run unchanged; only the expected size,
    SHA-256 and MD5 are pointed at the stand-in (the real model is never
    downloaded).
    """
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    data = b"STEMWERK-TEST-STAND-IN-FOR-ONNX-MODEL" * 40
    path = models / MODEL_FILE
    path.write_bytes(data)
    catalog = _load("stemwerk_model_catalog_slice3_standin", CAT_PATH)
    asset = catalog.MODEL_CATALOG["dereverb"]["assets"][0]
    asset["size"] = len(data)
    asset["sha256"] = hashlib.sha256(data).hexdigest()
    catalog.MDX_LOCAL_MODEL_SPECS["dereverb"]["md5"] = catalog.model_md5(str(path))
    return models, path, catalog


def _write_source(path, sr=44100, channels=2, seconds=1.0):
    sf = pytest.importorskip("soundfile")
    rng = np.random.default_rng(1)
    frames = int(round(sr * seconds))
    sf.write(str(path), (0.1 * rng.standard_normal((frames, channels))).astype(np.float32), sr)


class _Env:
    def __init__(self, monkeypatch, tmp_path, plan=None, sr=44100, channels=2, name="Song", seconds=1.0, device=("auto", "cpu", "cpu|CPU")):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.models, self.model_path, self.catalog = _stand_in_model(tmp_path)
        self.rec = _install_engine(monkeypatch, tmp_path, plan)
        self.src = tmp_path / ("%s.wav" % name)
        _write_source(self.src, sr, channels, seconds)
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.device = device
        self.sr, self.channels = sr, channels
        monkeypatch.setattr(mod, "_load_plus_model_catalog", lambda: self.catalog)
        monkeypatch.setattr(mod, "StemSeparator", core.StemSeparator)
        monkeypatch.setattr(mod, "_resolve_normal_runtime_device", lambda d: (str(d), self.device[1], self.device[2], ["cpu"]))
        monkeypatch.setattr(mod, "_resolve_normal_workflow_backend", lambda d: "cpu")
        monkeypatch.setattr(mod, "_configure_mps_runtime_fallback", lambda *a: None)
        monkeypatch.setattr(mod, "_apply_mps_experimental_policy", lambda requested, resolved, model: resolved)
        monkeypatch.setattr(mod, "_emit_runtime_diagnostics", lambda dev: {})
        monkeypatch.setattr(mod, "_enable_torch_weights_only_compat", lambda *a: False)

    def args(self):
        return types.SimpleNamespace(input=str(self.src), output_dir=str(self.out), workflow_mode="dereverb", model="htdemucs", device="auto")

    def run(self, capsys, device_preference="cpu"):
        code = mod._run_dereverb_route(self.args(), self.models, device_preference, None, None)
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def run_dirs(self):
        return sorted(p for p in self.out.iterdir() if p.is_dir() and p.name.startswith("dereverb_"))


def _stdout_json(stdout):
    lines = [line for line in stdout.splitlines() if line.startswith("{")]
    return json.loads(lines[-1]) if lines else None


def _assert_failed_cleanly(env, code, stdout, expect_code=1):
    assert code == expect_code
    assert _stdout_json(stdout) is None, "a failed run must never print a success result"
    for run_dir in env.run_dirs():
        assert not (run_dir / "dry.wav").exists()
        assert not (run_dir / "reverb.wav").exists()


# ===========================================================================
# H1: local-only loading through the REAL core, production env
# ===========================================================================

def test_route_succeeds_with_real_core_under_processing_downloads_disabled(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    assert core._processing_downloads_disabled() is True
    code, out, err = env.run(capsys)
    assert code == 0, err
    final = _stdout_json(out)
    assert sorted(final) == ["dry", "reverb"]
    # Nothing upstream touched the download / catalog / UVR-JSON machinery.
    assert env.rec.forbidden_calls == []
    assert "dereverb_model_loading=local_only_pinned" in err


def test_pinned_parameters_and_library_defaults_reach_the_mdx_class(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    code, _out, err = env.run(capsys)
    assert code == 0, err
    common, arch = env.rec.mdx_inits[0]
    assert common["model_data"] == PINNED_MODEL_DATA
    assert common["model_name"] == MODEL_STEM
    assert common["model_path"] == str(env.model_path)
    assert common["use_soundfile"] is True
    # StemSeparator passes mdx_params={"device": ...}; the loader must restore the
    # library's own defaults instead of handing None to the MDX class.
    assert env.rec.separator_inits[0]["mdx_params"] == {"device": "cpu"}
    assert arch == LIBRARY_MDX_DEFAULTS


def test_root_cause_regression_default_core_cannot_load_mdx_under_production_env(monkeypatch, tmp_path):
    # Negative control: WITHOUT the local-only spec the same engine fails exactly as
    # the reviewed v1 route did (processing_download_blocked), even though the model
    # file exists. This pins the defect this loader fixes.
    env = _Env(monkeypatch, tmp_path)
    sep = core.StemSeparator(model=MODEL_FILE, device="cpu")
    with pytest.raises(RuntimeError, match="processing_download_blocked"):
        sep.separate(env.src, tmp_path / "plain_out")


def test_unsupported_audio_separator_version_fails_closed(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "_pkg_version", lambda name: "0.34.1")
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "local_mdx_unsupported_audio_separator_version:0.34.1" in err
    assert env.rec.mdx_inits == []
    assert env.rec.forbidden_calls == []          # no fallback to the upstream loader


@pytest.mark.parametrize("version", ["0.44.3", "0.25.0", "0.23.0+custom", "", None])
def test_every_other_audio_separator_version_is_refused_by_the_loader(monkeypatch, tmp_path, version):
    env = _Env(monkeypatch, tmp_path)
    monkeypatch.setattr(core, "_pkg_version", lambda name: version)
    fake = types.SimpleNamespace(model_file_dir=str(env.models))
    with pytest.raises(RuntimeError, match="local_mdx_unsupported_audio_separator_version"):
        core._load_local_mdx_asset(fake, MODEL_FILE, env.catalog.local_mdx_spec("dereverb"))


def test_hash_mismatch_at_load_time_fails_closed_without_fallback(monkeypatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    spec = env.catalog.local_mdx_spec("dereverb")
    env.model_path.write_bytes(env.model_path.read_bytes() + b"tampered-after-route-verification")
    sep = core.StemSeparator(model=MODEL_FILE, device="cpu", local_mdx_models={MODEL_FILE: spec})
    with pytest.raises(RuntimeError, match="local_mdx_model_hash_mismatch"):
        sep.separate(env.src, tmp_path / "o")
    assert env.rec.mdx_inits == [] and env.rec.forbidden_calls == []


def test_loader_rejects_symlinked_missing_and_path_like_model_names(monkeypatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    spec = env.catalog.local_mdx_spec("dereverb")
    fake = types.SimpleNamespace(model_file_dir=str(env.models))
    real = env.models / "real.onnx"
    real.write_bytes(env.model_path.read_bytes())
    os.symlink(real, env.models / "linked.onnx")
    for name, exc in (("linked.onnx", "local_mdx_model_missing"), ("absent.onnx", "local_mdx_model_missing"),
                      ("../x.onnx", "local_mdx_invalid_model_name"), ("sub/x.onnx", "local_mdx_invalid_model_name"), ("", "local_mdx_invalid_model_name")):
        with pytest.raises((RuntimeError, ValueError), match=exc):
            core._load_local_mdx_asset(fake, name, spec)


# ===========================================================================
# H2: real output mapping through the real StemSeparator
# ===========================================================================

def test_real_stemseparator_result_contains_both_expected_stems(monkeypatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    spec = env.catalog.local_mdx_spec("dereverb")
    out = tmp_path / "direct_out"
    out.mkdir()
    cwd = os.getcwd()
    os.chdir(out)
    try:
        result = core.StemSeparator(model=MODEL_FILE, device="cpu", local_mdx_models={MODEL_FILE: spec}).separate(
            env.src, out, stems=("dry", "reverb"))
    finally:
        os.chdir(cwd)
    assert sorted(result.stems) == ["dry", "reverb"]
    assert result.stems["dry"].name == "Song_(No Reverb)_Reverb_HQ_By_FoxJoy.wav"
    assert result.stems["reverb"].name == "Song_(Reverb)_Reverb_HQ_By_FoxJoy.wav"


@pytest.mark.parametrize("name", [
    "Song", "Foundry Song", "Laundry", "Dryden", "dry take 3", "My Song (no reverb)", "Reverb Test",
    "Song_(Reverb)", "Song_(No Reverb)", "no_reverb", "DRY", "x (dry) (reverb)",
])
def test_dry_and_reverb_are_mapped_correctly_for_misleading_source_names(monkeypatch, tmp_path, capsys, name):
    sf = pytest.importorskip("soundfile")
    env = _Env(monkeypatch, tmp_path, name=name)
    code, out, err = env.run(capsys)
    assert code == 0, err
    final = _stdout_json(out)
    dry, _ = sf.read(final["dry"])
    reverb, _ = sf.read(final["reverb"])
    assert float(dry.mean()) == pytest.approx(0.2, abs=1e-3), "dry.wav must hold the 'No Reverb' stem"
    assert float(reverb.mean()) == pytest.approx(-0.2, abs=1e-3), "reverb.wav must hold the 'Reverb' stem"


def test_extract_stems_requires_exact_keys_labels_and_distinct_files(tmp_path):
    root = tmp_path
    for n in ("a_(No Reverb)_M.wav", "a_(Reverb)_M.wav", "a_(Other)_M.wav"):
        (root / n).write_bytes(b"x")
    result = lambda stems: types.SimpleNamespace(stems=stems)  # noqa: E731
    good = {"dry": root / "a_(No Reverb)_M.wav", "reverb": root / "a_(Reverb)_M.wav"}
    assert sorted(mod._extract_dereverb_stems(result(good), root, "M")) == ["dry", "reverb"]
    with pytest.raises(RuntimeError, match="dereverb_stems_incomplete"):
        mod._extract_dereverb_stems(result({"dry": good["dry"]}), root, "M")
    with pytest.raises(RuntimeError, match="dereverb_stems_incomplete"):
        mod._extract_dereverb_stems(result({**good, "other": root / "a_(Other)_M.wav"}), root, "M")
    with pytest.raises(ValueError, match="dereverb_unexpected_stem_label"):
        mod._extract_dereverb_stems(result({"dry": good["reverb"], "reverb": good["dry"]}), root, "M")
    with pytest.raises(ValueError, match="dereverb_unexpected_stem_label"):
        mod._extract_dereverb_stems(result({"dry": root / "a_(Other)_M.wav", "reverb": good["reverb"]}), root, "M")
    with pytest.raises(ValueError, match="dereverb_unexpected_stem_label"):
        mod._extract_dereverb_stems(result(good), root, "OtherModel")
    with pytest.raises(FileNotFoundError):
        mod._extract_dereverb_stems(result({"dry": root / "zz_(No Reverb)_M.wav", "reverb": good["reverb"]}), root, "M")
    with pytest.raises(ValueError, match="dereverb_result_invalid"):
        mod._extract_dereverb_stems(types.SimpleNamespace(stems=None), root, "M")


# ===========================================================================
# H3: audio output contract (engine = 44.1 kHz stereo; duration from the source)
# ===========================================================================

@pytest.mark.parametrize("sr,channels", [(44100, 2), (48000, 2), (96000, 2), (44100, 1), (48000, 1), (22050, 2)])
def test_sources_of_any_rate_and_channel_count_succeed_with_engine_format_outputs(monkeypatch, tmp_path, capsys, sr, channels):
    sf = pytest.importorskip("soundfile")
    env = _Env(monkeypatch, tmp_path, sr=sr, channels=channels, seconds=1.5)
    code, out, err = env.run(capsys)
    assert code == 0, err
    final = _stdout_json(out)
    for key in ("dry", "reverb"):
        info = sf.info(final[key])
        assert info.samplerate == 44100 and info.channels == 2 and info.format == "WAV"
        assert info.duration == pytest.approx(1.5, abs=0.01)
    meta = json.loads((Path(final["dry"]).parent / mod.DEREVERB_SOURCE_METADATA_FILENAME).read_text())
    assert meta["source"]["samplerate"] == sr and meta["source"]["channels"] == channels
    assert meta["engine_output"]["samplerate"] == 44100 and meta["engine_output"]["channels"] == 2
    assert meta["resampled_by_engine"] is (sr != 44100)
    assert meta["samplerate_preserved"] is (sr == 44100)
    assert meta["mono_converted_to_stereo"] is (channels == 1)
    assert ("dereverb_resampled_by_engine=%s" % ("yes" if sr != 44100 else "no")) in err


@pytest.mark.parametrize("plan,reason", [
    (dict(sr=22050), "samplerate_mismatch"),
    (dict(sr=48000), "samplerate_mismatch"),
    (dict(channels=1), "channel_count_mismatch"),
    (dict(truncate_to=30000), "duration_mismatch"),
    (dict(truncate_to=44100 + 3000), "duration_mismatch"),
    (dict(frame_delta_reverb=1), "dereverb_frame_count_mismatch"),
    (dict(frame_delta_reverb=-3), "dereverb_frame_count_mismatch"),
    (dict(flac_dry=True), "format_mismatch"),
])
def test_wav_content_validation_is_invoked_by_the_route(monkeypatch, tmp_path, capsys, plan, reason):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(**plan))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert reason in err


def test_nan_output_is_rejected_by_route_level_content_validation(monkeypatch, tmp_path, capsys):
    pytest.importorskip("soundfile")
    env = _Env(monkeypatch, tmp_path, plan=_Plan(nan_dry=True))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "non_finite_samples" in err


def test_legitimately_silent_outputs_are_valid(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(dry_value=0.0, reverb_value=0.0))
    code, out, err = env.run(capsys)
    assert code == 0, err
    assert sorted(_stdout_json(out)) == ["dry", "reverb"]


def test_duration_tolerance_is_tight_and_finite():
    assert 0 <= mod.DEREVERB_DURATION_TOLERANCE_SECONDS <= 0.05
    assert mod.DEREVERB_DURATION_TOLERANCE_FRAC == 0.0
    import math
    assert math.isfinite(mod.DEREVERB_DURATION_TOLERANCE_SECONDS)
    for bad in (float("nan"), float("inf"), -0.1):
        with pytest.raises(ValueError):
            val.validate_wav(__file__, expected_duration=1.0, duration_tolerance_seconds=bad)
        with pytest.raises(ValueError):
            val.validate_wav(__file__, expected_duration=1.0, duration_tolerance_frac=bad)


# ===========================================================================
# C: output safety through the real route call order
# ===========================================================================

def test_run_directory_is_fresh_exclusive_and_user_files_are_untouched(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    (env.out / "dry.wav").write_bytes(b"USER DRY")
    (env.out / "reverb.wav").write_bytes(b"USER REVERB")
    (env.out / "notes.txt").write_text("precious")
    pid = os.getpid()
    (env.out / ("dereverb_%d_1" % pid)).mkdir()
    (env.out / ("dereverb_%d_1" % pid) / "keep.wav").write_bytes(b"EARLIER RUN")
    os.symlink(tmp_path, env.out / ("dereverb_%d_2" % pid))
    code, out, err = env.run(capsys)
    assert code == 0, err
    final = _stdout_json(out)
    run_dir = Path(final["dry"]).parent
    assert run_dir.name == "dereverb_%d_3" % pid and run_dir.parent == env.out.resolve()
    assert (env.out / "dry.wav").read_bytes() == b"USER DRY"
    assert (env.out / "reverb.wav").read_bytes() == b"USER REVERB"
    assert (env.out / "notes.txt").read_text() == "precious"
    assert (env.out / ("dereverb_%d_1" % pid) / "keep.wav").read_bytes() == b"EARLIER RUN"
    assert (env.out / ("dereverb_%d_2" % pid)).is_symlink()


def test_final_set_is_exactly_dry_reverb_and_metadata(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    code, out, err = env.run(capsys)
    assert code == 0, err
    run_dir = Path(_stdout_json(out)["dry"]).parent
    assert sorted(p.name for p in run_dir.iterdir()) == ["dereverb_source_metadata.json", "dry.wav", "reverb.wav"]


@pytest.mark.parametrize("extra", ["extra.wav", "EXTRA.WAV", "Extra.Wav", "extra.flac", ".hidden.wav", "extra.MP3"])
def test_unexpected_audio_siblings_are_rejected_case_insensitively(monkeypatch, tmp_path, capsys, extra):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(extras=[extra]))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "dereverb_unexpected_outputs" in err


def test_unexpected_subdirectory_is_rejected(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(extra_dirs=["nested"]))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "dereverb_unexpected_outputs" in err


def test_third_label_output_is_rejected_not_ignored(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(third_label=True))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "dereverb_unexpected_outputs" in err


def test_symlinked_output_is_rejected_by_route_level_layout_check(monkeypatch, tmp_path, capsys):
    sf = pytest.importorskip("soundfile")
    victim = tmp_path / "USER_FILE.wav"
    sf.write(str(victim), np.full((44100, 2), 0.2, np.float32), 44100)
    before = victim.read_bytes()
    env = _Env(monkeypatch, tmp_path, plan=_Plan(symlink_dry_to=str(victim)))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "dereverb_output_layout_invalid" in err and "not_a_regular_file" in err
    assert victim.read_bytes() == before and victim.exists()


def test_hardlinked_output_is_rejected_by_route_level_layout_check(monkeypatch, tmp_path, capsys):
    sf = pytest.importorskip("soundfile")
    victim = tmp_path / "USER_FILE2.wav"
    sf.write(str(victim), np.full((44100, 2), 0.2, np.float32), 44100)
    before = victim.read_bytes()
    env = _Env(monkeypatch, tmp_path, plan=_Plan(hardlink_reverb_from=str(victim)))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "hardlinked_output" in err
    assert victim.read_bytes() == before and victim.exists()


def test_layout_check_adversarial_matrix(tmp_path):
    sf = pytest.importorskip("soundfile")
    def wav(p, v=0.1):
        sf.write(str(p), np.full((100, 2), v, np.float32), 44100)
    root = tmp_path / "run"; root.mkdir()
    outside = tmp_path / "outside.wav"; wav(outside)
    a, b = root / "a.wav", root / "b.wav"; wav(a); wav(b)
    keys = ("dry", "reverb")
    chk = lambda stems: val.check_output_layout(stems, root, keys, canonical_filenames=False)  # noqa: E731
    assert chk({"dry": str(a), "reverb": str(b)}) is None
    assert "path_outside_output_dir" in chk({"dry": str(outside), "reverb": str(b)})
    assert "path_outside_output_dir" in chk({"dry": str(root / ".." / "outside.wav"), "reverb": str(b)})
    assert "duplicate_output_path" in chk({"dry": str(a), "reverb": str(a)})
    os.symlink(a, root / "alias.wav")
    assert "not_a_regular_file" in chk({"dry": str(a), "reverb": str(root / "alias.wav")})
    os.symlink(outside, root / "toout.wav")
    assert "not_a_regular_file" in chk({"dry": str(root / "toout.wav"), "reverb": str(b)})
    os.symlink(tmp_path, root / "dirlink")
    assert "path_outside_output_dir" in chk({"dry": str(root / "dirlink" / "outside.wav"), "reverb": str(b)})
    os.link(outside, root / "hard.wav")
    assert "hardlinked_output" in chk({"dry": str(a), "reverb": str(root / "hard.wav")})
    assert "output_keys_mismatch" in chk({"dry": str(a)})
    assert "output_keys_mismatch" in chk({"dry": str(a), "reverb": str(b), "x": str(b)})
    assert "unexpected_filename" in val.check_output_layout({"dry": str(a), "reverb": str(b)}, root, keys)
    assert "not_a_regular_file" in chk({"dry": str(root / "missing.wav"), "reverb": str(b)})


def test_find_unexpected_entries_matrix(tmp_path):
    sf = pytest.importorskip("soundfile")
    root = tmp_path / "r"; root.mkdir()
    (root / "ok1.wav").write_bytes(b"x"); (root / "ok2.wav").write_bytes(b"x")
    assert val.find_unexpected_entries(root, {"ok1.wav", "ok2.wav"}) == []
    (root / "notes.txt").write_text("not audio")
    assert val.find_unexpected_entries(root, {"ok1.wav", "ok2.wav"}) == []          # non-audio files are not outputs
    for name in ("A.WAV", "b.Flac", "c.mp3", ".d.wav", "e.AIFF"):
        (root / name).write_bytes(b"x")
    os.mkdir(root / "sub"); os.symlink(tmp_path / "nowhere", root / "dangling")
    assert val.find_unexpected_entries(root, {"ok1.wav", "ok2.wav"}) == sorted(["A.WAV", "b.Flac", "c.mp3", ".d.wav", "e.AIFF", "sub", "dangling"])


def test_failure_preserves_evidence_and_deletes_nothing(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(extras=["extra.wav"]))
    (env.out / "mine.wav").write_bytes(b"USER")
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    run_dir = env.run_dirs()[0]
    kept = sorted(p.name for p in run_dir.iterdir())
    assert "extra.wav" in kept and any("(No Reverb)" in n for n in kept) and any("(Reverb)" in n for n in kept)
    assert (env.out / "mine.wav").read_bytes() == b"USER"
    assert "dereverb_failure_outputs_preserved_for_inspection=yes" in err
    assert "dereverb_failure_run_dir_entries=" in err


def test_incomplete_engine_output_is_never_reported_as_success(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(skip_reverb=True))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "Missing required separator output stem identities: reverb" in err


def test_partial_finalize_is_rolled_back(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    real_rename = os.rename
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("simulated rename failure")
        return real_rename(src, dst)

    monkeypatch.setattr(os, "rename", flaky)
    code, out, err = env.run(capsys)
    monkeypatch.setattr(os, "rename", real_rename)
    _assert_failed_cleanly(env, code, out)
    assert "dereverb_finalize_failed" in err
    names = sorted(p.name for p in env.run_dirs()[0].iterdir())
    assert "dry.wav" not in names and any("(No Reverb)" in n for n in names), "first rename must be rolled back"


def test_finalize_conflict_with_existing_canonical_name_is_rejected(tmp_path):
    sf = pytest.importorskip("soundfile")
    root = tmp_path / "r"; root.mkdir()
    for n in ("a_(No Reverb)_M.wav", "a_(Reverb)_M.wav"):
        sf.write(str(root / n), np.zeros((100, 2), np.float32), 44100)
    os.symlink(tmp_path / "nowhere", root / "dry.wav")            # dangling symlink squatting the canonical name
    source = {"frames": 100, "samplerate": 44100, "channels": 2, "duration": 100 / 44100.0}
    stems = {"dry": str(root / "a_(No Reverb)_M.wav"), "reverb": str(root / "a_(Reverb)_M.wav")}
    with pytest.raises(RuntimeError, match="dereverb_unexpected_outputs|dereverb_finalize_conflict"):
        mod._validate_and_finalize_dereverb_outputs(stems, root, source, {"samplerate": 44100, "channels": 2})


# ===========================================================================
# Model resolution (fail closed, never downloads, never substitutes)
# ===========================================================================

def _assert_no_engine_work(env, code, out, err, reason):
    assert code == 1 and reason in err
    assert _stdout_json(out) is None
    assert env.run_dirs() == [], "no run directory may be created when the model is unusable"
    assert env.rec.separator_inits == [] and env.rec.mdx_inits == [] and env.rec.forbidden_calls == []


def test_missing_model_fails_closed_before_any_engine_work(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    env.model_path.unlink()
    _assert_no_engine_work(env, *env.run(capsys), "dereverb_model_missing")


def test_wrong_size_model_fails_closed(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    env.model_path.write_bytes(env.model_path.read_bytes()[:-1])
    _assert_no_engine_work(env, *env.run(capsys), "dereverb_model_invalid")


def test_wrong_sha256_model_fails_closed(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    data = bytearray(env.model_path.read_bytes()); data[0] ^= 0xFF
    env.model_path.write_bytes(bytes(data))
    _assert_no_engine_work(env, *env.run(capsys), "dereverb_model_invalid")


def test_md5_binding_mismatch_fails_closed_even_when_size_and_sha_match(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    env.catalog.MDX_LOCAL_MODEL_SPECS["dereverb"]["md5"] = "0" * 32
    _assert_no_engine_work(env, *env.run(capsys), "dereverb_model_hash_mismatch")


def test_unresolved_logical_id_and_missing_local_spec_fail_closed(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    env.catalog.resolve_model_identity = lambda name: {"resolved": False}
    _assert_no_engine_work(env, *env.run(capsys), "dereverb_model_unresolved")
    second = tmp_path / "second"
    second.mkdir()
    env2 = _Env(monkeypatch, second)
    env2.catalog.local_mdx_spec = lambda logical_id: None
    _assert_no_engine_work(env2, *env2.run(capsys), "dereverb_model_unresolved:no_local_mdx_spec")


def test_model_resolution_runs_before_device_probing(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    env.model_path.unlink()
    monkeypatch.setattr(mod, "_resolve_normal_runtime_device", lambda d: (_ for _ in ()).throw(AssertionError("device probed first")))
    code, out, err = env.run(capsys)
    assert code == 1 and "dereverb_model_missing" in err


def test_unreadable_source_fails_closed(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    env.src.write_bytes(b"not audio")
    _assert_no_engine_work(env, *env.run(capsys), "dereverb_source_unreadable")


# ===========================================================================
# M2: device policy parity with the Normal workflow
# ===========================================================================

@pytest.mark.parametrize("requested", ["directml", "cuda:0", "cuda:1", "mps", "rocm"])
def test_explicit_unavailable_accelerator_is_rejected_like_normal_stems(monkeypatch, tmp_path, capsys, requested):
    env = _Env(monkeypatch, tmp_path, device=(requested, "cpu", "cpu|CPU"))
    code, out, err = env.run(capsys, device_preference=requested)
    assert code == 2
    assert "normal_workflow_backend_fallback_reason=live_runtime_cpu_only" in err
    assert "Runtime device fallback blocked" in err
    assert _stdout_json(out) is None
    assert env.run_dirs() == [] and env.rec.separator_inits == []
    assert mod._is_unexpected_cpu_downgrade(requested, "cpu") is True   # the very guard the Normal route uses


@pytest.mark.parametrize("requested", ["cpu", "auto", ""])
def test_cpu_and_automatic_fallback_remain_supported(monkeypatch, tmp_path, capsys, requested):
    env = _Env(monkeypatch, tmp_path, device=(requested or "auto", "cpu", "cpu|CPU"))
    code, out, err = env.run(capsys, device_preference=requested)
    assert code == 0, err
    assert "device=cpu" in err and "normal_workflow_backend_preview_device=cpu" in err


def test_available_accelerator_is_passed_through_unchanged(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, device=("cuda:0", "cuda:0", "cuda:0|NVIDIA"))
    seen = {}
    real = core.StemSeparator

    class Spy(real):
        def __init__(self, *a, **k):
            seen.update(k)
            super().__init__(*a, **k)

    monkeypatch.setattr(mod, "StemSeparator", Spy)
    code, out, err = env.run(capsys, device_preference="cuda:0")
    assert code == 0, err
    assert seen["device"] == "cuda:0" and seen["model"] == MODEL_FILE and list(seen["local_mdx_models"]) == [MODEL_FILE]


def test_runtime_evidence_and_failure_classification_are_emitted(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(raise_exc=RuntimeError("CUDA error: no kernel image is available for execution on the device")))
    code, out, err = env.run(capsys, device_preference="cpu")
    _assert_failed_cleanly(env, code, out)
    # Final runtime evidence (from the real core) is emitted even though separation failed ...
    assert "runtime_selected=cpu" in err and "backend_runtime=cpu" in err
    # ... and the Normal workflow's failure classifier ran on the exception.
    assert "STEMWERK_CUDA_RUNTIME_FAILURE" in err
    assert "ERROR:" in err and "dereverb_failure_run_dir=" in err


# ===========================================================================
# Inference failure and cancellation
# ===========================================================================

def test_inference_failure_never_reports_success(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(raise_exc=RuntimeError("mocked inference failure")))
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out)
    assert "mocked inference failure" in err


def test_cancellation_is_not_success_and_preserves_the_run_directory(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path, plan=_Plan(raise_exc=KeyboardInterrupt()))
    (env.out / "mine.wav").write_bytes(b"USER")
    code, out, err = env.run(capsys)
    _assert_failed_cleanly(env, code, out, expect_code=130)
    assert "dereverb_cancelled=yes" in err
    assert (env.out / "mine.wav").read_bytes() == b"USER"


def test_progress_is_forwarded_with_the_dereverb_prefix(monkeypatch, tmp_path, capsys):
    env = _Env(monkeypatch, tmp_path)
    code, out, err = env.run(capsys)
    assert code == 0, err
    assert any(line.startswith("PROGRESS:") and "De-Reverb:" in line for line in out.splitlines())


# ===========================================================================
# Dispatch: new route reachable from the CLI; unsupported / existing modes
# ===========================================================================

class _Stop(Exception):
    pass


def _drive_main(monkeypatch, tmp_path, workflow_mode):
    src = tmp_path / "in.wav"
    src.write_bytes(b"RIFF")
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["audio_separator_process.py", str(src), str(out), "--workflow-mode", workflow_mode, "--device", "cpu"])
    calls = {"dereverb": 0}
    monkeypatch.setattr(mod, "_setup_reaper_io", lambda d: None)
    monkeypatch.setattr(mod, "_write_worker_context", lambda d: None)
    monkeypatch.setattr(mod, "_configure_ffmpeg_runtime", lambda: (None, None, None))
    monkeypatch.setattr(mod, "_configure_model_cache_runtime", lambda: tmp_path / "models")
    monkeypatch.setattr(mod, "_require_core", lambda: None)
    monkeypatch.setattr(mod, "_emit_source_contamination_diagnostics", lambda: None)
    monkeypatch.setattr(mod, "_run_dereverb_route", lambda *a, **k: calls.__setitem__("dereverb", calls["dereverb"] + 1) or 0)
    monkeypatch.setattr(mod, "_resolve_normal_runtime_device", lambda d: (_ for _ in ()).throw(_Stop()))
    return calls


@pytest.mark.parametrize("mode", ["dereverb", "DEREVERB", " dereverb "])
def test_dereverb_mode_is_dispatched_from_the_command_line(monkeypatch, tmp_path, mode):
    calls = _drive_main(monkeypatch, tmp_path, mode)
    assert mod.main() == 0
    assert calls["dereverb"] == 1


def test_vocal_dereverb_dispatches_to_its_own_route(monkeypatch, tmp_path):
    calls = _drive_main(monkeypatch, tmp_path, "vocal_dereverb")

    def combined(args):
        assert args.device == "cpu"
        calls["combined"] = True
        return 0

    monkeypatch.setattr(mod, "_run_vocal_dereverb_route", combined)
    assert mod.main() == 0
    assert calls == {"dereverb": 0, "combined": True}


@pytest.mark.parametrize("mode", ["", "stems", "drumkit", "dks_direct", "extract_dks", "karaoke"])
def test_other_workflow_modes_never_reach_the_dereverb_route(monkeypatch, tmp_path, mode):
    calls = _drive_main(monkeypatch, tmp_path, mode)
    try:
        mod.main()
    except _Stop:
        pass       # reached the Normal route's device resolution
    except Exception:
        pass       # DKS-family modes fail on their own prerequisites; irrelevant here
    assert calls["dereverb"] == 0


def test_mode_helpers_are_exact():
    assert mod._is_dereverb_mode("dereverb") and not mod._is_dereverb_mode("vocal_dereverb")
    assert mod._is_vocal_dereverb_mode("vocal_dereverb") and not mod._is_vocal_dereverb_mode("dereverb")
    for other in ("", None, "stems", "dereverb2", "de-reverb"):
        assert not mod._is_dereverb_mode(other) and not mod._is_vocal_dereverb_mode(other)


# ===========================================================================
# Static call-order guards (route calls the validators, in this order)
# ===========================================================================

def test_route_calls_layout_then_siblings_then_content_then_parity_then_rename():
    import inspect
    src = inspect.getsource(mod._validate_and_finalize_dereverb_outputs)
    order = [src.index(token) for token in ("check_output_layout(stems", "find_unexpected_entries(", "validate_wav(", "frame_count_mismatch", "os.rename(")]
    assert order == sorted(order)
    route = inspect.getsource(mod._run_dereverb_route)
    assert route.index("_resolve_dereverb_model(") < route.index("_resolve_normal_runtime_device(") < route.index("_fresh_dereverb_output_dir(")
    assert route.index("_extract_dereverb_stems(") < route.index("_validate_and_finalize_dereverb_outputs(") < route.index("print(json.dumps(final))")


def test_validation_module_has_no_network_or_download_code():
    src = VAL_PATH.read_text(encoding="utf-8")
    for banned in ("urllib", "requests", "socket", "http.client", "urlopen"):
        assert banned not in src


# ===========================================================================
# Packaging: the route's runtime modules ship in every installed layout
# ===========================================================================

def test_runtime_modules_loaded_by_the_route_are_packaged_for_windows_and_macos():
    iss = (ROOT / "installer" / "windows" / "STEMwerk_Windows_Payload.iss").read_text(encoding="utf-8")
    mac = (ROOT / "installer" / "macos" / "payload-manifest.txt").read_text(encoding="utf-8")
    for module in ("stemwerk_model_catalog.py", "stemwerk_wav_validation.py"):
        assert module in iss and module in mac
    assert "scripts/reaper/" in (ROOT / "installer" / "linux" / "stage_payload.sh").read_text(encoding="utf-8")
    # The route resolves them next to itself (<scripts>/_internal), valid in all layouts.
    for module in ("stemwerk_model_catalog.py", "stemwerk_wav_validation.py"):
        assert (SCRIPT.parent / "_internal" / module).is_file()


def test_reapack_index_ships_processing_support_modules():
    index = ET.parse(ROOT / "index.xml")
    sources = {source.get("file") for source in index.findall(".//source")}
    assert {
        "../_internal/stemwerk_model_catalog.py",
        "../_internal/stemwerk_wav_validation.py",
    } <= sources


# ===========================================================================
# Optional real-runtime tier: REAL audio-separator MDX class, synthetic ONNX
# ===========================================================================

def _real_runtime_available():
    try:
        import audio_separator.separator.architectures.mdx_separator  # noqa: F401
        import onnx  # noqa: F401
        import onnx2torch  # noqa: F401
        import torch  # noqa: F401
    except Exception:
        return False
    return core._pkg_version("audio-separator") in core._LOCAL_MDX_AUDIO_SEPARATOR_VERSIONS


@pytest.mark.skipif(not _real_runtime_available(), reason="real audio-separator 0.23.0/0.24.4 + onnx + onnx2torch + torch required")
@pytest.mark.parametrize("route", ["cpu", "gpu-writable", "gpu-read-only", "gpu-corrupt"])
def test_real_audio_separator_loads_pinned_mdx_locally_with_network_blocked(monkeypatch, tmp_path, route):
    """No fakes for audio-separator: real Separator + real MDXSeparator.__init__.

    A tiny synthetic ONNX file stands in for the model (its MD5 is injected into
    the spec). The load happens under STEMWERK_PROCESSING_MAY_DOWNLOAD=no with
    every network entry point forbidden. No audio is separated.
    """
    import onnx
    import torch
    from google.protobuf.message import DecodeError
    from onnx import TensorProto, helper

    models = tmp_path / "models"
    models.mkdir()
    node = helper.make_node("Identity", ["input"], ["output"])
    graph = helper.make_graph(
        [node], "g",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 4, 3072, 512])],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 4, 3072, 512])],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    path = models / MODEL_FILE
    onnx.save(model, str(path))
    if route == "gpu-corrupt":
        path.write_bytes(b"\x80")  # Truncated protobuf varint.
    spec = real_catalog.local_mdx_spec("dereverb")
    spec["md5"] = real_catalog.model_md5(str(path))

    import socket

    def no_network(*a, **k):
        raise AssertionError("network access attempted during local-only load")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    try:
        import requests
        monkeypatch.setattr(requests, "get", no_network)
        monkeypatch.setattr(requests.Session, "request", no_network)
    except Exception:
        pass
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(models))
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    monkeypatch.setattr(core, "_default_model_cache_dir", lambda: str(models))
    # Isolation: the Slice 2 writer installer would otherwise patch the REAL
    # CommonSeparator class and leave module-level state behind for other tests.
    monkeypatch.setattr(core, "_patch_audio_separator_soundfile_writer", lambda: None)
    core._SEPARATOR_CACHE.clear()

    sep = core.StemSeparator(model=MODEL_FILE, device="cpu", local_mdx_models={MODEL_FILE: spec})
    # Exercise the LocalGpuMDX constructor and real conversion on CI without a GPU.
    # CUDA placement itself is measured in the separate physical model-load rehearsal.
    gpu_device = None if route == "cpu" else torch.device("cpu")
    separator, created, _device, _dml = sep._get_separator(MODEL_FILE, "cpu", False, gpu_device=gpu_device)
    assert created
    if route == "gpu-corrupt":
        with pytest.raises(DecodeError):
            core._load_local_mdx_asset(separator, MODEL_FILE, spec, gpu_device=gpu_device)
        assert separator.model_instance is None
        return

    if route == "gpu-read-only":
        if os.name == "nt" or os.geteuid() == 0:
            pytest.skip("directory permissions require an unprivileged POSIX user")
        models.chmod(0o500)
        try:
            with pytest.raises(PermissionError):
                (models / "write-probe").touch()
            core._load_local_mdx_asset(separator, MODEL_FILE, spec, gpu_device=gpu_device)
        finally:
            models.chmod(0o700)
    else:
        core._load_local_mdx_asset(separator, MODEL_FILE, spec, gpu_device=gpu_device)
    assert set(models.iterdir()) == {path}
    inst = separator.model_instance
    if gpu_device is None:
        assert type(inst).__name__ == "MDXSeparator"
    else:
        assert type(inst).__name__ == "LocalGpuMDX"
        assert isinstance(inst.model_run, torch.fx.GraphModule) and not inst.model_run.training
    assert (inst.compensate, inst.dim_f, inst.dim_t, inst.n_fft) == (1.035, 3072, 512, 6144)
    assert inst.primary_stem_name == "Reverb" and inst.secondary_stem_name == "No Reverb"
    assert (inst.hop_length, inst.segment_size, inst.overlap, inst.batch_size, inst.enable_denoise) == (
        LIBRARY_MDX_DEFAULTS["hop_length"], LIBRARY_MDX_DEFAULTS["segment_size"], LIBRARY_MDX_DEFAULTS["overlap"],
        LIBRARY_MDX_DEFAULTS["batch_size"], LIBRARY_MDX_DEFAULTS["enable_denoise"])
    assert inst.model_name == MODEL_STEM
    # The REAL engine's own stem names, run through the real mapping.
    names = ["Song_(%s)_%s.wav" % (inst.secondary_stem_name, inst.model_name),
             "Song_(%s)_%s.wav" % (inst.primary_stem_name, inst.model_name)]
    mapped = core._map_separator_output_files(names, Path("/o"), required_stems=("dry", "reverb"),
                                              extra_identities=core._validate_local_mdx_spec(spec)[2])
    assert sorted(mapped) == ["dry", "reverb"]
    core._SEPARATOR_CACHE.clear()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
