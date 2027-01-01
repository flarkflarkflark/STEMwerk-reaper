"""NVIDIA Plus runtime and qualification checks with a simulated CUDA namespace."""

import json
import os
import sys
from types import SimpleNamespace

import pytest

from tests.test_plus_rocm import hip, use_nvidia
from tests.test_vocal_dereverb_backend import worker
from stemwerk_core import devices


MODES = ("vocals_hq", "vocal_dereverb")


@pytest.fixture
def cuda(hip, monkeypatch):
    use_nvidia(hip)
    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    return hip


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_discovery_preserves_runtime_ordinals_and_physical_identity(cuda, monkeypatch, platform):
    monkeypatch.setattr(devices, "sys", SimpleNamespace(platform=platform))
    cuda.torch.__version__ = devices.PLUS_CUDA_RUNTIMES[platform][0]
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-22222222")
    monkeypatch.setenv("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
    visible = cuda.adapters.pop(1)
    cuda.adapters[:] = [visible]
    (adapter,) = devices.discover_cuda_devices()
    assert adapter["device"] == "cuda:0"
    assert adapter["uuid"] == str(visible.uuid).lower()
    assert adapter["compute_capability"] == "8.9"
    assert adapter["vram_bytes"] == visible.total_memory
    assert adapter["name"] == visible.name
    assert devices.bind_cuda_device("cuda:0", adapter["identity"])[0] == "cuda:0"
    assert os.environ["CUDA_VISIBLE_DEVICES"] == "GPU-22222222"
    assert os.environ["CUDA_DEVICE_ORDER"] == "PCI_BUS_ID"


@pytest.mark.parametrize("problem", ["out_of_range", "hidden", "reordered", "changed_uuid", "missing_uuid",
                                     "duplicate_uuid", "arch", "missing_vram", "no_identity", "unindexed", "bind"])
def test_cuda_binding_fails_closed(cuda, problem):
    adapter = devices.discover_cuda_devices()[1]
    selector, identity = adapter["device"], adapter["identity"]
    if problem == "out_of_range":
        selector = "cuda:2"
    elif problem == "hidden":
        cuda.adapters.clear()
    elif problem == "reordered":
        cuda.adapters.reverse()
    elif problem == "changed_uuid":
        cuda.adapters[1].uuid = "GPU-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    elif problem == "missing_uuid":
        cuda.adapters[1].uuid = "GPU-00000000-0000-0000-0000-000000000000"
    elif problem == "duplicate_uuid":
        cuda.adapters[1].uuid = cuda.adapters[0].uuid
    elif problem == "arch":
        cuda.adapters[1].major = 7
    elif problem == "missing_vram":
        cuda.adapters[1].total_memory = 0
    elif problem == "no_identity":
        identity = ""
    elif problem == "unindexed":
        selector = "cuda"
    elif problem == "bind":
        cuda.torch.cuda.set_device = lambda _: None
    with pytest.raises(ValueError):
        devices.bind_cuda_device(selector, identity)
    assert cuda.events == []


@pytest.mark.parametrize("problem", ["wrong_torch", "wrong_cuda", "cpu", "hip", "driver", "platform"])
def test_cuda_runtime_rejects_wrong_build_and_driver(cuda, monkeypatch, problem):
    if problem == "wrong_torch":
        cuda.torch.__version__ = "2.9.1+cu128"
    elif problem == "wrong_cuda":
        cuda.torch.version.cuda = "12.6"
    elif problem == "cpu":
        cuda.torch.version.cuda = None
    elif problem == "hip":
        cuda.torch.version.hip = "7.0.51831"
    elif problem == "driver":
        def invalid_driver():
            raise RuntimeError("NVIDIA driver initialization failed")

        cuda.torch.cuda.init = invalid_driver
    elif problem == "platform":
        monkeypatch.setattr(devices, "sys", SimpleNamespace(platform="darwin"))
    with pytest.raises(ValueError):
        devices.discover_cuda_devices()
    assert cuda.events == []


def test_hip_and_cuda_binders_do_not_accept_the_other_backend(hip, monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", hip.torch)
    with pytest.raises(ValueError, match="CUDA"):
        devices.discover_cuda_devices()
    use_nvidia(hip)
    with pytest.raises(ValueError, match="HIP-enabled"):
        devices.bind_rocm_device("cuda:1")
    assert hip.events == []


def test_cuda_candidate_diagnostic_and_released_gate(worker, cuda, monkeypatch, capsys):
    module = worker.module
    monkeypatch.setattr(module, "_plus_package_version", lambda _: "0.23.0")
    monkeypatch.setattr(sys, "argv", ["worker", "--plus-cuda-probe"])
    assert module.main() == 0
    candidates = json.loads(capsys.readouterr().out)
    assert [row["device"] for row in candidates] == ["cuda:0", "cuda:1"]
    assert all(row[3] == "cpu" for row in module._plus_device_records())
    assert cuda.events == []


def test_cuda_qualification_is_scoped_to_platform_workflow_and_gpu(worker, cuda, monkeypatch):
    module = worker.module
    module._require_core()
    monkeypatch.setattr(module, "_plus_package_version", lambda _: "0.23.0")
    a, b = devices.discover_cuda_devices()
    profile = (b["name"], b["compute_capability"])
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux"))
    for mode in MODES:
        monkeypatch.setitem(module._PLUS_CUDA_QUALIFIED, "linux", {mode: {profile}})
        assert [row for row in module._plus_device_records() if row[3] == "cuda"] == [
            (mode, b["device"], b["name"], "cuda", b["identity"]),
        ]
        # A live refresh uses the same physical identity after ordinal remapping.
        cuda.adapters.reverse()
        assert [row for row in module._plus_device_records() if row[3] == "cuda"] == [
            (mode, a["device"], b["name"], "cuda", b["identity"]),
        ]
        cuda.adapters.reverse()


@pytest.mark.parametrize("mode", MODES)
def test_cuda_resolver_rejects_an_explicit_request_before_model_io(worker, cuda, monkeypatch, mode):
    module = worker.module
    _, row = devices.discover_cuda_devices()
    selector, identity = row["device"], row["identity"]
    monkeypatch.setattr(module, "_plus_package_version", lambda _: "0.23.0")
    monkeypatch.delenv("AUDIO_SEPARATOR_MODEL_DIR")
    assert module._resolve_plus_device(selector, "", mode, identity, report=False) == (selector, "cuda")
    cuda.events.clear()
    with pytest.raises(ValueError, match="excluded"):
        module._resolve_plus_device(selector, selector, mode, identity, report=False)
    with pytest.raises(ValueError, match="requires.*identity"):
        module._resolve_plus_device(selector, "", mode, report=False)
    with pytest.raises(ValueError, match="visible adapter changed"):
        module._resolve_plus_device(selector, "", mode, "a" * 64, report=False)
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", "relative/models")
    with pytest.raises(ValueError, match="absolute"):
        module._resolve_plus_device(selector, "", mode, identity, report=False)
    monkeypatch.delenv("AUDIO_SEPARATOR_MODEL_DIR")
    monkeypatch.setattr(module, "_plus_package_version", lambda _: "0.23.1")
    with pytest.raises(ValueError, match="0.23.0"):
        module._resolve_plus_device(selector, "", mode, identity, report=False)
    assert cuda.events == []


RTX_3060_LAPTOP = ("NVIDIA GeForce RTX 3060 Laptop GPU", 8, 6)


def use_rtx_3060_laptop(runtime, index=0):
    adapter = runtime.adapters[index]
    adapter.name, adapter.major, adapter.minor = RTX_3060_LAPTOP
    adapter.total_memory = 6 << 30
    return adapter


def cuda_rows(module):
    return [row for row in module._plus_device_records() if row[3] == "cuda"]


def test_linux_release_gate_qualifies_exactly_the_accepted_profile(worker):
    profile = ("NVIDIA GeForce RTX 3060 Laptop GPU", "8.6")
    assert worker.module._PLUS_CUDA_QUALIFIED == {
        "linux": {"vocals_hq": {profile}, "vocal_dereverb": {profile}},
    }


def use_windows(module, cuda, monkeypatch, release="10"):
    module._require_core()
    windows = SimpleNamespace(platform="win32", stderr=sys.stderr, modules=sys.modules, path=sys.path)
    monkeypatch.setattr(module, "sys", windows)
    monkeypatch.setattr(devices, "sys", windows)
    cuda.torch.__version__ = "2.7.1+cu128"
    monkeypatch.setattr(module, "_plus_package_version", lambda name: "0.24.4" if name == "audio-separator" else "")


@pytest.mark.parametrize("mode", MODES)
def test_windows_offers_every_nvidia_card_with_enough_memory(worker, cuda, monkeypatch, mode):
    module = worker.module
    use_windows(module, cuda, monkeypatch)
    laptop = use_rtx_3060_laptop(cuda, 0)
    laptop.total_memory = 6143 << 20  # what a 6 GB card really reports
    cuda.adapters[1].total_memory = 4 << 30
    card = devices.discover_cuda_devices()[0]
    assert cuda_rows(module) == [(row, "cuda:0", laptop.name, "cuda", card["identity"]) for row in MODES]
    assert module._select_plus_auto_record(mode)[:2] == ("cuda:0", "cuda")
    monkeypatch.delenv("AUDIO_SEPARATOR_MODEL_DIR", raising=False)
    assert module._resolve_plus_device("cuda:0", "", mode, card["identity"], report=False) == ("cuda:0", "cuda")


@pytest.mark.parametrize("torch,package", [("2.10.0+cu128", "0.24.4"), ("2.7.1+cu128", "0.23.0")])
def test_windows_refuses_another_nvidia_runtime(worker, cuda, monkeypatch, torch, package):
    module = worker.module
    use_windows(module, cuda, monkeypatch)
    use_rtx_3060_laptop(cuda, 0)
    cuda.torch.__version__ = torch
    monkeypatch.setattr(module, "_plus_package_version", lambda _: package)
    assert cuda_rows(module) == []


@pytest.mark.parametrize("allowed", [True, False])
def test_the_older_pytorch_on_windows_still_runs_foxjoy_in_full_precision(worker, cuda, monkeypatch, allowed):
    module = worker.module
    use_windows(module, cuda, monkeypatch)
    cuda.torch.backends.cudnn = SimpleNamespace(allow_tf32=allowed)  # 2.7.1 has no switch per operator
    with pytest.raises(KeyError):
        with module._foxjoy_cuda_fp32_convolutions("cuda"):
            assert cuda.torch.backends.cudnn.allow_tf32 is False
            raise KeyError
    assert cuda.torch.backends.cudnn.allow_tf32 is allowed


@pytest.mark.parametrize("problem", [
    None, "desktop_rtx_3060", "other_sm86_laptop", "capability", "masked", "driver", "torch", "cuda_version",
    "hip_build", "package",
])
def test_env_json_advertises_the_qualified_rtx_3060_laptop_for_both_workflows(worker, cuda, monkeypatch, capsys, problem):
    module = worker.module
    qualified = use_rtx_3060_laptop(cuda, 1)
    package = "0.23.0"
    if problem == "desktop_rtx_3060":
        qualified.name = "NVIDIA GeForce RTX 3060"
    elif problem == "other_sm86_laptop":
        qualified.name = "NVIDIA GeForce RTX 3070 Laptop GPU"
    elif problem == "capability":
        qualified.minor = 9
    elif problem == "masked":
        cuda.adapters.clear()
    elif problem == "driver":
        def invalid_driver():
            raise RuntimeError("NVIDIA driver initialization failed")

        cuda.torch.cuda.init = invalid_driver
    elif problem == "torch":
        cuda.torch.__version__ = "2.11.0+cu128"
    elif problem == "cuda_version":
        cuda.torch.version.cuda = "12.6"
    elif problem == "hip_build":
        cuda.torch.version.hip = "7.0.51831"
    elif problem == "package":
        package = "0.24.0"

    module._require_core()
    monkeypatch.setattr(module.platform, "release", lambda: "7.2.11-arch1-1")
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
    rows = [line.split("\t")[1:] for line in lines if line.startswith("STEMWERK_PLUS_DEVICE\t")]
    expected = []
    if package == "0.23.0":
        expected.extend([mode, "cpu", "cpu", "cpu", "CPU"] for mode in MODES)
    if problem is None:
        (adapter,) = [row for row in devices.discover_cuda_devices() if row["name"] == RTX_3060_LAPTOP[0]]
        assert adapter["device"] == "cuda:1"
        expected.extend([mode, "cuda:1", "cuda", adapter["identity"], RTX_3060_LAPTOP[0]] for mode in MODES)
    assert rows == expected
    assert cuda.events == []


def test_qualified_profile_keys_each_physical_gpu_by_its_own_identity(worker, cuda, monkeypatch):
    module = worker.module
    module._require_core()
    monkeypatch.setattr(module, "_plus_package_version", lambda _: "0.23.0")
    monkeypatch.setattr(module.platform, "release", lambda: "7.2.11-arch1-1")
    first, second = use_rtx_3060_laptop(cuda, 0), use_rtx_3060_laptop(cuda, 1)
    a, b = devices.discover_cuda_devices()
    assert a["identity"] != b["identity"]
    rows = cuda_rows(module)
    assert rows == [(mode, row["device"], RTX_3060_LAPTOP[0], "cuda", row["identity"]) for mode in MODES for row in (a, b)]
    # The runtime ordinal follows the mask/order; the identity follows the physical GPU.
    cuda.adapters[:] = [second]
    assert cuda_rows(module) == [(mode, "cuda:0", RTX_3060_LAPTOP[0], "cuda", b["identity"]) for mode in MODES]
    assert module._resolve_plus_device("cuda:0", "", "vocal_dereverb", b["identity"], report=False) == ("cuda:0", "cuda")
    with pytest.raises(ValueError, match="visible adapter changed"):
        module._resolve_plus_device("cuda:0", "", "vocal_dereverb", a["identity"], report=False)
    cuda.adapters.clear()
    assert cuda_rows(module) == []
    with pytest.raises(ValueError, match="vocals_hq_device_unavailable"):
        module._resolve_plus_device("cuda:0", "", "vocals_hq", b["identity"], report=False)


@pytest.mark.parametrize("platform,release", [
    ("win32", "10"), ("linux", "5.15.153.1-microsoft-standard-WSL2"), ("linux", "6.6.87.2-Microsoft-standard-WSL2"),
    ("darwin", "24.0.0"),
])
def test_release_gate_stays_closed_on_windows_wsl_and_macos(worker, cuda, monkeypatch, platform, release):
    module = worker.module
    module._require_core()
    monkeypatch.setattr(module, "_plus_package_version", lambda _: "0.23.0")
    use_rtx_3060_laptop(cuda, 0)
    monkeypatch.setattr(module.platform, "release", lambda: release)
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(devices, "sys", SimpleNamespace(platform="win32" if platform == "win32" else "linux"))
    assert cuda_rows(module) == []
    # CPU qualification keeps its existing platform rule.
    cpu = [row for row in module._plus_device_records() if row[3] == "cpu"]
    assert cpu == ([(mode, "cpu", "CPU", "cpu", "cpu") for mode in MODES] if platform == "linux" else [])
    assert cuda.events == []


def test_native_linux_detection(worker, monkeypatch):
    module = worker.module
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux"))
    for release, expected in [("7.2.11-arch1-1", "linux"), ("6.8.0-48-generic", "linux"),
                              ("5.15.153.1-microsoft-standard-WSL2", "wsl"), ("4.4.0-19041-Microsoft", "wsl")]:
        monkeypatch.setattr(module.platform, "release", lambda value=release: value)
        assert module._plus_cuda_platform() == expected
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32"))
    assert module._plus_cuda_platform() == "win32"
