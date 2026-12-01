"""Exercise the combined worker with synthetic audio and local stand-in models."""

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import weakref

import numpy as np
import pytest
import soundfile as sf

from tests import test_slice3_dereverb_processing as foxjoy


def forbidden(*args, **kwargs):
    pytest.fail("The combined route attempted a network or generic model operation")


@pytest.fixture
def worker(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("worker_vocal_dereverb_test", foxjoy.SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    models, foxjoy_asset, catalog = foxjoy._stand_in_model(tmp_path)
    monkeypatch.setattr(foxjoy.core, "_SEPARATOR_CACHE", {})
    recorder = foxjoy._install_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(foxjoy.core, "_patch_audio_separator_soundfile_writer", forbidden)
    monkeypatch.setattr(sys.modules["torch"], "Tensor", type("Tensor", (), {}), raising=False)
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(models))
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "yes")
    monkeypatch.setenv("STEMWERK_RUN_ID", "combined-test")
    monkeypatch.setenv("STEMWERK_BENCH_RESOURCE_SAMPLING", "1")
    monkeypatch.setattr(module.BenchmarkResourceSampler, "_detect_backend", lambda self: "none")
    monkeypatch.setattr(module.BenchmarkResourceSampler, "_collect_sample", lambda self: {})
    monkeypatch.setattr(module, "_load_plus_model_catalog", lambda: catalog)
    monkeypatch.setattr(module, "_resolve_run_model", forbidden)
    monkeypatch.setattr(module, "_run_dereverb_route", forbidden)
    monkeypatch.setattr(module.urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(sys, "stderr", sys.stderr)

    hq_assets = []
    for pin in catalog.MODEL_CATALOG["vocals_hq"]["assets"]:
        path = models / pin["file"]
        data = b"stand-in asset for " + path.name.encode()
        path.write_bytes(data)
        pin.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
        hq_assets.append(path)

    source = tmp_path / "source (Vocals) & song.wav"
    out = tmp_path / "out"
    calls = []
    controls = SimpleNamespace(
        stage1_error=None, stage1_nan=False, silent_vocals=False, input_frames=None, after_stage1=None,
        stage2_subtype="FLOAT", stage2_gain=1.0, expected_device="cpu",
    )
    engine_ref = None

    class FakeViperX:
        def demix(self, mix):
            calls.append("stage1")
            assert os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] == "no"
            assert mix.dtype == np.float32
            controls.input_frames = mix.shape[1]
            if controls.stage1_error:
                raise controls.stage1_error
            vocals = np.full_like(mix, -0.0) if controls.silent_vocals else mix / 2
            if controls.stage1_nan:
                vocals[0, 0] = np.nan
            if controls.after_stage1:
                controls.after_stage1()
            return {"Vocals": vocals, "Instrumental": mix - vocals}

    def load(cache, assets, *, device):
        nonlocal engine_ref
        assert device == controls.expected_device
        if device == "cpu":
            assert all(os.environ[key] == "" for key in (
                "CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES",
            ))
        calls.append("viperx_preflight")
        for asset in assets:
            foxjoy.core._copy_verified_roformer_asset(cache, asset, io.BytesIO())
        engine = FakeViperX()
        engine_ref = weakref.ref(engine)
        return engine, 128

    monkeypatch.setattr(foxjoy.core, "load_local_roformer", load)

    resolve = module._resolve_dereverb_model

    def resolve_foxjoy(cache):
        calls.append("foxjoy_preflight")
        return resolve(cache)

    monkeypatch.setattr(module, "_resolve_dereverb_model", resolve_foxjoy)

    mdx = sys.modules["audio_separator.separator.architectures.mdx_separator"].MDXSeparator
    monkeypatch.setattr(mdx, "separate", forbidden)
    separate = foxjoy.core._separate_local_mdx_float

    def model_forward(model, mix):
        plan = recorder.plan
        if plan.raise_exc:
            raise plan.raise_exc
        return mix * np.float32(0.25)

    monkeypatch.setattr(foxjoy.core, "_demix_local_mdx_reverb", model_forward)

    def observe_foxjoy(engine, input_path, output_path):
        calls.append("stage2")
        assert os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] == "no"
        assert engine_ref() is None
        assert input_path.name == "vocals.wav"
        assert input_path.parent != Path.cwd()
        assert input_path.parent.parent == Path.cwd().parent
        assert input_path.parent.name == "stage1_vocals_hq"
        assert output_path == Path.cwd()
        assert Path.cwd().name == "stage2_dereverb"
        info = sf.info(input_path)
        assert (info.format, info.channels, info.samplerate) == ("WAV", 2, 44100)
        engine.sample_rate = 44100
        engine.invert_using_spec = False
        engine.amplification_threshold = 0.6
        engine.normalization_threshold = 0.9
        files = separate(engine, input_path, output_path)
        plan = recorder.plan
        if plan.skip_reverb:
            return files[:1]
        for index, path in enumerate(files):
            samples, rate = sf.read(path, dtype="float32", always_2d=True)
            if plan.truncate_to:
                samples = samples[:plan.truncate_to]
            if index == 0 and plan.nan_dry:
                samples[3, 0] = np.nan
            if index == 1 and plan.frame_delta_reverb:
                samples = np.pad(samples, ((0, plan.frame_delta_reverb), (0, 0)))
            if (plan.truncate_to or plan.nan_dry or plan.frame_delta_reverb
                    or controls.stage2_gain != 1 or controls.stage2_subtype != "FLOAT"):
                sf.write(path, samples * controls.stage2_gain, rate, subtype=controls.stage2_subtype)
        return files

    monkeypatch.setattr(foxjoy.core, "_separate_local_mdx_float", observe_foxjoy)

    def run(device="cpu", *extra, write_source=True):
        if write_source and not source.exists():
            sf.write(source, np.full((65, 2), 0.25, dtype=np.float32), 44100, subtype="FLOAT")
        monkeypatch.setattr(sys, "argv", [
            "worker", str(source), str(out), "--workflow-mode", "vocal_dereverb", "--device", device, *extra,
        ])
        try:
            return module.main()
        finally:
            for field in ("_progress_file", "_phase_file"):
                if handle := getattr(module, field):
                    handle.close()
            if isinstance(sys.stderr, module._TeeTextIO):
                sys.stderr._streams[-1].close()
                sys.stderr = sys.stderr._streams[0]

    return SimpleNamespace(
        module=module, calls=calls, run=run, out=out, source=source, recorder=recorder,
        foxjoy_asset=foxjoy_asset, hq_assets=hq_assets, controls=controls,
    )


def evidence(worker, capsys):
    captured = capsys.readouterr()
    (run_dir,) = worker.out.glob("vocal_dereverb_*")
    phases = [json.loads(line)["phase"] for line in (worker.out / "phase_events.jsonl").read_text().splitlines()]
    assert (worker.out / "separation_log.txt").read_text() == captured.err
    assert json.loads((worker.out / "worker_context.json").read_text())["run_id"] == "combined-test"
    assert (run_dir / "benchmark_resource_summary.json").is_file()
    assert (run_dir / "benchmark_resource_summary.txt").is_file()
    progress = [line for line in captured.out.splitlines() if line.startswith("PROGRESS:")]
    assert (worker.out / "stdout.txt").read_text().splitlines() == progress
    results = [json.loads(line) for line in captured.out.splitlines() if line.startswith("{")]
    assert not (run_dir / "phase_events.jsonl").exists()
    assert not (run_dir / "done.txt").exists()  # The async launcher owns terminal markers.
    return run_dir, phases, progress, results, captured.err


@pytest.mark.parametrize("rate,channels,frames,expected_frames,engine_frames", [
    (48000, 1, 80, 74, 128),
    (44100, 2, 257, 257, 257),
])
def test_combined_worker_publishes_only_three_aligned_wavs(
    worker, capsys, rate, channels, frames, expected_frames, engine_frames,
):
    sf.write(worker.source, np.full((frames, channels), 0.25, dtype=np.float32), rate, subtype="FLOAT")
    worker.out.mkdir()
    sentinel = worker.out / "instrumental.wav"
    sentinel.write_bytes(b"existing user file")

    assert worker.run("auto" if rate == 48000 else "cpu") == 0
    run_dir, phases, progress, results, log = evidence(worker, capsys)
    assert worker.calls.index("foxjoy_preflight") < worker.calls.index("stage1")
    assert worker.calls.index("viperx_preflight") < worker.calls.index("stage1") < worker.calls.index("stage2")
    assert worker.calls.count("stage1") == worker.calls.count("stage2") == 1
    assert not worker.recorder.forbidden_calls
    assert not foxjoy.core._SEPARATOR_CACHE
    assert "vocal_dereverb_reconstruction_max_abs=" in log
    assert worker.controls.input_frames == engine_frames
    assert "device=cpu" in log
    assert phases.index("vocal_dereverb_preflight_end") < phases.index("vocal_dereverb_stage1_start")
    assert phases.index("vocal_dereverb_stage1_end") < phases.index("vocal_dereverb_stage2_start")
    assert phases[-2:] == ["vocal_dereverb_publish_end", "python_done"]
    percentages = [int(line.split(":")[1]) for line in progress]
    assert percentages == sorted(percentages)
    assert percentages.count(100) == 1 and percentages[-1] == 100
    assert all("Stage 1/2" in line for line, pct in zip(progress, percentages) if pct < 50)
    assert all("Stage 2/2" in line for line, pct in zip(progress, percentages) if pct >= 50)
    assert any(50 <= pct < 100 for pct in percentages)

    (result,) = results
    published = run_dir / "outputs"
    assert set(result) == {"dry_vocal", "vocal_reverb", "instrumental"}
    assert set(published.iterdir()) == {published / f"{key}.wav" for key in result}
    for key, path in result.items():
        assert Path(path) == published / f"{key}.wav"
        info = sf.info(path)
        assert (info.format, info.subtype, info.frames, info.channels, info.samplerate) == (
            "WAV", "FLOAT", expected_frames, 2, 44100,
        )
        assert info.duration == expected_frames / 44100
    mix, _ = worker.module._read_vocals_hq_source(worker.source)
    np.testing.assert_array_equal(sf.read(result["instrumental"], dtype="float32")[0], mix / 2)
    assert sentinel.read_bytes() == b"existing user file"

    metadata = json.loads((run_dir / "vocal_dereverb_source_metadata.json").read_text())
    assert metadata["source"]["frames"] == frames
    assert metadata["source"]["samplerate"] == rate
    assert metadata["source"]["channels"] == channels
    assert metadata["engine_output"]["frames"] == expected_frames
    assert metadata["padded_frames"] == engine_frames - expected_frames


@pytest.mark.parametrize("asset_index", [0, 1, 2])
@pytest.mark.parametrize("problem", ["missing", "corrupt"])
def test_rejects_missing_or_corrupt_assets_before_either_inference(worker, capsys, asset_index, problem):
    asset = (*worker.hq_assets, worker.foxjoy_asset)[asset_index]
    if problem == "missing":
        asset.unlink()
    else:
        asset.write_bytes(b"x" * asset.stat().st_size)
    assert worker.run() == 1
    run_dir, phases, _, results, log = evidence(worker, capsys)
    assert "stage1" not in worker.calls and "stage2" not in worker.calls
    model = "local_roformer_asset" if asset_index < 2 else "dereverb_model"
    assert f"STEMWERK_ERROR_CLASS={model}_{problem if problem == 'missing' else 'invalid'}" in log
    assert "STEMWERK_ERROR_STAGE=preflight" in log
    assert phases[-1] == "python_error" and not results and not (run_dir / "outputs").exists()


def test_reverifies_foxjoy_before_stage2_if_the_cache_changed(worker, capsys):
    worker.controls.after_stage1 = lambda: worker.foxjoy_asset.write_bytes(b"replaced after preflight")
    assert worker.run() == 1
    run_dir, phases, _, results, log = evidence(worker, capsys)
    assert worker.calls == ["foxjoy_preflight", "viperx_preflight", "stage1", "foxjoy_preflight"]
    assert phases[-1] == "python_error"
    assert "STEMWERK_ERROR_STAGE=stage2" in log
    assert "STEMWERK_ERROR_CLASS=dereverb_model_invalid" in log
    assert not results and not (run_dir / "outputs").exists()


def test_viperx_loader_rejects_accelerator_before_asset_io(monkeypatch):
    monkeypatch.setattr(foxjoy.core, "_copy_verified_roformer_asset", forbidden)
    with pytest.raises(ValueError, match="local_roformer_device_unsupported"):
        foxjoy.core.load_local_roformer(None, (), device="mps")


@pytest.mark.parametrize("problem,stage,error,code", [
    ("stage1_failure", "stage1", "vocals_hq_separation_failed", 1),
    ("stage1_invalid", "stage1", "vocals_hq_output_invalid", 1),
    ("stage1_cancel", "stage1", "vocal_dereverb_cancelled", 130),
    ("stage2_failure", "stage2", "vocal_dereverb_stage2_failed", 1),
    ("stage2_incomplete", "stage2", "vocal_dereverb_stage2_failed", 1),
    ("stage2_short", "stage2", "vocal_dereverb_output_frames", 1),
    ("stage2_nan", "stage2", "dereverb_output_validation_failed", 1),
    ("stage2_unequal", "stage2", "dereverb_frame_count_mismatch", 1),
    ("stage2_cancel", "stage2", "vocal_dereverb_cancelled", 130),
    ("stage2_gain_drift", "stage2", "vocal_dereverb_reconstruction_failed", 1),
    ("stage2_quantized", "publish", "vocal_dereverb_output_invalid", 1),
    ("publish_error", "publish", "vocal_dereverb_publish_failed", 1),
])
def test_failure_and_cancellation_leave_no_published_results(worker, capsys, monkeypatch, problem, stage, error, code):
    if problem == "stage1_failure":
        worker.controls.stage1_error = RuntimeError("ViperX inference failed")
    elif problem == "stage1_invalid":
        worker.controls.stage1_nan = True
    elif problem == "stage1_cancel":
        worker.controls.stage1_error = KeyboardInterrupt()
    elif problem == "stage2_failure":
        worker.recorder.plan.raise_exc = RuntimeError("FoxJoy inference failed")
    elif problem == "stage2_incomplete":
        worker.recorder.plan.skip_reverb = True
    elif problem == "stage2_short":
        worker.recorder.plan.truncate_to = 64  # Both FoxJoy files match each other, one frame short of Stage 1.
    elif problem == "stage2_nan":
        worker.recorder.plan.nan_dry = True
    elif problem == "stage2_unequal":
        worker.recorder.plan.frame_delta_reverb = 1
    elif problem == "stage2_cancel":
        worker.recorder.plan.raise_exc = KeyboardInterrupt()
    elif problem == "stage2_gain_drift":
        worker.controls.stage2_gain = 2.0
    elif problem == "stage2_quantized":
        worker.controls.stage2_subtype = "PCM_16"
    elif problem == "publish_error":
        rename = Path.rename

        def fail_publication(self, destination):
            if destination.name == "outputs":
                raise OSError("atomic directory move failed")
            return rename(self, destination)

        monkeypatch.setattr(Path, "rename", fail_publication)

    assert worker.run() == code
    run_dir, phases, progress, results, log = evidence(worker, capsys)
    assert ("stage2" in worker.calls) == (stage != "stage1")
    assert not results and not (run_dir / "outputs").exists()
    assert not any(line.startswith("PROGRESS:100:") for line in progress)
    assert phases[-1] == ("python_cancelled" if code == 130 else "python_error")
    assert f"STEMWERK_ERROR_CLASS={error}" in log
    if problem == "stage2_incomplete":
        assert "Missing required separator output stem identities: reverb" in log
    assert f"STEMWERK_ERROR_STAGE={stage}" in log
    assert (run_dir / "vocal_dereverb_source_metadata.json").is_file()


@pytest.mark.parametrize("device,extra", [("cuda:0", ()), ("mps", ()), ("directml", ()),
                                           ("cuda:0", ("--skip-devices", "cuda:0")),
                                           ("auto", ("--skip-devices", "cpu"))])
def test_unsupported_or_skipped_devices_fail_without_falling_back(worker, capsys, device, extra):
    assert worker.run(device, *extra) == 2
    _, phases, _, results, log = evidence(worker, capsys)
    assert "STEMWERK_ERROR_CLASS=vocal_dereverb_device_unsupported" in log
    assert phases[-1] == "python_error" and not results
    assert not worker.calls


def test_missing_source_keeps_diagnostics_in_the_same_location(worker, capsys):
    assert worker.run(write_source=False) == 1
    run_dir, phases, _, results, log = evidence(worker, capsys)
    assert "STEMWERK_ERROR_CLASS=vocals_hq_source_invalid" in log
    assert phases[-1] == "python_error" and not results and not (run_dir / "outputs").exists()


@pytest.mark.parametrize("frames", [17, 65539])
def test_exact_digital_silence_bypasses_foxjoy_but_publishes_three_float_stems(worker, capsys, frames):
    worker.controls.silent_vocals = True
    source = np.full((frames, 2), 0.25, dtype=np.float32)
    sf.write(worker.source, source, 44100, subtype="FLOAT")

    assert worker.run() == 0
    run_dir, phases, progress, results, log = evidence(worker, capsys)
    assert "stage2" not in worker.calls
    assert not worker.recorder.mdx_inits
    assert worker.calls.count("foxjoy_preflight") == 2
    assert "vocal_dereverb_foxjoy_inference=skipped_digital_silence" in log
    assert "vocal_dereverb_reconstruction_max_abs=0 tolerance=0" in log
    assert any("Stage 2/2" in line and "digital silence" in line for line in progress)
    assert phases[-1] == "python_done"
    (published,) = results
    assert {path.name for path in (run_dir / "outputs").iterdir()} == {
        "dry_vocal.wav", "vocal_reverb.wav", "instrumental.wav",
    }
    for key in published:
        info = sf.info(published[key])
        assert (info.format, info.subtype, info.frames, info.channels, info.samplerate) == (
            "WAV", "FLOAT", frames, 2, 44100,
        )
    for key in ("dry_vocal", "vocal_reverb"):
        assert not np.any(sf.read(published[key])[0])
    np.testing.assert_array_equal(sf.read(published["instrumental"])[0], source)


def test_one_tiny_nonzero_stereo_sample_reaches_foxjoy(worker, capsys):
    source = np.zeros((97, 2), dtype=np.float32)
    source[-1, 1] = -1e-10
    sf.write(worker.source, source, 44100, subtype="FLOAT")

    assert worker.run() == 0
    _, _, _, results, log = evidence(worker, capsys)
    assert "vocal_dereverb_foxjoy_inference=run" in log and worker.calls.count("stage2") == 1
    (published,) = results
    dry, reverb = (sf.read(published[key])[0] for key in ("dry_vocal", "vocal_reverb"))
    assert reverb[-1, 1] != 0
    np.testing.assert_allclose(dry + reverb, source / 2, rtol=8e-7, atol=0)


def test_cancel_after_first_silent_stem_never_publishes(worker, capsys, monkeypatch):
    worker.controls.silent_vocals = True
    soundfile = sf.SoundFile

    def interrupt_second_write(file, *args, **kwargs):
        if kwargs.get("mode") == "w" and isinstance(file.name, str) and file.name.endswith("/reverb.wav"):
            raise KeyboardInterrupt
        return soundfile(file, *args, **kwargs)

    monkeypatch.setattr(sf, "SoundFile", interrupt_second_write)
    assert worker.run() == 130
    run_dir, phases, progress, results, log = evidence(worker, capsys)
    assert (run_dir / "stage2_dereverb" / "dry.wav").is_file()
    assert not results and not (run_dir / "outputs").exists()
    assert not any(line.startswith("PROGRESS:100:") for line in progress)
    assert phases[-1] == "python_cancelled"
    assert "STEMWERK_ERROR_STAGE=stage2" in log
