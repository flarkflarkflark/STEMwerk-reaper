"""Deterministic Stage I1 tests for automatic backend selection."""

from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER_DIR = ROOT / "scripts" / "reaper"
if str(REAPER_DIR) not in sys.path:
    sys.path.insert(0, str(REAPER_DIR))

import audio_separator_process as worker


def _rocm_props(name: str, arch: str, bus: int) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        gcnArchName=arch,
        total_memory=16 << 30,
        uuid=f"GPU-{bus:04d}",
        pci_domain_id=0,
        pci_bus_id=bus,
        pci_device_id=0,
    )


def test_prefer_linux_amd_device_ignores_auto_and_cpu_and_prefers_dgpu():
    devices = [
        {"id": "auto", "name": "Auto", "type": "auto"},
        {"id": "cpu", "name": "CPU", "type": "cpu"},
        {"id": "cuda:0", "name": "AMD Radeon 780M Graphics", "type": "cuda"},
        {"id": "cuda:1", "name": "NVIDIA GeForce RTX 3060 Laptop GPU", "type": "cuda"},
    ]
    chosen = worker._prefer_linux_amd_device(devices, set())
    assert chosen is not None
    assert chosen["id"] == "cuda:1"

    devices_amd = [
        {"id": "auto", "name": "Auto", "type": "auto"},
        {"id": "cpu", "name": "CPU", "type": "cpu"},
        {"id": "cuda:0", "name": "AMD Radeon 780M Graphics", "type": "cuda"},
        {"id": "cuda:1", "name": "AMD Radeon RX 9070", "type": "cuda"},
    ]
    chosen_amd = worker._prefer_linux_amd_device(devices_amd, set())
    assert chosen_amd is not None
    assert chosen_amd["id"] == "cuda:1"


def test_plus_auto_selects_qualified_rocm_over_cpu(monkeypatch, capsys):
    rx = _rocm_props("AMD Radeon RX 9070", "gfx1201", 3)
    igpu = _rocm_props("AMD Radeon 780M Graphics", "gfx1103", 105)
    torch = SimpleNamespace(
        __version__="2.10.0+rocm7.0",
        version=SimpleNamespace(hip="7.0.51831"),
        cuda=SimpleNamespace(is_available=lambda: True, device_count=lambda: 2),
    )
    monkeypatch.setattr(worker, "sys", SimpleNamespace(platform="linux", stderr=sys.stderr, path=sys.path))
    monkeypatch.setattr(worker, "_plus_cpu_qualified", lambda: True)
    monkeypatch.setattr(worker, "_plus_rocm_qualified", lambda wf, t: True)
    monkeypatch.setattr(worker, "_plus_cuda_device_records", lambda: iter(()))
    monkeypatch.setattr(worker, "_require_core", lambda: None)

    devices_mod = SimpleNamespace(
        has_rocm_gfx_override=lambda: False,
        discover_hip_devices=lambda: (torch, [igpu, rx], ["gfx1103", "gfx1201"]),
        rocm_plus_capability_error=lambda index, adapters, arches: None if index == 1 else "unsupported",
        RDNA2_AS_GFX1030=frozenset(),
        bind_rocm_device=lambda sel: (sel, [igpu, rx]),
        bind_cuda_device=lambda sel, exp: (sel, {}),
        is_nvidia_cuda_build=lambda: False,
        CudaDeviceUnavailable=RuntimeError,
        RocmDeviceUnavailable=RuntimeError,
    )
    monkeypatch.setattr(worker, "core_devices", devices_mod)
    monkeypatch.setitem(sys.modules, "stemwerk_core.devices", devices_mod)
    monkeypatch.setitem(sys.modules, "torch", torch)

    dev, backend = worker._resolve_plus_device("auto", "", "vocals_hq", "", report=True)
    assert (dev, backend) == ("cuda:1", "rocm")
    err = capsys.readouterr().err
    assert "plus_auto_selected=cuda:1" in err
    assert "plus_auto_backend=rocm" in err


def test_plus_auto_falls_back_to_cpu_with_reason_when_no_qualified_gpu(monkeypatch, capsys):
    monkeypatch.setattr(worker, "_plus_cpu_qualified", lambda: True)
    monkeypatch.setattr(
        worker,
        "_plus_device_records",
        lambda: [("vocals_hq", "cpu", "CPU", "cpu", "cpu")],
    )
    dev, backend = worker._resolve_plus_device("auto", "", "vocals_hq", "", report=True)
    assert (dev, backend) == ("cpu", "cpu")
    err = capsys.readouterr().err
    assert "plus_auto_selected=cpu" in err
    assert "plus_auto_reason=no_qualified_gpu_available" in err


def test_plus_auto_reports_skipped_gpu_and_never_falls_back_on_explicit_gpu(monkeypatch, capsys):
    monkeypatch.setattr(worker, "_plus_cpu_qualified", lambda: True)
    monkeypatch.setattr(
        worker,
        "_plus_device_records",
        lambda: [
            ("vocal_dereverb", "cpu", "CPU", "cpu", "cpu"),
            ("vocal_dereverb", "cuda:0", "AMD Radeon RX 9070", "rocm", "id-rx"),
        ],
    )
    dev, backend = worker._resolve_plus_device("auto", "cuda:0", "vocal_dereverb", "", report=True)
    assert (dev, backend) == ("cpu", "cpu")
    err = capsys.readouterr().err
    assert "plus_auto_reason=all_qualified_gpus_skipped" in err

    with pytest.raises(ValueError, match="vocal_dereverb_device_unavailable"):
        worker._resolve_plus_device("auto", "cuda:0", "vocal_dereverb", "id-rx", report=False)

    with pytest.raises(ValueError, match="excluded by --skip-devices"):
        worker._resolve_plus_device("cuda:0", "cuda:0", "vocal_dereverb", "id-rx", report=False)


def test_lua_plus_auto_contract_prefers_gpu_and_falls_back_to_cpu():
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    script = r'''
    local dw = dofile(arg[1])
    local rows = {
        vocals_hq = {
            {id="cpu", name="CPU", identity="cpu", type="cpu"},
            {id="cuda:1", name="AMD Radeon RX 9070", identity="rx9070", type="rocm"},
        },
        vocal_dereverb = {
            {id="cpu", name="CPU", identity="cpu", type="cpu"},
        },
    }
    local vhqAuto = dw.findPlusDevice("vocals_hq", {id="auto"}, rows)
    assert(vhqAuto.id == "auto" and vhqAuto.identity == "rx9070" and vhqAuto.targetId == "cuda:1")
    local vdrAuto = dw.findPlusDevice("vocal_dereverb", {id="auto"}, rows)
    assert(vdrAuto.id == "auto" and vdrAuto.identity == "cpu" and vdrAuto.targetId == "cpu")
    assert(dw.findPlusDevice("vocals_hq", {id="cuda:1", identity="missing"}, rows) == nil)
    '''
    res = subprocess.run(
        [lua, "-", str(REAPER_DIR / "_internal" / "STEMwerk_Dereverb_Workflow.lua")],
        input=script,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
