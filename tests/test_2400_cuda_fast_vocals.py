"""Vocals HQ on NVIDIA, and on AMD under Linux, runs in half precision, and falls back when a card cannot do that."""
import contextlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/reaper/vendor/stemwerk-core/src"))

from stemwerk_core import separator as core  # noqa: E402


@pytest.fixture
def card(monkeypatch):
    """A stand-in for torch that knows whether half precision is on."""
    state = SimpleNamespace(half=False, runs=[], broken_from=None)

    @contextlib.contextmanager
    def autocast(kind, dtype):
        assert (kind, dtype) == ("cuda", "fp16")
        state.half = True
        try:
            yield
        finally:
            state.half = False

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        autocast=autocast, float16="fp16", isfinite=lambda value: SimpleNamespace(all=lambda: value != "nan")))

    def model(chunk):
        state.runs.append((chunk, state.half))
        return "nan" if state.half and state.broken_from is not None and chunk >= state.broken_from else f"vocal {chunk}"

    state.network = core._half_precision_network(model)
    return state


def test_every_block_runs_in_half_precision(card):
    assert [card.network(block) for block in range(3)] == ["vocal 0", "vocal 1", "vocal 2"]
    assert card.runs == [(0, True), (1, True), (2, True)]


def test_an_invalid_block_is_computed_again_and_the_rest_stays_precise(card, capsys):
    card.broken_from = 1
    assert [card.network(block) for block in range(4)] == ["vocal 0", "vocal 1", "vocal 2", "vocal 3"]
    assert card.runs == [(0, True), (1, True), (1, False), (2, False), (3, False)]
    assert capsys.readouterr().err.count("local_roformer_precision=full_after_invalid_block") == 1


def test_an_error_of_the_card_is_not_hidden(card):
    def out_of_memory(_chunk):
        raise RuntimeError("CUDA out of memory")

    with pytest.raises(RuntimeError, match="out of memory"):
        core._half_precision_network(out_of_memory)(0)


def test_the_attention_gives_the_same_answer():
    torch = pytest.importorskip("torch")
    torch.manual_seed(1)
    q, k, v = (torch.randn(20, 8, 62, 64) for _ in range(3))
    assert torch.allclose(core._fast_sdpa(q, k, v), core._math_sdpa(q, k, v), atol=1e-5)


def test_nvidia_and_amd_take_this_route_and_a_mac_does_not():
    source = Path(core.__file__).read_text(encoding="utf-8")
    assert 'fast_gpu = gpu_device is not None and not directml and device != "mps"' in source
    assert "_fast_sdpa if fast_gpu else _math_sdpa" in source
    worker = (ROOT / "scripts/reaper/audio_separator_process.py").read_text(encoding="utf-8")
    assert worker.count("getattr(engine, 'attention', 'math')") == 2
