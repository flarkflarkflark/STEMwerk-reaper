"""Exercise the pinned Demucs path with tensor-only stand-ins for model inference."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from threading import Barrier

import pytest

VENDOR = Path(__file__).resolve().parents[1] / "scripts/reaper/vendor/stemwerk-core/src"
sys.path.insert(0, str(VENDOR))
from stemwerk_core import separator as core


@pytest.fixture
def pinned_demucs():
    torch = pytest.importorskip("torch")
    arch = pytest.importorskip("audio_separator.separator.architectures.demucs_separator")
    if core._pkg_version("audio-separator") != "0.23.0":
        pytest.skip("Requires the managed audio-separator 0.23.0 test runtime")
    return torch, arch


def _pass_through_model(torch):
    class PassThrough(torch.nn.Module):
        samplerate = 10
        segment = 1
        sources = ["test"]
        audio_channels = 1

        def __init__(self):
            super().__init__()
            self.test_parameter = torch.nn.Parameter(torch.ones(1))

        def forward(self, mixed):
            return mixed[:, None, :, :] * self.test_parameter

    return PassThrough


@pytest.mark.parametrize("models,shifts,length,counts", [
    (1, 0, 12, [1, 2]),
    (2, 0, 12, [1, 2, 1, 2]),
    (2, 2, 8, [1, 2, 1, 2, 1, 2, 1, 2]),
])
def test_stage_counts_and_unchanged_audio(pinned_demucs, models, shifts, length, counts):
    torch, arch = pinned_demucs
    base_apply = arch.apply_model
    apply_module = sys.modules[base_apply.__module__]

    PassThrough = _pass_through_model(torch)
    members = [PassThrough() for _ in range(models)]
    model = apply_module.BagOfModels(members) if models > 1 else members[0]
    mixed = torch.arange(length).view(1, 1, length).float()
    recorded = []
    observed = core._observed_demucs_apply(base_apply, lambda *step: recorded.append(step))
    actual = observed(model, mixed, shifts=shifts, split=True, overlap=0.25, progress=True)
    original = base_apply(model, mixed, shifts=shifts, split=True, overlap=0.25)
    assert torch.allclose(actual, original)
    # Reports are (completed_in_pass, pass_size, current_pass, total_passes).
    assert [step[0] for step in recorded] == counts
    assert all(step[1] == 2 for step in recorded)
    assert recorded[-1][2:] == (models * max(shifts, 1), models * max(shifts, 1))


def test_ambiguous_shift_geometry_reports_exact_per_pass_counters(pinned_demucs):
    """Random-shift lengths that straddle a split boundary used to suppress all
    progress for the job. The observer now reads each pass's real futures list,
    so ambiguous geometry still reports exact per-pass counters."""
    torch, arch = pinned_demucs
    base_apply = arch.apply_model
    apply_module = sys.modules[base_apply.__module__]

    PassThrough = _pass_through_model(torch)
    # stride = int(0.75 * 10 * 1) = 7; length 12 yields 2 splits, while the
    # maximum shifted length 12 + int(0.5 * 10) = 17 yields 3: ambiguous.
    model = apply_module.BagOfModels([PassThrough(), PassThrough()])
    mixed = torch.arange(12).view(1, 1, 12).float()
    recorded = []
    observed = core._observed_demucs_apply(base_apply, lambda *step: recorded.append(step))
    actual = observed(model, mixed, shifts=2, split=True, overlap=0.25, progress=True)
    original = base_apply(model, mixed, shifts=2, split=True, overlap=0.25, progress=True)
    assert torch.allclose(actual, original)
    assert recorded, "ambiguous shift geometry must still report progress"
    passes = {}
    for count, size, current_pass, total_passes in recorded:
        assert total_passes == 4
        assert size in (2, 3)
        assert 1 <= count <= size
        passes.setdefault(current_pass, []).append((count, size))
    assert sorted(passes) == [1, 2, 3, 4]
    # Every pass counted monotonically up to its own exact size.
    for current_pass, steps in passes.items():
        assert [count for count, _ in steps] == list(range(1, steps[-1][0] + 1))
        assert steps[-1][0] == steps[-1][1]
        assert all(size == steps[0][1] for _, size in steps)


@pytest.mark.parametrize("lengths, totals", [((7, 15), (1, 3)), ((15, 15), (3, 3))])
def test_source_jobs_keep_independent_counter_state(pinned_demucs, lengths, totals):
    torch, arch = pinned_demucs

    class PassThrough(torch.nn.Module):
        samplerate, segment, sources = 10, 1, ["test"]

        def forward(self, mixed):
            return mixed[:, None, :, :]

    overlap = Barrier(2, timeout=5)

    def run(length):
        records = []
        observed = core._observed_demucs_apply(arch.apply_model, lambda *step: records.append(step))
        overlap.wait()
        observed(PassThrough(), torch.ones(1, 1, length), shifts=0, progress=True)
        return records

    with ThreadPoolExecutor(2) as executor:
        records = tuple(executor.map(run, lengths))
    for result, total in zip(records, totals):
        assert result == [(step, total, 1, 1) for step in range(1, total + 1)]


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_failure_or_cancellation_after_a_completed_segment(pinned_demucs, failure):
    torch, arch = pinned_demucs

    class InterruptingModel(torch.nn.Module):
        samplerate, segment, sources = 10, 1, ["test"]
        calls = 0

        def forward(self, mixed):
            self.calls += 1
            if self.calls == 2:
                raise failure
            return mixed[:, None, :, :]

    records = []
    observed = core._observed_demucs_apply(arch.apply_model, lambda *step: records.append(step))
    with pytest.raises(failure):
        observed(InterruptingModel(), torch.ones(1, 1, 15), shifts=0, progress=True)
    assert records == [(1, 3, 1, 1)]


def test_core_separate_emits_worker_protocol(pinned_demucs, monkeypatch, tmp_path):
    torch, arch = pinned_demucs
    import numpy as np

    class PassThrough(torch.nn.Module):
        samplerate, segment, sources = 10, 1, ["drums", "vocals"]

        def forward(self, mixed):
            return mixed[:, None, :, :].repeat(1, 2, 1, 1)

    class Concrete:
        demix_demucs = arch.DemucsSeparator.demix_demucs
        shifts, overlap, segments_enabled = 0, 0.25, True
        torch_device = torch.device("cpu")
        demucs_model_instance = PassThrough()
        logger = core.logging.getLogger(__name__)

    class Separator:
        model_instance = Concrete()
        torch_device = torch.device("cpu")

        def separate(self, input_path):
            actual = self.model_instance.demix_demucs(np.arange(24, dtype=np.float32).reshape(2, 12))
            assert actual.shape == (2, 2, 12)
            output = Path(self.output_dir) / "fixture_(Vocals)_htdemucs.wav"
            output.touch()
            return [str(output)]

    upstream = Separator()
    original_callback = upstream.model_instance.demix_demucs.__func__
    monkeypatch.setattr(core, "select_device", lambda request: ("cpu", "CPU"))
    monkeypatch.setattr(core.StemSeparator, "_get_separator", lambda *a, **k: (upstream, False, "cpu", False))
    for name in ("CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
        monkeypatch.delenv(name, raising=False)
    input_file = tmp_path / "fixture.wav"
    input_file.touch()
    emitted = []
    worker = core.StemSeparator(model="htdemucs", device="auto")
    worker.on_progress = lambda percent, message: emitted.append((percent, message))
    worker.separate(input_file, tmp_path / "out", stems=["vocals"])
    assert [(p, m) for p, m in emitted if m.startswith("Demucs segments")] == [
        (50, "Demucs segments 1/2 pass 1/1 (pass-local)"),
        (99, "Demucs segments 2/2 pass 1/1 (pass-local)"),
    ]
    assert emitted[-1] == (100.0, "Complete")
    assert upstream.model_instance.demix_demucs.__func__ is original_callback


def test_ticker_stops_once_counted_progress_starts(pinned_demucs, monkeypatch, tmp_path):
    """The indeterminate elapsed-time ticker covers model setup and any
    unobservable path, but must go quiet once real counters arrive so the two
    sources never fight over the displayed percent."""
    torch, arch = pinned_demucs
    import numpy as np

    class SlowPassThrough(torch.nn.Module):
        samplerate, segment, sources = 10, 1, ["drums", "vocals"]

        def forward(self, mixed):
            core.time.sleep(0.4)
            return mixed[:, None, :, :].repeat(1, 2, 1, 1)

    class Concrete:
        demix_demucs = arch.DemucsSeparator.demix_demucs
        shifts, overlap, segments_enabled = 0, 0.25, True
        torch_device = torch.device("cpu")
        demucs_model_instance = SlowPassThrough()
        logger = core.logging.getLogger(__name__)

    class Separator:
        model_instance = Concrete()
        torch_device = torch.device("cpu")

        def separate(self, input_path):
            self.model_instance.demix_demucs(np.arange(24, dtype=np.float32).reshape(2, 12))
            output = Path(self.output_dir) / "fixture_(Vocals)_htdemucs.wav"
            output.touch()
            return [str(output)]

    monkeypatch.setattr(core, "select_device", lambda request: ("cpu", "CPU"))
    monkeypatch.setattr(core.StemSeparator, "_get_separator", lambda *a, **k: (Separator(), False, "cpu", False))
    input_file = tmp_path / "fixture.wav"
    input_file.touch()
    emitted = []
    worker = core.StemSeparator(model="htdemucs", device="auto")
    worker.on_progress = lambda percent, message: emitted.append((percent, message))
    worker.separate(input_file, tmp_path / "out", stems=["vocals"])
    demucs_at = next(i for i, (_, m) in enumerate(emitted) if m.startswith("Demucs segments"))
    ticks_after = [m for _, m in emitted[demucs_at:] if m.startswith("Processing (")]
    assert ticks_after == []


def test_pass_local_progress_does_not_show_complete_between_passes():
    import shutil
    import subprocess

    lua = shutil.which("lua")
    if lua is None:
        pytest.skip("Lua is required for the progress consumer")
    renderer = VENDOR.parents[2] / "_internal/STEMwerk_Progress_Render.lua"
    source = f"""
        local progress = assert(loadfile({str(renderer)!r}))()
        local function pct(stage)
            return progress.counterPercent(progress.parseWorkCounter(stage))
        end
        assert(pct('Demucs segments 4/4 pass 1/4 (pass-local)') == 25)
        assert(pct('Demucs segments 1/5 pass 2/4 (pass-local)') == 30)
        assert(pct('Demucs segments 5/5 pass 4/4 (pass-local)') == 100)
        assert(pct('Demucs segments 5/20 pass 1/4') == 25)
    """
    subprocess.run([lua, "-e", source], check=True)
