"""NVIDIA FoxJoy runs with full-FP32 cuDNN convolutions; every other route keeps its precision."""

import importlib.util
import sys
from types import SimpleNamespace

import pytest

from tests.test_plus_rocm import FakeCudnnPrecision, HipOOM, hip, hip_combined, use_nvidia
from tests.test_slice3_dereverb_processing import SCRIPT, core
from tests.test_vocal_dereverb_backend import evidence, worker

DEFAULT = (True, "tf32", "tf32")
FP32 = (False, "ieee", "ieee")


def _nvidia_run(worker, hip, monkeypatch):
    from stemwerk_core.devices import discover_cuda_devices

    use_nvidia(hip)
    monkeypatch.setattr(worker.module, "_plus_package_version", lambda _: "0.23.0")
    return discover_cuda_devices()[1]["identity"]


def _observe(worker, hip, monkeypatch):
    """Record the cuDNN policy during ViperX, at FoxJoy entry, model execution and stem extraction."""
    cudnn = hip.torch.backends.cudnn
    seen = []
    worker.controls.after_stage1 = lambda: seen.append(("viperx", cudnn.state()))

    def wrap(owner, name, label):
        original = getattr(owner, name)

        def observed(*args, **kwargs):
            seen.append((label, cudnn.state()))
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, observed)

    wrap(worker.module, "_run_vocal_dereverb_foxjoy", "foxjoy_entry")
    wrap(core, "_demix_local_mdx_reverb", "foxjoy_model")
    wrap(worker.module, "_extract_dereverb_stems", "foxjoy_extract")
    return cudnn, seen


def test_cuda_foxjoy_runs_full_fp32_convolutions_and_restores_the_default(hip_combined, hip, capsys, monkeypatch):
    worker, refs = hip_combined
    identity = _nvidia_run(worker, hip, monkeypatch)
    cudnn, seen = _observe(worker, hip, monkeypatch)

    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == 0
    run, phases, _, results, log = evidence(worker, capsys)
    assert seen == [
        ("viperx", DEFAULT), ("foxjoy_entry", FP32), ("foxjoy_model", FP32), ("foxjoy_extract", FP32),
    ]
    assert cudnn.state() == DEFAULT
    assert "runtime_selected=cuda" in log and "separator_torch_device=cuda:1" in log
    lines = log.splitlines()
    effective = lines.index("foxjoy_cudnn_precision=ieee backend=cuda cudnn_allow_tf32=false")
    restored = lines.index("foxjoy_cudnn_precision_restored cudnn_allow_tf32=true conv=tf32 rnn=tf32")
    assert lines.index("foxjoy_model_backend=onnx2torch_cuda") < effective < restored
    assert restored < next(i for i, line in enumerate(lines) if line.startswith("foxjoy_cuda_memory "))
    # ViperX and its release run before the policy changes; FoxJoy is released after it is restored.
    cudnn_events = [i for i, event in enumerate(hip.events) if event[0].startswith("cudnn_")]
    assert hip.events.index(("viperx", 1)) < cudnn_events[0]
    assert hip.events[cudnn_events[0] - 1] == ("empty_cache", 1)
    assert [hip.events[i] for i in cudnn_events] == [
        ("cudnn_allow_tf32", False), ("cudnn_conv", "ieee"), ("cudnn_rnn", "ieee"),
        ("cudnn_allow_tf32", True), ("cudnn_conv", "tf32"), ("cudnn_rnn", "tf32"),
    ]
    assert hip.events[cudnn_events[-1] + 1:].count(("empty_cache", 1)) == 1
    output, = results
    assert set(output) == {"dry_vocal", "vocal_reverb", "instrumental"}
    assert (run / "outputs").is_dir() and not list(run.rglob(".outputs_pending"))
    assert phases[-2:] == ["vocal_dereverb_publish_end", "python_done"]


@pytest.mark.parametrize("previous", [(False, "none", "none"), FP32])
def test_cuda_foxjoy_restores_a_non_default_caller_policy_exactly(hip_combined, hip, capsys, monkeypatch, previous):
    worker, _ = hip_combined
    identity = _nvidia_run(worker, hip, monkeypatch)
    hip.torch.backends.cudnn = FakeCudnnPrecision(hip.events, *previous)
    cudnn, seen = _observe(worker, hip, monkeypatch)

    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == 0
    _, _, _, _, log = evidence(worker, capsys)
    assert seen[0] == ("viperx", previous)
    assert {state for label, state in seen[1:]} == {FP32}
    assert cudnn.state() == previous
    assert (f"foxjoy_cudnn_precision_restored cudnn_allow_tf32=false "
            f"conv={previous[1]} rnn={previous[2]}") in log


@pytest.mark.parametrize("failure", ["oom", "cancel", "adapter_changed"])
def test_cuda_foxjoy_failure_or_cancellation_restores_the_policy_without_publishing(
    hip_combined, hip, capsys, monkeypatch, failure,
):
    worker, refs = hip_combined
    identity = _nvidia_run(worker, hip, monkeypatch)
    cudnn, seen = _observe(worker, hip, monkeypatch)
    if failure == "adapter_changed":
        worker.controls.after_stage1 = lambda: hip.adapters.reverse()
    else:
        worker.recorder.plan.raise_exc = KeyboardInterrupt() if failure == "cancel" else HipOOM()

    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == (130 if failure == "cancel" else 1)
    run, _, _, results, log = evidence(worker, capsys)
    assert cudnn.state() == DEFAULT
    assert "STEMWERK_ERROR_STAGE=stage2" in log
    assert "foxjoy_cudnn_precision_restored cudnn_allow_tf32=true conv=tf32 rnn=tf32" in log
    assert {state for label, state in seen if label.startswith("foxjoy")} == {FP32}
    if failure == "adapter_changed":
        # The physical identity recheck still fails closed before FoxJoy is constructed.
        assert "local_mdx_device_unavailable:the visible adapter changed" in log
        assert "foxjoy" not in refs and ("foxjoy_model", FP32) not in seen
    else:
        error = "cancelled" if failure == "cancel" else "gpu_out_of_memory"
        assert f"STEMWERK_ERROR_CLASS=vocal_dereverb_{error}" in log
        assert ("foxjoy_model", FP32) in seen
    assert not results and not (run / "outputs").exists()
    assert not core._SEPARATOR_CACHE


@pytest.mark.parametrize("operation", ["deserialize", "convert", "place"])
def test_cuda_foxjoy_model_load_failure_restores_precision_without_fallback(
    hip_combined, hip, capsys, monkeypatch, operation,
):
    worker, refs = hip_combined
    identity = _nvidia_run(worker, hip, monkeypatch)
    cudnn, seen = _observe(worker, hip, monkeypatch)
    attempts = []

    def fail(*args):
        attempts.append(cudnn.state())
        raise RuntimeError(f"foxjoy_test_{operation}")

    if operation == "deserialize":
        monkeypatch.setattr(sys.modules["onnx"], "load", fail)
    elif operation == "convert":
        monkeypatch.setattr(sys.modules["onnx2torch"], "convert", fail)
    else:
        convert = sys.modules["onnx2torch"].convert

        def fail_placement(model):
            converted = convert(model)
            monkeypatch.setattr(converted, "to", fail)
            return converted

        monkeypatch.setattr(sys.modules["onnx2torch"], "convert", fail_placement)

    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == 1
    run, _, _, results, log = evidence(worker, capsys)
    assert attempts == [FP32]
    assert cudnn.state() == DEFAULT
    assert seen == [("viperx", DEFAULT), ("foxjoy_entry", FP32)]
    assert "STEMWERK_ERROR_STAGE=stage2" in log
    assert "STEMWERK_ERROR_CLASS=vocal_dereverb_stage2_failed" in log
    assert f"foxjoy_test_{operation}" in log
    assert "foxjoy" not in refs and not core._SEPARATOR_CACHE
    assert not results and not (run / "outputs").exists()


@pytest.mark.parametrize("problem", ["mixed_flags", "missing_backends", "setting_ignored"])
def test_cuda_foxjoy_fails_closed_when_fp32_convolutions_cannot_be_pinned(
    hip_combined, hip, capsys, monkeypatch, problem,
):
    worker, refs = hip_combined
    identity = _nvidia_run(worker, hip, monkeypatch)
    executed = []
    monkeypatch.setattr(worker.module, "_run_vocal_dereverb_foxjoy", lambda *a, **k: executed.append(a))
    cudnn = hip.torch.backends.cudnn
    if problem == "mixed_flags":
        cudnn.conv._value = "ieee"  # a caller mixed the legacy and per-operator APIs
    elif problem == "missing_backends":
        del hip.torch.backends
    else:
        monkeypatch.setattr(type(cudnn), "allow_tf32", property(lambda self: True, lambda self, value: None))
    before = None if problem == "missing_backends" else (cudnn._legacy, cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision)

    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == 1
    run, _, _, results, log = evidence(worker, capsys)
    reason = "not_applied" if problem == "setting_ignored" else "unavailable"
    assert f"STEMWERK_ERROR_CLASS=vocal_dereverb_cuda_precision_{reason}" in log
    assert "STEMWERK_ERROR_STAGE=stage2" in log
    assert not executed
    assert "foxjoy_cudnn_precision=ieee" not in log
    if before is not None:
        assert (cudnn._legacy, cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision) == before
    assert not results and not (run / "outputs").exists()


def test_rocm_foxjoy_leaves_the_cudnn_policy_untouched(hip_combined, hip, capsys, monkeypatch):
    worker, _ = hip_combined
    hip.torch.backends = SimpleNamespace(cudnn=FakeCudnnPrecision(hip.events))
    monkeypatch.setattr(worker.module, "_plus_package_version", lambda _: "0.23.0")
    identity = worker.module._plus_adapter_identity(hip.adapters[1])

    assert worker.run("cuda:1", "--expected-workflow-adapter", identity) == 0
    _, _, _, results, log = evidence(worker, capsys)
    assert "runtime_selected=rocm" in log and "foxjoy_model_backend=onnx2torch_hip" in log
    assert "foxjoy_cudnn_precision=unchanged backend=rocm" in log
    assert "foxjoy_cudnn_precision=ieee" not in log
    assert not [event for event in hip.events if event[0].startswith("cudnn_")]
    assert hip.torch.backends.cudnn.state() == DEFAULT
    assert results


def test_cpu_foxjoy_leaves_the_cudnn_policy_untouched(worker, capsys, monkeypatch):
    events = []
    cudnn = FakeCudnnPrecision(events)
    monkeypatch.setattr(sys.modules["torch"], "backends", SimpleNamespace(cudnn=cudnn), raising=False)

    assert worker.run("cpu") == 0
    _, _, _, results, log = evidence(worker, capsys)
    assert "foxjoy_cudnn_precision=unchanged backend=cpu" in log
    assert "foxjoy_cudnn_precision=ieee" not in log
    assert not events and cudnn.state() == DEFAULT
    assert results


@pytest.fixture
def real_cudnn(monkeypatch):
    """The pinned PyTorch flags themselves (no GPU needed), restored after each test."""
    torch = pytest.importorskip("torch")
    cudnn = torch.backends.cudnn
    if not hasattr(getattr(cudnn, "conv", None), "fp32_precision"):
        pytest.skip("PyTorch without per-operator cuDNN fp32_precision")
    monkeypatch.setitem(sys.modules, "torch", torch)
    spec = importlib.util.spec_from_file_location("worker_foxjoy_precision_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    saved = (cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision)
    cudnn.allow_tf32 = True
    yield module, cudnn
    cudnn.allow_tf32 = True
    cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision = saved


def _state(cudnn):
    return cudnn.allow_tf32, cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision


@pytest.mark.parametrize("outcome", ["success", "exception", "cancel"])
@pytest.mark.parametrize("legacy", [True, False])
def test_real_pytorch_flags_are_pinned_inside_and_restored_after(real_cudnn, capsys, outcome, legacy):
    module, cudnn = real_cudnn
    cudnn.allow_tf32 = legacy
    before = _state(cudnn)
    inside = []
    error = {"success": None, "exception": RuntimeError("boom"), "cancel": KeyboardInterrupt()}[outcome]

    def body():
        with module._foxjoy_cuda_fp32_convolutions("cuda"):
            inside.append(_state(cudnn))
            if error is not None:
                raise error

    if error is None:
        body()
    else:
        with pytest.raises(type(error)):
            body()
    assert inside == [FP32]
    assert _state(cudnn) == before
    assert "foxjoy_cudnn_precision=ieee backend=cuda cudnn_allow_tf32=false" in capsys.readouterr().err


def test_real_pytorch_mixed_flags_fail_closed_without_changes(real_cudnn):
    module, cudnn = real_cudnn
    cudnn.conv.fp32_precision = "ieee"
    with pytest.raises(RuntimeError, match="^vocal_dereverb_cuda_precision_unavailable:"):
        with module._foxjoy_cuda_fp32_convolutions("cuda"):
            pytest.fail("FoxJoy must not run with an unknown cuDNN policy")
    assert (cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision) == ("ieee", "tf32")


@pytest.mark.parametrize("backend", ["rocm", "cpu"])
def test_real_pytorch_flags_are_untouched_off_cuda(real_cudnn, capsys, backend):
    module, cudnn = real_cudnn
    with module._foxjoy_cuda_fp32_convolutions(backend):
        assert _state(cudnn) == DEFAULT
    assert _state(cudnn) == DEFAULT
    assert f"foxjoy_cudnn_precision=unchanged backend={backend}" in capsys.readouterr().err
