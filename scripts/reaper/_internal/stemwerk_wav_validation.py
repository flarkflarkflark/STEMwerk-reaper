"""Reusable WAV validation for STEMwerk workflows (Slice 2 v2).

Read-only helpers for validating generated separation-output WAVs, prepared
for the future De-Reverb workflows. Uses only numpy and soundfile, both
already runtime dependencies of every STEMwerk runtime -- no new
dependencies.

Design rules:
  * Never writes, downloads, repairs or modifies anything.
  * Never treats silence as invalid: legitimate separation outputs may be
    silent (a stem with no energy), so no peak/RMS thresholds are imposed.
  * A requested duration check fails closed: invalid expected_duration
    values (zero, negative, NaN, infinity, non-numeric) raise ValueError
    instead of silently skipping the check.
  * Reports the first failure with a stable machine-readable reason code.

Slice 3 safety conditions (documented here, deliberately NOT wired into any
workflow yet):
  * Use a FRESH output directory per run (or delete stale canonical outputs
    before separation): validate_output_set only inspects the paths it is
    given, so a stale "dry.wav" from an earlier run would otherwise
    validate as this run's output.
  * Require all outputs to live in ONE output directory: mixed-directory
    sets can smuggle in files from other runs; the future workflow must
    enforce a single parent directory for every registered stem.
  * Keep canonical_filenames=True so only "<key>.wav" names are accepted.
  * Always pass expected_duration (and expected_channels where the engine
    defines them) so truncated or doubled outputs fail validation.
"""

from dataclasses import dataclass
import math
import os
from pathlib import Path
from typing import Dict, Optional, Tuple

OK_REASON = "ok"

_READ_BLOCK_FRAMES = 65536


@dataclass(frozen=True)
class WavValidationResult:
    ok: bool
    reason: str
    frames: int = 0
    samplerate: int = 0
    channels: int = 0
    duration: float = 0.0


def _fail(reason: str, **info) -> WavValidationResult:
    return WavValidationResult(ok=False, reason=reason, **info)


def _checked_expected_duration(expected_duration):
    """Fail-closed validation of the expected_duration argument.

    None means "no duration check". Any other value must be numeric, finite
    and strictly positive; zero, negative, NaN, infinity and non-numeric
    values raise ValueError so a requested check is never silently skipped.
    """
    if expected_duration is None:
        return None
    try:
        value = float(expected_duration)
    except (TypeError, ValueError):
        raise ValueError(
            "stemwerk_wav_validation: expected_duration must be numeric, got %r"
            % (expected_duration,)
        )
    if not math.isfinite(value) or value <= 0:
        raise ValueError(
            "stemwerk_wav_validation: expected_duration must be finite and > 0, got %r"
            % (expected_duration,)
        )
    return value


def _checked_duration_tolerance(tolerance_seconds, tolerance_frac):
    """Fail-closed validation of the two duration-tolerance arguments.

    Both must be numeric, finite and non-negative. NaN, infinity and
    negative values raise ValueError so a requested tolerance can never be
    silently ignored or silently widened.
    """
    try:
        seconds = float(tolerance_seconds)
    except (TypeError, ValueError):
        raise ValueError(
            "stemwerk_wav_validation: duration_tolerance_seconds must be numeric, got %r"
            % (tolerance_seconds,)
        )
    try:
        frac = float(tolerance_frac)
    except (TypeError, ValueError):
        raise ValueError(
            "stemwerk_wav_validation: duration_tolerance_frac must be numeric, got %r"
            % (tolerance_frac,)
        )
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(
            "stemwerk_wav_validation: duration_tolerance_seconds must be finite and >= 0, got %r"
            % (tolerance_seconds,)
        )
    if not math.isfinite(frac) or frac < 0:
        raise ValueError(
            "stemwerk_wav_validation: duration_tolerance_frac must be finite and >= 0, got %r"
            % (tolerance_frac,)
        )
    return seconds, frac


def validate_wav(
    wav_path,
    *,
    expected_samplerate: Optional[int] = None,
    expected_channels: Optional[int] = None,
    expected_duration: Optional[float] = None,
    expected_format: Optional[str] = None,
    duration_tolerance_seconds: float = 0.5,
    duration_tolerance_frac: float = 0.01,
) -> WavValidationResult:
    """Validate a single generated WAV file.

    Checks, in order:
      1. expected_duration argument sanity (fail-closed, see
         _checked_expected_duration)
      2. file exists and is a regular file
      3. readable by soundfile (missing/truncated/garbage headers rejected)
      4. frame count > 0 and sample rate > 0
      4b. expected container format (for example "WAV"), when provided
      5. expected sample rate, when provided
      6. expected channel count, when provided
      7. duration tolerance against the source audio, when provided
         (tolerance = max(tolerance_seconds, tolerance_frac * expected_duration))
      8. all samples finite (NaN and +/-Inf rejected)

    Silence is explicitly valid. Returns WavValidationResult; raises
    ValueError only for invalid caller arguments.
    """
    expected_duration_value = _checked_expected_duration(expected_duration)
    tolerance_seconds, tolerance_frac = _checked_duration_tolerance(
        duration_tolerance_seconds, duration_tolerance_frac
    )

    path = Path(wav_path)
    if not path.exists():
        return _fail("missing_file:%s" % path.name)
    if not path.is_file():
        return _fail("not_a_file:%s" % path.name)
    import numpy as np
    import soundfile as sf

    try:
        info = sf.info(str(path))
    except Exception as exc:
        return _fail("unreadable_wav:%s:%s" % (path.name, type(exc).__name__))
    frames = int(getattr(info, "frames", 0) or 0)
    samplerate = int(getattr(info, "samplerate", 0) or 0)
    channels = int(getattr(info, "channels", 0) or 0)
    if frames <= 0:
        return _fail("empty_wav:%s" % path.name, frames=0, samplerate=samplerate, channels=channels)
    if samplerate <= 0:
        return _fail("invalid_samplerate:%s" % path.name, frames=frames, channels=channels)
    duration = frames / float(samplerate)
    if expected_format is not None:
        actual_format = str(getattr(info, "format", "") or "")
        if actual_format.upper() != str(expected_format).upper():
            return _fail(
                "format_mismatch:%s:%s_vs_%s" % (path.name, actual_format or "unknown", expected_format),
                frames=frames, samplerate=samplerate, channels=channels, duration=duration,
            )
    if expected_samplerate is not None and samplerate != int(expected_samplerate):
        return _fail(
            "samplerate_mismatch:%s:%d_vs_%d" % (path.name, samplerate, int(expected_samplerate)),
            frames=frames, samplerate=samplerate, channels=channels, duration=duration,
        )
    if expected_channels is not None and channels != int(expected_channels):
        return _fail(
            "channel_count_mismatch:%s:%d_vs_%d" % (path.name, channels, int(expected_channels)),
            frames=frames, samplerate=samplerate, channels=channels, duration=duration,
        )
    if expected_duration_value is not None:
        tolerance = max(tolerance_seconds, tolerance_frac * expected_duration_value)
        if abs(duration - expected_duration_value) > tolerance:
            return _fail(
                "duration_mismatch:%s:%.3fs_vs_%.3fs"
                % (path.name, duration, expected_duration_value),
                frames=frames, samplerate=samplerate, channels=channels, duration=duration,
            )
    try:
        with sf.SoundFile(str(path)) as handle:
            while True:
                block = handle.read(_READ_BLOCK_FRAMES, dtype="float32", always_2d=True)
                if block is None or len(block) == 0:
                    break
                if not np.isfinite(np.asarray(block, dtype=np.float32)).all():
                    return _fail(
                        "non_finite_samples:%s" % path.name,
                        frames=frames, samplerate=samplerate, channels=channels, duration=duration,
                    )
    except Exception as exc:
        return _fail(
            "read_failed:%s:%s" % (path.name, type(exc).__name__),
            frames=frames, samplerate=samplerate, channels=channels, duration=duration,
        )
    return WavValidationResult(
        ok=True, reason=OK_REASON,
        frames=frames, samplerate=samplerate, channels=channels, duration=duration,
    )


def validate_output_set(
    stems: Dict[str, str],
    expected_keys: Tuple[str, ...],
    *,
    canonical_filenames: bool = True,
    **validate_kwargs,
) -> WavValidationResult:
    """Validate a workflow output set (prepared for future workflows).

    Enforces, in order:
      1. the key set matches expected_keys exactly (sorted comparison)
      2. every registered output exists at a canonical "<key>.wav" filename
         when canonical_filenames is enabled
      3. every registered output passes validate_wav(**validate_kwargs)

    Returns the first failure. Sibling files and silence are intentionally
    not inspected; see the module docstring for the Slice 3 safety
    conditions (fresh directory, single parent, duration/channel checks).
    """
    expected = tuple(str(key) for key in expected_keys)
    actual = sorted(str(key) for key in (stems or {}))
    if actual != sorted(expected):
        return _fail(
            "output_keys_mismatch:expected_%s:got_%s"
            % ("+".join(sorted(expected)), "+".join(actual) if actual else "none")
        )
    for key in expected:
        value = stems.get(key)
        if not value:
            return _fail("missing_output:%s" % key)
        if canonical_filenames and Path(value).name != "%s.wav" % key:
            return _fail("unexpected_filename:%s:%s" % (key, Path(value).name))
    for key in expected:
        result = validate_wav(stems[key], **validate_kwargs)
        if not result.ok:
            return _fail(
                "%s:%s" % (key, result.reason),
                frames=result.frames, samplerate=result.samplerate,
                channels=result.channels, duration=result.duration,
            )
    return WavValidationResult(ok=True, reason=OK_REASON)


def _is_within(root: Path, path: Path) -> bool:
    """True when path is equal to, or a descendant of, root."""
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def check_output_layout(
    stems: Dict[str, str],
    output_root,
    expected_keys: Tuple[str, ...],
    *,
    canonical_filenames: bool = True,
):
    """Fail-closed layout safety for a workflow output set.

    Verifies, BEFORE any content validation, that the registered outputs are
    safe to consume:

      1. the key set matches expected_keys exactly (sorted comparison)
      2. every value is a regular, non-symlink, non-hardlinked file
      3. every resolved path lives INSIDE output_root
      4. no duplicate (resolved) paths
      5. canonical "<key>.wav" filenames when canonical_filenames is enabled

    Returns the first violation as a reason string, or None when the layout
    is safe. Read-only: never writes, deletes or repairs.
    """
    expected = tuple(str(key) for key in expected_keys)
    actual = sorted(str(key) for key in (stems or {}))
    if actual != sorted(expected):
        return (
            "output_keys_mismatch:expected_%s:got_%s"
            % ("+".join(sorted(expected)), "+".join(actual) if actual else "none")
        )
    root = Path(output_root).resolve()
    seen_paths = set()
    for key in expected:
        value = stems.get(key)
        if not value:
            return "missing_output:%s" % key
        path = Path(value)
        if canonical_filenames and path.name != "%s.wav" % key:
            return "unexpected_filename:%s:%s" % (key, path.name)
        if path.is_symlink() or not path.is_file():
            return "not_a_regular_file:%s:%s" % (key, path.name)
        try:
            link_count = os.lstat(path).st_nlink
        except OSError as exc:
            return "unreadable_output:%s:%s" % (key, type(exc).__name__)
        if link_count != 1:
            # A hardlinked output shares its inode with another path, so a
            # later in-place write or delete could touch a file we do not own.
            return "hardlinked_output:%s:%s" % (key, path.name)
        try:
            resolved = path.resolve()
        except Exception as exc:
            return "unresolvable_path:%s:%s" % (key, type(exc).__name__)
        if not _is_within(root, resolved):
            return "path_outside_output_dir:%s:%s" % (key, path.name)
        if str(resolved) in seen_paths:
            return "duplicate_output_path:%s" % resolved
        seen_paths.add(str(resolved))
    return None


_AUDIO_EXTENSIONS = frozenset((
    ".wav", ".wave", ".w64", ".rf64", ".flac", ".mp3", ".ogg", ".oga", ".opus",
    ".m4a", ".aac", ".aif", ".aiff", ".aifc", ".wma", ".caf",
))


def find_unexpected_entries(output_root, allowed_names) -> list:
    """Names in output_root that are not an expected output (fail-closed scan).

    Read-only. An entry is unexpected when its name is not in allowed_names
    AND it is a directory, a symlink (even a dangling one), or a file with
    an audio extension. Extensions are compared case-insensitively, so
    "EXTRA.WAV" and "x.Flac" count; names are compared exactly. Other plain
    non-audio files are not outputs and are ignored. Returns a sorted list.
    """
    allowed = set(str(name) for name in allowed_names)
    unexpected = []
    for entry in Path(output_root).iterdir():
        if entry.name in allowed:
            continue
        if entry.is_symlink() or entry.is_dir() or entry.suffix.lower() in _AUDIO_EXTENSIONS:
            unexpected.append(entry.name)
    return sorted(unexpected)
