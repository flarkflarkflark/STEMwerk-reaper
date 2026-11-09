from __future__ import annotations

import hashlib
import inspect
import math
import os
import re
import sys
import threading
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple, Union
import yaml

from .devices import runtime_kind_for_device, select_device
from .models import resolve_audio_separator_model_id, resolve_model_name
from .progress import ProgressCallback


def _pkg_version(dist_name: str) -> Optional[str]:
    """Return installed version for a distribution name (best-effort)."""
    try:
        try:
            from importlib.metadata import version
        except Exception:
            from importlib_metadata import version  # type: ignore
        return version(dist_name)
    except Exception:
        return None


def _has_torch_directml() -> bool:
    try:
        import torch_directml  # noqa: F401

        return True
    except Exception:
        return False


def _has_onnxruntime_directml_provider() -> bool:
    try:
        import onnxruntime as ort

        return "DmlExecutionProvider" in (ort.get_available_providers() or [])
    except Exception:
        return False


def _resolve_directml_device(device_id: str) -> Tuple[str, bool, int]:
    dml_index = 0
    if ":" in device_id:
        try:
            dml_index = int(device_id.split(":")[1])
        except Exception:
            dml_index = 0

    try:
        import torch_directml  # noqa: F401
        return f"privateuseone:{dml_index}", True, dml_index
    except Exception:
        ort_dml = (
            _pkg_version("onnxruntime-directml")
            or _pkg_version("onnxruntime-gpu")
            or _pkg_version("onnxruntime")
        )
        if ort_dml:
            warnings.warn(
                "DirectML requested but torch-directml not installed; using ONNX Runtime DirectML."
            )
            return f"privateuseone:{dml_index}", True, dml_index
        warnings.warn(
            "DirectML requested but neither torch-directml nor onnxruntime-directml are installed; using CPU."
        )
        return "cpu", False, dml_index


QUALITY_PRESETS = {"fast": 0, "normal": 1, "best": 2}
DEFAULT_QUALITY = "normal"
MPS_DEMUCS_SEGMENT_SIZE = 2

_SEPARATOR_CACHE: Dict[Tuple[str, str, bool, int, Union[int, str]], Any] = {}
_SEPARATOR_CACHE_LOCK = threading.Lock()
# Attribute stamped on the audio-separator instance recording how DirectML was
# established: "native" (configured at construction), "legacy" (post-construction
# compatibility override) or "" (not a DirectML run).
_DIRECTML_MODE_ATTR = "_stemwerk_directml_mode"

_SEPARATOR_OUTPUT_TOKEN_RE = re.compile(
    r"(?:^|_)\((?P<label>[^()]+)\)(?:_[^()]*)?$"
)
_SEPARATOR_OUTPUT_STEM_IDENTITIES = {
    "vocals": "vocals",
    "vocal": "vocals",
    "drums": "drums",
    "drum": "drums",
    "bass": "bass",
    "other": "other",
    "no_vocals": "other",
    "instrumental": "other",
    "guitar": "guitar",
    "piano": "piano",
    "keys": "piano",
}


def _separator_output_stem_identity(
    output_file: Union[str, Path],
    extra_identities: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    """Return the exact separator-generated stem identity from a filename."""
    filename_stem = Path(output_file).stem
    match = _SEPARATOR_OUTPUT_TOKEN_RE.search(filename_stem)
    # Some supported/legacy separator paths return a canonical bare filename
    # such as ``drums.wav``. Exact-name fallback preserves that contract while
    # still preventing source-basename substrings from influencing identity.
    label = match.group("label") if match is not None else filename_stem
    label = label.strip().casefold()
    identity = _SEPARATOR_OUTPUT_STEM_IDENTITIES.get(label)
    if identity is None and extra_identities:
        # Opt-in, exact, case-folded label match (never a substring match).
        identity = extra_identities.get(label)
    return identity


def _map_separator_output_files(
    output_files: Sequence[Union[str, Path]],
    output_path: Path,
    required_stems: Optional[Sequence[str]] = None,
    extra_identities: Optional[Dict[str, str]] = None,
) -> Dict[str, Path]:
    """Map separator outputs by generated token, rejecting duplicates/misses."""
    result: Dict[str, Path] = {}
    for candidate in output_files:
        output_file = Path(candidate)
        if not output_file.is_absolute():
            output_file = output_path / output_file

        identity = _separator_output_stem_identity(output_file, extra_identities)
        if identity is None:
            continue
        if identity in result:
            raise ValueError(
                "Duplicate separator output stem identity "
                f"{identity!r}: {result[identity].name!r}, {output_file.name!r}"
            )
        result[identity] = output_file

    if required_stems:
        required = {str(stem).strip().casefold() for stem in required_stems}
        missing = sorted(required.difference(result))
        if missing:
            raise RuntimeError(
                "Missing required separator output stem identities: " + ", ".join(missing)
            )
        result = {name: path for name, path in result.items() if name in required}

    return result


def _mark_directml_mode(separator: Any, mode: str) -> None:
    try:
        setattr(separator, _DIRECTML_MODE_ATTR, mode)
    except Exception:
        pass
DEMUCS_MODEL_ALIASES = {"htdemucs", "htdemucs_ft", "htdemucs_6s", "hdemucs_mmi"}


def _default_model_cache_dir() -> str:
    override = os.environ.get("AUDIO_SEPARATOR_MODEL_DIR")
    if override:
        return override

    home = Path.home()
    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            return str(Path(local_appdata) / "STEMwerk" / "models")
        return str(home / "AppData" / "Local" / "STEMwerk" / "models")

    if sys.platform == "darwin":
        return str(home / "Library" / "Application Support" / "STEMwerk" / "models")

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        return str(Path(xdg_data_home) / "STEMwerk" / "models")
    return str(home / ".local" / "share" / "STEMwerk" / "models")


def _is_demucs_model_alias(model_name: Optional[str]) -> bool:
    candidate = str(model_name or "").strip().lower()
    if not candidate:
        return False
    return Path(candidate).stem in DEMUCS_MODEL_ALIASES


def _supported_model_contains(supported_model_files_grouped: Dict[str, Any], requested_name: str) -> bool:
    requested = str(requested_name or "").strip()
    if not requested:
        return False
    for model_list in supported_model_files_grouped.values():
        if not isinstance(model_list, dict):
            continue
        for model_download_list in model_list.values():
            if isinstance(model_download_list, str):
                if model_download_list == requested:
                    return True
                continue
            if not isinstance(model_download_list, dict):
                continue
            for file_name, file_url in model_download_list.items():
                if file_name == requested or file_url == requested:
                    return True
    return False


def _resolve_audio_separator_model_name(separator: Any, model_name: str) -> str:
    requested = str(model_name or "").strip()
    if not _is_demucs_model_alias(requested):
        return requested
    preferred = resolve_audio_separator_model_id(requested)

    supported_model_files_grouped: Dict[str, Any] = {}
    try:
        supported = separator.list_supported_model_files()
        if isinstance(supported, dict):
            supported_model_files_grouped = supported
    except Exception:
        supported_model_files_grouped = {}

    if _supported_model_contains(supported_model_files_grouped, preferred):
        return preferred

    model_file_dir = Path(str(getattr(separator, "model_file_dir", "") or _default_model_cache_dir()))
    if (model_file_dir / preferred).is_file():
        warnings.warn(
            f"Demucs identifier '{requested}' is absent from the audio-separator catalog; using local asset '{preferred}'."
        )
        return preferred

    return preferred


def _should_load_local_demucs_asset(requested_model_name: str, resolved_model_name: str, separator: Any) -> bool:
    if not _is_demucs_model_alias(requested_model_name):
        return False
    candidate = str(resolved_model_name or "").strip()
    if not candidate.lower().endswith(".yaml"):
        return False
    model_file_dir = Path(str(getattr(separator, "model_file_dir", "") or _default_model_cache_dir()))
    return (model_file_dir / candidate).is_file()


def _load_local_demucs_asset(separator: Any, requested_model_name: str, resolved_model_name: str) -> None:
    from audio_separator.separator.architectures.demucs_separator import DemucsSeparator

    model_file_dir = Path(str(getattr(separator, "model_file_dir", "") or _default_model_cache_dir()))
    model_path = (model_file_dir / str(resolved_model_name or "").strip()).resolve()
    model_data = yaml.safe_load(model_path.read_text(encoding="utf-8")) or {}
    common_params = {
        "logger": separator.logger,
        "log_level": separator.log_level,
        "torch_device": separator.torch_device,
        "torch_device_cpu": separator.torch_device_cpu,
        "torch_device_mps": separator.torch_device_mps,
        "onnx_execution_provider": separator.onnx_execution_provider,
        "model_name": Path(str(requested_model_name or "")).stem,
        "model_path": str(model_path),
        "model_data": model_data,
        "output_format": separator.output_format,
        "output_bitrate": separator.output_bitrate,
        "output_dir": separator.output_dir,
        "normalization_threshold": separator.normalization_threshold,
        "amplification_threshold": separator.amplification_threshold,
        "output_single_stem": separator.output_single_stem,
        "invert_using_spec": separator.invert_using_spec,
        "sample_rate": separator.sample_rate,
        "use_soundfile": separator.use_soundfile,
    }
    separator.model_instance = DemucsSeparator(
        common_config=common_params,
        arch_config=separator.arch_specific_params["Demucs"],
    )
    separator.model_friendly_name = f"Demucs local asset: {Path(str(requested_model_name or '')).stem}"


# ---------------------------------------------------------------------------
# Opt-in local-only MDX-Net loading
# ---------------------------------------------------------------------------
# audio-separator's Separator.load_model() always calls download_model_files()
# and then looks the model file's MD5 up in UVR's model-data JSON, which it
# downloads when absent. Neither is acceptable during processing
# (STEMWERK_PROCESSING_MAY_DOWNLOAD=no replaces download_model_files with a
# blocker). This loader reproduces only the part of load_model() that builds
# the MDX architecture instance (inspected in audio-separator 0.23.0 and
# 0.24.4, where the MDX code path is identical) from a caller-supplied,
# pinned parameter set, after proving the model file matches the pinned MD5.
# It never touches the network, never falls back to another model, and fails
# closed on any unverified input. Other audio-separator versions are refused.
_LOCAL_MDX_AUDIO_SEPARATOR_VERSIONS = ("0.23.0", "0.24.4")
_LOCAL_MDX_ARCH_KEYS = ("hop_length", "segment_size", "overlap", "batch_size", "enable_denoise")
_LOCAL_MDX_MODEL_DATA_KINDS = {
    "compensate": float,
    "mdx_dim_f_set": int,
    "mdx_dim_t_set": int,
    "mdx_n_fft_scale_set": int,
    "primary_stem": str,
}
_LOCAL_MDX_MD5_TAIL_BYTES = 10000 * 1024


def _validate_local_mdx_spec(spec: Any) -> Tuple[str, Dict[str, Any], Dict[str, str]]:
    """Strictly validate a pinned local MDX spec; return (md5, model_data, identities)."""
    if not isinstance(spec, dict):
        raise ValueError("local_mdx_spec_invalid:not_a_mapping")
    md5 = spec.get("md5")
    if not (isinstance(md5, str) and re.fullmatch(r"[0-9a-f]{32}", md5)):
        raise ValueError("local_mdx_spec_invalid:md5")
    data = spec.get("model_data")
    if not isinstance(data, dict) or set(data) != set(_LOCAL_MDX_MODEL_DATA_KINDS):
        raise ValueError("local_mdx_spec_invalid:model_data_keys")
    clean: Dict[str, Any] = {}
    for key, kind in _LOCAL_MDX_MODEL_DATA_KINDS.items():
        value = data[key]
        if kind is float:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("local_mdx_spec_invalid:%s" % key)
            value = float(value)
            if not math.isfinite(value) or value <= 0:
                raise ValueError("local_mdx_spec_invalid:%s" % key)
        elif kind is int:
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("local_mdx_spec_invalid:%s" % key)
        else:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("local_mdx_spec_invalid:%s" % key)
        clean[key] = value
    if clean["mdx_dim_t_set"] > 16:
        raise ValueError("local_mdx_spec_invalid:mdx_dim_t_set")
    raw_identities = spec.get("stem_identities")
    if not isinstance(raw_identities, dict) or not raw_identities:
        raise ValueError("local_mdx_spec_invalid:stem_identities")
    identities: Dict[str, str] = {}
    for label, identity in raw_identities.items():
        if not (isinstance(label, str) and isinstance(identity, str) and label.strip() and identity.strip()):
            raise ValueError("local_mdx_spec_invalid:stem_identities")
        identities[label.strip().casefold()] = identity.strip().casefold()
    return md5, clean, identities


def _model_file_md5(path: Path) -> str:
    """MD5 exactly as UVR and audio-separator compute it (last 10000 KiB)."""
    try:
        digest = hashlib.md5(usedforsecurity=False)
    except TypeError:
        digest = hashlib.md5()
    size = path.stat().st_size
    with open(path, "rb") as handle:
        if size > _LOCAL_MDX_MD5_TAIL_BYTES:
            handle.seek(-_LOCAL_MDX_MD5_TAIL_BYTES, 2)
        digest.update(handle.read())
    return digest.hexdigest()


def _local_mdx_arch_params(separator: Any) -> Dict[str, Any]:
    """MDX architecture parameters: the installed library's own defaults.

    StemSeparator constructs Separator with mdx_params={"device": ...}, which
    replaces the library defaults, so overlap/hop_length/segment_size would be
    None. The defaults are read from the live Separator.__init__ signature
    (never hard-coded); any recognised key already configured is kept.
    """
    defaults = None
    try:
        parameter = inspect.signature(type(separator).__init__).parameters.get("mdx_params")
        defaults = parameter.default if parameter is not None else None
    except (TypeError, ValueError):
        defaults = None
    if not isinstance(defaults, dict) or any(key not in defaults for key in _LOCAL_MDX_ARCH_KEYS):
        raise RuntimeError("local_mdx_arch_defaults_unavailable")
    arch = {key: defaults[key] for key in _LOCAL_MDX_ARCH_KEYS}
    configured_all = getattr(separator, "arch_specific_params", None)
    configured = configured_all.get("MDX") if isinstance(configured_all, dict) else None
    if isinstance(configured, dict):
        for key in _LOCAL_MDX_ARCH_KEYS:
            if key in configured:
                arch[key] = configured[key]
    return arch


def _load_local_mdx_asset(separator: Any, requested_model_name: str, spec: Any) -> None:
    version = _pkg_version("audio-separator")
    if version not in _LOCAL_MDX_AUDIO_SEPARATOR_VERSIONS:
        raise RuntimeError("local_mdx_unsupported_audio_separator_version:%s" % (version or "unknown"))
    expected_md5, model_data, _identities = _validate_local_mdx_spec(spec)
    name = str(requested_model_name or "").strip()
    if not name or Path(name).name != name:
        raise ValueError("local_mdx_invalid_model_name")
    model_file_dir = Path(str(getattr(separator, "model_file_dir", "") or _default_model_cache_dir()))
    model_path = model_file_dir / name
    if model_path.is_symlink() or not model_path.is_file():
        raise RuntimeError("local_mdx_model_missing:%s" % model_path)
    actual_md5 = _model_file_md5(model_path)
    if actual_md5 != expected_md5:
        raise RuntimeError("local_mdx_model_hash_mismatch:expected_%s:got_%s" % (expected_md5, actual_md5))
    from audio_separator.separator.architectures.mdx_separator import MDXSeparator

    arch_params = _local_mdx_arch_params(separator)
    common_params = {
        "logger": separator.logger,
        "log_level": separator.log_level,
        "torch_device": separator.torch_device,
        "torch_device_cpu": separator.torch_device_cpu,
        "torch_device_mps": separator.torch_device_mps,
        "onnx_execution_provider": separator.onnx_execution_provider,
        "model_name": name.split(".")[0],
        "model_path": str(model_path),
        "model_data": dict(model_data),
        "output_format": separator.output_format,
        "output_bitrate": separator.output_bitrate,
        "output_dir": separator.output_dir,
        "normalization_threshold": separator.normalization_threshold,
        "amplification_threshold": separator.amplification_threshold,
        "output_single_stem": separator.output_single_stem,
        "invert_using_spec": separator.invert_using_spec,
        "sample_rate": separator.sample_rate,
        "use_soundfile": separator.use_soundfile,
    }
    separator.model_instance = MDXSeparator(common_config=common_params, arch_config=arch_params)
    separator.model_friendly_name = "MDX local asset: %s" % name.split(".")[0]


def _processing_downloads_disabled() -> bool:
    value = os.environ.get("STEMWERK_PROCESSING_MAY_DOWNLOAD", "")
    return value.strip().lower() in {"0", "false", "no"}


def _disable_separator_downloads(separator: Any) -> None:
    def blocked_download(model_filename: str):
        raise RuntimeError(
            "processing_download_blocked: required model asset is not installed; run STEMwerk Setup Repair"
        )

    try:
        separator.download_model_files = blocked_download
    except Exception:
        pass


_WRITER_PATCH_APPLIED = False
# audio-separator versions whose upstream CommonSeparator.write_audio_soundfile
# is positively identified as carrying the layout defect (a C-contiguous
# (frames, 2) array interleaved into a 1-D int16 mono buffer) and which contain
# none of the newer writer behaviors (normalization, near-silent handling,
# output_dir handling). 0.23.0 and 0.24.4 verified. 0.34.1+ additionally
# normalize/handle near-silent output and MUST keep their upstream writer.
_WRITER_PATCH_SUPPORTED_VERSIONS = ("0.23.0", "0.24.4")
_WRITER_PATCH_STATUS = {"state": "not_evaluated", "version": "", "detail": ""}


def _write_audio_soundfile_fixed(self, stem_path, stem_source):
    """Layout-safe replacement for audio-separator's write_audio_soundfile.

    audio-separator 0.23.0/0.24.4 flatten a C-contiguous (frames, 2) array
    into a 1-D int16 mono buffer before sf.write(), producing MONO files
    with DOUBLED frame counts (a 60 s source becomes a 120 s mono WAV) and
    truncating float samples to int16. soundfile natively expects
    (frames, channels): write the array directly so frame count, channel
    count, channel ordering, sample rate and the default subtype are
    preserved exactly.

    Accepted layouts: 1-D (frames,) mono and 2-D (frames, channels) with 1
    or 2 channels. Any other layout is rejected with a clear error instead
    of being silently miswritten.
    """
    import numpy as np
    import soundfile as sf

    source = np.asarray(stem_source)
    if source.ndim == 1:
        if source.shape[0] == 0:
            raise ValueError("stemwerk_soundfile_write_rejected: zero-frame mono array")
    elif source.ndim == 2:
        if source.shape[0] == 0:
            raise ValueError("stemwerk_soundfile_write_rejected: zero-frame array")
        channels = int(source.shape[1])
        if channels not in (1, 2):
            raise ValueError(
                "stemwerk_soundfile_write_rejected: unsupported channel layout "
                "%r (expected (frames,) mono or (frames, 1|2))" % (source.shape,)
            )
        if not source.flags["C_CONTIGUOUS"]:
            source = np.ascontiguousarray(source)
    else:
        raise ValueError(
            "stemwerk_soundfile_write_rejected: unsupported array layout ndim=%d "
            "(expected (frames,) mono or (frames, channels))" % source.ndim
        )
    sf.write(str(stem_path), source, self.sample_rate)


def _defective_writer_signature(source_text):
    """Positively identify the known-defective upstream writer body.

    The defective implementations (0.23.0, 0.24.4) interleave a
    C-contiguous (frames, 2) array into a 1-D int16 mono buffer. Newer
    implementations additionally normalize, skip near-silent output and
    handle output_dir; their presence disqualifies the override so their
    upstream behavior is preserved.
    """
    required_markers = ("stereo_interleaved", "F_CONTIGUOUS", "np.int16")
    modern_markers = ("normalize", "amplification_threshold", "self.output_dir")
    if not all(marker in source_text for marker in required_markers):
        return False
    if any(marker in source_text for marker in modern_markers):
        return False
    return True


def _soundfile_writer_patch_status():
    """Snapshot of the writer-patch state for diagnostics/verification."""
    return dict(_WRITER_PATCH_STATUS)


def _patch_audio_separator_soundfile_writer():
    """Install the layout-safe write_audio_soundfile on CommonSeparator.

    Version-safe: the override is installed only when the installed
    audio-separator version is explicitly allowlisted AND its writer body
    positively matches the known-defective implementation. Unknown or
    newer versions (and modified in-place builds) keep their upstream
    writer and are reported via a warning; nothing is silently claimed
    corrected. Idempotent; retries while audio-separator is not yet
    importable.
    """
    global _WRITER_PATCH_APPLIED
    if _WRITER_PATCH_APPLIED:
        return
    if _WRITER_PATCH_STATUS["state"] != "not_evaluated":
        return
    version = _pkg_version("audio-separator")
    if version is None:
        return  # audio-separator not installed yet; retry on a later call
    if version not in _WRITER_PATCH_SUPPORTED_VERSIONS:
        _WRITER_PATCH_STATUS.update(
            state="skipped_unsupported_version", version=version,
            detail="upstream writer behavior preserved",
        )
        warnings.warn(
            "STEMwerk: soundfile-writer override not applied for audio-separator %s; "
            "only %s are known to carry the layout defect. Preserving upstream writer behavior."
            % (version, sorted(_WRITER_PATCH_SUPPORTED_VERSIONS)),
            stacklevel=2,
        )
        return
    try:
        from audio_separator.separator.common_separator import CommonSeparator
        source_text = inspect.getsource(CommonSeparator.write_audio_soundfile)
    except Exception as exc:
        _WRITER_PATCH_STATUS.update(
            state="skipped_inspection_failed", version=version,
            detail="%s: %s" % (type(exc).__name__, exc),
        )
        warnings.warn(
            "STEMwerk: could not inspect audio-separator %s writer (%s); "
            "no writer override installed." % (version, type(exc).__name__),
            stacklevel=2,
        )
        return
    if not _defective_writer_signature(source_text):
        _WRITER_PATCH_STATUS.update(
            state="skipped_signature_mismatch", version=version,
            detail="upstream writer body does not match the known-defective implementation",
        )
        warnings.warn(
            "STEMwerk: audio-separator %s writer body does not match the known-defective "
            "implementation; no writer override installed (preserving upstream behavior)."
            % version,
            stacklevel=2,
        )
        return
    CommonSeparator.write_audio_soundfile = _write_audio_soundfile_fixed
    _WRITER_PATCH_APPLIED = True
    _WRITER_PATCH_STATUS.update(
        state="applied", version=version, detail="layout-safe writer installed",
    )
    warnings.warn(
        "STEMwerk: installed layout-safe soundfile writer override for audio-separator %s."
        % version,
        stacklevel=2,
    )


@dataclass(frozen=True)
class SeparationResult:
    """Result of a stem separation run."""

    stems: Dict[str, Path]
    device_used: str
    elapsed: float


class StemSeparator:
    """High-level wrapper around audio-separator for stem separation."""

    def __init__(
        self,
        model: str = "htdemucs",
        device: str = "auto",
        quality: str = DEFAULT_QUALITY,
        local_mdx_models: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> None:
        self.model = model
        self.device = device
        normalized_quality = (quality or DEFAULT_QUALITY).strip().lower()
        if normalized_quality not in QUALITY_PRESETS:
            raise ValueError(f"Unknown quality preset '{quality}'. Use one of {sorted(QUALITY_PRESETS)}.")
        self.quality = normalized_quality
        # Opt-in local-only MDX-Net assets {model filename: pinned spec}. The
        # default (empty) leaves every existing route completely untouched.
        self.local_mdx_models: Dict[str, Dict[str, Any]] = {}
        for _mdx_name, _mdx_spec in (local_mdx_models or {}).items():
            _validate_local_mdx_spec(_mdx_spec)
            self.local_mdx_models[str(_mdx_name)] = _mdx_spec
        self.on_progress: Optional[ProgressCallback] = None
        self.on_phase: Optional[Callable[[str], None]] = None
        # Authoritative final runtime evidence for the most recent separate()
        # call, populated once the device is resolved AND the separator has
        # actually been configured for it. Stays empty until then so callers
        # can distinguish "not proven yet" from a real classification.
        self.runtime_evidence: Dict[str, str] = {}

    def _emit_progress(self, percent: float, message: str) -> None:
        callback = self.on_progress
        if callback is None:
            return
        try:
            callback(percent, message)
        except Exception:
            pass

    def _emit_phase(self, phase_name: str) -> None:
        callback = self.on_phase
        if callback is None:
            return
        try:
            callback(phase_name)
        except Exception:
            pass

    @staticmethod
    def _directml_mode(separator: Any) -> str:
        return str(getattr(separator, _DIRECTML_MODE_ATTR, "") or "")

    @staticmethod
    def _build_runtime_evidence(
        requested_device: str,
        effective_device_id: str,
        effective_device_name: str,
        separator: Any,
        use_directml: bool,
        directml_mode: str,
        directml_bound: bool,
    ) -> Dict[str, str]:
        """Authoritative final runtime evidence for a configured separator.

        Derived from the device STEMwerk actually resolved and bound, never
        from third-party log text. A DirectML run that genuinely failed to bind
        is reported as the CPU run it really is; an unresolved device stays
        "unknown" rather than being guessed.
        """
        runtime = runtime_kind_for_device(effective_device_id)
        evidence: Dict[str, str] = {
            "runtime_selected": runtime,
            "backend_runtime": runtime,
            "selected_device": str(effective_device_id or "") or "unknown",
            "selected_device_name": str(effective_device_name or "") or "unknown",
            "requested_device": str(requested_device or "") or "unknown",
        }
        if use_directml and directml_mode:
            evidence["directml_init_mode"] = directml_mode
            # A legacy override means audio-separator logged its own CPU status
            # before STEMwerk moved the run onto DirectML. Mark that the earlier
            # library line is superseded so no consumer mistakes it for final.
            if directml_mode == "legacy" and directml_bound:
                evidence["accelerator_status_supersedes_library_log"] = "1"
        try:
            torch_device = getattr(separator, "torch_device", None)
            if torch_device is not None:
                evidence["separator_torch_device"] = str(torch_device)
        except Exception:
            pass
        try:
            providers = getattr(separator, "onnx_execution_provider", None)
            if providers:
                evidence["separator_onnx_provider"] = ",".join(str(p) for p in providers)
        except Exception:
            pass
        return evidence

    def _get_separator(
        self,
        model_name: str,
        separator_device: str,
        use_directml: bool,
    ) -> Tuple[Any, bool, str, bool]:
        from audio_separator.separator import Separator

        _patch_audio_separator_soundfile_writer()

        init_params = inspect.signature(Separator.__init__).parameters
        legacy_directml_mode = False
        if use_directml and "use_directml" not in init_params:
            legacy_directml_mode = str(separator_device).startswith("privateuseone") and _has_torch_directml()
            if legacy_directml_mode:
                warnings.warn(
                    "Installed audio-separator build lacks the explicit DirectML flag; using legacy torch-directml compatibility mode."
                )
            else:
                warnings.warn(
                    "Installed audio-separator build does not support DirectML; falling back to CPU."
                )
                separator_device = "cpu"
                use_directml = False

        quality_shift = QUALITY_PRESETS[self.quality]
        segment_size: Union[int, str] = (
            MPS_DEMUCS_SEGMENT_SIZE if str(separator_device) == "mps" else "Default"
        )
        cache_key = (
            model_name,
            str(separator_device),
            bool(use_directml),
            int(quality_shift),
            segment_size,
        )
        with _SEPARATOR_CACHE_LOCK:
            separator = _SEPARATOR_CACHE.get(cache_key)
            if separator is not None:
                return separator, False, str(separator_device), bool(use_directml)

            kwargs: Dict[str, Any] = {
                "output_dir": ".",
                "output_format": "WAV",
                "normalization_threshold": 0.9,
                "log_level": 10,
                "mdx_params": {"device": separator_device},
            }
            model_cache_dir = _default_model_cache_dir()
            os.environ["AUDIO_SEPARATOR_MODEL_DIR"] = model_cache_dir
            if "model_file_dir" in init_params:
                kwargs["model_file_dir"] = model_cache_dir
            if "use_soundfile" in init_params:
                kwargs["use_soundfile"] = True
            if "use_directml" in init_params:
                kwargs["use_directml"] = use_directml
            if "demucs_params" in init_params:
                kwargs["demucs_params"] = {
                    "device": separator_device,
                    "segment_size": segment_size,
                    "shifts": quality_shift,
                    "overlap": 0.25,
                    "segments_enabled": True,
                }

            separator = Separator(**kwargs)
            if legacy_directml_mode:
                # Additive context only -- the library's own construction-time
                # device status above is never filtered, rewritten or
                # suppressed, so a genuine CPU route stays fully diagnosable.
                # This states a PENDING attempt, never an outcome: binding
                # happens in separate() and may still fail, in which case the
                # final runtime evidence truthfully reports CPU.
                print("directml_init_mode=legacy_pending_override", file=sys.stderr, flush=True)
                print(
                    "STEMwerk: the separator library's construction-time device status above is "
                    "preliminary; STEMwerk will now attempt the legacy DirectML device binding. "
                    "The final runtime evidence below is authoritative.",
                    file=sys.stderr,
                    flush=True,
                )
            if _processing_downloads_disabled():
                _disable_separator_downloads(separator)
            if legacy_directml_mode and _has_onnxruntime_directml_provider():
                try:
                    separator.onnx_execution_provider = ["DmlExecutionProvider"]
                except Exception:
                    pass
            # Record how DirectML was established for this separator so
            # separate() can tell an authoritative native initialisation from a
            # post-construction compatibility override. Only the latter makes
            # the library's own pre-override "CPU mode" line an intermediate
            # state rather than the final truth.
            if use_directml:
                _mark_directml_mode(separator, "legacy" if legacy_directml_mode else "native")
            else:
                _mark_directml_mode(separator, "")
            _SEPARATOR_CACHE[cache_key] = separator
            return separator, True, str(separator_device), bool(use_directml)

    def _set_separator_output(self, separator: Any, output_path: Path) -> None:
        separator.output_dir = str(output_path)
        if getattr(separator, "model_instance", None) is not None:
            separator.model_instance.output_dir = str(output_path)

    def separate(
        self,
        input_file: Union[str, Path],
        output_dir: Union[str, Path],
        stems: Optional[Sequence[str]] = None,
    ) -> SeparationResult:
        """Separate an audio file into stems."""
        start_time = time.time()
        input_path = Path(input_file)
        output_path = Path(output_dir)

        if not input_path.exists():
            raise FileNotFoundError(f"Input file not found: {input_path}")

        output_path.mkdir(parents=True, exist_ok=True)
        model_name = resolve_model_name(self.model)

        self._emit_progress(0.0, "Initializing")
        # Closest safe model/backend setup wrapper: device selection, separator
        # construction/cache lookup, and optional audio-separator load_model().
        self._emit_phase("model_setup_start")

        if str(self.device).lower() == "cpu":
            for key in ("CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
                os.environ[key] = ""

        import torch

        device_id, device_name = select_device(self.device)

        if isinstance(device_id, str) and device_id.startswith("cuda:"):
            try:
                idx = int(device_id.split(":")[1])
                torch.cuda.set_device(idx)
            except Exception as exc:
                warnings.warn(f"Failed to set CUDA device '{device_id}': {exc}")

        if device_id == "cpu":
            separator_device = "cpu"
            use_directml = False
            dml_index = 0
        elif device_id == "mps":
            separator_device = "mps"
            use_directml = False
            dml_index = 0
        elif device_id == "directml" or (
            isinstance(device_id, str) and device_id.startswith("directml:")
        ):
            separator_device, use_directml, dml_index = _resolve_directml_device(device_id)
        else:
            separator_device = device_id
            use_directml = False
            dml_index = 0

        if use_directml:
            os.environ["ORT_DML_DEFAULT_DEVICE_ID"] = str(dml_index)

        separator, created, separator_device, use_directml = self._get_separator(
            model_name,
            str(separator_device),
            use_directml,
        )

        effective_device_id = device_id
        effective_device_name = device_name
        if not use_directml and (device_id == "directml" or str(device_id).startswith("directml:")):
            effective_device_id = "cpu"
            effective_device_name = "CPU"

        directml_mode = self._directml_mode(separator)
        directml_bound = False
        if use_directml:
            try:
                import torch_directml

                separator.torch_device = torch_directml.device(dml_index)
                separator.torch_device_dml = separator.torch_device
                directml_bound = True
            except Exception as exc:
                warnings.warn(f"Failed to force DirectML device: {exc}")
        elif effective_device_id == "cpu":
            try:
                separator.torch_device = torch.device("cpu")
            except Exception:
                pass

        if use_directml and not directml_bound and directml_mode != "native":
            # The legacy compatibility override is the only thing that would
            # have moved this run onto DirectML, and it failed: the library is
            # still on the CPU device it reported at construction. Report that
            # honestly instead of claiming the accelerator.
            effective_device_id = "cpu"
            effective_device_name = "CPU"

        self.runtime_evidence = self._build_runtime_evidence(
            requested_device=str(self.device),
            effective_device_id=effective_device_id,
            effective_device_name=effective_device_name,
            separator=separator,
            use_directml=use_directml,
            directml_mode=directml_mode,
            directml_bound=directml_bound,
        )

        self._emit_progress(1.0, f"Initializing [{effective_device_name}]")

        if created:
            loading_done = threading.Event()

            def loading_progress_thread() -> None:
                start = time.time()
                while not loading_done.is_set():
                    elapsed = time.time() - start
                    progress_ratio = 1 - (0.5 ** (elapsed / 15))
                    percent = int(1 + progress_ratio * 9)
                    percent = min(10, percent)

                    if elapsed < 60:
                        self._emit_progress(percent, f"Loading model ({elapsed:.0f}s) [{effective_device_name}]")
                    else:
                        mins = int(elapsed) // 60
                        secs = int(elapsed) % 60
                        self._emit_progress(percent, f"Loading model ({mins}:{secs:02d}) [{effective_device_name}]")

                    loading_done.wait(0.4)

            loading_worker = threading.Thread(target=loading_progress_thread, daemon=True)
            loading_worker.start()

            self._emit_progress(3.0, f"Loading AI model [{effective_device_name}]")

            audio_ver = _pkg_version("audio-separator") or ""
            demucs_name = model_name[:-5] if str(model_name).endswith(".yaml") else str(model_name)
            local_mdx_spec = self.local_mdx_models.get(str(model_name))
            if local_mdx_spec is not None:
                separator.logger.info(f"Loading local-only MDX asset {model_name}...")
                _load_local_mdx_asset(separator, model_name, local_mdx_spec)
            elif audio_ver.startswith("0.14") and demucs_name in {"htdemucs", "htdemucs_ft", "htdemucs_6s", "hdemucs_mmi"}:
                warnings.warn(
                    f"audio-separator {audio_ver} treats Demucs identifiers as UVR models; skipping load_model('{demucs_name}')."
                )
            else:
                load_model_name = model_name
                try:
                    load_model_name = _resolve_audio_separator_model_name(separator, model_name)
                    if _should_load_local_demucs_asset(model_name, load_model_name, separator):
                        separator.logger.info(
                            f"Loading local Demucs asset {load_model_name} for model {Path(str(model_name)).stem}..."
                        )
                        _load_local_demucs_asset(separator, model_name, load_model_name)
                    else:
                        separator.load_model(load_model_name)
                except Exception as exc:
                    msg = str(exc).lower()
                    fallback = model_name
                    if str(load_model_name).lower().endswith(".yaml"):
                        fallback = str(Path(str(load_model_name)).stem)
                    elif str(model_name).endswith(".yaml"):
                        fallback = model_name[:-5]
                    if fallback and ("unsupported model file" in msg or "uvr model data" in msg):
                        warnings.warn(
                            f"Model '{load_model_name}' was rejected by audio-separator; retrying as '{fallback}'."
                        )
                        try:
                            separator.load_model(fallback)
                        except Exception:
                            audio_ver = _pkg_version("audio-separator") or ""
                            if fallback == "htdemucs_ft" and audio_ver.startswith("0.14"):
                                warnings.warn(
                                    "audio-separator 0.14.x does not support htdemucs_ft; falling back to htdemucs."
                                )
                                separator.load_model("htdemucs")
                            else:
                                raise
                    else:
                        raise

            loading_done.set()
            loading_worker.join(timeout=1.0)
        else:
            self._emit_progress(6.0, f"Using cached model [{effective_device_name}]")

        self._set_separator_output(separator, output_path)
        self._emit_phase("model_setup_end")

        self._emit_progress(11.0, f"Starting separation [{effective_device_name}]")

        duration_seconds = 0.0
        try:
            import soundfile as sf

            info = sf.info(str(input_path))
            duration_seconds = float(info.duration)
        except Exception:
            duration_seconds = 180.0

        if effective_device_id == "cpu":
            estimated_time = duration_seconds * 4.0
        else:
            estimated_time = duration_seconds * 0.5

        processing_done = threading.Event()

        def progress_thread() -> None:
            start = time.time()
            last_percent = 11
            while not processing_done.is_set():
                elapsed = time.time() - start
                if estimated_time > 0:
                    progress_ratio = 1 - (0.5 ** (elapsed / estimated_time))
                    percent = int(12 + progress_ratio * 76)
                else:
                    percent = min(88, int(12 + elapsed * 2))

                percent = min(88, max(last_percent, percent))
                last_percent = percent

                mins_elapsed = int(elapsed) // 60
                secs_elapsed = int(elapsed) % 60

                if percent > 15:
                    progress_fraction = (percent - 12) / 78.0
                    if progress_fraction > 0.05:
                        total_est = elapsed / progress_fraction
                        remaining = max(0.0, total_est - elapsed)
                        mins_remaining = int(remaining) // 60
                        secs_remaining = int(remaining) % 60
                        eta_str = f" | ETA {mins_remaining}:{secs_remaining:02d}"
                    else:
                        eta_str = ""
                else:
                    eta_str = ""

                self._emit_progress(
                    percent,
                    f"Processing ({mins_elapsed}:{secs_elapsed:02d}{eta_str}) [{effective_device_name}]",
                )
                processing_done.wait(0.3)

        progress_worker = threading.Thread(target=progress_thread, daemon=True)
        progress_worker.start()

        self._emit_phase("separate_start")
        try:
            output_files = separator.separate(str(input_path)) or []
        finally:
            processing_done.set()
            progress_worker.join(timeout=1.0)
            self._emit_phase("separate_end")

        self._emit_progress(92.0, "Writing stems")

        local_mdx_spec = self.local_mdx_models.get(str(model_name))
        extra_identities = None
        if local_mdx_spec is not None:
            extra_identities = _validate_local_mdx_spec(local_mdx_spec)[2]
        result = _map_separator_output_files(
            output_files, output_path, required_stems=stems, extra_identities=extra_identities
        )

        self._emit_progress(100.0, "Complete")

        elapsed = time.time() - start_time
        return SeparationResult(stems=result, device_used=str(effective_device_id), elapsed=elapsed)
