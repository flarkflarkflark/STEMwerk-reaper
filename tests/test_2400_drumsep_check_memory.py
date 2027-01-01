"""Kit Split and Direct Kit on Windows ask the DrumSep environment only once whether it works."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/reaper"))
sys.path.insert(0, str(ROOT / "scripts/reaper/vendor/stemwerk-core/src"))

import audio_separator_process as worker  # noqa: E402
from stemwerk_core import devices, separator  # noqa: E402

PAYLOAD = {"ok": True, "torch_cuda_available": True, "device_names": ["NVIDIA GeForce RTX 3060 Laptop GPU"]}


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    base = tmp_path / "Jörg Muñoz" / "STEMwerk"
    python = base / ".venv-drumsep-cuda" / "Scripts" / "python.exe"
    packages = base / ".venv-drumsep-cuda" / "Lib" / "site-packages"
    for path in (python, base / ".venv-drumsep-cuda/pyvenv.cfg", packages / "torch/version.py",
                 packages / "onnxruntime/__init__.py", packages / "audio_separator/__init__.py"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    python.chmod(0o755)
    (base / "state").mkdir()
    pc = SimpleNamespace(base=base, python=python, packages=packages, asked=0, driver="32.0.1", version="2.4.0.0 a",
                         cards=[("NVIDIA GeForce RTX 3060 Laptop GPU", 6 << 30), ("AMD Radeon(TM) Graphics", 512 << 20),
                                ("Microsoft Basic Render Driver", 0)],
                         answer=(True, "ok", PAYLOAD))

    def ask(*_args):
        pc.asked += 1
        return pc.answer

    monkeypatch.setattr(worker, "_is_windows_runtime", lambda: True)
    monkeypatch.setattr(worker, "_runtime_base_candidates", lambda: [base])
    monkeypatch.setattr(worker, "core_devices", devices)
    monkeypatch.setattr(worker, "_ask_drumsep_runtime", ask)
    monkeypatch.setattr(devices, "dxgi_dedicated_memory", lambda: pc.cards)
    monkeypatch.setattr(separator, "_windows_driver_version", lambda name: pc.driver)
    monkeypatch.setattr(separator, "_windows_build", lambda: "26300")
    monkeypatch.setattr(separator, "_stemwerk_version", lambda: pc.version)
    worker._drumsep_checks_used.clear()
    yield pc
    worker._drumsep_checks_used.clear()


def run(pc, code=0):
    result = worker._verify_drumsep_runtime(pc.python, require_cuda=True)
    worker._settle_drumsep_checks(code)
    return result


def test_the_second_run_does_not_ask_again(laptop):
    assert run(laptop) == (True, "ok", PAYLOAD)
    assert run(laptop) == (True, "verified_earlier", PAYLOAD)
    assert laptop.asked == 1


def test_an_answer_counts_only_after_a_run_that_succeeded(laptop):
    run(laptop, code=1)
    run(laptop)
    assert laptop.asked == 2
    run(laptop, code=1)  # remembered, but the run failed: ask again next time
    assert laptop.asked == 2
    run(laptop)
    assert laptop.asked == 3


def test_a_refusal_is_never_remembered(laptop):
    laptop.answer = (False, "cuda_unavailable", {})
    assert run(laptop)[0] is False
    assert run(laptop)[0] is False
    assert laptop.asked == 2


@pytest.mark.parametrize("change", ["driver", "card", "version", "package", "torch"])
def test_a_change_asks_again(laptop, change):
    run(laptop)
    if change == "driver":
        laptop.driver = "32.0.2"
    elif change == "card":
        laptop.cards = laptop.cards[1:]
    elif change == "version":
        laptop.version = "2.4.0.0 b"
    elif change == "package":
        (laptop.packages / "new_package").mkdir()
        os.utime(laptop.packages, ns=(1, 1))
    else:
        (laptop.packages / "torch/version.py").write_text("other", encoding="utf-8")
    run(laptop)
    assert laptop.asked == 2


def test_cpu_and_cuda_answers_are_kept_apart(laptop):
    run(laptop)
    worker._verify_drumsep_runtime(laptop.python)
    assert laptop.asked == 2


def test_a_damaged_memory_file_only_means_asking_again(laptop):
    run(laptop)
    (laptop.base / "state/drumsep_runtime_check.json").write_text("{", encoding="utf-8")
    assert run(laptop)[0] is True
    assert laptop.asked == 2
    assert json.loads((laptop.base / "state/drumsep_runtime_check.json").read_text(encoding="utf-8"))["schema"] == 1


@pytest.fixture
def linux_laptop(tmp_path, monkeypatch, laptop):
    base = tmp_path / "STEMwerk"
    packages = base / ".venv-drumsep-cuda/lib/python3.12/site-packages"
    python = base / ".venv-drumsep-cuda/bin/python"
    for path in (python, base / ".venv-drumsep-cuda/pyvenv.cfg", packages / "torch/version.py",
                 packages / "onnxruntime/__init__.py", packages / "audio_separator/__init__.py"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    python.chmod(0o755)
    (base / "state").mkdir()
    proc = tmp_path / "proc"
    (proc / "gpus/0000:01:00.0").mkdir(parents=True)
    (proc / "version").write_text("NVRM version: 610.10\n", encoding="utf-8")
    (proc / "gpus/0000:01:00.0/information").write_text(
        "Model: \t\t NVIDIA GeForce RTX 3060 Laptop GPU\nIRQ: 1\n", encoding="utf-8")
    monkeypatch.setattr(worker, "_is_windows_runtime", lambda: False)
    monkeypatch.setattr(worker, "_runtime_base_candidates", lambda: [base])
    monkeypatch.setattr(worker, "_NVIDIA_PROC", proc)
    monkeypatch.setattr(worker.sys, "platform", "linux")
    if not hasattr(os, "uname"):
        monkeypatch.setattr(os, "uname", lambda: SimpleNamespace(release="7.3"), raising=False)
    laptop.python, laptop.packages, laptop.proc = python, packages, proc
    return laptop


def test_linux_with_nvidia_asks_once(linux_laptop):
    assert run(linux_laptop) == (True, "ok", PAYLOAD)
    assert run(linux_laptop) == (True, "verified_earlier", PAYLOAD)
    assert linux_laptop.asked == 1
    (linux_laptop.proc / "version").write_text("NVRM version: 611.00\n", encoding="utf-8")
    run(linux_laptop)
    assert linux_laptop.asked == 2
    linux_laptop.version = "2.4.0.0 b"
    run(linux_laptop)
    assert linux_laptop.asked == 3


def test_linux_without_nvidia_still_asks(linux_laptop):
    (linux_laptop.proc / "version").unlink()
    run(linux_laptop)
    run(linux_laptop)
    assert linux_laptop.asked == 2


def test_other_systems_always_ask(laptop, monkeypatch):
    monkeypatch.setattr(worker, "_is_windows_runtime", lambda: False)
    monkeypatch.setattr(worker.sys, "platform", "darwin")
    run(laptop)
    run(laptop)
    assert laptop.asked == 2


def test_the_worker_settles_the_answers_at_the_end():
    source = (ROOT / "scripts/reaper/audio_separator_process.py").read_text(encoding="utf-8")
    ending = source.index("def _remember_directml_selfchecks(code):")
    assert "_settle_drumsep_checks(code)" in source[ending:ending + 500]
