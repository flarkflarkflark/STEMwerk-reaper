"""
Audio Separator Script for STEMwerk
Thin wrapper around stemwerk-core for REAPER.

Progress output (stdout):
    PROGRESS:<percent>:<stage>
    Example: PROGRESS:45:Processing chunk 3/8
"""

import argparse
import contextlib
from contextlib import contextmanager
import gc
import importlib
import importlib.util
import json
import hashlib
import math
import os
import platform
import re
import shlex
import shutil
import ssl
import subprocess
import threading
import sys
import tempfile
import time
import urllib.error
import urllib.request
import yaml
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

StemSeparator = None
get_available_devices = None
select_device = None
core_devices = None
stemwerk_core_file = None
_core_loaded = False

MPS_UNSUPPORTED_MARKER = "STEMWERK_MPS_UNSUPPORTED_OP output_channels_gt_65536"
MPS_FALLBACK_ENV = "PYTORCH_ENABLE_MPS_FALLBACK"
MPS_DEMUCS_SEGMENT_SIZE = 2
MPS_SEGMENT_POLICY = "universal_safe_segment_2"
DRUMSEP_RUNTIME_LIMIT_REASON = "audio_separator_mdxc_runtime_primary_secondary_only"
DRUMSEP_UVR_EQUIVALENT_WRAPPER_REASON = "uvr_equivalent_wrapper_required"
DIRECT_DKS_MODEL_ALIAS = "MDX23C-DrumSep-aufr33-jarredou.ckpt"
DIRECT_DKS_MODEL_FILENAME = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"
DIRECT_DKS_MODEL_YAML = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml"
DIRECT_DKS_MODEL_ENTRY_NAME = "MDX23C Model: DrumSep 6stem | (by aufr33 & jarredou)"
DIRECT_DKS_MODEL_DEAD_CKPT_URL = (
    "https://github.com/jarredou/models/releases/download/"
    "aufr33-jarredou_MDX23C_DrumSep_model_v0.1/"
    "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"
)
# Pinned to immutable upstream commits rather than "main" -- both verified
# (2026-09-15) to still serve the exact validated bytes below; a future
# upstream change to either "main" branch can no longer silently change what
# gets installed. See DIRECT_DKS_MODEL_EXPECTED_SHA256 for the fail-closed
# content check applied after every download.
DIRECT_DKS_MODEL_MIRROR_CKPT_URL = (
    "https://huggingface.co/Sucial/MSST-WebUI/resolve/"
    "90b617b15bd0dc0b784f3d361faca1b51173fe44/"
    "All_Models/multi_stem_models/"
    "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"
)
DIRECT_DKS_MODEL_YAML_URL = (
    "https://raw.githubusercontent.com/TRvlvr/application_data/"
    "adea29c9fdbd2fa115a208965d00a6f03cdfde96/"
    "mdx_model_data/mdx_c_configs/"
    "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml"
)
# audio-separator's own list_supported_model_files() fetches its canonical
# catalog from exactly this URL when it isn't already on disk (same URL in
# both the 0.23.0 and 0.34.1 pins STEMwerk uses). Reused verbatim here as the
# last-resort authority instead of ever fabricating empty catalog sections.
AUDIO_SEPARATOR_CANONICAL_DOWNLOAD_CHECKS_URL = (
    "https://raw.githubusercontent.com/TRvlvr/application_data/main/filelists/download_checks.json"
)
# The sections audio-separator's list_supported_model_files() indexes
# directly (model_downloads_list["..."]) without a .get() guard. A
# download_checks.json missing any of these makes audio-separator raise
# KeyError, or -- if the section is merely present but empty -- makes every
# model in it permanently unresolvable, since audio-separator never
# re-fetches its real catalog once a file already exists at this path.
AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS = (
    "demucs_download_list",
    "vr_download_list",
    "mdx_download_list",
    "mdx_download_vip_list",
    "mdx23c_download_list",
    "mdx23c_download_vip_list",
    "roformer_download_list",
)
DIRECT_DKS_MODEL_CKPT_SHA256 = "d2a4aa53eb584d21eead358a4e66d1882ad182911be018f052b5da73be9096d0"
DIRECT_DKS_MODEL_YAML_SHA256 = "440a13f67461b2cdad2bb1cb86c08ff27a8ec53093c4a24d4d7fc2c19cb9f5f5"
DIRECT_DKS_MODEL_EXPECTED_SHA256 = {
    DIRECT_DKS_MODEL_FILENAME: DIRECT_DKS_MODEL_CKPT_SHA256,
    DIRECT_DKS_MODEL_YAML: DIRECT_DKS_MODEL_YAML_SHA256,
}
# The filenames this caller declares itself. They are the managed pair, and their pins are the table
# above -- the table is also the test-only injection point. A filename outside this set is not this
# caller's to pin: its ownership is resolved through the merged registry, the same composition every
# other consumer reads, so a declared member the table does not re-declare is still judged instead of
# passing unexamined. The two pins are asserted equal to the registry's for these names, so the table
# is a copy of one pin value, not a second source of it.
DIRECT_DKS_DECLARED_FILENAMES = frozenset({DIRECT_DKS_MODEL_FILENAME, DIRECT_DKS_MODEL_YAML})
DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON = "asset_integrity_mismatch"
DRUMSEP_RUNTIME_DIRNAME = ".venv-drumsep"
DRUMSEP_RUNTIME_ROCM_DIRNAME = ".venv-drumsep-rocm"
DRUMSEP_RUNTIME_CUDA_DIRNAME = ".venv-drumsep-cuda"
DRUMSEP_RUNTIME_DIRECTML_DIRNAME = ".venv-drumsep-directml"
DRUMSEP_RUNTIME_GUIDANCE = "Run Setup/Repair Kit Split runtime."
DRUMSEP_HELPER_RELATIVE = Path("_internal") / "stemwerk_drumsep_process.py"
DRUMSEP_LAUNCHER_RELATIVE = Path("_internal") / "stemwerk_drumsep_launcher.py"
DKS_EXTRACT_STAGE2_CONCURRENCY_CAP = 2  # ROCm/CUDA DrumSep stage 2: 4 concurrent jobs on one GPU stalls (see 2.3.1.3 Linux AMD release-gate finding); cap=2 is proven stable
DKS_EXTRACT_STAGE2_BENCHMARK_CAPS = {1, 2, 4}
BENCHMARK_CPU_CAPS = {1, 2, 4}
BENCHMARK_MPS_CAP_MIN = 1
BENCHMARK_MPS_CAP_MAX = 8
BENCHMARK_DRUMSEP_HELPER_DEVICE_ENV = "STEMWERK_BENCH_DRUMSEP_HELPER_DEVICE"
BENCHMARK_DRUMSEP_HELPER_DEVICES = {"cpu", "cuda", "rocm", "directml"}
DIRECT_DKS_EXPECTED_STEMS = ("kick", "snare", "toms", "hihat", "ride", "crash")
LOW_VRAM_THRESHOLD_BYTES = 6 * 1024 * 1024 * 1024
CUDA_DKS_RUNTIME_GUIDANCE = "CUDA Kit Split failed on this GPU. Try CPU/low-VRAM mode or rebuild/repair runtime."
DRUMSEP_HELPER_POLL_INTERVAL_SECONDS = 2.0
DRUMSEP_HELPER_NO_OUTPUT_STALL_SECONDS = 60 * 60
# Bound for one cold-start import/device probe of a DrumSep runtime interpreter
# (not processing liveness). Healthy slow Windows CPU machines were measured at
# up to ~30 s (issue #127), so the old 30 s bound misreported them as broken.
DRUMSEP_RUNTIME_VERIFY_TIMEOUT_SECONDS = 120
DRUMSEP_RUNTIME_VERIFY_TIMEOUT_DETAIL_PREFIX = "verify_timeout:"


def _disable_onnxruntime_telemetry() -> None:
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


def _prefer_vendored_stemwerk_core() -> None:
    vendor_src = Path(__file__).resolve().parent / "vendor" / "stemwerk-core" / "src"
    if not vendor_src.is_dir():
        return
    vendor_src_str = str(vendor_src)
    if vendor_src_str in sys.path:
        sys.path.remove(vendor_src_str)
    sys.path.insert(0, vendor_src_str)


def _is_unc_path(path_value: Optional[str | Path]) -> bool:
    text = str(path_value or "").strip().replace("/", "\\")
    return text.startswith("\\\\")


def _format_gib(value: object) -> str:
    try:
        amount = int(value or 0)
    except Exception:
        return ""
    if amount <= 0:
        return ""
    return f"{amount / float(1024 ** 3):.1f}"


def _extract_gpu_memory_details(env: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    payload = env if isinstance(env, dict) else {}
    total_bytes = 0
    for key in ("cuda_primary_total_memory_bytes", "cuda_total_memory_bytes"):
        try:
            total_bytes = int(payload.get(key) or 0)
        except Exception:
            total_bytes = 0
        if total_bytes > 0:
            break
    if total_bytes <= 0:
        device_props = payload.get("cuda_device_props") if isinstance(payload.get("cuda_device_props"), list) else []
        if device_props:
            first = device_props[0] if isinstance(device_props[0], dict) else {}
            try:
                total_bytes = int(first.get("total_memory") or 0)
            except Exception:
                total_bytes = 0
    low_vram = total_bytes > 0 and total_bytes <= LOW_VRAM_THRESHOLD_BYTES
    return {
        "cuda_total_memory_bytes": total_bytes if total_bytes > 0 else 0,
        "cuda_total_memory_gib": _format_gib(total_bytes),
        "cuda_low_vram": "yes" if low_vram else ("no" if total_bytes > 0 else ""),
    }


def _emit_source_contamination_diagnostics() -> None:
    issues: List[str] = []
    script_file_raw = str(__file__ or "")
    helper_file_raw = str(_drumsep_helper_path())
    script_file = script_file_raw if _is_unc_path(script_file_raw) else str(Path(script_file_raw).resolve())
    helper_file = helper_file_raw if _is_unc_path(helper_file_raw) else str(Path(helper_file_raw).resolve())
    pythonpath_env = str(os.environ.get("PYTHONPATH") or "").strip()

    print(f"STEMWERK_DIAG audio_separator_process_file={script_file}", file=sys.stderr)
    print(f"STEMWERK_DIAG drumsep_helper_script={helper_file}", file=sys.stderr)
    print(f"STEMWERK_DIAG pythonpath_env={pythonpath_env}", file=sys.stderr)

    if pythonpath_env:
        issues.append("pythonpath_env_present")
    if _is_unc_path(script_file):
        issues.append("audio_separator_process_unc")
    if _is_unc_path(helper_file):
        issues.append("drumsep_helper_unc")
    if stemwerk_core_file and _is_unc_path(stemwerk_core_file):
        issues.append("stemwerk_core_unc")

    if issues:
        print("STEMWERK_DIAG source_contamination_detected=yes", file=sys.stderr)
        print(f"STEMWERK_DIAG source_contamination_issues={'|'.join(issues)}", file=sys.stderr)
        print("STEMWERK_DIAG source_contamination_guidance=Release installs should run the installed script tree; stale separatorScript/PYTHONPATH overrides should be cleared.", file=sys.stderr)
    else:
        print("STEMWERK_DIAG source_contamination_detected=no", file=sys.stderr)

def _ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def _is_darwin_arm64() -> bool:
    return sys.platform == "darwin" and platform.machine().lower() in {"arm64", "aarch64"}


def _is_windows_runtime() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def _is_demucs_model(model_name: Optional[str]) -> bool:
    name = str(model_name or "").lower()
    return name.startswith("htdemucs") or name.startswith("hdemucs")


def _is_direct_dks_mode(workflow_mode: Optional[str]) -> bool:
    return str(workflow_mode or "").strip().lower() == "dks_direct"


def _is_direct_dks_source(workflow_mode: Optional[str], workflow_source: Optional[str]) -> bool:
    mode = str(workflow_mode or "").strip().lower()
    source = str(workflow_source or "").strip().lower()
    return source == "dks_direct" or mode == "dks_direct"


def _is_extract_dks_source(workflow_mode: Optional[str], workflow_source: Optional[str]) -> bool:
    mode = str(workflow_mode or "").strip().lower()
    source = str(workflow_source or "").strip().lower()
    return mode == "drumkit" and source == "dks_extract"


def _should_use_drumsep_mps_direct_demix(
    workflow_mode: Optional[str],
    workflow_source: Optional[str],
    requested_device: str,
    runtime_info: Optional[Dict[str, Any]],
    resolved_model: str,
) -> tuple[bool, str]:
    if not (
        _is_direct_dks_source(workflow_mode, workflow_source)
        or _is_extract_dks_source(workflow_mode, workflow_source)
    ):
        return False, "not_direct_kit_stage2"
    if sys.platform != "darwin":
        return False, "platform_not_darwin"
    machine = platform.machine().lower()
    if machine not in {"arm64", "aarch64"}:
        return False, "machine_not_apple_silicon"
    normalized_request = str(requested_device or "").strip().lower()
    if normalized_request not in {"auto", "cpu", "mps"}:
        return False, "requested_device_not_supported"

    info = runtime_info if isinstance(runtime_info, dict) else {}
    runtime_kind = str(info.get("kind") or "").strip().lower()
    if runtime_kind not in {"cpu", "mps"}:
        return False, "effective_runtime_not_direct_demix_capable"
    versions = info.get("versions") if isinstance(info.get("versions"), dict) else {}
    if str(versions.get("audio-separator") or "").strip() != "0.23.0":
        return False, "audio_separator_version_not_0_23_0"
    if str(resolved_model or "").strip() != DIRECT_DKS_MODEL_ALIAS:
        return False, "unsupported_drumsep_model"
    if runtime_kind == "mps":
        if not bool(info.get("mps_built")):
            return False, "mps_not_built"
        if not bool(info.get("mps_available")):
            return False, "mps_not_available"
        if os.environ.get(MPS_FALLBACK_ENV):
            return False, "pytorch_mps_fallback_env_set"
        if not bool(info.get("mps_experimental")):
            return False, "mps_experimental_policy_inactive"
    # The managed helper now reconstructs all six MDXC targets itself on the
    # wrapper route. Keep the narrowly qualified legacy direct-demix route
    # available in the helper, but do not let this product workflow bypass the
    # UVR-equivalent reconstruction.
    return False, DRUMSEP_UVR_EQUIVALENT_WRAPPER_REASON


def _resolve_normal_workflow_backend(selected_device: Optional[str]) -> str:
    device = str(selected_device or "").strip().lower()
    if device.startswith("cuda:") or device == "cuda":
        return "gpu"
    if device.startswith("directml:") or device == "directml":
        return "gpu"
    if device == "mps":
        return "gpu"
    if device == "rocm":
        return "gpu"
    if device == "cpu":
        return "cpu"
    if device == "auto":
        return "unknown"
    return "unknown"


# Ordered so the primary runtime/backend classification is the first thing a
# reader (and the support-bundle parser) sees for a normal-workflow run.
_NORMAL_RUNTIME_EVIDENCE_KEYS = (
    "runtime_selected",
    "backend_runtime",
    "selected_device",
    "selected_device_name",
    "directml_init_mode",
    "accelerator_status_supersedes_library_log",
    "separator_torch_device",
    "separator_onnx_provider",
)


def _resolve_verified_cpu_device_name() -> str:
    """Return a verified host CPU model string when available, else empty string."""
    try:
        if sys.platform.startswith("linux"):
            cpuinfo = Path("/proc/cpuinfo")
            if cpuinfo.exists():
                for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.lower().startswith("model name") and ":" in line:
                        name = line.split(":", 1)[1].strip()
                        if name:
                            return name
        elif sys.platform == "darwin":
            res = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            name = str(res.stdout or "").strip()
            if name:
                return name
    except Exception:
        pass
    proc = str(platform.processor() or "").strip()
    if proc and proc.lower() not in {"x86_64", "amd64", "i386", "i686", "arm64", "aarch64", "unknown"}:
        return proc
    return ""


def _emit_cpu_device_identity() -> None:
    cpu_name = _resolve_verified_cpu_device_name()
    if cpu_name:
        print(f"cpu_device_name={cpu_name}", file=sys.stderr)


def _emit_normal_runtime_evidence(separator: object) -> None:
    """Emit authoritative final runtime evidence for a normal-workflow run.

    Sourced from the separator's own post-configuration state, so it reflects
    the device STEMwerk actually bound rather than any intermediate
    third-party initialisation message. Emits nothing when the runtime could
    not be proven, so absent evidence is never turned into a false claim.
    """
    evidence = getattr(separator, "runtime_evidence", None)
    if not isinstance(evidence, dict) or not evidence:
        print("normal_workflow_runtime_evidence=not_proven", file=sys.stderr)
        return
    for key in _NORMAL_RUNTIME_EVIDENCE_KEYS:
        value = str(evidence.get(key, "") or "").strip()
        if value:
            print(f"{key}={value}", file=sys.stderr)
    rt = str(evidence.get("runtime_selected") or evidence.get("backend_runtime") or "").strip().lower()
    if rt == "cpu":
        _emit_cpu_device_identity()
    # device_name is the key the support bundle already consumes for the
    # friendly adapter label.
    adapter = str(evidence.get("selected_device_name", "") or "").strip()
    if adapter and adapter.lower() != "unknown":
        print(f"device_name={adapter}", file=sys.stderr)


def _read_benchmark_dks_stage2_cap_request() -> tuple[Optional[int], str]:
    raw = str(os.environ.get("STEMWERK_BENCH_DKS_STAGE2_CAP") or "").strip()
    if raw == "":
        return None, "unset"
    try:
        requested = int(raw)
    except ValueError:
        return None, raw
    if requested in DKS_EXTRACT_STAGE2_BENCHMARK_CAPS:
        return requested, raw
    return None, raw


def _read_benchmark_mps_cap_request(env_name: str) -> tuple[Optional[int], str]:
    raw = str(os.environ.get(env_name) or "").strip()
    if raw == "":
        return None, "unset"
    try:
        requested = int(raw)
    except ValueError:
        return None, raw
    if BENCHMARK_MPS_CAP_MIN <= requested <= BENCHMARK_MPS_CAP_MAX:
        return requested, raw
    return None, raw


def _read_benchmark_dks_stage2_mps_cap_request() -> tuple[Optional[int], str, str]:
    requested, raw = _read_benchmark_mps_cap_request("STEMWERK_BENCH_DKS_STAGE2_MPS_CAP")
    if raw != "unset":
        return requested, raw, "STEMWERK_BENCH_DKS_STAGE2_MPS_CAP"
    requested_cap, raw_cap = _read_benchmark_dks_stage2_cap_request()
    return requested_cap, raw_cap, "STEMWERK_BENCH_DKS_STAGE2_CAP"


def _read_benchmark_cpu_cap_request(env_name: str) -> tuple[Optional[int], str]:
    raw = str(os.environ.get(env_name) or "").strip()
    if raw == "":
        return None, "unset"
    try:
        requested = int(raw)
    except ValueError:
        return None, raw
    if requested in BENCHMARK_CPU_CAPS:
        return requested, raw
    return None, raw


def _read_benchmark_dks_stage2_cpu_cap_request() -> tuple[Optional[int], str, str]:
    requested, raw = _read_benchmark_cpu_cap_request("STEMWERK_BENCH_DKS_STAGE2_CPU_CAP")
    if raw != "unset":
        return requested, raw, "STEMWERK_BENCH_DKS_STAGE2_CPU_CAP"
    requested, raw = _read_benchmark_cpu_cap_request("STEMWERK_BENCH_CPU_CAP")
    return requested, raw, "STEMWERK_BENCH_CPU_CAP"


def _detect_dks_extract_stage2_backend(
    selected_backend: str = "",
    runtime_info: Optional[Dict[str, Any]] = None,
    python_path: Optional[Path] = None,
) -> str:
    backend = str(selected_backend or "").strip().lower()
    if backend in {"rocm", "cuda", "directml", "mps", "cpu"}:
        return backend

    info = runtime_info if isinstance(runtime_info, dict) else {}
    info_kind = str(info.get("kind") or "").strip().lower()
    if info_kind in {"rocm", "cuda", "directml", "mps", "cpu"}:
        return info_kind

    versions = info.get("versions") if isinstance(info.get("versions"), dict) else {}
    torch_version = str(versions.get("torch") or "").strip().lower()
    torch_hip = str(info.get("torch_hip") or "").strip()
    torch_cuda_available = bool(info.get("torch_cuda_available"))

    if torch_hip or "+rocm" in torch_version or "rocm" in torch_version:
        return "rocm"
    if torch_cuda_available and ("+cu" in torch_version or "cuda" in torch_version):
        return "cuda"

    executable = str((python_path or sys.executable) or "").lower()
    if "rocm" in executable:
        return "rocm"
    if "cuda" in executable:
        return "cuda"
    if "directml" in executable:
        return "directml"
    if "mps" in executable:
        return "mps"
    return "cpu"


def _resolve_dks_extract_stage2_benchmark_cap(stage2_backend: str) -> tuple[Optional[int], str, int, str]:
    requested_cap, raw_cap = _read_benchmark_dks_stage2_cap_request()
    applied_cap = (
        DKS_EXTRACT_STAGE2_CONCURRENCY_CAP
        if stage2_backend in {"rocm", "cuda"}
        else 1
    )
    ignored_reason = ""

    if requested_cap is None:
        if raw_cap == "unset":
            ignored_reason = "not_requested"
        else:
            ignored_reason = "invalid_request"
        return requested_cap, raw_cap, applied_cap, ignored_reason

    if requested_cap == 1:
        return requested_cap, raw_cap, 1, ""

    if stage2_backend not in {"rocm", "cuda"}:
        return requested_cap, raw_cap, 1, "backend_not_rocm_cuda"

    if os.name != "posix":
        return requested_cap, raw_cap, 1, "fcntl_unavailable"

    return requested_cap, raw_cap, requested_cap, ""


def _resolve_dks_extract_stage2_mps_benchmark_cap(stage2_backend: str) -> tuple[Optional[int], str, int, str, str]:
    requested_cap, raw_cap, env_name = _read_benchmark_dks_stage2_mps_cap_request()
    applied_cap = 1
    ignored_reason = ""

    if requested_cap is None:
        if raw_cap == "unset":
            ignored_reason = "not_requested"
        else:
            ignored_reason = "invalid_request"
        return requested_cap, raw_cap, applied_cap, ignored_reason, env_name

    if stage2_backend != "mps":
        return requested_cap, raw_cap, applied_cap, "backend_not_mps", env_name

    return requested_cap, raw_cap, max(1, requested_cap), "", env_name


def _benchmark_cpu_count() -> Optional[int]:
    try:
        cpu_count = os.cpu_count()
    except Exception:
        cpu_count = None
    if cpu_count is None:
        return None
    try:
        cpu_count = int(cpu_count)
    except Exception:
        return None
    return cpu_count if cpu_count > 0 else None


def _benchmark_ram_gib() -> Optional[float]:
    system = platform.system()
    if system == "Linux":
        meminfo = _read_linux_meminfo()
        if meminfo is not None:
            _, total_mb = meminfo
            if total_mb and total_mb > 0:
                return float(total_mb) / 1024.0
    if system == "Darwin":
        try:
            result = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                check=False,
            )
            raw = str(result.stdout or "").strip()
            bytes_total = int(raw) if raw else 0
            if bytes_total > 0:
                return float(bytes_total) / (1024.0 ** 3)
        except Exception:
            return None
    return None


def _resolve_dks_extract_stage2_cpu_benchmark_cap(stage2_backend: str) -> tuple[Optional[int], str, int, str, str]:
    requested_cap, raw_cap, env_name = _read_benchmark_dks_stage2_cpu_cap_request()
    applied_cap = 1
    ignored_reason = ""

    if requested_cap is None:
        if raw_cap == "unset":
            ignored_reason = "not_requested"
        else:
            ignored_reason = "invalid_request"
        return requested_cap, raw_cap, applied_cap, ignored_reason, env_name

    if stage2_backend == "directml":
        return requested_cap, raw_cap, applied_cap, "directml_fixed_cap1", env_name
    if stage2_backend == "mps":
        return requested_cap, raw_cap, applied_cap, "mps_fixed_cap1", env_name
    if stage2_backend != "cpu":
        return requested_cap, raw_cap, applied_cap, "backend_not_cpu", env_name
    if requested_cap == 1:
        return requested_cap, raw_cap, 1, "", env_name
    if os.name != "posix":
        return requested_cap, raw_cap, 1, "fcntl_unavailable", env_name

    if requested_cap == 4:
        cpu_count = _benchmark_cpu_count()
        ram_gib = _benchmark_ram_gib()
        if cpu_count is None:
            return requested_cap, raw_cap, applied_cap, "cpu_threads_unknown_for_cap4", env_name
        if cpu_count < 8:
            return requested_cap, raw_cap, applied_cap, "cpu_threads_low_for_cap4", env_name
        if ram_gib is None:
            return requested_cap, raw_cap, applied_cap, "cpu_ram_unknown_for_cap4", env_name
        if ram_gib < 8:
            return requested_cap, raw_cap, applied_cap, "cpu_ram_low_for_cap4", env_name

    return requested_cap, raw_cap, requested_cap, "", env_name


def _benchmark_resource_sampling_requested() -> bool:
    gpu_cap = str(os.environ.get("STEMWERK_BENCH_GPU_CAP") or "").strip()
    mps_cap = str(os.environ.get("STEMWERK_BENCH_MPS_CAP") or "").strip()
    stage1_mps_cap = str(os.environ.get("STEMWERK_BENCH_DKS_STAGE1_MPS_CAP") or "").strip()
    stage2_mps_cap = str(os.environ.get("STEMWERK_BENCH_DKS_STAGE2_MPS_CAP") or "").strip()
    sampling = str(os.environ.get("STEMWERK_BENCH_RESOURCE_SAMPLING") or "").strip().lower()
    return (
        gpu_cap != ""
        or mps_cap != ""
        or stage1_mps_cap != ""
        or stage2_mps_cap != ""
        or sampling in {"1", "true", "yes", "on"}
    )


def _read_linux_cpu_times() -> Optional[tuple[int, int]]:
    try:
        with open("/proc/stat", "r", encoding="utf-8", errors="ignore") as fh:
            first_line = fh.readline().strip()
    except Exception:
        return None
    parts = first_line.split()
    if not parts or parts[0] != "cpu" or len(parts) < 5:
        return None
    values: list[int] = []
    for raw in parts[1:]:
        try:
            values.append(int(raw))
        except Exception:
            values.append(0)
    total = sum(values)
    idle = values[3] if len(values) > 3 else 0
    idle += values[4] if len(values) > 4 else 0
    return total, idle


def _read_linux_meminfo() -> Optional[tuple[float, float]]:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    except Exception:
        return None
    total_kb = None
    available_kb = None
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            try:
                total_kb = float(re.findall(r"\d+", line)[0])
            except Exception:
                pass
        elif line.startswith("MemAvailable:"):
            try:
                available_kb = float(re.findall(r"\d+", line)[0])
            except Exception:
                pass
        if total_kb is not None and available_kb is not None:
            break
    if not total_kb or available_kb is None:
        return None
    used_mb = max(0.0, (total_kb - available_kb) / 1024.0)
    total_mb = total_kb / 1024.0
    return used_mb, total_mb


def _read_process_rss_mb() -> Optional[float]:
    page_size = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
    candidates = ["/proc/self/statm", "/proc/self/status"]
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except Exception:
            continue
        if path.endswith("statm"):
            parts = text.split()
            if len(parts) >= 2:
                try:
                    rss_pages = float(parts[1])
                    return rss_pages * float(page_size) / (1024.0 * 1024.0)
                except Exception:
                    pass
        else:
            match = re.search(r"VmRSS:\s*(\d+)\s*kB", text)
            if match:
                return float(match.group(1)) / 1024.0
    return None


def _bytes_to_mb(value: float) -> float:
    return float(value) / (1024.0 * 1024.0)


def _value_to_mb(raw_value: float, unit: str, line: str) -> float:
    unit_l = unit.lower()
    if unit_l in {"b", "byte", "bytes"}:
        return _bytes_to_mb(raw_value)
    if unit_l in {"kb", "kib"}:
        return raw_value / 1024.0
    if unit_l in {"mb", "mib"}:
        return raw_value
    if unit_l in {"gb", "gib"}:
        return raw_value * 1024.0
    if unit_l in {"tb", "tib"}:
        return raw_value * 1024.0 * 1024.0
    lowered = line.lower()
    if "memory" in lowered or "vram" in lowered or "ram" in lowered:
        if "(b)" in lowered or " bytes" in lowered or "byte" in lowered:
            return _bytes_to_mb(raw_value)
    return raw_value


def _first_number(text: str, pattern: str) -> Optional[float]:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return None
    try:
        return float(match.group(1))
    except Exception:
        return None


def _extract_metric_from_line(line: str, key_patterns: tuple[str, ...]) -> Optional[float]:
    lowered = line.lower()
    if not any(pattern in lowered for pattern in key_patterns):
        return None
    match = re.search(r"(-?\d+(?:\.\d+)?)\s*(tb|tib|gb|gib|mb|mib|kb|kib|b|c|w|%)?", line, re.IGNORECASE)
    if not match:
        return None
    raw_value = float(match.group(1))
    unit = match.group(2) or ""
    return _value_to_mb(raw_value, unit, line) if unit.lower() not in {"c", "w", "%"} else raw_value


def _run_command_capture_text(cmd: list[str], timeout: int = 10) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            cmd,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=_clean_env(),
            **_windows_no_window_kwargs(),
        )
        text = "\n".join(part for part in (completed.stdout or "", completed.stderr or "") if part)
        return completed.returncode, text.strip()
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {exc}"


def _parse_rocm_smi_gpu_line(line: str) -> tuple[Optional[int], str]:
    match = re.match(r"^\s*GPU\[(\d+)\]\s*:\s*(.+?)\s*$", line)
    if not match:
        return None, ""
    return int(match.group(1)), match.group(2).strip()


def _parse_rocm_smi_product_names(text: str) -> Dict[int, str]:
    product_names: Dict[int, str] = {}
    for line in text.splitlines():
        gpu_index, payload = _parse_rocm_smi_gpu_line(line)
        if gpu_index is None:
            continue
        if "card series" not in payload.lower():
            continue
        parts = payload.rsplit(":", 1)
        if len(parts) != 2:
            continue
        gpu_name = parts[1].strip()
        if gpu_name:
            product_names[gpu_index] = gpu_name
    return product_names


def _parse_rocm_smi_metrics_text(text: str, product_text: str = "") -> Dict[str, Optional[float] | str]:
    per_gpu: Dict[int, Dict[str, Optional[float] | str]] = {}
    product_names = _parse_rocm_smi_product_names(product_text)

    def _gpu_metrics(index: int) -> Dict[str, Optional[float] | str]:
        metrics = per_gpu.setdefault(
            index,
            {
                "gpu_util_percent": None,
                "gpu_vram_used_mb": None,
                "gpu_vram_total_mb": None,
                "gpu_vram_percent": None,
                "gpu_temp_c": None,
                "gpu_power_w": None,
                "gpu_name": product_names.get(index, ""),
            },
        )
        if not metrics.get("gpu_name") and index in product_names:
            metrics["gpu_name"] = product_names[index]
        return metrics

    for line in text.splitlines():
        gpu_index, payload = _parse_rocm_smi_gpu_line(line)
        if gpu_index is None:
            continue
        metrics = _gpu_metrics(gpu_index)
        lowered = payload.lower()
        value_text = payload.rsplit(":", 1)[-1].strip()

        if "gpu use (%)" in lowered or "gpu utilization" in lowered:
            value = _first_number(value_text, r"(-?\d+(?:\.\d+)?)")
            if value is not None:
                metrics["gpu_util_percent"] = value
        elif "vram total used memory" in lowered:
            value = _first_number(value_text, r"(-?\d+(?:\.\d+)?)")
            if value is not None:
                metrics["gpu_vram_used_mb"] = value / (1024.0 * 1024.0)
        elif "vram total memory" in lowered:
            value = _first_number(value_text, r"(-?\d+(?:\.\d+)?)")
            if value is not None:
                metrics["gpu_vram_total_mb"] = value / (1024.0 * 1024.0)
        elif "gpu memory allocated (vram%)" in lowered:
            value = _first_number(value_text, r"(-?\d+(?:\.\d+)?)")
            if value is not None:
                metrics["gpu_vram_percent"] = value
        elif "temperature" in lowered:
            value = _first_number(value_text, r"(-?\d+(?:\.\d+)?)")
            if value is not None:
                current = metrics.get("gpu_temp_c")
                metrics["gpu_temp_c"] = value if current is None else max(float(current), value)
        elif "power" in lowered:
            value = _first_number(value_text, r"(-?\d+(?:\.\d+)?)")
            if value is not None:
                metrics["gpu_power_w"] = value

    for metrics in per_gpu.values():
        if metrics.get("gpu_vram_used_mb") is None and metrics.get("gpu_vram_total_mb") is not None and metrics.get("gpu_vram_percent") is not None:
            metrics["gpu_vram_used_mb"] = float(metrics["gpu_vram_total_mb"]) * float(metrics["gpu_vram_percent"]) / 100.0

    if not per_gpu:
        return {
            "gpu_util_percent": None,
            "gpu_vram_used_mb": None,
            "gpu_vram_total_mb": None,
            "gpu_temp_c": None,
            "gpu_power_w": None,
            "gpu_name": "",
        }

    def _select_gpu_key(item: tuple[int, Dict[str, Optional[float] | str]]) -> tuple[float, float, float, float]:
        _, metrics = item
        total = float(metrics.get("gpu_vram_total_mb") or 0.0)
        used = float(metrics.get("gpu_vram_used_mb") or 0.0)
        util = float(metrics.get("gpu_util_percent") or 0.0)
        power = float(metrics.get("gpu_power_w") or 0.0)
        return total, used, util, power

    _, selected = max(per_gpu.items(), key=_select_gpu_key)
    return {
        "gpu_util_percent": selected.get("gpu_util_percent"),
        "gpu_vram_used_mb": selected.get("gpu_vram_used_mb"),
        "gpu_vram_total_mb": selected.get("gpu_vram_total_mb"),
        "gpu_temp_c": selected.get("gpu_temp_c"),
        "gpu_power_w": selected.get("gpu_power_w"),
        "gpu_name": str(selected.get("gpu_name") or ""),
    }


def _collect_rocm_smi_metrics() -> tuple[Dict[str, Any], bool, str, str]:
    if not shutil.which("rocm-smi"):
        return {}, False, "rocm-smi_missing", "rocm-smi not found"

    rc, text = _run_command_capture_text(
        ["rocm-smi", "--showuse", "--showmemuse", "--showmeminfo", "vram", "--showtemp", "--showpower"],
        timeout=12,
    )
    if rc != 0 or not text:
        return {}, False, "rocm-smi_failed", text[:500] or f"rocm-smi exit {rc}"

    _, product_text = _run_command_capture_text(["rocm-smi", "--showproductname"], timeout=8)
    metrics = _parse_rocm_smi_metrics_text(text, product_text)

    if metrics.get("gpu_vram_used_mb") is None and metrics.get("gpu_vram_total_mb") is None and metrics.get("gpu_util_percent") is None:
        return metrics, False, "rocm-smi_parse_failed", text[:500] or "no parseable metrics"
    return metrics, True, "", text[:500]


def _collect_nvidia_smi_metrics() -> tuple[Dict[str, Any], bool, str, str]:
    if not shutil.which("nvidia-smi"):
        return {}, False, "nvidia-smi_missing", "nvidia-smi not found"
    rc, text = _run_command_capture_text(
        [
            "nvidia-smi",
            "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
            "--format=csv,noheader,nounits",
        ],
        timeout=8,
    )
    if rc != 0 or not text:
        return {}, False, "nvidia-smi_failed", text[:500] or f"nvidia-smi exit {rc}"
    first_row = text.splitlines()[0] if text.splitlines() else ""
    parts = [p.strip() for p in first_row.split(",")]
    if len(parts) < 5:
        return {}, False, "nvidia-smi_parse_failed", first_row[:500]
    metrics: Dict[str, Optional[float]] = {
        "gpu_util_percent": None,
        "gpu_vram_used_mb": None,
        "gpu_vram_total_mb": None,
        "gpu_temp_c": None,
        "gpu_power_w": None,
    }
    try:
        metrics["gpu_util_percent"] = float(parts[0])
    except Exception:
        pass
    try:
        metrics["gpu_vram_used_mb"] = float(parts[1])
    except Exception:
        pass
    try:
        metrics["gpu_vram_total_mb"] = float(parts[2])
    except Exception:
        pass
    try:
        metrics["gpu_temp_c"] = float(parts[3])
    except Exception:
        pass
    try:
        metrics["gpu_power_w"] = float(parts[4])
    except Exception:
        pass
    return metrics, True, "", first_row[:500]


class BenchmarkResourceSampler:
    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.samples_path = output_dir / "benchmark_resource_samples.jsonl"
        self.summary_json_path = output_dir / "benchmark_resource_summary.json"
        self.summary_txt_path = output_dir / "benchmark_resource_summary.txt"
        self.interval_seconds = 1.0
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.sample_index = 0
        self.started_at = time.time()
        self.ended_at = None
        self.resource_sampling_available = False
        self.resource_sampling_reason = "unknown"
        self.gpu_backend = "unknown"
        self._jsonl_fh = None
        self._cpu_last: Optional[tuple[int, int]] = None
        self._cpu_util_sum = 0.0
        self._cpu_util_count = 0
        self._gpu_util_sum = 0.0
        self._gpu_util_count = 0
        self._gpu_util_peak = None
        self._vram_peak = None
        self._vram_total = None
        self._system_ram_peak = None
        self._gpu_temp_peak = None
        self._gpu_power_peak = None
        self._process_rss_peak = None
        self._gpu_name = ""

    def start(self) -> None:
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            self._jsonl_fh = self.samples_path.open("w", encoding="utf-8", buffering=1)
            self.gpu_backend = self._detect_backend()
            if sys.platform.startswith("linux"):
                if self.gpu_backend == "rocm-smi":
                    self.resource_sampling_reason = "benchmark_active"
                elif self.gpu_backend == "nvidia-smi":
                    self.resource_sampling_reason = "benchmark_active_nvidia"
                else:
                    self.resource_sampling_reason = "rocm-smi_missing"
            elif self.gpu_backend == "nvidia-smi":
                self.resource_sampling_reason = "benchmark_active_nvidia"
            else:
                self.resource_sampling_reason = f"{self.gpu_backend}_unsupported"
            first_sample = self._collect_sample()
            self._update_summary(first_sample)
            self._write_sample(first_sample)
            self.sample_index += 1
            self.thread = threading.Thread(target=self._run, name="stemwerk-resource-sampler", daemon=True)
            self.thread.start()
        except Exception as exc:
            self.resource_sampling_available = False
            self.resource_sampling_reason = f"sampler_start_failed:{type(exc).__name__}"
            self._close_files()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=10)
        self.ended_at = time.time()
        self._write_summary_files()
        self._close_files()

    def _close_files(self) -> None:
        if self._jsonl_fh is not None:
            try:
                self._jsonl_fh.close()
            except Exception:
                pass
            self._jsonl_fh = None

    def _detect_backend(self) -> str:
        if sys.platform.startswith("linux"):
            if shutil.which("rocm-smi"):
                return "rocm-smi"
            if shutil.which("nvidia-smi"):
                return "nvidia-smi"
            return "linux-unknown"
        if sys.platform == "darwin":
            if shutil.which("nvidia-smi"):
                return "nvidia-smi"
            return "macos-unknown"
        if os.name == "nt":
            if shutil.which("nvidia-smi"):
                return "nvidia-smi"
            return "windows-unknown"
        return "unknown"

    def _collect_sample(self) -> Dict[str, Any]:
        sample: Dict[str, Any] = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            "sample_index": self.sample_index,
            "gpu_backend": self.gpu_backend,
            "resource_sampling_available": "no" if not self.resource_sampling_available else "yes",
            "resource_sampling_reason": self.resource_sampling_reason,
            "gpu_util_percent": None,
            "gpu_vram_used_mb": None,
            "gpu_vram_total_mb": None,
            "gpu_temp_c": None,
            "gpu_power_w": None,
            "gpu_name": "",
            "cpu_util_percent": None,
            "system_ram_used_mb": None,
            "system_ram_total_mb": None,
            "process_rss_mb": _read_process_rss_mb(),
        }
        if sys.platform.startswith("linux"):
            meminfo = _read_linux_meminfo()
            if meminfo is not None:
                sample["system_ram_used_mb"], sample["system_ram_total_mb"] = meminfo
            cpu_times = _read_linux_cpu_times()
            if cpu_times is not None and self._cpu_last is not None:
                total_now, idle_now = cpu_times
                total_prev, idle_prev = self._cpu_last
                delta_total = total_now - total_prev
                delta_idle = idle_now - idle_prev
                if delta_total > 0:
                    sample["cpu_util_percent"] = max(0.0, min(100.0, 100.0 * (1.0 - (float(delta_idle) / float(delta_total)))))
            self._cpu_last = cpu_times

            gpu_metrics = {}
            gpu_available = False
            gpu_reason = ""
            if self.gpu_backend == "rocm-smi":
                gpu_metrics, gpu_available, gpu_reason, _ = _collect_rocm_smi_metrics()
            elif self.gpu_backend == "nvidia-smi":
                gpu_metrics, gpu_available, gpu_reason, _ = _collect_nvidia_smi_metrics()
            if gpu_metrics:
                sample.update(gpu_metrics)
            if gpu_available:
                self.resource_sampling_available = True
                self.resource_sampling_reason = ""
            elif not self.resource_sampling_available and gpu_reason:
                self.resource_sampling_reason = gpu_reason
        else:
            if sys.platform.startswith("linux") and self.gpu_backend == "linux-unknown":
                self.resource_sampling_reason = "rocm-smi_missing"
            else:
                self.resource_sampling_reason = f"{self.gpu_backend}_unsupported"
        return sample

    def _update_summary(self, sample: Dict[str, Any]) -> None:
        def _peak(current: Optional[float], new_value: Any) -> Optional[float]:
            try:
                value = float(new_value)
            except Exception:
                return current
            if current is None or value > current:
                return value
            return current

        def _sum_count(sum_value: float, count: int, new_value: Any) -> tuple[float, int]:
            try:
                value = float(new_value)
            except Exception:
                return sum_value, count
            return sum_value + value, count + 1

        self._gpu_util_peak = _peak(self._gpu_util_peak, sample.get("gpu_util_percent"))
        self._vram_peak = _peak(self._vram_peak, sample.get("gpu_vram_used_mb"))
        self._vram_total = _peak(self._vram_total, sample.get("gpu_vram_total_mb"))
        self._system_ram_peak = _peak(self._system_ram_peak, sample.get("system_ram_used_mb"))
        self._gpu_temp_peak = _peak(self._gpu_temp_peak, sample.get("gpu_temp_c"))
        self._gpu_power_peak = _peak(self._gpu_power_peak, sample.get("gpu_power_w"))
        self._process_rss_peak = _peak(self._process_rss_peak, sample.get("process_rss_mb"))
        self._gpu_util_sum, self._gpu_util_count = _sum_count(self._gpu_util_sum, self._gpu_util_count, sample.get("gpu_util_percent"))
        self._cpu_util_sum, self._cpu_util_count = _sum_count(self._cpu_util_sum, self._cpu_util_count, sample.get("cpu_util_percent"))
        gpu_name = str(sample.get("gpu_name") or "").strip()
        if gpu_name:
            self._gpu_name = gpu_name

    def _write_sample(self, sample: Dict[str, Any]) -> None:
        if self._jsonl_fh is None:
            return
        try:
            self._jsonl_fh.write(json.dumps(sample, sort_keys=True) + "\n")
        except Exception:
            pass

    def _run(self) -> None:
        while not self.stop_event.is_set():
            try:
                sample = self._collect_sample()
                self._update_summary(sample)
                self._write_sample(sample)
                self.sample_index += 1
            except Exception as exc:
                if not self.resource_sampling_reason or self.resource_sampling_reason == "benchmark_active":
                    self.resource_sampling_reason = f"sample_failed:{type(exc).__name__}"
            if self.stop_event.wait(self.interval_seconds):
                break

    def _summary_payload(self) -> Dict[str, Any]:
        gpu_util_avg = (self._gpu_util_sum / self._gpu_util_count) if self._gpu_util_count else None
        cpu_util_avg = (self._cpu_util_sum / self._cpu_util_count) if self._cpu_util_count else None
        available = "yes" if self.resource_sampling_available else "no"
        reason = "" if self.resource_sampling_available else self.resource_sampling_reason
        return {
            "resource_sampling_available": available,
            "resource_sampling_reason": reason,
            "gpu_backend": self.gpu_backend,
            "sample_count": self.sample_index,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(self.started_at)),
            "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(self.ended_at or time.time())),
            "interval_seconds": self.interval_seconds,
            "samples_path": str(self.samples_path),
            "gpu_util_peak_percent": self._gpu_util_peak,
            "gpu_util_avg_percent": gpu_util_avg,
            "vram_peak_mb": self._vram_peak,
            "vram_total_mb": self._vram_total,
            "gpu_temp_peak_c": self._gpu_temp_peak,
            "gpu_power_peak_w": self._gpu_power_peak,
            "gpu_name": self._gpu_name,
            "system_ram_peak_mb": self._system_ram_peak,
            "cpu_avg_percent": cpu_util_avg,
            "process_rss_peak_mb": self._process_rss_peak,
        }

    def _write_summary_files(self) -> None:
        if not self.output_dir:
            return
        payload = self._summary_payload()
        try:
            self.summary_json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except Exception:
            pass
        try:
            lines = [
                f"resource_sampling_available={payload['resource_sampling_available']}",
                f"resource_sampling_reason={payload['resource_sampling_reason']}",
                f"gpu_backend={payload['gpu_backend']}",
                f"sample_count={payload['sample_count']}",
                f"started_at={payload['started_at']}",
                f"ended_at={payload['ended_at']}",
                f"interval_seconds={payload['interval_seconds']}",
                f"gpu_util_peak_percent={payload['gpu_util_peak_percent']}",
                f"gpu_util_avg_percent={payload['gpu_util_avg_percent']}",
                f"vram_peak_mb={payload['vram_peak_mb']}",
                f"vram_total_mb={payload['vram_total_mb']}",
                f"gpu_temp_peak_c={payload['gpu_temp_peak_c']}",
                f"gpu_power_peak_w={payload['gpu_power_peak_w']}",
                f"gpu_name={payload['gpu_name']}",
                f"system_ram_peak_mb={payload['system_ram_peak_mb']}",
                f"cpu_avg_percent={payload['cpu_avg_percent']}",
                f"process_rss_peak_mb={payload['process_rss_peak_mb']}",
                f"samples_path={payload['samples_path']}",
            ]
            self.summary_txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass


def _finish_benchmark_run(sampler: Optional[BenchmarkResourceSampler], code: int) -> int:
    if sampler is not None:
        sampler.stop()
    return code


def _resolve_run_model(args: argparse.Namespace) -> str:
    if _is_direct_dks_source(getattr(args, "workflow_mode", ""), getattr(args, "workflow_source", "")):
        requested = str(getattr(args, "requested_stage2_model", "") or "").strip()
        if requested:
            return requested
    return str(getattr(args, "model", "htdemucs") or "htdemucs")


def _resolve_requested_stage2_model(args: argparse.Namespace) -> str:
    requested = str(getattr(args, "requested_stage2_model", "") or "").strip()
    if requested:
        return requested
    return DIRECT_DKS_MODEL_ALIAS


def _is_known_drumsep_model_missing_error(exc: Exception) -> bool:
    text = str(exc or "").lower()
    return "not found in supported model files" in text and "model file" in text


def _is_known_drumsep_runtime_unsupported_error(exc: Exception, traceback_text: str, model_name: str) -> bool:
    text = f"{exc}\n{traceback_text}".lower()
    model_text = str(model_name or "").lower()
    if "drumsep" not in model_text and "mdx23c_ep_141" not in model_text:
        return False
    return (
        ("mdxc_separator.py" in text or "mdxc_separator" in text)
        and "attributeerror" in text
        and ("'model'" in text or "\"model\"" in text)
    )


def _classify_direct_dks_preflight_reason(known_err_lower: str) -> str:
    """Map a _direct_dks_preflight_check detail string to a user-facing
    error_reason. An asset-integrity (checksum) mismatch is reported
    distinctly from an ordinary download/network failure -- retrying the
    same network path won't fix a corrupted/tampered download, so it must
    not be misreported as a generic connectivity problem. A processing-time
    acquisition refusal keeps its own reason word instead of being folded
    into the network-failure reason: the user must not be told to retry a
    download that processing is not allowed to make."""
    if known_err_lower.startswith("processing_download_blocked"):
        return "processing_download_blocked"
    if DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON in known_err_lower:
        return "drumsep_model_integrity_failed"
    if (
        "not found in supported model files" in known_err_lower
        or known_err_lower.startswith("catalog_")
        or known_err_lower.startswith("unsupported_")
    ):
        return "drumsep_model_missing"
    return "drumsep_model_download_failed"


def _emit_direct_dks_preflight_markers(reason: str, requested_model: str, resolved_model: str = "", detail: str = "") -> None:
    print("error_stage=stage2_preflight", file=sys.stderr)
    print(f"error_reason={reason}", file=sys.stderr)
    print(f"requested_model={requested_model}", file=sys.stderr)
    if resolved_model:
        print(f"resolved_model={resolved_model}", file=sys.stderr)
    print(f"Direct Kit preflight failed: {reason}", file=sys.stderr)
    print(f"Requested model: {requested_model}", file=sys.stderr)
    if resolved_model:
        print(f"Resolved model: {resolved_model}", file=sys.stderr)
    if detail:
        print(f"Detail: {detail}", file=sys.stderr)
    print(
        "guidance=Update or repair runtime model catalog/audio-separator mapping for DrumSep and retry.",
        file=sys.stderr,
    )


def _emit_direct_dks_backend_limited_markers(requested_model: str, resolved_model: str, detail: str) -> None:
    print("error_stage=stage2_preflight", file=sys.stderr)
    print("error_reason=drumsep_backend_runtime_limited", file=sys.stderr)
    print(f"requested_model={requested_model}", file=sys.stderr)
    if resolved_model:
        print(f"resolved_model={resolved_model}", file=sys.stderr)
    detail_map: Dict[str, str] = {}
    for part in str(detail or "").split("|"):
        token = str(part or "").strip()
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        detail_map[key.strip()] = value.strip()
    for key in (
        "model_id",
        "audio_separator_version",
        "yaml_path",
        "yaml_source",
        "yaml_top_level_keys",
        "yaml_training_instruments",
        "yaml_target_instrument",
        "expected_stems",
        "found_stems",
        "found_files",
        "output_validation_reason",
    ):
        value = detail_map.get(key, "")
        if value == "" and key in {"found_files", "yaml_target_instrument"}:
            value = "none"
        print(f"{key}={value}", file=sys.stderr)
    print("Direct Kit preflight failed: drumsep_backend_runtime_limited", file=sys.stderr)
    print("This DrumSep backend currently returned only Kick and Snare; 6 drum parts are required for Direct Kit / Kit Split.", file=sys.stderr)
    if detail:
        print(f"Detail: {detail}", file=sys.stderr)
    print("guidance=Use Stem Split for now; a 6-output DrumSep backend is still required for Direct Kit / Kit Split.", file=sys.stderr)


def _emit_direct_dks_runtime_unsupported_markers(requested_model: str, resolved_model: str, detail: str) -> None:
    print("error_stage=stage2_model_load", file=sys.stderr)
    print("error_reason=drumsep_model_runtime_unsupported", file=sys.stderr)
    print(f"requested_model={requested_model}", file=sys.stderr)
    if resolved_model:
        print(f"resolved_model={resolved_model}", file=sys.stderr)
    print("Direct Kit model load failed: drumsep_model_runtime_unsupported", file=sys.stderr)
    print(f"Requested model: {requested_model}", file=sys.stderr)
    if resolved_model:
        print(f"Resolved model: {resolved_model}", file=sys.stderr)
    if detail:
        print(f"Detail: {detail}", file=sys.stderr)


def _drumsep_runtime_failure_is_verify_timeout_only(runtime_info: Dict[str, Any]) -> bool:
    """True when every probed (non-missing) DrumSep interpreter only timed out.

    Any concrete failure (import error, non-zero exit, device mismatch, ...)
    keeps the selection classified as broken.
    """
    details: List[str] = []
    for key, attempts in (runtime_info or {}).items():
        if not str(key).endswith("_attempts") or not isinstance(attempts, list):
            continue
        for attempt in attempts:
            if isinstance(attempt, dict):
                detail = str(attempt.get("detail") or "")
                if detail and detail != "missing":
                    details.append(detail)
    return bool(details) and all(d.startswith(DRUMSEP_RUNTIME_VERIFY_TIMEOUT_DETAIL_PREFIX) for d in details)


def _drumsep_runtime_unavailable_reason(runtime_kind: str, runtime_info: Dict[str, Any], requested_device: str) -> str:
    if runtime_kind == "cuda_unavailable":
        return "drumsep_cuda_unavailable"
    if runtime_kind != "missing" and _drumsep_runtime_failure_is_verify_timeout_only(runtime_info):
        return "drumsep_runtime_verify_timeout"
    if str(requested_device or "").strip().lower() == "cpu":
        reason = "drumsep_cpu_runtime_missing" if runtime_kind == "missing" else "drumsep_cpu_runtime_broken"
    else:
        reason = "drumsep_runtime_missing" if runtime_kind == "missing" else "drumsep_runtime_broken"
    return reason


def _refuse_missing_device(device: str, cards: List[Tuple[str, str, str]], write_done) -> int:
    print("STEMWERK_ERROR_CLASS=chosen_device_missing", file=sys.stderr)
    print(f"ERROR: the chosen device {device} is not here now; nothing was processed", file=sys.stderr)
    print("present_devices=" + "|".join(f"{row[0]} {row[1]}" for row in cards), file=sys.stderr)
    emit_phase("python_error")
    if write_done:
        write_done("ERROR")
    return 2


def _refuse_quiet_cpu(requested_device: str, python: Optional[Path], kind: str, info: Dict[str, Any]):
    """A chosen graphics card never becomes the CPU without a word; Auto may choose the CPU.

    Some routes of the selection end at the CPU runtime for every request, for example on
    Linux with a runtime that Component Setup has not recorded yet.
    """
    if python is None or not _is_unexpected_cpu_downgrade(requested_device, kind):
        return python, kind, info
    device = str(requested_device or "").strip().lower()
    print(f"drumsep_requested_device_unavailable={device}", file=sys.stderr)
    nvidia = device.startswith("cuda") and _explicit_gpu_selector_backend(device) == "cuda"
    return None, "cuda_unavailable" if nvidia else "broken", info


def _emit_direct_dks_stage2_runtime_markers(reason: str, python_path: Path, detail: str = "") -> None:
    print("error_stage=stage2_runtime", file=sys.stderr)
    print(f"error_reason={reason}", file=sys.stderr)
    print(f"drumsep_runtime_python={python_path}", file=sys.stderr)
    if detail:
        print(f"detail={detail}", file=sys.stderr)
    guidance = DRUMSEP_RUNTIME_GUIDANCE
    if reason == "drumsep_cuda_unavailable":
        guidance = "Select Auto or CPU, or verify NVIDIA CUDA Kit Split in Setup."
        print("The requested NVIDIA CUDA device is unavailable for DrumSep.", file=sys.stderr)
        print(f"guidance={guidance}", file=sys.stderr)
        return
    if reason in {"drumsep_cpu_runtime_missing", "drumsep_cpu_runtime_broken"}:
        guidance = "CPU Kit Split runtime is missing or broken. Run Setup/Repair Kit Split runtime before using the CPU option."
    elif reason == "drumsep_runtime_verify_timeout":
        guidance = (
            f"The Kit Split runtime check did not finish within {DRUMSEP_RUNTIME_VERIFY_TIMEOUT_SECONDS} seconds. "
            "This does not show the runtime is broken; it can happen on a slow or busy first start. "
            "Run the job again; use Setup/Repair only if this keeps happening."
        )
    print(f"guidance={guidance}", file=sys.stderr)
    if reason in {"drumsep_runtime_missing", "drumsep_cpu_runtime_missing"}:
        print("Direct Kit runtime is not installed.", file=sys.stderr)
    elif reason == "drumsep_runtime_verify_timeout":
        print("Direct Kit runtime check timed out.", file=sys.stderr)
    else:
        print("Direct Kit runtime is broken.", file=sys.stderr)
    print(guidance, file=sys.stderr)


def _emit_direct_dks_helper_failure_markers(reason: str, stage: str, requested_model: str, resolved_model: str, detail: str = "") -> None:
    print(f"error_stage={stage}", file=sys.stderr)
    print(f"error_reason={reason}", file=sys.stderr)
    print(f"requested_model={requested_model}", file=sys.stderr)
    if resolved_model:
        print(f"resolved_model={resolved_model}", file=sys.stderr)
    if detail:
        print(f"detail={detail}", file=sys.stderr)
    print(f"Direct Kit helper failed: {reason}", file=sys.stderr)


def _repository_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _drumsep_helper_path() -> Path:
    return Path(__file__).resolve().parent / DRUMSEP_HELPER_RELATIVE


def _drumsep_launcher_path() -> Path:
    return Path(__file__).resolve().parent / DRUMSEP_LAUNCHER_RELATIVE


@contextmanager
def _dks_extract_stage2_lock(output_root: Path, stage2_backend: str = ""):
    """Throttle DrumSep stage 2 for Drum Split multi runs with backend-aware caps."""
    stage2_backend = _detect_dks_extract_stage2_backend(stage2_backend)
    requested_cap, raw_cap, effective_cap, ignored_reason = _resolve_dks_extract_stage2_benchmark_cap(stage2_backend)
    mps_requested_cap, mps_raw_cap, mps_effective_cap, mps_ignored_reason, mps_env_name = _resolve_dks_extract_stage2_mps_benchmark_cap(stage2_backend)
    cpu_requested_cap, cpu_raw_cap, cpu_effective_cap, cpu_ignored_reason, cpu_env_name = _resolve_dks_extract_stage2_cpu_benchmark_cap(stage2_backend)
    if mps_requested_cap is not None and stage2_backend == "mps":
        effective_cap = mps_effective_cap
    if cpu_requested_cap is not None:
        effective_cap = cpu_effective_cap
    batch_root = output_root.parent if output_root.parent.name.startswith("STEMwerk_") else output_root
    lock_path = batch_root / ".dks_extract_stage2.lock"
    lock_fh = None
    acquired_slot = None
    waited = False
    wait_started = time.monotonic()
    print(f"bench_dks_stage2_cap_requested={requested_cap if requested_cap is not None else raw_cap}", file=sys.stderr)
    print(f"bench_dks_stage2_cap_applied={effective_cap}", file=sys.stderr)
    print(f"bench_dks_stage2_cap_ignored_reason={ignored_reason}", file=sys.stderr)
    print(f"bench_dks_stage2_mps_cap_env={mps_env_name}", file=sys.stderr)
    print(f"bench_dks_stage2_mps_cap_requested={mps_requested_cap if mps_requested_cap is not None else mps_raw_cap}", file=sys.stderr)
    print(f"bench_dks_stage2_mps_cap_applied={mps_effective_cap}", file=sys.stderr)
    print(f"bench_dks_stage2_mps_cap_ignored_reason={mps_ignored_reason}", file=sys.stderr)
    print(f"bench_cpu_cap_env={cpu_env_name}", file=sys.stderr)
    print(f"bench_cpu_cap_requested={cpu_requested_cap if cpu_requested_cap is not None else cpu_raw_cap}", file=sys.stderr)
    print(f"bench_cpu_cap_applied={cpu_effective_cap}", file=sys.stderr)
    print(f"bench_cpu_cap_ignored_reason={cpu_ignored_reason}", file=sys.stderr)
    print(f"dks_extract_stage2_effective_cap={effective_cap}", file=sys.stderr)
    print(f"dks_extract_stage2_backend={stage2_backend}", file=sys.stderr)
    print(f"dks_extract_stage2_device={stage2_backend}", file=sys.stderr)
    print("dks_extract_stage2_runtime=drumsep", file=sys.stderr)
    print(f"lua_dks_extract_stage2_concurrency_cap={effective_cap}", file=sys.stderr)
    print("dks_extract_stage2_throttled=yes", file=sys.stderr)
    print(f"dks_extract_stage2_lock_path={lock_path}", file=sys.stderr)
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_fh = lock_path.open("a+", encoding="utf-8")
        try:
            import fcntl  # POSIX only; Windows falls back to no lock.

            if effective_cap <= 1:
                print("lua_dks_extract_stage2_queue_wait_start", file=sys.stderr)
                emit_progress(50, "Stage 2 queued for DrumSep...")
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                acquired_slot = 0
                waited = True
                wait_seconds = max(0.0, time.monotonic() - wait_started)
                print(f"lua_dks_extract_stage2_queue_wait_end wait_seconds={wait_seconds:.3f}", file=sys.stderr)
            else:
                slot_count = max(1, int(effective_cap))
                slot_handles = []
                while acquired_slot is None:
                    for slot_index in range(slot_count):
                        slot_path = Path(f"{lock_path}.{slot_index}")
                        slot_fh = slot_path.open("a+", encoding="utf-8")
                        try:
                            fcntl.flock(slot_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                            acquired_slot = slot_index
                            lock_fh.close()
                            lock_fh = slot_fh
                            break
                        except BlockingIOError:
                            slot_fh.close()
                            continue
                    if acquired_slot is not None:
                        break
                    if not waited:
                        print("lua_dks_extract_stage2_queue_wait_start", file=sys.stderr)
                        emit_progress(50, "Stage 2 queued for DrumSep...")
                        waited = True
                    time.sleep(0.5)
                if waited:
                    wait_seconds = max(0.0, time.monotonic() - wait_started)
                    print(f"lua_dks_extract_stage2_queue_wait_end wait_seconds={wait_seconds:.3f}", file=sys.stderr)
        except ImportError:
            print("lua_dks_extract_stage2_queue_wait_skipped=fcntl_unavailable", file=sys.stderr)
        yield
    finally:
        if lock_fh is not None:
            try:
                if acquired_slot is not None:
                    import fcntl

                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
                    print("lua_dks_extract_stage2_lock_released=yes", file=sys.stderr)
            except Exception:
                pass
            try:
                lock_fh.close()
            except Exception:
                pass


def _find_repo_download_checks_path() -> Optional[Path]:
    payload_root = _repository_root() / "installer" / "windows" / "payload"
    if not payload_root.exists():
        return None
    candidates = sorted(
        payload_root.glob("models-*-allmodels/download_checks.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if candidates:
        return candidates[0]
    fallback = sorted(payload_root.glob("models-*/download_checks.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return fallback[0] if fallback else None


def _read_json_file(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _runtime_download_checks_path(model_cache_dir: Path) -> Path:
    return model_cache_dir / "download_checks.json"


def _builtin_direct_dks_asset_map() -> Dict[str, str]:
    return {
        DIRECT_DKS_MODEL_FILENAME: DIRECT_DKS_MODEL_MIRROR_CKPT_URL,
        DIRECT_DKS_MODEL_YAML: DIRECT_DKS_MODEL_YAML_URL,
    }


def _resolve_direct_dks_model_catalog_entry(requested_model: str, model_cache_dir: Path) -> Tuple[str, Dict[str, str], Optional[Path], List[str], str]:
    requested = str(requested_model or "").strip()
    if requested and requested != DIRECT_DKS_MODEL_ALIAS and requested != DIRECT_DKS_MODEL_FILENAME:
        return requested, {}, None, [], "unsupported_requested_model"

    resolved_default = DIRECT_DKS_MODEL_FILENAME
    checked_paths: List[str] = []
    candidate_paths: List[Path] = []
    runtime_checks = _runtime_download_checks_path(model_cache_dir)
    candidate_paths.append(runtime_checks)
    repo_checks = _find_repo_download_checks_path()
    if repo_checks:
        candidate_paths.append(repo_checks)

    seen: Set[str] = set()
    for path in candidate_paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        checked_paths.append(key + (" [exists]" if path.exists() else " [missing]"))
        if not path.exists():
            continue
        try:
            data = _read_json_file(path)
        except Exception:
            continue
        other_network = data.get("other_network_list_new", {}) or {}
        if not isinstance(other_network, dict):
            continue
        entry = other_network.get(DIRECT_DKS_MODEL_ENTRY_NAME, {}) or {}
        if not isinstance(entry, dict):
            continue
        # A consumed entry is used only when it can express the pair it is consumed as: non-blank
        # names to non-blank strings. A present entry that cannot is named as a condition instead of
        # being stringified or silently filtered. Genuinely empty `{}` keeps its own answer. Mirrored
        # at the helper's consumption point because neither module can import the other.
        if not entry:
            return resolved_default, {}, path, checked_paths, "catalog_entry_empty"
        if not all(
            isinstance(key, str) and bool(key.strip()) and isinstance(value, str) and bool(value.strip())
            for key, value in entry.items()
        ):
            return resolved_default, {}, path, checked_paths, "catalog_entry_unusable"
        return resolved_default, dict(entry), path, checked_paths, "ok"

    fallback_assets = _builtin_direct_dks_asset_map()
    return resolved_default, fallback_assets, None, checked_paths, "builtin_fallback"


def _catalog_has_required_audio_separator_sections(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    return all(
        isinstance(data.get(section_name), dict)
        for section_name in AUDIO_SEPARATOR_REQUIRED_CATALOG_SECTIONS
    )


def _open_url(url: str, timeout: int):
    """urlopen that also accepts the bundled root certificates.

    A fresh Windows, or a Python built without the system store, can miss the
    root of a download host; verification itself stays on."""
    try:
        return urllib.request.urlopen(url, timeout=timeout)
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
        context = ssl.create_default_context()
        for name in ("certifi", "pip._vendor.certifi"):
            try:
                context.load_verify_locations(cafile=importlib.import_module(name).where())
                break
            except Exception:
                continue
        return urllib.request.urlopen(url, timeout=timeout, context=context)


def _fetch_authoritative_audio_separator_catalog(timeout: int = 120) -> Dict[str, Any]:
    # Same URL, same "just fetch the JSON" approach audio-separator's own
    # list_supported_model_files() uses -- not a STEMwerk-invented source.
    with _open_url(AUDIO_SEPARATOR_CANONICAL_DOWNLOAD_CHECKS_URL, timeout) as response:
        payload = response.read()
    return json.loads(payload.decode("utf-8"))


def _ensure_runtime_download_checks_has_drumsep(model_cache_dir: Path, entry_name: str, entry_payload: Dict[str, str], source_checks_path: Optional[Path]) -> Tuple[bool, str]:
    checks_path = model_cache_dir / "download_checks.json"

    checks_data: Optional[Dict[str, Any]] = None
    loaded_from_runtime_file = False
    try:
        if checks_path.exists():
            candidate = _read_json_file(checks_path)
            if _catalog_has_required_audio_separator_sections(candidate):
                checks_data = candidate
                loaded_from_runtime_file = True
        if checks_data is None and source_checks_path and source_checks_path.exists():
            candidate = _read_json_file(source_checks_path)
            if _catalog_has_required_audio_separator_sections(candidate):
                checks_data = candidate
    except Exception as exc:
        return False, f"download_checks_read_failed:{exc}"

    if checks_data is None:
        # Neither the runtime cache nor a bundled/dev-repo snapshot has a
        # complete catalog. Fabricating the missing sections as empty dicts
        # would stop audio-separator's own KeyError, but since it never
        # re-fetches its real catalog once a file already exists here, that
        # silently makes every model in those sections (e.g. Normal Stems'
        # htdemucs) permanently unresolvable, even once its weights are on
        # disk. Obtain the real catalog instead, the same way
        # audio-separator's own list_supported_model_files() does.
        try:
            fetched = _fetch_authoritative_audio_separator_catalog()
        except Exception as exc:
            return False, f"authoritative_catalog_fetch_failed:{exc}"
        if not _catalog_has_required_audio_separator_sections(fetched):
            return False, "authoritative_catalog_incomplete"
        checks_data = fetched

    normalized_sources = _normalize_direct_dks_asset_map(entry_payload)
    yaml_filename = _direct_dks_yaml_filename(normalized_sources)
    if not yaml_filename:
        return False, "drumsep_yaml_filename_missing"

    changed = not loaded_from_runtime_file

    mdx23c = checks_data.setdefault("mdx23c_download_list", {})
    if not isinstance(mdx23c, dict):
        return False, "mdx23c_download_list_invalid"
    runtime_entry = {DIRECT_DKS_MODEL_FILENAME: yaml_filename}
    current = mdx23c.get(entry_name)
    if current != runtime_entry:
        mdx23c[entry_name] = dict(runtime_entry)
        changed = True

    other_network = checks_data.setdefault("other_network_list_new", {})
    if not isinstance(other_network, dict):
        return False, "other_network_list_new_invalid"
    current_sources = other_network.get(entry_name)
    if current_sources != normalized_sources:
        other_network[entry_name] = dict(normalized_sources)
        changed = True

    if changed:
        try:
            checks_path.parent.mkdir(parents=True, exist_ok=True)
            checks_path.write_text(json.dumps(checks_data, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
        except Exception as exc:
            return False, f"download_checks_write_failed:{exc}"
    return True, str(checks_path)


def _preferred_direct_dks_asset_url(filename: str, url: str) -> str:
    normalized_filename = str(filename or "").strip()
    normalized_url = str(url or "").strip()
    if normalized_filename == DIRECT_DKS_MODEL_FILENAME and normalized_url == DIRECT_DKS_MODEL_DEAD_CKPT_URL:
        return DIRECT_DKS_MODEL_MIRROR_CKPT_URL
    return normalized_url


def _normalize_direct_dks_asset_map(asset_map: Dict[str, str]) -> Dict[str, str]:
    normalized: Dict[str, str] = {}
    for filename, url in (asset_map or {}).items():
        normalized[str(filename)] = _preferred_direct_dks_asset_url(str(filename), str(url))
    return normalized


def _direct_dks_yaml_filename(asset_map: Dict[str, str]) -> str:
    for filename in asset_map:
        if str(filename).lower().endswith(".yaml"):
            return str(filename)
    return ""


def _expected_direct_dks_sha256(filename: str) -> Optional[str]:
    """The pin this caller judges a filename by, or None when no identity owns it.

    Authoritative core-registry validation always executes first, regardless of whether the filename
    belongs to the managed DrumSep pair or an arbitrary asset map entry. Only after registry
    completeness and pin integrity succeed are managed pins read from this caller's table (which
    preserves the six accepted DrumSep fixture overrides without bypassing registry validation). A
    registry-owned member with an uncheckable pin returns an empty string so callers classify it as
    ``unpinned`` rather than ``unowned``.
    """
    name = str(filename)
    catalog = _load_plus_model_catalog()
    catalog.validate_registry()
    if name in DIRECT_DKS_DECLARED_FILENAMES:
        return DIRECT_DKS_MODEL_EXPECTED_SHA256.get(name)
    owned, sha256, checkable = catalog.asset_pin_info(name)
    if not owned:
        return None
    if not checkable:
        return ""
    return sha256


# A pin this caller can judge is a lowercase 64-hex SHA-256, the same rule
# stemwerk_model_catalog._pin_is_checkable applies to a declared asset. It is
# mirrored here because this caller's table carries pins without the size half,
# and the two must answer the same file the same way; the test suite asserts
# that agreement rather than relying on the comment.
_CHECKABLE_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")


class _DirectDksPinValidation(NamedTuple):
    ok: bool
    expected_by_file: Dict[str, Optional[str]]
    failed_file: str
    reason: str


def _validate_direct_dks_registry_pins(
    asset_map: Dict[str, str],
    *,
    reject_unpinned: bool = True,
) -> _DirectDksPinValidation:
    """Unconditionally validate the authoritative core registry and every pin in asset_map
    before any download_checks write, directory creation, or network acquisition."""
    first_file = next(iter(asset_map), DIRECT_DKS_MODEL_FILENAME)
    try:
        catalog = _load_plus_model_catalog()
        catalog.validate_registry()
    except Exception as exc:
        detail = str(exc).strip() or type(exc).__name__
        return _DirectDksPinValidation(False, {}, str(first_file), f"registry_unreadable:{detail}")
    expected_by_file: Dict[str, Optional[str]] = {}
    for filename in asset_map:
        try:
            expected = _expected_direct_dks_sha256(filename)
        except Exception as exc:
            detail = str(exc).strip() or type(exc).__name__
            return _DirectDksPinValidation(False, {}, str(filename), f"registry_unreadable:{detail}")
        if reject_unpinned and expected is not None and not _CHECKABLE_SHA256_RE.fullmatch(str(expected)):
            return _DirectDksPinValidation(False, {}, str(filename), "unpinned")
        expected_by_file[filename] = expected
    return _DirectDksPinValidation(True, expected_by_file, "", "")


def _direct_dks_asset_outcome(detail: str) -> str:
    """The outcome word of an answer: everything before the detail that follows it."""
    return str(detail).split(":", 1)[0]


def _direct_dks_asset_hash_ok(target: Path, filename: str) -> Tuple[bool, str]:
    """Verify target's content against the pinned expected SHA-256 for filename.

    The answer is one of L3's outcomes as the outcome word, with the established integrity detail kept after it
    for ``invalid``, so the readiness detail the worker returns can name the condition it found. Presence is
    answered before the pin, in L3's order. A table entry that is not a checkable pin is ``unpinned`` and is
    never reported verified: this caller cannot judge such a member, and that pin has to be repaired at its
    source. A filename for which neither this caller's declared pair nor the merged registry declares a pin is
    ``unowned``: it is not judged, not removed and not required by readiness, which is the contract's answer for
    an unowned file. A pass is reserved for content that matches a checkable pin."""
    if not target.exists():
        return False, "missing"
    try:
        expected = _expected_direct_dks_sha256(filename)
    except Exception as exc:
        detail = str(exc).strip() or type(exc).__name__
        return False, f"registry_unreadable:{detail}"
    if expected is None:
        return True, "unowned"
    if not _CHECKABLE_SHA256_RE.match(str(expected)):
        return False, "unpinned"
    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    if actual != expected:
        return False, f"invalid:{DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON}:{filename}:expected={expected}:actual={actual}"
    return True, "ok"


def _judge_direct_dks_asset(target: Path, ok: bool, detail: str) -> bool:
    """Apply the single removal decision for one asset answer.

    A removal decision requires a pin that can be judged: only a content mismatch against a checkable pin
    is deleted here, so it can never be silently reused as a valid cache hit -- the caller re-downloads it
    instead. A member whose pin cannot be judged, such as an ``unpinned`` one, is preserved byte-identical.
    """
    if ok:
        return True
    if _direct_dks_asset_outcome(detail) == "invalid":
        print(f"drumsep_cache_integrity_failed target={target} detail={detail}", file=sys.stderr)
        try:
            target.unlink()
        except OSError:
            pass
    return False


def _evict_direct_dks_asset_if_hash_mismatched(target: Path, filename: str) -> bool:
    """Return True when target is present and this caller can accept it: content matches a checkable pin, or
    the filename is outside the table's scope. A present-but-mismatched file against a checkable pin is
    deleted here so it can never be silently reused as a valid cache hit -- the caller re-downloads it.
    """
    if not target.exists():
        return False
    return _judge_direct_dks_asset(target, *_direct_dks_asset_hash_ok(target, filename))


def _direct_dks_assets_ready(model_cache_dir: Path, asset_map: Dict[str, str]) -> Tuple[bool, List[str]]:
    """Fail closed on every answer that is not a pass.

    Each entry names the condition found, so the detail the worker returns can distinguish a member whose pin
    must be repaired at its source from a genuinely absent one, instead of listing both as the same thing.
    An ``unowned`` answer is not a pass on the asset, but the contract's answer for an unowned file is to
    ignore it: it is named on stderr for the log and support bundle, contributes nothing to readiness, and is
    never removed. Nothing is removed by a decision that cannot be made."""
    unready: List[str] = []
    for filename in asset_map:
        target = model_cache_dir / str(filename)
        ok, detail = _direct_dks_asset_hash_ok(target, str(filename))
        if detail == "unowned":
            print(f"drumsep_unowned_asset={target}", file=sys.stderr)
            continue
        if not _judge_direct_dks_asset(target, ok, detail):
            unready.append(f"{target}:{detail}")
    return len(unready) == 0, unready


def _validate_direct_dks_yaml(asset_map: Dict[str, str], model_cache_dir: Path, model_name: str) -> Tuple[bool, str]:
    yaml_name = _direct_dks_yaml_filename(asset_map)
    if not yaml_name:
        return False, "yaml_path_missing"
    yaml_path = model_cache_dir / yaml_name
    yaml_source = str(asset_map.get(yaml_name) or "")
    ckpt_path = model_cache_dir / DIRECT_DKS_MODEL_FILENAME
    ckpt_source = str(asset_map.get(DIRECT_DKS_MODEL_FILENAME) or "")
    print(f"model_id={model_name}", file=sys.stderr)
    print(f"yaml_path={yaml_path}", file=sys.stderr)
    print(f"yaml_source={yaml_source or 'unknown'}", file=sys.stderr)
    print(f"ckpt_path={ckpt_path}", file=sys.stderr)
    print(f"ckpt_source={ckpt_source or 'unknown'}", file=sys.stderr)
    print("expected_schema=audio,model,training", file=sys.stderr)
    try:
        data = yaml.load(yaml_path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)
    except Exception as exc:
        return False, f"yaml_load_failed:path={yaml_path}:source={yaml_source}:{type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return False, f"yaml_schema_invalid:path={yaml_path}:top_level_type={type(data).__name__}"
    top_keys = sorted(str(key) for key in data.keys())
    print(f"yaml_top_level_keys={','.join(top_keys)}", file=sys.stderr)
    if "model" not in data:
        return False, (
            f"yaml_schema_invalid:path={yaml_path}:source={yaml_source}:"
            f"top_level_keys={','.join(top_keys)}:missing=model"
        )
    if "audio" not in data or "training" not in data:
        return False, (
            f"yaml_schema_invalid:path={yaml_path}:source={yaml_source}:"
            f"top_level_keys={','.join(top_keys)}:missing=audio_or_training"
        )
    model_section = data.get("model")
    if not isinstance(model_section, dict):
        return False, f"yaml_schema_invalid:path={yaml_path}:model_type={type(model_section).__name__}"
    return True, "ok"


def _normalize_direct_dks_stem_name(value: Any) -> str:
    text = str(value or "").strip().lower().replace("_", "").replace("-", "").replace(" ", "")
    if text in {"kick", "snare", "toms", "ride", "crash"}:
        return text
    if text in {"tom", "tomsdrums"}:
        return "toms"
    if text in {"hh", "hihat", "hihats"}:
        return "hihat"
    return text


def _load_direct_dks_yaml_metadata(asset_map: Dict[str, str], model_cache_dir: Path) -> Dict[str, Any]:
    yaml_name = _direct_dks_yaml_filename(asset_map)
    yaml_path = model_cache_dir / yaml_name if yaml_name else model_cache_dir
    payload: Dict[str, Any] = {
        "yaml_path": str(yaml_path) if yaml_name else "",
        "yaml_source": str(asset_map.get(yaml_name) or "") if yaml_name else "",
        "yaml_top_level_keys": [],
        "yaml_training_instruments": [],
        "yaml_target_instrument": "",
    }
    if not yaml_name or not yaml_path.exists():
        return payload
    try:
        data = yaml.load(yaml_path.read_text(encoding="utf-8"), Loader=yaml.FullLoader)
    except Exception:
        return payload
    if not isinstance(data, dict):
        return payload
    payload["yaml_top_level_keys"] = sorted(str(key) for key in data.keys())
    training = data.get("training")
    if isinstance(training, dict):
        instruments = training.get("instruments")
        if isinstance(instruments, list):
            payload["yaml_training_instruments"] = [str(item) for item in instruments if str(item).strip()]
        target = str(training.get("target_instrument") or "").strip()
        if target:
            payload["yaml_target_instrument"] = target
    return payload


def _direct_dks_backend_limit_payload(
    runtime_info: Optional[Dict[str, Any]],
    model_name: str,
    model_meta: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    info = runtime_info if isinstance(runtime_info, dict) else {}
    versions = info.get("versions") if isinstance(info.get("versions"), dict) else {}
    audio_separator_version = str(versions.get("audio-separator") or "").strip()
    if audio_separator_version != "0.23.0":
        return None

    training_instruments = model_meta.get("yaml_training_instruments")
    if not isinstance(training_instruments, list):
        training_instruments = []
    normalized = {_normalize_direct_dks_stem_name(item) for item in training_instruments if str(item).strip()}
    if not set(DIRECT_DKS_EXPECTED_STEMS).issubset(normalized):
        return None

    return {
        "audio_separator_version": audio_separator_version,
        "model_id": str(model_name or ""),
        "yaml_path": str(model_meta.get("yaml_path") or ""),
        "yaml_source": str(model_meta.get("yaml_source") or ""),
        "yaml_top_level_keys": list(model_meta.get("yaml_top_level_keys") or []),
        "yaml_training_instruments": list(training_instruments),
        "yaml_target_instrument": str(model_meta.get("yaml_target_instrument") or ""),
        "expected_stems": list(DIRECT_DKS_EXPECTED_STEMS),
        "found_stems": ["kick", "snare"],
        "found_files": [],
        "output_validation_reason": DRUMSEP_RUNTIME_LIMIT_REASON,
    }


def _format_direct_dks_backend_limit_detail(payload: Dict[str, Any]) -> str:
    detail_parts = [
        f"model_id={payload.get('model_id') or ''}",
        f"audio_separator_version={payload.get('audio_separator_version') or ''}",
        f"expected_stems={','.join(str(item) for item in payload.get('expected_stems') or [])}",
        f"found_stems={','.join(str(item) for item in payload.get('found_stems') or [])}",
        f"found_files={','.join(str(item) for item in payload.get('found_files') or [])}",
        f"yaml_path={payload.get('yaml_path') or ''}",
        f"yaml_source={payload.get('yaml_source') or ''}",
        f"yaml_top_level_keys={','.join(str(item) for item in payload.get('yaml_top_level_keys') or [])}",
        f"yaml_training_instruments={','.join(str(item) for item in payload.get('yaml_training_instruments') or [])}",
        f"yaml_target_instrument={payload.get('yaml_target_instrument') or ''}",
        f"output_validation_reason={payload.get('output_validation_reason') or ''}",
    ]
    return " | ".join(detail_parts)


def _download_direct_dks_assets(model_cache_dir: Path, asset_map: Dict[str, str]) -> Tuple[bool, str]:
    # Resolve every required registry pin upfront before touching directories or the network so an
    # unreadable, incomplete, or unpinned registry fails closed with zero acquisition side effects.
    validation = _validate_direct_dks_registry_pins(asset_map, reject_unpinned=True)
    if not validation.ok:
        if validation.reason.startswith("registry_unreadable:"):
            return False, f"registry_unreadable:{validation.failed_file}:{validation.reason.split(':', 1)[1]}"
        return False, f"{validation.reason}:{validation.failed_file}"
    expected_by_file = validation.expected_by_file
    for filename, url in asset_map.items():
        target = model_cache_dir / filename
        if _evict_direct_dks_asset_if_hash_mismatched(target, str(filename)):
            print(f"drumsep_cache_target={target}", file=sys.stderr)
            print("drumsep_cache_status=exists", file=sys.stderr)
            continue
        if not url:
            return False, f"asset_url_missing:{filename}:target={target}"
        print(f"drumsep_cache_target={target}", file=sys.stderr)
        print(f"drumsep_cache_source={url}", file=sys.stderr)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with _open_url(url, 120) as response:
                data = response.read()
            digest = hashlib.sha256(data).hexdigest()
            expected = expected_by_file[filename]
            if expected is not None and digest != expected:
                print(
                    f"drumsep_cache_error={filename}|{url}|{DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON}: "
                    f"expected={expected} actual={digest}",
                    file=sys.stderr,
                )
                return False, (
                    f"{DRUMSEP_ASSET_INTEGRITY_MISMATCH_REASON}:{filename}:"
                    f"expected={expected}:actual={digest}:source={url}"
                )
            tmp = target.with_suffix(target.suffix + ".part")
            tmp.write_bytes(data)
            tmp.replace(target)
            print(f"drumsep_cache_sha256={digest}", file=sys.stderr)
            print(f"drumsep_cache_asset={target}", file=sys.stderr)
        except Exception as exc:
            print(f"drumsep_cache_error={filename}|{url}|{type(exc).__name__}: {exc}", file=sys.stderr)
            return False, f"asset_download_failed:{filename}:target={target}:source={url}:{type(exc).__name__}: {exc}"
    return True, "ok"


def _direct_dks_preflight_check(
    model_name: str,
    model_cache_dir: Path,
    runtime_info: Optional[Dict[str, Any]] = None,
    allow_six_stem_helper: bool = False,
    allow_downloads: bool = True,
) -> Tuple[bool, str, str, Optional[str]]:
    # Force an explicit model-catalog lookup before normal workflow setup.
    # This prevents delayed failure in sep.separate()/load_model for known
    # unresolved DrumSep model names.
    requested_model = str(model_name or "").strip()
    resolved_model, asset_map, source_path, checked_paths, lookup_status = _resolve_direct_dks_model_catalog_entry(
        requested_model,
        model_cache_dir,
    )
    if checked_paths:
        print("catalog_paths_checked=" + " | ".join(checked_paths), file=sys.stderr)
    print(f"catalog_lookup_status={lookup_status}", file=sys.stderr)
    if not asset_map:
        return False, requested_model, resolved_model, lookup_status
    for filename, source_url in asset_map.items():
        print(f"drumsep_catalog_asset={filename}|{source_url}", file=sys.stderr)
    asset_map = _normalize_direct_dks_asset_map(asset_map)
    if str(os.environ.get("STEMWERK_PROCESSING_MAY_DOWNLOAD", "")).strip().lower() in {"0", "false", "no"}:
        allow_downloads = False
    print(f"processing_may_download={'yes' if allow_downloads else 'no'}", file=sys.stderr)
    validation = _validate_direct_dks_registry_pins(asset_map, reject_unpinned=allow_downloads)
    if not validation.ok:
        if not allow_downloads:
            return (
                False,
                requested_model,
                resolved_model,
                f"processing_download_blocked:asset_ready_check_failed:{model_cache_dir / validation.failed_file}:{validation.reason}",
            )
        if validation.reason.startswith("registry_unreadable:"):
            return (
                False,
                requested_model,
                resolved_model,
                f"registry_unreadable:{validation.failed_file}:{validation.reason.split(':', 1)[1]}",
            )
        return False, requested_model, resolved_model, f"{validation.reason}:{validation.failed_file}"
    if allow_downloads:
        ok, check_detail = _ensure_runtime_download_checks_has_drumsep(
            model_cache_dir,
            DIRECT_DKS_MODEL_ENTRY_NAME,
            asset_map,
            source_path,
        )
        if not ok:
            return False, requested_model, resolved_model, check_detail
    print(f"requested_model={requested_model}", file=sys.stderr)
    print(f"resolved_model={resolved_model}", file=sys.stderr)
    print(f"catalog_source={source_path if source_path else 'none'}", file=sys.stderr)
    ready, missing_targets = _direct_dks_assets_ready(model_cache_dir, asset_map)
    if not ready:
        detail = "asset_ready_check_failed:" + "|".join(missing_targets)
        if not allow_downloads:
            return False, requested_model, resolved_model, "processing_download_blocked:" + detail
        dl_ok, dl_detail = _download_direct_dks_assets(model_cache_dir, asset_map)
        if not dl_ok:
            return False, requested_model, resolved_model, dl_detail
        ready, missing_targets = _direct_dks_assets_ready(model_cache_dir, asset_map)
        if not ready:
            return False, requested_model, resolved_model, "asset_ready_check_failed:" + "|".join(missing_targets)
    yaml_ok, yaml_detail = _validate_direct_dks_yaml(asset_map, model_cache_dir, requested_model or resolved_model)
    if not yaml_ok:
        return False, requested_model, resolved_model, yaml_detail
    model_meta = _load_direct_dks_yaml_metadata(asset_map, model_cache_dir)
    skip_backend_limit = (
        allow_six_stem_helper
        and requested_model == DIRECT_DKS_MODEL_ALIAS
        and resolved_model == DIRECT_DKS_MODEL_FILENAME
    )
    backend_limit = None
    if not skip_backend_limit:
        backend_limit = _direct_dks_backend_limit_payload(runtime_info, resolved_model or requested_model, model_meta)
    if backend_limit:
        return False, requested_model, resolved_model, "backend_limited:" + _format_direct_dks_backend_limit_detail(backend_limit)
    print("drumsep_model_files_ready=yes", file=sys.stderr)
    return True, requested_model, resolved_model, None


def _apply_mps_experimental_policy(
    requested_device: str, resolved_device: str, model_name: str
) -> str:
    if resolved_device != "mps":
        return resolved_device
    if not (_is_darwin_arm64() and _is_demucs_model(model_name)):
        return resolved_device
    print(f"STEMWERK_DIAG requested_device={requested_device}", file=sys.stderr)
    print("STEMWERK_DIAG effective_device=mps", file=sys.stderr)
    print("STEMWERK_DIAG mps_experimental=yes", file=sys.stderr)
    print(f"STEMWERK_DIAG mps_segment_size={MPS_DEMUCS_SEGMENT_SIZE}", file=sys.stderr)
    print(f"STEMWERK_DIAG mps_segment_policy={MPS_SEGMENT_POLICY}", file=sys.stderr)
    print(f"STEMWERK_DIAG mps_model={model_name}", file=sys.stderr)
    print("STEMWERK_DIAG mps_fallback_used=no", file=sys.stderr)
    print("STEMWERK_DIAG mps_fallback_reason=none", file=sys.stderr)
    return resolved_device


def _require_core() -> None:
    global StemSeparator, get_available_devices, select_device, core_devices, stemwerk_core_file, _core_loaded
    _disable_onnxruntime_telemetry()
    if _core_loaded:
        return
    try:
        _prefer_vendored_stemwerk_core()
        import stemwerk_core as _stemwerk_core
        from stemwerk_core import StemSeparator as _StemSeparator
        from stemwerk_core import get_available_devices as _get_available_devices
        from stemwerk_core import select_device as _select_device
        from stemwerk_core import devices as _core_devices
    except Exception as exc:
        raise ModuleNotFoundError(
            "stemwerk_core is required for this operation. Install with: pip install stemwerk-core"
        ) from exc

    StemSeparator = _StemSeparator
    get_available_devices = lambda: _with_backend_names(_get_available_devices())
    select_device = lambda device="auto": _with_backend_name(*_select_device(device))
    core_devices = _core_devices
    stemwerk_core_file = getattr(_stemwerk_core, "__file__", None)
    _core_loaded = True


def _with_backend_names(devices):
    """Name DirectML cards as the backend does.

    The core takes the names from the list of Windows by position. A card that is switched off is
    still in that list, so another card got its name.
    """
    rows = [row for row in devices if str(row.get("id", "")).startswith("directml")]
    if rows:
        try:
            names = core_devices.directml_adapters()
        except Exception:
            names = []
        for row in rows:
            index = int(str(row["id"]).partition(":")[2] or 0)
            if index < len(names) and names[index]:
                row["name"] = names[index]
    return devices


def _with_backend_name(device_id, name):
    if not str(device_id).startswith("directml"):
        return device_id, name
    return device_id, _with_backend_names([{"id": device_id, "name": name}])[0]["name"]


def _live_cards() -> List[Tuple[str, str, str]]:
    """(device id, name, identity) of every graphics card this Python sees at this moment.

    The identity follows the card, not its number: the UUID where the driver gives one. Without it
    the name has to do, together with the number of cards of that name, so that one of two equal
    cards is no longer recognized when the other one is gone.
    """
    found = []  # id, name, uuid, place on the bus
    try:
        import torch

        for index in range(torch.cuda.device_count() if torch.cuda.is_available() else 0):
            props = torch.cuda.get_device_properties(index)
            uuid = re.sub(r"[^0-9a-f]", "", str(getattr(props, "uuid", "") or "").lower())
            place = [getattr(props, key, None) for key in ("pci_domain_id", "pci_bus_id", "pci_device_id")]
            found.append((f"cuda:{index}", str(props.name), uuid if uuid.strip("0") else "",
                          "" if None in place else repr(place)))
    except Exception as exc:
        print(f"STEMWERK_DIAG live_cards_cuda_error={type(exc).__name__}:{exc}", file=sys.stderr)
    try:
        names = core_devices.directml_adapters()
    except Exception:
        names = []  # no torch-directml: every system but Windows with AMD
    found.extend((f"directml:{index}" if len(names) > 1 else "directml", name, "", "")
                 for index, name in enumerate(names))

    def digest(value: str, length: int = 16) -> str:
        return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:length]

    cards = []
    for index, (device_id, name, uuid, place) in enumerate(found):
        kind = device_id.partition(":")[0]
        if uuid and sum(row[2] == uuid for row in found) == 1:
            identity = "u" + digest(f"{kind}|{uuid}|{name}")
        else:
            same = [row for row in found if row[1] == name and row[0].partition(":")[0] == kind]
            which = digest(place, 8) if len(same) > 1 and place else str(same.index(found[index]))
            identity = f"n{digest(f'{kind}|{name}')}.{len(same)}.{which}"
        cards.append((device_id, name, identity))
    return cards


def _card_name(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def _find_chosen_card(device: str, identity: str, cards: List[Tuple[str, str, str]]) -> Optional[str]:
    """The present number of the card that REAPER passed as "number=identity"; None when it is gone.

    "m" is followed by the name in hexadecimal, for a card that only the Kit Split runtime lists.
    """
    kind = device.partition(":")[0]
    rows = [row for row in cards if row[0].partition(":")[0] == kind]
    if identity.startswith("m"):
        try:
            name = _card_name(bytes.fromhex(identity[1:]).decode("utf-8", "replace"))
        except ValueError:
            return None
        rows = [row for row in rows if _card_name(row[1]) == name]
    else:
        rows = [row for row in rows if row[2] == identity]
    return rows[0][0] if len(rows) == 1 else None


class _TeeTextIO:
    def __init__(self, *streams):
        self._streams = [s for s in streams if s is not None]

    def write(self, s):
        for st in self._streams:
            try:
                st.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self):
        for st in self._streams:
            try:
                st.flush()
            except Exception:
                pass


_progress_file = None
_phase_file = None


def _windows_no_window_kwargs() -> Dict[str, int]:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


@contextmanager
def _working_directory(path: Path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def _resolve_stem_path(output_dir: Path, stem_path: Path | str) -> Path:
    path = Path(stem_path)
    if path.is_absolute():
        return path
    return output_dir / path


def _stream_targets_path(stream, path: Path) -> bool:
    """True when the stream's own descriptor already writes to this file.

    The POSIX launcher redirects the process's stdout/stderr straight into
    stdout.txt/separation_log.txt. Opening a second independent handle to the
    same file then gives two writers with separate offsets, and any direct
    print() that bypasses emit_progress desynchronizes them into a weave of
    concatenated and truncated PROGRESS records. In that setup the original
    stream is the single writer and no duplicate handle is opened.
    """
    try:
        target = os.stat(path)
        current = os.fstat(stream.fileno())
    except (OSError, AttributeError, ValueError):
        return False
    return (target.st_dev, target.st_ino) == (current.st_dev, current.st_ino)


def _setup_reaper_io(output_dir: Optional[str]):
    """If output_dir is set, write progress/log markers into that folder."""
    global _phase_file, _progress_file
    if not output_dir:
        return None

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stdout_path = out / "stdout.txt"
    stderr_path = out / "separation_log.txt"
    phase_path = out / "phase_events.jsonl"

    if _stream_targets_path(sys.stdout, stdout_path):
        # stdout already is stdout.txt: emit_progress writes it once.
        stdout_f = None
    else:
        stdout_f = open(stdout_path, "w", encoding="utf-8", buffering=1)
    _progress_file = stdout_f
    _phase_file = open(phase_path, "w", encoding="utf-8", buffering=1)

    if not _stream_targets_path(sys.stderr, stderr_path):
        stderr_f = open(stderr_path, "w", encoding="utf-8", buffering=1)
        sys.stderr = _TeeTextIO(sys.stderr, stderr_f)

    # done.txt / exit_code.txt are owned by the async launcher wrapper.
    # Writing done.txt here can race with exit_code emission and cause
    # diagnostics persistence to snapshot before exit_code.txt exists.
    return None


def _write_worker_context(output_dir: Optional[str]) -> None:
    """Persist the run/job identity this process was launched with, so
    support-bundle diagnostics can read exact structured identity instead of
    inferring it from directory names/timestamps. Purely additive evidence:
    never read back by this process, never affects processing/output.
    """
    if not output_dir:
        return
    run_id = os.environ.get("STEMWERK_RUN_ID", "")
    job_id = os.environ.get("STEMWERK_JOB_ID", "")
    if not run_id and not job_id:
        return
    payload = {
        "schema": 1,
        "run_id": run_id,
        "job_id": job_id,
        "run_dir_name": os.environ.get("STEMWERK_RUN_DIR_NAME", ""),
        "started_utc": os.environ.get("STEMWERK_RUN_STARTED_UTC", ""),
    }
    try:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "worker_context.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except Exception:
        pass


def _read_simple_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return values
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"')
        if key:
            values[key] = value
    return values


def _runtime_base_candidates() -> List[Path]:
    candidates: List[Path] = []
    seen: Set[str] = set()

    def add(path_value: Optional[Path | str]) -> None:
        if not path_value:
            return
        try:
            path = Path(path_value).expanduser()
        except Exception:
            return
        key = str(path).lower()
        if key in seen:
            return
        seen.add(key)
        candidates.append(path)

    env_runtime_base = os.environ.get("STEMWERK_RUNTIME_BASE", "").strip()
    if env_runtime_base:
        add(env_runtime_base)

    if _is_windows_runtime():
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            add(Path(local_appdata) / "STEMwerk")
    elif sys.platform == "darwin":
        add(Path.home() / "Library" / "Application Support" / "STEMwerk")
    else:
        xdg_data_home = os.environ.get("XDG_DATA_HOME")
        if xdg_data_home:
            add(Path(xdg_data_home) / "STEMwerk")
        add(Path.home() / ".local" / "share" / "STEMwerk")

    return candidates


def _drumsep_runtime_python_path(runtime_base: Optional[Path] = None) -> Path:
    base = runtime_base or (_runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk")
    runtime_dir = base / DRUMSEP_RUNTIME_DIRNAME
    if _is_windows_runtime():
        return runtime_dir / "Scripts" / "python.exe"
    return runtime_dir / "bin" / "python"


def _main_runtime_python_path(runtime_base: Optional[Path] = None) -> Path:
    base = runtime_base or (_runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk")
    runtime_dir = base / ".venv"
    if _is_windows_runtime():
        return runtime_dir / "Scripts" / "python.exe"
    return runtime_dir / "bin" / "python"


def _drumsep_rocm_runtime_python_path(runtime_base: Optional[Path] = None) -> Path:
    base = runtime_base or (_runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk")
    runtime_dir = base / DRUMSEP_RUNTIME_ROCM_DIRNAME
    if _is_windows_runtime():
        return runtime_dir / "Scripts" / "python.exe"
    return runtime_dir / "bin" / "python"


def _drumsep_cuda_runtime_python_path(runtime_base: Optional[Path] = None) -> Path:
    base = runtime_base or (_runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk")
    runtime_dir = base / DRUMSEP_RUNTIME_CUDA_DIRNAME
    if _is_windows_runtime():
        return runtime_dir / "Scripts" / "python.exe"
    return runtime_dir / "bin" / "python"


def _drumsep_directml_runtime_python_path(runtime_base: Optional[Path] = None) -> Path:
    base = runtime_base or (_runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk")
    runtime_dir = base / DRUMSEP_RUNTIME_DIRECTML_DIRNAME
    if _is_windows_runtime():
        return runtime_dir / "Scripts" / "python.exe"
    return runtime_dir / "bin" / "python"


def _read_env_file(path: Path) -> Dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return {}
    result: Dict[str, str] = {}
    for raw_line in text.splitlines():
        line = str(raw_line or "").strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            result[key] = value.strip()
    return result


def _drumsep_runtime_state(runtime_base: Optional[Path] = None, kind: str = "cpu") -> Dict[str, str]:
    base = runtime_base or (_runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk")
    if kind == "rocm":
        state_name = "drumsep_runtime_rocm.env"
    elif kind == "cuda":
        state_name = "drumsep_runtime_cuda.env"
    elif kind == "directml":
        state_name = "drumsep_runtime_directml.env"
    else:
        state_name = "drumsep_runtime.env"
    return _read_env_file(base / "state" / state_name)


def _ready_to_go_state(runtime_base: Optional[Path] = None) -> Dict[str, str]:
    base = runtime_base or (_runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk")
    return _read_env_file(base / "state" / "ready_to_go.env")


def _macos_ready_drumsep_main_runtime_candidates(runtime_base: Optional[Path] = None) -> List[Path]:
    if not _is_darwin_arm64():
        return []
    ready = _ready_to_go_state(runtime_base)
    runtime_kind = str(ready.get("DRUMSEP_READY_RUNTIME") or "").strip().lower()
    runtime_status = str(ready.get("DRUMSEP_READY_RUNTIME_STATUS") or "").strip().lower()
    model_status = str(ready.get("DRUMSEP_READY_MODEL_STATUS") or "").strip().lower()
    main_status = str(ready.get("MAIN_RUNTIME_STATUS") or "").strip().lower()
    ready_status = str(ready.get("READY_TO_GO_STATUS") or "").strip().lower()
    if (
        runtime_kind in {"mps", "cpu"}
        and runtime_status == "ok"
        and model_status == "ok"
        and main_status == "ok"
        and ready_status == "ok"
    ):
        return [_main_runtime_python_path(runtime_base)]
    return []


def _drumsep_state_python_candidates(state: Dict[str, str], fallback: Path) -> List[Path]:
    candidates: List[Path] = []
    seen: Set[str] = set()

    def add(raw_value: Any) -> None:
        text = str(raw_value or "").strip()
        if not text:
            return
        try:
            path = Path(text).expanduser()
        except Exception:
            return
        key = str(path).lower()
        if key in seen:
            return
        seen.add(key)
        candidates.append(path)

    add(state.get("PYTHON_PATH"))
    add(state.get("VENV_PYTHON_PATH"))
    add(state.get("VENV_PYTHON"))
    add(fallback)
    return candidates


# Asking the DrumSep environment whether it works starts a second Python with PyTorch: 7 to 9 s before
# every Kit Split and Direct Kit on Windows. The answer is remembered after a run that succeeded, and
# asked again when the environment, a graphics card, its driver or STEMwerk itself has changed.
_DRUMSEP_CHECK_VERSION = "1"
_drumsep_checks_used: Dict[str, Dict[str, Any]] = {}


def _drumsep_check_file() -> Optional[Path]:
    bases = _runtime_base_candidates()
    return bases[0] / "state" / "drumsep_runtime_check.json" if bases else None


def _drumsep_check_identity(python_path: Path, needs: Dict[str, bool]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(entry name, everything the answer depends on), or None when something cannot be read."""
    if not _is_windows_runtime():
        return _drumsep_check_identity_nvidia_linux(python_path, needs)
    try:
        from stemwerk_core import separator

        cards = sorted({name for name, _memory in core_devices.dxgi_dedicated_memory()
                        if name != "Microsoft Basic Render Driver"})
        if not cards and any(needs.values()):
            return None
        drivers = {}
        for name in cards:
            try:
                drivers[name] = separator._windows_driver_version(name)
            except LookupError:  # a virtual or remote display
                drivers[name] = "unknown"
        environment = python_path.parent.parent
        packages = environment / "Lib" / "site-packages"
        stamps = {}
        for path in (python_path, environment / "pyvenv.cfg", packages, packages / "torch" / "version.py",
                     packages / "onnxruntime" / "__init__.py", packages / "audio_separator" / "__init__.py"):
            stat = path.stat()
            stamps[str(path)] = [stat.st_mtime_ns, 0 if path.is_dir() else stat.st_size]
        name = "|".join([str(python_path), *sorted(key for key, needed in needs.items() if needed)])
        return name, {
            "check": _DRUMSEP_CHECK_VERSION,
            "stemwerk": separator._stemwerk_version(),
            "windows": separator._windows_build(),
            "drivers": drivers,
            "stamps": stamps,
        }
    except Exception:
        return None


_NVIDIA_PROC = Path("/proc/driver/nvidia")


def _drumsep_check_identity_nvidia_linux(
        python_path: Path, needs: Dict[str, bool]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The same for Linux with NVIDIA, where the check took 6 s before every run. Other systems still ask."""
    if not sys.platform.startswith("linux") or needs.get("mps") or needs.get("directml"):
        return None
    try:
        from stemwerk_core import separator

        driver = (_NVIDIA_PROC / "version").read_text(encoding="utf-8", errors="replace")
        cards = sorted(line.split(":", 1)[1].strip() for path in (_NVIDIA_PROC / "gpus").glob("*/information")
                       for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                       if line.startswith("Model"))
        if not cards:
            return None
        environment = python_path.parent.parent
        (packages,) = (environment / "lib").glob("python3.*/site-packages")
        stamps = {}
        for path in (python_path, environment / "pyvenv.cfg", packages, packages / "torch" / "version.py",
                     packages / "onnxruntime" / "__init__.py", packages / "audio_separator" / "__init__.py"):
            stat = path.stat()
            stamps[str(path)] = [stat.st_mtime_ns, 0 if path.is_dir() else stat.st_size]
        name = "|".join([str(python_path), *sorted(key for key, needed in needs.items() if needed)])
        return name, {
            "check": _DRUMSEP_CHECK_VERSION,
            "stemwerk": separator._stemwerk_version(),
            "kernel": os.uname().release,
            "driver": driver,
            "cards": cards,
            "visible": os.environ.get("CUDA_VISIBLE_DEVICES", ""),
            "stamps": stamps,
        }
    except Exception:
        return None


def _read_drumsep_checks() -> Dict[str, Any]:
    try:
        entries = json.loads(_drumsep_check_file().read_text(encoding="utf-8"))["entries"]
        return entries if isinstance(entries, dict) else {}
    except Exception:
        return {}


def _settle_drumsep_checks(code: int) -> None:
    """Keep the answers behind a run that succeeded; after any other run they are asked again."""
    if not _drumsep_checks_used:
        return
    known = _read_drumsep_checks()
    entries = {key: value for key, value in known.items() if key not in _drumsep_checks_used}
    if code == 0:
        entries.update(_drumsep_checks_used)
    _drumsep_checks_used.clear()
    if entries == known:
        return
    temporary = None
    try:
        path = _drumsep_check_file()
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"schema": 1, "entries": entries}, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except Exception as exc:  # never a reason to fail the run: it is simply asked again
        print(f"drumsep_runtime_check_not_saved={type(exc).__name__}", file=sys.stderr)
        if temporary is not None:
            with contextlib.suppress(OSError):
                temporary.unlink()


def _probe_drumsep_runtime_candidates(
    candidates: List[Path],
    require_gpu: bool = False,
    require_mps: bool = False,
    require_cuda: bool = False,
    require_directml: bool = False,
) -> Tuple[Optional[Path], str, Dict[str, Any], List[Dict[str, Any]]]:
    attempts: List[Dict[str, Any]] = []
    first_broken_detail = ""
    for candidate in candidates:
        if require_directml:
            ok, detail, payload = _verify_drumsep_runtime(
                candidate,
                require_gpu=require_gpu,
                require_mps=require_mps,
                require_directml=True,
            )
        elif require_cuda:
            ok, detail, payload = _verify_drumsep_runtime(
                candidate,
                require_gpu=require_gpu,
                require_mps=require_mps,
                require_cuda=True,
            )
        elif require_mps:
            ok, detail, payload = _verify_drumsep_runtime(
                candidate,
                require_gpu=require_gpu,
                require_mps=True,
            )
        else:
            ok, detail, payload = _verify_drumsep_runtime(candidate, require_gpu=require_gpu)
        attempts.append({"python": str(candidate), "ok": bool(ok), "detail": str(detail)})
        if ok:
            return candidate, detail, payload, attempts
        if detail != "missing" and first_broken_detail == "":
            first_broken_detail = str(detail)
    return None, (first_broken_detail or "missing"), {}, attempts


def _verify_drumsep_runtime(
    python_path: Path,
    require_gpu: bool = False,
    require_mps: bool = False,
    require_cuda: bool = False,
    require_directml: bool = False,
) -> Tuple[bool, str, Dict[str, Any]]:
    identity = _drumsep_check_identity(python_path, {
        "gpu": require_gpu, "mps": require_mps, "cuda": require_cuda, "directml": require_directml})
    if identity is not None:
        known = _read_drumsep_checks().get(identity[0])
        if isinstance(known, dict) and known.get("facts") == identity[1] and isinstance(known.get("payload"), dict):
            print("drumsep_runtime_check=skipped_verified_earlier", file=sys.stderr)
            _drumsep_checks_used[identity[0]] = known
            return True, "verified_earlier", dict(known["payload"])
    ok, detail, payload = _ask_drumsep_runtime(
        python_path, require_gpu, require_mps, require_cuda, require_directml)
    if ok and identity is not None:
        _drumsep_checks_used[identity[0]] = {"facts": identity[1], "payload": payload}
    return ok, detail, payload


def _ask_drumsep_runtime(
    python_path: Path,
    require_gpu: bool = False,
    require_mps: bool = False,
    require_cuda: bool = False,
    require_directml: bool = False,
) -> Tuple[bool, str, Dict[str, Any]]:
    try:
        exists = python_path.exists()
    except Exception:
        exists = False
    if not exists:
        return False, "missing", {}
    if not os.access(str(python_path), os.X_OK):
        return False, "not_executable", {}

    verify_code = r"""
import importlib
import importlib.metadata as metadata
import json
import os
import sys

os.environ["ORT_DISABLE_TELEMETRY"] = "1"
required = ["audio_separator", "numpy", "torch", "onnx", "onnxruntime"]
optional = ["onnx2torch"]
versions = {}

for module_name in required:
    try:
        importlib.import_module(module_name)
    except Exception as exc:
        print(json.dumps({"ok": False, "module": module_name, "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)

for dist_name in ["audio-separator", "numpy", "torch", "onnx", "onnxruntime", "onnx2torch", "onnx2torch-py313"]:
    try:
        versions[dist_name] = metadata.version(dist_name)
    except Exception:
        versions[dist_name] = ""

for module_name in optional:
    try:
        importlib.import_module(module_name)
    except Exception as exc:
        versions[module_name + "_import_error"] = f"{type(exc).__name__}: {exc}"

device_names = []
torch_hip = ""
torch_cuda_available = False
mps_built = False
mps_available = False
directml_available = False
directml_device_count = 0
onnxruntime_providers = []
try:
    import torch
    torch_hip = str(getattr(torch.version, "hip", "") or "")
    torch_cuda_available = bool(torch.cuda.is_available())
    mps_backend = getattr(torch.backends, "mps", None)
    if mps_backend is not None:
        mps_built = bool(mps_backend.is_built())
        mps_available = bool(mps_backend.is_available())
    if torch_cuda_available:
        for idx in range(int(torch.cuda.device_count())):
            try:
                device_names.append(str(torch.cuda.get_device_name(idx)))
            except Exception:
                pass
except Exception:
    pass

try:
    import onnxruntime as ort
    onnxruntime_providers = [str(item) for item in (ort.get_available_providers() or [])]
except Exception:
    pass

try:
    import torch_directml
    directml_available = bool(torch_directml.is_available())
    directml_device_count = int(torch_directml.device_count())
except Exception:
    pass

print(json.dumps({
    "ok": True,
    "versions": versions,
    "torch_hip": torch_hip,
    "torch_cuda_available": torch_cuda_available,
    "device_names": device_names,
    "mps_built": mps_built,
    "mps_available": mps_available,
    "directml_available": directml_available,
    "directml_device_count": directml_device_count,
    "onnxruntime_providers": onnxruntime_providers,
}, sort_keys=True))
"""
    try:
        completed = subprocess.run(
            [str(python_path), "-c", verify_code],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=DRUMSEP_RUNTIME_VERIFY_TIMEOUT_SECONDS,
            env=_clean_env(),
            **_windows_no_window_kwargs(),
        )
    except subprocess.TimeoutExpired:
        # subprocess.run() has already killed and reaped the probe. Running out
        # of time is inconclusive, not evidence that the runtime is broken.
        return False, f"{DRUMSEP_RUNTIME_VERIFY_TIMEOUT_DETAIL_PREFIX}{DRUMSEP_RUNTIME_VERIFY_TIMEOUT_SECONDS}s", {}
    except Exception as exc:
        return False, f"verify_spawn_failed:{type(exc).__name__}:{exc}", {}

    output = " ".join(part.strip() for part in (completed.stdout, completed.stderr) if part and part.strip())
    if completed.returncode != 0:
        return False, output[:1200] or f"verify_exit_{completed.returncode}", {}

    try:
        payload = json.loads((completed.stdout or "").strip() or "{}")
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    if require_gpu:
        hip = str(payload.get("torch_hip") or "")
        cuda_available = bool(payload.get("torch_cuda_available"))
        device_names = payload.get("device_names") or []
        if not isinstance(device_names, list):
            device_names = []
        if not hip:
            return False, "rocm_no_hip", payload
        if not cuda_available:
            return False, "rocm_cuda_unavailable", payload
        if len([d for d in device_names if str(d).strip()]) == 0:
            return False, "rocm_no_device_names", payload
    if require_cuda:
        hip = str(payload.get("torch_hip") or "")
        cuda_available = bool(payload.get("torch_cuda_available"))
        device_names = payload.get("device_names") or []
        if not isinstance(device_names, list):
            device_names = []
        if hip:
            return False, "cuda_runtime_is_rocm", payload
        if not cuda_available:
            return False, "cuda_unavailable", payload
        if len([d for d in device_names if str(d).strip()]) == 0:
            return False, "cuda_no_device_names", payload
    if require_mps:
        if not bool(payload.get("mps_built")):
            return False, "mps_not_built", payload
        if not bool(payload.get("mps_available")):
            return False, "mps_not_available", payload
    if require_directml:
        providers = payload.get("onnxruntime_providers") or []
        if not isinstance(providers, list):
            providers = []
        if not bool(payload.get("directml_available")):
            return False, "torch_directml_unavailable", payload
        if int(payload.get("directml_device_count") or 0) < 1:
            return False, "directml_no_devices", payload
        if "DmlExecutionProvider" not in [str(item) for item in providers]:
            return False, "onnxruntime_dml_provider_missing", payload

    return True, output[:1200] or "ok", payload


def _main_torch_gpu_build():
    """'rocm' or 'cuda' for the GPU build of this process's PyTorch, else None."""
    try:
        import torch
    except (ImportError, OSError, RuntimeError):
        return None
    version = getattr(torch, "version", None)
    if getattr(version, "hip", None):
        return "rocm"
    if getattr(version, "cuda", None):
        return "cuda"
    return None


def _explicit_gpu_selector_backend(device_id):
    """The backend an explicit ``cuda`` or ``cuda:N`` request names on this host.

    PyTorch names NVIDIA CUDA and AMD ROCm adapters alike. The main runtime's
    PyTorch build decides, so an unavailable or hidden adapter still gets the
    error of its own vendor. A device name is used only without a readable build.
    """
    build = _main_torch_gpu_build()
    if build:
        return build
    try:
        live = next((row for row in get_available_devices()
                     if row["id"] == device_id or (device_id == "cuda" and row["id"].startswith("cuda:"))), None)
    except (TypeError, OSError, RuntimeError, ValueError, KeyError):
        live = None
    name = str(live["name"]).lower() if live else ""
    return "rocm" if "amd" in name or "radeon" in name else "cuda"


def _select_modular_drumsep_runtime(base, cache, request, device_id, explicit_cuda, explicit_rocm):
    try:
        setup = _load_internal_module("stemwerk_component_setup_runtime", "stemwerk_component_setup.py")
        state = setup.load_state(base, cache, "Linux", platform.machine())
        if "drum_separation" not in state["selected"]:
            return None, "broken", {"detail": "component_not_selected"}
        backends = {"auto": ("rocm", "cuda", "cpu"), "cpu": ("cpu",)}.get(request, ())
        if explicit_rocm:
            backends = ("rocm",)
        elif explicit_cuda:
            backends = (_explicit_gpu_selector_backend(device_id),)
        failures = {}
        for backend in backends:
            source, reason = setup.verified_drum_source(base, cache, state, backend)
            if source is None:
                failures[backend + "_detail"] = reason
                continue
            python = setup.drum_python(base, source)
            vendor = Path(__file__).resolve().parent / "vendor/stemwerk-core/src"
            probe = setup.run_probe(python, setup.DRUM_PROBE, str(vendor), source)
            if probe.get("probe_timeout"):
                # Same verdict as _verify_drumsep_runtime: inconclusive, not broken.
                detail = f"{DRUMSEP_RUNTIME_VERIFY_TIMEOUT_DETAIL_PREFIX}{setup.PROBE_TIMEOUT_SECONDS}s"
                failures[backend + "_detail"] = detail
                failures[backend + "_attempts"] = [{"python": str(python), "detail": detail}]
                continue
            if not probe.get("drum", {}).get(backend):
                failures[backend + "_detail"] = "backend_unverified"
                continue
            evidence = probe.get("evidence", {})
            if backend == "cuda":
                adapter = next((row for row in evidence.get("cuda_adapters", ())
                                if device_id in ("auto", "cuda", row["device"])), None)
                if adapter is None:
                    failures["cuda_detail"] = "requested_nvidia_adapter_unavailable"
                    continue
                # The driver requires the uppercase GPU- prefix in CUDA_VISIBLE_DEVICES.
                adapter = {**adapter, "uuid": "GPU-" + adapter["uuid"].removeprefix("gpu-")}
                isolation_ok, detail, probe_detail = _probe_cuda_helper_isolation(python, cuda_uuid=adapter["uuid"])
                if not isolation_ok:
                    failures["cuda_detail"] = detail
                    failures["cuda_probe_detail"] = probe_detail
                    continue
                evidence = {**evidence, "cuda_adapter": adapter}
            fallback = failures.get("cuda_detail", "") or failures.get("rocm_detail", "")
            return python, backend, {**evidence, "kind": backend, "detail": "ok",
                                     "selection_policy": request + "_verified_component",
                                     "fallback_reason": fallback if backend == "cpu" else ""}
        if request == "gpu" and backends == ("cuda",):
            failures["cuda_python"] = str(setup.drum_python(base, "cuda"))
            return None, "cuda_unavailable", failures
        return None, "broken", failures
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None, "broken", {"detail": "invalid_component_state"}


def _select_drumsep_runtime(
    requested_device: str = "auto", runtime_base: Optional[Path] = None,
    model_cache: Optional[Path] = None,
) -> Tuple[Optional[Path], str, Dict[str, Any]]:
    cuda_state = _drumsep_runtime_state(runtime_base, "cuda")
    directml_state = _drumsep_runtime_state(runtime_base, "directml")
    rocm_state = _drumsep_runtime_state(runtime_base, "rocm")
    cpu_state = _drumsep_runtime_state(runtime_base, "cpu")
    cuda_candidates = _drumsep_state_python_candidates(
        cuda_state,
        _drumsep_cuda_runtime_python_path(runtime_base),
    )
    directml_candidates = _drumsep_state_python_candidates(
        directml_state,
        _drumsep_directml_runtime_python_path(runtime_base),
    )
    rocm_candidates = _drumsep_state_python_candidates(rocm_state, _drumsep_rocm_runtime_python_path(runtime_base))
    cpu_candidates = _drumsep_state_python_candidates(cpu_state, _drumsep_runtime_python_path(runtime_base))
    macos_ready_candidates = _macos_ready_drumsep_main_runtime_candidates(runtime_base)
    if macos_ready_candidates:
        cpu_candidates = list(macos_ready_candidates)
    cuda_python = cuda_candidates[0]
    directml_python = directml_candidates[0]
    rocm_python = rocm_candidates[0]
    cpu_python = cpu_candidates[0]
    device_norm = str(requested_device or "auto").strip().lower()
    explicit_cuda = device_norm == "cuda" or bool(re.match(r"^cuda:\d+$", device_norm))
    explicit_rocm = device_norm == "rocm"
    explicit_directml = device_norm == "directml" or device_norm.startswith("directml:")
    def _normalized_device_request(value: str) -> str:
        if value == "cpu":
            return "cpu"
        if value == "" or value == "auto":
            return "auto"
        if value.startswith("cuda") or value.startswith("directml") or value.startswith("rocm") or value == "mps":
            return "gpu"
        if "rx " in value or "radeon" in value or "nvidia" in value or value.startswith("gpu"):
            return "gpu"
        return "unknown"

    normalized_request = _normalized_device_request(device_norm)
    explicit_cpu = normalized_request == "cpu"
    if sys.platform.startswith("linux") and model_cache is not None:
        base = runtime_base or _runtime_base_candidates()[0]
        component_state = base / "state/components.json"
        if component_state.exists() or component_state.is_symlink():
            return _select_modular_drumsep_runtime(base, model_cache, normalized_request, device_norm,
                                                  explicit_cuda, explicit_rocm)
    bench_helper_device = str(os.environ.get(BENCHMARK_DRUMSEP_HELPER_DEVICE_ENV, "") or "").strip().lower()
    print(f"normalized_device_request={normalized_request}", file=sys.stderr)

    if explicit_directml:
        print("drumsep_runtime_selection_policy=explicit_directml", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_directml_start", file=sys.stderr)
        selected_directml_python, directml_detail, directml_payload, directml_attempts = _probe_drumsep_runtime_candidates(
            directml_candidates,
            require_gpu=False,
            require_directml=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_directml_end detail={directml_detail}", file=sys.stderr)
        if selected_directml_python is not None:
            info = dict(directml_payload or {})
            info["kind"] = "directml"
            info["detail"] = directml_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = "explicit_directml"
            info["directml_python_attempts"] = directml_attempts
            return selected_directml_python, "directml", info
        info = {
            "directml_detail": directml_detail,
            "directml_python": str(directml_python),
            "directml_python_attempts": directml_attempts,
            "selection_policy": "explicit_directml",
        }
        reason = "missing" if directml_detail == "missing" else "broken"
        return None, reason, info

    if _is_windows_runtime() and explicit_cuda:
        print("drumsep_runtime_selection_policy=explicit_cuda", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_start", file=sys.stderr)
        selected_cuda_python, cuda_detail, cuda_payload, cuda_attempts = _probe_drumsep_runtime_candidates(
            cuda_candidates,
            require_cuda=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_end detail={cuda_detail}", file=sys.stderr)
        if selected_cuda_python is not None:
            info = dict(cuda_payload or {})
            info["kind"] = "cuda"
            info["detail"] = cuda_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = "explicit_cuda"
            info["cuda_python_attempts"] = cuda_attempts
            return selected_cuda_python, "cuda", info
        info = {
            "cuda_detail": cuda_detail,
            "cuda_python": str(cuda_python),
            "cuda_python_attempts": cuda_attempts,
            "selection_policy": "explicit_cuda",
        }
        reason = "missing" if cuda_detail == "missing" else "broken"
        return None, reason, info

    if _is_windows_runtime() and normalized_request in {"auto", "gpu"}:
        selection_policy = "gpu_prefer_cuda" if normalized_request == "gpu" else "auto_prefer_cuda"
        print(f"drumsep_runtime_selection_policy={selection_policy}", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_start", file=sys.stderr)
        selected_cuda_python, cuda_detail, cuda_payload, cuda_attempts = _probe_drumsep_runtime_candidates(
            cuda_candidates,
            require_cuda=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_end detail={cuda_detail}", file=sys.stderr)
        if selected_cuda_python is not None:
            info = dict(cuda_payload or {})
            info["kind"] = "cuda"
            info["detail"] = cuda_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = selection_policy
            info["cuda_python_attempts"] = cuda_attempts
            return selected_cuda_python, "cuda", info

        directml_selection_policy = "fallback_directml"
        print(f"timing_utc={_ts()} drumsep_runtime_probe_directml_start", file=sys.stderr)
        selected_directml_python, directml_detail, directml_payload, directml_attempts = _probe_drumsep_runtime_candidates(
            directml_candidates,
            require_gpu=False,
            require_directml=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_directml_end detail={directml_detail}", file=sys.stderr)
        if selected_directml_python is not None:
            info = dict(directml_payload or {})
            info["kind"] = "directml"
            info["detail"] = directml_detail
            info["fallback_reason"] = f"cuda_skipped:{cuda_detail}"
            info["selection_policy"] = directml_selection_policy
            info["cuda_python_attempts"] = cuda_attempts
            info["directml_python_attempts"] = directml_attempts
            return selected_directml_python, "directml", info

        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_start", file=sys.stderr)
        selected_cpu_python, cpu_detail, cpu_payload, cpu_attempts = _probe_drumsep_runtime_candidates(
            cpu_candidates,
            require_gpu=False,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_end detail={cpu_detail}", file=sys.stderr)
        if selected_cpu_python is not None:
            info = dict(cpu_payload or {})
            info["kind"] = "cpu"
            info["detail"] = cpu_detail
            info["fallback_reason"] = f"cuda_skipped:{cuda_detail};directml_skipped:{directml_detail}"
            info["selection_policy"] = "fallback_cpu"
            info["cpu_python_attempts"] = cpu_attempts
            info["cuda_python_attempts"] = cuda_attempts
            info["directml_python_attempts"] = directml_attempts
            return selected_cpu_python, "cpu", info

        info = {
            "cuda_detail": cuda_detail,
            "directml_detail": directml_detail,
            "cpu_detail": cpu_detail,
            "cuda_python": str(cuda_python),
            "directml_python": str(directml_python),
            "cpu_python": str(cpu_python),
            "cuda_python_attempts": cuda_attempts,
            "directml_python_attempts": directml_attempts,
            "cpu_python_attempts": cpu_attempts,
            "selection_policy": "fallback_cpu",
            "normalized_request": normalized_request,
        }
        reason = "missing" if cuda_detail == "missing" and directml_detail == "missing" and cpu_detail == "missing" else "broken"
        return None, reason, info

    if device_norm == "mps" and _is_darwin_arm64():
        print("drumsep_runtime_selection_policy=explicit_mps", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_mps_start", file=sys.stderr)
        selected_mps_python, mps_detail, mps_payload, mps_attempts = _probe_drumsep_runtime_candidates(
            cpu_candidates,
            require_mps=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_mps_end detail={mps_detail}", file=sys.stderr)
        if selected_mps_python is not None:
            info = dict(mps_payload or {})
            info["kind"] = "mps"
            info["detail"] = mps_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = "explicit_mps"
            info["mps_experimental"] = True
            info["mps_python_attempts"] = mps_attempts
            return selected_mps_python, "mps", info
        info = {
            "mps_detail": mps_detail,
            "mps_python": str(cpu_python),
            "mps_python_attempts": mps_attempts,
            "selection_policy": "explicit_mps",
        }
        reason = "missing" if mps_detail == "missing" else "broken"
        return None, reason, info

    if _is_darwin_arm64() and normalized_request in {"auto", "gpu"}:
        selection_policy = "gpu_prefer_mps" if normalized_request == "gpu" else "auto_prefer_mps"
        print(f"drumsep_runtime_selection_policy={selection_policy}", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_mps_start", file=sys.stderr)
        selected_mps_python, mps_detail, mps_payload, mps_attempts = _probe_drumsep_runtime_candidates(
            cpu_candidates,
            require_mps=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_mps_end detail={mps_detail}", file=sys.stderr)
        if selected_mps_python is not None:
            info = dict(mps_payload or {})
            info["kind"] = "mps"
            info["detail"] = mps_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = selection_policy
            info["mps_experimental"] = True
            info["mps_python_attempts"] = mps_attempts
            return selected_mps_python, "mps", info

        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_start", file=sys.stderr)
        selected_cpu_python, cpu_detail, cpu_payload, cpu_attempts = _probe_drumsep_runtime_candidates(cpu_candidates, require_gpu=False)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_end detail={cpu_detail}", file=sys.stderr)
        if selected_cpu_python is not None:
            info = dict(cpu_payload or {})
            info["kind"] = "cpu"
            info["detail"] = cpu_detail
            info["fallback_reason"] = f"mps_skipped:{mps_detail}"
            info["selection_policy"] = "fallback_cpu_direct_demix"
            info["cpu_python_attempts"] = cpu_attempts
            info["mps_python_attempts"] = mps_attempts
            return selected_cpu_python, "cpu", info

        info = {
            "mps_detail": mps_detail,
            "cpu_detail": cpu_detail,
            "mps_python": str(cpu_python),
            "cpu_python": str(cpu_python),
            "mps_python_attempts": mps_attempts,
            "cpu_python_attempts": cpu_attempts,
            "selection_policy": "fallback_cpu_direct_demix",
            "normalized_request": normalized_request,
        }
        reason = "missing" if cpu_detail == "missing" and mps_detail == "missing" else "broken"
        return None, reason, info

    if explicit_cpu:
        print("drumsep_runtime_selection_policy=explicit_cpu", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_start", file=sys.stderr)
        selected_cpu_python, cpu_detail, cpu_payload, cpu_attempts = _probe_drumsep_runtime_candidates(cpu_candidates, require_gpu=False)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_end detail={cpu_detail}", file=sys.stderr)
        if selected_cpu_python is not None:
            info = dict(cpu_payload or {})
            info["kind"] = "cpu"
            info["detail"] = cpu_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = "explicit_cpu"
            info["cpu_python_attempts"] = cpu_attempts
            return selected_cpu_python, "cpu", info

        # No dedicated CPU DrumSep runtime (.venv-drumsep) exists or it is
        # broken. On Linux, a ROCm DrumSep runtime (.venv-drumsep-rocm), when
        # present, is a fully CPU-capable Python environment in its own
        # right (proven: real production DrumSep helper run, device=cpu,
        # inside .venv-drumsep-rocm -- effective_device/model_device=cpu,
        # CPUExecutionProvider, no GPU touched). Probing it with
        # require_gpu=False here only checks that its interpreter and
        # required packages import cleanly, exactly like the cpu_candidates
        # probe above -- it does not require the GPU to be present or
        # working. This mirrors the existing cuda-falls-back-to-cpu and
        # mps-falls-back-to-cpu conventions elsewhere in this function: fall
        # through to the next tier regardless of whether the preferred tier
        # was "missing" or "broken".
        rocm_cpu_detail = "missing"
        rocm_cpu_attempts: List[Dict[str, Any]] = []
        if sys.platform.startswith("linux"):
            print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_as_cpu_start", file=sys.stderr)
            selected_rocm_cpu_python, rocm_cpu_detail, rocm_cpu_payload, rocm_cpu_attempts = _probe_drumsep_runtime_candidates(
                rocm_candidates, require_gpu=False
            )
            print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_as_cpu_end detail={rocm_cpu_detail}", file=sys.stderr)
            if selected_rocm_cpu_python is not None:
                info = dict(rocm_cpu_payload or {})
                info["kind"] = "cpu"
                info["detail"] = rocm_cpu_detail
                info["fallback_reason"] = f"cpu_skipped:{cpu_detail}"
                info["selection_policy"] = "explicit_cpu_via_rocm_runtime"
                info["runtime_source_family"] = "rocm"
                info["cpu_python_attempts"] = cpu_attempts
                info["rocm_cpu_python_attempts"] = rocm_cpu_attempts
                return selected_rocm_cpu_python, "cpu", info

        # No dedicated CPU DrumSep runtime (.venv-drumsep) exists or it is
        # broken. On Windows, a DirectML DrumSep runtime
        # (.venv-drumsep-directml), when present, is a fully CPU-capable
        # Python environment in its own right: the DrumSep helper
        # (stemwerk_drumsep_process.py) only calls torch_directml.device()
        # / sets use_directml=True when --device directml is passed -- for
        # --device cpu it always takes the plain mdx_params/demucs_params/
        # mdxc_params={"device": "cpu"} path, identical to a dedicated CPU
        # venv, regardless of which venv hosts the interpreter. Probing it
        # here with require_gpu=False only checks that its interpreter and
        # required packages import cleanly, exactly like the cpu_candidates
        # probe above -- it does not require DirectML/the GPU to be present
        # or working. This mirrors the Linux ROCm-as-CPU fallback above:
        # fall through to the next tier regardless of whether the preferred
        # tier was "missing" or "broken".
        directml_cpu_detail = "missing"
        directml_cpu_attempts: List[Dict[str, Any]] = []
        if _is_windows_runtime():
            print(f"timing_utc={_ts()} drumsep_runtime_probe_directml_as_cpu_start", file=sys.stderr)
            selected_directml_cpu_python, directml_cpu_detail, directml_cpu_payload, directml_cpu_attempts = _probe_drumsep_runtime_candidates(
                directml_candidates, require_gpu=False
            )
            print(f"timing_utc={_ts()} drumsep_runtime_probe_directml_as_cpu_end detail={directml_cpu_detail}", file=sys.stderr)
            if selected_directml_cpu_python is not None:
                info = dict(directml_cpu_payload or {})
                info["kind"] = "cpu"
                info["detail"] = directml_cpu_detail
                info["fallback_reason"] = f"cpu_skipped:{cpu_detail}"
                info["selection_policy"] = "explicit_cpu_via_directml_runtime"
                info["runtime_source_family"] = "directml"
                info["cpu_python_attempts"] = cpu_attempts
                info["directml_cpu_python_attempts"] = directml_cpu_attempts
                return selected_directml_cpu_python, "cpu", info

        # No dedicated CPU DrumSep runtime (.venv-drumsep) exists or it is
        # broken, and no DirectML runtime is present either. On Windows, a
        # CUDA DrumSep runtime (.venv-drumsep-cuda), when present, is a fully
        # CPU-capable Python environment in its own right: the DrumSep helper
        # only enables GPU execution when --device cuda is passed -- for
        # --device cpu it always takes the plain mdx_params/demucs_params/
        # mdxc_params={"device": "cpu"} path, identical to a dedicated CPU
        # venv, regardless of which venv hosts the interpreter. Probing it
        # here with require_gpu=False only checks that its interpreter and
        # required packages import cleanly, exactly like the cpu_candidates
        # probe above -- it does not require CUDA/the GPU to be present or
        # working. This mirrors the Linux ROCm-as-CPU and Windows
        # DirectML-as-CPU fallbacks above: fall through to the next tier
        # regardless of whether the preferred tier was "missing" or "broken".
        # build_drumsep_subprocess_env additionally blanks CUDA_VISIBLE_DEVICES
        # / NVIDIA_VISIBLE_DEVICES whenever backend=="cpu", so the CUDA-capable
        # interpreter cannot see the GPU even though it is CUDA-capable.
        cuda_cpu_detail = "missing"
        cuda_cpu_attempts: List[Dict[str, Any]] = []
        if _is_windows_runtime():
            print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_as_cpu_start", file=sys.stderr)
            selected_cuda_cpu_python, cuda_cpu_detail, cuda_cpu_payload, cuda_cpu_attempts = _probe_drumsep_runtime_candidates(
                cuda_candidates, require_gpu=False
            )
            print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_as_cpu_end detail={cuda_cpu_detail}", file=sys.stderr)
            if selected_cuda_cpu_python is not None:
                info = dict(cuda_cpu_payload or {})
                info["kind"] = "cpu"
                info["detail"] = cuda_cpu_detail
                info["fallback_reason"] = f"cpu_skipped:{cpu_detail};directml_skipped:{directml_cpu_detail}"
                info["selection_policy"] = "explicit_cpu_via_cuda_runtime"
                info["runtime_source_family"] = "cuda"
                info["cpu_python_attempts"] = cpu_attempts
                info["directml_cpu_python_attempts"] = directml_cpu_attempts
                info["cuda_cpu_python_attempts"] = cuda_cpu_attempts
                return selected_cuda_cpu_python, "cpu", info

        info = {
            "cpu_detail": cpu_detail,
            "cpu_python": str(cpu_python),
            "cpu_python_attempts": cpu_attempts,
            "rocm_cpu_detail": rocm_cpu_detail,
            "rocm_cpu_python_attempts": rocm_cpu_attempts,
            "directml_cpu_detail": directml_cpu_detail,
            "directml_cpu_python_attempts": directml_cpu_attempts,
            "cuda_cpu_detail": cuda_cpu_detail,
            "cuda_cpu_python_attempts": cuda_cpu_attempts,
            "selection_policy": "explicit_cpu",
        }
        reason = (
            "missing"
            if cpu_detail == "missing"
            and rocm_cpu_detail == "missing"
            and directml_cpu_detail == "missing"
            and cuda_cpu_detail == "missing"
            else "broken"
        )
        return None, reason, info

    if explicit_cuda and sys.platform.startswith("linux"):
        print("drumsep_runtime_selection_policy=explicit_cuda", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_start", file=sys.stderr)
        selected_cuda_python, cuda_detail, cuda_payload, cuda_attempts = _probe_drumsep_runtime_candidates(
            cpu_candidates,
            require_cuda=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_end detail={cuda_detail}", file=sys.stderr)
        if selected_cuda_python is not None:
            info = dict(cuda_payload or {})
            info["kind"] = "cuda"
            info["detail"] = cuda_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = "explicit_cuda"
            info["cuda_python_attempts"] = cuda_attempts
            return selected_cuda_python, "cuda", info

        # No genuine NVIDIA CUDA runtime verified. AMD/HIP GPUs also live
        # under the torch.cuda / "cuda:N" namespace on ROCm builds of
        # PyTorch -- a literal "cuda:0" request on Linux is not proof the
        # physical backend is NVIDIA, so before falling back to CPU, check
        # the ROCm candidate against the exact same live capability test
        # Auto's gpu_prefer_rocm branch already trusts (require_gpu=True:
        # torch_hip non-empty, torch_cuda_available, real device names) --
        # not merely whether .venv-drumsep-rocm exists on disk. This only
        # runs after the real NVIDIA check above has already failed, so a
        # machine with genuine NVIDIA CUDA available is never redirected to
        # ROCm. On a genuine NVIDIA machine with no ROCm runtime installed,
        # this candidate is simply absent (detail=="missing"), so this falls
        # straight through to the unmodified CPU fallback below.
        print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_for_cuda_namespace_start", file=sys.stderr)
        selected_rocm_python, rocm_detail, rocm_payload, rocm_attempts = _probe_drumsep_runtime_candidates(
            rocm_candidates, require_gpu=True
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_for_cuda_namespace_end detail={rocm_detail}", file=sys.stderr)
        if selected_rocm_python is not None:
            info = dict(rocm_payload or {})
            info["kind"] = "rocm"
            info["detail"] = rocm_detail
            info["fallback_reason"] = f"cuda_skipped:{cuda_detail}"
            info["selection_policy"] = "explicit_cuda_namespace_resolved_rocm"
            info["rocm_python_attempts"] = rocm_attempts
            info["cuda_python_attempts"] = cuda_attempts
            return selected_rocm_python, "rocm", info
        if rocm_detail != "missing":
            # .venv-drumsep-rocm exists (Setup/Repair specifically provisioned
            # it for this machine) but failed its own ROCm capability check --
            # this is a ROCm runtime problem, not evidence this is a plain
            # CPU-only machine. Report it as such instead of chasing the
            # (irrelevant here) CPU fallback below, which would otherwise
            # misattribute the failure to .venv-drumsep.
            info = {
                "cuda_detail": cuda_detail,
                "rocm_detail": rocm_detail,
                "rocm_python": str(rocm_python),
                "cuda_python_attempts": cuda_attempts,
                "rocm_python_attempts": rocm_attempts,
                "selection_policy": "explicit_cuda_namespace_resolved_rocm",
            }
            return None, "broken", info

        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_start", file=sys.stderr)
        selected_cpu_python, cpu_detail, cpu_payload, cpu_attempts = _probe_drumsep_runtime_candidates(
            cpu_candidates,
            require_gpu=False,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_end detail={cpu_detail}", file=sys.stderr)
        if selected_cpu_python is not None:
            info = dict(cpu_payload or {})
            info["kind"] = "cpu"
            info["detail"] = cpu_detail
            info["fallback_reason"] = f"cuda_skipped:{cuda_detail}"
            info["selection_policy"] = "fallback_cpu"
            info["cpu_python_attempts"] = cpu_attempts
            info["cuda_python_attempts"] = cuda_attempts
            return selected_cpu_python, "cpu", info

        info = {
            "cuda_detail": cuda_detail,
            "cpu_detail": cpu_detail,
            "cuda_python": str(cpu_python),
            "cpu_python": str(cpu_python),
            "cuda_python_attempts": cuda_attempts,
            "cpu_python_attempts": cpu_attempts,
            "selection_policy": "fallback_cpu",
            "normalized_request": normalized_request,
        }
        reason = "missing" if cuda_detail == "missing" and cpu_detail == "missing" else "broken"
        return None, reason, info

    if bench_helper_device == "cuda" and sys.platform.startswith("linux"):
        print("drumsep_runtime_selection_policy=bench_helper_cuda", file=sys.stderr)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_start", file=sys.stderr)
        selected_cuda_python, cuda_detail, cuda_payload, cuda_attempts = _probe_drumsep_runtime_candidates(
            cpu_candidates,
            require_cuda=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_end detail={cuda_detail}", file=sys.stderr)
        if selected_cuda_python is not None:
            info = dict(cuda_payload or {})
            info["kind"] = "cuda"
            info["detail"] = cuda_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = "bench_helper_cuda"
            info["cuda_python_attempts"] = cuda_attempts
            return selected_cuda_python, "cuda", info
        info = {
            "cuda_detail": cuda_detail,
            "cuda_python": str(cpu_python),
            "cuda_python_attempts": cuda_attempts,
            "selection_policy": "bench_helper_cuda_failed",
        }
        reason = "missing" if cuda_detail == "missing" else "broken"
        return None, reason, info

    selection_policy = "gpu_prefer_rocm" if normalized_request == "gpu" else "auto_prefer_rocm"
    print(f"drumsep_runtime_selection_policy={selection_policy}", file=sys.stderr)
    print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_start", file=sys.stderr)
    selected_rocm_python, rocm_detail, rocm_payload, rocm_attempts = _probe_drumsep_runtime_candidates(rocm_candidates, require_gpu=True)
    print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_end detail={rocm_detail}", file=sys.stderr)
    if selected_rocm_python is None and rocm_detail in {"rocm_cuda_unavailable", "rocm_no_device_names"}:
        time.sleep(1.0)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_retry_start", file=sys.stderr)
        selected_rocm_python, rocm_detail, rocm_payload, rocm_attempts = _probe_drumsep_runtime_candidates(rocm_candidates, require_gpu=True)
        print(f"timing_utc={_ts()} drumsep_runtime_probe_rocm_retry_end detail={rocm_detail}", file=sys.stderr)
    if selected_rocm_python is not None:
        info = dict(rocm_payload or {})
        info["kind"] = "rocm"
        info["detail"] = rocm_detail
        info["fallback_reason"] = ""
        info["selection_policy"] = selection_policy
        info["rocm_python_attempts"] = rocm_attempts
        return selected_rocm_python, "rocm", info

    cuda_detail = "skipped"
    cuda_attempts: List[Dict[str, Any]] = []
    if sys.platform.startswith("linux") and not explicit_rocm:
        cuda_selection_policy = "gpu_prefer_cuda" if normalized_request == "gpu" else "auto_prefer_cuda"
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_start", file=sys.stderr)
        selected_cuda_python, cuda_detail, cuda_payload, cuda_attempts = _probe_drumsep_runtime_candidates(
            cpu_candidates,
            require_cuda=True,
        )
        print(f"timing_utc={_ts()} drumsep_runtime_probe_cuda_end detail={cuda_detail}", file=sys.stderr)
        if selected_cuda_python is not None:
            print(f"drumsep_runtime_selection_policy={cuda_selection_policy}", file=sys.stderr)
            info = dict(cuda_payload or {})
            info["kind"] = "cuda"
            info["detail"] = cuda_detail
            info["fallback_reason"] = ""
            info["selection_policy"] = cuda_selection_policy
            info["cuda_python_attempts"] = cuda_attempts
            info["rocm_python_attempts"] = rocm_attempts
            return selected_cuda_python, "cuda", info

    print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_start", file=sys.stderr)
    selected_cpu_python, cpu_detail, cpu_payload, cpu_attempts = _probe_drumsep_runtime_candidates(cpu_candidates, require_gpu=False)
    print(f"timing_utc={_ts()} drumsep_runtime_probe_cpu_end detail={cpu_detail}", file=sys.stderr)
    if selected_cpu_python is not None:
        info = dict(cpu_payload or {})
        info["kind"] = "cpu"
        info["detail"] = cpu_detail
        fallback_reason = f"rocm_skipped:{rocm_detail}"
        if sys.platform.startswith("linux") and not explicit_rocm:
            fallback_reason = fallback_reason + f";cuda_skipped:{cuda_detail}"
        info["fallback_reason"] = fallback_reason
        info["selection_policy"] = "fallback_cpu"
        info["cpu_python_attempts"] = cpu_attempts
        info["rocm_python_attempts"] = rocm_attempts
        info["cuda_python_attempts"] = cuda_attempts
        return selected_cpu_python, "cpu", info

    info = {
        "rocm_detail": rocm_detail,
        "cuda_detail": cuda_detail,
        "cpu_detail": cpu_detail,
        "rocm_python": str(rocm_python),
            "cuda_python": str(cpu_python),
            "cpu_python": str(cpu_python),
        "rocm_python_attempts": rocm_attempts,
        "cuda_python_attempts": cuda_attempts,
        "cpu_python_attempts": cpu_attempts,
        "selection_policy": "fallback_cpu",
        "normalized_request": normalized_request,
    }
    reason = "missing" if rocm_detail == "missing" and cpu_detail == "missing" else "broken"
    return None, reason, info


def _resolve_benchmark_drumsep_helper_device(
    requested_device: str,
    runtime_kind: str,
    runtime_python: Optional[Path] = None,
) -> Tuple[str, str]:
    raw = str(os.environ.get(BENCHMARK_DRUMSEP_HELPER_DEVICE_ENV, "") or "").strip().lower()
    normalized_request = str(requested_device or "auto").strip().lower()
    runtime_kind_lower = str(runtime_kind or "").strip().lower()
    explicit_gpu_request = (
        normalized_request not in {"", "auto", "cpu"}
        and (
            normalized_request.startswith("cuda")
            or normalized_request.startswith("directml")
            or normalized_request.startswith("rocm")
            or normalized_request == "gpu"
            or "radeon" in normalized_request
            or "nvidia" in normalized_request
            or "rx " in normalized_request
        )
    )
    print(f"bench_drumsep_helper_device_env={raw or 'unset'}", file=sys.stderr)
    print(f"bench_drumsep_helper_device_requested={raw or 'none'}", file=sys.stderr)

    if not raw:
        if os.name == "nt" and runtime_kind_lower == "cuda":
            probe_ok, probe_reason, probe_detail = _probe_cuda_helper_isolation(Path(runtime_python or ""))
            print(f"drumsep_cuda_helper_probe_status={'ok' if probe_ok else 'failed'}", file=sys.stderr)
            print(f"drumsep_cuda_helper_probe_reason={probe_reason}", file=sys.stderr)
            print(f"drumsep_cuda_helper_probe_detail={probe_detail}", file=sys.stderr)
            if probe_ok:
                applied_reason = "auto_cuda_default" if normalized_request in {"", "auto"} else "verified_cuda_default"
                print("bench_drumsep_helper_device_applied=cuda", file=sys.stderr)
                print(f"bench_drumsep_helper_device_ignored_reason={applied_reason}", file=sys.stderr)
                return "cuda", applied_reason
            print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
            print(f"bench_drumsep_helper_device_ignored_reason={probe_reason}", file=sys.stderr)
            return "cpu", probe_reason
        if os.name == "nt" and runtime_kind_lower == "directml" and normalized_request in {"auto", "gpu"}:
            print("bench_drumsep_helper_device_applied=directml", file=sys.stderr)
            print("bench_drumsep_helper_device_ignored_reason=auto_directml_default", file=sys.stderr)
            return "directml", "auto_directml_default"
        if os.name == "nt" and runtime_kind_lower == "directml" and normalized_request.startswith("directml"):
            print("bench_drumsep_helper_device_applied=directml", file=sys.stderr)
            print("bench_drumsep_helper_device_ignored_reason=explicit_directml_default", file=sys.stderr)
            return "directml", "explicit_directml_default"
        if sys.platform.startswith("linux") and runtime_kind_lower == "rocm":
            if normalized_request in {"", "auto"}:
                print("bench_drumsep_helper_device_applied=rocm", file=sys.stderr)
                print("bench_drumsep_helper_device_ignored_reason=auto_rocm_default", file=sys.stderr)
                return "rocm", "auto_rocm_default"
            if explicit_gpu_request:
                print("bench_drumsep_helper_device_applied=rocm", file=sys.stderr)
                print("bench_drumsep_helper_device_ignored_reason=explicit_rocm_default", file=sys.stderr)
                return "rocm", "explicit_rocm_default"
        if sys.platform.startswith("linux") and runtime_kind_lower == "cuda":
            probe_ok, probe_reason, probe_detail = _probe_cuda_helper_isolation(Path(runtime_python or ""))
            print(f"drumsep_cuda_helper_probe_status={'ok' if probe_ok else 'failed'}", file=sys.stderr)
            print(f"drumsep_cuda_helper_probe_reason={probe_reason}", file=sys.stderr)
            print(f"drumsep_cuda_helper_probe_detail={probe_detail}", file=sys.stderr)
            if probe_ok:
                applied_reason = "auto_cuda_default" if normalized_request in {"", "auto"} else "verified_cuda_default"
                print("bench_drumsep_helper_device_applied=cuda", file=sys.stderr)
                print(f"bench_drumsep_helper_device_ignored_reason={applied_reason}", file=sys.stderr)
                return "cuda", applied_reason
            print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
            print(f"bench_drumsep_helper_device_ignored_reason={probe_reason}", file=sys.stderr)
            return "cpu", probe_reason
        print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=not_requested", file=sys.stderr)
        return "cpu", "not_requested"
    if raw not in BENCHMARK_DRUMSEP_HELPER_DEVICES:
        print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=invalid_request", file=sys.stderr)
        return "cpu", "invalid_request"
    if normalized_request == "cpu" and raw != "cpu":
        print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=explicit_cpu", file=sys.stderr)
        return "cpu", "explicit_cpu"
    if raw == "cpu":
        print("bench_drumsep_helper_device_applied=cpu", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=", file=sys.stderr)
        return "cpu", ""
    if raw == "directml":
        if os.name != "nt":
            print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
            print("bench_drumsep_helper_device_ignored_reason=platform_not_windows", file=sys.stderr)
            return "cpu", "platform_not_windows"
        if runtime_kind_lower != "directml":
            print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
            print("bench_drumsep_helper_device_ignored_reason=runtime_backend_mismatch", file=sys.stderr)
            return "cpu", "runtime_backend_mismatch"
        print("bench_drumsep_helper_device_applied=directml", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=", file=sys.stderr)
        return "directml", ""
    if raw == "cuda" and os.name == "nt":
        if runtime_kind_lower != "cuda":
            print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
            print("bench_drumsep_helper_device_ignored_reason=runtime_backend_mismatch", file=sys.stderr)
            return "cpu", "runtime_backend_mismatch"
        probe_ok, probe_reason, probe_detail = _probe_cuda_helper_isolation(Path(runtime_python or ""))
        print(f"drumsep_cuda_helper_probe_status={'ok' if probe_ok else 'failed'}", file=sys.stderr)
        print(f"drumsep_cuda_helper_probe_reason={probe_reason}", file=sys.stderr)
        print(f"drumsep_cuda_helper_probe_detail={probe_detail}", file=sys.stderr)
        if not probe_ok:
            print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
            print(f"bench_drumsep_helper_device_ignored_reason={probe_reason}", file=sys.stderr)
            return "cpu", probe_reason
        print("bench_drumsep_helper_device_applied=cuda", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=", file=sys.stderr)
        return "cuda", ""
    if not sys.platform.startswith("linux"):
        print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=platform_not_linux", file=sys.stderr)
        return "cpu", "platform_not_linux"
    if runtime_kind_lower != raw:
        print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
        print("bench_drumsep_helper_device_ignored_reason=runtime_backend_mismatch", file=sys.stderr)
        return "cpu", "runtime_backend_mismatch"
    if raw == "cuda":
        probe_ok, probe_reason, probe_detail = _probe_cuda_helper_isolation(Path(runtime_python or ""))
        print(f"drumsep_cuda_helper_probe_status={'ok' if probe_ok else 'failed'}", file=sys.stderr)
        print(f"drumsep_cuda_helper_probe_reason={probe_reason}", file=sys.stderr)
        print(f"drumsep_cuda_helper_probe_detail={probe_detail}", file=sys.stderr)
        if not probe_ok:
            print("bench_drumsep_helper_device_applied=none", file=sys.stderr)
            print(f"bench_drumsep_helper_device_ignored_reason={probe_reason}", file=sys.stderr)
            return "cpu", probe_reason

    print(f"bench_drumsep_helper_device_applied={raw}", file=sys.stderr)
    print("bench_drumsep_helper_device_ignored_reason=", file=sys.stderr)
    return raw, ""


def _emit_drumsep_directml_adapter_name(result_data: dict) -> None:
    """Name the DirectML adapter the DrumSep helper ran on.

    The helper reports its torch device (privateuseone:N) but not the card's
    name, so Direct Kit had nothing to show on its completion screen. The name
    is looked up here because the helper file is pinned by its runtime identity.
    """
    match = re.fullmatch(r"privateuseone:(\d+)", str(result_data.get("effective_device") or "").strip())
    if not match or result_data.get("gpu_device_name"):
        return
    try:
        from stemwerk_core.devices import directml_adapters

        names = directml_adapters()
    except Exception:  # a missing label must never fail a finished separation
        return
    index = int(match[1])
    if index < len(names) and names[index]:
        print(f"gpu_device_name={names[index]}", file=sys.stderr)


def _run_direct_dks_drumsep_helper(
    input_path: Path,
    output_root: Path,
    model_cache_dir: Path,
    drumsep_python: Path,
    requested_model: str,
    resolved_model: str,
    route: str = "wrapper",
    device: str = "cpu",
    requested_device: str = "",
    backend_runtime: str = "",
    cuda_uuid: str = "",
) -> Tuple[bool, Dict[str, str], str, str]:
    helper_path = _drumsep_helper_path()
    result_json = output_root / "drumsep_result.json"
    helper_stdout = output_root / "drumsep_helper_stdout.txt"
    helper_stderr = output_root / "drumsep_helper_stderr.txt"
    helper_log = output_root / "drumsep_helper.log"

    print(f"timing_utc={_ts()} drumsep_helper_start", file=sys.stderr)
    print(f"drumsep_helper_python={drumsep_python}", file=sys.stderr)
    print(f"drumsep_helper_script={helper_path}", file=sys.stderr)
    print(f"drumsep_helper_model={resolved_model}", file=sys.stderr)
    print(f"drumsep_helper_route={route}", file=sys.stderr)
    print(f"drumsep_helper_device={device}", file=sys.stderr)
    print(f"drumsep_helper_requested_device={requested_device or device}", file=sys.stderr)
    print(f"drumsep_helper_backend_runtime={backend_runtime or device}", file=sys.stderr)
    print(f"drumsep_helper_output_dir={output_root}", file=sys.stderr)
    print(f"drumsep_helper_result_json={result_json}", file=sys.stderr)
    print(f"drumsep_helper_stdout={helper_stdout}", file=sys.stderr)
    print(f"drumsep_helper_stderr={helper_stderr}", file=sys.stderr)

    helper_env, helper_env_diag = build_drumsep_subprocess_env(
        _clean_env(),
        drumsep_python,
        _runtime_venv_root(drumsep_python),
        device,
    )
    if cuda_uuid:
        helper_env["CUDA_VISIBLE_DEVICES"] = cuda_uuid
        helper_env_diag["drumsep_cuda_visible_devices"] = cuda_uuid
    else:
        # The helper always uses the first card it sees, so a second card has to be the only one.
        number = re.fullmatch(r"cuda:([1-9]\d*)", str(requested_device or "").strip().lower())
        variable = {"cuda": "CUDA_VISIBLE_DEVICES", "rocm": "HIP_VISIBLE_DEVICES"}.get(device)
        if number and variable and not helper_env.get(variable):
            helper_env[variable] = number[1]
            print(f"drumsep_helper_visible_card={number[1]}", file=sys.stderr)
    _emit_drumsep_subprocess_env_diagnostics(helper_env_diag)

    launcher_path = _drumsep_launcher_path()
    missing = [str(path) for path in (launcher_path, helper_path) if not path.exists()]
    if missing:
        return False, {}, "drumsep_helper_failed", f"helper script missing: {', '.join(missing)}"

    cmd = [
        str(drumsep_python),
        str(launcher_path),
        str(helper_path),
        "--input",
        str(input_path),
        "--output-dir",
        str(output_root),
        "--model-dir",
        str(model_cache_dir),
        "--model",
        resolved_model,
        "--result-json",
        str(result_json),
        "--log-file",
        str(helper_log),
        "--route",
        route,
        "--device",
        device,
        "--requested-device",
        requested_device or device,
        "--backend-runtime",
        backend_runtime or device,
    ]
    emit_progress(1, "Starting Drum Kit runtime...")
    print(f"timing_utc={_ts()} drumsep_helper_python_start", file=sys.stderr)

    def helper_log_progress() -> Tuple[Optional[int], Optional[int], Optional[int]]:
        try:
            text = helper_log.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return None, None, None
        matches = list(re.finditer(r"(\d{1,3})%\|[^\r\n]*?\|\s*(\d+)/(\d+)", text))
        if not matches:
            return None, None, None
        match = matches[-1]
        count, total = int(match.group(2)), int(match.group(3))
        if total <= 0 or count > total:
            return None, None, None
        return max(0, min(99, int(match.group(1)))), count, total

    def helper_inference_band_percent(raw_percent: int) -> int:
        """Map the helper's inference progress into the reserved 1..90 band.

        The helper's tqdm reaching 100% means its inference loop finished, not
        that the job did: reconstruction and six WAV writes still follow. 95 is
        owned by "Writing drum tracks" and 100 by genuine completion, so helper
        progress must never present itself as either.
        """
        bounded = max(0, min(99, int(raw_percent)))
        return max(1, min(90, 1 + (bounded * 89) // 99))

    def helper_file_signature(path: Path) -> Tuple[int, int]:
        try:
            stat = path.stat()
            return int(stat.st_size), int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000)))
        except Exception:
            return -1, -1

    def format_helper_stall_detail(elapsed_seconds: float, last_progress_percent: Optional[int]) -> str:
        stall_minutes = max(1, int(DRUMSEP_HELPER_NO_OUTPUT_STALL_SECONDS // 60))
        elapsed_minutes = max(0, int(elapsed_seconds // 60))
        minute_label = "minute" if stall_minutes == 1 else "minutes"
        detail = (
            f"DrumSep helper produced no progress/log output for {stall_minutes} {minute_label}; "
            f"treating as stalled (elapsed {elapsed_minutes} minutes"
        )
        if last_progress_percent is not None:
            detail += f", last progress {last_progress_percent}%"
        else:
            detail += ", last progress unknown"
        detail += ")"
        return detail

    with helper_stdout.open("w", encoding="utf-8", errors="replace") as stdout_fh, helper_stderr.open(
        "w", encoding="utf-8", errors="replace"
    ) as stderr_fh:
        process = subprocess.Popen(
            cmd,
            text=True,
            stdout=stdout_fh,
            stderr=stderr_fh,
            env=helper_env,
            **_windows_no_window_kwargs(),
        )
        print(f"drumsep_helper_pid={process.pid}", file=sys.stderr)
        start_time = time.monotonic()
        last_output_at = start_time
        last_percent = -1
        last_real_progress_percent: Optional[int] = None
        watched_paths = {
            "helper_log": helper_log,
            "helper_stdout": helper_stdout,
            "helper_stderr": helper_stderr,
        }
        last_signatures = {name: helper_file_signature(path) for name, path in watched_paths.items()}
        while True:
            now = time.monotonic()
            rc = process.poll()
            observed_progress, batch_count, batch_total = helper_log_progress()
            if observed_progress is None:
                percent = 0
            else:
                percent = helper_inference_band_percent(observed_progress)
            progress_key = (percent, batch_count, batch_total)
            if progress_key != last_percent:
                if batch_total:
                    detail = f"DrumSep batches {batch_count}/{batch_total}"
                elif last_real_progress_percent is None:
                    detail = "Loading drum model..."
                else:
                    detail = "Splitting drum kit..."
                emit_progress(percent, detail)
                last_percent = progress_key
            file_activity_detected = False
            for name, path in watched_paths.items():
                signature = helper_file_signature(path)
                if signature != last_signatures[name]:
                    last_signatures[name] = signature
                    file_activity_detected = True
            if observed_progress is not None and observed_progress != last_real_progress_percent:
                last_real_progress_percent = observed_progress
                file_activity_detected = True
            if file_activity_detected:
                last_output_at = now
            if rc is not None:
                break
            if now - last_output_at > DRUMSEP_HELPER_NO_OUTPUT_STALL_SECONDS:
                process.kill()
                try:
                    process.wait(timeout=5)
                except Exception:
                    pass
                detail = format_helper_stall_detail(now - start_time, last_real_progress_percent)
                print(f"timing_utc={_ts()} drumsep_helper_stalled_detail={detail}", file=sys.stderr)
                return False, {}, "drumsep_helper_failed", detail
            time.sleep(DRUMSEP_HELPER_POLL_INTERVAL_SECONDS)

    completed_returncode = process.returncode

    helper_stdout_text = helper_stdout.read_text(encoding="utf-8", errors="replace") if helper_stdout.exists() else ""
    helper_stderr_text = helper_stderr.read_text(encoding="utf-8", errors="replace") if helper_stderr.exists() else ""
    print(f"timing_utc={_ts()} drumsep_helper_returncode={completed_returncode}", file=sys.stderr)
    if helper_stdout_text:
        print("drumsep_helper_stdout_begin", file=sys.stderr)
        print(helper_stdout_text.rstrip(), file=sys.stderr)
        print("drumsep_helper_stdout_end", file=sys.stderr)
    if helper_stderr_text:
        print("drumsep_helper_stderr_begin", file=sys.stderr)
        print(helper_stderr_text.rstrip(), file=sys.stderr)
        print("drumsep_helper_stderr_end", file=sys.stderr)

    try:
        result_data = json.loads(result_json.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, {}, "drumsep_helper_failed", f"failed reading helper result JSON: {type(exc).__name__}: {exc}"

    if completed_returncode != 0 or not result_data.get("ok"):
        reason = str(result_data.get("error_reason") or "drumsep_helper_failed")
        detail_parts = [str(result_data.get("message") or reason)]
        for key in (
            "expected_stems",
            "found_stems",
            "found_files",
            "output_dir",
            "model_id",
            "yaml_path",
            "yaml_resolution",
            "yaml_top_level_keys",
            "yaml_training_instruments",
            "yaml_target_instrument",
            "output_validation_reason",
            "drumsep_mps_all_targets_route",
            "backend_runtime",
            "audio_separator_version",
            "requested_device",
            "effective_device",
            "model_device",
            "direct_demix_keys",
            "error_hint",
            "guidance",
            "gpu_low_vram",
            "gpu_total_memory_gib",
            "gpu_device_name",
        ):
            value = result_data.get(key)
            if value in (None, "", [], {}):
                continue
            if isinstance(value, list):
                rendered = ",".join(str(item) for item in value)
            else:
                rendered = str(value)
            detail_parts.append(f"{key}={rendered}")
        detail = " | ".join(detail_parts)
        return False, {}, reason, detail

    if cuda_uuid and (result_data.get("model_device") != "cuda:0"
                      or result_data.get("effective_device") not in {"cuda", "cuda:0"}):
        return False, {}, "drumsep_cuda_device_mismatch", str(result_data.get("model_device"))
    raw_stems = result_data.get("stems") or {}
    if not isinstance(raw_stems, dict):
        return False, {}, "drumsep_output_count_mismatch", "helper result stems is not an object"

    key_to_reaper = {
        "kick": "kick",
        "snare": "snare",
        "toms": "toms",
        "hihat": "hi-hat",
        "ride": "ride",
        "crash": "crash",
    }
    reaper_stems: Dict[str, str] = {}
    for source_key, reaper_key in key_to_reaper.items():
        value = raw_stems.get(source_key)
        if not value:
            return False, {}, "drumsep_output_count_mismatch", f"missing helper stem: {source_key}"
        path = _resolve_stem_path(output_root, str(value))
        if not path.exists():
            return False, {}, "drumsep_output_count_mismatch", f"helper stem missing on disk: {path}"
        target = output_root / f"{reaper_key}.wav"
        if path.resolve() != target.resolve():
            if target.exists():
                target.unlink()
            shutil.move(str(path), str(target))
        reaper_stems[reaper_key] = str(target)
        print(f"  {reaper_key}:  {target}", file=sys.stderr)

    for key in (
        "drumsep_mps_all_targets_route",
        "mps_fallback_enabled",
        "pytorch_mps_fallback_env",
        "output_validation_reason",
        "expected_stems",
        "found_stems",
        "backend_runtime",
        "audio_separator_version",
        "requested_device",
        "effective_device",
        "model_device",
        "gpu_device_name",
        "direct_demix_keys",
    ):
        value = result_data.get(key)
        if isinstance(value, list):
            value = ",".join(str(item) for item in value)
        if value not in (None, ""):
            print(f"{key}={value}", file=sys.stderr)
    _emit_drumsep_directml_adapter_name(result_data)

    print(f"timing_utc={_ts()} drumsep_helper_ok=true", file=sys.stderr)
    return True, reaper_stems, "", ""


def _prepend_path(path_value: str) -> None:
    current_path = os.environ.get("PATH", "")
    path_parts = current_path.split(os.pathsep) if current_path else []
    normalized = path_value.lower()
    if normalized not in {part.lower() for part in path_parts if part}:
        os.environ["PATH"] = path_value + (os.pathsep + current_path if current_path else "")


def _ensure_runtime_ffmpeg_wrapper(runtime_base: Path, ffmpeg_path: Path) -> Optional[Path]:
    if os.name == "nt":
        return ffmpeg_path
    if ffmpeg_path.name == "ffmpeg":
        return ffmpeg_path

    wrapper_dir = runtime_base / "bin"
    wrapper_path = wrapper_dir / "ffmpeg"
    try:
        wrapper_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        return None

    target = str(ffmpeg_path)
    try:
        if wrapper_path.exists() or wrapper_path.is_symlink():
            try:
                if wrapper_path.is_symlink() and os.readlink(wrapper_path) == target:
                    return wrapper_path
            except Exception:
                pass
            wrapper_path.unlink()
        os.symlink(target, wrapper_path)
        return wrapper_path
    except Exception:
        script_body = "#!/bin/sh\nexec " + shlex.quote(target) + " \"$@\"\n"
        try:
            wrapper_path.write_text(script_body, encoding="utf-8")
            wrapper_path.chmod(0o755)
            return wrapper_path
        except Exception:
            return None


def _candidate_ffmpeg_paths() -> List[Path]:
    candidates: List[Path] = []
    seen: Set[str] = set()

    def add(path_value: Optional[str | Path]) -> None:
        if not path_value:
            return
        try:
            path = Path(path_value).expanduser()
        except Exception:
            return
        key = str(path).lower()
        if key in seen:
            return
        seen.add(key)
        candidates.append(path)

    for env_key in ("STEMWERK_FFMPEG_PATH", "FFMPEG_PATH", "IMAGEIO_FFMPEG_EXE"):
        add(os.environ.get(env_key))

    for runtime_base in _runtime_base_candidates():
        add(runtime_base / "ffmpeg" / "bin" / "ffmpeg.exe")
        add(runtime_base / "ffmpeg" / "ffmpeg.exe")
        add(runtime_base / "bin" / "ffmpeg.exe")
        add(runtime_base / "ffmpeg" / "bin" / "ffmpeg")
        add(runtime_base / "ffmpeg" / "ffmpeg")
        add(runtime_base / "bin" / "ffmpeg")
        bootstrap_values = _read_simple_env_file(runtime_base / "state" / "bootstrap.env")
        add(bootstrap_values.get("FFMPEG_PATH"))
        add(bootstrap_values.get("FFMPEG"))
        add(bootstrap_values.get("MANAGED_FFMPEG_PATH"))
        capabilities_values = _read_simple_env_file(runtime_base / "state" / "capabilities.env")
        add(capabilities_values.get("FFMPEG_PATH"))
        add(capabilities_values.get("FFMPEG"))
        add(capabilities_values.get("MANAGED_FFMPEG_PATH"))

    exe_dir = Path(sys.executable).resolve().parent
    add(exe_dir / "ffmpeg.exe")
    add(exe_dir.parent / "ffmpeg" / "bin" / "ffmpeg.exe")

    found = shutil.which("ffmpeg")
    add(found)

    return candidates


def _configure_ffmpeg_runtime() -> Tuple[Optional[Path], Optional[Path], Optional[str]]:
    for candidate in _candidate_ffmpeg_paths():
        try:
            if not candidate.exists() or candidate.is_dir():
                continue
        except Exception:
            continue

        candidate_str = str(candidate.resolve())
        runtime_base = _runtime_base_candidates()[0] if _runtime_base_candidates() else Path.home() / ".local" / "share" / "STEMwerk"
        wrapper = _ensure_runtime_ffmpeg_wrapper(runtime_base, Path(candidate_str))
        path_prefix = str(wrapper.parent if wrapper else Path(candidate_str).parent)
        _prepend_path(path_prefix)
        os.environ["STEMWERK_FFMPEG_PATH"] = candidate_str
        os.environ["FFMPEG_PATH"] = candidate_str
        os.environ["IMAGEIO_FFMPEG_EXE"] = candidate_str
        return Path(candidate_str), wrapper, path_prefix
    return None, None, None


def _default_model_cache_dir() -> Path:
    override = os.environ.get("AUDIO_SEPARATOR_MODEL_DIR")
    if override:
        return Path(override).expanduser()

    home = Path.home()
    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA")
        base = (Path(local_appdata) if local_appdata else home / "AppData" / "Local") / "STEMwerk"
        # A model folder chosen in Windows Setup is recorded here.
        try:
            saved = Path((base / "state" / "model_dir.txt").read_text(encoding="utf-8-sig").strip())
        except (OSError, UnicodeError):
            saved = None
        if saved is not None and saved.is_absolute():
            return saved
        return base / "models"

    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "STEMwerk" / "models"

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        return Path(xdg_data_home) / "STEMwerk" / "models"
    return home / ".local" / "share" / "STEMwerk" / "models"


def _configure_model_cache_runtime() -> Path:
    model_dir = _default_model_cache_dir()
    try:
        model_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    os.environ["AUDIO_SEPARATOR_MODEL_DIR"] = str(model_dir)
    return model_dir


def emit_progress(percent: float, stage: str = ""):
    """Output progress in machine-readable format for Lua to parse."""
    line = f"PROGRESS:{int(percent)}:{stage}\n"
    global _progress_file
    if _progress_file is not None:
        try:
            _progress_file.write(line)
            _progress_file.flush()
        except Exception:
            pass
    try:
        sys.stdout.write(line)
        sys.stdout.flush()
    except Exception:
        pass


def emit_phase(phase_name: str):
    """Write timestamped phase markers to a per-job JSONL file."""
    global _phase_file
    if _phase_file is None:
        return
    event = {
        "time": time.time(),
        "phase": phase_name,
    }
    run_id = os.environ.get("STEMWERK_RUN_ID")
    job_id = os.environ.get("STEMWERK_JOB_ID")
    if run_id and job_id:
        event.update(run_id=run_id, job_id=job_id)
    stage = re.match(r"(?:vocal_dereverb_)?stage([12])_", phase_name)
    if stage:
        event["stage_index"] = int(stage[1])
    try:
        _phase_file.write(json.dumps(event, separators=(",", ":")) + "\n")
        _phase_file.flush()
    except Exception:
        pass


def _split_list(value: Optional[str]) -> List[str]:
    if not value:
        return []
    text = str(value)
    for sep in (";", "\n", "\t", " "):
        text = text.replace(sep, ",")
    return [part.strip() for part in text.split(",") if part.strip()]


def _resolve_normal_runtime_device(device_preference: str) -> Tuple[str, str, str, List[str]]:
    requested = str(device_preference or "auto")
    resolved = requested
    live_devices = get_available_devices()
    live_device_ids = [str(dev.get("id", "")) for dev in live_devices]
    print(f"STEMWERK_DIAG requested_device={requested}", file=sys.stderr)

    if requested == "auto":
        preferred = None
        if _is_darwin_arm64():
            preferred = next((dev for dev in live_devices if str(dev.get("id", "")).strip().lower() == "mps"), None)
        if sys.platform.startswith("linux"):
            preferred = preferred or _prefer_linux_amd_device(live_devices, _get_skip_ids())
        if preferred:
            resolved = preferred.get("id") or "auto"
            print(
                f"STEMWERK_DIAG auto_selected_preferred={resolved} ({preferred.get('name','')})",
                file=sys.stderr,
            )
        else:
            try:
                dev_id, dev_name = select_device("auto")
                print(f"STEMWERK_DIAG auto_selected={dev_id} ({dev_name})", file=sys.stderr)
                resolved = dev_id
            except Exception:
                resolved = "auto"
    preview_device_id = resolved
    preview_device_name = ""
    try:
        preview_device_id, preview_device_name = select_device(resolved)
    except Exception as exc:
        print(f"normal_workflow_backend_preview_error={type(exc).__name__}:{exc}", file=sys.stderr)

    return requested, resolved, f"{preview_device_id}|{preview_device_name}", live_device_ids


def _is_unexpected_cpu_downgrade(requested_device: str, preview_device: str) -> bool:
    requested = str(requested_device or "auto").strip().lower()
    effective = str(preview_device or "").strip().lower()
    if effective != "cpu":
        return False
    return requested not in ("", "auto", "cpu")


def _is_another_device(requested_device: str, preview_device: str) -> bool:
    """A chosen device that is gone: the CPU, or a card with another number, would do the work."""
    if _is_unexpected_cpu_downgrade(requested_device, preview_device):
        return True
    requested = re.fullmatch(r"(cuda|directml):(\d+)", str(requested_device or "").strip().lower())
    effective = re.fullmatch(r"(cuda|directml)(?::(\d+))?", str(preview_device or "").strip().lower())
    return bool(requested and effective and int(requested[2]) != int(effective[2] or 0))


def _map_reaper_stems_from_result(result: Any, output_root: Path) -> Dict[str, str]:
    reaper_stems: Dict[str, str] = {}
    for stem_name, stem_path in result.stems.items():
        abs_path = _resolve_stem_path(output_root, stem_path)
        if not abs_path.exists():
            raise FileNotFoundError(f"Expected separated stem not found: {abs_path}")

        target_name = str(stem_name).strip().casefold()
        if not target_name:
            raise ValueError(f"Separated stem has an empty identity: {abs_path}")
        if target_name in reaper_stems:
            raise ValueError(f"Duplicate separated stem identity: {target_name}")

        new_path = abs_path.parent / f"{target_name}.wav"
        if abs_path != new_path:
            if new_path.exists():
                os.remove(new_path)
            shutil.move(str(abs_path), str(new_path))

        reaper_stems[target_name] = str(new_path)
        print(f"  {target_name}:  {new_path}", file=sys.stderr)

    return reaper_stems


def _get_device_skips() -> List[Dict[str, str]]:
    _require_core()
    skips = getattr(core_devices, "_DEVICE_SKIPS", None)
    if not skips:
        return []
    return [dict(item) for item in skips]


def _get_skip_ids() -> Set[str]:
    ids: Set[str] = set()
    for s in _get_device_skips():
        sid = s.get("id", "")
        if sid:
            ids.add(sid)
    return ids


def _prefer_linux_amd_device(devices: List[Dict[str, str]], skip_ids: Set[str]) -> Optional[Dict[str, str]]:
    if not devices:
        return None
    candidates = [
        d
        for d in devices
        if d.get("id") not in ("auto", "cpu") and d.get("id") not in skip_ids
    ]
    if not candidates:
        return None

    def score(dev: Dict[str, str]) -> int:
        name = (dev.get("name") or "").lower()
        sc = 0
        if "radeon rx" in name or " rx " in name or name.startswith("rx "):
            sc += 3
        if "radeon" in name and "graphics" not in name:
            sc += 1
        if "graphics" in name and "rx" not in name:
            sc -= 1
        if "780m" in name:
            sc -= 2
        return sc

    return max(candidates, key=score)


def _clean_env() -> Dict[str, str]:
    env = dict(os.environ)
    for key in (
        "HIP_VISIBLE_DEVICES",
        "HSA_OVERRIDE_GFX_VERSION",
        "ROCR_VISIBLE_DEVICES",
        "CUDA_VISIBLE_DEVICES",
        "PYTHONPATH",
        "PYTHONHOME",
    ):
        env.pop(key, None)
    env["ORT_DISABLE_TELEMETRY"] = "1"
    return env


def _path_text(value: str | Path | None) -> str:
    return str(value or "").replace("\\", "/").strip().lower()


def _split_path_value(value: str | None) -> List[str]:
    parts: List[str] = []
    for part in str(value or "").split(os.pathsep):
        text = part.strip()
        if text:
            parts.append(text)
    return parts


def _dedupe_path_parts(parts: List[str]) -> List[str]:
    seen: Set[str] = set()
    deduped: List[str] = []
    for part in parts:
        normalized = _path_text(part)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        deduped.append(part)
    return deduped


def _filter_path_parts(parts: List[str], blocked_roots: List[str | Path]) -> List[str]:
    blocked = [root for root in blocked_roots if str(root or "").strip()]
    if not blocked:
        return _dedupe_path_parts(parts)
    filtered: List[str] = []
    for part in parts:
        if not str(part or "").strip():
            continue
        if any(_path_is_within_root(part, root) for root in blocked):
            continue
        filtered.append(part)
    return _dedupe_path_parts(filtered)


def _path_is_within_root(child: str | Path | None, root: str | Path | None) -> bool:
    child_text = str(child or "").strip()
    root_text = str(root or "").strip()
    if not child_text or not root_text:
        return False
    if child_text.endswith(" (deleted)"):
        child_text = child_text[:-10]
    try:
        child_path = Path(child_text).expanduser().resolve(strict=False)
        root_path = Path(root_text).expanduser().resolve(strict=False)
        child_path.relative_to(root_path)
        return True
    except (OSError, RuntimeError, ValueError):
        try:
            child_path = Path(os.path.abspath(os.path.expanduser(child_text)))
            root_path = Path(os.path.abspath(os.path.expanduser(root_text)))
            child_path.relative_to(root_path)
            return True
        except (OSError, RuntimeError, ValueError):
            return False


def _first_path_within_root(paths: List[str], root: str | Path | None) -> str:
    for path in paths:
        if _path_is_within_root(path, root):
            return str(path)
    return ""


def _ld_path_entry_within_root(ld_library_path: str | None, root: str | Path | None) -> str:
    return _first_path_within_root(_split_path_value(ld_library_path), root)


def _runtime_venv_root(runtime_python: Path) -> Path:
    return Path(runtime_python).expanduser().parent.parent


def _runtime_bin_dir(runtime_venv: Path) -> Path:
    return Path(runtime_venv) / ("Scripts" if os.name == "nt" else "bin")


def _runtime_cuda_library_dirs(runtime_venv: Path) -> List[str]:
    runtime_venv = Path(runtime_venv).expanduser()
    candidates: List[str] = []
    for pattern in (
        "lib/python*/site-packages/torch/lib",
        "lib/python*/site-packages/nvidia/*/lib",
    ):
        for path in sorted(runtime_venv.glob(pattern)):
            if path.is_dir():
                candidates.append(str(path))
    return _dedupe_path_parts(candidates)


def build_drumsep_subprocess_env(
    base_env: Dict[str, str],
    runtime_python: Path,
    runtime_venv: Path,
    selected_backend: str,
) -> tuple[Dict[str, str], Dict[str, str]]:
    env = dict(base_env or {})
    backend = str(selected_backend or "").strip().lower()
    main_venv_root = Path(sys.executable).expanduser().parent.parent
    runtime_python = Path(runtime_python).expanduser()
    runtime_venv = Path(runtime_venv).expanduser()
    runtime_bin = str(_runtime_bin_dir(runtime_venv))
    runtime_venv_text = _path_text(runtime_venv)
    profile = "cpu_isolated" if backend == "cpu" else (f"{backend}_isolated" if backend else "helper_isolated")

    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONOPTIMIZE", None)
    env["ORT_DISABLE_TELEMETRY"] = "1"
    env["VIRTUAL_ENV"] = str(runtime_venv)

    if backend == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["NVIDIA_VISIBLE_DEVICES"] = ""
        env.pop("HIP_VISIBLE_DEVICES", None)
        env.pop("ROCR_VISIBLE_DEVICES", None)
        env.pop("HSA_OVERRIDE_GFX_VERSION", None)

    path_parts = _split_path_value(env.get("PATH"))
    path_parts = _filter_path_parts(path_parts, [main_venv_root, runtime_venv])
    env["PATH"] = os.pathsep.join([runtime_bin] + path_parts) if path_parts else runtime_bin

    ld_library_parts = _split_path_value(env.get("LD_LIBRARY_PATH"))
    ld_library_parts = _filter_path_parts(ld_library_parts, [main_venv_root])
    if backend == "cuda":
        runtime_cuda_libs = _runtime_cuda_library_dirs(runtime_venv)
        ld_library_parts = _dedupe_path_parts(runtime_cuda_libs + ld_library_parts)
    if ld_library_parts:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(ld_library_parts)
    else:
        env.pop("LD_LIBRARY_PATH", None)

    main_venv_ld_path = _ld_path_entry_within_root(env.get("LD_LIBRARY_PATH"), main_venv_root)
    sanitized_path = _split_path_value(env.get("PATH"))
    diagnostics = {
        "drumsep_subprocess_env_profile": profile,
        "drumsep_helper_device_arg": backend or "unknown",
        "drumsep_python_optimize": "inherited_removed",
        "drumsep_python": str(runtime_python),
        "drumsep_virtual_env": str(runtime_venv),
        "drumsep_cuda_visible_devices": str(env.get("CUDA_VISIBLE_DEVICES", "")),
        "drumsep_nvidia_visible_devices": str(env.get("NVIDIA_VISIBLE_DEVICES", "")),
        "drumsep_ld_library_path_contains_main_venv": "yes" if main_venv_ld_path else "no",
        "drumsep_cuda_ld_library_path_contains_main_venv": "yes" if backend == "cuda" and main_venv_ld_path else "no",
        "drumsep_cuda_main_venv_leak_path": main_venv_ld_path if backend == "cuda" else "",
        "drumsep_cuda_helper_runtime_venv": str(runtime_venv) if backend == "cuda" else "",
        "drumsep_cuda_runtime_lib_dirs": "|".join(_runtime_cuda_library_dirs(runtime_venv)) if backend == "cuda" else "",
        "drumsep_path_starts_with_drumsep_venv": "yes" if sanitized_path and _path_text(sanitized_path[0]) == _path_text(runtime_bin) else "no",
    }
    return env, diagnostics


def _probe_cuda_helper_isolation(runtime_python: Path, *, cuda_uuid: str = "") -> tuple[bool, str, str]:
    if not str(runtime_python or "").strip() or not runtime_python.exists():
        return False, "cuda_helper_probe_runtime_missing", str(runtime_python or "")
    runtime_venv = _runtime_venv_root(runtime_python)
    env, diagnostics = build_drumsep_subprocess_env(_clean_env(), runtime_python, runtime_venv, "cuda")
    if diagnostics.get("drumsep_cuda_ld_library_path_contains_main_venv") != "no":
        return (
            False,
            "cuda_helper_isolation_failed_main_venv_cudnn_leak",
            diagnostics.get("drumsep_cuda_main_venv_leak_path") or "sanitized_ld_library_path_contains_main_venv",
        )

    if cuda_uuid:
        env["CUDA_VISIBLE_DEVICES"] = cuda_uuid
    main_venv_root = Path(sys.executable).expanduser().parent.parent
    probe_code = r"""
import json
import os
from pathlib import Path

os.environ["ORT_DISABLE_TELEMETRY"] = "1"
from audio_separator.separator import Separator
import torch

tensor = torch.ones((1, 1, 8, 8), device="cuda:0")
weight = torch.ones((1, 1, 3, 3), device="cuda:0")
torch.nn.functional.conv2d(tensor, weight)
torch.cuda.synchronize()
maps = ""
try:
    maps = Path("/proc/self/maps").read_text(encoding="utf-8", errors="ignore")
except Exception:
    pass
cudnn_paths = sorted({
    line.rsplit(None, 1)[-1]
    for line in maps.splitlines()
    if "libcudnn" in line.lower() and "/" in line
})
print(json.dumps({
    "torch_file": str(getattr(torch, "__file__", "") or ""),
    "torch_cuda": str(getattr(torch.version, "cuda", "") or ""),
    "device_name": str(torch.cuda.get_device_name(0)),
    "cudnn_version": str(torch.backends.cudnn.version() or ""),
    "cudnn_paths": cudnn_paths,
    "virtual_env": str(os.environ.get("VIRTUAL_ENV", "")),
}))
"""
    try:
        completed = subprocess.run(
            [str(runtime_python), "-c", probe_code],
            text=True,
            capture_output=True,
            timeout=90,
            env=env,
            **_windows_no_window_kwargs(),
        )
    except Exception as exc:
        return False, "cuda_helper_probe_failed", f"{type(exc).__name__}:{exc}"

    combined = "\n".join(part for part in (completed.stdout, completed.stderr) if part).strip()
    lower = combined.lower()
    if "cudnngetlibconfig" in lower or "undefined symbol" in lower:
        return False, "cuda_helper_probe_failed_cudnn_symbol", combined[-1000:]
    if completed.returncode != 0:
        return False, "cuda_helper_probe_failed", combined[-1000:] or f"exit_{completed.returncode}"
    try:
        payload = json.loads((completed.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        return False, "cuda_helper_probe_invalid_output", f"{type(exc).__name__}:{combined[-500:]}"
    cudnn_paths = [str(path) for path in payload.get("cudnn_paths", [])]
    main_venv_cudnn_path = _first_path_within_root(cudnn_paths, main_venv_root)
    if main_venv_cudnn_path:
        return False, "cuda_helper_isolation_failed_main_venv_cudnn_leak", main_venv_cudnn_path
    untrusted_cudnn_paths = [path for path in cudnn_paths if not _path_is_within_root(path, runtime_venv)]
    if untrusted_cudnn_paths:
        return False, "cuda_helper_probe_untrusted_cudnn_source", "|".join(untrusted_cudnn_paths)
    detail = json.dumps(payload, sort_keys=True)
    print(f"drumsep_cuda_helper_cudnn_source={'|'.join(cudnn_paths) or 'torch_runtime_managed'}", file=sys.stderr)
    return True, "ok", detail


def _emit_drumsep_subprocess_env_diagnostics(diagnostics: Dict[str, str]) -> None:
    for key in (
        "drumsep_subprocess_env_profile",
        "drumsep_helper_device_arg",
        "drumsep_python",
        "drumsep_virtual_env",
        "drumsep_cuda_visible_devices",
        "drumsep_nvidia_visible_devices",
        "drumsep_ld_library_path_contains_main_venv",
        "drumsep_cuda_ld_library_path_contains_main_venv",
        "drumsep_cuda_main_venv_leak_path",
        "drumsep_cuda_helper_runtime_venv",
        "drumsep_cuda_runtime_lib_dirs",
        "drumsep_path_starts_with_drumsep_venv",
    ):
        print(f"{key}={diagnostics.get(key, '')}", file=sys.stderr)

def _run_cmd_lines(cmd: List[str]) -> List[str]:
    try:
        out = subprocess.check_output(
            cmd,
            stderr=subprocess.STDOUT,
            text=True,
            env=_clean_env(),
            **_windows_no_window_kwargs(),
        )
    except Exception:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _filter_rocm_lines(lines: List[str]) -> List[str]:
    keep: List[str] = []
    for line in lines:
        if re.search(r"(Marketing Name|Name:|gfx\d+|Device Type|Vendor Name)", line):
            keep.append(line.strip())
    return keep


def _get_rocm_host_lines() -> List[str]:
    lines: List[str] = []
    if shutil.which("rocminfo"):
        lines.extend(_filter_rocm_lines(_run_cmd_lines(["rocminfo"])))
    if shutil.which("rocm-smi"):
        smi = _run_cmd_lines(["rocm-smi"])
        for line in smi:
            if "GPU" in line or "gfx" in line or "Device" in line:
                lines.append(line)
    seen: Set[str] = set()
    out: List[str] = []
    for line in lines:
        if line not in seen:
            out.append(line)
            seen.add(line)
    return out


def _emit_env_diagnostics() -> None:
    keys = [
        "ROCM_PATH",
        "LD_LIBRARY_PATH",
        "HIP_VISIBLE_DEVICES",
        "HSA_OVERRIDE_GFX_VERSION",
        "ROCR_VISIBLE_DEVICES",
        "CUDA_VISIBLE_DEVICES",
    ]
    for key in keys:
        val = os.environ.get(key)
        if val is not None and val != "":
            print(f"STEMWERK_ENV\t{key}={val}")
        else:
            print(f"STEMWERK_ENV\t{key}=")


def _build_env_json() -> Dict[str, object]:
    env: Dict[str, object] = {
        "platform": platform.system(),
        "platform_machine": platform.machine(),
        "python": platform.python_version(),
        "python_version": platform.python_version(),
        "sys_executable": sys.executable,
        "python_executable": sys.executable,
        "pythonpath_env": os.environ.get("PYTHONPATH"),
        "ld_library_path_env": os.environ.get("LD_LIBRARY_PATH"),
        "mps_fallback_env": os.environ.get(MPS_FALLBACK_ENV),
        "torch": None,
        "torch_version": None,
        "torchaudio_version": None,
        "torch_file": None,
        "cuda_available": False,
        "cuda_count": 0,
        "mps_built": False,
        "mps_available": False,
        "selected_device": None,
        "directml_possible": importlib.util.find_spec("torch_directml") is not None,
        "rocm_path_exists": False,
        "torch_hip": None,
        "onnxruntime_version": None,
        "onnxruntime": None,
        "onnxruntime-gpu": None,
        "onnxruntime-directml": None,
        "onnxruntime-silicon": None,
        "cuda_device_props": [],
        "cuda_primary_total_memory_bytes": 0,
        "cuda_primary_device_name": None,
    }

    try:
        env["rocm_path_exists"] = bool(os.path.exists("/opt/rocm") or os.environ.get("ROCM_PATH"))
    except Exception:
        env["rocm_path_exists"] = False

    try:
        import torch

        env["torch"] = getattr(torch, "__version__", str(torch))
        env["torch_version"] = env["torch"]
        try:
            env["torch_file"] = getattr(torch, "__file__", None)
        except Exception:
            env["torch_file"] = None
        try:
            env["torch_hip"] = getattr(getattr(torch, "version", None), "hip", None)
        except Exception:
            env["torch_hip"] = None
        try:
            env["cuda_available"] = bool(torch.cuda.is_available())
        except Exception:
            env["cuda_available"] = False
        try:
            env["cuda_count"] = int(torch.cuda.device_count()) if env["cuda_available"] else 0
        except Exception:
            env["cuda_count"] = 0
        if env["cuda_available"]:
            device_props = []
            for idx in range(int(env["cuda_count"]) or 0):
                try:
                    props = torch.cuda.get_device_properties(idx)
                    info = {
                        "index": idx,
                        "name": getattr(props, "name", ""),
                        "total_memory": int(getattr(props, "total_memory", 0) or 0),
                    }
                    device_props.append(info)
                except Exception:
                    continue
            env["cuda_device_props"] = device_props
            if device_props:
                env["cuda_primary_total_memory_bytes"] = int(device_props[0].get("total_memory") or 0)
                env["cuda_primary_device_name"] = str(device_props[0].get("name") or "")
        try:
            env["mps_built"] = bool(
                getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_built()
            )
        except Exception:
            env["mps_built"] = False
        try:
            env["mps_available"] = bool(
                getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available()
            )
        except Exception:
            env["mps_available"] = False
    except Exception:
        pass

    try:
        import torchaudio

        env["torchaudio_version"] = getattr(torchaudio, "__version__", str(torchaudio))
    except Exception:
        pass

    try:
        try:
            from importlib.metadata import version as dist_version
        except Exception:
            from importlib_metadata import version as dist_version  # type: ignore

        def _dist(name: str) -> Optional[str]:
            try:
                return dist_version(name)
            except Exception:
                return None

        env["onnxruntime"] = _dist("onnxruntime")
        env["onnxruntime-gpu"] = _dist("onnxruntime-gpu")
        env["onnxruntime-directml"] = _dist("onnxruntime-directml")
        env["onnxruntime-silicon"] = _dist("onnxruntime-silicon")
        env["onnxruntime_version"] = (
            env["onnxruntime-silicon"]
            or env["onnxruntime-directml"]
            or env["onnxruntime-gpu"]
            or env["onnxruntime"]
        )
    except Exception:
        pass

    return env


def _emit_device_in_use(device: Optional[str], name: str) -> None:
    """Tell REAPER which device this run is about to use, for the progress window.

    Proof of what really ran follows at the end (``runtime_selected``) and replaces this.
    """
    try:
        runtime = core_devices.runtime_kind_for_device(device)
    except Exception:  # only a label: never a reason to fail the run
        return
    if runtime in {"cuda", "rocm", "directml", "mps"}:
        print(f"normal_workflow_device_in_use={runtime}|{str(name or '').strip()}", file=sys.stderr)


def _emit_runtime_diagnostics(selected_device: Optional[str]) -> Dict[str, object]:
    env = _build_env_json()
    env["selected_device"] = selected_device
    print(f"STEMWERK_DIAG python_executable={env.get('python_executable')}", file=sys.stderr)
    print(f"STEMWERK_DIAG python_version={env.get('python_version')}", file=sys.stderr)
    print(f"STEMWERK_DIAG platform={env.get('platform')} machine={env.get('platform_machine')}", file=sys.stderr)
    print(f"STEMWERK_DIAG torch_version={env.get('torch_version')}", file=sys.stderr)
    print(f"STEMWERK_DIAG torchaudio_version={env.get('torchaudio_version')}", file=sys.stderr)
    print(f"STEMWERK_DIAG onnxruntime_version={env.get('onnxruntime_version')}", file=sys.stderr)
    print(f"STEMWERK_DIAG cuda_available={env.get('cuda_available')}", file=sys.stderr)
    print(f"STEMWERK_DIAG cuda_count={env.get('cuda_count')}", file=sys.stderr)
    print(f"STEMWERK_DIAG cuda_primary_device_name={env.get('cuda_primary_device_name')}", file=sys.stderr)
    print(f"STEMWERK_DIAG cuda_primary_total_memory_bytes={env.get('cuda_primary_total_memory_bytes')}", file=sys.stderr)
    print(f"STEMWERK_DIAG cuda_primary_total_memory_gib={_format_gib(env.get('cuda_primary_total_memory_bytes'))}", file=sys.stderr)
    print(
        "STEMWERK_DIAG cuda_low_vram="
        + ("yes" if int(env.get("cuda_primary_total_memory_bytes") or 0) > 0 and int(env.get("cuda_primary_total_memory_bytes") or 0) <= LOW_VRAM_THRESHOLD_BYTES else "no"),
        file=sys.stderr,
    )
    print(f"STEMWERK_DIAG mps_built={env.get('mps_built')}", file=sys.stderr)
    print(f"STEMWERK_DIAG mps_available={env.get('mps_available')}", file=sys.stderr)
    print(f"STEMWERK_DIAG mps_fallback_env={env.get('mps_fallback_env')}", file=sys.stderr)
    print(f"STEMWERK_DIAG selected_device={selected_device}", file=sys.stderr)
    print(f"STEMWERK_DIAG effective_device={selected_device}", file=sys.stderr)
    return env


def _configure_mps_runtime_fallback(requested_device: str, resolved_device: str) -> bool:
    if resolved_device != "mps":
        return False
    os.environ.pop(MPS_FALLBACK_ENV, None)
    print(
        f"STEMWERK_DIAG mps_fallback_enabled=0 requested_device={requested_device} resolved_device={resolved_device}",
        file=sys.stderr,
    )
    print("STEMWERK_DIAG pytorch_mps_fallback_env=unset", file=sys.stderr)
    return True


def _classify_runtime_failure(
    exc: BaseException,
    traceback_text: str,
    requested_device: str,
    selected_device: str,
    model_name: str,
    env: Optional[Dict[str, object]] = None,
) -> Optional[Dict[str, object]]:
    text = "\n".join(
        part for part in (str(exc or ""), traceback_text or "") if part
    )
    lower = text.lower()
    is_mps_unsupported = (
        "output channels > 65536 not supported at the mps device" in lower
        or (
            "notimplementederror" in lower
            and "pytorch_enable_mps_fallback" in lower
            and "mps" in lower
        )
    )
    env = env or {}
    if is_mps_unsupported:
        details = {
            "requested_device": requested_device or "",
            "selected_device": selected_device or "",
            "effective_device": selected_device or "",
            "model": model_name or "",
            "torch_version": str(env.get("torch_version") or env.get("torch") or "unknown"),
            "platform": str(env.get("platform") or platform.system()),
            "platform_machine": str(env.get("platform_machine") or platform.machine()),
            "mps_built": str(env.get("mps_built")),
            "mps_available": str(env.get("mps_available")),
            "mps_fallback_env": str(env.get("mps_fallback_env") or os.environ.get(MPS_FALLBACK_ENV, "")),
            "mps_experimental": "yes",
            "mps_segment_size": str(MPS_DEMUCS_SEGMENT_SIZE),
            "mps_segment_policy": MPS_SEGMENT_POLICY,
            "mps_fallback_used": "no",
            "mps_fallback_reason": "mps_channel_limit",
        }
        return {
            "marker": MPS_UNSUPPORTED_MARKER,
            "details": details,
        }

    is_cuda_architecture_unsupported = (
        "no kernel image is available for execution on the device" in lower
    )
    is_cuda_failure = (
        is_cuda_architecture_unsupported
        or "cuda error: an illegal memory access was encountered" in lower
        or "illegal memory access was encountered" in lower
        or "cuda out of memory" in lower
    )
    if not is_cuda_failure:
        return None

    gpu_details = _extract_gpu_memory_details(env)
    if is_cuda_architecture_unsupported:
        reason = "cuda_architecture_unsupported"
    elif "cuda out of memory" in lower:
        reason = "cuda_out_of_memory"
    else:
        reason = "cuda_illegal_memory_access"
    details = {
        "requested_device": requested_device or "",
        "selected_device": selected_device or "",
        "effective_device": selected_device or "",
        "model": model_name or "",
        "torch_version": str(env.get("torch_version") or env.get("torch") or "unknown"),
        "platform": str(env.get("platform") or platform.system()),
        "platform_machine": str(env.get("platform_machine") or platform.machine()),
        "cuda_device_name": str(env.get("cuda_primary_device_name") or ""),
        "cuda_total_memory_bytes": str(gpu_details.get("cuda_total_memory_bytes") or ""),
        "cuda_total_memory_gib": str(gpu_details.get("cuda_total_memory_gib") or ""),
        "cuda_low_vram": str(gpu_details.get("cuda_low_vram") or ""),
        "guidance": CUDA_DKS_RUNTIME_GUIDANCE,
    }
    return {
        "marker": "STEMWERK_CUDA_RUNTIME_FAILURE",
        "error_reason": reason,
        "error_hint": CUDA_DKS_RUNTIME_GUIDANCE,
        "details": details,
    }


def _classify_model_failure_text(text: str) -> Optional[Dict[str, str]]:
    lower = str(text or "").lower()
    if not lower:
        return None
    if "not found in supported model files" in lower and "model file" in lower:
        return {
            "error_class": "model_mapping_failed",
            "error_hint": "Normal model setup failed internally. Save a Support Bundle and run Setup/Repair before retrying.",
            "model_cache_hint": "This is not an internet/DNS/proxy failure. STEMwerk passed an unsupported internal model id to audio-separator.",
            "model_url": "",
            "model_path": "",
        }

    has_timeout = any(
        token in lower
        for token in (
            "read timed out",
            "httpsconnectionpool",
            "max retries exceeded",
            "timeouterror",
        )
    )
    has_download = any(
        token in lower
        for token in (
            "dl.fbaipublicfiles.com",
            "connectionerror",
            "temporary failure in name resolution",
            "name or service not known",
            "certificate verify failed",
        )
    )
    has_checksum = "invalid checksum" in lower or ("checksum" in lower and ".th" in lower)

    url_match = re.search(r"(https?://[^\s'\"]+)", text or "")
    path_match = re.search(r"([^\r\n]*\.th)", text or "", flags=re.IGNORECASE)

    if has_checksum:
        return {
            "error_class": "model_checksum_failed",
            "error_hint": "Cached model file appears corrupted. Delete/redownload model cache.",
            "model_cache_hint": "Delete corrupted/partial files in the STEMwerk models folder and retry.",
            "model_url": url_match.group(1) if url_match else "",
            "model_path": path_match.group(1).strip() if path_match else "",
        }
    if has_timeout and (has_download or ".th" in lower):
        return {
            "error_class": "model_download_timeout",
            "error_hint": "Model download timed out. Check network/VPN/firewall or delete partial model cache and retry.",
            "model_cache_hint": "Delete corrupted/partial files in the STEMwerk models folder and retry.",
            "model_url": url_match.group(1) if url_match else "",
            "model_path": path_match.group(1).strip() if path_match else "",
        }
    if has_download:
        return {
            "error_class": "model_download_failed",
            "error_hint": "Model download failed. Check internet/DNS/proxy/VPN/firewall and retry.",
            "model_cache_hint": "Delete corrupted/partial files in the STEMwerk models folder and retry.",
            "model_url": url_match.group(1) if url_match else "",
            "model_path": path_match.group(1).strip() if path_match else "",
        }
    return None


def _classify_final_failure(
    exc: BaseException,
    traceback_text: str,
    requested_device: str,
    selected_device: str,
    model_name: str,
    env: Optional[Dict[str, object]] = None,
) -> Tuple[Optional[Dict[str, object]], Optional[Dict[str, str]]]:
    """Apply the final exception-handler precedence used by ``main``."""
    failure = _classify_runtime_failure(
        exc,
        traceback_text,
        requested_device,
        selected_device,
        model_name,
        env,
    )
    is_cuda_architecture_failure = (
        bool(failure)
        and failure.get("error_reason") == "cuda_architecture_unsupported"
    )
    model_failure = None
    if not is_cuda_architecture_failure:
        model_failure = _classify_model_failure_text(f"{exc}\n{traceback_text}")
    return failure, model_failure


def _parse_major_minor(version_text: Optional[str]) -> Tuple[int, int]:
    raw = str(version_text or "").strip()
    match = re.match(r"^\s*(\d+)\.(\d+)", raw)
    if not match:
        return (0, 0)
    return (int(match.group(1)), int(match.group(2)))


def _enable_torch_weights_only_compat(model_name: str, selected_device: str) -> bool:
    if not _is_demucs_model(model_name):
        print("STEMWERK_DIAG torch_weights_only_compat=off model_family=non_demucs", file=sys.stderr)
        return False

    try:
        import torch
    except Exception:
        print("STEMWERK_DIAG torch_weights_only_compat=off torch_import_failed=1", file=sys.stderr)
        return False

    torch_ver = str(getattr(torch, "__version__", ""))
    major, minor = _parse_major_minor(torch_ver)
    if major < 2 or (major == 2 and minor < 6):
        print(
            f"STEMWERK_DIAG torch_weights_only_compat=off torch_version={torch_ver} model={model_name} device={selected_device}",
            file=sys.stderr,
        )
        return False

    os.environ["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"
    print(
        f"STEMWERK_DIAG torch_weights_only_compat=enabled mode=TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD "
        f"torch_version={torch_ver} model={model_name} device={selected_device}",
        file=sys.stderr,
    )
    return True


def _log_device_diagnostics(devices: List[Dict[str, str]], env: Dict[str, object]) -> None:
    try:
        ids = [d.get("id", "") for d in devices]
        print(f"STEMWERK_DIAG devices={ids}", file=sys.stderr)
    except Exception:
        pass

    try:
        print(
            "STEMWERK_DIAG cuda_available="
            + str(env.get("cuda_available"))
            + " cuda_count="
            + str(env.get("cuda_count")),
            file=sys.stderr,
        )
    except Exception:
        pass

    try:
        if env.get("cuda_available"):
            import torch

            for i in range(torch.cuda.device_count()):
                print(f"STEMWERK_DIAG cuda_device_{i}={torch.cuda.get_device_name(i)}", file=sys.stderr)
    except Exception:
        pass

    try:
        if env.get("cuda_available"):
            import torch

            for i in range(torch.cuda.device_count()):
                try:
                    props = torch.cuda.get_device_properties(i)
                    info = {
                        "name": props.name,
                        "total_memory": getattr(props, "total_memory", None),
                        "multi_processor_count": getattr(props, "multi_processor_count", None),
                        "major": getattr(props, "major", None),
                        "minor": getattr(props, "minor", None),
                        "gcn_arch": getattr(props, "gcnArchName", None),
                        "pci_bus_id": getattr(props, "pciBusID", None),
                    }
                    print(f"STEMWERK_DIAG cuda_props_{i}={info}", file=sys.stderr)
                except Exception:
                    pass
    except Exception:
        pass


def list_devices_machine(skip_devices: Optional[Set[str]] = None):
    """Machine-readable dump for REAPER/Lua UIs (no JSON parser needed on Lua side)."""
    _require_core()
    devices = get_available_devices()
    if skip_devices:
        devices = [d for d in devices if d.get("id") not in skip_devices]

    print("STEMWERK_DEVICES_BEGIN")
    print("STEMWERK_ENV_BEGIN")
    _emit_env_diagnostics()
    print("STEMWERK_ENV_END")
    print("STEMWERK_HOST_VISIBLE_BEGIN")
    for d in devices:
        print(f"STEMWERK_DEVICE\t{d.get('id','')}\t{d.get('name','')}\t{d.get('type','')}")
    for card_id, _card, identity in _live_cards():
        print(f"STEMWERK_DEVICE_IDENTITY\t{card_id}\t{identity}")

    skips = _get_device_skips()
    skip_ids = set()
    for s in skips:
        sid = s.get("id", "")
        sname = s.get("name", "")
        reason = s.get("reason", "")
        reason = str(reason).replace("\t", " ")
        print(f"STEMWERK_DEVICE_SKIPPED\t{sid}\t{sname}\t{reason}")
        if sid:
            skip_ids.add(sid)

    preferred = None
    selected_device = None
    if sys.platform.startswith("linux"):
        preferred = _prefer_linux_amd_device(devices, skip_ids)
    if preferred:
        selected_device = preferred.get("id", "")
        print(f"STEMWERK_SELECTED_DEVICE\t{selected_device}\t{preferred.get('name','')}")
    else:
        try:
            dev_id, dev_name = select_device("auto")
            selected_device = dev_id
            print(f"STEMWERK_SELECTED_DEVICE\t{dev_id}\t{dev_name}")
        except Exception:
            pass

    if devices:
        print("STEMWERK_USABLE_BEGIN")
        for d in devices:
            print(f"STEMWERK_USABLE_GPU\t{d.get('id','')}\t{d.get('name','')}\t{d.get('type','')}")
        print("STEMWERK_USABLE_END")

    host_lines = _get_rocm_host_lines()
    for line in host_lines:
        print(f"STEMWERK_HOST_GPU\t{line}")
    print("STEMWERK_HOST_VISIBLE_END")

    env = _build_env_json()
    env["selected_device"] = selected_device
    print("STEMWERK_TORCH_VISIBLE_BEGIN")
    try:
        print(
            "STEMWERK_TORCH_INFO\tver="
            + str(env.get("torch"))
            + "\thip="
            + str(env.get("torch_hip"))
            + "\tcuda_available="
            + str(env.get("cuda_available"))
            + "\tcuda_count="
            + str(env.get("cuda_count")),
        )
    except Exception:
        pass
    try:
        if env.get("cuda_available"):
            import torch

            for i in range(torch.cuda.device_count()):
                print(f"STEMWERK_TORCH_GPU\tcuda:{i}\t{torch.cuda.get_device_name(i)}")
                try:
                    props = torch.cuda.get_device_properties(i)
                    info = {
                        "name": props.name,
                        "total_memory": getattr(props, "total_memory", None),
                        "multi_processor_count": getattr(props, "multi_processor_count", None),
                        "major": getattr(props, "major", None),
                        "minor": getattr(props, "minor", None),
                        "gcn_arch": getattr(props, "gcnArchName", None),
                        "pci_bus_id": getattr(props, "pciBusID", None),
                    }
                    print(f"STEMWERK_TORCH_PROP\tcuda:{i}\t{info}")
                except Exception:
                    pass
    except Exception:
        pass
    print("STEMWERK_TORCH_VISIBLE_END")
    _log_device_diagnostics(devices, env)
    print("STEMWERK_ENV_JSON " + json.dumps(env, ensure_ascii=False))
    for mode, selector, name, backend, identity in _plus_device_records():
        if not skip_devices or selector not in skip_devices:
            name = " ".join(name.split())
            print(f"STEMWERK_PLUS_DEVICE\t{mode}\t{selector}\t{backend}\t{identity}\t{name}")
    for mode, selector, name, identity, kind in _plus_directml_unavailable_records():
        name = " ".join(name.split())
        print(f"STEMWERK_PLUS_DEVICE\t{mode}\t{selector}\t{kind}\t{identity}\t{name}")
    print("STEMWERK_DEVICES_END")


def list_devices(skip_devices: Optional[Set[str]] = None):
    """List all available compute devices."""
    _require_core()
    devices = get_available_devices()
    if skip_devices:
        devices = [d for d in devices if d.get("id") not in skip_devices]
    print("Available devices:")
    for dev in devices:
        print(f"  {dev['id']}:  {dev['name']} ({dev['type']})")
    return devices


def check_installation():
    """Check if stemwerk-core and audio-separator are properly installed."""
    try:
        _disable_onnxruntime_telemetry()
        _require_core()
        from audio_separator.separator import Separator  # noqa: F401
        import torch

        print("audio-separator:  OK", file=sys.stderr)
        print(f"PyTorch: {torch.__version__}", file=sys.stderr)
        print(f"CUDA available: {torch.cuda.is_available()}", file=sys.stderr)

        if torch.cuda.is_available():
            for i in range(torch.cuda.device_count()):
                print(f"GPU {i}:  {torch.cuda.get_device_name(i)}", file=sys.stderr)

        try:
            import torch_directml
            print("DirectML:  Available", file=sys.stderr)
        except ImportError:
            print("DirectML: Not installed (pip install torch-directml)", file=sys.stderr)

        return True
    except ImportError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print("\nInstall with: pip install stemwerk-core", file=sys.stderr)
        return False


VOCALS_HQ_WORKFLOW_MODE = "vocals_hq"
VOCALS_HQ_SAMPLE_RATE = 44100
VOCALS_HQ_STEMS = {"vocals": "Vocals", "instrumental": "Instrumental"}
VOCALS_HQ_METADATA = "vocals_hq_source_metadata.json"

DEREVERB_WORKFLOW_MODE = "dereverb"
VOCAL_DEREVERB_WORKFLOW_MODE = "vocal_dereverb"
DEREVERB_MODEL_LOGICAL_ID = "dereverb"
DEREVERB_EXPECTED_STEMS = ("dry", "reverb")
# Exact output labels the MDX engine writes: "<input>_(<label>)_<model>.wav".
# The primary stem of Reverb HQ is "Reverb"; the secondary stem is the
# engine's "No " + primary stem. Identification is by this exact label only,
# never by searching the (user-controlled) source filename.
DEREVERB_STEM_LABELS = {"dry": "No Reverb", "reverb": "Reverb"}
DEREVERB_OUTPUT_FORMAT = "WAV"
# Both stems come from one engine pass over one input, so they must agree to
# within a few milliseconds of the source (resampling rounds to whole frames).
DEREVERB_DURATION_TOLERANCE_SECONDS = 0.01
DEREVERB_DURATION_TOLERANCE_FRAC = 0.0
DEREVERB_SOURCE_METADATA_FILENAME = "dereverb_source_metadata.json"


def _is_dereverb_mode(workflow_mode):
    return str(workflow_mode or "").strip().lower() == DEREVERB_WORKFLOW_MODE


def _is_vocal_dereverb_mode(workflow_mode):
    return str(workflow_mode or "").strip().lower() == VOCAL_DEREVERB_WORKFLOW_MODE


def _load_internal_module(module_name, filename):
    """Load a sibling _internal module (stdlib-only) by file path."""
    import importlib.util

    path = Path(__file__).resolve().parent / "_internal" / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_plus_model_catalog():
    return _load_internal_module("stemwerk_model_catalog_runtime", "stemwerk_model_catalog.py")


def _load_plus_wav_validation():
    return _load_internal_module("stemwerk_wav_validation_runtime", "stemwerk_wav_validation.py")


def _resolve_dereverb_model(model_cache_dir):
    """Resolve and fully verify the De-Reverb model in the managed cache (offline).

    Checks, in order: catalog identity, file present, size + SHA-256 against
    the catalog, then the MD5 that binds the file to the pinned MDX parameters.
    Returns {"primary", "spec", "engine_output"}. Raises RuntimeError with a
    stable reason when the model is absent, incomplete, invalid or has no
    pinned local loading spec. Never downloads anything and never substitutes
    another model.

    The reason names the condition L3 found: each outcome of `verify_model_asset` keeps its own word under
    the `dereverb_model_` prefix, so a declared asset whose pin cannot be checked is reported as
    `unpinned` and a file no declared identity owns as `unowned`, not collapsed into a content mismatch.
    Only `ok` proceeds to the MD5 binding step.
    """
    catalog = _load_plus_model_catalog()
    ident = catalog.resolve_model_identity(DEREVERB_MODEL_LOGICAL_ID)
    if not ident.get("resolved"):
        raise RuntimeError("dereverb_model_unresolved:%s" % DEREVERB_MODEL_LOGICAL_ID)
    primary = str(ident.get("primary_asset") or "").strip()
    if not primary:
        raise RuntimeError("dereverb_model_unresolved:no_primary_asset")
    model_path = Path(model_cache_dir) / primary
    status = catalog.verify_model_asset(str(model_path), primary)
    if status != "ok":
        # The word is L3's answer verbatim, so the reason cannot drift from the vocabulary.
        raise RuntimeError("dereverb_model_%s:%s" % (status, model_path))
    spec = catalog.local_mdx_spec(DEREVERB_MODEL_LOGICAL_ID)
    if spec is None:
        raise RuntimeError("dereverb_model_unresolved:no_local_mdx_spec")
    md5_status = catalog.verify_local_mdx_model(str(model_path), DEREVERB_MODEL_LOGICAL_ID)
    if md5_status == "missing":
        raise RuntimeError("dereverb_model_missing:%s" % model_path)
    if md5_status != "ok":
        raise RuntimeError("dereverb_model_hash_mismatch:%s" % model_path)
    return {"primary": primary, "spec": spec, "engine_output": dict(spec["engine_output"])}


def _fresh_dereverb_output_dir(output_root):
    """Create a fresh, isolated output directory for this run.

    Uses exclusive creation (exist_ok=False) with a pid+counter suffix so a
    stale directory from an earlier run can never be reused and pre-existing
    user files are never touched.
    """
    output_root.mkdir(parents=True, exist_ok=True)
    for counter in range(1, 10000):
        candidate = output_root / ("dereverb_%d_%d" % (os.getpid(), counter))
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError("dereverb_output_dir_exhausted:%s" % output_root)


def _extract_dereverb_stems(result, output_root, model_stem):
    """Take the dry/reverb outputs from the StemSeparator result, exactly.

    The core has already mapped each output by its exact "(label)" token.
    This re-checks that contract independently: exactly the keys dry+reverb
    (nothing missing, nothing extra), each file name ending in the exact
    "_(<label>)_<model>.wav" structure, and two distinct files.
    """
    stems = getattr(result, "stems", None)
    if not isinstance(stems, dict):
        raise ValueError("dereverb_result_invalid")
    actual = sorted(str(key) for key in stems)
    if actual != sorted(DEREVERB_EXPECTED_STEMS):
        raise RuntimeError(
            "dereverb_stems_incomplete:expected_%s:got_%s"
            % ("+".join(sorted(DEREVERB_EXPECTED_STEMS)), "+".join(actual) if actual else "none")
        )
    mapped = {}
    for key in DEREVERB_EXPECTED_STEMS:
        path = _resolve_stem_path(output_root, stems[key])
        suffix = "_(%s)_%s.wav" % (DEREVERB_STEM_LABELS[key], model_stem)
        if not path.name.endswith(suffix):
            raise ValueError("dereverb_unexpected_stem_label:%s:%s" % (key, path.name))
        if not os.path.lexists(path):
            raise FileNotFoundError("dereverb_stem_missing:%s" % path)
        mapped[key] = str(path)
    if len(set(mapped.values())) != len(mapped):
        raise ValueError("dereverb_duplicate_stem_path")
    return mapped


def _probe_dereverb_source(source_path):
    """Read source duration/sample-rate/channels, fail-closed."""
    import math

    import soundfile as sf

    path = Path(source_path)
    if not path.is_file():
        raise FileNotFoundError("dereverb_source_missing:%s" % path)
    try:
        info = sf.info(str(path))
    except Exception as exc:
        raise RuntimeError("dereverb_source_unreadable:%s" % type(exc).__name__)
    frames = int(getattr(info, "frames", 0) or 0)
    samplerate = int(getattr(info, "samplerate", 0) or 0)
    channels = int(getattr(info, "channels", 0) or 0)
    if frames <= 0:
        raise RuntimeError("dereverb_source_empty")
    if samplerate <= 0 or channels <= 0:
        raise RuntimeError("dereverb_source_invalid_layout")
    duration = frames / float(samplerate)
    if not (duration > 0 and math.isfinite(duration)):
        raise RuntimeError("dereverb_source_invalid_duration")
    return {"frames": frames, "samplerate": samplerate, "channels": channels, "duration": duration}


def _validate_and_finalize_dereverb_outputs(stems, output_root, source, engine_output):
    """Validate every output, then canonicalize to dry.wav + reverb.wav.

    Order matters and every step fails closed: layout safety (symlink,
    hardlink, outside the run directory, duplicates) -> unexpected entries in
    the run directory -> content (format, engine sample rate and channels,
    source duration, finite samples; silence is legitimate) -> dry/reverb
    frame-count parity -> atomic rename with rollback. Nothing is deleted.
    Returns (final_paths, per_stem_validation_results).
    """
    val = _load_plus_wav_validation()
    root = Path(output_root).resolve()
    keys = DEREVERB_EXPECTED_STEMS

    layout_reason = val.check_output_layout(stems, root, keys, canonical_filenames=False)
    if layout_reason:
        raise RuntimeError("dereverb_output_layout_invalid:%s" % layout_reason)

    allowed_names = {Path(stems[key]).name for key in keys}
    unexpected = val.find_unexpected_entries(root, allowed_names)
    if unexpected:
        raise RuntimeError("dereverb_unexpected_outputs:%s" % "+".join(unexpected))

    results = {}
    for key in keys:
        outcome = val.validate_wav(
            stems[key],
            expected_format=DEREVERB_OUTPUT_FORMAT,
            expected_samplerate=engine_output["samplerate"],
            expected_channels=engine_output["channels"],
            expected_duration=source["duration"],
            duration_tolerance_seconds=DEREVERB_DURATION_TOLERANCE_SECONDS,
            duration_tolerance_frac=DEREVERB_DURATION_TOLERANCE_FRAC,
        )
        if not outcome.ok:
            raise RuntimeError("dereverb_output_validation_failed:%s:%s" % (key, outcome.reason))
        results[key] = outcome
    if results["dry"].frames != results["reverb"].frames:
        raise RuntimeError(
            "dereverb_frame_count_mismatch:dry_%d:reverb_%d"
            % (results["dry"].frames, results["reverb"].frames)
        )

    renames = []
    for key in keys:
        src = Path(stems[key]).resolve()
        dst = root / ("%s.wav" % key)
        if src == dst:
            continue
        if os.path.lexists(dst):
            raise RuntimeError("dereverb_finalize_conflict:%s" % dst.name)
        renames.append((src, dst))
    done = []
    try:
        for src, dst in renames:
            os.rename(str(src), str(dst))
            done.append((src, dst))
    except OSError as exc:
        for src, dst in reversed(done):
            try:
                os.rename(str(dst), str(src))
            except OSError:
                pass
        raise RuntimeError("dereverb_finalize_failed:%s" % type(exc).__name__)
    final = {key: str(root / ("%s.wav" % key)) for key in keys}
    final_reason = val.check_output_layout(final, root, keys, canonical_filenames=True)
    if final_reason:
        raise RuntimeError("dereverb_output_layout_invalid:%s" % final_reason)
    return final, results


def _write_dereverb_source_metadata(output_root, input_path, source, engine_output, results):
    """Record the source's own format next to the outputs (additive evidence).

    The engine resamples to its own rate and converts mono to stereo, so the
    outputs do NOT keep the source's sample rate or channel count; later REAPER
    integration needs the original values. Written atomically; never replaces
    an existing file.
    """
    payload = {
        "schema": 1,
        "run_id": os.environ.get("STEMWERK_RUN_ID", ""),
        "source": {
            "path": str(input_path),
            "samplerate": source["samplerate"],
            "channels": source["channels"],
            "frames": source["frames"],
            "duration_seconds": source["duration"],
        },
        "engine_output": {
            "format": DEREVERB_OUTPUT_FORMAT,
            "samplerate": engine_output["samplerate"],
            "channels": engine_output["channels"],
            "frames": results["dry"].frames,
            "duration_seconds": results["dry"].duration,
        },
        "samplerate_preserved": source["samplerate"] == engine_output["samplerate"],
        "channels_preserved": source["channels"] == engine_output["channels"],
        "resampled_by_engine": source["samplerate"] != engine_output["samplerate"],
        "mono_converted_to_stereo": source["channels"] == 1 and engine_output["channels"] == 2,
    }
    target = Path(output_root) / DEREVERB_SOURCE_METADATA_FILENAME
    if os.path.lexists(target):
        raise RuntimeError("dereverb_finalize_conflict:%s" % target.name)
    temp = Path(output_root) / (DEREVERB_SOURCE_METADATA_FILENAME + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(str(temp), str(target))
    for key in ("samplerate_preserved", "channels_preserved", "resampled_by_engine", "mono_converted_to_stereo"):
        print(f"dereverb_{key}={'yes' if payload[key] else 'no'}", file=sys.stderr)
    return payload


def _emit_dereverb_failure_evidence(output_root):
    """List what a failed run left behind (names only); never deletes anything."""
    if output_root is None:
        return
    try:
        names = sorted(child.name for child in Path(output_root).iterdir())
    except Exception:
        return
    print(f"dereverb_failure_run_dir={output_root}", file=sys.stderr)
    print(f"dereverb_failure_run_dir_entries={'|'.join(names) if names else 'none'}", file=sys.stderr)
    print("dereverb_failure_outputs_preserved_for_inspection=yes", file=sys.stderr)


def _run_dereverb_route(args, model_cache_dir, device_preference, write_done, benchmark_sampler):
    """De-Reverb route: input -> Reverb HQ (local-only MDX-Net) -> dry + reverb."""
    import traceback

    print(f"De-Reverb route detected: workflow_mode={args.workflow_mode}", file=sys.stderr)
    print("workflow_mode=dereverb", file=sys.stderr)
    output_root = None
    runtime_env: Dict[str, object] = {}
    resolved_device = str(device_preference or "auto")
    primary = ""
    try:
        model = _resolve_dereverb_model(model_cache_dir)
        primary = model["primary"]
        print(f"dereverb_model={primary}", file=sys.stderr)
        print(f"dereverb_model_cache_dir={model_cache_dir}", file=sys.stderr)
        print("dereverb_model_loading=local_only_pinned", file=sys.stderr)
        input_path = str(Path(args.input).resolve())
        source = _probe_dereverb_source(input_path)
        engine_output = model["engine_output"]
        print(
            "dereverb_source_samplerate=%d dereverb_source_channels=%d dereverb_source_duration=%.6f"
            % (source["samplerate"], source["channels"], source["duration"]),
            file=sys.stderr,
        )
        print(
            "dereverb_engine_output_samplerate=%d dereverb_engine_output_channels=%d"
            % (engine_output["samplerate"], engine_output["channels"]),
            file=sys.stderr,
        )
    except Exception as exc:
        text = traceback.format_exc()
        print(f"ERROR: {exc}", file=sys.stderr)
        print(text, file=sys.stderr, end="" if text.endswith("\n") else "\n")
        emit_phase("python_error")
        if write_done:
            write_done("ERROR")
        return _finish_benchmark_run(benchmark_sampler, 1)

    # Same device policy as the Normal workflow: an explicitly requested
    # accelerator that is not available is refused, never silently downgraded.
    requested_device, resolved_device, preview_text, live_device_ids = _resolve_normal_runtime_device(device_preference)
    preview_device_id, _sep, preview_device_name = preview_text.partition("|")
    print(f"normal_workflow_backend_seen_device_request={requested_device}", file=sys.stderr)
    print(f"normal_workflow_live_device_ids={','.join(live_device_ids)}", file=sys.stderr)
    print(f"normal_workflow_backend_seen_device_resolved={resolved_device}", file=sys.stderr)
    print(f"normal_workflow_backend_preview_device={preview_device_id}", file=sys.stderr)
    print(f"normal_workflow_backend_preview_name={preview_device_name}", file=sys.stderr)
    backend = _resolve_normal_workflow_backend(resolved_device)
    print("workflow_source=normal", file=sys.stderr)
    print("route=dereverb", file=sys.stderr)
    print("stage=single_stage", file=sys.stderr)
    print(f"model_name={primary}", file=sys.stderr)
    print(f"device={resolved_device}", file=sys.stderr)
    print(f"backend={backend}", file=sys.stderr)
    if backend == "cpu" or str(resolved_device or "").strip().lower() == "cpu":
        _emit_cpu_device_identity()
    if _is_another_device(device_preference, preview_device_id):
        print("normal_workflow_backend_fallback_reason=live_runtime_cpu_only", file=sys.stderr)
        print(
            "Runtime device fallback blocked: the explicitly requested accelerator is unavailable in the live Stem Split runtime.",
            file=sys.stderr,
        )
        return 2

    try:
        output_root = _fresh_dereverb_output_dir(Path(args.output_dir).resolve())
        print(f"dereverb_output_dir={output_root}", file=sys.stderr)
        _configure_mps_runtime_fallback(device_preference, resolved_device)
        resolved_device = _apply_mps_experimental_policy(device_preference, resolved_device, primary)
        runtime_env = _emit_runtime_diagnostics(resolved_device)
        _enable_torch_weights_only_compat(primary, resolved_device)

        emit_phase("model_setup_start")
        sep = StemSeparator(
            model=primary,
            device=resolved_device,
            local_mdx_models={primary: model["spec"]},
        )
        emit_phase("model_setup_end")

        def dereverb_progress(pct, msg):
            emit_progress(pct, "De-Reverb: %s" % (msg or ""))

        sep.on_progress = dereverb_progress
        with _working_directory(output_root):
            emit_phase("separate_start")
            try:
                result = sep.separate(input_path, str(output_root), stems=DEREVERB_EXPECTED_STEMS)
            finally:
                _emit_normal_runtime_evidence(sep)
            emit_phase("separate_end")

        emit_phase("stem_write_start")
        mapped = _extract_dereverb_stems(result, output_root, primary.split(".")[0])
        final, results = _validate_and_finalize_dereverb_outputs(mapped, output_root, source, engine_output)
        _write_dereverb_source_metadata(output_root, input_path, source, engine_output, results)
        emit_phase("stem_write_end")

        print(json.dumps(final))
        emit_phase("python_done")
        if write_done:
            write_done("DONE")
        return _finish_benchmark_run(benchmark_sampler, 0)
    except KeyboardInterrupt:
        print("dereverb_cancelled=yes", file=sys.stderr)
        print("ERROR: dereverb_cancelled", file=sys.stderr)
        _emit_dereverb_failure_evidence(output_root)
        emit_phase("python_cancelled")
        if write_done:
            write_done("ERROR")
        return _finish_benchmark_run(benchmark_sampler, 130)
    except Exception as exc:
        traceback_text = traceback.format_exc()
        failure, model_failure = _classify_final_failure(
            exc,
            traceback_text,
            device_preference,
            resolved_device,
            primary,
            runtime_env,
        )
        if model_failure:
            print(f"STEMWERK_ERROR_CLASS={model_failure['error_class']}", file=sys.stderr)
            print(f"STEMWERK_ERROR_HINT={model_failure['error_hint']}", file=sys.stderr)
            print(f"STEMWERK_MODEL_CACHE_HINT={model_failure['model_cache_hint']}", file=sys.stderr)
            if model_failure.get("model_url"):
                print(f"STEMWERK_MODEL_URL={model_failure['model_url']}", file=sys.stderr)
            if model_failure.get("model_path"):
                print(f"STEMWERK_MODEL_PATH={model_failure['model_path']}", file=sys.stderr)
        if failure:
            if failure.get("error_reason"):
                print(f"error_reason={failure['error_reason']}", file=sys.stderr)
            if failure.get("error_hint"):
                print(f"error_hint={failure['error_hint']}", file=sys.stderr)
            print(failure["marker"], file=sys.stderr)
            for key, value in failure.get("details", {}).items():
                if value in (None, ""):
                    continue
                print(f"STEMWERK_MPS_CONTEXT {key}={value}", file=sys.stderr)
                print(f"STEMWERK_DIAG {key}={value}", file=sys.stderr)
        print(f"ERROR: {exc}", file=sys.stderr)
        print(traceback_text, file=sys.stderr, end="" if traceback_text.endswith("\n") else "\n")
        _emit_dereverb_failure_evidence(output_root)
        emit_phase("python_error")
        if write_done:
            write_done("ERROR")
        return _finish_benchmark_run(benchmark_sampler, 1)


def _requests_vocals_hq_asset(*names):
    requested = {name.strip().casefold().replace("\\", "/").rsplit("/", 1)[-1] for name in names}
    if VOCALS_HQ_WORKFLOW_MODE in requested:
        return True
    if not any("roformer" in name for name in requested):
        return False
    model = _load_plus_model_catalog().get_model(VOCALS_HQ_WORKFLOW_MODE)
    identities = {model["catalog_entry_name"].casefold(), model["display_name"].casefold()}
    for asset in model["assets"]:
        filename = Path(asset["file"].casefold())
        identities.update((filename.name, filename.stem))
    return bool(requested & identities)


def _read_vocals_hq_source(path):
    import numpy as np
    import soundfile as sf

    samples, rate = sf.read(str(path), dtype="float32", always_2d=True)
    frames, channels = samples.shape
    if frames <= 0 or rate <= 0 or channels not in (1, 2):
        raise ValueError("vocals_hq_source_invalid:expected nonempty mono or stereo audio")
    if not np.isfinite(samples).all():
        raise ValueError("vocals_hq_source_invalid:non-finite samples")
    metadata = {"path": str(path), "samplerate": rate, "channels": channels, "frames": frames}
    if rate != VOCALS_HQ_SAMPLE_RATE:
        from scipy.signal import resample_poly

        divisor = math.gcd(rate, VOCALS_HQ_SAMPLE_RATE)
        samples = resample_poly(samples, VOCALS_HQ_SAMPLE_RATE // divisor, rate // divisor, axis=0)
        target_frames = max(1, (frames * VOCALS_HQ_SAMPLE_RATE + rate // 2) // rate)
        samples = samples[:target_frames]
    if channels == 1:
        samples = np.repeat(samples, 2, axis=1)
    return samples, metadata


def _pad_vocals_hq_mix(mix, chunk_frames):
    import numpy as np

    if len(mix) < chunk_frames:
        return np.pad(mix, ((0, chunk_frames - len(mix)), (0, 0)))
    return mix


def _write_vocals_hq_outputs(run_dir, separated, frames, padded_frames):
    import numpy as np
    import soundfile as sf

    if not isinstance(separated, dict) or set(separated) != set(VOCALS_HQ_STEMS.values()):
        raise RuntimeError("vocals_hq_output_stems:expected Vocals and Instrumental")
    output = {key: str(run_dir / f"{key}.wav") for key in VOCALS_HQ_STEMS}
    for key, label in VOCALS_HQ_STEMS.items():
        stem = separated[label]
        if not isinstance(stem, np.ndarray) or stem.shape != (2, padded_frames):
            raise RuntimeError(f"vocals_hq_output_frames:{key}")
        with open(output[key], "xb") as handle:
            sf.write(handle, stem[:, :frames].T, VOCALS_HQ_SAMPLE_RATE, format="WAV", subtype="FLOAT")

    validator = _load_plus_wav_validation()
    reason = validator.check_output_layout(output, run_dir, tuple(VOCALS_HQ_STEMS))
    if reason:
        raise RuntimeError(f"vocals_hq_output_invalid:{reason}")
    extra = validator.find_unexpected_entries(run_dir, {Path(path).name for path in output.values()})
    if extra:
        raise RuntimeError(f"vocals_hq_output_invalid:unexpected_outputs:{','.join(extra)}")
    for key, path in output.items():
        result = validator.validate_wav(
            path, expected_format="WAV", expected_samplerate=VOCALS_HQ_SAMPLE_RATE, expected_channels=2,
        )
        if not result.ok:
            raise RuntimeError(f"vocals_hq_output_invalid:{key}:{result.reason}")
        if result.frames != frames:
            raise RuntimeError(f"vocals_hq_output_frames:{key}:{result.frames}_vs_{frames}")
    return output


_PLUS_MODEL_IDS = {"vocals_hq": ("vocals_hq",), "vocal_dereverb": ("vocals_hq", "dereverb")}


def _plus_package_version(distribution):
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(distribution)
    except PackageNotFoundError:
        return ""


def _plus_cpu_qualified():
    # B-1f and B-H3 are Linux CPU evidence. Darwin arm64 is qualified separately
    # in Phase 04 on Apple Silicon M1 8 GB. The Windows runtime ships
    # audio-separator 0.24.4 and is qualified on that build.
    if sys.platform == "win32":
        return _plus_package_version("audio-separator") == "0.24.4"
    is_supported_platform = sys.platform.startswith("linux") or (
        sys.platform == "darwin" and platform.machine() in {"arm64", "aarch64"}
    )
    return is_supported_platform and _plus_package_version("audio-separator") == "0.23.0"


def _plus_directml_qualified():
    # Qualified on Windows with a Radeon RX 9070; the adapter rule lives in the core.
    return (
        sys.platform == "win32"
        and _plus_package_version("audio-separator") == "0.24.4"
        and bool(_plus_package_version("torch-directml"))
    )


def _plus_directml_identity(index, name, names=()):
    """Two equal cards carry their number as well: when one is gone, nothing says which one is left."""
    count = list(names).count(name)
    return hashlib.sha256(repr(("directml", index, name) + ((count,) if count > 1 else ())).encode()).hexdigest()


def _follow_plus_card(selected, expected, workflow):
    """(number, identity) of the chosen card now; unchanged when it is not found, so that the check refuses it."""
    _require_core()
    if selected.startswith("directml"):
        names = core_devices.directml_adapters()
        old = int(selected.partition(":")[2] or 0)
        for index, name in enumerate(names):
            if names.count(name) == 1 and _plus_directml_identity(old, name) == expected:
                return f"directml:{index}", _plus_directml_identity(index, name)
        return selected, expected
    now = [row[1] for row in _plus_device_records() if row[0] == workflow and row[4] == expected]
    return (now[0] if len(now) == 1 else selected), expected


def _plus_directml_device_records():
    if not _plus_directml_qualified():
        return
    _require_core()
    try:
        names = core_devices.directml_adapters()
    except ValueError:
        return
    for workflow in _PLUS_MODEL_IDS:
        for index, name in enumerate(names):
            if not core_devices.directml_capability_error(name):
                yield workflow, f"directml:{index}", name, "directml", _plus_directml_identity(index, name, names)


def _plus_directml_unavailable_records():
    """GPUs the Plus workflows cannot use, so the screen can say so instead of hiding them."""
    if not _plus_directml_qualified():
        return
    _require_core()
    try:
        names = core_devices.directml_adapters()
    except ValueError:
        return
    for workflow in _PLUS_MODEL_IDS:
        for index, name in enumerate(names):
            problem = core_devices.directml_capability_problem(name)
            if problem and re.search(r"\b(radeon|intel)\b", name, re.IGNORECASE):
                # The suffix tells the screen which reason to show.
                kind = "directml_unavailable" if problem == "adapter" else f"directml_unavailable_{problem}"
                yield workflow, f"directml:{index}", name, _plus_directml_identity(index, name, names), kind


def _plus_mps_qualified(workflow, torch):
    return (
        workflow in {"vocals_hq", "vocal_dereverb"}
        and sys.platform == "darwin"
        and platform.machine() in {"arm64", "aarch64"}
        and bool(
            getattr(getattr(torch, "backends", None), "mps", None)
            and torch.backends.mps.is_built()
            and torch.backends.mps.is_available()
        )
        and _plus_package_version("audio-separator") == "0.23.0"
    )


def _plus_rocm_qualified(workflow, torch):
    # B-G3 and B-G4 qualified both Plus routes on this HIP build.
    return (
        workflow in {"vocals_hq", "vocal_dereverb"}
        and sys.platform.startswith("linux")
        and getattr(torch, "__version__", "") == "2.10.0+rocm7.0"
        and getattr(torch.version, "hip", "") == "7.0.51831"
        and _plus_package_version("audio-separator") == "0.23.0"
    )


def _plus_adapter_identity(props):
    uuid = getattr(props, "uuid", None)
    pci = tuple(getattr(props, key, None) for key in ("pci_domain_id", "pci_bus_id", "pci_device_id"))
    if not uuid and None in pci:
        return ""
    return hashlib.sha256(repr((str(uuid), pci, props.name, props.gcnArchName)).encode()).hexdigest()


# Each platform and workflow requires independent acceptance. Entries are
# (adapter name, compute capability) on the pinned CUDA runtime. B-P1b Linux
# qualified the RTX 3060 Laptop GPU (6 GiB) on native Linux: SHORT and full-track
# runs of both workflows on PyTorch 2.10.0+cu128 with audio-separator 0.23.0.
# Windows has no list: any NVIDIA card with enough memory runs them, see _plus_cuda_accepts.
_PLUS_RTX_3060_LAPTOP = ("NVIDIA GeForce RTX 3060 Laptop GPU", "8.6")
_PLUS_CUDA_QUALIFIED = {
    "linux": {"vocals_hq": {_PLUS_RTX_3060_LAPTOP}, "vocal_dereverb": {_PLUS_RTX_3060_LAPTOP}},
}


def _plus_cuda_accepts(workflow, adapter):
    if _plus_cuda_platform() == "win32":
        return core_devices.cuda_plus_memory_ok(adapter["vram_bytes"])
    qualified = _PLUS_CUDA_QUALIFIED.get(_plus_cuda_platform(), {})
    return (adapter["name"], adapter["compute_capability"]) in qualified.get(workflow, ())


def _require_plus_cuda_package():
    _require_core()
    required = core_devices.plus_cuda_runtime()[1]
    if _plus_package_version("audio-separator") != required:
        raise ValueError(f"the Plus CUDA route requires audio-separator {required}")


def _plus_cuda_platform():
    # WSL reports "linux" but runs the Windows NVIDIA driver; it has no CUDA acceptance.
    if sys.platform == "linux" and "microsoft" in platform.release().lower():
        return "wsl"
    return sys.platform


def _plus_cuda_candidates():
    _require_plus_cuda_package()
    return core_devices.discover_cuda_devices()


def _plus_cuda_device_records():
    if _plus_cuda_platform() not in {"linux", "win32"}:
        return
    try:
        adapters = _plus_cuda_candidates()
    except ValueError:
        return
    for workflow in _PLUS_MODEL_IDS:
        for adapter in adapters:
            if _plus_cuda_accepts(workflow, adapter):
                yield workflow, adapter["device"], adapter["name"], "cuda", adapter["identity"]


def _plus_device_records():
    """Advertise only workflow-qualified choices in the live runtime."""
    if _plus_cpu_qualified():
        for workflow in _PLUS_MODEL_IDS:
            yield workflow, "cpu", "CPU", "cpu", "cpu"
    yield from _plus_cuda_device_records()
    yield from _plus_directml_device_records()
    if sys.platform == "darwin" and platform.machine() in {"arm64", "aarch64"}:
        try:
            import torch
        except Exception:
            return
        for workflow in _PLUS_MODEL_IDS:
            if _plus_mps_qualified(workflow, torch):
                yield workflow, "mps", "Apple MPS", "mps", "mps"
        return
    if not sys.platform.startswith("linux"):
        return
    _require_core()
    if core_devices.has_rocm_gfx_override():
        return
    try:
        torch, adapters, arches = core_devices.discover_hip_devices()
    except ValueError:
        return
    for workflow in _PLUS_MODEL_IDS:
        if _plus_rocm_qualified(workflow, torch):
            for index, props in enumerate(adapters):
                if not core_devices.rx9070_capability_error(props, arches) and (identity := _plus_adapter_identity(props)):
                    yield workflow, f"cuda:{index}", props.name, "rocm", identity


def _run_plus_preflight(args):
    """Verify the launcher selection and catalog pins before rendering audio."""
    _disable_onnxruntime_telemetry()
    workflow = args.plus_preflight
    if not args.expected_workflow_adapter:
        print("DEVICE:missing_adapter_identity")
        return 2
    try:
        _resolve_plus_device(args.device, args.skip_devices, workflow, args.expected_workflow_adapter, report=False)
    except ValueError as exc:
        print(f"DEVICE:{exc}")
        return 2

    required = ["torch", "audio_separator", "numpy", "scipy", "soundfile", "ml_collections"]
    if workflow == "vocal_dereverb":
        required.extend(("onnx2torch", "onnx", "onnxruntime"))
    missing = [name for name in required if importlib.util.find_spec(name) is None]
    if missing:
        print("RUNTIME:missing Python modules: " + ", ".join(missing))
        return 2

    try:
        catalog = _load_plus_model_catalog()
        provision = _load_internal_module("stemwerk_model_provision_runtime", "stemwerk_model_provision.py")
        cache = _default_model_cache_dir()
        problems = []
        for model_id in _PLUS_MODEL_IDS[workflow]:
            model = catalog.get_model(model_id)
            if not model:
                raise ValueError(f"model missing from the local catalog: {model_id}")
            for asset in model["assets"]:
                path = cache / asset["file"]
                state = "symlink" if path.is_symlink() else provision.verify_file(
                    catalog, model, asset, str(path),
                )["state"]
                if state != "ok":
                    problems.append(f"{asset['file']}: {state}")
        if problems:
            print("MODEL:" + "\n".join(problems))
            return 2
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"MODEL:{exc}")
        return 2

    print("STEMWERK_PLUS_READY")
    return 0


def _select_plus_auto_record(workflow, skip_devices=""):
    """Select the best qualified device for a Plus workflow when Auto is requested."""
    skipped = set(_split_list(str(skip_devices or "").lower()))
    if "mps" not in skipped and sys.platform == "darwin" and platform.machine() in {"arm64", "aarch64"}:
        try:
            import torch
            if _plus_mps_qualified(workflow, torch):
                return "mps", "mps", "Apple MPS", "", "apple_silicon_mps"
        except Exception:
            pass
    records = [row for row in _plus_device_records() if row[0] == workflow]
    available = [row for row in records if row[1].lower() not in skipped]
    gpu_records = [row for row in available if row[3] in ("rocm", "cuda", "directml")]
    if gpu_records:
        if sys.platform.startswith("linux") and len(gpu_records) > 1:
            preferred = _prefer_linux_amd_device(
                [{"id": row[1], "name": row[2], "type": row[3]} for row in gpu_records],
                skipped,
            )
            if preferred:
                chosen = next((row for row in gpu_records if row[1] == preferred.get("id")), gpu_records[0])
                return chosen[1], chosen[3], chosen[2], chosen[4], f"qualified_{chosen[3]}_preferred"
        chosen = gpu_records[0]
        return chosen[1], chosen[3], chosen[2], chosen[4], f"qualified_{chosen[3]}_available"
    cpu_records = [row for row in available if row[3] == "cpu"]
    if cpu_records:
        had_gpu = any(row[3] in ("rocm", "cuda", "directml") for row in records)
        reason = "all_qualified_gpus_skipped" if had_gpu else "no_qualified_gpu_available"
        chosen = cpu_records[0]
        return chosen[1], chosen[3], chosen[2], chosen[4], reason
    raise ValueError(f"{workflow}_device_unsupported:no qualified device available for Auto")


def _resolve_plus_device(device, skip_devices, workflow, expected_adapter="", *, report=True):
    requested = device.strip().lower()
    error = f"{workflow}_device_unsupported"
    if requested == "auto":
        selected, auto_backend, _auto_name, _auto_identity, auto_reason = _select_plus_auto_record(
            workflow, skip_devices
        )
        if expected_adapter and expected_adapter != "cpu" and selected == "cpu":
            raise ValueError(f"{workflow}_device_unavailable:the visible adapter changed since selection")
        if report:
            print(f"plus_auto_selected={selected}", file=sys.stderr)
            print(f"plus_auto_backend={auto_backend}", file=sys.stderr)
            print(f"plus_auto_reason={auto_reason}", file=sys.stderr)
    else:
        selected = requested
    if selected in _split_list(skip_devices.lower()):
        raise ValueError(f"{error}:{selected} is excluded by --skip-devices")
    if selected == "cpu":
        if requested != "auto" and expected_adapter and (expected_adapter != "cpu" or not _plus_cpu_qualified()):
            raise ValueError(f"{error}:CPU is not qualified for this runtime")
        if not _plus_cpu_qualified():
            raise ValueError(f"{error}:CPU is not qualified for this runtime")
        if report:
            print("runtime_selected=cpu", file=sys.stderr)
            print("backend_runtime=cpu", file=sys.stderr)
            print("selected_device=cpu", file=sys.stderr)
            print("selected_device_name=CPU", file=sys.stderr)
            _emit_cpu_device_identity()
        return selected, "cpu"

    if selected == "mps":
        if not (sys.platform == "darwin" and platform.machine() in {"arm64", "aarch64"}):
            raise ValueError(f"{error}:MPS is only supported on Apple Silicon macOS")
        try:
            import torch
        except Exception as exc:
            raise ValueError(f"{workflow}_device_unavailable:torch import failed: {exc}") from exc
        if not _plus_mps_qualified(workflow, torch):
            raise ValueError(f"{workflow}_device_unavailable:Apple MPS is not available for {workflow}")
        if report:
            print("runtime_selected=mps", file=sys.stderr)
            print("backend_runtime=mps", file=sys.stderr)
            print("selected_device=mps", file=sys.stderr)
            print("selected_device_name=Apple MPS", file=sys.stderr)
        return "mps", "mps"

    _prefer_vendored_stemwerk_core()
    from stemwerk_core.devices import (
        CudaDeviceUnavailable, RocmDeviceUnavailable, bind_cuda_device, bind_rocm_device, is_nvidia_cuda_build,
    )

    if expected_adapter and requested != "auto":
        try:
            selected, expected_adapter = _follow_plus_card(selected, expected_adapter, workflow)
        except ValueError:
            pass  # the checks below name the problem

    if sys.platform == "win32" and selected.startswith("directml"):
        if not _plus_directml_qualified():
            raise ValueError(f"{error}:the Plus DirectML route requires audio-separator 0.24.4 and torch-directml")
        from stemwerk_core.devices import DirectmlDeviceUnavailable, bind_directml_plus_device

        try:
            _bound, name = bind_directml_plus_device(selected)
        except DirectmlDeviceUnavailable as exc:
            raise ValueError(f"{workflow}_device_unavailable:{exc}") from exc
        except ValueError as exc:
            raise ValueError(f"{error}:{exc}") from exc
        index = int(selected.partition(":")[2] or 0)
        if expected_adapter and expected_adapter != _plus_directml_identity(index, name, core_devices.directml_adapters()):
            raise ValueError(f"{workflow}_device_unavailable:the visible adapter changed since selection")
        selected = f"directml:{index}"
        if report:
            print("runtime_selected=directml", file=sys.stderr)
            print("backend_runtime=directml", file=sys.stderr)
            print(f"selected_device={selected}", file=sys.stderr)
            print(f"selected_device_name={name}", file=sys.stderr)
        return selected, "directml"

    if sys.platform == "win32" or is_nvidia_cuda_build():
        try:
            _require_plus_cuda_package()
            if not _default_model_cache_dir().is_absolute():
                raise ValueError("AUDIO_SEPARATOR_MODEL_DIR must be absolute for the Plus CUDA route")
            bound, adapter = bind_cuda_device(selected, expected_adapter)
        except CudaDeviceUnavailable as exc:
            raise ValueError(f"{workflow}_device_unavailable:{exc}") from exc
        except ValueError as exc:
            raise ValueError(f"{error}:{exc}") from exc
        if report:
            print("plus_cuda_adapter=" + json.dumps(adapter), file=sys.stderr)
            print("runtime_selected=cuda", file=sys.stderr)
            print("backend_runtime=cuda", file=sys.stderr)
            print(f"selected_device={bound}", file=sys.stderr)
            print(f"selected_device_name={adapter['name']}", file=sys.stderr)
        return str(bound), "cuda"

    try:
        bound, adapters = bind_rocm_device(selected)
    except RocmDeviceUnavailable as exc:
        raise ValueError(f"{workflow}_device_unavailable:{exc}") from exc
    except ValueError as exc:
        raise ValueError(f"{error}:{exc}; select CPU or a visible RX 9070 via cuda:N") from exc
    if expected_adapter:
        import torch

        props = adapters[int(selected.split(":")[1])]
        if not _plus_rocm_qualified(workflow, torch):
            raise ValueError(f"{error}:the runtime is not qualified for {workflow}")
        if expected_adapter != _plus_adapter_identity(props):
            raise ValueError(f"{workflow}_device_unavailable:the visible adapter changed since selection")
    if report:
        print("plus_rocm_visible_adapters=" + json.dumps([
            {
                "device": f"cuda:{index}",
                "name": props.name,
                "arch": getattr(props, "gcnArchName", ""),
                "vram_bytes": props.total_memory,
                "pci_domain": getattr(props, "pci_domain_id", None),
                "pci_bus": getattr(props, "pci_bus_id", None),
                "pci_device": getattr(props, "pci_device_id", None),
            }
            for index, props in enumerate(adapters)
        ]), file=sys.stderr)
        print("runtime_selected=rocm", file=sys.stderr)
        print("backend_runtime=rocm", file=sys.stderr)
        print(f"selected_device={bound}", file=sys.stderr)
        print(f"selected_device_name={adapters[int(selected.split(':')[1])].name}", file=sys.stderr)
    return str(bound), "rocm"


def _is_plus_gpu_oom(device, exc):
    if device == "cpu":
        return False
    oom_type = getattr(getattr(sys.modules.get("torch"), "cuda", None), "OutOfMemoryError", ())
    while exc is not None:
        detail = str(exc).lower()
        if isinstance(exc, oom_type) or any(text in detail for text in (
            "hiperroroutofmemory", "hip out of memory", "hip error: out of memory", "cuda out of memory",
            "not enough memory resources", "could not allocate tensor",
        )):
            return True
        exc = exc.__cause__
    return False


def _start_plus_gpu_stage(device):
    import torch

    if device == "mps" or device.startswith("directml"):
        return
    torch.cuda.reset_peak_memory_stats(device)


def _release_plus_gpu_stage(device, stage, backend):
    """Release unused allocations from this worker after the model is dropped."""
    import torch

    if device.startswith("directml"):
        # torch-directml exposes no allocator counters; dropping the model frees it.
        gc.collect()
        print(f"{stage}_{backend}_memory device={device} allocator=unreported", file=sys.stderr)
        return

    if device == "mps":
        if hasattr(torch, "mps"):
            torch.mps.synchronize()
            gc.collect()
            torch.mps.empty_cache()
            cur = torch.mps.current_allocated_memory() if hasattr(torch.mps, "current_allocated_memory") else 0
            drv = torch.mps.driver_allocated_memory() if hasattr(torch.mps, "driver_allocated_memory") else 0
            print(
                f"{stage}_{backend}_memory device={device} "
                f"current_allocated_bytes={cur} "
                f"driver_allocated_bytes={drv}",
                file=sys.stderr,
            )
        else:
            gc.collect()
        return

    torch.cuda.synchronize(device)
    gc.collect()
    with torch.cuda.device(device):
        torch.cuda.empty_cache()
    print(
        f"{stage}_{backend}_memory device={device} "
        f"peak_allocated_bytes={torch.cuda.max_memory_allocated(device)} "
        f"peak_reserved_bytes={torch.cuda.max_memory_reserved(device)} "
        f"allocated_after_release_bytes={torch.cuda.memory_allocated(device)} "
        f"reserved_after_release_bytes={torch.cuda.memory_reserved(device)}",
        file=sys.stderr,
    )


@contextmanager
def _foxjoy_cuda_fp32_convolutions(backend):
    """Run NVIDIA FoxJoy with full-FP32 cuDNN convolutions, then restore the caller's policy.

    PyTorch allows TF32 for cuDNN convolutions by default. On Ampere and newer
    GPUs that moved FoxJoy ~3.4e-5 away from CPU and ROCm on identical input.
    Only CUDA FoxJoy changes; ViperX, ROCm and CPU keep their precision.
    """
    if backend != "cuda":
        print(f"foxjoy_cudnn_precision=unchanged backend={backend}", file=sys.stderr)
        yield
        return
    import torch

    if getattr(torch, "__version__", "") == core_devices.PLUS_CUDA_RUNTIMES["win32"][0]:
        # This older PyTorch has one switch for all cuDNN operators.
        cudnn = torch.backends.cudnn
        previous = cudnn.allow_tf32
        try:
            cudnn.allow_tf32 = False
            if cudnn.allow_tf32:
                raise RuntimeError("vocal_dereverb_cuda_precision_not_applied")
            print("foxjoy_cudnn_precision=ieee backend=cuda cudnn_allow_tf32=false", file=sys.stderr)
            yield
        finally:
            cudnn.allow_tf32 = previous
            print(f"foxjoy_cudnn_precision_restored cudnn_allow_tf32={str(previous).lower()}", file=sys.stderr)
        return

    try:
        cudnn = torch.backends.cudnn
        # The legacy getter raises when conv and RNN were set inconsistently; refuse to guess.
        previous = (cudnn.allow_tf32, cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision)
    except (AttributeError, RuntimeError) as exc:
        raise RuntimeError(f"vocal_dereverb_cuda_precision_unavailable:{exc}") from exc
    try:
        # The legacy switch keeps allow_tf32 readable; explicit "ieee" does not inherit a TF32 parent.
        cudnn.allow_tf32 = False
        cudnn.conv.fp32_precision = "ieee"
        cudnn.rnn.fp32_precision = "ieee"
        if (cudnn.allow_tf32, cudnn.conv.fp32_precision, cudnn.rnn.fp32_precision) != (False, "ieee", "ieee"):
            raise RuntimeError("vocal_dereverb_cuda_precision_not_applied")
        print("foxjoy_cudnn_precision=ieee backend=cuda cudnn_allow_tf32=false", file=sys.stderr)
        yield
    finally:
        cudnn.allow_tf32 = previous[0]
        cudnn.conv.fp32_precision = previous[1]
        cudnn.rnn.fp32_precision = previous[2]
        print(
            f"foxjoy_cudnn_precision_restored cudnn_allow_tf32={str(previous[0]).lower()} "
            f"conv={previous[1]} rnn={previous[2]}",
            file=sys.stderr,
        )


class _ViperXChunkLog:
    """Mirror MDXC's existing CPU tqdm writes and observe completed windows."""

    _counter = re.compile(r"^\s*\d{1,3}%\|[^|]*\|\s*(\d+)/(\d+)\s*\[")

    def __init__(self, stream, completed):
        self._stream = stream
        self._completed = completed

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def write(self, text):
        written = self._stream.write(text)
        if match := self._counter.match(text):
            self._completed(int(match[1]), int(match[2]))
        return written


@contextlib.contextmanager
def _report_directml_selfcheck(stage, percent):
    """Say that the CPU is checking the graphics card while the first block is compared."""
    separator = sys.modules.get("stemwerk_core.separator")
    if separator is None:
        yield
        return
    separator.directml_selfcheck_listener = lambda _label: emit_progress(
        percent(), f"{stage}: checking the graphics card with the processor")
    try:
        yield
    finally:
        separator.directml_selfcheck_listener = None


def _demix_viperx_with_progress(engine, mix, device, stage, ceiling):
    from contextlib import redirect_stderr

    last_percent = 15
    last_count = 0

    def completed(count, total):
        nonlocal last_percent, last_count
        if not 0 < count <= total:
            return
        percent = 15 + (ceiling - 15) * count // total
        if count > last_count or percent > last_percent:
            emit_progress(percent, f"{stage}: ViperX chunks {count}/{total}")
            last_count = count
            last_percent = max(last_percent, percent)

    if device == "cpu":
        with redirect_stderr(_ViperXChunkLog(sys.stderr, completed)):
            return engine.demix(mix)
    engine.chunk_progress = completed
    try:
        with _report_directml_selfcheck(stage, lambda: last_percent):
            return engine.demix(mix)
    finally:
        engine.chunk_progress = None


def _verify_plus_loader_assets(cache_dir: Path, logical_id: str, reason_prefix: str = "") -> Dict[str, Any]:
    """Verify a Plus route's declared loader read-set before the stage creates a workspace.

    L6 is existence and size, no re-hash: the loader's own L3 verification still hashes the bytes when it
    loads them. The declaration is the merged registry's, so a descriptor the loader reads (the YAML next to
    the weights) is checked here too, and a missing or short one rejects the request before the directory the
    stage would work in exists. Never downloads, writes, repairs or substitutes. ``reason_prefix`` lets a
    caller keep the reason family its loader already reports for the same condition, so moving the check
    earlier does not rename an existing failure.
    """
    catalog = _load_plus_model_catalog()
    model = catalog.get_model(logical_id)
    if not model:
        raise RuntimeError(f"{logical_id}_model_unresolved")
    prefix = reason_prefix or f"{logical_id}_model"
    assets = model.get("assets")
    if not isinstance(assets, list) or not assets:
        raise RuntimeError(f"{prefix}_invalid:missing_assets")
    for asset in assets:
        if not isinstance(asset, dict):
            raise RuntimeError(f"{prefix}_invalid:malformed_asset_entry")
        filename = asset.get("file")
        if not isinstance(filename, str) or not filename.strip():
            raise RuntimeError(f"{prefix}_invalid:missing_asset_filename")
        target = Path(cache_dir) / filename
        if not target.exists():
            raise RuntimeError(f"{prefix}_missing:{filename}")
        declared_size = asset.get("size")
        if not isinstance(declared_size, int) or isinstance(declared_size, bool) or declared_size <= 0:
            raise RuntimeError(f"{prefix}_invalid:{filename}:invalid_declared_size")
        if target.stat().st_size != declared_size:
            raise RuntimeError(f"{prefix}_invalid:{filename}")
    return model


def _approve_plus_outputs(workflow, output_root, input_path):
    """Check the published files here, so REAPER need not start Python twice more to do it.

    Never a reason to fail the run: without the answer REAPER checks the files itself and reports what
    is wrong with them.
    """
    try:
        sys.stdout.flush()
        output_root = Path(output_root).resolve()
        # A queued job runs in a folder named after it, and only then is its context part of the check.
        job_id = os.environ.get("STEMWERK_JOB_ID", "")
        _load_plus_wav_validation().publish_worker_approval(
            workflow, output_root, output_root / "stdout.txt", Path(input_path).resolve(),
            os.environ.get("STEMWERK_RUN_ID", ""), job_id if job_id == output_root.name else None,
        )
    except Exception as exc:
        print(f"plus_worker_validation_skipped={type(exc).__name__}: {' '.join(str(exc).split())[:200]}",
              file=sys.stderr)


def _run_vocals_hq_route(args):
    """CLI backend contract for Vocals HQ. Publish one JSON result on success."""
    _disable_onnxruntime_telemetry()
    write_done = None
    sampler = None
    stage = "vocals_hq_setup_failed"
    device = "cpu"
    try:
        output_root = Path(args.output_dir).resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="vocals_hq_", dir=output_root))
        write_done = _setup_reaper_io(str(output_root))
        _write_worker_context(str(output_root))
        emit_phase("python_start")
        print("workflow_mode=vocals_hq", file=sys.stderr)
        print("route=vocals_hq", file=sys.stderr)
        print(f"vocals_hq_run_dir={run_dir}", file=sys.stderr)

        device, backend = _resolve_plus_device(
            args.device, args.skip_devices, VOCALS_HQ_WORKFLOW_MODE, args.expected_workflow_adapter,
        )
        gpu_options = {"cuda_adapter": args.expected_workflow_adapter} if backend == "cuda" else {}
        print(f"device={device}", file=sys.stderr)
        if _benchmark_resource_sampling_requested():
            sampler = BenchmarkResourceSampler(run_dir)
            sampler.start()

        stage = "vocals_hq_source_invalid"
        mix, source = _read_vocals_hq_source(Path(args.input).resolve())
        stage = "vocals_hq_model_load_failed"
        os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
        catalog = _load_plus_model_catalog()
        _prefer_vendored_stemwerk_core()
        from stemwerk_core.separator import load_local_roformer

        if device != "cpu":
            _start_plus_gpu_stage(device)
        emit_progress(5, "Vocals HQ: verifying and loading the local model")
        emit_phase("model_setup_start")
        cache_dir = _default_model_cache_dir()
        model = catalog.get_model(VOCALS_HQ_WORKFLOW_MODE)
        engine, chunk_frames = load_local_roformer(cache_dir, model["assets"], device=device, **gpu_options)
        print("vocals_hq_model_loading=local_only_pinned", file=sys.stderr)
        if device != "cpu":
            print(f"vocals_hq_sdpa_backend={'directml' if backend == 'directml' else getattr(engine, 'attention', 'math')}", file=sys.stderr)
        emit_phase("model_setup_end")

        stage = "vocals_hq_separation_failed"
        frames = len(mix)
        mix = _pad_vocals_hq_mix(mix, chunk_frames)
        emit_progress(15, f"Vocals HQ: separating vocals and instrumental on {device.upper()}")
        emit_phase("separate_start")
        separated = _demix_viperx_with_progress(engine, mix.T, device, "Vocals HQ", 94)
        emit_phase("separate_end")

        stage = "vocals_hq_output_invalid"
        emit_phase("stem_write_start")
        output_stage = run_dir
        if device != "cpu":
            output_stage = run_dir / ".outputs_pending"
            output_stage.mkdir()
        final = _write_vocals_hq_outputs(output_stage, separated, frames, len(mix))
        del engine, separated
        if device != "cpu":
            _release_plus_gpu_stage(device, "vocals_hq", backend)
        with (run_dir / VOCALS_HQ_METADATA).open("x", encoding="utf-8") as handle:
            json.dump({
                "schema": 1,
                "run_id": os.environ.get("STEMWERK_RUN_ID", ""),
                "job_id": os.environ.get("STEMWERK_JOB_ID", ""),
                "source": source,
                "engine_output": {
                    "format": "WAV", "subtype": "FLOAT", "samplerate": VOCALS_HQ_SAMPLE_RATE,
                    "channels": 2, "frames": frames,
                },
                "padded_frames": len(mix) - frames,
            }, handle, indent=2)
        if device != "cpu":
            published = run_dir / "outputs"
            final = {key: str(published / Path(path).name) for key, path in final.items()}
            output_stage.rename(published)
        emit_phase("stem_write_end")
    except KeyboardInterrupt:
        print(f"STEMWERK_ERROR_STAGE={stage}", file=sys.stderr)
        print("STEMWERK_ERROR_CLASS=vocals_hq_cancelled", file=sys.stderr)
        emit_phase("python_cancelled")
        if write_done:
            write_done("ERROR")
        return _finish_benchmark_run(sampler, 130)
    except Exception as exc:
        detail = " ".join(str(exc).split())[:500]
        reason = detail.partition(":")[0]
        if _is_plus_gpu_oom(device, exc):
            reason = "vocals_hq_gpu_out_of_memory"
        elif isinstance(exc, MemoryError) or any(
            phrase in detail.lower() for phrase in ("out of memory", "can't allocate memory")
        ):
            reason = "vocals_hq_out_of_memory"
        elif not re.fullmatch(r"(vocals_hq|local_roformer)_[a-z_]+", reason):
            reason = stage
        print(f"STEMWERK_ERROR_STAGE={stage}", file=sys.stderr)
        print(f"STEMWERK_ERROR_CLASS={reason}", file=sys.stderr)
        print(f"ERROR: {detail or type(exc).__name__}", file=sys.stderr)
        emit_phase("python_error")
        if write_done:
            write_done("ERROR")
        return _finish_benchmark_run(sampler, 2 if reason in {
            "vocals_hq_device_unsupported", "vocals_hq_device_unavailable",
        } else 1)

    emit_progress(100, "Vocals HQ: outputs validated")
    print(json.dumps(final))
    _approve_plus_outputs(VOCALS_HQ_WORKFLOW_MODE, output_root, args.input)
    emit_phase("python_done")
    if write_done:
        write_done("DONE")
    return _finish_benchmark_run(sampler, 0)


VOCAL_DEREVERB_STEMS = ("dry_vocal", "vocal_reverb", "instrumental")
VOCAL_DEREVERB_METADATA = "vocal_dereverb_source_metadata.json"


def _verify_vocal_dereverb_foxjoy(cache_dir):
    model = _resolve_dereverb_model(cache_dir)
    # The core loader rejects symlinks. Catch the same condition in preflight.
    if (cache_dir / model["primary"]).is_symlink():
        raise RuntimeError(f"dereverb_model_invalid:symlink:{model['primary']}")
    return model


def _run_vocal_dereverb_foxjoy(vocals, stage_dir, model, device, **gpu_options):
    primary = model["primary"]
    sep = StemSeparator(
        model=primary, device=device, local_mdx_models={primary: model["spec"]}, preserve_local_mdx_gain=True,
        **gpu_options,
    )
    stage = "Stage 2/2 - De-Reverb"
    last_percent = 56
    last_count = 0

    def on_phase(phase):
        if phase == "model_setup_start":
            emit_progress(52, f"{stage}: loading FoxJoy model")
        elif phase == "separate_start":
            emit_progress(56, f"{stage}: processing FoxJoy audio")

    def on_chunk(count, total):
        nonlocal last_percent, last_count
        if not 0 < count <= total:
            return
        percent = 56 + 38 * count // total
        if count > last_count or percent > last_percent:
            emit_progress(percent, f"{stage}: FoxJoy chunks {count}/{total}")
            last_count = count
            last_percent = max(last_percent, percent)

    # The generic on_progress callback reports time-based estimates. The Plus
    # route uses actual phase boundaries and completed local MDX windows.
    sep.on_phase = on_phase
    sep.on_local_mdx_chunk = on_chunk
    try:
        with _working_directory(stage_dir), _report_directml_selfcheck(stage, lambda: last_percent):
            result = sep.separate(vocals, str(stage_dir), stems=DEREVERB_EXPECTED_STEMS)
    finally:
        _emit_normal_runtime_evidence(sep)
        evidence = getattr(sep, "runtime_evidence", None)
        if isinstance(evidence, dict) and evidence:
            s2_rt = str(evidence.get("runtime_selected") or evidence.get("backend_runtime") or "").strip()
            s2_dev = str(evidence.get("selected_device") or "").strip()
            s2_name = str(evidence.get("selected_device_name") or "").strip()
            if s2_rt:
                print(f"vocal_dereverb_stage2_runtime={s2_rt}", file=sys.stderr)
            if s2_dev:
                print(f"vocal_dereverb_stage2_device={s2_dev}", file=sys.stderr)
            if s2_name and s2_name.lower() != "unknown":
                print(f"vocal_dereverb_stage2_device_name={s2_name}", file=sys.stderr)
            if s2_rt.lower() == "cpu":
                _emit_cpu_device_identity()

    if result.device_used != device:
        raise RuntimeError(f"vocal_dereverb_unexpected_device:{device}:{result.device_used}")
    stems = _extract_dereverb_stems(result, stage_dir, primary.split(".")[0])
    emit_progress(98, f"{stage}: validating FoxJoy outputs")
    return stems


def _has_vocal_signal(path):
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(path) as source:
        return any(np.any(block) for block in source.blocks(blocksize=65536, dtype="float32"))


def _write_silent_vocal_dereverb_outputs(stage_dir, frames):
    import numpy as np
    import soundfile as sf

    silence = np.zeros((min(frames, 65536), 2), dtype=np.float32)
    stems = {key: str(stage_dir / f"{key}.wav") for key in DEREVERB_EXPECTED_STEMS}
    for path in stems.values():
        with open(path, "xb") as handle, sf.SoundFile(
            handle, mode="w", samplerate=VOCALS_HQ_SAMPLE_RATE, channels=2, format="WAV", subtype="FLOAT",
        ) as output:
            for start in range(0, frames, len(silence)):
                output.write(silence[:frames - start])
    return stems


def _validate_vocal_dereverb_reconstruction(vocals, stems):
    import numpy as np
    import soundfile as sf

    peak, error = 0.0, 0.0
    with (
        sf.SoundFile(vocals) as source,
        sf.SoundFile(stems["dry"]) as dry,
        sf.SoundFile(stems["reverb"]) as reverb,
    ):
        for block in source.blocks(blocksize=65536, dtype="float64", always_2d=True):
            summed = dry.read(len(block), dtype="float64", always_2d=True)
            summed += reverb.read(len(block), dtype="float64", always_2d=True)
            peak = max(peak, float(np.max(np.abs(block))))
            error = max(error, float(np.max(np.abs(summed - block))))
    precision = np.finfo(np.float32)
    tolerance = max(8 * float(precision.eps) * peak, float(precision.smallest_subnormal)) if peak else 0.0
    if error > tolerance:
        raise RuntimeError(f"vocal_dereverb_reconstruction_failed:{error:.9g}_vs_{tolerance:.9g}")
    print(f"vocal_dereverb_reconstruction_max_abs={error:.9g} tolerance={tolerance:.9g}", file=sys.stderr)


def _prepare_vocal_dereverb_outputs(stage_dir, stems, frames):
    import soundfile as sf

    pending = stage_dir / ".outputs_pending"
    pending.mkdir()
    paths = {key: str(pending / f"{key}.wav") for key in VOCAL_DEREVERB_STEMS}
    for key, path in paths.items():
        Path(stems[key]).rename(path)

    validator = _load_plus_wav_validation()
    reason = validator.check_output_layout(paths, pending, VOCAL_DEREVERB_STEMS)
    if reason:
        raise RuntimeError(f"vocal_dereverb_output_invalid:{reason}")
    expected_names = {Path(path).name for path in paths.values()}
    if {path.name for path in pending.iterdir()} != expected_names:
        raise RuntimeError("vocal_dereverb_output_invalid:unexpected_outputs")
    for key, path in paths.items():
        result = validator.validate_wav(
            path, expected_format="WAV", expected_samplerate=VOCALS_HQ_SAMPLE_RATE, expected_channels=2,
        )
        if not result.ok:
            raise RuntimeError(f"vocal_dereverb_output_invalid:{key}:{result.reason}")
        if result.frames != frames:
            raise RuntimeError(f"vocal_dereverb_output_frames:{key}:{result.frames}_vs_{frames}")
        if sf.info(path).subtype != "FLOAT":
            raise RuntimeError(f"vocal_dereverb_output_invalid:{key}:expected_float32_wav")
    return pending


def _run_vocal_dereverb_route(args):
    """Separate the mix, then de-reverb the validated vocal stem in isolation."""
    import traceback

    _disable_onnxruntime_telemetry()
    sampler = None
    stage, fallback_error = "setup", "vocal_dereverb_setup_failed"
    device = "cpu"
    try:
        output_root = Path(args.output_dir).resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="vocal_dereverb_", dir=output_root))
        _setup_reaper_io(str(output_root))
        _write_worker_context(str(output_root))
        emit_phase("python_start")
        print("workflow_mode=vocal_dereverb", file=sys.stderr)
        print("route=vocal_dereverb", file=sys.stderr)
        print(f"vocal_dereverb_run_dir={run_dir}", file=sys.stderr)
        if _benchmark_resource_sampling_requested():
            sampler = BenchmarkResourceSampler(run_dir)
            sampler.start()

        device, backend = _resolve_plus_device(
            args.device, args.skip_devices, "vocal_dereverb", args.expected_workflow_adapter,
        )
        print(f"vocal_dereverb_stage1_runtime={backend}", file=sys.stderr)
        print(f"vocal_dereverb_stage1_device={device}", file=sys.stderr)
        gpu_options = {"cuda_adapter": args.expected_workflow_adapter} if backend == "cuda" else {}
        if device == "cpu":
            # Roformer construction can query a visible accelerator even with CPU tensors.
            for key in ("CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
                os.environ[key] = ""
        print(f"device={device}", file=sys.stderr)

        stage, fallback_error = "preflight", "vocal_dereverb_preflight_failed"
        emit_progress(0, "Stage 1/2 - Vocals HQ: verifying both local models")
        emit_phase("vocal_dereverb_preflight_start")
        cache_dir = _default_model_cache_dir().resolve()
        os.environ["AUDIO_SEPARATOR_MODEL_DIR"] = str(cache_dir)
        os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
        print(f"STEMWERK_DIAG model_cache_dir={cache_dir}", file=sys.stderr)
        _require_core()
        _emit_source_contamination_diagnostics()
        # L6 for this run's loaders, before either stage's workspace exists: every declared read-set
        # member (weights and the descriptor each loader reads) is checked by presence and declared size,
        # with no re-hash and no download. A rejected request therefore leaves no stage directory behind.
        _verify_plus_loader_assets(cache_dir, VOCALS_HQ_WORKFLOW_MODE, "local_roformer_asset")
        _verify_plus_loader_assets(cache_dir, DEREVERB_MODEL_LOGICAL_ID)
        _verify_vocal_dereverb_foxjoy(cache_dir)
        stage1_dir = run_dir / "stage1_vocals_hq"
        stage2_dir = run_dir / "stage2_dereverb"
        stage1_dir.mkdir()
        stage2_dir.mkdir()

        fallback_error = "vocals_hq_source_invalid"
        mix, source = _read_vocals_hq_source(Path(args.input).resolve())
        frames = len(mix)
        fallback_error = "vocals_hq_model_load_failed"
        from stemwerk_core.separator import load_local_roformer

        assets = _load_plus_model_catalog().get_model(VOCALS_HQ_WORKFLOW_MODE)["assets"]
        if device != "cpu":
            _start_plus_gpu_stage(device)
        emit_progress(5, "Stage 1/2 - Vocals HQ: loading the verified ViperX model")
        engine, chunk_frames = load_local_roformer(cache_dir, assets, device=device, **gpu_options)
        print("vocals_hq_model_loading=local_only_pinned", file=sys.stderr)
        print("dereverb_model_loading=local_only_pinned", file=sys.stderr)
        if device != "cpu":
            print(f"vocals_hq_sdpa_backend={'directml' if backend == 'directml' else getattr(engine, 'attention', 'math')}", file=sys.stderr)
        emit_phase("vocal_dereverb_preflight_end")

        stage, fallback_error = "stage1", "vocals_hq_separation_failed"
        emit_phase("vocal_dereverb_stage1_start")
        mix = _pad_vocals_hq_mix(mix, chunk_frames)
        padded_frames = len(mix)
        with (run_dir / VOCAL_DEREVERB_METADATA).open("x", encoding="utf-8") as handle:
            json.dump({
                "schema": 1,
                "run_id": os.environ.get("STEMWERK_RUN_ID", ""),
                "job_id": os.environ.get("STEMWERK_JOB_ID", ""),
                "source": {**source, "duration_seconds": source["frames"] / source["samplerate"]},
                "engine_output": {
                    "format": "WAV", "subtype": "FLOAT", "samplerate": VOCALS_HQ_SAMPLE_RATE, "channels": 2,
                    "frames": frames, "duration_seconds": frames / VOCALS_HQ_SAMPLE_RATE,
                },
                "padded_frames": padded_frames - frames,
            }, handle, indent=2)

        emit_progress(15, f"Stage 1/2 - Vocals HQ: separating vocals and instrumental on {device.upper()}")
        with _working_directory(stage1_dir):
            separated = _demix_viperx_with_progress(engine, mix.T, device, "Stage 1/2 - Vocals HQ", 48)
        del mix
        fallback_error = "vocals_hq_output_invalid"
        stage1 = _write_vocals_hq_outputs(stage1_dir, separated, frames, padded_frames)
        del engine, separated
        if device != "cpu":
            _release_plus_gpu_stage(device, "vocals_hq", backend)
        emit_progress(49, "Stage 1/2 - Vocals HQ: vocals and instrumental validated")
        emit_phase("vocal_dereverb_stage1_end")

        stage, fallback_error = "stage2", "vocal_dereverb_stage2_failed"
        emit_progress(50, "Stage 2/2 - De-Reverb: checking the vocal stem")
        emit_phase("vocal_dereverb_stage2_start")
        # Recheck FoxJoy's full pins after ViperX in case the cache changed.
        model = _verify_vocal_dereverb_foxjoy(cache_dir)
        print(f"dereverb_model={model['primary']}", file=sys.stderr)
        vocals = stage1["vocals"]
        vocals_source = _probe_dereverb_source(vocals)
        if _has_vocal_signal(vocals):
            print("vocal_dereverb_foxjoy_inference=run", file=sys.stderr)
            if device != "cpu":
                _start_plus_gpu_stage(device)
                engine_backend = "mps" if backend == "mps" else ("hip" if backend == "rocm" else "cuda")
                print(f"foxjoy_model_backend=onnx2torch_{engine_backend}", file=sys.stderr)
            with _foxjoy_cuda_fp32_convolutions(backend):
                mapped = _run_vocal_dereverb_foxjoy(vocals, stage2_dir, model, device, **gpu_options)
            if device != "cpu":
                _release_plus_gpu_stage(device, "foxjoy", backend)
        else:
            print("vocal_dereverb_foxjoy_inference=skipped_digital_silence", file=sys.stderr)
            print("vocal_dereverb_stage2_runtime=skipped_digital_silence", file=sys.stderr)
            emit_progress(98, "Stage 2/2 - De-Reverb: digital silence, writing silent vocal stems")
            mapped = _write_silent_vocal_dereverb_outputs(stage2_dir, frames)
        final_foxjoy, results = _validate_and_finalize_dereverb_outputs(
            mapped, stage2_dir, vocals_source, model["engine_output"],
        )
        if results["dry"].frames != frames:
            raise RuntimeError(f"vocal_dereverb_output_frames:stage2:{results['dry'].frames}_vs_{frames}")
        _validate_vocal_dereverb_reconstruction(vocals, final_foxjoy)
        emit_phase("vocal_dereverb_stage2_end")

        stage, fallback_error = "publish", "vocal_dereverb_publish_failed"
        emit_phase("vocal_dereverb_publish_start")
        emit_progress(99, "Stage 2/2 - De-Reverb: validating final outputs")
        pending = _prepare_vocal_dereverb_outputs(stage2_dir, {
            "dry_vocal": final_foxjoy["dry"],
            "vocal_reverb": final_foxjoy["reverb"],
            "instrumental": stage1["instrumental"],
        }, frames)
        published = run_dir / "outputs"
        final = {key: str(published / f"{key}.wav") for key in VOCAL_DEREVERB_STEMS}
        if os.path.lexists(published):
            raise RuntimeError("vocal_dereverb_publish_failed:output_directory_exists")
        pending.rename(published)
    except KeyboardInterrupt:
        print(f"STEMWERK_ERROR_STAGE={stage}", file=sys.stderr)
        print("STEMWERK_ERROR_CLASS=vocal_dereverb_cancelled", file=sys.stderr)
        emit_phase("python_cancelled")
        return _finish_benchmark_run(sampler, 130)
    except Exception as exc:
        detail = " ".join(str(exc).split())[:500]
        reason = detail.partition(":")[0]
        if _is_plus_gpu_oom(device, exc):
            reason = "vocal_dereverb_gpu_out_of_memory"
        elif isinstance(exc, MemoryError) or any(
            text in detail.lower() for text in ("out of memory", "can't allocate memory")
        ):
            reason = "vocal_dereverb_out_of_memory"
        elif not re.fullmatch(r"(vocal_dereverb|vocals_hq|dereverb|local_roformer|local_mdx)_[a-z_]+", reason):
            reason = fallback_error
        print(f"STEMWERK_ERROR_STAGE={stage}", file=sys.stderr)
        print(f"STEMWERK_ERROR_CLASS={reason}", file=sys.stderr)
        print(f"ERROR: {detail or type(exc).__name__}", file=sys.stderr)
        traceback.print_exc()
        emit_phase("python_error")
        return _finish_benchmark_run(sampler, 2 if reason in {
            "vocal_dereverb_device_unsupported", "vocal_dereverb_device_unavailable",
        } else 1)

    emit_phase("vocal_dereverb_publish_end")
    emit_progress(100, "Stage 2/2 - De-Reverb: three outputs validated and published")
    print(json.dumps(final), flush=True)
    _approve_plus_outputs("vocal_dereverb", output_root, args.input)
    emit_phase("python_done")
    return _finish_benchmark_run(sampler, 0)


def _directml_test_signal(frames):
    """A fixed stereo signal made here: a sung-like tone with vibrato, in a reverberant room.

    Both models must answer it with real audio. Plain tones or noise make the vocal model answer with
    near-silence, and then an adapter that returns nothing would pass the check.
    """
    import numpy as np

    rate = VOCALS_HQ_SAMPLE_RATE
    seconds = np.arange(frames) / rate
    phase = 2 * np.pi * np.cumsum(220 * (1 + 0.02 * np.sin(2 * np.pi * 5.5 * seconds))) / rate
    voice = np.zeros(frames)
    for harmonic in range(1, 25):
        formants = sum(np.exp(-((220 * harmonic - centre) / width) ** 2)
                       for centre, width in ((700, 150), (1200, 200), (2600, 300)))
        voice += (formants + 0.03) / harmonic ** 0.5 * np.sin(harmonic * phase)
    voice *= 0.5 * (1 - np.cos(2 * np.pi * 2 * seconds)) / np.abs(voice).max()  # two syllables a second
    random = np.random.default_rng(0)
    dry = 0.4 * voice + 0.02 * random.standard_normal((2, frames))  # without the noise: near-silence
    room = np.random.default_rng(1).standard_normal((2, rate)) * np.exp(-6.9 * np.arange(rate) / rate)
    room /= np.sqrt((room ** 2).sum(axis=1, keepdims=True))  # one second of reverb
    size = frames + rate
    reverb = np.fft.irfft(np.fft.rfft(dry, size) * np.fft.rfft(room, size), size)[:, :frames]
    signal = dry + 0.7 * reverb
    return (0.5 * signal / np.abs(signal).max()).astype(np.float32)


def _run_directml_selfcheck(workflows):
    """Check the graphics card at the end of Setup, so the first processing need not.

    Each model is loaded as processing loads it, so a passed check lands in the same remembered file.
    As after processing, it is written only when everything here succeeded.

    Exit code 0 only says that nothing failed. Setup reads what happened to each component from the
    graphics_check_result lines: checked, still_valid, no_card or not_remembered.
    """
    wanted = [name for name in _split_list(workflows) if name in _PLUS_MODEL_IDS]
    devices = sorted({device for workflow, device, *_rest in _plus_directml_device_records() if workflow in wanted})

    def report(component, outcome):
        print(json.dumps({"event": "graphics_check_result", "component": component, "outcome": outcome}), flush=True)

    if not devices:  # no adapter that is offered, so nothing that processing would check
        if not _plus_directml_qualified():
            raise RuntimeError("this Python cannot check the card: audio-separator or torch-directml does not fit")
        for component in wanted:
            report(component, "no_card")
        return 0
    os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
    cache_dir = _default_model_cache_dir().resolve()
    os.environ["AUDIO_SEPARATOR_MODEL_DIR"] = str(cache_dir)
    _require_core()
    _prefer_vendored_stemwerk_core()
    from stemwerk_core import separator

    def viperx(device):
        import torch

        engine, chunk_frames = separator.load_local_roformer(cache_dir, assets, device=device)
        with torch.no_grad():
            engine.model_run(torch.from_numpy(_directml_test_signal(chunk_frames))[None])
        del engine
        gc.collect()

    def foxjoy(device):
        import soundfile as sf

        with tempfile.TemporaryDirectory(prefix="stemwerk-check-", ignore_cleanup_errors=True) as folder:
            source = Path(folder) / "check.wav"
            signal = _directml_test_signal(2 * VOCALS_HQ_SAMPLE_RATE)
            sf.write(str(source), signal.T, VOCALS_HQ_SAMPLE_RATE, subtype="FLOAT")
            output = Path(folder) / "out"
            output.mkdir()
            _run_vocal_dereverb_foxjoy(str(source), output, model, device)

    # ViperX serves both workflows and is checked once.
    assets = _load_plus_model_catalog().get_model(VOCALS_HQ_WORKFLOW_MODE)["assets"]
    models = [("vocals_hq", viperx, separator.local_roformer_selfcheck_key(assets))]
    if "vocal_dereverb" in wanted:
        model = _verify_vocal_dereverb_foxjoy(cache_dir)
        models.append(("vocal_dereverb", foxjoy, separator.local_mdx_selfcheck_key(model["primary"], model["spec"])))
    # False: to be checked. None: it could not be remembered, so checking it now would be wasted.
    checks = [(component, check, key, device) for component, check, key in models for device in devices
              if separator.directml_selfcheck_remembered(key, device) is False]
    for index, (component, check, _key, device) in enumerate(checks, start=1):
        print(json.dumps({"event": "graphics_check", "component": component, "device": device,
                          "index": index, "count": len(checks)}), flush=True)
        check(device)
    separator.commit_directml_selfchecks()  # only reached when every check passed
    checked_now = {(key, device) for _component, _check, key, device in checks}
    for component in wanted:
        # Vocals HQ is ViperX; De-Reverb is ViperX and then FoxJoy.
        needs = [(key, device) for name, _check, key in models if name in {"vocals_hq", component}
                 for device in devices]
        if not all(separator.directml_selfcheck_remembered(*need) is True for need in needs):
            report(component, "not_remembered")
        else:
            report(component, "checked" if checked_now.intersection(needs) else "still_valid")
    return 0


def _remember_directml_selfchecks(code):
    """A passed graphics card check is kept only when the whole run succeeded."""
    separator = sys.modules.get("stemwerk_core.separator")
    if code == 0 and separator is not None:
        separator.commit_directml_selfchecks()
    _settle_drumsep_checks(code)
    return code


def _leave(code):
    """End the process with this exit code.

    With torch-directml loaded, Python's own teardown costs about half a second that REAPER waits for, and
    a graphics card used through CUDA has the same teardown. Every file is closed by then, so only the exit
    handlers and the flushes are still needed.
    """
    torch = sys.modules.get("torch")
    if sys.platform == "win32" and ("torch_directml" in sys.modules
                                    or (torch is not None and torch.cuda.is_initialized())):
        import atexit

        atexit._run_exitfuncs()
        for stream in (_progress_file, _phase_file, sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                stream.flush()
        os._exit(int(code or 0))
    raise SystemExit(code)


def main():
    parser = argparse.ArgumentParser(description="Audio Separator for STEMwerk")
    parser.add_argument("input", nargs="?", help="Input audio file")
    parser.add_argument("output_dir", nargs="?", help="Output directory for stems")
    parser.add_argument("--model", default="htdemucs",
                        help="Model to use (htdemucs, htdemucs_ft, htdemucs_6s, etc.)")
    parser.add_argument("--device", default="auto",
                        help="Device to use:  auto, cpu, cuda:0, cuda: 1, directml")
    parser.add_argument("--stems", default="",
                        help="Optional comma-separated stems (vocals, drums, bass, other, guitar, piano)")
    parser.add_argument("--env-json", action="store_true",
                        help="Emit STEMWERK_ENV_JSON and device list for Lua")
    parser.add_argument("--skip-devices", default="",
                        help="Comma-separated device ids to skip")
    parser.add_argument("--check", action="store_true",
                        help="Only check installation, don't process")
    parser.add_argument("--list-models", action="store_true",
                        help="List available models")
    parser.add_argument("--list-devices", action="store_true",
                        help="List available compute devices")
    parser.add_argument("--list-devices-machine", action="store_true",
                        help="List available devices in a machine-readable format (for REAPER UIs)")
    parser.add_argument("--workflow-mode", default="",
                        help="Optional workflow mode (vocals_hq and vocal_dereverb use pinned local models)")
    parser.add_argument("--workflow-source", default="",
                        help="Optional workflow source route (internal)")
    parser.add_argument("--requested-stage2-model", default="",
                        help="Optional stage2 model override for direct DKS")

    parser.add_argument("--plus-cuda-probe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--directml-selfcheck", default="", help=argparse.SUPPRESS)  # run by Windows Setup
    parser.add_argument("--plus-preflight", choices=tuple(_PLUS_MODEL_IDS),
                        help="Verify local workflow assets and the selected REAPER device")
    parser.add_argument("--expected-workflow-adapter", default="",
                        help="Physical adapter identity reported by the workflow device probe")
    args = parser.parse_args()
    _disable_onnxruntime_telemetry()

    if args.directml_selfcheck:
        try:
            return _run_directml_selfcheck(args.directml_selfcheck)
        except Exception as exc:  # Setup carries on; the first processing checks as before
            print(f"ERROR: {' '.join(str(exc).split())[:500]}", file=sys.stderr)
            return 1

    if args.plus_cuda_probe:
        try:
            candidates = _plus_cuda_candidates()
        except ValueError as exc:
            print(f"DEVICE:{exc}", file=sys.stderr)
            return 2
        print(json.dumps(candidates))
        return 0 if candidates else 2
    if args.plus_preflight:
        return _run_plus_preflight(args)

    workflow_mode = args.workflow_mode.strip().lower()
    if workflow_mode == VOCALS_HQ_WORKFLOW_MODE:
        if not args.input or not args.output_dir:
            parser.error("vocals_hq requires input and output_dir")
        # These routes return early and audio-separator needs "ffmpeg" on PATH.
        _configure_ffmpeg_runtime()
        return _run_vocals_hq_route(args)
    if _is_vocal_dereverb_mode(workflow_mode):
        if not args.input or not args.output_dir:
            parser.error("vocal_dereverb requires input and output_dir")
        _configure_ffmpeg_runtime()
        return _run_vocal_dereverb_route(args)
    if workflow_mode != DEREVERB_WORKFLOW_MODE and _requests_vocals_hq_asset(
        args.model, args.requested_stage2_model,
    ):
        print("STEMWERK_ERROR_CLASS=vocals_hq_mode_required", file=sys.stderr)
        print("ERROR: use --workflow-mode vocals_hq for the pinned local ViperX model", file=sys.stderr)
        return 2

    if sys.platform == "darwin":
        print(f"STEMWERK_DIAG runtime_executable={sys.executable}", file=sys.stderr)
        print(f"STEMWERK_DIAG runtime_prefix={sys.prefix}", file=sys.stderr)
        print(f"STEMWERK_DIAG runtime_base_prefix={getattr(sys, 'base_prefix', '')}", file=sys.stderr)

    write_done = _setup_reaper_io(args.output_dir if args.output_dir else None)
    _write_worker_context(args.output_dir if args.output_dir else None)
    emit_phase("python_start")
    if sys.platform.startswith("linux"):
        _hsa_override_gfx_version = os.environ.get("HSA_OVERRIDE_GFX_VERSION", "")
        if _hsa_override_gfx_version:
            print(f"STEMWERK_DIAG hsa_override_gfx_version={_hsa_override_gfx_version}", file=sys.stderr)
            print(
                "STEMWERK_DIAG hsa_override_gfx_version_source="
                f"{os.environ.get('STEMWERK_GFX1031_OVERRIDE_SOURCE') or 'user_environment'}",
                file=sys.stderr,
            )
        elif os.environ.get("STEMWERK_GFX1031_OVERRIDE_SOURCE"):
            print(
                "STEMWERK_DIAG gfx1031_override_not_applied_source="
                f"{os.environ.get('STEMWERK_GFX1031_OVERRIDE_SOURCE')}",
                file=sys.stderr,
            )
        if os.environ.get("STEMWERK_GFX1031_DETECTION_DETAIL"):
            print(
                f"STEMWERK_DIAG gfx1031_detection_detail={os.environ.get('STEMWERK_GFX1031_DETECTION_DETAIL')}",
                file=sys.stderr,
            )
    ffmpeg_path, ffmpeg_wrapper, ffmpeg_path_prefix = _configure_ffmpeg_runtime()
    model_cache_dir = _configure_model_cache_runtime()
    if ffmpeg_path is not None:
        print(f"STEMWERK_DIAG ffmpeg_path={ffmpeg_path}", file=sys.stderr)
        print(
            f"STEMWERK_DIAG ffmpeg_wrapper={ffmpeg_wrapper if ffmpeg_wrapper is not None else 'none'}",
            file=sys.stderr,
        )
        print(
            f"STEMWERK_DIAG path_prefix={ffmpeg_path_prefix if ffmpeg_path_prefix else 'none'}",
            file=sys.stderr,
        )
    else:
        print("STEMWERK_DIAG ffmpeg_path=NOT_FOUND", file=sys.stderr)
        print("STEMWERK_DIAG ffmpeg_wrapper=none", file=sys.stderr)
        print("STEMWERK_DIAG path_prefix=none", file=sys.stderr)
    print(f"STEMWERK_DIAG model_cache_dir={model_cache_dir}", file=sys.stderr)

    skip_devices = set(_split_list(args.skip_devices))

    if args.env_json or args.list_devices_machine:
        list_devices_machine(skip_devices)
        return 0

    if args.check:
        if check_installation():
            print("\nInstallation OK!")
            list_devices(skip_devices)
            return 0
        return 1

    if args.list_devices:
        list_devices(skip_devices)
        return 0

    if args.list_models:
        print("Popular models:")
        print("  htdemucs - Hybrid Transformer Demucs (default, fast)")
        print("  htdemucs_ft - Fine-tuned Demucs (better quality)")
        print("  htdemucs_6s - 6-stem model (guitar, piano)")
        print("  UVR-MDX-NET-Voc_FT - Best vocal isolation")
        print("  Kim_Vocal_2 - Alternative vocal model")
        return 0

    if not args.input or not args.output_dir:
        parser.print_help()
        return 1

    # Setup may download; processing never does, whichever launcher started us.
    os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
    _require_core()
    if stemwerk_core_file:
        print(f"STEMWERK_DIAG stemwerk_core_file={stemwerk_core_file}", file=sys.stderr)
    _emit_source_contamination_diagnostics()

    if not os.path.exists(args.input):
        print(f"ERROR: Input file not found: {args.input}", file=sys.stderr)
        return 1

    benchmark_sampler = None
    if _benchmark_resource_sampling_requested():
        benchmark_sampler = BenchmarkResourceSampler(Path(args.output_dir).resolve())
        benchmark_sampler.start()

    # REAPER may work with a list of devices of up to ten minutes old. The cards that are here now decide.
    device_preference, _, chosen_identity = args.device.partition("=")
    if chosen_identity:
        chosen_device, live_cards = device_preference, _live_cards()
        same_backend = [row for row in live_cards if row[0].partition(":")[0] == chosen_device.partition(":")[0]]
        # Direct Kit can use a card that this runtime does not support; its own runtime is asked below.
        ask_drum_runtime = (not same_backend and chosen_identity.startswith("m")
                            and _is_direct_dks_source(args.workflow_mode, args.workflow_source))
        if not ask_drum_runtime:
            device_preference = _find_chosen_card(chosen_device, chosen_identity, live_cards)
            chosen_identity = ""
            print(f"chosen_device={chosen_device} chosen_device_now={device_preference or 'missing'}", file=sys.stderr)
            if device_preference is None:
                return _finish_benchmark_run(benchmark_sampler, _refuse_missing_device(chosen_device, live_cards, write_done))
    if device_preference in skip_devices:
        if (
            sys.platform.startswith("linux")
            and core_devices.is_nvidia_cuda_build()
            and str(device_preference).lower().startswith("cuda")
            and (_is_direct_dks_source(args.workflow_mode, args.workflow_source)
                 or _is_extract_dks_source(args.workflow_mode, args.workflow_source))
        ):
            _emit_direct_dks_stage2_runtime_markers(
                "drumsep_cuda_unavailable", _drumsep_cuda_runtime_python_path(),
                f"{device_preference} is excluded by --skip-devices",
            )
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)
        print(f"WARNING: Device '{device_preference}' skipped; using auto", file=sys.stderr)
        device_preference = "auto"

    stems = _split_list(args.stems)
    run_model = _resolve_run_model(args)
    requested_stage2_model = _resolve_requested_stage2_model(args)
    if _is_dereverb_mode(args.workflow_mode):
        return _run_dereverb_route(
            args, model_cache_dir, device_preference, write_done, benchmark_sampler
        )
    if _is_extract_dks_source(args.workflow_mode, args.workflow_source):
        output_root = Path(args.output_dir).resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        stage1_root = output_root / "stage1_normal"
        stage2_root = output_root / "stage2_drumsep"
        stage1_model = run_model
        stage1_requested, stage1_resolved, stage1_preview, live_device_ids = _resolve_normal_runtime_device(device_preference)
        stage1_preview_device, _sep, stage1_preview_name = stage1_preview.partition("|")
        print(
            f"Drum Kit Split route detected: workflow_mode={args.workflow_mode} workflow_source={args.workflow_source}",
            file=sys.stderr,
        )
        print(f"workflow_mode={args.workflow_mode}", file=sys.stderr)
        print(f"workflow_source={args.workflow_source}", file=sys.stderr)
        print(f"ui_device_selected_before_run={device_preference}", file=sys.stderr)
        print(f"backend_device_arg={stage1_resolved}", file=sys.stderr)
        print(f"dks_extract_stage1_runtime=normal", file=sys.stderr)
        print(f"dks_extract_stage1_requested_device={stage1_requested}", file=sys.stderr)
        print(f"dks_extract_stage1_device={stage1_preview_device or stage1_resolved}", file=sys.stderr)
        print(f"dks_extract_stage1_device_name={stage1_preview_name}", file=sys.stderr)
        print(f"dks_extract_stage1_live_device_ids={','.join(live_device_ids)}", file=sys.stderr)
        print(f"dks_extract_intermediate_dir={stage1_root}", file=sys.stderr)
        print(f"dks_extract_stage2_dir={stage2_root}", file=sys.stderr)
        # The same rule as for Stem Split: a chosen card that is not there is refused.
        if _is_another_device(stage1_requested, stage1_preview_device):
            print("dks_extract_stage1_fallback_reason=live_runtime_cpu_only", file=sys.stderr)
            print(
                "Runtime device fallback blocked: the explicitly requested accelerator is unavailable in the live Stem Split runtime.",
                file=sys.stderr,
            )
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 2)
        emit_phase("stage2_preflight")
        emit_progress(0, "Checking Drum Kit backend...")
        if str(device_preference or "").strip().lower() == "mps":
            _configure_mps_runtime_fallback("mps", "mps")
        print(f"timing_utc={_ts()} drumsep_runtime_select_start", file=sys.stderr)
        drumsep_python, runtime_kind, runtime_info = _refuse_quiet_cpu(
            device_preference, *_select_drumsep_runtime(device_preference, model_cache=Path(model_cache_dir)))
        print(f"timing_utc={_ts()} drumsep_runtime_select_end", file=sys.stderr)
        print(f"dks_extract_stage2_backend={runtime_kind}", file=sys.stderr)
        if drumsep_python is None:
            reason = _drumsep_runtime_unavailable_reason(runtime_kind, runtime_info, device_preference)
            runtime_path = Path(
                str(
                    runtime_info.get("cuda_python")
                    or runtime_info.get("cpu_python")
                    or runtime_info.get("rocm_python")
                    or _drumsep_runtime_python_path()
                )
            )
            _emit_direct_dks_stage2_runtime_markers(reason, runtime_path, json.dumps(runtime_info, sort_keys=True))
            print("dks_extract_stage2_runtime=drumsep", file=sys.stderr)
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)
        versions = runtime_info.get("versions") if isinstance(runtime_info.get("versions"), dict) else {}
        device_names = runtime_info.get("device_names") if isinstance(runtime_info.get("device_names"), list) else []
        fallback_reason = str(runtime_info.get("fallback_reason") or "")
        print(f"dks_extract_stage2_runtime=drumsep", file=sys.stderr)
        print(f"dks_extract_stage2_device={runtime_kind}", file=sys.stderr)
        print(f"dks_extract_stage2_requested_device={device_preference}", file=sys.stderr)
        print(f"drumsep_runtime_selected={runtime_kind}", file=sys.stderr)
        print(f"drumsep_runtime_selection_policy={runtime_info.get('selection_policy', '')}", file=sys.stderr)
        print(f"drumsep_python={drumsep_python}", file=sys.stderr)
        print(f"drumsep_gpu_capable={'yes' if runtime_kind in {'cuda', 'rocm', 'mps', 'directml'} else 'no'}", file=sys.stderr)
        print(f"drumsep_torch_version={versions.get('torch', '')}", file=sys.stderr)
        print(f"drumsep_torch_hip={runtime_info.get('torch_hip', '')}", file=sys.stderr)
        print(f"drumsep_device_names={'|'.join(str(x) for x in device_names if str(x).strip())}", file=sys.stderr)
        if runtime_kind == "cpu":
            _emit_cpu_device_identity()
        if fallback_reason:
            print(f"drumsep_runtime_fallback_reason={fallback_reason}", file=sys.stderr)
        use_direct_demix, direct_demix_reason = _should_use_drumsep_mps_direct_demix(
            args.workflow_mode,
            args.workflow_source,
            device_preference,
            runtime_info,
            requested_stage2_model,
        )
        use_managed_wrapper = direct_demix_reason == DRUMSEP_UVR_EQUIVALENT_WRAPPER_REASON
        direct_demix_device = runtime_kind if use_direct_demix and runtime_kind in {"cpu", "mps"} else ""
        managed_wrapper_device = runtime_kind if use_managed_wrapper and runtime_kind in {"cpu", "mps"} else ""
        print(f"drumsep_direct_demix_gate={'enabled' if use_direct_demix else 'disabled'}", file=sys.stderr)
        print(f"drumsep_direct_demix_gate_reason={direct_demix_reason}", file=sys.stderr)
        print(f"drumsep_mps_direct_demix_gate={'enabled' if use_direct_demix else 'disabled'}", file=sys.stderr)
        print(f"drumsep_mps_direct_demix_gate_reason={direct_demix_reason}", file=sys.stderr)
        ok, requested_model, resolved_model, known_err = _direct_dks_preflight_check(
            requested_stage2_model,
            model_cache_dir,
            runtime_info=runtime_info,
            allow_six_stem_helper=(use_direct_demix or use_managed_wrapper),
            allow_downloads=False,
        )
        if not ok:
            known_err_text = str(known_err or "")
            known_err_lower = known_err_text.lower()
            if known_err_text.startswith("backend_limited:"):
                _emit_direct_dks_backend_limited_markers(
                    requested_model or requested_stage2_model,
                    resolved_model or "",
                    known_err_text[len("backend_limited:"):],
                )
            else:
                reason = _classify_direct_dks_preflight_reason(known_err_lower)
                _emit_direct_dks_preflight_markers(reason, requested_model or requested_stage2_model, resolved_model or "", known_err_text)
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)
        requested_stage2_model = requested_model or requested_stage2_model
        run_model = resolved_model or run_model
        # Both stage workspaces are created only after runtime selection and preflight accept the request;
        # a rejected request leaves no empty stage1 or stage2 directories behind.
        stage1_root.mkdir(parents=True, exist_ok=True)
        stage2_root.mkdir(parents=True, exist_ok=True)
        cuda_adapter = runtime_info.get("cuda_adapter")
        try:
            emit_progress(0, "Stage 1/2 - Extracting drums: Loading model...")
            emit_phase("stage1_parent_start")
            runtime_env = _emit_runtime_diagnostics(stage1_preview_device or stage1_resolved)
            _configure_mps_runtime_fallback(stage1_requested, stage1_resolved)
            stage1_runtime_device = _apply_mps_experimental_policy(
                stage1_requested,
                stage1_preview_device or stage1_resolved,
                stage1_model,
            )
            if cuda_adapter:
                _, stage1_adapter = core_devices.bind_cuda_device(cuda_adapter["device"], cuda_adapter["identity"])
                stage1_runtime_device = stage1_adapter["device"]
            _enable_torch_weights_only_compat(stage1_model, stage1_runtime_device)
            emit_phase("model_setup_start")
            stage1_sep = StemSeparator(model=stage1_model, device=stage1_runtime_device)
            emit_phase("model_setup_end")

            def stage1_progress(pct: float, msg: str):
                detail = str(msg or "").strip() or "Extracting drums..."
                if not detail.startswith("Stage 1/2 -"):
                    detail = f"Stage 1/2 - Extracting drums: {detail}"
                emit_progress(pct / 2 if "Demucs segments " in detail else 0, detail)

            stage1_sep.on_progress = stage1_progress
            with _working_directory(stage1_root):
                emit_phase("separate_start")
                try:
                    stage1_result = stage1_sep.separate(args.input, str(stage1_root), stems=["drums"])
                finally:
                    evidence = getattr(stage1_sep, "runtime_evidence", None)
                    if isinstance(evidence, dict) and evidence:
                        s1_rt = str(evidence.get("runtime_selected") or evidence.get("backend_runtime") or "").strip()
                        s1_dev = str(evidence.get("selected_device") or "").strip()
                        s1_name = str(evidence.get("selected_device_name") or "").strip()
                        if s1_rt:
                            print(f"dks_extract_stage1_effective_runtime={s1_rt}", file=sys.stderr)
                        if s1_dev:
                            print(f"dks_extract_stage1_effective_device={s1_dev}", file=sys.stderr)
                        if s1_name and s1_name.lower() != "unknown":
                            print(f"dks_extract_stage1_effective_device_name={s1_name}", file=sys.stderr)
                        if s1_rt.lower() == "cpu":
                            _emit_cpu_device_identity()
                emit_phase("separate_end")
            if cuda_adapter and getattr(stage1_sep, "runtime_evidence", {}).get("selected_device") != cuda_adapter["device"]:
                raise RuntimeError("Kit Split Demucs did not execute on the selected NVIDIA CUDA adapter")
            print("stage1_mapping_source=generated_stem_token", file=sys.stderr)
            for identity, stem_path in sorted(stage1_result.stems.items()):
                print(
                    f"stage1_output_identity={identity}|{Path(stem_path).name}",
                    file=sys.stderr,
                )
            stage1_stems = _map_reaper_stems_from_result(stage1_result, stage1_root)
            drums_input = Path(stage1_stems.get("drums", stage1_root / "drums.wav")).resolve()
            if not drums_input.exists():
                print("error_stage=stage1_parent", file=sys.stderr)
                print("error_reason=missing_drums_intermediate", file=sys.stderr)
                print(f"dks_extract_stage1_output={drums_input}", file=sys.stderr)
                return _finish_benchmark_run(benchmark_sampler, 1)
            print(f"dks_extract_stage1_output={drums_input}", file=sys.stderr)
            emit_phase("stage1_parent_end")

            emit_progress(50, "Starting Drum Kit runtime [Stage 2]...")
            emit_phase("stage2_separate")
            stage2_backend = _detect_dks_extract_stage2_backend(runtime_kind, runtime_info, drumsep_python)
            helper_device = "cuda" if cuda_adapter else _resolve_benchmark_drumsep_helper_device(
                device_preference, runtime_kind, drumsep_python
            )[0]
            with _dks_extract_stage2_lock(output_root, stage2_backend):
                helper_ok, helper_stems, helper_reason, helper_detail = _run_direct_dks_drumsep_helper(
                    drums_input,
                    stage2_root,
                    model_cache_dir,
                    drumsep_python,
                    requested_stage2_model,
                    run_model,
                    route="direct-demix" if use_direct_demix else "wrapper",
                    device=direct_demix_device if use_direct_demix else (managed_wrapper_device or helper_device),
                    requested_device=device_preference,
                    backend_runtime=direct_demix_device if use_direct_demix else stage2_backend,
                    **({"cuda_uuid": cuda_adapter["uuid"]} if cuda_adapter else {}),
                )
            if not helper_ok:
                stage = "stage2_separate"
                if helper_reason == "drumsep_model_load_failed":
                    stage = "stage2_model_load"
                elif helper_reason in {"drumsep_output_count_mismatch", "drumsep_direct_demix_failed"}:
                    stage = "stage2_output_validation"
                _emit_direct_dks_helper_failure_markers(
                    helper_reason or "drumsep_helper_failed",
                    stage,
                    requested_stage2_model,
                    run_model,
                    helper_detail,
                )
                emit_phase("python_error")
                if write_done:
                    write_done("ERROR")
                return _finish_benchmark_run(benchmark_sampler, 1)
            emit_phase("stem_write_start")
            emit_progress(95, "Writing drum tracks...")
            final_stems: Dict[str, str] = {}
            for stem_name, stage2_path in helper_stems.items():
                src = Path(stage2_path).resolve()
                dst = output_root / src.name
                if dst.exists():
                    dst.unlink()
                shutil.move(str(src), str(dst))
                final_stems[stem_name] = str(dst)
            print(json.dumps(final_stems))
            emit_phase("stem_write_end")
            emit_phase("python_done")
            if write_done:
                write_done("DONE")
            return _finish_benchmark_run(benchmark_sampler, 0)
        except Exception as exc:
            import traceback

            traceback_text = traceback.format_exc()
            print(f"ERROR: {exc}", file=sys.stderr)
            print(traceback_text, file=sys.stderr, end="" if traceback_text.endswith("\n") else "\n")
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)

    if _is_direct_dks_source(args.workflow_mode, args.workflow_source):
        emit_phase("stage2_preflight")
        emit_progress(0, "Preparing Direct Drum Kit...")
        print(f"timing_utc={_ts()} drumsep_runtime_select_start", file=sys.stderr)
        print(
            f"Direct Drum Kit Split route detected: workflow_mode={args.workflow_mode} workflow_source={args.workflow_source}",
            file=sys.stderr,
        )
        print(f"ui_device_selected_before_run={device_preference}", file=sys.stderr)
        print(f"backend_device_arg={device_preference}", file=sys.stderr)
        if str(device_preference or "").strip().lower() == "mps":
            _configure_mps_runtime_fallback("mps", "mps")
        drumsep_python, runtime_kind, runtime_info = _refuse_quiet_cpu(
            device_preference, *_select_drumsep_runtime(device_preference, model_cache=Path(model_cache_dir)))
        if chosen_identity and drumsep_python is not None:
            drum_cards = [(f"cuda:{index}", str(name), "")
                          for index, name in enumerate(runtime_info.get("device_names") or [])]
            chosen_device = device_preference
            device_preference = _find_chosen_card(chosen_device, chosen_identity, drum_cards)
            print(f"chosen_device={chosen_device} chosen_device_now={device_preference or 'missing'}", file=sys.stderr)
            if device_preference is None:
                return _finish_benchmark_run(benchmark_sampler, _refuse_missing_device(chosen_device, drum_cards, write_done))
        print(f"timing_utc={_ts()} drumsep_runtime_select_end", file=sys.stderr)
        if drumsep_python is None:
            reason = _drumsep_runtime_unavailable_reason(runtime_kind, runtime_info, device_preference)
            runtime_path = Path(
                str(
                    runtime_info.get("cuda_python")
                    or runtime_info.get("cpu_python")
                    or runtime_info.get("rocm_python")
                    or _drumsep_runtime_python_path()
                )
            )
            _emit_direct_dks_stage2_runtime_markers(reason, runtime_path, json.dumps(runtime_info, sort_keys=True))
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)
        versions = runtime_info.get("versions") if isinstance(runtime_info.get("versions"), dict) else {}
        device_names = runtime_info.get("device_names") if isinstance(runtime_info.get("device_names"), list) else []
        fallback_reason = str(runtime_info.get("fallback_reason") or "")
        print(f"drumsep_runtime_selected={runtime_kind}", file=sys.stderr)
        print(
            f"drumsep_runtime_selection_policy={runtime_info.get('selection_policy', '')}",
            file=sys.stderr,
        )
        print(f"drumsep_python={drumsep_python}", file=sys.stderr)
        print(f"drumsep_gpu_capable={'yes' if runtime_kind in {'cuda', 'rocm', 'mps', 'directml'} else 'no'}", file=sys.stderr)
        print(f"drumsep_torch_version={versions.get('torch', '')}", file=sys.stderr)
        print(f"drumsep_torch_hip={runtime_info.get('torch_hip', '')}", file=sys.stderr)
        print(f"drumsep_device_names={'|'.join(str(x) for x in device_names if str(x).strip())}", file=sys.stderr)
        if runtime_kind == "cpu":
            _emit_cpu_device_identity()
        if fallback_reason:
            print(f"drumsep_runtime_fallback_reason={fallback_reason}", file=sys.stderr)
        use_direct_demix, direct_demix_reason = _should_use_drumsep_mps_direct_demix(
            args.workflow_mode,
            args.workflow_source,
            device_preference,
            runtime_info,
            run_model,
        )
        use_managed_wrapper = direct_demix_reason == DRUMSEP_UVR_EQUIVALENT_WRAPPER_REASON
        direct_demix_device = runtime_kind if use_direct_demix and runtime_kind in {"cpu", "mps"} else ""
        managed_wrapper_device = runtime_kind if use_managed_wrapper and runtime_kind in {"cpu", "mps"} else ""
        print(f"drumsep_direct_demix_gate={'enabled' if use_direct_demix else 'disabled'}", file=sys.stderr)
        print(f"drumsep_direct_demix_gate_reason={direct_demix_reason}", file=sys.stderr)
        print(f"drumsep_mps_direct_demix_gate={'enabled' if use_direct_demix else 'disabled'}", file=sys.stderr)
        print(f"drumsep_mps_direct_demix_gate_reason={direct_demix_reason}", file=sys.stderr)
        try:
            ok, requested_model, resolved_model, known_err = _direct_dks_preflight_check(
                run_model,
                model_cache_dir,
                runtime_info=runtime_info,
                allow_six_stem_helper=(use_direct_demix or use_managed_wrapper),
                allow_downloads=False,
            )
            if not ok:
                known_err_text = str(known_err or "")
                known_err_lower = known_err_text.lower()
                if known_err_text.startswith("backend_limited:"):
                    _emit_direct_dks_backend_limited_markers(
                        requested_model or run_model,
                        resolved_model or "",
                        known_err_text[len("backend_limited:"):],
                    )
                else:
                    reason = _classify_direct_dks_preflight_reason(known_err_lower)
                    _emit_direct_dks_preflight_markers(reason, requested_model or run_model, resolved_model or "", known_err_text)
                emit_phase("python_error")
                if write_done:
                    write_done("ERROR")
                return _finish_benchmark_run(benchmark_sampler, 1)
            requested_stage2_model = requested_model or requested_stage2_model
            run_model = resolved_model or run_model
        except Exception as exc:
            _emit_direct_dks_preflight_markers("drumsep_model_download_failed", run_model, "", str(exc))
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)
        output_root = Path(args.output_dir).resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        emit_phase("separate_start")
        print(f"timing_utc={_ts()} drumsep_helper_start", file=sys.stderr)
        stage2_backend = _detect_dks_extract_stage2_backend(runtime_kind, runtime_info, drumsep_python)
        cuda_adapter = runtime_info.get("cuda_adapter")
        helper_device = "cuda" if cuda_adapter else _resolve_benchmark_drumsep_helper_device(
            device_preference, runtime_kind, drumsep_python
        )[0]
        helper_ok, helper_stems, helper_reason, helper_detail = _run_direct_dks_drumsep_helper(
            Path(args.input).resolve(),
            output_root,
            model_cache_dir,
            drumsep_python,
            requested_stage2_model,
            run_model,
            route="direct-demix" if use_direct_demix else "wrapper",
            device=direct_demix_device if use_direct_demix else (managed_wrapper_device or helper_device),
            requested_device=device_preference,
            backend_runtime=direct_demix_device if use_direct_demix else stage2_backend,
            **({"cuda_uuid": cuda_adapter["uuid"]} if cuda_adapter else {}),
        )
        if not helper_ok:
            stage = "stage2_separate"
            if helper_reason == "drumsep_model_load_failed":
                stage = "stage2_model_load"
            elif helper_reason in {"drumsep_output_count_mismatch", "drumsep_direct_demix_failed"}:
                stage = "stage2_output_validation"
            _emit_direct_dks_helper_failure_markers(
                helper_reason or "drumsep_helper_failed",
                stage,
                requested_stage2_model,
                run_model,
                helper_detail,
            )
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)
        emit_phase("separate_end")
        emit_phase("stem_write_start")
        emit_progress(95, "Writing drum tracks...")
        print(json.dumps(helper_stems))
        emit_phase("stem_write_end")
        emit_phase("python_done")
        if write_done:
            write_done("DONE")
        return _finish_benchmark_run(benchmark_sampler, 0)

    requested_device, resolved_device, preview_text, live_device_ids = _resolve_normal_runtime_device(device_preference)
    preview_device_id, _sep, preview_device_name = preview_text.partition("|")
    print(f"normal_workflow_backend_seen_device_request={requested_device}", file=sys.stderr)
    print(f"normal_workflow_live_device_ids={','.join(live_device_ids)}", file=sys.stderr)
    print(f"normal_workflow_backend_seen_device_resolved={resolved_device}", file=sys.stderr)
    print(f"normal_workflow_backend_preview_device={preview_device_id}", file=sys.stderr)
    print(f"normal_workflow_backend_preview_name={preview_device_name}", file=sys.stderr)
    workflow_mode = str(args.workflow_mode or "stems").strip() or "stems"
    workflow_source = str(args.workflow_source or "normal").strip() or "normal"
    route = "normal"
    stage = "single_stage"
    backend = _resolve_normal_workflow_backend(resolved_device)
    print(f"workflow_source={workflow_source}", file=sys.stderr)
    print(f"workflow_mode={workflow_mode}", file=sys.stderr)
    print(f"route={route}", file=sys.stderr)
    print(f"stage={stage}", file=sys.stderr)
    print(f"model_name={run_model}", file=sys.stderr)
    print(f"device={resolved_device}", file=sys.stderr)
    print(f"backend={backend}", file=sys.stderr)
    if backend == "cpu" or str(resolved_device or "").strip().lower() == "cpu":
        _emit_cpu_device_identity()
    if _is_another_device(device_preference, preview_device_id):
        print("normal_workflow_backend_fallback_reason=live_runtime_cpu_only", file=sys.stderr)
        print(
            "Runtime device fallback blocked: the explicitly requested accelerator is unavailable in the live Stem Split runtime.",
            file=sys.stderr,
        )
        return 2

    runtime_env: Dict[str, object] = {}
    try:
        output_root = Path(args.output_dir).resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        _configure_mps_runtime_fallback(device_preference, resolved_device)
        resolved_device = _apply_mps_experimental_policy(
            device_preference,
            resolved_device,
            run_model,
        )
        runtime_env = _emit_runtime_diagnostics(resolved_device)
        _enable_torch_weights_only_compat(run_model, resolved_device)

        _emit_device_in_use(resolved_device, preview_device_name)
        emit_phase("model_setup_start")
        sep = StemSeparator(model=run_model, device=resolved_device)
        emit_phase("model_setup_end")

        def reaper_progress(pct: float, msg: str):
            emit_progress(pct, msg)

        sep.on_progress = reaper_progress

        with _working_directory(output_root):
            emit_phase("separate_start")
            try:
                result = sep.separate(args.input, str(output_root), stems=stems or None)
            finally:
                # Final runtime truth is known once the separator has been
                # configured, so emit it even when separation itself fails.
                _emit_normal_runtime_evidence(sep)
            emit_phase("separate_end")

        # audio-separator writes model outputs inside sep.separate(); this phase
        # brackets the REAPER-facing output mapping and final stem renames.
        emit_phase("stem_write_start")
        reaper_stems = _map_reaper_stems_from_result(result, output_root)

        emit_phase("stem_write_end")

        # Print de JSON die Lua verwacht
        print(json.dumps(reaper_stems))

        emit_phase("python_done")
        if write_done:
            write_done("DONE")

        return 0
    except Exception as exc:
        import traceback

        traceback_text = traceback.format_exc()
        if (_is_direct_dks_source(args.workflow_mode, args.workflow_source) or _is_extract_dks_source(args.workflow_mode, args.workflow_source)) and _is_known_drumsep_runtime_unsupported_error(exc, traceback_text, run_model):
            _emit_direct_dks_runtime_unsupported_markers(
                requested_stage2_model or run_model,
                run_model,
                "audio_separator mdxc loader missing expected config field 'model'",
            )
            emit_phase("python_error")
            if write_done:
                write_done("ERROR")
            return _finish_benchmark_run(benchmark_sampler, 1)
        failure, model_failure = _classify_final_failure(
            exc,
            traceback_text,
            device_preference,
            resolved_device,
            run_model,
            runtime_env,
        )
        # A proven CUDA architecture/runtime failure (e.g. "no kernel image is
        # available for execution on the device") is an explicit, unambiguous
        # diagnosis from the exception text itself. It must win over the
        # model-download/VPN-firewall classifier below, which only pattern-matches
        # loosely on network-error substrings and could otherwise coincidentally
        # fire on the same traceback and surface a misleading download hint.
        if model_failure:
            print(f"STEMWERK_ERROR_CLASS={model_failure['error_class']}", file=sys.stderr)
            print(f"STEMWERK_ERROR_HINT={model_failure['error_hint']}", file=sys.stderr)
            print(f"STEMWERK_MODEL_CACHE_HINT={model_failure['model_cache_hint']}", file=sys.stderr)
            if model_failure.get("model_url"):
                print(f"STEMWERK_MODEL_URL={model_failure['model_url']}", file=sys.stderr)
            if model_failure.get("model_path"):
                print(f"STEMWERK_MODEL_PATH={model_failure['model_path']}", file=sys.stderr)
        if failure:
            if failure.get("error_reason"):
                print(f"error_reason={failure['error_reason']}", file=sys.stderr)
            if failure.get("error_hint"):
                print(f"error_hint={failure['error_hint']}", file=sys.stderr)
            print(failure["marker"], file=sys.stderr)
            for key, value in failure.get("details", {}).items():
                if value in (None, ""):
                    continue
                print(f"STEMWERK_MPS_CONTEXT {key}={value}", file=sys.stderr)
                print(f"STEMWERK_DIAG {key}={value}", file=sys.stderr)
        print(f"ERROR: {exc}", file=sys.stderr)
        print(traceback_text, file=sys.stderr, end="" if traceback_text.endswith("\n") else "\n")
        emit_phase("python_error")
        if write_done:
            write_done("ERROR")
        return _finish_benchmark_run(benchmark_sampler, 1)


if __name__ == "__main__":
    _leave(_remember_directml_selfchecks(main()))
