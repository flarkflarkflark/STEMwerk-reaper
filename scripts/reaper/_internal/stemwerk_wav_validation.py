"""Reusable WAV validation for STEMwerk workflows (Slice 2 v2).

Read-only helpers for validating generated separation-output WAVs, prepared
for the future De-Reverb workflows. Uses only numpy and soundfile, both
already runtime dependencies of every STEMwerk runtime -- no new
dependencies.

Design rules:
  * WAV checks only read. The optional background supervisor publishes a
    separate validation receipt in the job directory.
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


_PLUS_OUTPUTS = {
    "vocals_hq": ("vocals", "instrumental"),
    "vocal_dereverb": ("dry_vocal", "vocal_reverb", "instrumental"),
}


def validate_dereverb_preimport(run_dir, stdout_file, exit_file, done_file,
                               input_file, run_id, job_id=None, *, workflow="dereverb"):
    """Read-only, strict final check of one completed De-Reverb run.

    The worker creates an exclusive child directory and records its run id in
    the sidecar. This check binds that sidecar, the exact stdout paths, the
    input fixture, and the actual decoded WAV samples before REAPER sees them.
    """
    import json
    import re
    import soundfile as sf

    def read_limited(path):
        with open(path, "rb") as handle:
            data = handle.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("oversize_control_file")
        return data.decode("utf-8", "strict")

    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_json_key")
            result[key] = value
        return result

    def bad_constant(value):
        raise ValueError("invalid_json_constant:%s" % value)

    def strict_json(text):
        return json.loads(text, object_pairs_hook=unique_pairs,
                          parse_constant=bad_constant)

    if not run_id or not isinstance(run_id, str):
        raise ValueError("missing_run_id")
    root = Path(run_dir)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid_run_dir")
    root = root.resolve(strict=True)
    for path in (stdout_file, exit_file, done_file, input_file):
        if path is None:  # the worker's own check: the launcher writes these after it has left
            continue
        target = Path(path)
        if target.is_symlink() or target.parent.resolve(strict=True) != root:
            raise ValueError("control_path_outside_run")
    if exit_file is not None and read_limited(exit_file).strip() != "0":
        raise ValueError("exit_nonzero")
    if done_file is not None and read_limited(done_file).strip() != "DONE":
        raise ValueError("done_not_success")
    lines = [line.strip() for line in read_limited(stdout_file).splitlines()
             if line.lstrip().startswith("{")]
    if len(lines) != 1:
        raise ValueError("result_count_invalid")
    stems = strict_json(lines[0])
    if workflow in _PLUS_OUTPUTS:
        if job_id is not None:
            context = root / "worker_context.json"
            if context.is_symlink() or not context.is_file():
                raise ValueError("worker_context_missing")
            context_data = strict_json(read_limited(context))
            if (not isinstance(context_data, dict) or context_data.get("schema") != 1
                    or context_data.get("run_id") != run_id or context_data.get("job_id") != job_id
                    or context_data.get("run_dir_name") != root.parent.name or root.name != job_id):
                raise ValueError("worker_context_identity_mismatch")
        return _validate_plus_preimport(workflow, root, stems, input_file, run_id, read_limited, strict_json, job_id)
    if workflow != "dereverb":
        raise ValueError("workflow_invalid")
    if not isinstance(stems, dict) or set(stems) != {"dry", "reverb"}:
        raise ValueError("output_keys_invalid")
    if any(not isinstance(p, str) or not p for p in stems.values()):
        raise ValueError("output_path_invalid")
    dry, reverb = (Path(stems[key]) for key in ("dry", "reverb"))
    if not dry.is_absolute() or not reverb.is_absolute():
        raise ValueError("output_path_not_absolute")
    if ".." in dry.parts or ".." in reverb.parts:
        raise ValueError("output_path_traversal")
    parent = dry.parent
    if parent != reverb.parent or parent.parent != root:
        raise ValueError("output_not_in_current_run")
    if not re.fullmatch(r"dereverb_[0-9]+_[0-9]+", parent.name):
        raise ValueError("output_run_dir_invalid")
    if parent.is_symlink() or parent.resolve(strict=True) != parent:
        raise ValueError("output_run_dir_symlink")
    if dry.name != "dry.wav" or reverb.name != "reverb.wav":
        raise ValueError("output_filename_invalid")
    layout = check_output_layout(stems, parent, ("dry", "reverb"))
    if layout:
        raise ValueError("output_layout:%s" % layout)
    metadata_path = parent / "dereverb_source_metadata.json"
    if metadata_path.is_symlink() or not metadata_path.is_file():
        raise ValueError("metadata_missing")
    meta = strict_json(read_limited(metadata_path))
    if not isinstance(meta, dict) or meta.get("schema") != 1:
        raise ValueError("metadata_schema_invalid")
    if meta.get("run_id") != run_id:
        raise ValueError("metadata_run_id_mismatch")
    source = meta.get("source") or {}
    engine = meta.get("engine_output") or {}
    if source.get("path") != str(Path(input_file).resolve(strict=True)):
        raise ValueError("metadata_source_mismatch")
    source_info = sf.info(str(input_file))
    expected_duration = source_info.frames / float(source_info.samplerate)
    if source.get("frames") != source_info.frames or abs(float(source.get("duration_seconds", -1)) - expected_duration) > 0.001:
        raise ValueError("metadata_input_mismatch")
    if engine.get("format") != "WAV" or engine.get("samplerate") != 44100 or engine.get("channels") != 2:
        raise ValueError("metadata_engine_mismatch")
    extra = find_unexpected_entries(parent, {"dry.wav", "reverb.wav", metadata_path.name})
    if extra:
        raise ValueError("unexpected_outputs:%s" % ",".join(extra))
    checked = {}
    for key in ("dry", "reverb"):
        checked[key] = validate_wav(stems[key], expected_format="WAV",
                                    expected_samplerate=44100, expected_channels=2,
                                    expected_duration=expected_duration)
        if not checked[key].ok:
            raise ValueError("invalid_%s:%s" % (key, checked[key].reason))
    if checked["dry"].frames != checked["reverb"].frames or checked["dry"].frames != engine.get("frames"):
        raise ValueError("output_frames_mismatch")
    return str(dry), str(reverb)


def _validate_plus_preimport(workflow, root, stems, input_file, run_id, read_limited, strict_json, job_id=None):
    import re
    import soundfile as sf

    keys = _PLUS_OUTPUTS[workflow]
    if not isinstance(stems, dict) or set(stems) != set(keys):
        raise ValueError("output_keys_invalid")
    if any(not isinstance(value, str) or not value for value in stems.values()):
        raise ValueError("output_path_invalid")
    paths = tuple(Path(stems[key]) for key in keys)
    if any(not path.is_absolute() or ".." in path.parts for path in paths):
        raise ValueError("output_path_invalid")
    output_dir = paths[0].parent
    if any(path.parent != output_dir for path in paths):
        raise ValueError("output_not_in_current_run")
    nested = output_dir.name == "outputs"
    run = output_dir.parent if nested else output_dir
    if (workflow == "vocal_dereverb" and not nested) or run.parent != root:
        raise ValueError("output_not_in_current_run")
    if not re.fullmatch(re.escape(workflow) + r"_[A-Za-z0-9_]+", run.name):
        raise ValueError("output_run_dir_invalid")
    if any(directory.is_symlink() or directory.resolve(strict=True) != directory
           for directory in (run, output_dir)):
        raise ValueError("output_run_dir_symlink")
    if reason := check_output_layout(stems, output_dir, keys):
        raise ValueError(f"output_layout:{reason}")
    expected_names = {path.name for path in paths}
    if nested:
        if {path.name for path in output_dir.iterdir()} != expected_names:
            raise ValueError("unexpected_outputs")
    elif find_unexpected_entries(output_dir, expected_names):
        raise ValueError("unexpected_outputs")

    metadata_path = run / f"{workflow}_source_metadata.json"
    if metadata_path.is_symlink() or not metadata_path.is_file():
        raise ValueError("metadata_missing")
    meta = strict_json(read_limited(metadata_path))
    if not isinstance(meta, dict) or meta.get("schema") != 1:
        raise ValueError("metadata_schema_invalid")
    if meta.get("run_id") != run_id:
        raise ValueError("metadata_run_id_mismatch")
    if job_id is not None and meta.get("job_id") != job_id:
        raise ValueError("metadata_job_id_mismatch")
    source = meta["source"]
    engine = meta["engine_output"]
    if source["path"] != str(Path(input_file).resolve(strict=True)):
        raise ValueError("metadata_source_mismatch")
    source_info = sf.info(str(input_file))
    frames, rate, channels = source_info.frames, source_info.samplerate, source_info.channels
    if (frames, rate, channels) != (source["frames"], source["samplerate"], source["channels"]):
        raise ValueError("metadata_input_mismatch")
    expected_frames = max(1, (frames * 44100 + rate // 2) // rate)
    if (engine["format"], engine["subtype"], engine["samplerate"], engine["channels"], engine["frames"]) != (
        "WAV", "FLOAT", 44100, 2, expected_frames,
    ):
        raise ValueError("metadata_engine_mismatch")
    for path in paths:
        result = validate_wav(path, expected_format="WAV", expected_samplerate=44100, expected_channels=2)
        if not result.ok:
            raise ValueError(f"invalid_output:{path.name}:{result.reason}")
        if sf.info(path).subtype != "FLOAT":
            raise ValueError(f"output_subtype_invalid:{path.name}")
        if result.frames != expected_frames:
            raise ValueError(f"output_frames_mismatch:{path.name}")
    return tuple(str(path) for path in paths)


def _dereverb_preimport_cli(argv, *, workflow="dereverb"):
    import sys
    # REAPER counts the answer's path lengths in UTF-8; a console-less Python on Windows writes in the ANSI code page.
    sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) != 6 and not (workflow in _PLUS_OUTPUTS and len(argv) == 7):
        print("ERROR:invalid_arguments")
        return 2
    try:
        outputs = validate_dereverb_preimport(*argv, workflow=workflow)
    except Exception as exc:
        print("ERROR:%s" % str(exc).replace("\n", " ")[:200])
        return 2
    sys.stdout.write(_approval(outputs))
    return 0


def _approval(outputs):
    return "OK:" + "".join(f"{len(path.encode('utf-8'))}:{path}" for path in outputs)


def publish_worker_approval(workflow, run_dir, stdout_file, input_file, run_id, job_id=None):
    """The same check, run by the worker before it leaves, so REAPER need not start Python again.

    The answer is named after the run (and the queued job) it belongs to. REAPER accepts it only together
    with exit code 0 and the DONE marker, which it reads itself.
    """
    import re

    if workflow not in _PLUS_OUTPUTS:
        raise ValueError("workflow_invalid")
    outputs = validate_dereverb_preimport(run_dir, stdout_file, None, None, input_file, run_id, job_id,
                                          workflow=workflow)
    names = [re.sub(r"[^A-Za-z0-9-]", "", value) for value in (run_id, job_id) if value]
    receipt = Path(run_dir) / f"plus_validation_worker_{'_'.join(names)}.receipt"
    temporary = receipt.with_suffix(receipt.suffix + ".tmp")
    with temporary.open("xb") as stream:
        stream.write(b"0\n" + _approval(outputs).encode("utf-8"))
    os.replace(temporary, receipt)


_PLUS_VALIDATOR_TIMEOUT_SECONDS = 120


def _supervise_plus_validation(command, receipt, *, timeout=_PLUS_VALIDATOR_TIMEOUT_SECONDS):
    """Bound the read-only validator and publish its final response atomically."""
    import subprocess
    import time

    cancel = receipt.with_suffix(receipt.suffix + ".cancel")
    if cancel.exists():
        return
    deadline = time.monotonic() + timeout
    code, output = 2, b"ERROR:validator_launch_failed"
    try:
        worker = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except OSError:
        pass
    else:
        try:
            while not cancel.exists():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    output = b"ERROR:validator_timeout"
                    break
                try:
                    output, _ = worker.communicate(timeout=min(0.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
                code = worker.returncode
                break
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()
    if cancel.exists():
        return
    temporary = receipt.with_suffix(receipt.suffix + ".tmp")
    with temporary.open("xb") as stream:
        stream.write(f"{code}\n".encode("ascii") + output)
    os.replace(temporary, receipt)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 3 and sys.argv[1] == "--plus-preimport-background":
        receipt, workflow, *args = sys.argv[2:]
        if workflow not in _PLUS_OUTPUTS or len(args) not in {6, 7}:
            raise SystemExit(2)
        directory = Path(args[0]).resolve(strict=True)
        receipt = Path(receipt)
        if receipt.parent.resolve(strict=True) != directory or not receipt.name.startswith("plus_validation_"):
            raise SystemExit(2)
        _supervise_plus_validation(
            [sys.executable, "-B", __file__, "--plus-preimport", workflow, *args], receipt,
        )
        raise SystemExit(0)
    if len(sys.argv) > 2 and sys.argv[1] == "--plus-preimport" and sys.argv[2] in _PLUS_OUTPUTS:
        raise SystemExit(_dereverb_preimport_cli(sys.argv[3:], workflow=sys.argv[2]))
    if len(sys.argv) > 1 and sys.argv[1] == "--dereverb-preimport":
        raise SystemExit(_dereverb_preimport_cli(sys.argv[2:]))
    raise SystemExit(2)
