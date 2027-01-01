"""Synthetic coverage for the pinned Plus workflows on an indexed HIP device."""

from contextlib import nullcontext
import importlib.util
import inspect
import json
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import weakref

import numpy as np
import pytest
import soundfile as sf

from tests.test_slice3_dereverb_processing import core
from tests.test_vocal_dereverb_backend import evidence, forbidden, worker
from tests.test_vocals_hq_backend import pins, route as hq_route, hq_worker


class HipOOM(RuntimeError):
    pass


@pytest.fixture
def hip(monkeypatch):
    """Model the indices reported after visibility masks have taken effect."""
    events = []
    igpu = SimpleNamespace(name="AMD Radeon 780M Graphics", gcnArchName="gfx1103", total_memory=8 << 30)
    egpu = SimpleNamespace(name="AMD Radeon RX 9070", gcnArchName="gfx1201", total_memory=16 << 30, uuid="rx9070")
    state = SimpleNamespace(current=0)
    adapters = [igpu, egpu]

    def set_device(index):
        state.current = index
        events.append(("bind", index))

    cuda = SimpleNamespace(
        is_available=lambda: bool(adapters),
        device_count=lambda: len(adapters),
        get_device_properties=lambda index: adapters[index],
        get_arch_list=lambda: ["gfx1201"],
        set_device=set_device,
        current_device=lambda: state.current,
        device=lambda index: nullcontext(),
        synchronize=lambda device: events.append(("sync", str(device))),
        empty_cache=lambda: events.append(("empty_cache", state.current)),
        reset_peak_memory_stats=lambda device: None,
        max_memory_allocated=lambda device: 0,
        max_memory_reserved=lambda device: 0,
        memory_allocated=lambda device: 0,
        memory_reserved=lambda device: 0,
        OutOfMemoryError=HipOOM,
    )
    class Device(str):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    torch = SimpleNamespace(
        __version__="2.10.0+rocm7.0", cuda=cuda, version=SimpleNamespace(hip="7.0.51831"),
        device=Device, Tensor=type("Tensor", (), {}),
    )
    for name in tuple(os.environ):
        if name.startswith("HSA_OVERRIDE_GFX_VERSION"):
            monkeypatch.delenv(name)
    for name in ("HIP_VISIBLE_DEVICES", "CUDA_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
        monkeypatch.setenv(name, "inherited-mask")
    return SimpleNamespace(torch=torch, events=events, adapters=adapters, current=state)


class FakeCudnnPrecision:
    """torch 2.10 cuDNN TF32 flags: the legacy switch rewrites conv/RNN, and its getter rejects a mix."""

    class _Op:
        def __init__(self, owner, name, value):
            self._owner, self._name, self._value = owner, name, value

        @property
        def fp32_precision(self):
            return self._value

        @fp32_precision.setter
        def fp32_precision(self, value):
            assert value in ("ieee", "tf32", "none")
            self._value = value
            self._owner.events.append((f"cudnn_{self._name}", value))

    def __init__(self, events, legacy=True, conv="tf32", rnn="tf32"):
        self.events = events
        self._legacy = legacy
        self.conv = self._Op(self, "conv", conv)
        self.rnn = self._Op(self, "rnn", rnn)

    @property
    def allow_tf32(self):
        if not self._legacy == (self.conv.fp32_precision == "tf32") == (self.rnn.fp32_precision == "tf32"):
            raise RuntimeError("cuDNN conv and cuDNN RNN have different TF32 flags")
        return self._legacy

    @allow_tf32.setter
    def allow_tf32(self, value):
        self._legacy = value
        self.conv._value = self.rnn._value = "tf32" if value else "none"
        self.events.append(("cudnn_allow_tf32", value))

    def state(self):
        return self._legacy, self.conv.fp32_precision, self.rnn.fp32_precision


def use_nvidia(runtime):
    runtime.torch.__version__ = "2.10.0+cu128"
    runtime.torch.version = SimpleNamespace(cuda="12.8", hip=None)
    runtime.torch.cuda.get_arch_list = lambda: ["sm_86"]
    runtime.torch.cuda.init = lambda: None
    runtime.torch.backends = SimpleNamespace(cudnn=FakeCudnnPrecision(runtime.events))
    runtime.adapters[:] = [
        SimpleNamespace(name=f"NVIDIA RTX Fixture {i}", major=8, minor=9, total_memory=16 << 30,
                        uuid=f"GPU-{str(i) * 8}-aaaa-bbbb-cccc-dddddddddddd")
        for i in (1, 2)
    ]


def test_index_is_runtime_visible_and_must_match_rx_9070(hip, monkeypatch):
    from stemwerk_core.devices import bind_rocm_device

    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    with pytest.raises(ValueError, match="gfx1103"):
        bind_rocm_device("cuda:0")
    with pytest.raises(ValueError, match="not visible"):
        bind_rocm_device("cuda:2")
    assert hip.events == []
    assert bind_rocm_device("cuda:1")[0] == "cuda:1"
    assert hip.events == [("bind", 1)]
    assert os.environ["HIP_VISIBLE_DEVICES"] == "inherited-mask"

    del hip.adapters[0]
    assert bind_rocm_device("cuda:0")[0] == "cuda:0"
    assert hip.events[-1] == ("bind", 0)


@pytest.mark.parametrize("problem", ["unindexed", "cuda_build", "hidden", "arch", "bind", "override", "memory"])
def test_invalid_device_requests_never_bind_another_adapter(hip, monkeypatch, problem):
    from stemwerk_core.devices import bind_rocm_device

    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    selector = "cuda:1"
    if problem == "unindexed":
        selector = "cuda"
    elif problem == "cuda_build":
        hip.torch.version.hip = None
    elif problem == "hidden":
        hip.adapters.clear()
    elif problem == "arch":
        hip.torch.cuda.get_arch_list = lambda: ["gfx1103"]
    elif problem == "bind":
        hip.torch.cuda.set_device = lambda index: None
    elif problem == "override":
        monkeypatch.setenv("HSA_OVERRIDE_GFX_VERSION_1", "10.3.0")  # another generation
    elif problem == "memory":
        hip.adapters[1].total_memory = 4 << 30
    with pytest.raises(ValueError):
        bind_rocm_device(selector)
    assert hip.events == []


@pytest.fixture
def qualified_hip(hip, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    return hip


@pytest.mark.parametrize("problem", [None, "other_radeon", "memory", "gfx", "nvidia", "torch", "hip", "package", "override",
                                     "no_identity"])
def test_env_json_advertises_only_qualified_plus_adapters(worker, qualified_hip, monkeypatch, capsys, problem):
    hip = qualified_hip
    module = worker.module
    rx = hip.adapters[1]
    package = "0.23.0"
    if problem == "other_radeon":
        rx.name, rx.gcnArchName = "AMD Radeon RX 7800 XT", "gfx1101"
        hip.torch.cuda.get_arch_list = lambda: ["gfx1101"]
    elif problem == "memory":
        rx.total_memory = 4 << 30
    elif problem == "gfx":
        rx.gcnArchName = "gfx1103"
    elif problem == "nvidia":
        hip.torch.version.hip = None
        rx.name = "NVIDIA GeForce RTX 5070"
    elif problem == "torch":
        hip.torch.__version__ = "2.11.0+rocm7.0"
    elif problem == "hip":
        hip.torch.version.hip = "7.0.51832"
    elif problem == "package":
        package = "0.24.0"
    elif problem == "override":
        monkeypatch.setenv("HSA_OVERRIDE_GFX_VERSION_1", "10.3.0")
    elif problem == "no_identity":
        rx.uuid = None

    module._require_core()
    monkeypatch.setitem(sys.modules, "torchaudio", None)
    monkeypatch.setattr(module, "_plus_package_version", lambda _: package)
    monkeypatch.setattr(module, "_configure_ffmpeg_runtime", lambda: (None, None, None))
    monkeypatch.setattr(module, "_setup_reaper_io", lambda _: None)
    monkeypatch.setattr(module, "_write_worker_context", lambda _: None)
    monkeypatch.setattr(module, "emit_phase", lambda _: None)
    monkeypatch.setattr(module, "_emit_env_diagnostics", lambda: None)
    monkeypatch.setattr(module, "_get_rocm_host_lines", list)
    monkeypatch.setattr(module, "_get_device_skips", list)
    monkeypatch.setattr(module, "get_available_devices", list)
    monkeypatch.setattr(module, "select_device", lambda _: ("cpu", "CPU"))
    monkeypatch.setattr(sys, "argv", ["worker", "--env-json"])

    assert module.main() == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("STEMWERK_ENV_JSON ") for line in lines)
    rows = [line.split("\t")[1:] for line in lines if line.startswith("STEMWERK_PLUS_DEVICE\t")]
    expected = []
    modes = ("vocals_hq", "vocal_dereverb")
    if package == "0.23.0":
        expected.extend([mode, "cpu", "cpu", "cpu", "CPU"] for mode in modes)
    if problem in (None, "other_radeon"):
        identity = module._plus_adapter_identity(rx)
        assert len(identity) == 64
        expected.extend([mode, "cuda:1", "rocm", identity, rx.name] for mode in modes)
    assert rows == expected
    assert hip.events == []


@pytest.mark.parametrize("mode", ["vocals_hq", "vocal_dereverb"])
@pytest.mark.parametrize("failure", ["disappeared", "replaced", "torch", "runtime"])
@pytest.mark.parametrize("backend", ["rocm", "cuda"])
def test_worker_rechecks_gpu_after_successful_cli_preflight(
    worker, qualified_hip, monkeypatch, capsys, mode, failure, backend,
):
    from stemwerk_core.devices import discover_cuda_devices

    hip = qualified_hip
    module = worker.module
    monkeypatch.setattr(module, "_plus_package_version", lambda _: "0.23.0")
    if backend == "cuda":
        use_nvidia(hip)
        identity = discover_cuda_devices()[1]["identity"]
    else:
        identity = module._plus_adapter_identity(hip.adapters[1])
    selection = ("--expected-workflow-adapter", identity)
    monkeypatch.setattr(sys, "argv", ["worker", "--plus-preflight", mode, "--device", "cuda:1", *selection])
    with monkeypatch.context() as preflight:
        # The backend fixture supplies stand-ins for these modules.
        preflight.setattr(importlib.util, "find_spec", lambda _: object())
        assert module.main() == 0
    assert capsys.readouterr().out.strip() == "STEMWERK_PLUS_READY"

    if failure == "disappeared":
        hip.adapters.pop()
    elif failure == "replaced":
        hip.adapters[1].uuid = "GPU-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    elif failure == "torch":
        hip.torch.__version__ = "2.11.0+rocm7.0"
    elif backend == "cuda":
        hip.torch.version.cuda = "12.6"
    else:
        hip.torch.version.hip = "7.0.51832"
    expected_error = "device_unavailable" if failure in {"disappeared", "replaced"} else "device_unsupported"
    monkeypatch.setattr(core, "load_local_roformer", forbidden)
    assert worker.run("cuda:1", "--workflow-mode", mode, *selection) == 2
    captured = capsys.readouterr()
    assert f"STEMWERK_ERROR_CLASS={mode}_{expected_error}" in captured.err
    assert not any(line.startswith("{") for line in captured.out.splitlines())
    assert not list(worker.out.rglob("*.wav"))


@pytest.fixture
def hip_combined(worker, hip, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    mdx = sys.modules["audio_separator.separator.architectures.mdx_separator"].MDXSeparator
    init_mdx = mdx.__init__
    original_separator = sys.modules["audio_separator.separator"].Separator
    init_separator = original_separator.__init__
    refs = {}

    def init_separator_with_device(self, *args, **kwargs):
        init_separator(self, *args, **kwargs)
        self.setup_torch_device(None)

    init_separator_with_device.__signature__ = inspect.signature(init_separator)

    def init_mdx_with_model(self, common_config, arch_config):
        assert refs["viperx"]() is None
        assert ("empty_cache", 1) in hip.events
        assert hip.current.current == 1
        assert common_config["torch_device"] == "cuda:1"
        init_mdx(self, common_config, arch_config)
        self.torch_device = common_config["torch_device"]
        self.model_path = common_config["model_path"]
        self.load_model()
        refs["foxjoy"] = weakref.ref(self)
        hip.events.append(("foxjoy", 1))

    class Converted:
        def to(self, device):
            assert device == "cuda:1" and hip.current.current == 1
            hip.events.append(("foxjoy_to", 1))
            return self

        def eval(self):
            return self

    model_proto = object()

    def load(path):
        assert Path(path) == worker.foxjoy_asset
        return model_proto

    def convert(model):
        assert model is model_proto
        return Converted()

    monkeypatch.setattr(original_separator, "__init__", init_separator_with_device)
    monkeypatch.setattr(mdx, "__init__", init_mdx_with_model)
    monkeypatch.setitem(sys.modules, "onnx", SimpleNamespace(load=load))
    monkeypatch.setitem(sys.modules, "onnx2torch", SimpleNamespace(convert=convert))
    worker.controls.expected_device = "cuda:1"
    load = core.load_local_roformer

    def observe_load(cache, assets, *, device, cuda_adapter=""):
        from stemwerk_core.devices import discover_cuda_devices, is_nvidia_cuda_build

        assert device == "cuda:1" and hip.current.current == 1
        assert not (worker.out / "outputs").exists()
        assert cuda_adapter == (discover_cuda_devices()[1]["identity"] if is_nvidia_cuda_build() else "")
        engine, chunk = load(cache, assets, device=device)
        refs["viperx"] = weakref.ref(engine)
        hip.events.append(("viperx", 1))
        return engine, chunk

    monkeypatch.setattr(core, "load_local_roformer", observe_load)
    return worker, refs


@pytest.mark.parametrize("backend", ["rocm", "cuda"])
def test_combined_gpu_validates_and_releases_models_before_atomic_publish(hip_combined, hip, capsys, monkeypatch, backend):
    worker, refs = hip_combined
    rename = Path.rename

    def publish(source, destination):
        if Path(destination).name == "outputs":
            assert refs["foxjoy"]() is None
            assert not Path(destination).exists()
            assert {path.name for path in source.iterdir()} == {
                "dry_vocal.wav", "vocal_reverb.wav", "instrumental.wav",
            }
        return rename(source, destination)

    monkeypatch.setattr(Path, "rename", publish)
    monkeypatch.setattr(worker.module, "_plus_package_version", lambda _: "0.23.0")
    if backend == "cuda":
        from stemwerk_core.devices import discover_cuda_devices

        use_nvidia(hip)
        identity = discover_cuda_devices()[1]["identity"]
    else:
        identity = worker.module._plus_adapter_identity(hip.adapters[1])
    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == 0
    run, phases, _, results, log = evidence(worker, capsys)
    assert "selected_device=cuda:1" in log
    assert f"runtime_selected={backend}" in log
    assert f"foxjoy_model_backend=onnx2torch_{'hip' if backend == 'rocm' else 'cuda'}" in log
    assert "separator_torch_device=cuda:1" in log
    assert hip.events.count(("sync", "cuda:1")) == 2
    assert hip.events.count(("empty_cache", 1)) == 2
    assert refs["foxjoy"]() is None and refs["viperx"]() is None
    assert not core._SEPARATOR_CACHE and not worker.recorder.forbidden_calls
    assert phases[-2:] == ["vocal_dereverb_publish_end", "python_done"]
    output, = results
    assert set(output) == {"dry_vocal", "vocal_reverb", "instrumental"}
    for path in output.values():
        info = sf.info(path)
        assert (info.format, info.subtype, info.samplerate, info.channels, info.frames) == ("WAV", "FLOAT", 44100, 2, 65)
        assert np.isfinite(sf.read(path, dtype="float32")[0]).all()

    def read(path):
        return sf.read(path, dtype="float32")[0]

    np.testing.assert_allclose(
        read(output["dry_vocal"]) + read(output["vocal_reverb"]),
        read(run / "stage1_vocals_hq" / "vocals.wav"),
        atol=1e-8, rtol=0,
    )


def test_cuda_adapter_is_rechecked_for_foxjoy_before_loading(hip_combined, hip, capsys, monkeypatch):
    from stemwerk_core.devices import discover_cuda_devices

    worker, refs = hip_combined
    use_nvidia(hip)
    identity = discover_cuda_devices()[1]["identity"]
    monkeypatch.setattr(worker.module, "_plus_package_version", lambda _: "0.23.0")
    worker.controls.after_stage1 = lambda: hip.adapters.reverse()
    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == 1
    run, _, _, results, log = evidence(worker, capsys)
    assert "local_mdx_device_unavailable:the visible adapter changed" in log
    assert "foxjoy" not in refs
    assert refs["viperx"]() is None
    assert not results
    assert not (run / "outputs").exists()


@pytest.mark.parametrize("stage", ["stage1", "stage2"])
@pytest.mark.parametrize("cancel", [False, True])
def test_gpu_failure_preserves_evidence_without_publishing(hip_combined, capsys, stage, cancel):
    worker, _ = hip_combined
    error = KeyboardInterrupt() if cancel else HipOOM()
    if stage == "stage1":
        worker.controls.stage1_error = error
    else:
        worker.recorder.plan.raise_exc = error
    assert worker.run("cuda:1") == (130 if cancel else 1)
    run, _, _, results, log = evidence(worker, capsys)
    assert f"STEMWERK_ERROR_STAGE={stage}" in log
    assert f"STEMWERK_ERROR_CLASS=vocal_dereverb_{'cancelled' if cancel else 'gpu_out_of_memory'}" in log
    assert not results and not (run / "outputs").exists()
    assert (run / "vocal_dereverb_source_metadata.json").is_file()
    assert not core._SEPARATOR_CACHE


def test_combined_gpu_silence_does_not_construct_foxjoy(hip_combined, hip, capsys):
    worker, refs = hip_combined
    worker.controls.silent_vocals = True
    assert worker.run("cuda:1") == 0
    _, _, _, results, log = evidence(worker, capsys)
    assert "vocal_dereverb_foxjoy_inference=skipped_digital_silence" in log
    assert hip.events.count(("sync", "cuda:1")) == 1
    assert "foxjoy" not in refs
    assert not np.any(sf.read(results[0]["dry_vocal"], dtype="float32")[0])


@pytest.mark.parametrize("backend", ["rocm", "cuda"])
def test_standalone_gpu_publishes_from_staging(hq_route, hq_worker, hip, capsys, monkeypatch, backend):
    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    sf.write(hq_route.source, np.full((41, 2), 0.25, dtype=np.float32), 44100, subtype="FLOAT")

    def load(cache, assets, *, device, cuda_adapter=""):
        assert device == "cuda:1" and hip.current.current == 1
        assert cuda_adapter == (identity if backend == "cuda" else "")
        return SimpleNamespace(demix=lambda mix: {"Vocals": mix / 2, "Instrumental": mix / 2}), 32

    monkeypatch.setattr(core, "load_local_roformer", load)
    monkeypatch.setattr(hq_worker, "_plus_package_version", lambda _: "0.23.0")
    if backend == "cuda":
        from stemwerk_core.devices import discover_cuda_devices

        use_nvidia(hip)
        identity = discover_cuda_devices()[1]["identity"]
    else:
        identity = hq_worker._plus_adapter_identity(hip.adapters[1])
    monkeypatch.setattr(sys, "argv", [
        "worker", str(hq_route.source), str(hq_route.out), "--workflow-mode", "vocals_hq",
        "--device", "cuda:1", "--expected-workflow-adapter", identity,
    ])
    assert hq_worker.main() == 0
    captured = capsys.readouterr()
    outputs = json.loads(captured.out.splitlines()[-1])
    assert f"runtime_selected={backend}" in captured.err
    assert "vocals_hq_sdpa_backend=math" in captured.err
    assert set(outputs) == {"vocals", "instrumental"}
    for path in outputs.values():
        assert Path(path).parent.name == "outputs"
        info = sf.info(path)
        assert (info.format, info.subtype, info.samplerate, info.channels, info.frames) == ("WAV", "FLOAT", 44100, 2, 41)
        assert np.isfinite(sf.read(path, dtype="float32")[0]).all()
    assert ("sync", "cuda:1") in hip.events


@pytest.mark.parametrize("selector,error", [
    ("cuda:0", "vocals_hq_device_unsupported"),
    ("cuda:2", "vocals_hq_device_unavailable"),
    ("cuda", "vocals_hq_device_unsupported"),
])
def test_standalone_rejects_wrong_or_unavailable_device_before_model_io(
    hq_route, hip, capsys, monkeypatch, selector, error,
):
    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    monkeypatch.setattr(core, "load_local_roformer", forbidden)
    assert hq_route.run(selector) == 2
    assert f"STEMWERK_ERROR_CLASS={error}" in capsys.readouterr().err
    assert hip.events == []


@pytest.mark.parametrize("backend", ["rocm", "cuda"])
def test_verified_roformer_binds_before_construction_and_transfers_after_strict_load(
    hip, tmp_path, pins, monkeypatch, backend,
):
    events = hip.events

    class Attend:
        flash = True
        flash_attn = forbidden

    class Model:
        def __init__(self, **config):
            assert hip.current.current == 1
            self.attention = Attend()
            events.append("construct")

        def load_state_dict(self, state, *, strict):
            assert strict is True and state == {"stand-in": 0}
            events.append("strict")

        def modules(self):
            return iter((self, self.attention))

        def to(self, device):
            assert device == "cuda:1"
            assert self.attention.flash_attn is core._fast_sdpa
            events.append("transfer")
            return self

        def eval(self):
            return self

    class MDXC:
        def __init__(self, common_config, arch_config):
            self.torch_device = common_config["torch_device"]
            self.load_model()

    def load(stream, *, map_location, weights_only):
        assert stream.read() == b"mock checkpoint"
        assert map_location == "cpu" and weights_only
        events.append("weights_only")
        return {"stand-in": 0}

    hip.torch.load = load
    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    monkeypatch.setitem(sys.modules, "audio_separator.separator.architectures.mdxc_separator",
                        SimpleNamespace(MDXCSeparator=MDXC))
    base = "audio_separator.separator.uvr_lib_v5.roformer"
    monkeypatch.setitem(sys.modules, f"{base}.bs_roformer", SimpleNamespace(BSRoformer=Model))
    monkeypatch.setitem(sys.modules, f"{base}.attend", SimpleNamespace(Attend=Attend))
    monkeypatch.setitem(sys.modules, "ml_collections", SimpleNamespace(ConfigDict=dict))
    monkeypatch.setattr(core, "_pkg_version", lambda name: "0.23.0")
    monkeypatch.delenv("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", raising=False)

    options = {}
    if backend == "cuda":
        from stemwerk_core.devices import discover_cuda_devices

        use_nvidia(hip)
        options["cuda_adapter"] = discover_cuda_devices()[1]["identity"]
    engine, chunk = core.load_local_roformer(tmp_path, pins, device="cuda:1", **options)
    assert chunk == 32 and engine.torch_device == "cuda:1"
    assert events == [("bind", 1), "weights_only", "construct", "strict", "transfer"]


@pytest.mark.parametrize("frames", [32, 33, 47, 96])
def test_roformer_host_overlap_add_matches_installed_mdxc_including_tail(frames, monkeypatch):
    torch = pytest.importorskip("torch")
    mdxc = pytest.importorskip("audio_separator.separator.architectures.mdxc_separator")
    if core._pkg_version("audio-separator") != "0.23.0":
        pytest.skip("Parity test requires the installed MDXC 0.23.0")
    model = torch.nn.Conv1d(2, 2, 3, padding=1, bias=False)
    with torch.no_grad():
        model.weight.fill_(0.1)
    starts = []

    class Engine(mdxc.MDXCSeparator):
        def load_model(self):
            config = self.model_data
            self.model_data_cfgdict = SimpleNamespace(
                **{key: SimpleNamespace(**value) for key, value in config.items() if isinstance(value, dict)},
            )
            self.model_run = model

        def overlap_add(self, result, x, weights, start, length):
            starts.append(start)
            return super().overlap_add(result, x, weights, start, length)

    config = {
        "is_roformer": True,
        "audio": {"hop_length": 8, "sample_rate": 44100},
        "inference": {"dim_t": 5},
        "training": {"target_instrument": "Vocals", "instruments": ["Vocals", "Instrumental"]},
    }
    engine = Engine(
        common_config={
            "model_data": config, "model_name": "synthetic", "logger": logging.getLogger(__name__),
            "log_level": logging.INFO, "torch_device": torch.device("cpu"), "sample_rate": 44100,
        },
        arch_config={"overlap": 8 / 44100},
    )
    mix = np.random.default_rng(9).uniform(-1, 1, (2, frames)).astype(np.float32)
    expected = engine.demix(mix)
    expected_starts = starts.copy()
    starts.clear()

    completed = []

    def observe_chunk(count, total):
        assert count == len(starts)
        completed.append((count, total))

    actual = core._demix_roformer_on_gpu(engine, mix, 32, 8, observe_chunk)
    assert starts == expected_starts
    assert completed == [(i + 1, len(starts)) for i in range(len(starts))]
    for label in ("Vocals", "Instrumental"):
        np.testing.assert_array_equal(actual[label], expected[label])


def test_math_sdpa_bounds_independent_batches_and_restores_kernel_policy(monkeypatch):
    torch = pytest.importorskip("torch")
    from torch.nn import functional
    from torch.nn.attention import SDPBackend, sdpa_kernel

    generator = torch.Generator().manual_seed(10)
    q, k, v = [torch.randn(17, 2, 7, 8, generator=generator) for _ in range(3)]
    with sdpa_kernel(SDPBackend.MATH):
        expected = functional.scaled_dot_product_attention(q, k, v)

    batches = []
    sdpa = functional.scaled_dot_product_attention

    def observe(q, k, v, **kwargs):
        assert torch.backends.cuda.math_sdp_enabled()
        assert not torch.backends.cuda.flash_sdp_enabled()
        assert not torch.backends.cuda.mem_efficient_sdp_enabled()
        batches.append(q.shape[0])
        return sdpa(q, k, v, **kwargs)

    monkeypatch.setattr(functional, "scaled_dot_product_attention", observe)
    with sdpa_kernel(SDPBackend.FLASH_ATTENTION):
        actual = core._math_sdpa(q, k, v)
        assert torch.backends.cuda.flash_sdp_enabled()
        assert not torch.backends.cuda.math_sdp_enabled()
    assert batches == [8, 8, 1]
    torch.testing.assert_close(actual, expected)
