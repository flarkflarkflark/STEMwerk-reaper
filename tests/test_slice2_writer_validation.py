"""Slice 2 regression tests: soundfile writer correction + WAV validation.

Two tiers:
  * Hermetic tier (always runs): the writer and validation logic run against
    a monkeypatched fake ``soundfile`` module, so no libsndfile is required.
  * Real-WAV tier (skips only when soundfile is genuinely unavailable):
    actual soundfile round-trips for frame/channel/order/rate/subtype and
    corrupt/truncated/NaN/Inf/duration/silence cases.

The writer-patch tests exercise the version-aware installer: only the
allowlisted audio-separator versions whose writer body matches the
known-defective signature are patched; unknown/newer versions and modified
builds keep their upstream writer.
"""

from __future__ import annotations

import importlib.util
import inspect as pyinspect
import sys
import types
import warnings
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE_SRC = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
VAL_PATH = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_wav_validation.py"

sys.path.insert(0, str(CORE_SRC))
import stemwerk_core.separator as sepmod  # noqa: E402


def _load_validation_module():
    spec = importlib.util.spec_from_file_location("stemwerk_wav_validation_slice2", VAL_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


val = _load_validation_module()


# ---------------------------------------------------------------------------
# Fake soundfile / fake audio-separator infrastructure (hermetic)
# ---------------------------------------------------------------------------

class FakeInfo:
    def __init__(self, frames, samplerate, channels):
        self.frames, self.samplerate, self.channels = frames, samplerate, channels


class FakeSoundFile:
    def __init__(self, path, blocks):
        self.path = path
        self._blocks = list(blocks)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, _n, dtype="float32", always_2d=True):
        if not self._blocks:
            return np.zeros((0, 2), dtype=np.float32)
        return self._blocks.pop(0)


def install_fake_soundfile(monkeypatch, info=None, blocks=(), info_raises=None, on_write=None):
    fake = types.ModuleType("soundfile")
    fake.info = (lambda _path: (_ for _ in ()).throw(info_raises)) if info_raises is not None \
        else (lambda _path: info)
    fake.SoundFile = lambda path: FakeSoundFile(path, blocks)
    def write(path, data, samplerate, **kwargs):
        fake.last_write_kwargs = dict(kwargs)
        return on_write(path, data, samplerate) if on_write else None
    fake.write = write
    monkeypatch.setitem(sys.modules, "soundfile", fake)
    return fake


def make_defective_common_separator():
    """Fresh class mirroring the genuine 0.23.0/0.24.4 upstream writer
    (defect markers only). Fresh per test so a patched class cannot leak
    into later assertions."""
    class DefectiveCommonSeparator:
        sample_rate = 44100

        def write_audio_soundfile(self, stem_path, stem_source):
            if stem_source.shape[1] == 2:
                if stem_source.flags["F_CONTIGUOUS"]:
                    stem_source = np.ascontiguousarray(stem_source)
                else:
                    stereo_interleaved = np.empty((2 * stem_source.shape[0],), dtype=np.int16)
                    stereo_interleaved[0::2] = stem_source[:, 0]
                    stereo_interleaved[1::2] = stem_source[:, 1]
                    stem_source = stereo_interleaved
            import soundfile as sf
            sf.write(stem_path, stem_source, self.sample_rate)

    return DefectiveCommonSeparator


def make_modern_common_separator():
    """Fresh class mirroring newer upstream writers (0.34.1+): normalization,
    near-silent handling and output_dir handling must be preserved, never
    overridden."""
    class ModernCommonSeparator:
        sample_rate = 44100
        normalization_threshold = 0.9
        amplification_threshold = 0.0
        output_dir = None

        def write_audio_soundfile(self, stem_path, stem_source):
            stem_source = _normalize_wave(stem_source, max_peak=self.normalization_threshold,
                                          min_peak=self.amplification_threshold)
            if np.max(np.abs(stem_source)) < 1e-6:
                return
            if self.output_dir:
                stem_path = _join_path(self.output_dir, stem_path)
            import soundfile as sf
            sf.write(stem_path, stem_source, self.sample_rate, subtype="PCM_24")

    return ModernCommonSeparator


def _normalize_wave(wave, max_peak, min_peak):  # stand-in referenced above
    return wave


def _join_path(directory, name):  # stand-in referenced above
    return directory + "/" + name


def _install_fake_audio_separator(monkeypatch, common_separator_cls):
    pkg = types.ModuleType("audio_separator")
    sub = types.ModuleType("audio_separator.separator")
    cs = types.ModuleType("audio_separator.separator.common_separator")
    cs.CommonSeparator = common_separator_cls
    for name, mod in (("audio_separator", pkg),
                      ("audio_separator.separator", sub),
                      ("audio_separator.separator.common_separator", cs)):
        monkeypatch.setitem(sys.modules, name, mod)


def _remove_fake_audio_separator(monkeypatch):
    for name in ("audio_separator", "audio_separator.separator",
                 "audio_separator.separator.common_separator"):
        monkeypatch.delitem(sys.modules, name, raising=False)


def _reset_patch_state(monkeypatch):
    monkeypatch.setattr(sepmod, "_WRITER_PATCH_APPLIED", False)
    monkeypatch.setattr(sepmod, "_WRITER_PATCH_STATUS",
                        {"state": "not_evaluated", "version": "", "detail": ""})


def _fake_pkg_version(monkeypatch, version):
    monkeypatch.setattr(sepmod, "_pkg_version", lambda _name: version)


class FakeWriterTarget:
    sample_rate = 44100


# ---------------------------------------------------------------------------
# A. Writer correction (layout safety)
# ---------------------------------------------------------------------------

def test_writer_mono_preserves_frames_and_channels(monkeypatch, tmp_path):
    recorded = {}

    def on_write(_path, data, samplerate):
        recorded["data"], recorded["sr"] = np.asarray(data), samplerate

    install_fake_soundfile(monkeypatch, on_write=on_write)
    src = np.linspace(-1.0, 1.0, 1000, dtype=np.float32)
    sepmod._write_audio_soundfile_fixed(FakeWriterTarget(), tmp_path / "mono.wav", src)
    assert recorded["data"].shape == (1000,)
    assert recorded["sr"] == 44100


def test_writer_stereo_preserves_frames_and_channels(monkeypatch, tmp_path):
    recorded = {}

    def on_write(_path, data, samplerate):
        recorded["data"], recorded["sr"] = np.asarray(data), samplerate

    install_fake_soundfile(monkeypatch, on_write=on_write)
    src = np.zeros((1000, 2), dtype=np.float32)
    src[:, 0] = 1.0
    src[:, 1] = -1.0
    sepmod._write_audio_soundfile_fixed(FakeWriterTarget(), tmp_path / "stereo.wav", src)
    assert recorded["data"].shape == (1000, 2)
    assert recorded["sr"] == 44100


def test_writer_never_flattens_stereo_into_doubled_mono(monkeypatch, tmp_path):
    recorded = {}

    def on_write(_path, data, samplerate):
        recorded["data"] = np.asarray(data)

    install_fake_soundfile(monkeypatch, on_write=on_write)
    src = np.zeros((1000, 2), dtype=np.float32)
    src[:, 0] = 0.25
    src[:, 1] = -0.75
    sepmod._write_audio_soundfile_fixed(FakeWriterTarget(), tmp_path / "stereo.wav", src)
    data = recorded["data"]
    assert data.ndim == 2
    assert data.shape == (1000, 2)
    assert data[0, 0] == 0.25 and data[0, 1] == -0.75


def test_writer_fortran_layout_is_made_contiguous(monkeypatch, tmp_path):
    recorded = {}

    def on_write(_path, data, samplerate):
        recorded["data"] = np.asarray(data)

    install_fake_soundfile(monkeypatch, on_write=on_write)
    src = np.asfortranarray(np.arange(1024, dtype=np.float32).reshape(512, 2))
    sepmod._write_audio_soundfile_fixed(FakeWriterTarget(), tmp_path / "f.wav", src)
    data = recorded["data"]
    assert data.flags["C_CONTIGUOUS"]
    np.testing.assert_array_equal(data, np.asarray(src))


def test_writer_preserves_sample_rate(monkeypatch, tmp_path):
    recorded = {}

    def on_write(_path, data, samplerate):
        recorded["sr"] = samplerate

    install_fake_soundfile(monkeypatch, on_write=on_write)
    target = FakeWriterTarget()
    target.sample_rate = 48000
    sepmod._write_audio_soundfile_fixed(target, tmp_path / "x.wav", np.zeros((10, 2), np.float32))
    assert recorded["sr"] == 48000


@pytest.mark.parametrize("bad", [
    np.zeros((0,), np.float32),
    np.zeros((0, 2), np.float32),
    np.zeros((4, 3), np.float32),
    np.zeros((2, 2, 2), np.float32),
    np.float32(0.5),
])
def test_writer_rejects_malformed_layouts(monkeypatch, tmp_path, bad):
    install_fake_soundfile(monkeypatch, on_write=lambda *a: None)
    with pytest.raises(ValueError):
        sepmod._write_audio_soundfile_fixed(FakeWriterTarget(), tmp_path / "bad.wav", bad)


def test_writer_supports_one_channel_2d_layout(monkeypatch, tmp_path):
    recorded = {}

    def on_write(_path, data, samplerate):
        recorded["data"] = np.asarray(data)

    install_fake_soundfile(monkeypatch, on_write=on_write)
    src = np.zeros((500, 1), dtype=np.float32)
    sepmod._write_audio_soundfile_fixed(FakeWriterTarget(), tmp_path / "mono2d.wav", src)
    assert recorded["data"].shape == (500, 1)


# ---------------------------------------------------------------------------
# B. Version-aware writer patch installation
# ---------------------------------------------------------------------------

def test_patch_applied_for_allowlisted_defective_version(monkeypatch):
    cls = make_defective_common_separator()
    _install_fake_audio_separator(monkeypatch, cls)
    _reset_patch_state(monkeypatch)
    _fake_pkg_version(monkeypatch, "0.24.4")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        sepmod._patch_audio_separator_soundfile_writer()
    assert cls.write_audio_soundfile is sepmod._write_audio_soundfile_fixed
    assert sepmod._WRITER_PATCH_APPLIED is True
    status = sepmod._soundfile_writer_patch_status()
    assert status["state"] == "applied" and status["version"] == "0.24.4"
    assert any("installed layout-safe" in str(w.message) for w in caught)
    # idempotent: a second call leaves the same bound method installed
    sepmod._patch_audio_separator_soundfile_writer()
    assert cls.write_audio_soundfile is sepmod._write_audio_soundfile_fixed


def test_patch_skipped_for_unsupported_version(monkeypatch):
    cls = make_defective_common_separator()
    _install_fake_audio_separator(monkeypatch, cls)
    _reset_patch_state(monkeypatch)
    _fake_pkg_version(monkeypatch, "0.34.1")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        sepmod._patch_audio_separator_soundfile_writer()
    assert cls.write_audio_soundfile is not sepmod._write_audio_soundfile_fixed
    assert sepmod._WRITER_PATCH_APPLIED is False
    status = sepmod._soundfile_writer_patch_status()
    assert status["state"] == "skipped_unsupported_version"
    assert any("not applied for audio-separator 0.34.1" in str(w.message) for w in caught)


def test_patch_skipped_on_signature_mismatch(monkeypatch):
    # Allowlisted version but a writer body that does NOT match the
    # known-defective implementation (e.g. modified in-place build) keeps
    # its upstream writer.
    cls = make_modern_common_separator()
    _install_fake_audio_separator(monkeypatch, cls)
    _reset_patch_state(monkeypatch)
    _fake_pkg_version(monkeypatch, "0.24.4")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        sepmod._patch_audio_separator_soundfile_writer()
    assert cls.write_audio_soundfile is not sepmod._write_audio_soundfile_fixed
    status = sepmod._soundfile_writer_patch_status()
    assert status["state"] == "skipped_signature_mismatch"
    assert any("does not match the known-defective" in str(w.message) for w in caught)


def test_patch_retries_while_audio_separator_unavailable(monkeypatch):
    _remove_fake_audio_separator(monkeypatch)
    _reset_patch_state(monkeypatch)
    _fake_pkg_version(monkeypatch, None)
    sepmod._patch_audio_separator_soundfile_writer()
    assert sepmod._WRITER_PATCH_APPLIED is False
    assert sepmod._soundfile_writer_patch_status()["state"] == "not_evaluated"


def test_get_separator_installs_writer_patch():
    # L2 regression guard: fails if the patch-installation call is removed
    # from _get_separator().
    src = pyinspect.getsource(sepmod.StemSeparator._get_separator)
    assert "_patch_audio_separator_soundfile_writer()" in src


def test_patch_status_starts_not_evaluated():
    assert sepmod._soundfile_writer_patch_status()["state"] == "not_evaluated"


# ---------------------------------------------------------------------------
# C. WAV validation
# ---------------------------------------------------------------------------

def _make_wav_file(tmp_path, name="out.wav"):
    p = tmp_path / name
    p.write_bytes(b"stub-wav-bytes")
    return p


def test_validate_wav_ok(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2),
                           blocks=[np.zeros((100, 2), np.float32)])
    r = val.validate_wav(str(p))
    assert r.ok and r.reason == val.OK_REASON
    assert (r.frames, r.samplerate, r.channels) == (44100, 44100, 2)
    assert abs(r.duration - 1.0) < 1e-9


def test_validate_wav_missing_file(tmp_path):
    r = val.validate_wav(str(tmp_path / "absent.wav"))
    assert not r.ok and "missing_file" in r.reason


def test_validate_wav_unreadable_garbage(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info_raises=OSError("bad header"))
    r = val.validate_wav(str(p))
    assert not r.ok and "unreadable_wav" in r.reason


def test_validate_wav_empty_wav(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(0, 44100, 2))
    r = val.validate_wav(str(p))
    assert not r.ok and "empty_wav" in r.reason


def test_validate_wav_samplerate_mismatch(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2))
    r = val.validate_wav(str(p), expected_samplerate=48000)
    assert not r.ok and "samplerate_mismatch" in r.reason


def test_validate_wav_channel_count_mismatch(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2))
    r = val.validate_wav(str(p), expected_channels=1)
    assert not r.ok and "channel_count_mismatch" in r.reason


def test_validate_wav_duration_mismatch(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2))
    r = val.validate_wav(str(p), expected_duration=2.0)
    assert not r.ok and "duration_mismatch" in r.reason


def test_validate_wav_duration_within_tolerance(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2),
                           blocks=[np.zeros((100, 2), np.float32)])
    r = val.validate_wav(str(p), expected_duration=1.2)
    assert r.ok, r.reason


def test_validate_wav_none_duration_means_no_check(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2),
                           blocks=[np.zeros((100, 2), np.float32)])
    r = val.validate_wav(str(p), expected_duration=None)
    assert r.ok, r.reason


@pytest.mark.parametrize("bad_duration", [
    0, -1, 0.0, float("nan"), float("inf"), -float("inf"), "abc", [], object(),
])
def test_validate_wav_rejects_invalid_expected_duration(tmp_path, bad_duration):
    # L4 fail-closed: a requested duration check must never be silently
    # skipped, regardless of the file state (the file exists here).
    p = _make_wav_file(tmp_path)
    with pytest.raises(ValueError):
        val.validate_wav(str(p), expected_duration=bad_duration)


@pytest.mark.parametrize("bad_value", [np.nan, np.inf, -np.inf])
def test_validate_wav_rejects_non_finite_samples(monkeypatch, tmp_path, bad_value):
    p = _make_wav_file(tmp_path)
    block = np.zeros((64, 2), dtype=np.float32)
    block[0, 0] = bad_value
    install_fake_soundfile(monkeypatch, info=FakeInfo(64, 44100, 2), blocks=[block])
    r = val.validate_wav(str(p))
    assert not r.ok and "non_finite_samples" in r.reason


def test_validate_wav_silence_is_valid(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path)
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2),
                           blocks=[np.zeros((100, 2), np.float32)])
    r = val.validate_wav(str(p))
    assert r.ok, r.reason


def test_validate_output_set_key_contract(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path, "dry.wav")
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2),
                           blocks=[np.zeros((100, 2), np.float32)])
    r = val.validate_output_set({"dry": str(p)}, ("dry", "reverb"))
    assert not r.ok and "output_keys_mismatch" in r.reason


def test_validate_output_set_canonical_filename(monkeypatch, tmp_path):
    p = _make_wav_file(tmp_path, "wrong.wav")
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2),
                           blocks=[np.zeros((100, 2), np.float32)])
    r = val.validate_output_set({"dry": str(p), "reverb": str(p)}, ("dry", "reverb"))
    assert not r.ok and "unexpected_filename" in r.reason


def test_validate_output_set_ok(monkeypatch, tmp_path):
    a = _make_wav_file(tmp_path, "dry.wav")
    b = _make_wav_file(tmp_path, "reverb.wav")
    install_fake_soundfile(monkeypatch, info=FakeInfo(44100, 44100, 2),
                           blocks=[np.zeros((100, 2), np.float32)])
    r = val.validate_output_set({"dry": str(a), "reverb": str(b)}, ("dry", "reverb"))
    assert r.ok, r.reason


# ---------------------------------------------------------------------------
# D. Existing API compatibility
# ---------------------------------------------------------------------------

def test_existing_stemwerk_core_api_intact():
    assert hasattr(sepmod, "StemSeparator")
    assert hasattr(sepmod, "_disable_separator_downloads")
    assert hasattr(sepmod, "SeparationResult")
    assert callable(getattr(sepmod.StemSeparator, "_get_separator"))
    assert callable(getattr(sepmod.StemSeparator, "separate"))


def test_slice2_module_in_packaging_manifests():
    manifests = [
        ROOT / "installer" / "windows" / "STEMwerk_Windows_Payload.iss",
        ROOT / "installer" / "macos" / "payload-manifest.txt",
    ]
    for p in manifests:
        assert p.exists()
        assert "stemwerk_wav_validation.py" in p.read_text(encoding="utf-8"), p.name


# ---------------------------------------------------------------------------
# E. Real soundfile round-trips (skip only when soundfile is unavailable)
# ---------------------------------------------------------------------------

def test_writer_roundtrip_stereo_wav(tmp_path):
    sf = pytest.importorskip("soundfile")
    target = FakeWriterTarget()  # 44100
    src = np.zeros((800, 2), dtype=np.float32)
    src[:, 0] = 0.5
    src[:, 1] = -0.5
    p = tmp_path / "stereo.wav"
    sepmod._write_audio_soundfile_fixed(target, p, src)
    data, sr = sf.read(str(p), always_2d=True)
    assert sr == 44100
    assert data.shape == (800, 2)
    np.testing.assert_allclose(data[:, 0], 0.5, atol=1e-4)
    np.testing.assert_allclose(data[:, 1], -0.5, atol=1e-4)
    info = sf.info(str(p))
    assert info.frames == 800 and info.channels == 2
    # Stage H2a: WAV stems are 32-bit float, not the library default PCM_16.
    assert info.subtype == "FLOAT"


def test_writer_preserves_float_samples_above_unity(tmp_path):
    sf = pytest.importorskip("soundfile")
    target = FakeWriterTarget()
    src = np.zeros((1000, 2), dtype=np.float32)
    src[:, 0] = 1.75
    src[:, 1] = -2.5
    src[10, 0] = 3.1e-8
    p = tmp_path / "hot.wav"
    sepmod._write_audio_soundfile_fixed(target, p, src)
    data, _ = sf.read(str(p), always_2d=True, dtype="float32")
    assert sf.info(str(p)).subtype == "FLOAT"
    np.testing.assert_array_equal(data, src)


def test_writer_roundtrip_mono_wav(tmp_path):
    sf = pytest.importorskip("soundfile")
    target = FakeWriterTarget()
    src = np.linspace(-1.0, 1.0, 600, dtype=np.float32)
    p = tmp_path / "mono.wav"
    sepmod._write_audio_soundfile_fixed(target, p, src)
    data, sr = sf.read(str(p), always_2d=True)
    assert sr == 44100
    assert data.shape[0] == 600
    np.testing.assert_allclose(data[:, 0], src, atol=1e-4)
    assert sf.info(str(p)).channels == 1


def test_validate_wav_real_corrupt_and_truncated(tmp_path):
    sf = pytest.importorskip("soundfile")
    garbage = tmp_path / "garbage.wav"
    garbage.write_bytes(b"not-a-wav-at-all")
    r = val.validate_wav(str(garbage))
    assert not r.ok and "unreadable_wav" in r.reason
    good = tmp_path / "good.wav"
    sf.write(str(good), np.zeros((44100, 2), np.float32), 44100)
    raw = good.read_bytes()
    truncated = tmp_path / "truncated.wav"
    truncated.write_bytes(raw[: len(raw) // 2])
    # libsndfile reads a truncated WAV leniently as shorter audio, so the
    # duration contract (expected_duration) is what rejects it fail-closed.
    r2 = val.validate_wav(str(truncated), expected_duration=1.0)
    assert not r2.ok and (
        "duration_mismatch" in r2.reason or "unreadable_wav" in r2.reason
    )


def test_validate_wav_real_nan_inf_rejection(tmp_path):
    sf = pytest.importorskip("soundfile")
    block = np.zeros((256, 2), dtype=np.float32)
    block[10, 1] = np.nan
    # subtype="FLOAT" so NaN/Inf actually survive into the file (the default
    # int16 path would clamp them away and nothing would be there to reject).
    p = tmp_path / "nan.wav"
    sf.write(str(p), block, 44100, subtype="FLOAT")
    r = val.validate_wav(str(p))
    assert not r.ok and "non_finite_samples" in r.reason
    block2 = np.zeros((256, 2), dtype=np.float32)
    block2[10, 0] = np.inf
    p2 = tmp_path / "inf.wav"
    sf.write(str(p2), block2, 44100, subtype="FLOAT")
    r2 = val.validate_wav(str(p2))
    assert not r2.ok and "non_finite_samples" in r2.reason


def test_validate_wav_real_duration_and_silence(tmp_path):
    sf = pytest.importorskip("soundfile")
    silence = tmp_path / "silence.wav"
    sf.write(str(silence), np.zeros((44100, 2), np.float32), 44100)
    ok = val.validate_wav(str(silence), expected_duration=1.0)
    assert ok.ok, ok.reason
    mismatch = val.validate_wav(str(silence), expected_duration=3.0)
    assert not mismatch.ok and "duration_mismatch" in mismatch.reason
    channels = val.validate_wav(str(silence), expected_channels=2, expected_samplerate=44100)
    assert channels.ok


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
