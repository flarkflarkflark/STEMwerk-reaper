#!/usr/bin/env python3
"""Isolated DrumSep stage2 helper for STEMwerk Direct Drum Kit Split."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.metadata as metadata
import inspect
import json
import os
import re
import shutil
import sys
import traceback
import yaml
from pathlib import Path
from typing import Any
import time


EXPECTED_STEMS = ("kick", "snare", "toms", "hihat", "ride", "crash")
DRUMSEP_MODEL_ALIAS = "MDX23C-DrumSep-aufr33-jarredou.ckpt"
DRUMSEP_MODEL_FILENAME = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"
DRUMSEP_MODEL_YAML = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml"
DRUMSEP_ASSET_MANIFEST = Path(__file__).with_name("stemwerk_core_models.json")
REAPER_FILENAMES = {
    "kick": "kick.wav",
    "snare": "snare.wav",
    "toms": "toms.wav",
    "hihat": "hi-hat.wav",
    "ride": "ride.wav",
    "crash": "crash.wav",
}
DIRECT_DEMIX_KEYS = ("Kick", "Snare", "Toms", "Hh", "Ride", "Crash")
LOW_VRAM_THRESHOLD_BYTES = 6 * 1024 * 1024 * 1024
CUDA_FAILURE_GUIDANCE = "CUDA Drum Kit Split failed on this GPU. Try CPU/low-VRAM mode or rebuild/repair runtime."
CUDA_ARCHITECTURE_UNSUPPORTED_GUIDANCE = (
    "This GPU's compute architecture is not supported by the installed CUDA runtime. "
    "Run STEMwerk Repair to install a matched runtime, or use CPU/DirectML mode."
)


class DirectDemixValidationError(RuntimeError):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class ManagedDrumSepResolution:
    def __init__(self, model_name: str, model_path: Path, config_path: Path, action: str):
        self.model_name = model_name
        self.model_path = model_path
        self.config_path = config_path
        self.action = action


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_managed_drumsep_checkpoint(model_dir: Path, requested_model: str) -> ManagedDrumSepResolution:
    """Resolve ASEP catalog aliases to existing managed files without mutating the cache."""
    model_dir = Path(model_dir)
    requested_name = Path(str(requested_model or "")).name
    canonical = model_dir / DRUMSEP_MODEL_FILENAME
    config = model_dir / DRUMSEP_MODEL_YAML
    alias = model_dir / DRUMSEP_MODEL_ALIAS
    known = {DRUMSEP_MODEL_ALIAS, DRUMSEP_MODEL_FILENAME}
    if requested_name not in known:
        return ManagedDrumSepResolution(str(requested_model or ""), model_dir / requested_name, config, "none")
    if not canonical.is_file():
        raise DirectDemixValidationError(
            "drumsep_canonical_checkpoint_missing",
            "Managed canonical DrumSep checkpoint is missing; run STEMwerk Repair before processing.",
        )
    if not config.is_file():
        raise DirectDemixValidationError(
            "drumsep_canonical_config_missing",
            "Managed canonical DrumSep config is missing; run STEMwerk Repair before processing.",
        )
    action = "use_canonical"
    if alias.is_file() and alias.resolve() != canonical.resolve():
        if _sha256_file(alias) != _sha256_file(canonical):
            raise DirectDemixValidationError(
                "drumsep_checkpoint_alias_checksum_mismatch",
                "Existing DrumSep checkpoint alias differs from the managed canonical checkpoint; run STEMwerk Repair.",
            )
        action = "use_canonical_alias_compatible"
    return ManagedDrumSepResolution(DRUMSEP_MODEL_FILENAME, canonical, config, action)


def _configure_managed_drumsep_checkpoint(separator: Any, resolution: ManagedDrumSepResolution) -> None:
    """Install the helper's local-only acquisition boundary on a constructed Separator.

    This helper is a processing-only route, so it is never an authorized provisioning path
    (approved plan LI-03.4, runtime contract SS5, decision OD-7). audio-separator's
    `download_model_files` is its single network sink: a name outside the managed pair can only
    be resolved by fetching download_checks.json and then the model files, which is both a request
    and a model-cache write. It is therefore replaced here rather than delegated to: the managed
    pair is answered from the local files this helper was given, and every other name is refused
    before the library can request anything. That closes the residual risk recorded in
    docs/INF-01-RCA.md R2, which was reachable through a standalone helper invocation because the
    DKS worker rejects those names earlier (audio_separator_process.py:1514).

    A refusal is not a substitution: no other model is loaded in place of the requested name, and
    no device or route fallback is taken. The reason vocabulary is the one core already uses for a
    blocked processing acquisition (vendor/stemwerk-core/src/stemwerk_core/separator.py:750-766), so
    the result JSON reports the truthful reason rather than a generic model-load failure.
    """

    def resolve_model_files(model_filename: str):
        requested_name = Path(str(model_filename or "")).name
        if requested_name not in {DRUMSEP_MODEL_ALIAS, DRUMSEP_MODEL_FILENAME}:
            raise DirectDemixValidationError(
                "processing_download_blocked",
                f"processing_download_blocked: requested model {requested_name} is not the managed DrumSep pair "
                "and cannot be acquired during processing; run STEMwerk Setup Repair",
            )
        return (
            DRUMSEP_MODEL_FILENAME,
            "MDXC",
            "STEMwerk managed DrumSep 6stem",
            str(resolution.model_path),
            str(resolution.config_path.resolve()),
        )

    separator.download_model_files = resolve_model_files


def load_verified_drumsep_model(separator: Any, model_dir: Path) -> None:
    """Verify and load the pinned local MDXC pair without consulting a registry."""
    assets = json.loads(DRUMSEP_ASSET_MANIFEST.read_text(encoding="utf-8"))["drumsep"]["assets"]
    pins = {asset["file"]: asset for asset in assets}
    for filename in (DRUMSEP_MODEL_FILENAME, DRUMSEP_MODEL_YAML):
        path = model_dir / filename
        if not path.is_file():
            raise DirectDemixValidationError("model_missing", str(path))
        asset = pins[filename]
        if path.is_symlink() or path.stat().st_size != asset["size"] or _sha256_file(path) != asset["sha256"]:
            raise DirectDemixValidationError("model_integrity_failed", str(path))

    resolution = _resolve_managed_drumsep_checkpoint(model_dir, DRUMSEP_MODEL_FILENAME)
    _configure_managed_drumsep_checkpoint(separator, resolution)
    separator.load_model(resolution.model_name)


def _probe_gpu_device(device: str) -> tuple[bool, str, dict[str, str]]:
    requested = str(device or "").strip().lower()
    if requested not in {"cuda", "rocm", "directml"}:
        return True, "not_requested", {}
    if requested == "directml":
        try:
            import onnxruntime as ort
            import torch
            import torch_directml

            if not bool(torch_directml.is_available()):
                return False, "torch_directml_unavailable", {}
            providers = [str(item) for item in ort.get_available_providers()]
            if "DmlExecutionProvider" not in providers:
                return False, "onnxruntime_dml_provider_missing", {"onnx_providers": "|".join(providers)}
            device_obj = torch_directml.device()
            tensor = torch.ones((1, 1, 8, 8), device=device_obj)
            weight = torch.ones((1, 1, 3, 3), device=device_obj)
            output = torch.nn.functional.conv2d(tensor, weight)
            return True, "ok", {
                "tensor_device": str(tensor.device),
                "conv_device": str(output.device),
                "onnx_provider": "DmlExecutionProvider",
                "torch_version": str(getattr(torch, "__version__", "")),
            }
        except Exception as exc:
            return False, f"{type(exc).__name__}:{exc}", {}
    try:
        import torch

        hip = str(getattr(torch.version, "hip", "") or "")
        cuda_version = str(getattr(torch.version, "cuda", "") or "")
        available = bool(torch.cuda.is_available())
        if requested == "rocm" and not hip:
            return False, "rocm_no_hip", {"torch_hip": hip, "torch_cuda": cuda_version}
        if requested == "cuda" and hip:
            return False, "cuda_runtime_is_rocm", {"torch_hip": hip, "torch_cuda": cuda_version}
        if not available:
            return False, "torch_cuda_unavailable", {"torch_hip": hip, "torch_cuda": cuda_version}
        compute_capability = ""
        conv_device = ""
        if requested == "cuda":
            try:
                major, minor = torch.cuda.get_device_capability(0)
                compute_capability = f"{major}.{minor}"
            except Exception:
                compute_capability = ""
            # torch.cuda.is_available() only proves the driver is visible; a cu121-era
            # build on a Blackwell (sm_120) GPU still reports available=True and then
            # fails at real inference with "no kernel image is available for execution
            # on the device". Launch a real conv2d kernel so that failure is caught here.
            # (ROCm is out of scope for this Windows Blackwell fix and keeps its
            # existing bare-allocation probe below unchanged.)
            tensor = torch.ones((1, 1, 8, 8), dtype=torch.float32, device="cuda:0")
            weight = torch.ones((1, 1, 3, 3), dtype=torch.float32, device="cuda:0")
            output = torch.nn.functional.conv2d(tensor, weight)
            torch.cuda.synchronize()
            conv_device = str(output.device)
        else:
            tensor = torch.ones(1, device="cuda:0")
        total_memory = 0
        try:
            props = torch.cuda.get_device_properties(0)
            total_memory = int(getattr(props, "total_memory", 0) or 0)
        except Exception:
            total_memory = 0
        return True, "ok", {
            "torch_hip": hip,
            "torch_cuda": cuda_version,
            "compute_capability": compute_capability,
            "tensor_device": str(tensor.device),
            "conv_device": conv_device,
            "device_name": str(torch.cuda.get_device_name(0)),
            "total_memory_bytes": str(total_memory or ""),
            "total_memory_gib": f"{(total_memory / float(1024 ** 3)):.1f}" if total_memory else "",
            "low_vram": "yes" if total_memory and total_memory <= LOW_VRAM_THRESHOLD_BYTES else ("no" if total_memory else ""),
        }
    except Exception as exc:
        return False, f"{type(exc).__name__}:{exc}", {}


def _requested_directml_adapter_index(device: str, requested_device: str) -> int | None:
    """Adapter index of an explicit ``directml:N`` request.

    None means no specific adapter was requested (Auto / bare ``directml``),
    which keeps torch-directml's default adapter exactly as before.
    """
    if str(device or "").strip().lower() != "directml":
        return None
    match = re.fullmatch(r"directml:(\d+)", str(requested_device or "").strip().lower())
    return int(match.group(1)) if match else None


def _probe_directml_adapter(index: int) -> tuple[bool, str, dict[str, str]]:
    # Same checks as _probe_gpu_device's DirectML branch, but on the requested
    # adapter: bare torch_directml.device() always returns the default adapter.
    try:
        import onnxruntime as ort
        import torch
        import torch_directml

        if not bool(torch_directml.is_available()):
            return False, "torch_directml_unavailable", {}
        providers = [str(item) for item in ort.get_available_providers()]
        if "DmlExecutionProvider" not in providers:
            return False, "onnxruntime_dml_provider_missing", {"onnx_providers": "|".join(providers)}
        count = int(torch_directml.device_count())
        if index >= count:
            return False, f"directml_adapter_index_out_of_range:requested={index},available={count}", {}
        device_obj = torch_directml.device(index)
        tensor = torch.ones((1, 1, 8, 8), device=device_obj)
        weight = torch.ones((1, 1, 3, 3), device=device_obj)
        output = torch.nn.functional.conv2d(tensor, weight)
        expected = f"privateuseone:{index}"
        if str(output.device) != expected:
            return False, f"directml_adapter_binding_mismatch:expected={expected},actual={output.device}", {}
        return True, "ok", {
            "tensor_device": str(tensor.device),
            "conv_device": str(output.device),
            "device_name": str(torch_directml.device_name(index)).strip("\x00").strip(),
            "onnx_provider": "DmlExecutionProvider",
            "torch_version": str(getattr(torch, "__version__", "")),
        }
    except Exception as exc:
        return False, f"{type(exc).__name__}:{exc}", {}


def _bind_separator_directml_adapter(separator: Any, index: int) -> None:
    # audio-separator's configure_dml() binds bare torch_directml.device()
    # (adapter 0); load_model() reads torch_device at load time, so rebinding
    # here moves the model onto the requested adapter.
    import torch_directml

    dml_device = torch_directml.device(index)
    separator.torch_device = dml_device
    separator.torch_device_dml = dml_device


def _classify_runtime_exception(exc: Exception, device: str, gpu_probe: dict[str, str]) -> tuple[str, str]:
    text = f"{type(exc).__name__}: {exc}"
    lower = text.lower()
    requested = str(device or "").strip().lower()
    if requested == "cuda":
        if "no kernel image is available for execution on the device" in lower:
            return "cuda_architecture_unsupported", CUDA_ARCHITECTURE_UNSUPPORTED_GUIDANCE
        if "illegal memory access was encountered" in lower:
            return "cuda_illegal_memory_access", CUDA_FAILURE_GUIDANCE
        if "cuda out of memory" in lower:
            return "cuda_out_of_memory", CUDA_FAILURE_GUIDANCE
    return "", ""


def normalize_stem_name(value: str | Path) -> str | None:
    text = Path(value).stem if isinstance(value, Path) else str(value or "")
    normalized = "".join(ch for ch in text.lower() if ch.isalnum())
    if "kick" in normalized:
        return "kick"
    if "snare" in normalized:
        return "snare"
    if "toms" in normalized or normalized.endswith("tom") or "tomtom" in normalized:
        return "toms"
    if normalized in {"hh", "hihat", "hat"} or "hihat" in normalized or "hihat" in normalized.replace("hh", "hihat"):
        return "hihat"
    if "ride" in normalized:
        return "ride"
    if "crash" in normalized:
        return "crash"
    return None


def _json_default(value: Any) -> str:
    return str(value)


def write_result(path: Path, payload: dict[str, Any]) -> None:
    # Carry the parent process's run/job identity into this helper's own
    # evidence (purely additive; never overrides fields the caller set).
    run_id = os.environ.get("STEMWERK_RUN_ID", "")
    job_id = os.environ.get("STEMWERK_JOB_ID", "")
    if run_id and "run_id" not in payload:
        payload = {**payload, "run_id": run_id}
    if job_id and "job_id" not in payload:
        payload = {**payload, "job_id": job_id}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=_json_default) + "\n", encoding="utf-8")


def _candidate_paths(output_dir: Path, raw_outputs: Any, before: set[Path]) -> list[Path]:
    candidates: list[Path] = []
    if isinstance(raw_outputs, (list, tuple, set)):
        for item in raw_outputs:
            try:
                p = Path(str(item))
            except Exception:
                continue
            if not p.is_absolute():
                p = output_dir / p
            candidates.append(p)

    for p in sorted(output_dir.glob("*.wav")):
        if p.resolve() not in before:
            candidates.append(p)

    unique: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        key = str(p.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def normalize_outputs(output_dir: Path, raw_outputs: Any, before: set[Path]) -> tuple[dict[str, str], list[str]]:
    stems: dict[str, str] = {}
    raw_paths: list[str] = []
    for path in _candidate_paths(output_dir, raw_outputs, before):
        raw_paths.append(str(path))
        stem_key = normalize_stem_name(path)
        if not stem_key:
            continue
        if not path.exists():
            continue
        target = output_dir / REAPER_FILENAMES[stem_key]
        if path.resolve() != target.resolve():
            if target.exists():
                target.unlink()
            shutil.move(str(path), str(target))
        stems[stem_key] = str(target)
    return stems, raw_paths


def _uvr_equivalent_mdxc_reconstruction(concrete, mix):
    """Corrected MDX-C overlap-add reconstruction matching UVR 5.6.0's own
    numerics, for the non-Roformer path only (the only path DrumSep's
    Jarredou MDX23C model uses).

    Forensic investigation (STEMwerk issue #118 DrumSep quality follow-up)
    proved -- by holding checkpoint bytes, YAML config, device, and input
    audio all identical between UVR 5.6.0 and audio-separator 0.34.1 -- that
    the two only diverge meaningfully for the Snare stem of this model
    (correlation ~0.68 vs >0.99 for every other stem). Reproducing UVR's own
    chunk-building (explicit contiguous slicing, not mix.unfold()'s
    non-contiguous strided view) together with its sequential incremental
    overlap-add merge (instead of audio-separator's indexed range-add into a
    pre-sized buffer) made the divergence disappear (correlation >0.9999 for
    every stem including Snare; Hat->Snare leakage ratio moved from 1.72 to
    0.82, matching UVR almost exactly). Both strategies are algebraically
    equivalent in exact arithmetic; the difference is only numerically
    consequential in combination with the non-contiguous unfold() view for
    this specific model, which is why patching accumulation order alone
    (keeping unfold()) reproduces byte-identical results to the unpatched
    original -- verified directly, not merely reasoned about.

    Pure tensor arithmetic, no CUDA-specific assumptions; identical on CPU,
    CUDA, ROCm, and MPS.
    """
    import torch
    from tqdm import tqdm

    try:
        num_stems = concrete.model_run.num_target_instruments
    except AttributeError:
        num_stems = concrete.model_run.module.num_target_instruments

    if concrete.override_model_segment_size:
        mdx_segment_size = concrete.segment_size
    else:
        mdx_segment_size = concrete.model_data_cfgdict.inference.dim_t

    chunk_size = concrete.model_data_cfgdict.audio.hop_length * (mdx_segment_size - 1)
    hop_size = chunk_size // concrete.overlap
    pad_size = hop_size - (mix.shape[1] - chunk_size) % hop_size
    mix = torch.cat([torch.zeros(2, chunk_size - hop_size), mix, torch.zeros(2, pad_size + chunk_size - hop_size)], 1)

    chunk_list = []
    pos = 0
    while pos + chunk_size <= mix.shape[1]:
        chunk_list.append(mix[:, pos : pos + chunk_size])
        pos += hop_size
    chunks = torch.stack(chunk_list)
    batches = [chunks[i : i + concrete.batch_size] for i in range(0, len(chunks), concrete.batch_size)]

    overlap_width = chunk_size - hop_size
    # The whole length at once. Growing it with every chunk copied all earlier audio again each time:
    # more than 100 GB for a song of 3:30, and four times as much for one twice as long.
    total_width = overlap_width + hop_size * len(chunks)
    accumulator = torch.zeros(num_stems, 2, total_width) if num_stems > 1 else torch.zeros(2, total_width)
    position = 0

    # tqdm only wraps the iterable: iteration count, order and every tensor
    # operation below are untouched. It restores the real per-batch progress
    # audio-separator's own MDXC path emits, which this UVR-equivalent
    # reconstruction otherwise leaves silent -- the caller scrapes that same
    # "NN%|" format. Its 100% means "inference loop done", not "job done"; the
    # caller maps it into the reserved 1..90 band so writing keeps 95 and only
    # genuine completion reaches 100.
    with torch.no_grad():
        for batch in tqdm(batches):
            single_batch_result = concrete.model_run(batch.to(concrete.torch_device))
            for individual_output in single_batch_result:
                individual_output_cpu = individual_output.cpu()
                fresh = position + overlap_width
                accumulator[..., position:fresh] += individual_output_cpu[..., :overlap_width]
                accumulator[..., fresh:position + chunk_size] = individual_output_cpu[..., overlap_width:]
                position += hop_size

    inferenced_outputs = accumulator[..., overlap_width : -(pad_size + overlap_width)] / concrete.overlap
    return {
        key: value
        for key, value in zip(concrete.model_data_cfgdict.training.instruments, inferenced_outputs.cpu().detach().numpy())
    }


def _reversible_input_scale(mix: Any, max_peak: Any, min_peak: Any) -> tuple[Any, float]:
    """Stage H2a: common, reversible input scaling for a bounded-input model.

    Applies exactly the bounds of audio-separator's spec_utils.normalize to
    the input mix, but returns the factor so every stem is restored with one
    common inverse factor. Relative stem levels are never changed.
    """
    import math

    import numpy as np

    data = np.asarray(mix)
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    if not math.isfinite(peak):
        raise ValueError("drumsep_input_nonfinite")
    target = peak
    if max_peak is not None and peak > float(max_peak):
        target = float(max_peak)
    elif min_peak is not None and peak < float(min_peak) and peak > 0.0:
        target = float(min_peak)
    if peak == 0.0 or target == peak:
        return data, 1.0
    scale = target / peak
    return (data.astype(np.float64) * scale).astype(np.float32), scale


def _restore_input_scale(stem: Any, scale: float) -> Any:
    """Undo _reversible_input_scale on one stem with the shared factor."""
    import numpy as np

    data = np.asarray(stem)
    if scale == 1.0:
        return data.astype(np.float32, copy=False)
    return (data.astype(np.float64) / scale).astype(np.float32)


def _run_uvr_equivalent_mdxc_separation(separator: Any, input_path: Path, output_dir: Path) -> list[str] | None:
    """Run DrumSep separation using the UVR-equivalent reconstruction above
    instead of audio_separator.Separator.separate()'s MDXC accumulation,
    writing files with the same naming convention consumed downstream by
    normalize_outputs(). Only applies to the exact six-target, non-Roformer,
    non-pitch-shifted DrumSep model contract (Kick/Snare/Toms/Hh/Ride/Crash);
    returns None if the loaded model doesn't match that shape so the caller
    can fall back to the stock sep.separate() call unchanged.
    """
    concrete = getattr(separator, "model_instance", None)
    if concrete is None or not hasattr(concrete, "model_data_cfgdict") or getattr(concrete, "is_roformer", True):
        return None
    if getattr(concrete, "pitch_shift", 0) != 0:
        return None
    training = concrete.model_data_cfgdict.training
    if training.target_instrument or tuple(training.instruments) != DIRECT_DEMIX_KEYS:
        return None

    import soundfile as sf

    mix = concrete.prepare_mix(str(input_path))
    # Stage H2a: one reversible input factor instead of an unrestored input
    # normalization followed by independent per-stem normalization.
    mix, input_scale = _reversible_input_scale(
        mix, concrete.normalization_threshold, concrete.amplification_threshold)
    print(f"drumsep_input_scale={input_scale:.9g}", file=sys.stderr)

    import torch

    mix_tensor = torch.tensor(mix, dtype=torch.float32)
    sources = _uvr_equivalent_mdxc_reconstruction(concrete, mix_tensor)

    audio_file_base = Path(str(input_path)).stem
    raw_outputs: list[str] = []
    for stem_name, value in sources.items():
        if hasattr(value, "detach"):
            value = value.detach().cpu().numpy()
        stem_source = _restore_input_scale(value, input_scale)
        out_path = Path(output_dir) / f"{audio_file_base}_({stem_name}).wav"
        sf.write(str(out_path), stem_source.T, 44100, format="WAV", subtype="FLOAT")
        raw_outputs.append(str(out_path))
    return raw_outputs


def _error_payload(reason: str, stage: str, message: str, **extra: Any) -> dict[str, Any]:
    payload = {
        "ok": False,
        "error_stage": stage,
        "error_reason": reason,
        "message": message,
    }
    payload.update(extra)
    return payload


def _emit_output_count_markers(expected_count: int, actual_count: int, mismatch: bool) -> None:
    print(f"expected_drum_outputs={expected_count}", file=sys.stderr)
    print(f"actual_drum_outputs={actual_count}", file=sys.stderr)
    if mismatch:
        print("output_count_mismatch=yes", file=sys.stderr)


def _model_download_checks_path(model_dir: Path) -> Path:
    return model_dir / "download_checks.json"


def _resolve_model_yaml_path(model_dir: Path, model_name: str) -> tuple[Path | None, str]:
    known_names = {
        str(model_name or "").strip(),
        Path(str(model_name or "")).name,
        Path(str(model_name or "")).stem,
    }
    if DRUMSEP_MODEL_ALIAS in known_names or DRUMSEP_MODEL_FILENAME in known_names or Path(DRUMSEP_MODEL_ALIAS).stem in known_names:
        canonical_yaml = model_dir / DRUMSEP_MODEL_YAML
        if canonical_yaml.exists():
            return canonical_yaml, "known_drumsep_yaml"
    checks_path = _model_download_checks_path(model_dir)
    try:
        checks = json.loads(checks_path.read_text(encoding="utf-8"))
    except Exception:
        checks = {}
    mdx23c = checks.get("mdx23c_download_list") if isinstance(checks, dict) else {}
    if isinstance(mdx23c, dict):
        for _entry_name, entry in mdx23c.items():
            if not isinstance(entry, dict):
                continue
            # The same rule as the worker's consumption point: an entry that cannot express a non-blank
            # name -> non-blank string pair is a condition, not content, so it is named rather than
            # stringified into a path. Stated at each consumption point because neither imports the other.
            if not all(
                isinstance(key, str) and bool(key.strip()) and isinstance(value, str) and bool(value.strip())
                for key, value in entry.items()
            ):
                return None, "catalog_entry_unusable"
            yaml_name = entry.get(model_name)
            if yaml_name:
                return model_dir / yaml_name.strip(), "download_checks"
    yaml_candidates = sorted(model_dir.glob("*.yaml"))
    if len(yaml_candidates) == 1:
        return yaml_candidates[0], "single_yaml_fallback"
    named = model_dir / (Path(model_name).stem + ".yaml")
    if named.exists():
        return named, "named_fallback"
    return None, "missing"


def _load_model_metadata(model_dir: Path, model_name: str) -> dict[str, Any]:
    yaml_path, yaml_resolution = _resolve_model_yaml_path(model_dir, model_name)
    payload: dict[str, Any] = {
        "yaml_path": str(yaml_path) if yaml_path else "",
        "yaml_resolution": yaml_resolution,
        "yaml_top_level_keys": [],
        "training_instruments": [],
        "target_instrument": "",
        "expected_stems": list(EXPECTED_STEMS),
    }
    if not yaml_path or not yaml_path.exists():
        return payload
    try:
        data = yaml.load(yaml_path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)
    except Exception as exc:
        payload["yaml_error"] = f"{type(exc).__name__}: {exc}"
        return payload
    if not isinstance(data, dict):
        payload["yaml_error"] = f"unexpected_yaml_type:{type(data).__name__}"
        return payload
    payload["yaml_top_level_keys"] = sorted(str(key) for key in data.keys())
    training = data.get("training") if isinstance(data.get("training"), dict) else {}
    instruments = training.get("instruments") if isinstance(training.get("instruments"), list) else []
    payload["training_instruments"] = [str(item) for item in instruments if str(item).strip()]
    payload["target_instrument"] = str(training.get("target_instrument") or "")
    return payload


def _runtime_two_stem_limit_reason(found_stems: list[str], model_meta: dict[str, Any]) -> str:
    training_instruments = model_meta.get("training_instruments") if isinstance(model_meta, dict) else []
    if not isinstance(training_instruments, list):
        training_instruments = []
    if len(training_instruments) < 3:
        return ""
    normalized = {normalize_stem_name(name) for name in training_instruments}
    normalized.discard(None)
    found_set = {str(name) for name in found_stems}
    if found_set == {"kick", "snare"} and {"kick", "snare"}.issubset(normalized):
        return "audio_separator_mdxc_runtime_primary_secondary_only"
    return ""


def _ordered_found_stems(stems: dict[str, Any]) -> list[str]:
    return [name for name in EXPECTED_STEMS if name in stems]


def _distribution_version(name: str) -> str:
    try:
        return metadata.version(name)
    except Exception:
        return ""


def _direct_demix_model_device(separator: Any) -> str:
    try:
        model_run = separator.model_instance.model_run
        parameter = next(model_run.parameters())
        return str(parameter.device)
    except Exception:
        return "unknown"


def _apply_drumsep_amplification_policy(separator: Any) -> None:
    """Force-disable low-peak stem amplification, version-independently.

    audio-separator's own constructor default for amplification_threshold
    has drifted across versions (0.6 in 0.23.0, 0.0 in 0.34.1), and 0.23.0's
    constructor rejects an explicit 0.0 outright (it requires > 0). Applying
    the value as a plain attribute write here -- after Separator() returns
    but before load_model() -- skips __init__'s validation entirely while
    still reaching the architecture model: load_model() reads the current
    value of this attribute (not one captured at construction time) into
    the common_config it hands to the concrete separator class. Proven
    directly against both 0.23.0 and 0.34.1 source/runtime; do not gate this
    on version or platform.
    """
    separator.amplification_threshold = 0.0


def _apply_separator_requested_device(separator: Any, requested_device: str) -> None:
    requested = str(requested_device or "").strip().lower()
    if requested == "cpu":
        cpu_device = getattr(separator, "torch_device_cpu", None)
        setattr(separator, "torch_device", cpu_device or "cpu")
        setattr(separator, "onnx_execution_provider", ["CPUExecutionProvider"])
        return
    if requested == "directml":
        dml_device = getattr(separator, "torch_device_dml", None)
        setattr(separator, "torch_device", dml_device or getattr(separator, "torch_device", "privateuseone:0"))
        setattr(separator, "onnx_execution_provider", ["DmlExecutionProvider"])
        return
    if requested == "mps":
        mps_device = getattr(separator, "torch_device_mps", None)
        setattr(separator, "torch_device", mps_device or "mps")
        return


def _observability_requested_device(args: argparse.Namespace) -> str:
    requested = str(getattr(args, "requested_device", "") or "").strip()
    if requested:
        return requested
    return str(getattr(args, "device", "") or "").strip()


def _observability_backend_runtime(args: argparse.Namespace) -> str:
    backend = str(getattr(args, "backend_runtime", "") or "").strip()
    if backend:
        return backend
    return str(getattr(args, "device", "") or "").strip()


def _validate_direct_demix_sources(sources: Any) -> dict[str, Any]:
    if not isinstance(sources, dict):
        raise DirectDemixValidationError(
            "direct_demix_not_dict",
            f"MDXCSeparator.demix() returned {type(sources).__name__}, expected dict",
        )

    normalized_sources: dict[str, Any] = {}
    raw_keys: list[str] = []
    unknown_keys: list[str] = []
    for raw_key, value in sources.items():
        raw_name = str(raw_key)
        raw_keys.append(raw_name)
        normalized = normalize_stem_name(raw_name)
        if normalized not in EXPECTED_STEMS:
            unknown_keys.append(raw_name)
            continue
        if normalized in normalized_sources:
            raise DirectDemixValidationError(
                "duplicate_normalized_stem",
                f"Multiple direct-demix keys normalize to {normalized}",
            )
        normalized_sources[normalized] = value

    if unknown_keys:
        raise DirectDemixValidationError(
            "unknown_direct_demix_keys",
            "Unknown direct-demix keys: " + ",".join(sorted(unknown_keys)),
        )

    expected_raw = set(DIRECT_DEMIX_KEYS)
    found_raw = set(raw_keys)
    missing_raw = sorted(expected_raw - found_raw)
    extra_raw = sorted(found_raw - expected_raw)
    if missing_raw:
        raise DirectDemixValidationError(
            "missing_direct_demix_keys",
            "Missing direct-demix keys: " + ",".join(missing_raw),
        )
    if extra_raw:
        raise DirectDemixValidationError(
            "unknown_direct_demix_keys",
            "Unknown direct-demix keys: " + ",".join(extra_raw),
        )
    if set(normalized_sources) != set(EXPECTED_STEMS):
        raise DirectDemixValidationError(
            "partial_direct_demix_kit",
            "Direct-demix result did not normalize to the complete six-part kit",
        )
    return normalized_sources


def _direct_demix_frames_channels(array: Any) -> Any:
    import numpy as np

    data = np.asarray(array)
    if data.ndim == 1:
        data = data.reshape((-1, 1))
    elif data.ndim == 2:
        if data.shape[0] in {1, 2} and data.shape[1] > data.shape[0]:
            data = data.T
        elif data.shape[1] not in {1, 2}:
            raise DirectDemixValidationError(
                "invalid_output_channel_count",
                f"Unsupported direct-demix array shape {tuple(data.shape)}",
            )
    else:
        raise DirectDemixValidationError(
            "invalid_output_shape",
            f"Unsupported direct-demix array shape {tuple(data.shape)}",
        )
    if data.shape[0] <= 0:
        raise DirectDemixValidationError("empty_output", "Direct-demix output has no frames")
    if data.shape[1] not in {1, 2}:
        raise DirectDemixValidationError(
            "invalid_output_channel_count",
            f"Direct-demix output has {data.shape[1]} channels",
        )
    if not np.isfinite(data).all():
        raise DirectDemixValidationError("invalid_output_samples", "Direct-demix output contains non-finite samples")
    return data


def _validate_written_audio(path: Path, expected_sample_rate: int, expected_frames: int, expected_channels: int) -> None:
    import soundfile as sf

    try:
        info = sf.info(str(path))
    except Exception as exc:
        raise DirectDemixValidationError(
            "unreadable_output",
            f"Could not read output {path}: {type(exc).__name__}: {exc}",
        ) from exc
    if int(info.samplerate or 0) != expected_sample_rate or expected_sample_rate <= 0:
        raise DirectDemixValidationError(
            "invalid_output_sample_rate",
            f"Output {path} sample rate is {info.samplerate}, expected {expected_sample_rate}",
        )
    if int(info.frames or 0) != expected_frames or expected_frames <= 0:
        raise DirectDemixValidationError(
            "invalid_output_frame_count",
            f"Output {path} frames are {info.frames}, expected {expected_frames}",
        )
    if int(info.channels or 0) != expected_channels or expected_channels not in {1, 2}:
        raise DirectDemixValidationError(
            "invalid_output_channel_count",
            f"Output {path} channels are {info.channels}, expected {expected_channels}",
        )
    if not path.exists() or path.stat().st_size <= 44:
        raise DirectDemixValidationError("empty_output", f"Output {path} is empty")


def _validate_direct_demix_device(separator: Any, expected_device: str) -> str:
    requested = str(expected_device or "").strip().lower()
    effective_device = str(getattr(separator, "torch_device", "")).lower()
    model_device = _direct_demix_model_device(separator)
    model_device_lower = model_device.lower()
    if requested == "mps":
        if effective_device != "mps":
            raise DirectDemixValidationError(
                "effective_device_not_mps",
                f"Separator device is {getattr(separator, 'torch_device', 'unknown')}",
            )
        if not model_device_lower.startswith("mps"):
            raise DirectDemixValidationError(
                "model_device_not_mps",
                f"Model device is {model_device}",
            )
        return model_device
    if requested == "cpu":
        if effective_device != "cpu":
            raise DirectDemixValidationError(
                "effective_device_not_cpu",
                f"Separator device is {getattr(separator, 'torch_device', 'unknown')}",
            )
        if not model_device_lower.startswith("cpu"):
            raise DirectDemixValidationError(
                "model_device_not_cpu",
                f"Model device is {model_device}",
            )
        return model_device
    raise DirectDemixValidationError("unsupported_direct_demix_device", f"Unsupported direct-demix device {expected_device}")


def _run_drumsep_all_targets_direct_demix(
    separator: Any,
    input_path: Path,
    output_dir: Path,
    model_metadata: dict[str, Any],
    device: str,
) -> dict[str, str]:
    del model_metadata
    import soundfile as sf

    fallback_value = os.environ.get("PYTORCH_ENABLE_MPS_FALLBACK")
    requested_device = str(device or "").strip().lower()
    if requested_device == "mps" and fallback_value is not None:
        raise DirectDemixValidationError(
            "pytorch_mps_fallback_env_set",
            "PYTORCH_ENABLE_MPS_FALLBACK must be unset for direct-demix",
        )
    _validate_direct_demix_device(separator, requested_device)

    model = separator.model_instance
    mix = model.prepare_mix(str(input_path))
    # Stage H2a: reversible common input scaling; restored on every stem.
    mix, input_scale = _reversible_input_scale(
        mix, separator.normalization_threshold, separator.amplification_threshold)
    print(f"drumsep_input_scale={input_scale:.9g}", file=sys.stderr)
    normalized_sources = _validate_direct_demix_sources(model.demix(mix=mix))
    sample_rate = int(getattr(separator, "sample_rate", 0) or 0)
    if sample_rate <= 0:
        raise DirectDemixValidationError("invalid_output_sample_rate", f"Invalid sample rate {sample_rate}")

    stems: dict[str, str] = {}
    for stem_name in EXPECTED_STEMS:
        data = _restore_input_scale(_direct_demix_frames_channels(normalized_sources[stem_name]), input_scale)
        target = output_dir / REAPER_FILENAMES[stem_name]
        try:
            sf.write(str(target), data, sample_rate, format="WAV", subtype="FLOAT")
        except Exception as exc:
            raise DirectDemixValidationError(
                "output_write_failed",
                f"Could not write {target}: {type(exc).__name__}: {exc}",
            ) from exc
        _validate_written_audio(target, sample_rate, int(data.shape[0]), int(data.shape[1]))
        stems[stem_name] = str(target)
    if set(stems) != set(EXPECTED_STEMS):
        raise DirectDemixValidationError("partial_direct_demix_kit", "Not all six canonical outputs were written")
    return stems


def _run_drumsep_mps_all_targets_direct_demix(
    separator: Any,
    input_path: Path,
    output_dir: Path,
    model_metadata: dict[str, Any],
) -> dict[str, str]:
    return _run_drumsep_all_targets_direct_demix(separator, input_path, output_dir, model_metadata, "mps")


def run(args: argparse.Namespace) -> int:
    input_path = Path(args.input).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    model_dir = Path(args.model_dir).expanduser().resolve()
    result_json = Path(args.result_json).expanduser().resolve()
    requested_model_name = str(args.model)
    try:
        model_resolution = _resolve_managed_drumsep_checkpoint(model_dir, requested_model_name)
    except DirectDemixValidationError as exc:
        write_result(result_json, _error_payload(exc.reason, "stage2_runtime", str(exc)))
        return 1
    model_name = model_resolution.model_name

    output_dir.mkdir(parents=True, exist_ok=True)
    before = {p.resolve() for p in output_dir.glob("*.wav")}

    try:
        print(f"timing_utc={time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())} drumsep_helper_imports_start", file=sys.stderr)
        from audio_separator.separator import Separator
        print(f"timing_utc={time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())} drumsep_helper_imports_done", file=sys.stderr)
    except Exception as exc:
        write_result(result_json, _error_payload("drumsep_helper_failed", "stage2_runtime", f"{type(exc).__name__}: {exc}"))
        return 1

    directml_index = _requested_directml_adapter_index(args.device, getattr(args, "requested_device", ""))
    if directml_index is None:
        gpu_probe_ok, gpu_probe_reason, gpu_probe = _probe_gpu_device(args.device)
    else:
        print(f"drumsep_helper_directml_adapter_index={directml_index}", file=sys.stderr)
        gpu_probe_ok, gpu_probe_reason, gpu_probe = _probe_directml_adapter(directml_index)
    print(f"drumsep_helper_gpu_probe_status={'ok' if gpu_probe_ok else 'failed'}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_reason={gpu_probe_reason}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_torch_hip={gpu_probe.get('torch_hip', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_torch_cuda={gpu_probe.get('torch_cuda', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_tensor_device={gpu_probe.get('tensor_device', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_conv_device={gpu_probe.get('conv_device', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_device_name={gpu_probe.get('device_name', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_total_memory_bytes={gpu_probe.get('total_memory_bytes', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_total_memory_gib={gpu_probe.get('total_memory_gib', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_low_vram={gpu_probe.get('low_vram', '')}", file=sys.stderr)
    print(f"drumsep_helper_gpu_probe_onnx_provider={gpu_probe.get('onnx_provider', '')}", file=sys.stderr)
    if not gpu_probe_ok:
        probe_error_reason = "drumsep_helper_gpu_probe_failed"
        probe_error_message = gpu_probe_reason
        if directml_index is not None:
            probe_error_reason = "drumsep_directml_adapter_unavailable"
        if "no kernel image is available for execution on the device" in gpu_probe_reason.lower():
            probe_error_reason = "cuda_architecture_unsupported"
            probe_error_message = CUDA_ARCHITECTURE_UNSUPPORTED_GUIDANCE
        write_result(
            result_json,
            _error_payload(
                probe_error_reason,
                "stage2_runtime",
                probe_error_message,
                requested_helper_device=args.device,
                gpu_probe=gpu_probe,
            ),
        )
        return 1

    try:
        print(f"timing_utc={time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())} drumsep_helper_model_load_start", file=sys.stderr)
        print(f"drumsep_helper_start input={input_path}", file=sys.stderr)
        print(f"drumsep_helper_model_dir={model_dir}", file=sys.stderr)
        print(f"drumsep_helper_model={model_name}", file=sys.stderr)
        print(f"drumsep_helper_output_dir={output_dir}", file=sys.stderr)
        separator_kwargs = {
            "model_file_dir": str(model_dir),
            "output_dir": str(output_dir),
            "output_format": "WAV",
            # Preserve full-scale model input: audio-separator's own default
            # (0.9) pre-attenuates any input mix already at/near full scale
            # before MDXC inference ever sees it. 1.0 keeps such sources
            # unscaled while still retaining the library's >1.0 downscale
            # safety behavior. Investigated and proven safe (no clipping,
            # max observed stem peak ~0.98) in the DrumSep normalization
            # experiment.
            "normalization_threshold": 1.0,
        }
        init_params = inspect.signature(Separator.__init__).parameters
        accepts_var_kwargs = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in init_params.values())
        if args.device == "directml" and ("use_directml" in init_params or accepts_var_kwargs):
            separator_kwargs["use_directml"] = True
        if args.device != "directml" and ("mdx_params" in init_params or accepts_var_kwargs):
            separator_kwargs["mdx_params"] = {"device": str(args.device or "cpu")}
        if args.device != "directml" and ("demucs_params" in init_params or accepts_var_kwargs):
            separator_kwargs["demucs_params"] = {"device": str(args.device or "cpu")}
        if args.device != "directml" and ("mdxc_params" in init_params or accepts_var_kwargs):
            separator_kwargs["mdxc_params"] = {"device": str(args.device or "cpu")}
        if args.route in {"mps-direct-demix", "direct-demix"}:
            separator_kwargs.update(
                {
                    "output_single_stem": None,
                    "use_soundfile": True,
                    "use_autocast": False,
                }
            )
        sep = Separator(**separator_kwargs)
        _apply_drumsep_amplification_policy(sep)
        print(f"amplification_threshold={sep.amplification_threshold}", file=sys.stderr)
        print("amplification_policy=stemwerk_explicit_preload", file=sys.stderr)
        # Installed for every constructed Separator, whatever the resolution reports: the
        # boundary has to be in place before load_model() can reach the library sink, so a
        # name outside the managed pair is refused instead of delegated.
        _configure_managed_drumsep_checkpoint(sep, model_resolution)
        managed_macos_wrapper = (
            args.route == "wrapper"
            and model_resolution.action != "none"
            and sys.platform == "darwin"
            and args.device in {"cpu", "mps"}
        )
        # A GPU-capable runtime may be selected for CPU. Bind CPU before
        # model loading even if Separator auto-detected an accelerator.
        explicit_cpu_wrapper = (
            args.route == "wrapper"
            and args.device == "cpu"
            and (sys.platform == "win32" or (
                sys.platform.startswith("linux") and _observability_requested_device(args).lower() == "cpu"
            ))
        )
        if args.route in {"mps-direct-demix", "direct-demix"} or managed_macos_wrapper or explicit_cpu_wrapper:
            _apply_separator_requested_device(sep, str(args.device or "cpu"))
        if directml_index is not None:
            _bind_separator_directml_adapter(sep, directml_index)
        sep.load_model(model_name)
        print(f"timing_utc={time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())} drumsep_helper_model_load_end", file=sys.stderr)
    except Exception as exc:
        write_result(
            result_json,
            _error_payload(
                # A blocked acquisition must report why it was blocked; the generic load-failure
                # reason is only the fallback for an unexpected exception.
                getattr(exc, "reason", "") or "drumsep_model_load_failed",
                "stage2_model_load",
                f"{type(exc).__name__}: {exc}",
                traceback=traceback.format_exc(),
            ),
        )
        return 1

    if directml_index is not None:
        expected_device = f"privateuseone:{directml_index}"
        bound_device = str(getattr(sep, "torch_device", "unknown"))
        loaded_model_device = _direct_demix_model_device(sep)
        if bound_device != expected_device or loaded_model_device not in {expected_device, "unknown"}:
            write_result(
                result_json,
                _error_payload(
                    "drumsep_directml_adapter_mismatch",
                    "stage2_model_load",
                    f"requested {expected_device}, separator={bound_device}, model={loaded_model_device}",
                    requested_device=_observability_requested_device(args),
                    effective_device=bound_device,
                    model_device=loaded_model_device,
                ),
            )
            return 1

    model_meta = _load_model_metadata(model_dir, model_name)
    requested_device = _observability_requested_device(args)
    backend_runtime = _observability_backend_runtime(args)
    try:
        print(f"timing_utc={time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())} drumsep_helper_separate_start", file=sys.stderr)
        if args.route in {"mps-direct-demix", "direct-demix"}:
            if args.device not in {"cpu", "mps"}:
                raise DirectDemixValidationError(
                    "requested_device_not_supported_for_direct_demix",
                    f"Direct-demix requires device cpu or mps, got {args.device}",
                )
            stems = _run_drumsep_all_targets_direct_demix(
                sep,
                input_path,
                output_dir,
                model_meta,
                args.device,
            )
            raw_outputs = list(stems.values())
        else:
            raw_outputs = _run_uvr_equivalent_mdxc_separation(sep, input_path, output_dir)
            print(f"drumsep_uvr_equivalent_reconstruction_applied={'yes' if raw_outputs is not None else 'no'}", file=sys.stderr)
            if raw_outputs is None:
                raw_outputs = sep.separate(str(input_path))
            stems, raw_outputs = normalize_outputs(output_dir, raw_outputs, before)
        print(f"timing_utc={time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())} drumsep_helper_separate_end", file=sys.stderr)
    except Exception as exc:
        validation_reason = getattr(exc, "reason", "")
        classified_reason, classified_hint = _classify_runtime_exception(exc, args.device, gpu_probe)
        error_reason = classified_reason or (
            "drumsep_direct_demix_failed" if args.route in {"mps-direct-demix", "direct-demix"} else "drumsep_separate_failed"
        )
        if classified_reason:
            print(f"error_reason={classified_reason}", file=sys.stderr)
        if classified_hint:
            print(f"guidance={classified_hint}", file=sys.stderr)
        if validation_reason:
            print(f"output_validation_reason={validation_reason}", file=sys.stderr)
        write_result(
            result_json,
            _error_payload(
                error_reason,
                "stage2_output_validation" if validation_reason else "stage2_separate",
                f"{type(exc).__name__}: {exc}",
                traceback=traceback.format_exc(),
                output_validation_reason=validation_reason,
                expected_stems=list(EXPECTED_STEMS),
                found_stems=[],
                direct_demix_enabled=1 if args.route in {"mps-direct-demix", "direct-demix"} else 0,
                direct_demix_device=str(args.device or "").strip().lower() if args.route in {"mps-direct-demix", "direct-demix"} else "",
                drumsep_direct_demix_route="direct_demix" if args.route in {"mps-direct-demix", "direct-demix"} else "",
                drumsep_mps_all_targets_route="direct_demix" if args.route in {"mps-direct-demix", "direct-demix"} else "",
                backend_runtime=backend_runtime,
                audio_separator_version=_distribution_version("audio-separator"),
                requested_device=requested_device,
                effective_device=str(getattr(sep, "torch_device", "unknown")),
                model_device=_direct_demix_model_device(sep),
                error_hint=classified_hint,
                guidance=classified_hint,
                gpu_low_vram=gpu_probe.get("low_vram", ""),
                gpu_total_memory_gib=gpu_probe.get("total_memory_gib", ""),
                gpu_device_name=gpu_probe.get("device_name", ""),
            ),
        )
        return 1

    raw_paths = [str(path) for path in raw_outputs]
    expected_count = len(EXPECTED_STEMS)
    actual_count = len(stems)
    missing = [name for name in EXPECTED_STEMS if name not in stems]
    found_stems = _ordered_found_stems(stems)
    validation_reason = _runtime_two_stem_limit_reason(found_stems, model_meta)
    print(f"model_id={model_name}", file=sys.stderr)
    print(f"output_dir={output_dir}", file=sys.stderr)
    print(f"found_stems={','.join(found_stems)}", file=sys.stderr)
    print(f"found_files={'|'.join(raw_paths)}", file=sys.stderr)
    print(f"yaml_path={model_meta.get('yaml_path') or 'missing'}", file=sys.stderr)
    print(f"yaml_resolution={model_meta.get('yaml_resolution') or 'unknown'}", file=sys.stderr)
    print(f"yaml_top_level_keys={','.join(model_meta.get('yaml_top_level_keys') or [])}", file=sys.stderr)
    print(f"yaml_training_instruments={','.join(model_meta.get('training_instruments') or [])}", file=sys.stderr)
    print(f"yaml_target_instrument={model_meta.get('target_instrument') or 'none'}", file=sys.stderr)
    print(f"expected_stems={','.join(EXPECTED_STEMS)}", file=sys.stderr)
    print("output_validation_reason=ok", file=sys.stderr)
    print(f"backend_runtime={backend_runtime}", file=sys.stderr)
    print(f"audio_separator_version={_distribution_version('audio-separator')}", file=sys.stderr)
    print(f"requested_device={requested_device}", file=sys.stderr)
    print(f"effective_device={getattr(sep, 'torch_device', 'unknown')}", file=sys.stderr)
    print(f"model_device={_direct_demix_model_device(sep)}", file=sys.stderr)
    print(f"separator_onnx_provider={'|'.join(getattr(sep, 'onnx_execution_provider', []) or [])}", file=sys.stderr)
    if args.route in {"mps-direct-demix", "direct-demix"}:
        direct_device = str(args.device or "").strip().lower()
        model_device = _direct_demix_model_device(sep)
        print("direct_demix_enabled=1", file=sys.stderr)
        print(f"direct_demix_device={direct_device}", file=sys.stderr)
        print("drumsep_direct_demix_route=direct_demix", file=sys.stderr)
        print("drumsep_mps_all_targets_route=direct_demix", file=sys.stderr)
        print(f"mps_fallback_enabled={0 if direct_device == 'mps' else ''}", file=sys.stderr)
        print(f"pytorch_mps_fallback_env={'unset' if direct_device == 'mps' else ''}", file=sys.stderr)
        print("output_validation_reason=ok", file=sys.stderr)
        print(f"backend_runtime={backend_runtime}", file=sys.stderr)
        print(f"audio_separator_version={_distribution_version('audio-separator')}", file=sys.stderr)
        print(f"requested_device={requested_device}", file=sys.stderr)
        print(f"effective_device={direct_device}", file=sys.stderr)
        print(f"model_device={model_device}", file=sys.stderr)
        print(f"direct_demix_keys={','.join(DIRECT_DEMIX_KEYS)}", file=sys.stderr)
    if validation_reason:
        print(f"output_validation_reason={validation_reason}", file=sys.stderr)
    if missing or len(stems) != len(EXPECTED_STEMS):
        _emit_output_count_markers(expected_count, actual_count, True)
        write_result(
            result_json,
            _error_payload(
                "drumsep_output_count_mismatch",
                "stage2_output_validation",
                f"expected {expected_count} stems, got {actual_count}",
                stems=stems,
                missing=missing,
                raw_outputs=raw_paths,
                expected_drum_outputs=expected_count,
                actual_drum_outputs=actual_count,
                expected_stems=list(EXPECTED_STEMS),
                found_stems=found_stems,
                found_files=raw_paths,
                output_dir=str(output_dir),
                model_id=model_name,
                yaml_path=model_meta.get("yaml_path") or "",
                yaml_resolution=model_meta.get("yaml_resolution") or "",
                yaml_top_level_keys=model_meta.get("yaml_top_level_keys") or [],
                yaml_training_instruments=model_meta.get("training_instruments") or [],
                yaml_target_instrument=model_meta.get("target_instrument") or "",
                output_validation_reason=validation_reason,
                output_count_mismatch=True,
            ),
        )
        return 1

    _emit_output_count_markers(expected_count, actual_count, False)
    write_result(
        result_json,
        {
            "ok": True,
            "stems": stems,
            "raw_outputs": raw_paths,
            "expected_drum_outputs": expected_count,
            "actual_drum_outputs": actual_count,
            "output_count_mismatch": False,
            "direct_demix_enabled": 1 if args.route in {"mps-direct-demix", "direct-demix"} else 0,
            "direct_demix_device": str(args.device or "").strip().lower() if args.route in {"mps-direct-demix", "direct-demix"} else "",
            "drumsep_direct_demix_route": "direct_demix" if args.route in {"mps-direct-demix", "direct-demix"} else "",
            "drumsep_mps_all_targets_route": "direct_demix" if args.route in {"mps-direct-demix", "direct-demix"} else "",
            "mps_fallback_enabled": 0 if args.route in {"mps-direct-demix", "direct-demix"} and str(args.device or "").strip().lower() == "mps" else "",
            "pytorch_mps_fallback_env": "unset" if args.route in {"mps-direct-demix", "direct-demix"} and str(args.device or "").strip().lower() == "mps" else "",
            "output_validation_reason": "ok",
            "expected_stems": list(EXPECTED_STEMS),
            "found_stems": found_stems,
            "backend_runtime": backend_runtime,
            "audio_separator_version": _distribution_version("audio-separator"),
            "requested_device": requested_device,
            "effective_device": str(getattr(sep, "torch_device", "unknown")),
            "model_device": _direct_demix_model_device(sep),
            "separator_onnx_provider": list(getattr(sep, "onnx_execution_provider", []) or []),
            "direct_demix_keys": list(DIRECT_DEMIX_KEYS) if args.route in {"mps-direct-demix", "direct-demix"} else [],
        },
    )
    print("drumsep_helper_ok=true", file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run DrumSep MDX23C in the isolated STEMwerk DrumSep runtime.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--result-json", required=True)
    parser.add_argument("--log-file", default="")
    parser.add_argument("--route", choices=["wrapper", "mps-direct-demix", "direct-demix"], default="wrapper")
    parser.add_argument("--device", choices=["cpu", "cuda", "rocm", "mps", "directml"], default="cpu")
    parser.add_argument("--requested-device", default="")
    parser.add_argument("--backend-runtime", default="")
    args = parser.parse_args()

    if args.log_file:
        log_path = Path(args.log_file).expanduser().resolve()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8", errors="replace") as log_fh:
            with contextlib.redirect_stderr(log_fh):
                return run(args)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
