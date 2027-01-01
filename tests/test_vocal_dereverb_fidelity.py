"""Exercise the installed MDX chunk geometry with a synthetic model forward pass."""

import logging
from pathlib import Path
import warnings

import numpy as np
import pytest
import soundfile as sf

from tests import test_slice3_dereverb_processing as foxjoy


@pytest.fixture
def mdx():
    torch = pytest.importorskip("torch")
    upstream = pytest.importorskip("audio_separator.separator.architectures.mdx_separator")
    engine = object.__new__(upstream.MDXSeparator)
    engine.logger = logging.getLogger(__name__)
    engine.torch_device = torch.device("cpu")
    engine.n_fft = 32
    engine.hop_length = 8
    engine.segment_size = 33
    engine.dim_f = 16
    engine.overlap = 0.25
    engine.batch_size = 1
    engine.compensate = 1.035
    engine.amplification_threshold = 0.6
    engine.normalization_threshold = 0.9
    engine.invert_using_spec = False
    engine.sample_rate = 44100
    engine.primary_stem_name = "Reverb"
    engine.secondary_stem_name = "No Reverb"
    engine.model_name = "FoxJoyTest"
    engine.output_format = "WAV"
    model_peaks = []

    def run_model(chunk, is_match_mix=False):
        assert not is_match_mix
        assert chunk.device.type == "cpu"
        samples = chunk.numpy()
        model_peaks.append(np.max(np.abs(samples)))
        return samples * np.float32(0.37)

    engine.run_model = run_model
    return engine, model_peaks


@pytest.mark.parametrize("frames,pinned_geometry", [
    (1, False), (191, False), (192, False), (240, False), (555, False),
    (154350, True), (507150, True),
])
def test_overlap_add_matches_upstream_retained_audio_without_dividing_padding(mdx, frames, pinned_geometry):
    engine, _ = mdx
    if pinned_geometry:
        engine.n_fft, engine.hop_length, engine.segment_size, engine.dim_f = 6144, 1024, 256, 3072
    mix = np.random.default_rng(frames).uniform(-0.6, 0.6, (2, frames)).astype(np.float32)
    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always")
        expected = engine.demix(mix)
    assert any("invalid value encountered in divide" in str(item.message) for item in observed)
    assert np.isfinite(expected).all()
    with np.errstate(divide="raise", invalid="raise"):
        actual = foxjoy.core._demix_local_mdx_reverb(engine, mix)
    np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("peak,model_peak", [(1e-7, 0.6), (0.25, 0.6), (0.75, 0.75), (1.25, 0.9)])
def test_shared_gain_is_restored_and_written_directly_as_float32(mdx, tmp_path, peak, model_peak):
    engine, model_peaks = mdx
    samples = np.array([[1, -0.37], [0.163, -0.913], [0.027, 0.145]], dtype=np.float32) * peak
    source = tmp_path / "vocals.wav"
    sf.write(source, samples, 44100, subtype="FLOAT")

    files = foxjoy.core._separate_local_mdx_float(engine, source, tmp_path)
    dry, reverb = (sf.read(path, dtype="float32", always_2d=True)[0] for path in files)
    expected_reverb = samples * 0.37 * engine.compensate

    assert max(model_peaks) == pytest.approx(model_peak, rel=1e-6)
    for path in files:
        info = sf.info(path)
        assert Path(path).parent == tmp_path
        assert (info.format, info.subtype, info.frames, info.channels, info.samplerate) == ("WAV", "FLOAT", 3, 2, 44100)
    np.testing.assert_allclose(reverb, expected_reverb, rtol=8e-7, atol=0)
    np.testing.assert_allclose(dry, samples - expected_reverb, rtol=8e-7, atol=0)
    np.testing.assert_allclose(dry.astype(np.float64) + reverb, samples, rtol=8e-7, atol=0)
    assert np.any(reverb != 0)


def test_overlap_add_fails_if_a_retained_sample_has_zero_weight(mdx):
    engine, _ = mdx
    engine.overlap = 0.001  # One shared endpoint, where both windows are zero.
    with np.errstate(divide="raise", invalid="raise"):
        with pytest.raises(RuntimeError, match="local_mdx_overlap_uncovered"):
            foxjoy.core._demix_local_mdx_reverb(engine, np.ones((2, 555), dtype=np.float32))


def test_float_writer_preserves_headroom_when_stems_are_out_of_phase(mdx, tmp_path):
    engine, _ = mdx
    forward = engine.run_model
    engine.run_model = lambda chunk: -forward(chunk)
    samples = np.ones((5, 2), dtype=np.float32)
    source = tmp_path / "vocals.wav"
    sf.write(source, samples, 44100, subtype="FLOAT")

    dry_path, reverb_path = foxjoy.core._separate_local_mdx_float(engine, source, tmp_path)
    dry, reverb = sf.read(dry_path, dtype="float32")[0], sf.read(reverb_path, dtype="float32")[0]
    assert dry.min() > 1.0
    np.testing.assert_allclose(dry + reverb, samples, rtol=8e-7, atol=0)
