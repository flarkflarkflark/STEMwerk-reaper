"""2.4.0.0: the DirectML Vocals HQ network waits for the card less often.

The computation stays the same: the same attention in the same splits, only fewer readbacks in between.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/reaper/vendor/stemwerk-core/src"))

torch = pytest.importorskip("torch")
from stemwerk_core import separator  # noqa: E402

SPLIT = separator._ROCM_SDPA_BATCH_SIZE


@pytest.fixture
def waits(monkeypatch):
    """Every one-value readback is one wait for the card."""
    seen = []
    original = torch.Tensor.cpu

    def cpu(tensor, *args, **kwargs):
        if tensor.numel() == 1:
            seen.append(True)
        return original(tensor, *args, **kwargs)

    monkeypatch.setattr(torch.Tensor, "cpu", cpu)
    return seen


@pytest.mark.parametrize("splits,expected", [(1, 1), (16, 1), (17, 2), (40, 3), (87, 6)])
def test_attention_waits_every_few_splits_and_at_its_end(waits, splits, expected):
    generator = torch.Generator().manual_seed(splits)
    q, k, v = (torch.randn(splits * SPLIT, 2, 5, 4, generator=generator) for _ in range(3))
    reference = torch.cat([torch.nn.functional.scaled_dot_product_attention(*part)
                           for part in zip(q.split(SPLIT), k.split(SPLIT), v.split(SPLIT))])
    assert torch.equal(separator._directml_sdpa(q, k, v), reference)
    assert len(waits) == expected
