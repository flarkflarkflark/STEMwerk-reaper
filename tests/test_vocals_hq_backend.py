"""Local model loading and the CLI contract using tiny, synthetic fixtures."""

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1] / "scripts" / "reaper"
sys.path.insert(0, str(ROOT / "vendor" / "stemwerk-core" / "src"))
import stemwerk_core.separator as core


def forbidden(*args, **kwargs):
    pytest.fail("A network-dependent API was called")


@pytest.fixture
def pins(tmp_path):
    contents = {
        "model.ckpt": b"mock checkpoint",
        "model.yaml": b"""
audio: {sample_rate: 44100, num_channels: 2, hop_length: 8, chunk_size: 32}
model: {stft_hop_length: 8, stereo: true, num_stems: 1, freqs_per_bands: !!python/tuple [2, 2]}
inference: {dim_t: 5, batch_size: 1, num_overlap: 4}
training: {instruments: [Vocals, Instrumental], target_instrument: Vocals}
""",
    }
    assets = []
    for name, data in contents.items():
        (tmp_path / name).write_bytes(data)
        assets.append({"file": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return assets


@pytest.fixture
def fake_dependencies(monkeypatch):
    events = []

    class Model:
        def __init__(self, **config):
            assert config["freqs_per_bands"] == (2, 2)
            events.append("construct")

        def load_state_dict(self, state, *, strict):
            assert state == {"tensor": object_token}
            assert strict is True
            events.append("strict")

        def to(self, device):
            assert device == "cpu"
            return self

        def eval(self):
            return self

    class MDXC:
        def __init__(self, common_config, arch_config):
            assert common_config["model_data"]["is_roformer"] is True
            assert common_config["sample_rate"] == 44100
            self.torch_device = common_config["torch_device"]
            self.load_model()
            events.append("mdxc")

    def load(handle, *, map_location, weights_only):
        assert handle.read() == b"mock checkpoint"
        assert map_location == "cpu" and weights_only is True
        events.append("restricted")
        return {"tensor": object_token}

    object_token = object()
    torch = ModuleType("torch")
    torch.load = load
    class Device(str):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    torch.device = Device
    monkeypatch.setitem(sys.modules, "torch", torch)
    for name, attrs in {
        "audio_separator.separator": {"Separator": forbidden},
        "audio_separator.separator.architectures.mdxc_separator": {"MDXCSeparator": MDXC},
        "audio_separator.separator.uvr_lib_v5.roformer.bs_roformer": {"BSRoformer": Model},
        "ml_collections": {"ConfigDict": lambda data: data},
    }.items():
        module = ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(core, "_pkg_version", lambda name: "0.23.0")
    monkeypatch.delenv("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", raising=False)
    return events


@pytest.mark.parametrize("version", ["0.23.0", "0.24.4"])
def test_verified_loader_uses_only_the_local_architecture(tmp_path, pins, fake_dependencies, monkeypatch, version):
    monkeypatch.setattr(core, "_pkg_version", lambda name: version)
    engine, chunk_frames = core.load_local_roformer(tmp_path, pins)
    assert engine.model_run is not None
    assert chunk_frames == 32
    assert fake_dependencies == ["restricted", "construct", "strict", "mdxc"]


@pytest.mark.parametrize("name,problem,reason", [
    ("model.ckpt", "absent", "missing"),
    ("model.ckpt", "symlink", "invalid"),
    ("model.ckpt", "changed", "invalid"),
    ("model.yaml", "changed", "invalid"),
    ("model.yaml", "larger", "invalid"),
])
def test_bad_assets_fail_before_deserialization(tmp_path, pins, fake_dependencies, name, problem, reason):
    path = tmp_path / name
    contents = path.read_bytes()
    if problem == "absent":
        path.unlink()
    elif problem == "symlink":
        target = tmp_path / "target"
        path.rename(target)
        try:
            path.symlink_to(target)
        except OSError:
            pytest.skip("Symlinks are unavailable")
    else:
        path.write_bytes(b"x" * (len(contents) + (problem == "larger")))
    with pytest.raises(RuntimeError, match=f"local_roformer_asset_{reason}"):
        core.load_local_roformer(tmp_path, pins)
    assert not fake_dependencies


def test_yaml_rejects_python_tags_other_than_tuple(tmp_path, pins, fake_dependencies):
    data = b"model: !!python/name:builtins.str ''"
    (tmp_path / "model.yaml").write_bytes(data)
    pins[1].update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    with pytest.raises(RuntimeError, match="local_roformer_config_invalid"):
        core.load_local_roformer(tmp_path, pins)
    assert not fake_dependencies


def test_loader_refuses_unsupported_version(tmp_path, pins, fake_dependencies, monkeypatch):
    monkeypatch.setattr(core, "_pkg_version", lambda name: "0.34.1")
    with pytest.raises(RuntimeError, match="local_roformer_unsupported_audio_separator_version"):
        core.load_local_roformer(tmp_path, pins)
    assert not fake_dependencies


def test_inherited_unsafe_torch_setting_is_refused(tmp_path, pins, fake_dependencies, monkeypatch):
    monkeypatch.setenv("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")
    with pytest.raises(RuntimeError, match="local_roformer_unsafe_torch_environment"):
        core.load_local_roformer(tmp_path, pins)
    assert not fake_dependencies


def test_restricted_load_failure_propagates_without_retry(tmp_path, pins, fake_dependencies, monkeypatch):
    import torch

    calls = []

    def refused(handle, **kwargs):
        calls.append(kwargs)
        raise ValueError("Blocked global in mock checkpoint")

    monkeypatch.setattr(torch, "load", refused)
    with pytest.raises(RuntimeError, match="local_roformer_checkpoint_load_failed.*Blocked global"):
        core.load_local_roformer(tmp_path, pins)
    assert calls == [{"map_location": "cpu", "weights_only": True}]


@pytest.fixture
def hq_worker(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("worker_vocals_hq_test", ROOT / "audio_separator_process.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cache = tmp_path / "models"
    cache.mkdir()
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", str(cache))
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "yes")
    monkeypatch.setattr(module, "_resolve_run_model", forbidden)
    monkeypatch.setattr(module, "_run_dereverb_route", forbidden)
    monkeypatch.setattr(module.urllib.request, "urlopen", forbidden)
    return module


@pytest.fixture
def route(hq_worker, tmp_path, monkeypatch):
    done, phases = [], []
    monkeypatch.setattr(hq_worker, "_setup_reaper_io", lambda path: done.append)
    monkeypatch.setattr(hq_worker, "emit_phase", phases.append)
    monkeypatch.setattr(hq_worker, "_write_worker_context", lambda path: None)
    out = tmp_path / "out"
    source = tmp_path / "mixed_(Vocals)_input.wav"

    def run(device="cpu"):
        monkeypatch.setattr(sys, "argv", [
            "worker", str(source), str(out), "--workflow-mode", "vocals_hq", "--device", device,
        ])
        return hq_worker.main()

    return SimpleNamespace(run=run, done=done, phases=phases, source=source, out=out)


@pytest.mark.parametrize("sample_rate,channels,input_frames,output_frames,engine_frames", [
    (44100, 1, 17, 17, 32),
    (44100, 2, 65, 65, 65),
    (48000, 1, 80, 74, 74),
])
def test_dispatch_pad_trim_and_exact_output_contract(
    route, capsys, monkeypatch, sample_rate, channels, input_frames, output_frames, engine_frames
):
    sf = pytest.importorskip("soundfile")
    if sample_rate != 44100:
        pytest.importorskip("scipy.signal")
    samples = np.zeros((input_frames, channels), dtype=np.float32)
    sf.write(route.source, samples, sample_rate, subtype="FLOAT")
    route.out.mkdir()
    sentinel = route.out / "vocals.wav"
    sentinel.write_bytes(b"existing user file")

    def demix(mix):
        assert mix.shape == (2, engine_frames)
        assert mix.dtype == np.float32
        return {"Vocals": mix, "Instrumental": mix}

    def load(cache, assets, *, device):
        assert device == "cpu"
        assert os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] == "no"
        assert Path(cache).name == "models"
        assert [asset["size"] for asset in assets] == [639331213, 2273]
        return SimpleNamespace(demix=demix), 32

    monkeypatch.setattr(core, "load_local_roformer", load, raising=False)
    assert route.run("auto") == 0
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert list(result) == ["vocals", "instrumental"]
    assert route.done == ["DONE"] and route.phases[-1] == "python_done"
    assert sentinel.read_bytes() == b"existing user file"
    paths = [Path(value) for value in result.values()]
    assert paths[0].parent == paths[1].parent
    assert paths[0].parent.parent == route.out
    assert {p.name for p in paths[0].parent.glob("*.wav")} == {"vocals.wav", "instrumental.wav"}
    for p in paths:
        info = sf.info(p)
        assert (info.format, info.subtype, info.frames, info.samplerate, info.channels) == (
            "WAV", "FLOAT", output_frames, 44100, 2,
        )


@pytest.mark.parametrize("problem,exit_code,phase,error", [
    ("cancel", 130, "python_cancelled", "vocals_hq_cancelled"),
    ("short", 1, "python_error", "vocals_hq_output_frames"),
    ("nan", 1, "python_error", "vocals_hq_output_invalid"),
    ("extra", 1, "python_error", "vocals_hq_output_stems"),
    ("stray", 1, "python_error", "vocals_hq_output_invalid"),
    ("memory", 1, "python_error", "vocals_hq_out_of_memory"),
])
def test_failed_worker_runs_never_publish_outputs(route, capsys, monkeypatch, problem, exit_code, phase, error):
    sf = pytest.importorskip("soundfile")
    sf.write(route.source, np.zeros((24, 2), dtype=np.float32), 44100, subtype="FLOAT")

    def demix(mix):
        if problem == "cancel":
            raise KeyboardInterrupt()
        if problem == "memory":
            raise MemoryError("synthetic allocation failure")
        if problem == "stray":
            run_dir = next(route.out.glob("vocals_hq_*"))
            sf.write(run_dir / "unregistered.wav", mix.T, 44100)
        if problem == "short":
            mix = mix[:, :-1]
        if problem == "nan":
            mix[0, 0] = np.nan
        stems = {"Vocals": mix, "Instrumental": mix}
        if problem == "extra":
            stems["other"] = mix
        return stems

    monkeypatch.setattr(core, "load_local_roformer",
                        lambda *args, **kwargs: (SimpleNamespace(demix=demix), 32), raising=False)
    assert route.run() == exit_code
    output = capsys.readouterr()
    assert not any(line.startswith("{") for line in output.out.splitlines())
    assert f"STEMWERK_ERROR_CLASS={error}" in output.err
    assert route.done == ["ERROR"] and route.phases[-1] == phase


def test_explicit_accelerator_is_refused_before_model_load(route, capsys, monkeypatch):
    monkeypatch.setattr(core, "load_local_roformer", forbidden, raising=False)
    assert route.run("mps") == 2
    assert "STEMWERK_ERROR_CLASS=vocals_hq_device_unsupported" in capsys.readouterr().err
    assert route.done == ["ERROR"]


@pytest.mark.parametrize("identity", [
    "vocals_hq",
    "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
    "Roformer Model: BS-Roformer-Viperx-1297",
])
def test_viperx_cannot_fall_through_to_the_generic_cli(hq_worker, monkeypatch, capsys, identity):
    monkeypatch.setattr(sys, "argv", ["worker", "input.wav", "unused-out", "--model", identity])
    monkeypatch.setattr(hq_worker, "_setup_reaper_io", forbidden)
    assert hq_worker.main() == 2
    assert "STEMWERK_ERROR_CLASS=vocals_hq_mode_required" in capsys.readouterr().err


def test_verified_snapshot_is_independent_of_the_cache_after_hashing(tmp_path, pins, fake_dependencies, monkeypatch):
    copy_verified = core._copy_verified_roformer_asset

    def replace_after_verification(model_dir, asset, destination):
        copy_verified(model_dir, asset, destination)
        (model_dir / asset["file"]).write_bytes(b"different content")

    monkeypatch.setattr(core, "_copy_verified_roformer_asset", replace_after_verification)
    _, frames = core.load_local_roformer(tmp_path, pins)
    assert frames == 32
    assert fake_dependencies == ["restricted", "construct", "strict", "mdxc"]


def test_installed_mdxc_demix_with_mock_model(tmp_path, pins, monkeypatch):
    torch = pytest.importorskip("torch")
    if core._pkg_version("audio-separator") not in {"0.23.0", "0.24.4"}:
        pytest.skip("No supported installed MDXC implementation")
    mdxc = pytest.importorskip("audio_separator.separator.architectures.mdxc_separator")
    roformer = pytest.importorskip("audio_separator.separator.uvr_lib_v5.roformer.bs_roformer")
    monkeypatch.delenv("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", raising=False)
    monkeypatch.setattr(mdxc.MDXCSeparator, "load_model", forbidden)

    class Model(torch.nn.Module):
        def __init__(self, **config):
            super().__init__()
            self.scale = torch.nn.Parameter(torch.tensor(0.0))

        def forward(self, mix):
            return mix * self.scale

    def load(handle, *, map_location, weights_only):
        assert handle.read() == b"mock checkpoint"
        assert map_location == "cpu" and weights_only is True
        return {"scale": torch.tensor(0.25)}

    monkeypatch.setattr(roformer, "BSRoformer", Model)
    monkeypatch.setattr(torch, "load", load)
    engine, chunk_frames = core.load_local_roformer(tmp_path, pins)
    mix = np.stack([np.linspace(-0.5, 0.5, 47, dtype=np.float32),
                    np.linspace(0.5, 0.0, 47, dtype=np.float32)])
    assert mix.shape[-1] > chunk_frames
    stems = engine.demix(mix)
    assert list(stems) == ["Vocals", "Instrumental"]
    np.testing.assert_allclose(stems["Vocals"], mix * 0.25, atol=1e-7)
    np.testing.assert_allclose(stems["Instrumental"], mix * 0.75, atol=1e-7)
