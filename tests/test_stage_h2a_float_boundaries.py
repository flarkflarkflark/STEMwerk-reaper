"""Stage H2a: FLOAT32 boundaries and level-preserving normalization.

No model inference: the source preparation runs through the real Lua
function with the real ffmpeg, and the DrumSep path runs with an identity
stand-in for the network so only scaling, writing and import contracts are
measured.
"""
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import shutil
import subprocess

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "scripts/reaper/STEMwerk.lua"
DRUMSEP = ROOT / "scripts/reaper/_internal/stemwerk_drumsep_process.py"


def _drumsep():
    spec = importlib.util.spec_from_file_location("stemwerk_drumsep_process_h2a_test", DRUMSEP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _lua_slice(start_marker, end_marker):
    text = MAIN.read_text()
    start = text.index(start_marker)
    return text[start:text.index(end_marker, start)]


# --------------------------------------------------------------- DrumSep


@pytest.mark.parametrize("peak,max_peak,min_peak,expected", [
    (0.31, 1.0, 0.0, 1.0),      # ordinary level: untouched
    (2.0, 1.0, 0.0, 0.5),       # above the model bound: common downscale
    (0.2, 1.0, 0.6, 3.0),       # amplification bound, if ever enabled
    (0.0, 1.0, 0.6, 1.0),       # digital silence: no division
])
def test_reversible_input_scale_is_common_and_exactly_invertible(peak, max_peak, min_peak, expected):
    mod = _drumsep()
    rng = np.random.default_rng(232)
    mix = rng.uniform(-1, 1, size=(2, 4096)).astype(np.float32)
    if peak:
        mix *= peak / np.max(np.abs(mix))
    else:
        mix[:] = 0
    scaled, scale = mod._reversible_input_scale(mix, max_peak, min_peak)
    assert scale == pytest.approx(expected)
    restored = mod._restore_input_scale(scaled, scale)
    np.testing.assert_allclose(restored, mix, rtol=2e-7, atol=1e-12)


def test_reversible_input_scale_rejects_nonfinite():
    mod = _drumsep()
    with pytest.raises(ValueError, match="drumsep_input_nonfinite"):
        mod._reversible_input_scale(np.array([[0.1, np.inf]], dtype=np.float32), 1.0, 0.0)


def _fake_concrete(mix):
    training = SimpleNamespace(target_instrument=None, instruments=("Kick", "Snare", "Toms", "Hh", "Ride", "Crash"))
    return SimpleNamespace(
        model_data_cfgdict=SimpleNamespace(training=training), is_roformer=False, pitch_shift=0,
        normalization_threshold=1.0, amplification_threshold=0.0,
        prepare_mix=lambda _path: mix.copy(),
    )


@pytest.mark.parametrize("peak", [0.3, 1.9])
def test_drumsep_uvr_path_keeps_level_balance_and_float(tmp_path, monkeypatch, peak):
    pytest.importorskip("torch")
    sf = pytest.importorskip("soundfile")
    mod = _drumsep()
    rng = np.random.default_rng(7)
    mix = rng.uniform(-1, 1, size=(2, 44100)).astype(np.float32)
    mix *= peak / np.max(np.abs(mix))
    weights = {"Kick": 0.4, "Snare": 0.25, "Toms": 0.15, "Hh": 0.1, "Ride": 0.06, "Crash": 0.04}
    seen = {}

    def identity_model(_concrete, mix_tensor):
        data = mix_tensor.numpy()
        seen["input_peak"] = float(np.max(np.abs(data)))
        return {name: data * w for name, w in weights.items()}

    monkeypatch.setattr(mod, "_uvr_equivalent_mdxc_reconstruction", identity_model)
    concrete = _fake_concrete(mix)
    out = mod._run_uvr_equivalent_mdxc_separation(SimpleNamespace(model_instance=concrete),
                                                   tmp_path / "input.wav", tmp_path)
    assert out and len(out) == 6
    # The model never sees more than its bound; the stems are restored.
    assert seen["input_peak"] <= 1.0 + 1e-6
    total = np.zeros_like(mix.T, dtype=np.float64)
    for path in out:
        info = sf.info(path)
        assert (info.format, info.subtype, info.samplerate, info.channels) == ("WAV", "FLOAT", 44100, 2)
        data, _ = sf.read(path, dtype="float64", always_2d=True)
        name = Path(path).stem.split("_(")[-1].rstrip(")")
        # Relative balance: every stem keeps exactly its share of the input.
        np.testing.assert_allclose(data, mix.T.astype(np.float64) * weights[name], rtol=1e-6, atol=1e-7)
        total += data
    np.testing.assert_allclose(total, mix.T, rtol=1e-6, atol=1e-6)
    assert np.max(np.abs(total)) == pytest.approx(peak, rel=1e-6)


def test_drumsep_sources_contain_no_independent_stem_normalization():
    text = DRUMSEP.read_text()
    assert 'subtype="PCM_16"' not in text
    assert "spec_utils.normalize(" not in text


# --------------------------------------------------------------- stemwerk-core


def test_stemwerk_core_writer_requests_float_wav():
    text = (ROOT / "scripts/reaper/vendor/stemwerk-core/src/stemwerk_core/separator.py").read_text()
    body = text[text.index("def _write_audio_soundfile_fixed"):text.index("def _defective_writer_signature")]
    assert 'subtype="FLOAT"' in body and "normalize" not in body.split('"""', 2)[2]


# --------------------------------------------------------------- Lua source preparation


FFMPEG_HARNESS = r'''
OS = "Linux"
FFMPEG_PATH = "/usr/bin/ffmpeg"
WORKFLOW = { quotePosixShellArg = function(s) return "'" .. tostring(s):gsub("'", "'\\''") .. "'" end }
local function exec_capture() error("not used on Linux") end
local function fileSizeBytes(p)
    local f = io.open(p, "rb"); if not f then return -1 end
    local n = f:seek("end"); f:close(); return n
end
'''


def test_ffmpeg_source_extraction_writes_exact_float32(tmp_path):
    lua = shutil.which("lua5.4") or shutil.which("lua")
    sf = pytest.importorskip("soundfile")
    if not lua or not Path("/usr/bin/ffmpeg").exists():
        pytest.skip("lua or ffmpeg unavailable")
    sr = 44100
    t = np.arange(sr * 3) / sr
    src = np.stack([1.8 * np.sin(2 * np.pi * 220 * t), -0.0004 * np.sin(2 * np.pi * 330 * t)], axis=1)
    src = src.astype(np.float32)
    source = tmp_path / "source.wav"
    sf.write(source, src, sr, subtype="FLOAT")
    out = tmp_path / "input.wav"
    body = _lua_slice("local function runFfmpegExtract", "-- Fallback extractor")
    driver = FFMPEG_HARNESS + body + (
        'local ok = runFfmpegExtract(arg[1], 1.0, 1.0, arg[2])\nassert(ok, "extract failed")\n')
    subprocess.run([lua, "-", str(source), str(out)], input=driver, text=True, check=True, timeout=60)
    info = sf.info(out)
    assert (info.subtype, info.samplerate, info.channels, info.frames) == ("FLOAT", 44100, 2, 44100)
    data, _ = sf.read(out, dtype="float32", always_2d=True)
    # Same sample rate: the section is bit-exact, including samples above
    # unity and very quiet samples that PCM_16 would have quantized.
    np.testing.assert_array_equal(data, src[sr:2 * sr])
    assert np.max(np.abs(data)) > 1.7


ACCESSOR_GATE = r'''
local take = {}
reaper = {
    GetMediaItemTakeInfo_Value = function(_, key)
        if key == "D_PLAYRATE" then return tonumber(arg[1]) end
        if key == "D_PITCH" then return tonumber(arg[2]) end
        if key == "I_CHANMODE" then return tonumber(arg[3]) end
    end,
}
local called = false
local function renderTakeAccessorToWav(_, _, _, _, exactFloat) called = exactFloat; return true end
'''


@pytest.mark.parametrize("rate,pitch,chanmode,allowed", [
    (1.0, 0.0, 0, True),
    (1.5, 0.0, 0, False),
    (1.0, 3.0, 0, False),
    (1.0, 0.0, 3, False),
])
def test_accessor_fallback_only_when_equivalent_and_exact(rate, pitch, chanmode, allowed):
    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    body = _lua_slice("function accessorEquivalentToExtraction", "-- Render selected item")
    driver = ACCESSOR_GATE + body + (
        'local ok, why = renderEquivalentAccessorToWav(take, 0, 1, "/nonexistent.wav")\n'
        'if arg[4] == "yes" then assert(ok and called == true, "expected exact accessor render")\n'
        'else assert(not ok and not called and tostring(why):find("not equivalent", 1, true), tostring(why)) end\n')
    subprocess.run([lua, "-", str(rate), str(pitch), str(chanmode), "yes" if allowed else "no"],
                   input=driver, text=True, check=True, timeout=20)


def test_normal_extraction_paths_never_use_the_clamping_accessor():
    text = MAIN.read_text()
    body = text[text.index("local function renderItemToWav"):text.index("-- Progress window state")]
    assert "renderTakeAccessorToWav(" not in body
    assert body.count("renderEquivalentAccessorToWav(") == 6
