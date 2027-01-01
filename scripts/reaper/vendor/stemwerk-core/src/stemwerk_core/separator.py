from __future__ import annotations

import contextlib
import copy
import hashlib
import inspect
import io
import json
import logging
import math
import os
import re
import stat
import sys
import tempfile
import threading
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple, Union
import yaml

from .devices import (
    CudaDeviceUnavailable, DirectmlDeviceUnavailable, RocmDeviceUnavailable, bind_cuda_device,
    bind_directml_plus_device, bind_rocm_device, plus_cuda_runtime, runtime_kind_for_device, select_device,
)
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


def disable_onnxruntime_telemetry() -> None:
    """Disable ONNX Runtime native telemetry before or during module load."""
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    modules = getattr(sys, "modules", None)
    ort = modules.get("onnxruntime") if isinstance(modules, dict) else None
    if ort is not None:
        disable_fn = getattr(ort, "disable_telemetry_events", None)
        if callable(disable_fn):
            try:
                disable_fn()
            except Exception:
                pass


disable_onnxruntime_telemetry()


def _has_onnxruntime_directml_provider() -> bool:
    disable_onnxruntime_telemetry()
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


def _resolve_audio_separator_model_name(separator: Any, model_name: str) -> str:
    # Demucs aliases map to their packaged YAML id locally. Never consult
    # audio-separator's list_supported_model_files(): it fetches and writes
    # download_checks.json from mutable GitHub main whenever the file is absent,
    # and its contents never changed the id returned here. Checkpoint integrity
    # is enforced by Setup (pinned SHA-256) and by the Demucs LocalRepo checksum.
    requested = str(model_name or "").strip()
    if not _is_demucs_model_alias(requested):
        return requested
    return resolve_audio_separator_model_id(requested)


def _should_load_local_demucs_asset(requested_model_name: str, resolved_model_name: str, separator: Any) -> bool:
    if not _is_demucs_model_alias(requested_model_name):
        return False
    candidate = str(resolved_model_name or "").strip()
    if not candidate.lower().endswith(".yaml"):
        return False
    model_file_dir = Path(str(getattr(separator, "model_file_dir", "") or _default_model_cache_dir()))
    return (model_file_dir / candidate).is_file()


def _load_local_demucs_asset(separator: Any, requested_model_name: str, resolved_model_name: str) -> None:
    disable_onnxruntime_telemetry()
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


# torch-directml can return wrong audio without raising: seen on a Radeon 780M, and most Radeon RX cards
# are untested. A correct adapter agrees with the CPU to well over 100 dB.
_DIRECTML_SELFCHECK_FLOOR_DB = 60.0
_DIRECTML_SELFCHECK_SIGNAL_RMS = 1e-3


# Set by the caller to report the first-block check: the CPU pass can take half
# a minute, and no block count moves while it runs.
directml_selfcheck_listener = None


# The check costs about half a minute, so a passed one is remembered per model and adapter. It is
# repeated when anything it depends on differs or cannot be read, or when this number changes.
_DIRECTML_SELFCHECK_VERSION = "1"
# Passed in this process; written only once the whole run has succeeded.
_pending_directml_checks = {}


def _directml_selfcheck_file():
    base = os.environ.get("STEMWERK_RUNTIME_BASE", "").strip()
    if not base:
        local = os.environ.get("LOCALAPPDATA", "").strip()
        if not local:
            return None
        base = os.path.join(local, "STEMwerk")
    return Path(base) / "state" / "directml_selfcheck.json"


def _installed_version(name):
    from importlib.metadata import version

    return version(name)


def _stemwerk_version():
    root = Path(__file__).resolve().parents[4]  # the folder that holds STEMwerk.lua
    build = root / "BUILD_INFO"
    if build.is_file():
        values = dict(line.split("=", 1) for line in build.read_text(encoding="utf-8").splitlines()
                      if "=" in line and not line.startswith("#"))
        return f"{values['display_version']} {values['source_revision']}"
    with (root / "STEMwerk.lua").open(encoding="utf-8", errors="replace") as handle:
        for _ in range(40):
            if found := re.match(r"--\s*@version\s+(\S+)", handle.readline()):
                return found[1]
    raise LookupError("STEMwerk version not found")


def _windows_driver_version(adapter):
    import winreg

    found = set()
    display = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, display) as root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    if winreg.QueryValueEx(key, "DriverDesc")[0].split("\x00")[0].strip() == adapter:
                        found.add(winreg.QueryValueEx(key, "DriverVersion")[0])
            except OSError:
                continue  # not an adapter entry, or not readable
    if not found:
        raise LookupError(f"no driver version for {adapter}")
    return ",".join(sorted(found))


def _windows_build():
    """The build number without the monthly patch number (UBR), which would repeat the check every month."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
        return str(winreg.QueryValueEx(key, "CurrentBuild")[0])


def _directml_selfcheck_identity(label, model_name, model_hash, device):
    """(entry name, everything a remembered check depends on), or None when something cannot be read."""
    try:
        from . import devices

        index = int(str(device).partition(":")[2] or 0)
        adapter = devices.directml_adapters()[index]
        facts = {
            "check": _DIRECTML_SELFCHECK_VERSION,
            "adapter": adapter,
            "driver": _windows_driver_version(adapter),
            "windows": _windows_build(),
            "torch": _installed_version("torch"),
            "torch_directml": _installed_version("torch-directml"),
            "model_hash": model_hash,
            "stemwerk": _stemwerk_version(),
        }
        if not all(facts.values()):
            return None
        return f"{label}|{model_name}|{index}|{adapter}", facts
    except Exception:
        return None


# What a remembered check is named after. Processing and the check at the end of Setup both use these.
def local_roformer_selfcheck_key(assets):
    checkpoint_pin, yaml_pin = assets
    return "local_roformer", checkpoint_pin["file"], f"{checkpoint_pin['sha256']} {yaml_pin['sha256']}"


def local_mdx_selfcheck_key(name, spec):
    return "local_mdx", name, _validate_local_mdx_spec(spec)[0]


def directml_selfcheck_remembered(key, device):
    """Whether this check passed before and still counts, or None when it could not be remembered."""
    identity = _directml_selfcheck_identity(*key, device)
    if identity is None:
        return None
    known = _read_directml_checks().get(identity[0])
    return isinstance(known, dict) and known.get("facts") == identity[1]


def _read_directml_checks():
    try:
        entries = json.loads(_directml_selfcheck_file().read_text(encoding="utf-8"))["entries"]
        return entries if isinstance(entries, dict) else {}
    except Exception:
        return {}


def _write_directml_checks(entries):
    temporary = None
    try:
        path = _directml_selfcheck_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"schema": 1, "entries": entries}, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except Exception as exc:  # never a reason to fail the run: it is simply checked again
        print(f"directml_selfcheck_not_saved={type(exc).__name__}", file=sys.stderr, flush=True)
        if temporary is not None:
            with contextlib.suppress(OSError):
                temporary.unlink()


def _forget_directml_check(identity):
    if identity is None:
        return
    _pending_directml_checks.pop(identity[0], None)
    entries = _read_directml_checks()
    if entries.pop(identity[0], None) is not None:
        _write_directml_checks(entries)


def commit_directml_selfchecks():
    """Remember the checks passed in this process. Call only after the run has succeeded."""
    if _pending_directml_checks:
        _write_directml_checks({**_read_directml_checks(), **_pending_directml_checks})
        _pending_directml_checks.clear()


def _directml_network(model, bind, label, model_name, model_hash, device):
    """The model on the adapter, checked against the CPU unless the same combination passed before."""
    identity = _directml_selfcheck_identity(label, model_name, model_hash, device)
    if identity is not None:
        known = _read_directml_checks().get(identity[0])
        if isinstance(known, dict) and known.get("facts") == identity[1]:
            print(f"{label}_directml_selfcheck=skipped_verified_earlier db={known.get('db')}",
                  file=sys.stderr, flush=True)
            return bind(model)
    reference = copy.deepcopy(model).eval()  # before the model moves to the adapter
    return _check_first_directml_block(bind(model), reference, label, identity)


def _check_first_directml_block(network, reference, label, identity=None):
    """Run a CPU copy beside the adapter on the first block that has a signal. Later blocks are not compared."""
    import torch

    class FirstBlockCheck(torch.nn.Module):
        # Passed in, not closed over: the CPU copy must be freed once the comparison is done.
        def __init__(self, network, reference):
            super().__init__()
            self.network = network
            self.pending = [reference]  # in a list: it must never follow the module to the adapter

        def forward(self, block):
            output = self.network(block)
            if self.pending:
                source = block.detach().cpu()
                if float(source.double().pow(2).mean().sqrt()) > _DIRECTML_SELFCHECK_SIGNAL_RMS:
                    if directml_selfcheck_listener is not None:
                        directml_selfcheck_listener(label)
                    try:
                        expected = self.pending[0](source).double()
                        actual = output.detach().cpu().double()
                        if actual.shape != expected.shape:
                            raise RuntimeError(f"{label}_directml_selfcheck_failed:output shape differs from the CPU")
                        error = (actual - expected).pow(2).sum().clamp_min(1e-30)
                        agreement = float(10 * torch.log10(source.double().pow(2).sum() / error))
                        print(f"{label}_directml_selfcheck_db={agreement:.1f}", file=sys.stderr, flush=True)
                        if not agreement >= _DIRECTML_SELFCHECK_FLOOR_DB:  # also refuses NaN
                            raise RuntimeError(f"{label}_directml_selfcheck_failed:the GPU result differs from the "
                                               f"CPU ({agreement:.1f} dB); choose CPU as the device")
                    except BaseException:
                        _forget_directml_check(identity)
                        raise
                    if identity is not None:
                        _pending_directml_checks[identity[0]] = {"facts": identity[1], "db": round(agreement, 1)}
                    self.pending.clear()
            return output

    return FirstBlockCheck(network, reference)


def _load_local_mdx_asset(separator: Any, requested_model_name: str, spec: Any, *, gpu_device=None) -> None:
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
    disable_onnxruntime_telemetry()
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
    engine_class = MDXSeparator
    if gpu_device is not None:
        class LocalGpuMDX(MDXSeparator):
            def load_model(self):
                import onnx
                import onnx2torch
                import torch

                # Keep the existing segment geometry and explicitly choose
                # PyTorch even when ORT could accept a matching segment size.
                with torch.device("cpu"):
                    # Pass a ModelProto to avoid a shape-inference temp file beside the model.
                    model = onnx2torch.convert(onnx.load(self.model_path))
                if str(gpu_device).startswith("privateuseone"):  # torch-directml
                    self.model_run = _directml_network(
                        model, lambda network: network.to(gpu_device).eval(), *local_mdx_selfcheck_key(name, spec),
                        f"directml:{str(gpu_device).rpartition(':')[2]}").eval()
                    return
                self.model_run = model.to(gpu_device).eval()

        engine_class = LocalGpuMDX

    separator.model_instance = engine_class(common_config=common_params, arch_config=arch_params)
    separator.model_friendly_name = "MDX local asset: %s" % name.split(".")[0]


def _demix_local_mdx_reverb(model, mix):
    """Apply the pinned MDX window geometry, dividing only retained audio."""
    import numpy as np
    import torch

    model.initialize_model_settings()
    chunk_size, trim = model.chunk_size, model.trim
    step = int((1 - model.overlap) * chunk_size)
    generated = chunk_size - 2 * trim
    if generated <= 0 or step <= 0:
        raise RuntimeError("local_mdx_chunk_geometry_invalid")
    frames = mix.shape[1]
    padding = generated + trim - frames % generated
    mixture = np.pad(mix, ((0, 0), (trim, padding)))
    result = np.zeros_like(mixture)
    divider = np.zeros(mixture.shape[1], dtype=np.float32)

    starts = range(0, mixture.shape[1], step)
    chunk_progress = getattr(model, "chunk_progress", None)
    with torch.no_grad():
        for completed, start in enumerate(starts, start=1):
            end = min(start + chunk_size, mixture.shape[1])
            length = end - start
            chunk = np.pad(mixture[:, start:end], ((0, 0), (0, chunk_size - length)))
            tensor = torch.from_numpy(chunk).unsqueeze(0).to(model.torch_device)
            prediction = model.run_model(tensor)
            if prediction.shape != (1, 2, chunk_size):
                raise RuntimeError(f"local_mdx_output_shape_invalid:{prediction.shape}")
            retained = prediction[0, :, :length].copy()
            if model.overlap:
                window = np.hanning(length)
                retained *= window
                divider[start:end] += window
            else:
                divider[start:end] += 1
            result[:, start:end] += retained
            if chunk_progress is not None:
                chunk_progress(completed, len(starts))

    # Hann windows have zero-weight endpoints in the padding discarded by MDX.
    # A zero divider inside the retained region is a processing failure.
    audio = slice(trim, trim + frames)
    if np.any(divider[audio] <= 0):
        raise RuntimeError("local_mdx_overlap_uncovered")
    reverb = result[:, audio]
    reverb /= divider[audio]
    reverb *= model.compensate
    return reverb


def _separate_local_mdx_float(model, input_path, output_path):
    """Use the model's input gain and write complementary stems at source gain."""
    import numpy as np
    import soundfile as sf

    samples, samplerate = sf.read(input_path, dtype="float32", always_2d=True)
    if samplerate != model.sample_rate or samples.shape[1] != 2 or not len(samples):
        raise ValueError("local_mdx_input_invalid:expected nonempty stereo audio at the engine sample rate")
    if model.invert_using_spec or model.output_format != "WAV":
        raise ValueError("local_mdx_fidelity_configuration_invalid")

    peak = float(np.max(np.abs(samples)))
    if not math.isfinite(peak) or peak == 0:
        raise ValueError("local_mdx_input_invalid:expected finite non-silent audio")
    target_peak = min(max(peak, model.amplification_threshold), model.normalization_threshold)
    mix = samples.T
    model_input = mix
    if target_peak != peak:
        model_input = np.empty_like(mix)
        np.multiply(mix, target_peak / peak, out=model_input, dtype=np.float64)
    reverb = _demix_local_mdx_reverb(model, model_input)
    if target_peak != peak:
        np.multiply(reverb, peak / target_peak, out=reverb, dtype=np.float64)
    dry = mix - reverb

    outputs = []
    for label, stem in ((model.secondary_stem_name, dry), (model.primary_stem_name, reverb)):
        path = output_path / f"{input_path.stem}_({label})_{model.model_name}.wav"
        with path.open("xb") as handle:
            sf.write(handle, stem.T, samplerate, format="WAV", subtype="FLOAT")
        outputs.append(str(path))
    return outputs


_LOCAL_ROFORMER_AUDIO_SEPARATOR_VERSIONS = frozenset({"0.23.0", "0.24.4"})
_LOCAL_ROFORMER_SAMPLE_RATE = 44100


def _copy_verified_roformer_asset(model_dir, asset, destination):
    """Verify the bytes copied to a private stream for subsequent loading."""
    name, size, expected = (asset[key] for key in ("file", "size", "sha256"))
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name)
            or name in (".", "..") or type(size) is not int or size <= 0
            or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)):
        raise ValueError("local_roformer_invalid_asset_pin")
    path = Path(model_dir) / name
    try:
        before = path.lstat()
    except FileNotFoundError as exc:
        raise RuntimeError(f"local_roformer_asset_missing:{name}") from exc
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    reparse_point = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if (not stat.S_ISREG(before.st_mode) or before.st_size != size
            or getattr(before, "st_file_attributes", 0) & reparse_point):
        raise RuntimeError(f"local_roformer_asset_invalid:{name}")
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise RuntimeError(f"local_roformer_asset_invalid:{name}") from exc
    with os.fdopen(fd, "rb") as source:
        opened = os.fstat(source.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_size != size
                or not os.path.samestat(before, opened) or not os.path.samestat(path.lstat(), opened)):
            raise RuntimeError(f"local_roformer_asset_invalid:{name}")
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            digest.update(chunk)
            destination.write(chunk)
            remaining -= len(chunk)
        if remaining or source.read(1) or digest.hexdigest() != expected:
            raise RuntimeError(f"local_roformer_asset_invalid:{name}")
    destination.seek(0)


def _read_local_roformer_config(verified_yaml):
    class RoformerSafeLoader(yaml.SafeLoader):
        pass

    def construct_tuple(loader, node):
        return tuple(loader.construct_sequence(node, deep=True))

    RoformerSafeLoader.add_constructor("tag:yaml.org,2002:python/tuple", construct_tuple)
    try:
        config = yaml.load(verified_yaml, Loader=RoformerSafeLoader)
        audio, model = config["audio"], config["model"]
        inference, training = config["inference"], config["training"]
        chunk_frames = audio["hop_length"] * (inference["dim_t"] - 1)
        overlap = inference["num_overlap"]
        if (audio["sample_rate"] != _LOCAL_ROFORMER_SAMPLE_RATE or audio["num_channels"] != 2
                or model["stereo"] is not True or model["num_stems"] != 1
                or model["stft_hop_length"] != audio["hop_length"]
                or type(chunk_frames) is not int or chunk_frames <= 0 or chunk_frames != audio["chunk_size"]
                or type(overlap) is not int or overlap <= 0 or chunk_frames % overlap
                or not isinstance(model["freqs_per_bands"], tuple)
                or training["instruments"] != ["Vocals", "Instrumental"]
                or training["target_instrument"] != "Vocals"):
            raise ValueError("unexpected model configuration")
    except (KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
        raise RuntimeError(f"local_roformer_config_invalid:{exc}") from exc
    return config, chunk_frames


_ROCM_SDPA_BATCH_SIZE = 8


def _math_sdpa(q, k, v):
    import torch
    from torch.nn.attention import SDPBackend, sdpa_kernel
    from torch.nn.functional import scaled_dot_product_attention

    # Each batch entry is an independent band or time slice. Bound the score
    # tensors without splitting a sequence or changing its attention weights.
    with sdpa_kernel(SDPBackend.MATH):
        return torch.cat([
            scaled_dot_product_attention(query, key, value, dropout_p=0.0)
            for query, key, value in zip(
                q.split(_ROCM_SDPA_BATCH_SIZE), k.split(_ROCM_SDPA_BATCH_SIZE), v.split(_ROCM_SDPA_BATCH_SIZE), strict=True,
            )
        ])


def _fast_sdpa(q, k, v):
    from torch.nn.attention import SDPBackend, sdpa_kernel
    from torch.nn.functional import scaled_dot_product_attention

    # PyTorch takes the fastest of these that the card and the precision allow.
    with sdpa_kernel([SDPBackend.FLASH_ATTENTION, SDPBackend.EFFICIENT_ATTENTION, SDPBackend.MATH]):
        return scaled_dot_product_attention(q, k, v, dropout_p=0.0)


def _half_precision_network(model):
    """The network in half precision (fp16): 2.7 times as fast as the math route in float32 on an RTX 3060,
    11 times on an RX 9070 (Linux).

    The vocal differs 67 to 71 dB below its own level, a silent null test on the RTX 3060 under Windows
    (28 December 2026). A card that cannot do this gives values that are not finite: that block and the rest then run in
    full precision.
    """
    import torch

    half = True

    def run(chunk):
        nonlocal half
        if half:
            with torch.autocast("cuda", dtype=torch.float16):
                output = model(chunk)
            if torch.isfinite(output).all():
                return output
            half = False
            print("local_roformer_precision=full_after_invalid_block", file=sys.stderr)
        return model(chunk)

    return run


# Waiting for the card keeps each submission short enough for the Windows GPU timeout and lets it free memory
# (without any wait it runs out). Waiting after every split cost a quarter of the network's time.
_DIRECTML_SPLITS_PER_WAIT = 16


def _directml_sdpa(q, k, v):
    import torch
    from torch.nn.functional import scaled_dot_product_attention

    parts = []
    for query, key, value in zip(
        q.split(_ROCM_SDPA_BATCH_SIZE), k.split(_ROCM_SDPA_BATCH_SIZE), v.split(_ROCM_SDPA_BATCH_SIZE), strict=True,
    ):
        parts.append(scaled_dot_product_attention(query, key, value, dropout_p=0.0))
        if len(parts) % _DIRECTML_SPLITS_PER_WAIT == 0:
            parts[-1].flatten()[:1].cpu()  # a one-value readback submits the queued work and waits for it
    if len(parts) % _DIRECTML_SPLITS_PER_WAIT:
        parts[-1].flatten()[:1].cpu()
    return torch.cat(parts)


def _bind_roformer_directml(model, device):
    """Run the Roformer network on DirectML; STFT and complex masking stay on the CPU.

    DirectML has neither complex tensors nor zero-width concatenation, so only the
    real-valued network between the two moves to the adapter.
    """
    from audio_separator.separator.uvr_lib_v5.roformer.attend import Attend
    from rotary_embedding_torch import RotaryEmbedding
    from rotary_embedding_torch.rotary_embedding_torch import rotate_half

    def full_width_rotation(rotary):
        def rotate(t, seq_dim=None, offset=0, scale=None):
            seq_dim = rotary.default_seq_dim if seq_dim is None else seq_dim
            length = t.shape[seq_dim]
            seq = rotary.get_seq_pos(length, device=t.device, dtype=t.dtype, offset=offset)
            freqs = rotary.forward(seq, seq_len=length, offset=offset)
            if scale is not None or freqs.shape[-1] != t.shape[-1]:
                raise RuntimeError("local_roformer_directml_rotary_unsupported")
            return (t * freqs.cos() + rotate_half(t) * freqs.sin()).type(t.dtype)

        return rotate

    for module in model.modules():
        if isinstance(module, Attend) and module.flash:
            module.flash_attn = _directml_sdpa
        elif isinstance(module, RotaryEmbedding):
            module.rotate_queries_or_keys = full_width_rotation(module)
    model.to(device)
    model.band_split.register_forward_pre_hook(lambda module, args: tuple(arg.to(device) for arg in args))
    for estimator in model.mask_estimators:
        estimator.register_forward_hook(lambda module, args, output: output.cpu())
    return model


def _demix_roformer_on_gpu(engine, mix, chunk_frames, stride, chunk_progress=None):
    """Use the MDXC 0.23.0 window schedule with host-side overlap-add."""
    import torch
    from scipy.signal.windows import hamming

    frames = mix.shape[1]
    if frames < chunk_frames or stride <= 0:
        raise ValueError("local_roformer_chunk_geometry_invalid")

    window = torch.tensor(hamming(chunk_frames), device="cpu", dtype=torch.float32)
    vocals = torch.zeros((2, frames), device="cpu", dtype=torch.float32)
    weights = torch.zeros(frames, device="cpu", dtype=torch.float32)
    samples = torch.from_numpy(mix)
    offsets = range(0, frames, stride)
    with torch.no_grad():
        for completed, offset in enumerate(offsets, start=1):
            # Upstream repeats the last full window for every overhanging
            # offset. Preserve the count and order at the end of the track.
            start = min(offset, frames - chunk_frames)
            end = start + chunk_frames
            chunk = samples[:, start:end].unsqueeze(0).to(getattr(engine, "chunk_device", None) or engine.torch_device)
            prediction = engine.model_run(chunk)[0].cpu()
            del chunk
            if prediction.shape != (2, chunk_frames):
                raise RuntimeError(f"local_roformer_output_shape_invalid:{prediction.shape}")
            engine.overlap_add(vocals, prediction, window, start, chunk_frames)
            weights[start:end] += window
            if chunk_progress is not None:
                chunk_progress(completed, len(offsets))

    vocals.div_(weights.clamp_min_(1e-10))
    vocal_samples = vocals.numpy()
    return {"Vocals": vocal_samples, "Instrumental": mix - vocal_samples}


def load_local_roformer(model_dir, assets, *, device="cpu", cuda_adapter=""):
    """Build the pinned Vocals HQ MDXC engine on CPU from verified local bytes.

    The application supplies its trusted catalog pins in checkpoint, YAML order.
    The engine consumes stereo, channel-first float32 arrays via MDXC.demix.
    Checkpoint deserialization is independent of the inference device.
    """
    gpu_device = None
    directml = str(device).startswith("directml")
    if device != "cpu":
        try:
            if device == "mps":
                import platform as _platform
                import torch as _torch
                if not (
                    sys.platform == "darwin"
                    and _platform.machine() in {"arm64", "aarch64"}
                    and getattr(getattr(_torch, "backends", None), "mps", None)
                    and _torch.backends.mps.is_built()
                    and _torch.backends.mps.is_available()
                ):
                    raise ValueError("Apple MPS is not available on this host")
                gpu_device = _torch.device("mps")
            elif directml:
                gpu_device, _ = bind_directml_plus_device(device)
            elif cuda_adapter:
                gpu_device, _ = bind_cuda_device(device, cuda_adapter)
            else:
                gpu_device, _ = bind_rocm_device(device)
        except (CudaDeviceUnavailable, RocmDeviceUnavailable, DirectmlDeviceUnavailable) as exc:
            raise ValueError(f"local_roformer_device_unavailable:{exc}") from exc
        except ValueError as exc:
            raise ValueError(f"local_roformer_device_unsupported:{exc}") from exc
    version = _pkg_version("audio-separator")
    if gpu_device is None:
        supported = _LOCAL_ROFORMER_AUDIO_SEPARATOR_VERSIONS
    else:
        # The Windows runtimes ship 0.24.4; the other accelerators 0.23.0.
        supported = {"0.24.4"} if directml else {plus_cuda_runtime()[1]} if cuda_adapter else {"0.23.0"}
    if version not in supported:
        raise RuntimeError(f"local_roformer_unsupported_audio_separator_version:{version or 'unknown'}")
    if os.environ.get("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "").strip().lower() in {"1", "y", "yes", "true"}:
        raise RuntimeError("local_roformer_unsafe_torch_environment")
    checkpoint_pin, yaml_pin = assets

    # The cache can be replaced or edited during a run. Deserialize the exact
    # bytes hashed into the private snapshot, without reopening the cache file.
    with tempfile.TemporaryFile(mode="w+b") as checkpoint, io.BytesIO() as yaml_bytes:
        _copy_verified_roformer_asset(model_dir, checkpoint_pin, checkpoint)
        _copy_verified_roformer_asset(model_dir, yaml_pin, yaml_bytes)
        config, chunk_frames = _read_local_roformer_config(yaml_bytes)

        disable_onnxruntime_telemetry()
        import torch
        from audio_separator.separator.architectures.mdxc_separator import MDXCSeparator
        from audio_separator.separator.uvr_lib_v5.roformer.bs_roformer import BSRoformer
        from ml_collections import ConfigDict

        # NVIDIA, and AMD through ROCm (PyTorch calls both "cuda"). Measured: RTX 3060 laptop 270 to 102 s
        # for 4:00 on Windows and 241 to 93 s for 3:30 on Linux; RX 9070 on Linux 104 to 9 s for 0:48.
        # On Apple Silicon this was not faster, so MPS keeps the math route.
        fast_gpu = gpu_device is not None and not directml and device != "mps"

        class LocalRoformer(MDXCSeparator):
            chunk_progress = None
            attention = "directml" if directml else "cpu"

            def load_model(self):
                self.model_data_cfgdict = ConfigDict(config)
                try:
                    state_dict = torch.load(checkpoint, map_location="cpu", weights_only=True)
                except Exception as exc:
                    raise RuntimeError(f"local_roformer_checkpoint_load_failed:{exc}") from exc
                with torch.device("cpu"):
                    model = BSRoformer(**config["model"])
                try:
                    model.load_state_dict(state_dict, strict=True)
                except RuntimeError as exc:
                    raise RuntimeError(f"local_roformer_state_dict_incompatible:{exc}") from exc
                if directml:
                    self.chunk_device = torch.device("cpu")
                    self.model_run = _directml_network(
                        model, lambda network: _bind_roformer_directml(network, gpu_device),
                        *local_roformer_selfcheck_key(assets), str(device)).eval()
                    return
                if gpu_device is not None:
                    from audio_separator.separator.uvr_lib_v5.roformer.attend import Attend

                    # Override this model's dispatch. The upstream method
                    # re-enables alternate kernels inside its own context.
                    self.attention = "fast_fp16" if fast_gpu else "math"
                    for module in model.modules():
                        if isinstance(module, Attend) and module.flash:
                            module.flash_attn = _fast_sdpa if fast_gpu else _math_sdpa
                self.model_run = model.to(self.torch_device).eval()
                if fast_gpu:
                    self.model_run = _half_precision_network(self.model_run)

            def demix(self, mix):
                if gpu_device is None:
                    return super().demix(mix)
                return _demix_roformer_on_gpu(
                    self, mix, chunk_frames, int(self.overlap * self.sample_rate), self.chunk_progress,
                )

        config["is_roformer"] = True
        inference_device = gpu_device if gpu_device is not None else torch.device("cpu")
        common_config = {
            "logger": logging.getLogger(__name__),
            "log_level": logging.INFO,
            "torch_device": inference_device,
            "torch_device_cpu": torch.device("cpu"),
            "model_name": checkpoint_pin["file"],
            "model_data": config,
            "sample_rate": _LOCAL_ROFORMER_SAMPLE_RATE,
        }
        # These MDXC versions interpret overlap as the stride in seconds.
        # The YAML describes the number of overlapping chunks instead.
        stride = chunk_frames / config["inference"]["num_overlap"] / _LOCAL_ROFORMER_SAMPLE_RATE
        engine = LocalRoformer(common_config=common_config, arch_config={"overlap": stride})
    return engine, chunk_frames


def _processing_downloads_disabled() -> bool:
    value = os.environ.get("STEMWERK_PROCESSING_MAY_DOWNLOAD", "")
    return value.strip().lower() in {"0", "false", "no"}


def _disable_separator_downloads(separator: Any) -> None:
    def blocked_download(model_filename: str):
        raise RuntimeError(
            "processing_download_blocked: required model asset is not installed; run STEMwerk Setup Repair"
        )

    # audio-separator's single network sink (catalog, model-data JSON and model
    # files): keep its local "already present" behaviour, never fetch.
    def local_file_only(url: str, output_path: str):
        if os.path.isfile(output_path):
            return
        raise RuntimeError(
            f"processing_download_blocked: required setup file {Path(str(output_path)).name} is not installed; "
            "run STEMwerk Setup Repair"
        )

    try:
        separator.download_model_files = blocked_download
        separator.download_file_if_not_exists = local_file_only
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
    count, channel ordering and sample rate are preserved exactly. WAV
    output is written as 32-bit float (Stage H2a), without normalization.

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
    if str(stem_path).lower().endswith(".wav"):
        # Stage H2a: keep the model's float output. The library default WAV
        # subtype is PCM_16, which quantizes and clips samples above unity.
        sf.write(str(stem_path), source, self.sample_rate, format="WAV", subtype="FLOAT")
    else:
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
    disable_onnxruntime_telemetry()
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


# audio-separator 0.23.0 bundles its own Demucs fork. Its tqdm iterator
# advances after each split future is consumed and accumulated into the mix.
_DEMUCS_APPLY_SHA256 = "f2831fafa0fd6ce068cf65be4ec20e214b7b2abe158db9cef56e22f53fe3af75"
_DEMUCS_ARCH_SHA256 = "c5b5a552319724eff8f220fa2477cea256a0d2e9c087bf6c396c3d86bc6fe3c8"
# The Windows DirectML runtime ships 0.24.4. Its apply.py is byte-identical to 0.23.0;
# only the architecture module differs, and demix_demucs still calls apply_model once.
_DEMUCS_ARCH_0244_SHA256 = "3361acb5e1a3f500bc93277b1ce7d0b8ca5535eac565784a937fa0a2023600d5"


def _demucs_source_matches(function, expected):
    try:
        source = Path(function.__code__.co_filename).read_bytes().replace(b"\r\n", b"\n")
        return hashlib.sha256(source).hexdigest() == expected
    except (AttributeError, OSError):
        return False


def _observed_demucs_apply(apply, report):
    """Observe this invocation's split loop without altering library globals.

    Per-pass exact counters: each pass's total is the length of the futures
    list the original library actually created for that pass, revealed the
    moment the pass starts. The original draws a random offset per pass, so
    the split count per pass cannot be known upfront without consuming
    random values early; observing the submitted futures is exact and does
    not touch the random sequence, weights, or output path. Reports are
    (completed_in_pass, pass_size, current_pass, total_passes).
    """
    from types import FunctionType, SimpleNamespace

    def observed(model, mix, **kwargs):
        shifts = kwargs.get("shifts", 1)
        split = kwargs.get("split", True)
        if not split or not kwargs.get("progress"):
            return apply(model, mix, **kwargs)
        scope = apply.__globals__.copy()
        members = list(model.models) if isinstance(model, scope["BagOfModels"]) else [model]
        total_passes = len(members) * max(1, shifts)
        if total_passes <= 0 or mix.shape[-1] <= 0:
            return apply(model, mix, **kwargs)
        current_pass = 0
        trustworthy = True
        tqdm = scope["tqdm"].tqdm

        def observe(futures):
            nonlocal current_pass, trustworthy
            current_pass += 1
            pass_size = len(futures)
            if current_pass > total_passes or pass_size <= 0:
                trustworthy = False
            completed = 0
            for future in tqdm(futures):
                yield future
                completed += 1
                if trustworthy:
                    report(completed, pass_size, current_pass, total_passes)

        scope["tqdm"] = SimpleNamespace(tqdm=observe)
        run = FunctionType(apply.__code__, scope, apply.__name__, apply.__defaults__, apply.__closure__)
        scope["apply_model"] = run
        return run(model, mix, **kwargs)

    return observed


def _demucs_progress_separator(separator, report):
    """Return a private adapter for the reviewed dependency or the original, naming why.

    The adapter is an observation, not a correctness gate: the model still loads and runs without it, so
    declining to attach it is not a substitution of the model or the device. It is still a version
    condition, and a condition is reported rather than silently absorbed. Each early return therefore
    names the reason it kept the original separator on stderr, where the worker's log carries it.
    """
    from copy import copy
    from types import FunctionType, MethodType

    arch_sha256 = _DEMUCS_ARCH_SHA256
    if _pkg_version("audio-separator") == "0.24.4":
        arch_sha256 = _DEMUCS_ARCH_0244_SHA256
    elif _pkg_version("audio-separator") != "0.23.0":
        print(
            "STEMWERK_DIAG demucs_progress_adapter=original reason=audio_separator_version:"
            + (_pkg_version("audio-separator") or "unknown"),
            file=sys.stderr,
            flush=True,
        )
        return separator
    model = getattr(separator, "model_instance", None)
    demix = getattr(model, "demix_demucs", None)
    if not _demucs_source_matches(demix, arch_sha256):
        print(
            "STEMWERK_DIAG demucs_progress_adapter=original reason=demucs_architecture_source_mismatch",
            file=sys.stderr,
            flush=True,
        )
        return separator
    scope = demix.__func__.__globals__.copy()
    apply = scope.get("apply_model")
    if not _demucs_source_matches(apply, _DEMUCS_APPLY_SHA256):
        print(
            "STEMWERK_DIAG demucs_progress_adapter=original reason=demucs_apply_source_mismatch",
            file=sys.stderr,
            flush=True,
        )
        return separator
    scope["apply_model"] = _observed_demucs_apply(apply, report)
    adapted = copy(separator)
    adapted.model_instance = copy(model)
    adapted.model_instance.demix_demucs = MethodType(FunctionType(demix.__func__.__code__, scope), adapted.model_instance)
    return adapted


class StemSeparator:
    """High-level wrapper around audio-separator for stem separation."""

    def __init__(
        self,
        model: str = "htdemucs",
        device: str = "auto",
        quality: str = DEFAULT_QUALITY,
        local_mdx_models: Optional[Dict[str, Dict[str, Any]]] = None,
        *,
        preserve_local_mdx_gain: bool = False,
        cuda_adapter: str = "",
    ) -> None:
        disable_onnxruntime_telemetry()
        self.model = model
        self.device = device
        normalized_quality = (quality or DEFAULT_QUALITY).strip().lower()
        if normalized_quality not in QUALITY_PRESETS:
            raise ValueError(f"Unknown quality preset '{quality}'. Use one of {sorted(QUALITY_PRESETS)}.")
        self.quality = normalized_quality
        # The gain-preserving path uses a fresh pinned MDX instance and its own WAV writer.
        self.preserve_local_mdx_gain = preserve_local_mdx_gain
        self.cuda_adapter = cuda_adapter
        # Opt-in local-only MDX-Net assets {model filename: pinned spec}.
        self.local_mdx_models: Dict[str, Dict[str, Any]] = {}
        for _mdx_name, _mdx_spec in (local_mdx_models or {}).items():
            _validate_local_mdx_spec(_mdx_spec)
            self.local_mdx_models[str(_mdx_name)] = _mdx_spec
        self.on_progress: Optional[ProgressCallback] = None
        self.on_phase: Optional[Callable[[str], None]] = None
        self.on_local_mdx_chunk: Optional[Callable[[int, int], None]] = None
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
        *,
        gpu_device=None,
    ) -> Tuple[Any, bool, str, bool]:
        disable_onnxruntime_telemetry()
        from audio_separator.separator import Separator

        separator_class = Separator
        if gpu_device is not None:
            import torch

            class LocalGpuSeparator(Separator):
                def setup_torch_device(self, system_info):
                    self.torch_device = gpu_device
                    self.torch_device_cpu = torch.device("cpu")
                    self.onnx_execution_provider = None

            separator_class = LocalGpuSeparator
        elif self.preserve_local_mdx_gain and str(separator_device) == "cpu" and sys.platform == "darwin":
            import torch

            class LocalCpuSeparator(Separator):
                def setup_torch_device(self, system_info):
                    self.torch_device = torch.device("cpu")
                    self.torch_device_cpu = torch.device("cpu")
                    # Keep explicit CPU strictly on CPUExecutionProvider on macOS
                    # rather than letting audio-separator auto-select CoreML EP.
                    self.onnx_execution_provider = ["CPUExecutionProvider"]

            separator_class = LocalCpuSeparator

        if not self.preserve_local_mdx_gain:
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
            if not self.preserve_local_mdx_gain:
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

            separator = separator_class(**kwargs)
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
            if not self.preserve_local_mdx_gain:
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
        if self.preserve_local_mdx_gain and str(model_name) not in self.local_mdx_models:
            raise ValueError("local_mdx_fidelity_configuration_invalid:local pinned model required")

        self._emit_progress(0.0, "Initializing")
        # Closest safe model/backend setup wrapper: device selection, separator
        # construction/cache lookup, and optional audio-separator load_model().
        self._emit_phase("model_setup_start")

        if str(self.device).lower() == "cpu":
            for key in ("CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
                os.environ[key] = ""

        import torch

        gpu_device = None
        if self.preserve_local_mdx_gain and str(self.device).lower() != "cpu":
            try:
                if str(self.device).lower() == "mps":
                    import platform as _platform
                    if not (
                        sys.platform == "darwin"
                        and _platform.machine() in {"arm64", "aarch64"}
                        and getattr(getattr(torch, "backends", None), "mps", None)
                        and torch.backends.mps.is_built()
                        and torch.backends.mps.is_available()
                    ):
                        raise ValueError("Apple MPS is not available on this host")
                    gpu_device = torch.device("mps")
                    device_name = "Apple MPS"
                elif str(self.device).lower().startswith("directml"):
                    gpu_device, device_name = bind_directml_plus_device(str(self.device).lower())
                elif self.cuda_adapter:
                    gpu_device, adapter = bind_cuda_device(self.device, self.cuda_adapter)
                    device_name = adapter["name"]
                else:
                    gpu_device, adapters = bind_rocm_device(self.device)
                    device_name = adapters[int(str(gpu_device).split(":")[1])].name
            except (CudaDeviceUnavailable, RocmDeviceUnavailable, DirectmlDeviceUnavailable) as exc:
                raise ValueError(f"local_mdx_device_unavailable:{exc}") from exc
            except ValueError as exc:
                raise ValueError(f"local_mdx_device_unsupported:{exc}") from exc
            directml = str(self.device).lower().startswith("directml")
            required = "0.24.4" if directml else plus_cuda_runtime()[1] if self.cuda_adapter else "0.23.0"
            if _pkg_version("audio-separator") != required:
                backend = "DirectML" if directml else (
                    "MPS" if str(gpu_device) == "mps" else ("CUDA" if self.cuda_adapter else "ROCm"))
                raise RuntimeError(f"local_mdx_unsupported_audio_separator_version:{backend} requires {required}")
            device_id = str(self.device).lower() if directml else str(gpu_device)
        else:
            device_id, device_name = select_device(self.device)

        if gpu_device is None and isinstance(device_id, str) and device_id.startswith("cuda:"):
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
            gpu_device=gpu_device,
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

        self._emit_progress(0, f"Initializing [{effective_device_name}]")

        if created:
            loading_done = threading.Event()

            def loading_progress_thread() -> None:
                start = time.time()
                while not loading_done.is_set():
                    elapsed = time.time() - start
                    percent = 0  # Model loading has no measured work total.

                    if elapsed < 60:
                        self._emit_progress(percent, f"Loading model ({elapsed:.0f}s) [{effective_device_name}]")
                    else:
                        mins = int(elapsed) // 60
                        secs = int(elapsed) % 60
                        self._emit_progress(percent, f"Loading model ({mins}:{secs:02d}) [{effective_device_name}]")

                    loading_done.wait(0.4)

            loading_worker = threading.Thread(target=loading_progress_thread, daemon=True)
            loading_worker.start()

            self._emit_progress(0, f"Loading AI model [{effective_device_name}]")

            audio_ver = _pkg_version("audio-separator") or ""
            demucs_name = model_name[:-5] if str(model_name).endswith(".yaml") else str(model_name)
            local_mdx_spec = self.local_mdx_models.get(str(model_name))
            if local_mdx_spec is not None:
                separator.logger.info(f"Loading local-only MDX asset {model_name}...")
                try:
                    _load_local_mdx_asset(separator, model_name, local_mdx_spec, gpu_device=gpu_device)
                except BaseException:
                    loading_done.set()
                    loading_worker.join(timeout=1.0)
                    raise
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
            self._emit_progress(0, f"Using cached model [{effective_device_name}]")

        self._set_separator_output(separator, output_path)
        self._emit_phase("model_setup_end")

        self._emit_progress(0, f"Starting separation [{effective_device_name}]")

        processing_done = threading.Event()
        counted_progress = threading.Event()
        emit_lock = threading.Lock()

        def progress_thread() -> None:
            start = time.time()
            while not processing_done.is_set():
                elapsed = time.time() - start
                mins_elapsed = int(elapsed) // 60
                secs_elapsed = int(elapsed) % 60
                # Indeterminate fallback only: once the observed Demucs split
                # counters report real work, the ticker stops so the two
                # sources can never fight over the displayed percent.
                with emit_lock:
                    if counted_progress.is_set() or processing_done.is_set():
                        return
                    self._emit_progress(
                        0,
                        f"Processing ({mins_elapsed}:{secs_elapsed:02d}) [{effective_device_name}]",
                    )
                processing_done.wait(0.3)

        active_separator = separator
        if self.on_progress is not None and not self.preserve_local_mdx_gain:
            def report_demucs(count, total, current_pass, passes):
                if total <= 0 or passes <= 0 or current_pass < 1 or current_pass > passes:
                    return
                # Each pass is one full-mix inference sweep, so passes carry
                # equal weight; the segment counter is exact within the pass.
                fraction = ((current_pass - 1) + count / total) / passes
                percent = min(99, int(100 * fraction))
                with emit_lock:
                    counted_progress.set()
                    self._emit_progress(percent, f"Demucs segments {count}/{total} pass {current_pass}/{passes} (pass-local)")

            active_separator = _demucs_progress_separator(separator, report_demucs)

        progress_worker = None
        if self.on_progress is not None:
            progress_worker = threading.Thread(target=progress_thread, daemon=True)
            progress_worker.start()

        self._emit_phase("separate_start")
        try:
            if self.preserve_local_mdx_gain:
                model = separator.model_instance
                if self.on_local_mdx_chunk is not None:
                    model.chunk_progress = self.on_local_mdx_chunk
                output_files = _separate_local_mdx_float(model, input_path, output_path)
            else:
                output_files = active_separator.separate(str(input_path)) or []
        finally:
            processing_done.set()
            if progress_worker is not None:
                progress_worker.join(timeout=1.0)
            self._emit_phase("separate_end")

        self._emit_progress(0, "Writing stems")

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
