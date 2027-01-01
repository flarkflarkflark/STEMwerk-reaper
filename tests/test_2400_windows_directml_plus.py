"""Device rules for Vocals HQ and Vocal De-Reverb on the Windows DirectML runtime.

The adapters are stand-ins; real DirectML execution is qualified on hardware.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import types
from pathlib import Path

import pytest

REAPER = Path(__file__).resolve().parents[1] / "scripts" / "reaper"
sys.path.insert(0, str(REAPER / "vendor" / "stemwerk-core" / "src"))

from stemwerk_core import devices as core_devices  # noqa: E402

ADAPTERS = ["AMD Radeon RX 9070\x00", "AMD Radeon 780M Graphics\x00"]
GIB = 1024 ** 3
RX9070_BYTES = 17043542016  # what DXGI reports for the 16 GB card
REAL_DXGI = core_devices.dxgi_dedicated_memory


@pytest.fixture
def video_memory(monkeypatch):
    sizes = {"AMD Radeon RX 9070": RX9070_BYTES, "AMD Radeon RX 7800 XT": RX9070_BYTES,
             "AMD Radeon 780M Graphics": 441675776}
    monkeypatch.setattr(core_devices, "dxgi_dedicated_memory", lambda: list(sizes.items()))
    return sizes


@pytest.fixture
def directml(monkeypatch, video_memory):
    names = list(ADAPTERS)
    module = types.ModuleType("torch_directml")
    module.device_count = lambda: len(names)
    module.device_name = lambda index: names[index]
    module.device = lambda index: f"privateuseone:{index}"
    monkeypatch.setitem(sys.modules, "torch_directml", module)
    return names


@pytest.fixture
def worker(monkeypatch, directml):
    spec = importlib.util.spec_from_file_location("worker_directml_test", REAPER / "audio_separator_process.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    versions = {"audio-separator": "0.24.4", "torch-directml": "0.2.5"}
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(module, "_plus_package_version", lambda name: versions.get(name, ""))
    monkeypatch.setattr(module, "_require_core", lambda: None)
    monkeypatch.setattr(module, "core_devices", core_devices, raising=False)
    monkeypatch.setattr(module, "_prefer_vendored_stemwerk_core", lambda: None)
    monkeypatch.setattr(module, "_emit_cpu_device_identity", lambda: None)
    module.test_versions = versions
    return module


def test_binds_exactly_the_requested_discrete_adapter(directml):
    assert core_devices.bind_directml_plus_device("directml:0") == ("privateuseone:0", "AMD Radeon RX 9070")
    assert core_devices.bind_directml_plus_device("directml")[1] == "AMD Radeon RX 9070"


def test_integrated_adapter_and_bad_selectors_are_refused(directml):
    with pytest.raises(ValueError, match="780M"):
        core_devices.bind_directml_plus_device("directml:1")
    for selector in ("cuda:0", "directml:-1", "directml:x", ""):
        with pytest.raises(ValueError):
            core_devices.bind_directml_plus_device(selector)


def test_absent_index_never_falls_through_to_adapter_zero(directml):
    with pytest.raises(core_devices.DirectmlDeviceUnavailable, match="not present"):
        core_devices.bind_directml_plus_device("directml:5")


def test_windows_advertises_cpu_and_the_discrete_adapter_only(worker):
    records = list(worker._plus_device_records())
    assert [(row[0], row[1], row[3]) for row in records] == [
        ("vocals_hq", "cpu", "cpu"), ("vocal_dereverb", "cpu", "cpu"),
        ("vocals_hq", "directml:0", "directml"), ("vocal_dereverb", "directml:0", "directml"),
    ]
    # The REAPER side parses the identity as one alphanumeric word.
    assert all(row[4].isalnum() for row in records)


def test_auto_prefers_the_adapter_and_cpu_stays_selectable(worker):
    assert worker._select_plus_auto_record("vocals_hq")[:2] == ("directml:0", "directml")
    skipped = worker._select_plus_auto_record("vocals_hq", "directml:0")
    assert (skipped[0], skipped[4]) == ("cpu", "all_qualified_gpus_skipped")
    assert worker._resolve_plus_device("cpu", "", "vocals_hq", "cpu") == ("cpu", "cpu")


def test_pc_with_only_an_unsupported_gpu_runs_auto_on_the_cpu_and_refuses_it_explicitly(worker, directml):
    del directml[0]  # only the 780M
    assert {row[1] for row in worker._plus_device_records()} == {"cpu"}
    selected = worker._select_plus_auto_record("vocals_hq")
    assert (selected[0], selected[4]) == ("cpu", "no_qualified_gpu_available")
    assert worker._resolve_plus_device("auto", "", "vocals_hq", "cpu") == ("cpu", "cpu")
    for workflow in ("vocals_hq", "vocal_dereverb"):
        with pytest.raises(ValueError, match=f"{workflow}_device_unsupported:.*780M"):
            worker._resolve_plus_device("directml:0", "", workflow)


def test_unsupported_gpus_are_reported_as_unavailable(worker, directml):
    directml.append("Microsoft Basic Render Driver")
    rows = list(worker._plus_directml_unavailable_records())
    assert [(row[0], row[1], row[2]) for row in rows] == [
        ("vocals_hq", "directml:1", "AMD Radeon 780M Graphics"),
        ("vocal_dereverb", "directml:1", "AMD Radeon 780M Graphics"),
    ]
    assert all(row[3].isalnum() for row in rows)
    assert {row[4] for row in rows} == {"directml_unavailable"}  # the 780M keeps its own reason


def test_explicit_selection_is_verified_against_the_reported_identity(worker, directml):
    identity = worker._plus_directml_identity(0, "AMD Radeon RX 9070")
    assert worker._resolve_plus_device("directml:0", "", "vocals_hq", identity) == ("directml:0", "directml")
    directml[0] = "AMD Radeon RX 7800 XT"
    with pytest.raises(ValueError, match="vocals_hq_device_unavailable"):
        worker._resolve_plus_device("directml:0", "", "vocals_hq", identity)
    with pytest.raises(ValueError, match="vocal_dereverb_device_unsupported"):
        worker._resolve_plus_device("directml:1", "", "vocal_dereverb")


def test_runtime_without_the_qualified_build_offers_no_gpu(worker):
    worker.test_versions["audio-separator"] = "0.23.0"
    assert list(worker._plus_device_records()) == []
    with pytest.raises(ValueError, match="vocals_hq_device_unsupported"):
        worker._resolve_plus_device("directml:0", "", "vocals_hq")


@pytest.mark.parametrize("size,problem", [
    (8 * GIB, "low_memory"),
    (10 * GIB, "low_memory"),
    (int(11.9 * GIB), None),  # a 12 GB card
    (RX9070_BYTES, None),
    (0, "memory_unknown"),
    (None, "memory_unknown"),
])
def test_video_memory_decides_whether_a_radeon_rx_is_accepted(video_memory, size, problem):
    video_memory.pop("AMD Radeon RX 9070")
    if size is not None:
        video_memory["AMD Radeon RX 9070"] = size
    assert core_devices.directml_capability_problem("AMD Radeon RX 9070\x00") == problem


def test_cards_that_share_a_name_count_with_the_smallest_memory(monkeypatch):
    name = "AMD Radeon RX 9060 XT"
    monkeypatch.setattr(core_devices, "dxgi_dedicated_memory", lambda: [(name, 16 * GIB), (name, 8 * GIB)])
    assert core_devices.directml_capability_problem(name) == "low_memory"


@pytest.mark.parametrize("size,kind,message", [
    (8 * GIB, "directml_unavailable_low_memory", "less than 12 GB"),
    (None, "directml_unavailable_memory_unknown", "could not be read"),
])
def test_radeon_without_enough_memory_runs_auto_on_the_cpu_and_refuses_it_explicitly(
        worker, directml, video_memory, size, kind, message):
    del directml[1]  # only the RX card
    video_memory.pop("AMD Radeon RX 9070")
    if size is not None:
        video_memory["AMD Radeon RX 9070"] = size
    assert {row[1] for row in worker._plus_device_records()} == {"cpu"}
    assert worker._resolve_plus_device("auto", "", "vocals_hq", "cpu") == ("cpu", "cpu")
    assert [(row[1], row[4]) for row in worker._plus_directml_unavailable_records()] == [("directml:0", kind)] * 2
    for workflow in ("vocals_hq", "vocal_dereverb"):
        with pytest.raises(ValueError, match=f"{workflow}_device_unsupported:.*{message}"):
            worker._resolve_plus_device("directml:0", "", workflow)


@pytest.mark.skipif(os.name != "nt", reason="DXGI is a Windows interface")
def test_dxgi_reports_the_adapters_of_this_pc():
    adapters = REAL_DXGI()
    assert adapters and all(isinstance(name, str) and name and size >= 0 for name, size in adapters)


@pytest.mark.parametrize("mode,route", [
    ("vocals_hq", "_run_vocals_hq_route"),
    ("vocal_dereverb", "_run_vocal_dereverb_route"),
])
def test_workflow_routes_find_the_managed_ffmpeg(monkeypatch, tmp_path, mode, route):
    """audio-separator calls "ffmpeg" from PATH; a clean PC only has the one STEMwerk installed."""
    import shutil
    spec = importlib.util.spec_from_file_location("worker_ffmpeg_test", REAPER / "audio_separator_process.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    managed = tmp_path / "ffmpeg" / "build" / "bin" / name
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"")
    managed.chmod(0o755)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "bootstrap.env").write_text(f"FFMPEG_PATH={managed}\n", encoding="utf-8")
    monkeypatch.setattr(module, "_runtime_base_candidates", lambda: [tmp_path])
    for variable in ("STEMWERK_FFMPEG_PATH", "FFMPEG_PATH", "IMAGEIO_FFMPEG_EXE"):
        # setenv first, so teardown also removes what main() sets for a variable that was absent.
        monkeypatch.setenv(variable, "")
        monkeypatch.delenv(variable)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    found = []
    monkeypatch.setattr(module, route, lambda args: found.append(shutil.which("ffmpeg")) or 0)
    monkeypatch.setattr(sys, "argv", ["worker", "in.wav", str(tmp_path / "out"), "--workflow-mode", mode])

    assert module.main() == 0

    assert found[0] and Path(found[0]).exists()


# torch-directml can return wrong audio without raising, so the first block is compared with the CPU.
def _checked_network(fault=0.0):
    torch = pytest.importorskip("torch")
    from stemwerk_core.separator import _check_first_directml_block

    class Network(torch.nn.Module):
        def __init__(self, offset):
            super().__init__()
            self.offset = offset
            self.blocks = 0

        def forward(self, block):
            self.blocks += 1
            return block * 0.5 + self.offset

    network, reference = Network(fault), Network(0.0)
    return torch, _check_first_directml_block(network, reference, "local_roformer"), network, reference


def test_matching_first_block_passes_and_later_blocks_are_not_compared(capsys):
    torch, checked, network, reference = _checked_network()
    block = torch.sin(torch.arange(2048, dtype=torch.float32)).reshape(1, 2, 1024)
    for _ in range(3):
        assert torch.equal(checked(block), block * 0.5)
    assert (network.blocks, reference.blocks) == (3, 1)
    assert capsys.readouterr().err.count("local_roformer_directml_selfcheck_db=") == 1


@pytest.mark.parametrize("fault", [0.01, float("nan"), float("inf")])
def test_wrong_first_block_stops_the_run_and_suggests_the_cpu(fault):
    torch, checked, _network, _reference = _checked_network(fault)
    block = torch.sin(torch.arange(2048, dtype=torch.float32)).reshape(1, 2, 1024)
    with pytest.raises(RuntimeError, match="^local_roformer_directml_selfcheck_failed:.*choose CPU as the device"):
        checked(block)


def test_silent_blocks_are_not_used_for_the_comparison():
    torch, checked, _network, reference = _checked_network(0.01)
    checked(torch.zeros(1, 2, 1024))
    assert reference.blocks == 0
    with pytest.raises(RuntimeError, match="local_roformer_directml_selfcheck_failed"):
        checked(torch.ones(1, 2, 1024))


def test_the_check_is_announced_before_the_processor_pass():
    torch, checked, _network, reference = _checked_network()
    from stemwerk_core import separator

    seen = []
    separator.directml_selfcheck_listener = lambda label: seen.append((label, reference.blocks))
    try:
        checked(torch.zeros(1, 2, 1024))
        assert seen == []
        checked(torch.ones(1, 2, 1024))
        checked(torch.ones(1, 2, 1024))
    finally:
        separator.directml_selfcheck_listener = None
    assert seen == [("local_roformer", 0)]


def test_first_block_of_another_shape_is_refused():
    torch, checked, network, _reference = _checked_network()
    network.forward = lambda block: block[..., :-1]
    with pytest.raises(RuntimeError, match="output shape differs"):
        checked(torch.ones(1, 2, 1024))


def test_the_cpu_copy_is_freed_after_the_comparison():
    import gc
    import weakref

    torch, checked, _network, reference = _checked_network()
    alive = weakref.ref(reference)
    del reference, _network
    checked(torch.ones(1, 2, 1024))
    gc.collect()
    assert alive() is None


@pytest.mark.parametrize(
    "result_data, expected",
    [
        ({"effective_device": "privateuseone:0"}, "gpu_device_name=AMD Radeon RX 9070"),
        ({"effective_device": "privateuseone:1"}, "gpu_device_name=AMD Radeon 780M Graphics"),
        ({"effective_device": "privateuseone:7"}, ""),
        ({"effective_device": "cpu"}, ""),
        ({"effective_device": "privateuseone:0", "gpu_device_name": "already reported"}, ""),
    ],
)
def test_direct_kit_names_the_card_the_drumsep_helper_ran_on(worker, capsys, result_data, expected):
    worker._emit_drumsep_directml_adapter_name(result_data)
    assert capsys.readouterr().err.strip() == expected


def test_direct_kit_adapter_name_never_fails_the_run(worker, capsys, monkeypatch):
    def broken():
        raise RuntimeError("adapter list unavailable")

    monkeypatch.setattr(core_devices, "directml_adapters", broken)
    worker._emit_drumsep_directml_adapter_name({"effective_device": "privateuseone:0"})
    assert capsys.readouterr().err == ""


def test_a_stale_choice_follows_the_card_or_is_refused(worker, directml):
    rx, other = "AMD Radeon RX 9070", "AMD Radeon RX 7900 XTX"
    directml[:] = [other, rx]
    chosen = worker._plus_directml_identity(1, rx, directml)
    assert worker._resolve_plus_device("directml:1", "", "vocals_hq", chosen) == ("directml:1", "directml")
    directml[:] = [rx]  # the first card is gone, so the chosen one moved up
    assert worker._resolve_plus_device("directml:1", "", "vocals_hq", chosen) == ("directml:0", "directml")
    directml[:] = [other]
    with pytest.raises(ValueError, match="vocals_hq_device_unavailable"):
        worker._resolve_plus_device("directml:1", "", "vocals_hq", chosen)
    directml[:] = [rx, rx]
    first = worker._plus_directml_identity(0, rx, directml)
    assert worker._resolve_plus_device("directml:0", "", "vocals_hq", first) == ("directml:0", "directml")
    directml[:] = [rx]  # one of two equal cards is gone: which one is left is not known
    with pytest.raises(ValueError, match="vocals_hq_device_unavailable"):
        worker._resolve_plus_device("directml:0", "", "vocals_hq", first)
