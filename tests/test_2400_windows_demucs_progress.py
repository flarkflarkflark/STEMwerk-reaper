"""Real Demucs progress for both audio-separator versions STEMwerk ships."""
import hashlib
import sys
from pathlib import Path

import pytest

VENDOR = Path(__file__).resolve().parents[1] / "scripts/reaper/vendor/stemwerk-core/src"
sys.path.insert(0, str(VENDOR))
from stemwerk_core import separator as core  # noqa: E402

# The shape the adapter relies on: demix_demucs calls a module-level apply_model,
# which walks its split futures through tqdm.tqdm.
APPLY = """
import tqdm


class BagOfModels:
    pass


def apply_model(model, mix, shifts=1, split=True, progress=False):
    return sum(future for future in tqdm.tqdm([1, 2, 3, 4]))
"""
ARCH = """
from fake_demucs_apply import apply_model


class Model:
    def demix_demucs(self, mix):
        return apply_model(self, mix, shifts=1, split=True, progress=True)
"""


class Mix:
    shape = (2, 100)


class Separator:
    def __init__(self, model):
        self.model_instance = model


@pytest.fixture
def fake_demucs(tmp_path, monkeypatch):
    (tmp_path / "fake_demucs_apply.py").write_text(APPLY, encoding="utf-8")
    (tmp_path / "fake_demucs_arch.py").write_text(ARCH, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("fake_demucs_apply", "fake_demucs_arch"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    import fake_demucs_arch

    def digest(name):
        data = (tmp_path / name).read_bytes().replace(b"\r\n", b"\n")
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(core, "_DEMUCS_APPLY_SHA256", digest("fake_demucs_apply.py"))
    return Separator(fake_demucs_arch.Model()), digest("fake_demucs_arch.py")


@pytest.mark.parametrize("version,pin", [("0.23.0", "_DEMUCS_ARCH_SHA256"),
                                         ("0.24.4", "_DEMUCS_ARCH_0244_SHA256")])
def test_each_shipped_version_reports_counted_segments(fake_demucs, monkeypatch, version, pin):
    original, digest = fake_demucs
    monkeypatch.setattr(core, "_pkg_version", lambda _name: version)
    monkeypatch.setattr(core, pin, digest)
    reports = []

    adapted = core._demucs_progress_separator(original, lambda *args: reports.append(args))

    assert adapted is not original
    assert adapted.model_instance.demix_demucs(Mix()) == 10
    assert reports == [(1, 4, 1, 1), (2, 4, 1, 1), (3, 4, 1, 1), (4, 4, 1, 1)]
    # The library's own objects stay as they were.
    assert original.model_instance.demix_demucs(Mix()) == 10 and len(reports) == 4


@pytest.mark.parametrize("version,other_pin", [("0.23.0", "_DEMUCS_ARCH_0244_SHA256"),
                                               ("0.24.4", "_DEMUCS_ARCH_SHA256")])
def test_the_source_reviewed_for_one_version_is_not_accepted_for_the_other(
        fake_demucs, monkeypatch, capsys, version, other_pin):
    original, digest = fake_demucs
    monkeypatch.setattr(core, "_pkg_version", lambda _name: version)
    monkeypatch.setattr(core, other_pin, digest)

    assert core._demucs_progress_separator(original, lambda *args: None) is original
    assert "reason=demucs_architecture_source_mismatch" in capsys.readouterr().err
