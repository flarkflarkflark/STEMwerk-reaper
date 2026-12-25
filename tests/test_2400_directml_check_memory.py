"""2.4.0.0: a passed DirectML first-block check is remembered until something changes."""

import contextlib
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(ROOT / "scripts" / "reaper"))

torch = pytest.importorskip("torch")
from stemwerk_core import separator  # noqa: E402

LABEL = "local_roformer"
BLOCK = torch.sin(torch.arange(2048, dtype=torch.float32)).reshape(1, 2, 1024)


class Network(torch.nn.Module):
    copies = 0

    def __init__(self, offset=0.0):
        super().__init__()
        self.offset = offset

    def forward(self, block):
        return block * 0.5 + self.offset

    def __deepcopy__(self, memo):
        Network.copies += 1
        return Network(0.0)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A machine whose facts the test can change."""
    facts = {"adapter": "AMD Radeon RX 9070", "driver": "32.0.1", "windows": "26200.1", "torch": "2.4.1",
             "torch-directml": "0.2.5", "stemwerk": "2.4.0.0 abc", "hash": "f" * 64}

    def fact(name):
        value = facts[name]
        if value is None:
            raise OSError(f"{name} cannot be read")
        return value

    monkeypatch.setenv("STEMWERK_RUNTIME_BASE", str(tmp_path / "runtime"))
    monkeypatch.setattr("stemwerk_core.devices.directml_adapters", lambda: [fact("adapter")])
    monkeypatch.setattr(separator, "_windows_driver_version", lambda adapter: fact("driver"))
    monkeypatch.setattr(separator, "_windows_build", lambda: fact("windows"))
    monkeypatch.setattr(separator, "_installed_version", lambda name: fact(name))
    monkeypatch.setattr(separator, "_stemwerk_version", lambda: fact("stemwerk"))
    separator._pending_directml_checks.clear()
    Network.copies = 0
    facts["file"] = tmp_path / "runtime" / "state" / "directml_selfcheck.json"
    return facts


def run(machine, offset=0.0, commit=True):
    """One run of a model on the graphics card; returns how many CPU copies it made."""
    before = Network.copies
    checked = []
    separator.directml_selfcheck_listener = checked.append
    try:
        network = separator._directml_network(
            Network(offset), lambda model: model, LABEL, "model.ckpt", machine["hash"], "directml:0")
        output = network(BLOCK)
        network(BLOCK)
    finally:
        separator.directml_selfcheck_listener = None
    assert torch.equal(output, BLOCK * 0.5 + offset)
    assert len(checked) == Network.copies - before, "a message without a check, or a check without one"
    if commit:
        separator.commit_directml_selfchecks()
    return Network.copies - before


def stored(machine):
    return json.loads(machine["file"].read_text(encoding="utf-8"))["entries"]


def test_the_second_run_skips_the_check_and_gives_the_same_result(machine, capsys):
    assert run(machine) == 1
    capsys.readouterr()
    assert run(machine) == 0, "a CPU copy was made again"
    assert f"{LABEL}_directml_selfcheck=skipped" in capsys.readouterr().err
    assert len(stored(machine)) == 1


@pytest.mark.parametrize("name", ["adapter", "driver", "windows", "torch", "torch-directml", "stemwerk", "hash"])
def test_any_change_is_checked_again(machine, name):
    run(machine)
    machine[name] = "0" * 64 if name == "hash" else machine[name] + " changed"
    assert run(machine) == 1
    assert run(machine) == 0


def test_a_new_version_of_the_check_is_checked_again(machine, monkeypatch):
    run(machine)
    monkeypatch.setattr(separator, "_DIRECTML_SELFCHECK_VERSION", "next")
    assert run(machine) == 1


@pytest.mark.parametrize("name", ["driver", "windows", "torch", "torch-directml", "stemwerk"])
def test_something_unreadable_is_checked_and_not_remembered(machine, name):
    machine[name] = None
    assert run(machine) == 1
    assert run(machine) == 1
    assert not machine["file"].exists()


def test_nothing_is_remembered_before_the_run_succeeded(machine):
    assert run(machine, commit=False) == 1
    assert not machine["file"].exists()
    separator._pending_directml_checks.clear()  # the worker ends without committing
    assert run(machine) == 1


def test_a_failed_check_erases_the_remembered_result(machine):
    run(machine)
    assert stored(machine)
    machine["driver"] = "32.0.2"
    with pytest.raises(RuntimeError, match="directml_selfcheck_failed"):
        run(machine, offset=0.01)
    assert not stored(machine)
    machine["driver"] = "32.0.1"
    assert run(machine) == 1


@pytest.mark.parametrize("damage", ["garbage", "wrong_shape", "directory", "unwritable_parent"])
def test_a_broken_or_unwritable_file_never_fails_a_run(machine, damage):
    path = machine["file"]
    if damage == "unwritable_parent":
        path.parent.parent.mkdir(parents=True)
        path.parent.write_text("a file where the folder should be")
    else:
        path.parent.mkdir(parents=True)
        if damage == "directory":
            path.mkdir()
        else:
            path.write_text("{not json" if damage == "garbage" else '{"entries": [1, 2]}', encoding="utf-8")
    assert run(machine) == 1
    run(machine)
    with pytest.raises(RuntimeError, match="directml_selfcheck_failed"):
        machine["driver"] = "other"
        run(machine, offset=0.01)


def test_both_loaders_go_through_the_memory():
    source = (CORE / "stemwerk_core" / "separator.py").read_text(encoding="utf-8")
    assert source.count("_directml_network(") == 3  # its definition and the two loaders
    assert source.count("_check_first_directml_block(") == 2


@pytest.mark.parametrize("code,saved", [(0, True), (1, False), (2, False), (130, False)])
def test_the_worker_remembers_only_after_a_successful_run(machine, code, saved):
    import audio_separator_process as worker

    run(machine, commit=False)
    assert worker._remember_directml_selfchecks(code) == code
    assert machine["file"].exists() is saved
    source = Path(worker.__file__).read_text(encoding="utf-8")
    assert "raise SystemExit(_remember_directml_selfchecks(main()))" in source


def test_the_stemwerk_version_and_windows_facts_are_read():
    assert separator._stemwerk_version()
    if sys.platform == "win32":
        assert separator._windows_build().replace(".", "").isdigit()


def test_a_monthly_windows_update_does_not_repeat_the_check(monkeypatch):
    registry = {"CurrentBuild": "26200", "UBR": 7171}
    winreg = types.SimpleNamespace(
        HKEY_LOCAL_MACHINE=0, OpenKey=lambda *args: contextlib.nullcontext(),
        QueryValueEx=lambda key, name: (registry[name], 1))
    monkeypatch.setitem(sys.modules, "winreg", winreg)
    before = separator._windows_build()
    registry["UBR"] = 7300  # the monthly patch
    assert separator._windows_build() == before == "26200"
    registry["CurrentBuild"] = "27900"  # a new Windows version
    assert separator._windows_build() != before
