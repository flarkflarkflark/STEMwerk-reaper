"""Shared STEMwerk setup selection and verified resource planning."""
import argparse
import contextlib
from datetime import datetime, timezone
import functools
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
# The setup entry point uses isolated Python. Resolve bundled modules explicitly.
sys.path.insert(0, str(HERE))
import stemwerk_model_provision as provision
import stemwerk_wheel_cache as wheel_cache
if sys.platform.startswith("linux"):
    import stemwerk_drum_identity as drum_v2

REGISTRY = json.loads((HERE / "stemwerk_components.json").read_text(encoding="utf-8"))
CATALOG = provision.load_catalog()
MODELS = {
    **json.loads((HERE / "stemwerk_core_models.json").read_text(encoding="utf-8")),
    **CATALOG.MODEL_CATALOG,
}
# Models the user may also supply from a folder of their own instead of downloading them.
IMPORTABLE = frozenset(CATALOG.MODEL_CATALOG)
CUDA_PROFILE = REGISTRY["cuda_profile"]
# The same PyTorch for CUDA 12.6: the only build with kernels for the GTX 900 and 10 series.
CUDA_PROFILE_CU126 = {**CUDA_PROFILE, **REGISTRY["cuda_profile_cu126"]}
CUDA_PROFILE_NON_TORCH_PINS = (
    "audio-separator", "numpy", "onnx", "onnxruntime", "onnx2torch",
    "numba", "llvmlite", "librosa", "scipy", "soundfile", "ml-collections",
)
# The NVIDIA runtime on Windows uses a newer PyTorch than these two packages name, because newer
# cards need it ($torchCudaVersion in STEMwerk_Bootstrap_Windows.ps1). Exactly this version is accepted.
WINDOWS_CUDA_TORCH = "2.7.1+cu128"
WINDOWS_CUDA_ACCEPTED_CONFLICTS = frozenset({
    ("audio-separator", "torch", WINDOWS_CUDA_TORCH), ("julius", "torch", WINDOWS_CUDA_TORCH)})
AUDIO_SEPARATOR_RUNTIME_IMPORTS = (
    "beartype",
    "diffq",
    "einops",
    "julius",
    "librosa",
    "ml_collections",
    "onnx",
    "onnx2torch",
    "pydub",
    "requests",
    "resampy",
    "rotary_embedding_torch",
    "samplerate",
    "scipy",
    "six",
    "tqdm",
    "yaml",
)
MAIN_RUNTIME_IMPORTS = (
    "stemwerk_core",
    "stemwerk_core.devices",
    "audio_separator",
    "audio_separator.separator.architectures.demucs_separator",
    "torch",
    "torchaudio",
    "torchvision",
    "onnxruntime",
    "soundfile",
    "numpy",
    "numba",
    "llvmlite",
    *AUDIO_SEPARATOR_RUNTIME_IMPORTS,
)
MAIN_REQUIRED_DISTRIBUTIONS = (
    "audio-separator",
    "stemwerk-core",
    "torch",
    "torchaudio",
    "torchvision",
    "onnxruntime",
    "numpy",
    "numba",
    "llvmlite",
    "librosa",
    "soundfile",
)
TORCH_STACK_DISTRIBUTIONS = frozenset({"torch", "torchaudio", "torchvision"})
IMPORT_TO_DISTRIBUTION = {
    "audio_separator": "audio-separator",
    "stemwerk_core": "stemwerk-core",
    "ml_collections": "ml-collections",
    "rotary_embedding_torch": "rotary-embedding-torch",
    "yaml": "PyYAML",
}
MAIN_COMPONENT_GROUPS = {
    "demucs": {
        "imports": ("audio_separator.separator.architectures.demucs_separator", "julius", "diffq", "einops"),
        "distributions": ("diffq", "julius", "einops"),
        "pins": {},
    },
    "roformer": {
        "imports": ("ml_collections", "beartype", "rotary_embedding_torch", "einops"),
        "distributions": ("ml-collections", "beartype", "rotary-embedding-torch", "einops"),
        "pins": {},
    },
    "foxjoy": {
        "imports": ("onnx", "onnx2torch"),
        "distributions": ("onnx", "onnx2torch"),
        "pins": {"onnx2torch": "1.5.15"},
    },
}
MAIN_GROUP_IMPORTS = frozenset(
    name for group in MAIN_COMPONENT_GROUPS.values() for name in group["imports"]
)
MAIN_GROUP_DISTRIBUTIONS = frozenset(
    name for group in MAIN_COMPONENT_GROUPS.values() for name in group["distributions"]
)
MAIN_CORE_IMPORTS = tuple(name for name in MAIN_RUNTIME_IMPORTS if name not in MAIN_GROUP_IMPORTS)

DRUM_VENVS = {"cpu": ".venv-drumsep", "rocm": ".venv-drumsep-rocm", "cuda": ".venv-drumsep-cuda",
              "directml": ".venv-drumsep-directml"}
DRUM_INSTALL_MODES = {"cpu": "drumsep-runtime", "rocm": "drumsep-rocm-runtime", "cuda": "drumsep-cuda-runtime",
                      "directml": "drumsep-directml-runtime"}
WINDOWS_AUDIO_SEPARATOR_VERSION = "0.24.4"
WINDOWS_DRUMSEP_AUDIO_SEPARATOR_VERSION = "0.34.1"
# DirectML runs the Plus models only on a discrete Radeon RX (see stemwerk_core.devices).
DIRECTML_PLUS_COMPONENTS = frozenset({"vocals_hq", "vocal_dereverb"})
DRUM_FAILURES = {
    "python_missing", "verify_failed", "pip_check_failed", "model_missing",
    "model_load_failed", "model_integrity_failed", "runtime_changed",
    "drum_runtime_missing", "package_install_failed", "cpu_torch_install_failed",
    "rocm_torch_install_failed", "cuda_torch_install_failed", "pip_upgrade_failed", "venv_create_failed",
    "wheelcache_sdist_unsupported", "wheelcache_offline_miss",
    "rocm_profile_contract_mismatch",
}
# A GPU that calculates wrongly during Setup; see check_gpu_math in stemwerk_core.devices.
GPU_CHECK_FAILED = "gpu_check_failed"
DRUMSEP_CPU_TORCH_PINS = {
    "torch": "2.12.0+cpu",
    "torchvision": "0.27.0+cpu",
}
DRUMSEP_ROCM_PROFILES = {
    "rocm7.0": {
        "torch": "2.10.0+rocm7.0",
        "torchvision": "0.25.0+rocm7.0",
        "torchaudio": "2.10.0+rocm7.0",
        "hip_exact": "7.0.51831",
        "hip_prefix": "7.0",
        "hip_series": (7, 0),
        "device_policy": "rx9070_qualified",
        "index_url": "https://download.pytorch.org/whl/rocm7.0",
        "policy": "rocm7_gfx1201_align_main_runtime",
    },
    "rocm6.4": {
        "torch": "2.9.1+rocm6.4",
        "torchvision": "0.24.1+rocm6.4",
        "torchaudio": "2.9.1+rocm6.4",
        "hip_exact": None,
        "hip_prefix": "6.4",
        "hip_series": (6, 4),
        "device_policy": "amd_generic",
        "index_url": "https://download.pytorch.org/whl/rocm6.4",
        "policy": "rocm6_4_default",
    },
}
DRUMSEP_ROCM_TORCH_STACKS = (
    (
        DRUMSEP_ROCM_PROFILES["rocm7.0"]["torch"],
        DRUMSEP_ROCM_PROFILES["rocm7.0"]["torchvision"],
        DRUMSEP_ROCM_PROFILES["rocm7.0"]["torchaudio"],
        DRUMSEP_ROCM_PROFILES["rocm7.0"]["hip_exact"],
    ),
    (
        DRUMSEP_ROCM_PROFILES["rocm6.4"]["torch"],
        DRUMSEP_ROCM_PROFILES["rocm6.4"]["torchvision"],
        DRUMSEP_ROCM_PROFILES["rocm6.4"]["torchaudio"],
        DRUMSEP_ROCM_PROFILES["rocm6.4"]["hip_exact"],
    ),
)


def _hip_matches(profile, hip):
    """HIP identity check: exact build when pinned, else exact major.minor series.

    torch.version.hip is a build-time constant of the installed wheel, e.g.
    "6.4.43484-123abc". The series form compares numeric components, so
    "6.40.0" or "6.4" alone never satisfy the 6.4 series.
    """
    hip = str(hip or "").strip()
    if profile["hip_exact"] is not None:
        return hip == profile["hip_exact"]
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.]+)?", hip)
    return bool(m) and (int(m.group(1)), int(m.group(2))) == tuple(profile["hip_series"])


def _rocm_profile_matches(profile, t_ver, tv_ver, ta_ver, hip, cuda, *, allow_any_hip=False):
    # allow_any_hip is retained for call compatibility only: the HIP identity
    # is a property of the installed wheel and is checked for every route,
    # including CPU-via-ROCm.
    if cuda or not hip:
        return False
    if (t_ver, tv_ver, ta_ver) != (profile["torch"], profile["torchvision"], profile["torchaudio"]):
        return False
    return _hip_matches(profile, hip)


def drumsep_rocm_profile_for_stack(t_ver, tv_ver, ta_ver, hip, cuda):
    """Return the unique ROCm profile name the installed stack satisfies, else None."""
    matches = [
        name for name, profile in DRUMSEP_ROCM_PROFILES.items()
        if _rocm_profile_matches(profile, t_ver, tv_ver, ta_ver, hip, cuda)
    ]
    return matches[0] if len(matches) == 1 else None
DRUMSEP_MDXC_PINS = {
    "audio-separator": "0.34.1",
    "numpy": "2.4.6",
    "onnxruntime": "1.26.0",
    "onnx": "1.21.0",
    "onnx2torch": "1.5.15",
    "onnx2torch-py313": "1.6.0",
    "numba": "0.65.1",
    "beartype": "0.18.5",
    "einops": "0.8.2",
    "julius": "0.2.8",
    "librosa": "0.11.0",
    "ml-collections": "1.1.0",
    "pydub": "0.25.1",
    "PyYAML": "6.0.3",
    "requests": "2.34.2",
    "resampy": "0.4.3",
    "rotary-embedding-torch": "0.6.5",
    "samplerate": "0.1.0",
    "scipy": "1.17.1",
    "six": "1.17.0",
    "tqdm": "4.67.3",
}
def installed_cuda_profile():
    """The CUDA profile whose PyTorch is installed here; the cu128 one when neither is."""
    import importlib.metadata as md
    try:
        return CUDA_PROFILE_CU126 if md.version("torch") == CUDA_PROFILE_CU126["torch"] else CUDA_PROFILE
    except md.PackageNotFoundError:
        return CUDA_PROFILE


def cuda_profile_for_host(hardware):
    """The CUDA profile that Setup installs for the NVIDIA cards in this PC."""
    majors = {str(row.get("compute_capability")).partition(".")[0]
              for row in (hardware or []) if is_cuda_qualified_adapter(row)}
    old_only = majors and majors <= {str(major) for major in CUDA_PROFILE_CU126["compute_majors"]}
    return CUDA_PROFILE_CU126 if old_only else CUDA_PROFILE


def drumsep_torch_pins(source, rocm_profile=None):
    """Exact torch-family pins for one DrumSep runtime profile."""
    if source == "cpu":
        return dict(DRUMSEP_CPU_TORCH_PINS)
    if source == "cuda":
        profile = installed_cuda_profile()
        return {name: profile[name] for name in ("torch", "torchvision", "torchaudio")}
    if source == "rocm" and rocm_profile in DRUMSEP_ROCM_PROFILES:
        profile = DRUMSEP_ROCM_PROFILES[rocm_profile]
        return {name: profile[name] for name in ("torch", "torchvision", "torchaudio")}
    raise ValueError(f"drumsep_profile_unknown:{source}:{rocm_profile}")


def drumsep_constraints_text(source, rocm_profile=None):
    """The complete DrumSep constraint set; the only source for constraint files."""
    pins = {**drumsep_torch_pins(source, rocm_profile), **DRUMSEP_MDXC_PINS}
    return "".join(f"{name}=={version}\n" for name, version in pins.items())


def drumsep_mdxc_install_specs():
    """MDXC dependency roots installed after audio-separator, in a fixed order."""
    return [f"{name}=={version}" for name, version in DRUMSEP_MDXC_PINS.items() if name != "audio-separator"]


DRUMSEP_RUNTIME_IMPORTS = (
    "audio_separator",
    "audio_separator.separator",
    "audio_separator.separator.architectures.mdxc_separator",
    "torch",
    "torchvision",
    "onnxruntime",
    "soundfile",
    "numpy",
    "numba",
    "llvmlite",
    "beartype",
    "einops",
    "julius",
    "librosa",
    "ml_collections",
    "onnx",
    "onnx2torch",
    "pydub",
    "requests",
    "resampy",
    "rotary_embedding_torch",
    "samplerate",
    "scipy",
    "six",
    "tqdm",
    "yaml",
)
DRUMSEP_ALLOWED_MISSING = {"audio-separator": ("diffq", "diffq-fixed")}
_URL_USERINFO_RE = re.compile(r"(https?://)[^/@\s]+@")
_URL_QUERY_RE = re.compile(r"(https?://[^\s?#]+)[?#][^\s]*")
_CONTROL_WS_RE = re.compile(r"[\r\n\t\x00-\x1f\x7f]+")


def _sanitize_failure_detail(raw, *, limit=180):
    text = str(raw or "")
    text = _CONTROL_WS_RE.sub(" ", text)
    text = _URL_USERINFO_RE.sub(r"\1***@", text)
    text = _URL_QUERY_RE.sub(r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text

PCI_FAMILIES = {
    "0x7550": "Navi 48",
    "0x15bf": "Phoenix",
}


def is_windows(system=None):
    return (system or platform.system()) == "Windows"


def venv_python(venv):
    """A venv interpreter: the layout present on disk, otherwise the host layout."""
    layouts = [venv / "Scripts" / "python.exe", venv / "bin" / "python"]
    if not is_windows():
        layouts.reverse()
    return next((path for path in layouts if path.exists()), layouts[0])


def is_link(path):
    """Symlink, or on Windows also a junction: both redirect to another tree."""
    if path.is_symlink():
        return True
    if os.name != "nt":
        return False
    try:
        tag = getattr(os.lstat(path), "st_reparse_tag", 0)
    except OSError:
        return False
    return tag in (0xA000000C, 0xA0000003)  # IO_REPARSE_TAG_SYMLINK, MOUNT_POINT


def is_apple_silicon(system, machine=None):
    return system == "Darwin" and (machine or platform.machine()) in {"arm64", "aarch64"}


def is_macos(system):
    """Every Mac has one runtime, made by the macOS bootstrap. Only Apple Silicon runs more than Stem Split."""
    return system == "Darwin"


def supported(component, system, machine):
    return (component["required"] or system in ("Linux", "Windows")
            or is_apple_silicon(system, machine))


def resolve(selected, system, machine):
    """Resolve user selection to unique resources with explicit owners."""
    selected = set(selected)
    components = []
    models = {}
    assets = {}
    runtimes = {}
    for component in REGISTRY["components"]:
        cid = component["id"]
        if cid not in selected and not component["required"]:
            continue
        if not supported(component, system, machine):
            raise ValueError("unsupported_component")
        selected.discard(cid)
        components.append(cid)
        for runtime in component["runtime"]:
            runtimes.setdefault(runtime, []).append(cid)
        for model_id in component["models"]:
            models.setdefault(model_id, []).append(cid)
            for asset in MODELS[model_id]["assets"]:
                entry = assets.setdefault(asset["file"], {
                    **asset, "model": model_id,
                    "source": "download",
                    "owners": [],
                })
                if entry["sha256"] != asset["sha256"]:
                    raise ValueError("conflicting_model_identity")
                if cid not in entry["owners"]:
                    entry["owners"].append(cid)
    if selected:
        raise ValueError("unknown_component")
    return {"schema": REGISTRY["schema"], "components": components, "models": models,
            "assets": assets, "runtimes": runtimes}


def asset_status(path, entry):
    if is_link(path):
        return "invalid"
    return provision.verify_file(CATALOG, MODELS[entry["model"]], entry, str(path))["state"]


def bundled_models(model):
    folder = "drumsep-models" if model == "drumsep" else "models"
    return HERE.parent / "_bundled" / folder


def supplied_by_user(folder, model_id, filename):
    """The user's own folder holds this file, so it is imported rather than downloaded."""
    return folder is not None and model_id in IMPORTABLE and (folder / filename).is_file()


def make_plan(selected, cache, system, machine, *, status_cache=None, local_source=None):
    plan = resolve(selected, system, machine)
    def check_asset(path, entry):
        if status_cache is None:
            return asset_status(path, entry)
        key = (str(path), entry["model"], entry["file"], entry["sha256"])
        if key not in status_cache:
            status_cache[key] = asset_status(path, entry)
        return status_cache[key]
    for filename, asset in plan["assets"].items():
        asset["state"] = check_asset(cache / filename, asset)
        if asset["state"] != "ok" and asset["source"] == "download":
            if supplied_by_user(local_source, asset["model"], filename):
                asset["source"] = "local"
            elif check_asset(bundled_models(asset["model"]) / filename, asset) == "ok":
                asset["source"] = "bundled"
    missing = [asset for asset in plan["assets"].values() if asset["state"] != "ok"]
    plan["model_bytes"] = sum(asset["size"] for asset in missing)
    for source in ("download", "local"):
        plan[source + "_bytes"] = sum(asset["size"] for asset in missing if asset["source"] == source)
    plan["model_space_peak_bytes"] = plan["model_bytes"]
    plan["free_model_bytes"] = provision._free_bytes(str(cache))
    return plan


def has_rocm_gfx_override(environ=None):
    env = os.environ if environ is None else environ
    return any(value and key.startswith("HSA_OVERRIDE_GFX_VERSION") for key, value in env.items())


def is_rocm_qualified_adapter(record, environ=None):
    if str(record.get("device", "")).lower() != "0x7550":
        return False
    if record.get("gfx_override") or has_rocm_gfx_override(environ):
        return False
    if str(record.get("arch", "")).partition(":")[0] != "gfx1201":
        return False
    simd_count = record.get("simd_count")
    if simd_count is not None and simd_count != 112:
        return False
    marketing = str(record.get("marketing_name", "")).strip()
    if marketing:
        return marketing.casefold() == "amd radeon rx 9070"
    return simd_count == 112


def _rocm_host_arches(hardware, environ):
    """The architecture ROCm runs every detected card as; None for a card it cannot use."""
    policy = device_policy()
    rows = [row for row in (hardware or []) if row.get("arch")]
    effective = policy.rocm_effective_arches([row["arch"] for row in rows], environ)
    return {id(row): arch for row, arch in zip(rows, effective)
            if arch and str(row["arch"]).partition(":")[0] not in policy.ROCM_INTEGRATED_ARCHES}


def rocm_runtime_for_host(hardware, environ=None):
    """Return the ROCm runtime this PC can use: "rocm7", "legacy" or None.

    "rocm7" is the PyTorch 2.10 runtime. "legacy" is the runtime of 2.3 (PyTorch 2.5.1) for the
    Radeon RX Vega and Radeon VII; there is no Kit Split build for those, so that runs on the CPU.
    """
    environ = os.environ if environ is None else environ
    if (any(is_cuda_qualified_adapter(row) for row in (hardware or []))
            and not any(is_rocm_qualified_adapter(row, environ) for row in hardware)):
        return None  # A PC with an NVIDIA card keeps using that card.
    arches = set(_rocm_host_arches(hardware, environ).values())
    builds = device_policy().ROCM_TORCH_ARCHES
    if builds["2.10.0"] & arches:
        return "rocm7"
    return "legacy" if builds["2.5.1"] & arches else None


def rocm_supported_cards(hardware, environ=None):
    """Return the detected cards that the ROCm runtime of this PC uses."""
    environ = os.environ if environ is None else environ
    runtime = rocm_runtime_for_host(hardware, environ)
    if runtime is None:
        return []
    build = device_policy().ROCM_TORCH_ARCHES["2.10.0" if runtime == "rocm7" else "2.5.1"]
    arches = _rocm_host_arches(hardware, environ)
    return [row for row in hardware if arches.get(id(row)) in build]


def rocm_plus_card(hardware, environ=None):
    """Whether an AMD card in this PC runs the Plus models."""
    if any(is_rocm_qualified_adapter(row, environ) for row in (hardware or [])):
        return True
    return rocm_runtime_for_host(hardware, environ) == "rocm7" and any(
        device_policy().rocm_plus_memory_ok(row.get("vram_bytes")) for row in rocm_supported_cards(hardware, environ))


def cuda_plus_card(hardware):
    """Whether an NVIDIA card in this PC has the memory for the Plus models; unknown is left to the final check."""
    return any(is_cuda_qualified_adapter(row) and row.get("plus_qualified") is not False for row in (hardware or []))


def rocm_verification_override(hardware, environ=None):
    """The HSA_OVERRIDE_GFX_VERSION that processing will use on this PC, else empty."""
    environ = os.environ if environ is None else environ
    if environ.get("HSA_OVERRIDE_GFX_VERSION"):
        return environ["HSA_OVERRIDE_GFX_VERSION"]
    arches = [str(row["arch"]).partition(":")[0] for row in (hardware or []) if row.get("arch")]
    return "10.3.0" if device_policy().rocm_effective_arches(arches, {}) != arches else ""


def is_cuda_qualified_adapter(record):
    """Whether one of the two CUDA PyTorch builds has kernels for this NVIDIA card (GTX 900 and newer)."""
    major, dot, minor = str(record.get("compute_capability") or "").partition(".")
    return (dot == "." and major.isdigit() and minor.isdigit() and int(major) in CUDA_PROFILE["compute_majors"] + CUDA_PROFILE_CU126["compute_majors"]
            and "MIG" not in str(record.get("name", "")).upper())


@functools.lru_cache(maxsize=None)
def device_policy():
    """stemwerk_core.devices, loaded by path: the package initializer also imports separation libraries."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_stemwerk_setup_device_policy", HERE.parent / "vendor/stemwerk-core/src/stemwerk_core/devices.py")
    devices = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(devices)
    return devices


def windows_adapter_record(name):
    """Classify one Windows video controller the way the Windows bootstrap does."""
    name = str(name).split("\x00")[0].strip()
    record = {"name": name, "marketing_name": name, "label": name}
    if re.search(r"\bnvidia\b", name, re.IGNORECASE):
        policy = device_policy()
        return {**record, "vendor": "nvidia", "backend": "cuda",
                "plus_qualified": policy.cuda_plus_memory_ok(policy.dedicated_video_memory(name))}
    match = re.search(r"\b(amd|radeon|intel)\b", name, re.IGNORECASE)
    if not match:
        return None
    return {**record, "vendor": "intel" if match[1].lower() == "intel" else "amd",
            "backend": "directml",
            # The same rule as processing uses, including the video memory limit.
            "plus_qualified": device_policy().directml_capability_problem(name) is None}


def detected_windows():
    if not is_windows():
        return []
    command = "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, text=True, errors="replace", timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        return []
    return [record for record in map(windows_adapter_record, result.stdout.splitlines()) if record]


def detected_cuda():
    if platform.system() != "Linux" or "microsoft" in platform.release().lower():
        return []
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=name,compute_cap,memory.total", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=5, check=True)
        records = []
        for line in result.stdout.splitlines():
            name, sep, rest = line.partition(",")
            capability, _, memory = rest.partition(",")
            if sep:
                record = {"name": name.strip(), "marketing_name": name.strip(), "label": name.strip(),
                          "compute_capability": capability.strip(), "backend": "cuda"}
                record["cuda_qualified"] = is_cuda_qualified_adapter(record)
                if memory.strip().isdigit():
                    record["vram_bytes"] = int(memory) * 1024 ** 2
                    record["plus_qualified"] = device_policy().cuda_plus_memory_ok(record["vram_bytes"])
                records.append(record)
        return records
    except (OSError, subprocess.SubprocessError):
        return []


def cuda_stack_available(*, require_device=True):
    """Qualified torch identity/device only; no component imports or model loads."""
    try:
        import importlib
        import importlib.metadata as md
        import torch
        if platform.system() != "Linux" or "microsoft" in platform.release().lower():
            return False
        profile = installed_cuda_profile()
        for name in ("torch", "torchaudio", "torchvision"):
            if md.version(name) != profile[name]:
                return False
            if importlib.import_module(name).__version__ != profile[name]:
                return False
        if torch.__version__ != profile["torch"] or torch.version.cuda != profile["cuda"] or torch.version.hip:
            return False
        if not require_device:
            return True
        # Load the canonical device policy directly: importing stemwerk_core's
        # package initializer also imports downstream separation dependencies.
        # Device discovery itself uses only stdlib and torch, and retains the
        # worker's UUID, memory, cubin compatibility and namespace checks.
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "_stemwerk_setup_devices",
            HERE.parent / "vendor/stemwerk-core/src/stemwerk_core/devices.py")
        devices = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(devices)
        return any(is_cuda_qualified_adapter(adapter)
                   for adapter in devices.discover_cuda_devices())
    except (Exception, SystemExit):
        return False


def rocm7_stack_available():
    """Whether the PyTorch 2.10 ROCm runtime is installed and sees an AMD card it can use."""
    try:
        import torch
        if not str(torch.__version__).startswith("2.10.") or not torch.version.hip:
            return False
        devices = device_policy()
        _, adapters, arches = devices.discover_hip_devices()
        return bool(devices.rocm_usable_adapters(torch.__version__, adapters, arches))
    except (Exception, SystemExit):
        return False


def _load_packaging_helpers():
    for prefix in ("packaging", "pip._vendor.packaging"):
        try:
            req = __import__(f"{prefix}.requirements", fromlist=["Requirement", "InvalidRequirement"])
            ver = __import__(f"{prefix}.version", fromlist=["Version", "InvalidVersion"])
            utils = __import__(f"{prefix}.utils", fromlist=["canonicalize_name"])
            markers = __import__(f"{prefix}.markers", fromlist=["default_environment"])
            return req.Requirement, req.InvalidRequirement, ver.Version, ver.InvalidVersion, utils.canonicalize_name, markers.default_environment
        except Exception:
            continue
    return None


def evaluate_distribution_consistency(
    *,
    required_roots=(),
    allowed_missing=None,
    accepted_conflicts=(),
    component_groups=None,
    distributions=None,
    environ=None,
):
    """Verify installed distribution metadata, markers, and transitive constraints."""
    helpers = _load_packaging_helpers()
    if helpers is None:
        return {
            "ok": False,
            "errors": ["dependency_metadata_parser_unavailable"],
            "checked_distributions": 0,
            "installed_versions": {},
            "missing_packages": [],
            "conflicting_packages": [],
        }
    Requirement, InvalidRequirement, Version, InvalidVersion, canonicalize_name, default_environment = helpers
    import importlib.metadata as md

    allowed_map = {
        canonicalize_name(parent): {canonicalize_name(dep) for dep in deps}
        for parent, deps in (allowed_missing or {}).items()
    }
    component_errors = {name: set() for name in (component_groups or {})}
    dependency_groups = {}
    for group, distributions_for_group in (component_groups or {}).items():
        for dependency in distributions_for_group:
            dependency_groups.setdefault(canonicalize_name(dependency), set()).add(group)
    raw_dists = md.distributions() if distributions is None else distributions
    seen_paths = set()
    installed = {}
    errors = []
    missing_packages = set()
    conflicting_packages = set()

    for dist in raw_dists:
        raw_path = getattr(dist, "_path", None)
        if raw_path is not None and Path(raw_path).parts[-3:-1] == ("setuptools", "_vendor"):
            # Importing setuptools puts its private copies on sys.path; they are not installed packages.
            # The triton of the older ROCm PyTorch imports it.
            continue
        if raw_path is not None:
            try:
                resolved = str(Path(raw_path).resolve())
            except OSError:
                resolved = str(raw_path)
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
        try:
            metadata = dist.metadata
            raw_name = metadata["Name"] if metadata else None
            raw_version = dist.version
            requires = list(dist.requires or ())
        except Exception as exc:
            errors.append(f"invalid_metadata:{raw_path or 'unknown'}:{exc}")
            continue
        if not raw_name or not raw_version:
            errors.append(f"invalid_metadata:{raw_name or raw_path or 'unknown'}:missing_name_or_version")
            continue
        canonical = canonicalize_name(str(raw_name))
        try:
            parsed_version = Version(str(raw_version))
        except InvalidVersion:
            errors.append(f"invalid_metadata:{canonical}:{raw_version}")
            continue
        if canonical in installed:
            errors.append(f"duplicate_distribution:{canonical}")
            continue
        installed[canonical] = (parsed_version, requires)

    for root in required_roots:
        canonical_root = canonicalize_name(root)
        if canonical_root not in installed:
            errors.append(f"missing_required_distribution:{canonical_root}")
            missing_packages.add(canonical_root)

    base_env = default_environment()
    if environ:
        base_env.update(environ)
    queue = [(pkg, "") for pkg in sorted(installed)]
    visited = set()
    while queue:
        pkg, extra = queue.pop(0)
        if (pkg, extra) in visited:
            continue
        visited.add((pkg, extra))
        marker_env = {**base_env, "extra": canonicalize_name(extra) if extra else ""}
        _, requires = installed[pkg]
        for raw_req in requires:
            try:
                req = Requirement(raw_req)
            except InvalidRequirement:
                errors.append(f"invalid_requirement:{pkg}:{raw_req}")
                continue
            if req.marker is not None:
                try:
                    if not req.marker.evaluate(marker_env):
                        continue
                except Exception:
                    errors.append(f"invalid_marker:{pkg}:{raw_req}")
                    continue
            dep = canonicalize_name(req.name)
            if dep not in installed:
                if dep in allowed_map.get(pkg, ()):
                    continue
                missing_packages.add(dep)
                groups = dependency_groups.get(dep, ())
                if groups:
                    for group in groups:
                        component_errors[group].add(f"component_dependency_missing:{group}:{dep}")
                else:
                    errors.append(f"missing_dependency:{pkg}:{req}")
                continue
            dep_version, _ = installed[dep]
            if (not req.specifier.contains(dep_version, prereleases=True)
                    and (pkg, dep, str(dep_version)) not in accepted_conflicts):
                errors.append(f"conflicting_dependency:{pkg}:{dep}=={dep_version}:{req}")
                conflicting_packages.add(dep)
                continue
            for req_extra in sorted(req.extras):
                canonical_extra = canonicalize_name(req_extra)
                if (dep, canonical_extra) not in visited:
                    queue.append((dep, canonical_extra))

    return {
        "ok": not errors,
        "errors": sorted(set(errors)),
        "checked_distributions": len(installed),
        "installed_versions": {k: str(v[0]) for k, v in installed.items()},
        "missing_packages": sorted(missing_packages),
        "conflicting_packages": sorted(conflicting_packages),
        "component_errors": {name: sorted(values) for name, values in component_errors.items()},
    }


def _expected_main_pins(profile=None, scope="main"):
    if scope == "audio_separator":
        return {"audio-separator": "0.23.0"}
    if profile == "cuda":
        return {name: CUDA_PROFILE[name] for name in CUDA_PROFILE_NON_TORCH_PINS}
    if str(profile).startswith("windows-"):
        return {"audio-separator": WINDOWS_AUDIO_SEPARATOR_VERSION}
    return {"audio-separator": "0.23.0", "numpy": "1.26.4"}


def evaluate_main_runtime_dependencies(
    *,
    profile=None,
    scope="main",
    check_imports=True,
    check_metadata=True,
    distributions=None,
    environ=None,
):
    """Evaluate backend-wide L1 integrity and closed component-group L2 readiness."""
    import importlib
    import importlib.metadata as md

    required_imports = (
        ("audio_separator", *(name for name in AUDIO_SEPARATOR_RUNTIME_IMPORTS if name not in MAIN_GROUP_IMPORTS))
        if scope == "audio_separator" else MAIN_CORE_IMPORTS
    )
    required_roots = ("audio-separator",) if scope == "audio_separator" else MAIN_REQUIRED_DISTRIBUTIONS
    if str(profile).startswith("windows-"):
        # ONNX Runtime ships under a different distribution name per Windows backend.
        # The NVIDIA runtime uses the plain one: PyTorch does the work on the card, as on Linux.
        onnxruntime = {"windows-directml": "onnxruntime-directml"}.get(profile, "onnxruntime")
        required_roots = tuple(onnxruntime if name == "onnxruntime" else name for name in required_roots)
    expected_pins = {
        name: version for name, version in _expected_main_pins(profile=profile, scope=scope).items()
        if name not in MAIN_GROUP_DISTRIBUTIONS
    }
    errors = []
    missing_imports = []
    version_mismatches = []
    component_dependencies = {
        name: {"errors": [], "missing_imports": [], "version_mismatches": []}
        for name in MAIN_COMPONENT_GROUPS
    }

    for dist_name, expected in expected_pins.items():
        try:
            actual = md.version(dist_name)
        except Exception:
            errors.append(f"missing_pinned_distribution:{dist_name}")
            version_mismatches.append(dist_name)
        else:
            if actual != expected:
                errors.append(f"pin_mismatch:{dist_name}:{actual}!={expected}")
                version_mismatches.append(dist_name)

    if check_imports:
        for mod_name in required_imports:
            try:
                importlib.import_module(mod_name)
            except Exception as exc:
                errors.append(f"import_failed:{mod_name}:{exc}")
                missing_imports.append(mod_name)
        for group, contract in MAIN_COMPONENT_GROUPS.items():
            group_report = component_dependencies[group]
            for mod_name in contract["imports"]:
                if scope == "audio_separator" and mod_name not in AUDIO_SEPARATOR_RUNTIME_IMPORTS:
                    # The Demucs module imports onnxruntime, which the installer only adds
                    # after this check. The "main" scope covers both.
                    continue
                try:
                    importlib.import_module(mod_name)
                except Exception as exc:
                    group_report["errors"].append(f"component_import_failed:{group}:{mod_name}:{exc}")
                    group_report["missing_imports"].append(mod_name)
                    missing_imports.append(mod_name)
            for dist_name, expected in contract["pins"].items():
                try:
                    actual = md.version(dist_name)
                except Exception:
                    group_report["errors"].append(f"component_dependency_missing:{group}:{dist_name}")
                else:
                    if actual != expected:
                        group_report["errors"].append(f"component_pin_mismatch:{group}:{dist_name}:{actual}!={expected}")
                        group_report["version_mismatches"].append(dist_name)
                        version_mismatches.append(dist_name)

    metadata_report = (
        evaluate_distribution_consistency(
            required_roots=required_roots,
            accepted_conflicts=WINDOWS_CUDA_ACCEPTED_CONFLICTS if profile == "windows-cuda" else (),
            component_groups={
                name: contract["distributions"] for name, contract in MAIN_COMPONENT_GROUPS.items()
            },
            distributions=distributions,
            environ=environ,
        )
        if check_metadata
        else {
            "ok": True,
            "errors": [],
            "checked_distributions": 0,
            "installed_versions": {},
            "missing_packages": [],
            "conflicting_packages": [],
            "component_errors": {},
        }
    )
    errors.extend(metadata_report["errors"])
    for group, group_errors in metadata_report.get("component_errors", {}).items():
        component_dependencies[group]["errors"].extend(group_errors)
    for group_report in component_dependencies.values():
        group_report["errors"] = sorted(set(group_report["errors"]))
        group_report["missing_imports"] = sorted(set(group_report["missing_imports"]))
        group_report["version_mismatches"] = sorted(set(group_report["version_mismatches"]))
        group_report["ok"] = not group_report["errors"]
        version_mismatches.extend(group_report["version_mismatches"])
    all_groups_ok = all(group["ok"] for group in component_dependencies.values())
    return {
        "ok": not errors and (scope != "audio_separator" or all_groups_ok),
        "errors": sorted(set(errors)),
        "missing_imports": sorted(set(missing_imports)),
        "version_mismatches": sorted(set(version_mismatches)),
        "metadata_errors": metadata_report["errors"],
        "installed_versions": metadata_report["installed_versions"],
        "missing_packages": metadata_report["missing_packages"],
        "conflicting_packages": metadata_report["conflicting_packages"],
        "component_dependencies": component_dependencies,
    }


MAIN_REPAIR_PINS = {
    "audio-separator": "0.23.0",
    "stemwerk-core": "0.1.1",
    "numpy": "1.26.4",
    "onnxruntime": "1.29.0",
    "onnx": "1.22.0",
    "onnx2torch": "1.5.15",
    "numba": "0.59.1",
    "llvmlite": "0.42.0",
    "librosa": "0.11.0",
    "scipy": "1.17.1",
    "soundfile": "0.14.0",
    "ml-collections": "1.1.0",
    "beartype": "0.18.5",
    "diffq": "0.2.4",
    "einops": "0.8.2",
    "julius": "0.2.8",
    "pydub": "0.25.1",
    "PyYAML": "6.0.3",
    "requests": "2.34.2",
    "resampy": "0.4.3",
    "rotary-embedding-torch": "0.6.5",
    "samplerate": "0.1.0",
    "six": "1.17.0",
    "tqdm": "4.67.3",
}


def _exact_repair_pins(pins, canon):
    entries = pins.items() if hasattr(pins, "items") else pins
    exact = {}
    for entry in entries:
        if isinstance(entry, str):
            name, separator, version = entry.partition("==")
            if not separator:
                raise ValueError(f"repair_pin_invalid:{entry}")
        else:
            name, version = entry
        name = canon(str(name))
        version = str(version).strip()
        if not name or not version or any(char.isspace() for char in version):
            raise ValueError(f"repair_pin_invalid:{name}")
        previous = exact.get(name)
        if previous is not None and previous != version:
            raise ValueError(f"repair_pin_conflict:{name}")
        exact[name] = version
    return exact


def repair_targets_for_main_dependencies(report, *, profile=None, pins=None):
    """Identify non-torch packages requiring exactly pinned targeted repair."""
    helpers = _load_packaging_helpers()
    canon = helpers[4] if helpers else (lambda s: str(s).lower().replace("_", "-"))
    if pins is None:
        selected_profile = profile
        if selected_profile is None:
            selected_profile = "cuda" if report.get("installed_versions", {}).get("torch") in {CUDA_PROFILE["torch"], CUDA_PROFILE_CU126["torch"]} else "cpu"
        trusted = dict(MAIN_REPAIR_PINS)
        if selected_profile == "cuda":
            trusted.update({name: CUDA_PROFILE[name] for name in CUDA_PROFILE_NON_TORCH_PINS})
    else:
        trusted = pins
    exact = _exact_repair_pins(trusted, canon)
    installed = report.get("installed_versions", {})
    force_reinstall_no_deps = set()
    install_packages = set()

    for mod_name in report.get("missing_imports", ()):
        top = mod_name.split(".", 1)[0]
        dist_name = canon(IMPORT_TO_DISTRIBUTION.get(top, top))
        if dist_name in TORCH_STACK_DISTRIBUTIONS:
            continue
        if dist_name in installed:
            force_reinstall_no_deps.add(dist_name)
        else:
            install_packages.add(dist_name)

    version_mismatches = report.get("version_mismatches", ())
    if report.get("legacy_julius_candidate"):
        version_mismatches = [pkg for pkg in version_mismatches if canon(pkg) != "julius"]
    for pkg in (*report.get("missing_packages", ()),
                *report.get("conflicting_packages", ()),
                *version_mismatches):
        dist_name = canon(pkg)
        if dist_name not in TORCH_STACK_DISTRIBUTIONS:
            install_packages.add(dist_name)

    def exact_target(name):
        if name == "diffq":
            return name
        try:
            return f"{name}=={exact[name]}"
        except KeyError:
            raise ValueError(f"repair_pin_missing:{name}") from None

    return {
        "force_reinstall_no_deps": sorted(exact_target(name) for name in force_reinstall_no_deps),
        "install_packages": sorted(exact_target(name) for name in install_packages),
    }


def evaluate_drumsep_runtime_dependencies(
    *,
    source="cpu",
    backend=None,
    rocm_profile=None,
    check_imports=True,
    check_metadata=True,
    check_torch=True,
    distributions=None,
    environ=None,
):
    """Verify DrumSep backend versions, imports, and transitive closure."""
    import importlib
    import importlib.metadata as md

    target_backend = backend or source
    errors = []
    missing_imports = []
    version_mismatches = []
    actual_pins = {}

    for dist_name, expected in DRUMSEP_MDXC_PINS.items():
        try:
            actual = md.version(dist_name)
        except Exception:
            errors.append(f"missing_pinned_distribution:{dist_name}")
            version_mismatches.append(dist_name)
        else:
            actual_pins[dist_name] = actual
            if actual != expected:
                errors.append(f"pin_mismatch:{dist_name}:{actual}!={expected}")
                version_mismatches.append(dist_name)

    if check_torch:
        if source == "cpu":
            for dist_name, expected in DRUMSEP_CPU_TORCH_PINS.items():
                try:
                    actual = md.version(dist_name)
                except Exception:
                    errors.append(f"missing_pinned_distribution:{dist_name}")
                else:
                    if actual != expected:
                        errors.append(f"pin_mismatch:{dist_name}:{actual}!={expected}")
            try:
                import torch
                import torchvision

                t_ver = str(getattr(torch, "__version__", ""))
                tv_ver = str(getattr(torchvision, "__version__", ""))
                hip = getattr(getattr(torch, "version", None), "hip", None)
                cuda = getattr(getattr(torch, "version", None), "cuda", None)
                if t_ver != DRUMSEP_CPU_TORCH_PINS["torch"] or hip or cuda:
                    errors.append(f"torch_backend_mismatch:expected_cpu:{t_ver}")
                if tv_ver != DRUMSEP_CPU_TORCH_PINS["torchvision"]:
                    errors.append(f"torchvision_backend_mismatch:expected_cpu:{tv_ver}")
            except Exception as exc:
                errors.append(f"torch_import_failed:{exc}")
        elif source == "cuda":
            if not cuda_stack_available(require_device=False):
                errors.append("torch_backend_mismatch:expected_cuda")
            lock = wheel_cache.load_runtime_lock(installed_cuda_profile()["index_url"].rpartition("/")[2], "cp312", "linux_x86_64")
            for line in wheel_cache.runtime_lock_constraints(lock).splitlines():
                name, _, expected = line.partition("==")
                try:
                    actual = md.version(name)
                except md.PackageNotFoundError:
                    actual = "missing"
                if actual != expected:
                    errors.append(f"pin_mismatch:{name}:{actual}!={expected}")
        elif source == "rocm":
            try:
                import torch
                import torchvision
                import torchaudio

                t_ver = str(getattr(torch, "__version__", ""))
                tv_ver = str(getattr(torchvision, "__version__", ""))
                ta_ver = str(getattr(torchaudio, "__version__", ""))
                hip = getattr(getattr(torch, "version", None), "hip", None)
                cuda = getattr(getattr(torch, "version", None), "cuda", None)
                allow_any_hip = False
                if rocm_profile is not None:
                    profile_spec = DRUMSEP_ROCM_PROFILES.get(rocm_profile)
                    valid_stack = bool(profile_spec) and _rocm_profile_matches(
                        profile_spec, t_ver, tv_ver, ta_ver, hip, cuda, allow_any_hip=allow_any_hip
                    )
                else:
                    valid_stack = any(
                        _rocm_profile_matches(
                            profile_spec, t_ver, tv_ver, ta_ver, hip, cuda, allow_any_hip=allow_any_hip
                        )
                        for profile_spec in DRUMSEP_ROCM_PROFILES.values()
                    )
                if not valid_stack:
                    errors.append(f"torch_backend_mismatch:expected_rocm:{t_ver}")
                for dist_name, loaded_ver in (("torch", t_ver), ("torchvision", tv_ver), ("torchaudio", ta_ver)):
                    try:
                        if md.version(dist_name) != loaded_ver:
                            errors.append(f"pin_mismatch:{dist_name}:{md.version(dist_name)}!={loaded_ver}")
                    except Exception:
                        errors.append(f"missing_pinned_distribution:{dist_name}")
            except Exception as exc:
                errors.append(f"torch_import_failed:{exc}")

    if check_imports:
        imports = (*DRUMSEP_RUNTIME_IMPORTS, "torchaudio") if source != "cpu" else DRUMSEP_RUNTIME_IMPORTS
        for mod_name in imports:
            try:
                importlib.import_module(mod_name)
            except Exception as exc:
                errors.append(f"import_failed:{mod_name}:{exc}")
                missing_imports.append(mod_name)

    required_roots = tuple(DRUMSEP_MDXC_PINS) + (("torch", "torchvision", "torchaudio") if source != "cpu" else ("torch", "torchvision"))
    metadata_report = (
        evaluate_distribution_consistency(
            required_roots=required_roots,
            allowed_missing=DRUMSEP_ALLOWED_MISSING,
            distributions=distributions,
            environ=environ,
        )
        if check_metadata
        else {
            "ok": True,
            "errors": [],
            "checked_distributions": 0,
            "installed_versions": {},
            "missing_packages": [],
            "conflicting_packages": [],
        }
    )
    errors.extend(metadata_report["errors"])
    python_optimize = int(sys.flags.optimize)
    julius_mismatch = "pin_mismatch:julius:0.2.7!=0.2.8"
    other_errors = [error for error in errors if error != julius_mismatch]
    legacy_julius_candidate = (
        actual_pins.get("julius") == "0.2.7"
        and version_mismatches == ["julius"]
        and not other_errors
        and python_optimize == 0
    )
    if legacy_julius_candidate:
        errors = other_errors
    return {
        "ok": not errors,
        "errors": sorted(set(errors)),
        "missing_imports": sorted(set(missing_imports)),
        "version_mismatches": sorted(set(version_mismatches)),
        "metadata_errors": metadata_report["errors"],
        "installed_versions": metadata_report["installed_versions"],
        "missing_packages": metadata_report["missing_packages"],
        "conflicting_packages": metadata_report["conflicting_packages"],
        "legacy_julius_candidate": legacy_julius_candidate,
        "dependency_contract": "drumsep-mdxc-legacy-julius-0.2.7" if legacy_julius_candidate else "drumsep-mdxc",
        "python_optimize": python_optimize,
    }


def repair_targets_for_drumsep_dependencies(report, *, source="cpu", rocm_profile=None, pins=None):
    """Identify non-torch DrumSep packages needing exactly pinned repair."""
    trusted = pins if pins is not None else {
        **drumsep_torch_pins(source, rocm_profile),
        **DRUMSEP_MDXC_PINS,
    }
    return repair_targets_for_main_dependencies(report, pins=trusted)


def cuda_runtime_available(*, require_device=True):
    """CUDA backend-wide integrity, separate from optional component groups.

    Combines torch stack/device qualification with the shared L1 dependency
    contract. This is never model readiness or inference evidence.
    """
    if not cuda_stack_available(require_device=require_device):
        return False
    try:
        return evaluate_main_runtime_dependencies(profile="cuda", scope="main")["ok"]
    except (Exception, SystemExit):
        return False


def is_apple_mps_qualified_adapter(row):
    return isinstance(row, dict) and row.get("vendor") == "apple" and bool(row.get("mps_available"))


def windows_backend(hardware):
    """The GPU backend the Windows bootstrap provisions; NVIDIA takes precedence."""
    backends = {row.get("backend") for row in (hardware or [])}
    return next((name for name in ("cuda", "directml") if name in backends), "cpu")


def supported_backends_for_host(system, hardware, environ=None, machine=None):
    if is_apple_silicon(system, machine):
        if any(is_apple_mps_qualified_adapter(row) for row in (hardware or [])):
            return ["auto", "cpu", "mps"]
        return ["auto", "cpu"]
    if system == "Windows":
        gpu = windows_backend(hardware)
        return ["auto", "cpu"] + ([gpu] if gpu != "cpu" else [])
    if system != "Linux":
        return ["cpu"]
    if rocm_runtime_for_host(hardware, environ):
        return ["auto", "cpu", "rocm"]
    if any(is_cuda_qualified_adapter(row) for row in (hardware or [])):
        return ["auto", "cpu", "cuda"]
    return ["auto", "cpu"]


def recommended_backend_for_host(system, hardware, environ=None, machine=None):
    if is_apple_silicon(system, machine) and any(is_apple_mps_qualified_adapter(row) for row in (hardware or [])):
        return "mps"
    if system == "Windows":
        return windows_backend(hardware)
    if system == "Linux" and rocm_runtime_for_host(hardware, environ):
        return "rocm"
    if system == "Linux" and any(is_cuda_qualified_adapter(row) for row in (hardware or [])):
        return "cuda"
    return "cpu"


def resolve_backend(requested, system, hardware, environ=None, machine=None):
    if requested == "auto":
        return recommended_backend_for_host(system, hardware, environ, machine=machine)
    if requested == "mps":
        if is_apple_silicon(system, machine) and any(is_apple_mps_qualified_adapter(row) for row in (hardware or [])):
            return "mps"
        raise ValueError("backend_unverified")
    if requested == "directml":
        if system == "Windows" and windows_backend(hardware) == "directml":
            return "directml"
        raise ValueError("backend_unverified")
    if requested in {"cpu", "rocm", "cuda"}:
        return requested
    raise ValueError("unsupported_backend")


DRUM_RUNTIME_REQUESTS = ("saved", "cpu", "cuda")


def drum_runtime_preference(state, requested="saved", system="Linux", hardware=None):
    """The DrumSep runtime the user chose for an NVIDIA CUDA main runtime.

    CUDA DrumSep is an optional heavy runtime. Only an explicit request, or the
    choice recorded by an earlier successful Apply of such a request, selects it.
    On Windows Setup always gives Kit Split the card.
    "cpu-only" is not a choice: no Kit Split build runs on this AMD card.
    """
    if system == "Linux" and rocm_runtime_for_host(hardware) == "legacy":
        return "cpu-only"
    if requested in ("cpu", "cuda"):
        return requested
    if is_windows(system):
        return "cuda"
    return "cuda" if state.get("drum_runtime") == "cuda" else "cpu"


def drum_target(backend, preference):
    """The DrumSep runtime source a plan provisions and verifies for a main backend."""
    if backend == "cuda":
        return "cuda" if preference == "cuda" else "cpu"
    if backend == "rocm" and preference == "cpu-only":
        return "cpu"
    return backend


def record_drum_runtime_choice(state, requested):
    if requested == "cuda":
        return {**state, "drum_runtime": "cuda"}
    if requested == "cpu":
        # Opting out keeps the installed files but no longer offers CUDA DrumSep.
        state = {key: value for key, value in state.items() if key != "drum_runtime"}
        state["drum_verification"] = {key: value for key, value in state.get("drum_verification", {}).items()
                                      if key != "cuda"}
    return state


def check_drum_runtime_request(requested, effective_backend):
    if requested not in DRUM_RUNTIME_REQUESTS:
        raise ValueError("unsupported_drum_runtime")
    if requested == "cuda" and effective_backend != "cuda":
        raise ValueError("drum_runtime_requires_cuda")


def drum_python(base, source):
    return venv_python(base / DRUM_VENVS[source])


def drum_marker_path(base, source):
    suffix = "" if source == "cpu" else f"_{source}"
    return base / "state" / f"drumsep_runtime{suffix}.env"


def drum_marker(base, source):
    try:
        return dict(line.split("=", 1) for line in drum_marker_path(base, source).read_text(
            encoding="utf-8").splitlines() if "=" in line)
    except (OSError, UnicodeError):
        return {}


def drum_identity(base, cache, source, *, stage_g=False, stable=False, legacy_setup=None):
    """Identify the interpreter, installed stack, checked assets and resolver."""
    python = drum_python(base, source)
    venv = python.parent.parent
    files = [python, venv, venv / "pyvenv.cfg"]
    for site in sorted({*venv.glob("Lib/site-packages"), *venv.glob("lib/python*/site-packages")}):
        for pattern in ("*.dist-info/METADATA", "*.dist-info/RECORD"):
            files.extend(sorted(site.glob(pattern)))
        files.extend(site / module for module in (
            "torch/__init__.py", "audio_separator/separator/separator.py",
            "audio_separator/separator/architectures/mdxc_separator.py",
            "audio_separator/separator/uvr_lib_v5/tfc_tdf_v3.py",
        ))
    pins = [(asset["file"], asset["sha256"], asset["size"]) for asset in MODELS["drumsep"]["assets"]]
    files.extend(cache / name for name, _, _ in pins)
    stamps = []
    for path in files:
        try:
            if stable:
                stamps.append(drum_v2.stamp(path))
                continue
            stat = path.stat()
        except FileNotFoundError:
            stamps.append((str(path), None))
        else:
            stamps.append((str(path.resolve()), stat.st_dev, stat.st_ino, stat.st_size,
                           stat.st_mtime_ns, stat.st_ctime_ns))
    if stable:
        stamps.append(("identity_schema", 2, source))
        for name in ("stemwerk_drum_identity.py", "stemwerk_component_setup.py"):
            stamps.append((name, hashlib.sha256((HERE / name).read_bytes()).hexdigest()))
    return _drum_identity_digest(pins, stamps, stage_g=stage_g, source=source, legacy_setup=legacy_setup)


def _drum_identity_digest(pins, stamps, *, stage_g=False, source="cpu", legacy_setup=None):
    digest = hashlib.sha256(json.dumps([pins, stamps]).encode("utf-8"))
    source_files = (HERE / "stemwerk_drumsep_process.py", HERE.parent / bootstrap_script_name(),
                    HERE.parent / "vendor/stemwerk-core/src/stemwerk_core/devices.py")
    if source == "cuda":
        source_files += (HERE / "stemwerk_component_setup.py", HERE / "stemwerk_wheel_cache.py",
                         HERE / "stemwerk_components.json")
    for source_file in source_files:
        contents = source_file.read_bytes()
        if legacy_setup is not None and source_file.name == "stemwerk_component_setup.py":
            contents = legacy_setup
        # NV provisioning edits do not change either DrumSep verifier. Only
        # the exact reviewed source may be normalized for existing receipts.
        # Windows has no receipts from before these edits, and its checkouts may
        # carry CRLF line endings that never match the LF-reviewed hashes.
        previous = REGISTRY.get("nvidia_provisioning_identity", {}).get(source_file.name)
        if previous and source != "cuda" and not is_windows():
            if hashlib.sha256(contents).hexdigest() != previous["current_sha256"]:
                return None
            lines = contents.decode("utf-8").splitlines(keepends=True)
            for start, end, replacement in reversed(previous["reverse_line_edits"]):
                lines[start:end] = [replacement]
            contents = "".join(lines).encode("utf-8")
            if hashlib.sha256(contents).hexdigest() != previous["baseline_sha256"]:
                return None
        if stage_g and source != "cuda" and source_file.name in REGISTRY["drumsep_stage_g_identity"]:
            revision = REGISTRY["drumsep_stage_g_identity"][source_file.name]
            if hashlib.sha256(contents).hexdigest() != revision["current_sha256"]:
                return None
            lines = contents.decode("utf-8").splitlines(keepends=True)
            for start, end, replacement in reversed(revision["reverse_line_edits"]):
                lines[start:end] = [replacement]
            contents = "".join(lines).encode("utf-8")
            if hashlib.sha256(contents).hexdigest() != revision["legacy_sha256"]:
                return None
        digest.update(contents)
    return digest.hexdigest()


def verified_drum_source(base, cache, state, backend, *, legacy_setup=None):
    """Check the backend receipt and return only its verified interpreter source."""
    failure = state.get("component_verification", {}).get("drum_separation", {})
    failed_backend = failure.get("backend")
    if failure.get("status") == "failed" and (failed_backend == backend or failed_backend not in DRUM_VENVS):
        return None, failure.get("reason") or "verify_failed"
    receipt = state.get("drum_verification", {}).get(backend, {})
    source = receipt.get("source")
    allowed = ("cpu", "rocm", "cuda", "directml") if backend == "cpu" else (backend,)
    if not any(drum_python(base, candidate).is_file() for candidate in allowed):
        return None, "drum_runtime_missing"
    if not receipt:
        marker = drum_marker(base, backend)
        reason = marker.get("STATUS_REASON") if marker.get("STATUS") != "ok" else None
        return None, reason or "receipt_missing"
    if source not in allowed or not drum_python(base, source).is_file() or cache is None:
        return None, "runtime_changed"
    if receipt.get("status") != "ok":
        return None, receipt.get("reason") or "verify_failed"
    identity = receipt.get("identity")
    # An unavailable identity (undeclared verifier source) never verifies,
    # including against another unavailable identity.
    if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{64}", identity):
        return None, "runtime_changed"
    if "identity_version" in receipt:
        mode = receipt.get("verification_mode")
        if (type(receipt["identity_version"]) is not int or receipt["identity_version"] != 2
                or receipt.get("verified_backend") != backend or mode not in ("primary", "auxiliary_cpu")
                or (mode == "auxiliary_cpu" and (backend != "cpu" or source == "cpu"))):
            return None, "runtime_changed"
        try:
            current = drum_identity(base, cache, source, stable=True)
            if identity != drum_v2.bind_receipt(current, source, backend, mode):
                return None, "runtime_changed"
        except (ValueError, OSError):
            return None, "runtime_identity_unavailable"
    else:
        kwargs = {"legacy_setup": legacy_setup} if legacy_setup is not None else {}
        if identity != drum_identity(base, cache, source, **kwargs):
            if identity != drum_identity(base, cache, source, stage_g=True, **kwargs):
                return None, "runtime_changed"
    if source == backend:
        marker = drum_marker(base, source)
        prefix = {"rocm": "DRUMSEP_ROCM_", "directml": "DRUMSEP_DIRECTML_"}.get(source, "DRUMSEP_")
        if source == "cuda" and "DRUMSEP_CUDA_MODEL_STATUS" in marker:  # as the Windows bootstrap writes it
            prefix = "DRUMSEP_CUDA_"
        if marker.get("STATUS") != "ok" or marker.get(prefix + "MODEL_STATUS") != "ok":
            return None, marker.get("STATUS_REASON") or "verify_failed"
        marker_python = marker.get(prefix + "PYTHON")
        if marker_python and Path(marker_python) != drum_python(base, source):
            return None, "runtime_changed"
    return source, None


def drum_readiness(base, cache, probes, state, backend):
    source, reason = verified_drum_source(base, cache, state, backend)
    if source is None:
        receipt_source = state.get("drum_verification", {}).get(backend, {}).get("source", backend)
        dependency_map = probes.get("drum_dependency_consistency", {})
        if receipt_source not in dependency_map and backend == "cpu" and "rocm" in dependency_map:
            receipt_source = "rocm"
        dependency = dependency_map.get(receipt_source, {})
        if dependency.get("legacy_julius_candidate"):
            return False, "drumsep_dependency_legacy_unverified"
        return False, reason
    return bool(probes.get("drum_sources", {}).get(source, {}).get(backend)), None


def component_dependency_reason(runtime, probes):
    """Name the component's own dependency problem, e.g. component_dependency_missing:roformer:<dist>."""
    groups = probes.get("component_dependency_consistency", {})
    for name, group in (("main", "demucs"), ("viperx", "roformer"), ("foxjoy", "foxjoy")):
        errors = groups.get(group, {}).get("errors") if name in runtime else None
        if errors:
            # An absent distribution explains the import failures that follow from it.
            missing = [error for error in errors if error.startswith("component_dependency_missing:")]
            return _sanitize_failure_detail((missing or errors)[0])
    return ""


def readiness(plan, probes, base=None, hardware=None, *, cache=None, state=None, drum_runtime="cpu"):
    main_present = base is not None and venv_python(base / ".venv").is_file()
    drum_present = {source: base is not None and drum_python(base, source).is_file()
                    for source in DRUM_VENVS}
    rocm_hw = rocm_runtime_for_host(hardware) is not None
    plus_rocm_hw = rocm_plus_card(hardware)
    cuda_hw = any(is_cuda_qualified_adapter(row) for row in (hardware or []))
    apple_mps_probe = probes.get("platform") == "darwin-arm64"
    mps_hw = any(is_apple_mps_qualified_adapter(row) for row in (hardware or [])) or (
        apple_mps_probe and bool(probes.get("mps_available"))
    )
    windows_probe = probes.get("platform") == "windows"
    backends = (("cpu", "mps") if apple_mps_probe
                else ("cpu", "directml", "cuda", "rocm") if windows_probe else ("cpu", "rocm", "cuda"))
    directml_hw = plus_directml_hw = plus_cuda_hw = False
    if windows_probe:
        cuda_hw = any(row.get("backend") == "cuda" for row in (hardware or []))
        directml_hw = any(row.get("backend") == "directml" for row in (hardware or []))
        plus = {row.get("backend") for row in (hardware or []) if row.get("plus_qualified")}
        plus_directml_hw, plus_cuda_hw = "directml" in plus, "cuda" in plus
    result = {}
    for cid in plan["components"]:
        owned_assets = [asset for asset in plan["assets"].values() if cid in asset["owners"]]
        missing = [name for name, asset in plan["assets"].items()
                   if cid in asset["owners"] and asset["state"] != "ok"]
        runtime = [name for name, owners in plan["runtimes"].items() if cid in owners]
        invalid = [name for name in missing if plan["assets"][name].get("state") == "invalid"]
        row = {
            "missing": missing,
            # Subset of ``missing`` whose file exists but fails its pinned checks
            # (corrupt/tampered), so the GUI can tell "absent" from "invalid".
            "invalid": invalid,
            "runtime": runtime,
            "models_total": len(owned_assets),
            "models_verified": len(owned_assets) - len(missing),
            "models_ready": not missing,
        }
        if base is not None:
            row["runtime_installed"] = main_present and (
                apple_mps_probe or "drum" not in runtime or any(drum_present.values())
            )
        row["backend_map"] = (
            {"mps": "mps" if mps_hw else "unsupported"}
            if apple_mps_probe
            else {"cuda": drum_target("cuda", drum_runtime) if cid == "drum_separation" else "cuda"}
        )
        if rocm_hw and not windows_probe and not apple_mps_probe:
            # A card without the memory for the Plus models leaves them to the CPU.
            if cid in DIRECTML_PLUS_COMPONENTS and not plus_rocm_hw:
                row["backend_map"]["rocm"] = "cpu"
            elif cid == "drum_separation" and drum_target("rocm", drum_runtime) != "rocm":
                row["backend_map"]["rocm"] = "cpu"
        if (cuda_hw and not windows_probe and not apple_mps_probe and cid in DIRECTML_PLUS_COMPONENTS
                and not cuda_plus_card(hardware)):
            row["backend_map"]["cuda"] = "cpu"
        if windows_probe and cid in DIRECTML_PLUS_COMPONENTS:
            # No GPU on this PC can run the Plus models: set them up and verify them on the CPU.
            if directml_hw and not plus_directml_hw:
                row["backend_map"]["directml"] = "cpu"
            if cuda_hw and not plus_cuda_hw:
                row["backend_map"]["cuda"] = "cpu"
        for backend in backends:
            if (backend == "rocm" and (windows_probe or row["backend_map"].get("rocm") == "cpu")
                    or backend == "cuda" and not windows_probe and cid in DIRECTML_PLUS_COMPONENTS
                    and row["backend_map"].get("cuda") == "cpu"):
                row[backend] = "unsupported"
                continue
            if backend == "cuda" and not cuda_hw:
                row[backend] = "unsupported"
                continue
            if backend == "mps" and not mps_hw:
                row[backend] = "unsupported"
                continue
            if windows_probe and (
                (backend == "directml" and (not directml_hw
                 or (cid in DIRECTML_PLUS_COMPONENTS and not plus_directml_hw)))
                or (backend == "cuda" and cid in DIRECTML_PLUS_COMPONENTS and not plus_cuda_hw)
            ):
                row[backend] = "unsupported"
                continue
            drum_ok = True
            if "drum" in runtime:
                if apple_mps_probe:
                    drum_ok = bool(probes.get("drum_sources", {}).get(backend))
                    reason = None if drum_ok else "receipt_missing"
                else:
                    drum_ok, reason = (drum_readiness(base, cache, probes, state or {}, backend)
                                       if base is not None else (False, None))
                row.setdefault("runtime_verified", {})[backend] = drum_ok
                if drum_ok and not apple_mps_probe:
                    receipt_src = (state or {}).get("drum_verification", {}).get(backend, {}).get("source", backend)
                    dependency = probes.get("drum_dependency_consistency", {}).get(receipt_src, {})
                    if dependency.get("legacy_julius_candidate"):
                        row.setdefault("dependency_status", {})[backend] = "legacy_julius_0.2.7"
                receipt_src = (state or {}).get("drum_verification", {}).get(backend, {}).get("source", backend)
                if reason:
                    row.setdefault("runtime_details", {})[backend] = reason
                elif not drum_ok and receipt_src in probes.get("drum_timeouts", ()):
                    row.setdefault("runtime_details", {})[backend] = PROBE_TIMEOUT_REASON
                elif not drum_ok and base is not None and not apple_mps_probe:
                    drum_dep_map = probes.get("drum_dependency_consistency", {})
                    receipt_src = (state or {}).get("drum_verification", {}).get(backend, {}).get("source")
                    src_key = receipt_src if receipt_src in drum_dep_map else backend
                    drum_dep = drum_dep_map.get(src_key)
                    if isinstance(drum_dep, dict) and drum_dep.get("ok") is False:
                        row.setdefault("runtime_details", {}).setdefault(backend, "dependency_consistency_failed")
            runtime_ok = all(probes.get(name, {}).get(backend) for name in runtime if name != "drum")
            if drum_ok and runtime_ok and ("drum" not in runtime or backend != "rocm" or rocm_hw):
                row[backend] = "models_missing" if missing else "ready"
            elif base is None:
                row[backend] = "runtime_unverified" if backend == "cpu" else "backend_unverified"
            elif backend == "rocm" and not rocm_hw:
                row[backend] = "unsupported"
            elif not main_present or (not apple_mps_probe and "drum" in runtime and not (
                drum_present[backend] or (backend == "cpu" and any(drum_present.values()))
            )):
                row[backend] = "not_installed"
            else:
                row[backend] = "runtime_unverified" if backend == "cpu" else "backend_unverified"
                dep_check = probes.get("dependency_consistency")
                if isinstance(dep_check, dict) and dep_check.get("ok") is False and "main" in runtime:
                    row.setdefault("runtime_details", {}).setdefault(backend, "dependency_consistency_failed")
                elif "main" in runtime:
                    detail = PROBE_TIMEOUT_REASON if probes.get("probe_timeout") else component_dependency_reason(runtime, probes)
                    if detail:
                        row.setdefault("runtime_details", {}).setdefault(backend, detail)
        comp_ver_entry = (state or {}).get("component_verification", {}).get(cid, {})
        if comp_ver_entry.get("status") == "failed":
            failed_backend = comp_ver_entry.get("backend")
            known_backends = ("cpu", "rocm", "cuda", "mps")
            # Distinguishes a recorded verification FAILURE from "not verified yet".
            row["verification_failed"] = failed_backend if failed_backend in known_backends else True
            failure_detail = _sanitize_failure_detail(comp_ver_entry.get("detail", ""))
            targets_b = (failed_backend,) if failed_backend in known_backends else backends
            if failure_detail:
                for target_b in targets_b:
                    row.setdefault("runtime_failure_details", {})[target_b] = failure_detail
            for target_b in targets_b:
                if row.get(target_b) == "ready":
                    row[target_b] = "runtime_unverified" if target_b == "cpu" else "backend_unverified"
        result[cid] = row
    return result


def migrate(cache, system, machine, *, status_cache=None):
    ambiguous = []
    for component in REGISTRY["components"]:
        cid = component["id"]
        if component["required"] or not supported(component, system, machine):
            continue
        plan = make_plan([cid], cache, system, machine, status_cache=status_cache)
        if any(cid in entry["owners"] and entry["state"] != "missing"
               for entry in plan["assets"].values()):
            ambiguous.append(cid)
    return {"schema": 1, "selected": ["normal_stems"], "ambiguous": ambiguous, "owned": []}


def removable(before, after, owned):
    return set(before["assets"]).intersection(owned).difference(after["assets"])


def import_local(model_id, missing, cache, source):
    """Verify all missing local files before publishing any of them."""
    if not missing:
        return
    if source is None or not source.is_dir() or source.resolve() == cache.resolve():
        raise ValueError("local_source_required")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".stemwerk-import-", dir=cache) as tmp:
        for asset in missing:
            name = asset["file"]
            origin = source / name
            staged = Path(tmp) / name
            if is_link(origin) or not origin.is_file() or origin.stat().st_size != asset["size"]:
                raise ValueError("local_source_invalid")
            with origin.open("rb") as reader, staged.open("xb") as writer:
                remaining = asset["size"]
                while remaining:
                    chunk = reader.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        break
                    writer.write(chunk)
                    remaining -= len(chunk)
                if reader.read(1):
                    raise ValueError("local_source_invalid")
                writer.flush()
                os.fsync(writer.fileno())
            if asset_status(staged, {**asset, "model": model_id}) != "ok":
                raise ValueError("local_source_invalid")
        for asset in missing:
            target = cache / asset["file"]
            if is_link(target) or (target.exists() and not target.is_file()):
                raise ValueError("unsafe_model_target")
        for asset in missing:
            target = cache / asset["file"]
            if target.exists():
                provision._quarantine(str(target))
            os.replace(Path(tmp) / asset["file"], target)
        provision._fsync_dir(str(cache))


# How a failed download is reported to the person running Setup.
DOWNLOAD_FAILURES = {"network_error": "model_source_unavailable", "verification_failed": "model_download_invalid"}


def verify_models(plan, cache, component, local_source, emit, owned, approved=None):
    """Reuse, import or download every model file the component needs."""
    for model_id, owners in plan["models"].items():
        if component not in owners:
            continue
        model = MODELS[model_id]
        missing = []
        for asset in model["assets"]:
            name = asset["file"]
            status = asset_status(cache / name, {**asset, "model": model_id})
            if status != "ok":
                if approved is not None and approved.get(name, {}).get("state") != status:
                    raise ReplanRequired("models_changed", component)
                missing.append(asset)
        if not missing:
            continue
        imported = [a for a in missing if supplied_by_user(local_source, model_id, a["file"])]
        bundled = [a for a in missing if a not in imported and asset_status(
            bundled_models(model_id) / a["file"], {**a, "model": model_id}) == "ok"]
        downloading = [a["file"] for a in missing if a not in imported and a not in bundled]
        if approved is not None:
            sources = {**{a["file"]: "local" for a in imported}, **{a["file"]: "bundled" for a in bundled}}
            if any(approved[a["file"]]["source"] != sources.get(a["file"], "download") for a in missing):
                raise ReplanRequired("model_source_changed", component)
        emit({"event": "stage", "stage": "model_download" if downloading else "model_import",
              "component": component, "model": model_id})
        emit({"event": "model", "component": component, "model": model_id})
        if downloading and wheel_cache.is_offline_env():
            raise ValueError("model_download_offline")
        import_local(model_id, imported, cache, local_source)
        import_local(model_id, bundled, cache, bundled_models(model_id))
        owned.update(a["file"] for a in imported + bundled)
        for asset in missing:
            target = cache / asset["file"]
            if is_link(target) or (target.exists() and not target.is_file()):
                raise ValueError("unsafe_model_target")
        if downloading:
            catalog = SimpleNamespace(**{**vars(CATALOG), "MODEL_CATALOG": MODELS})
            outcome = provision.install_model(
                model_id, model_id, catalog=catalog, models_dir=str(cache),
                emit=lambda ev, cid=component: emit({**ev, "component": cid}) if isinstance(ev, dict) else None,
                approved_downloads={name: approved[name]["state"] for name in downloading}
                if approved is not None else None,
            )
            if outcome["status"] == "declined_no_consent" and outcome.get("reason") == "models_changed":
                raise ReplanRequired("models_changed", component)
            if outcome["status"] not in {"installed", "already_installed"}:
                cause = outcome.get("cause") or outcome["status"]
                emit({"event": "download_failed", "component": component, "model": model_id,
                      "reason": outcome.get("reason", cause), "detail": outcome.get("detail", "")})
                if outcome.get("reason") == "certificate_error":
                    raise ValueError("model_certificate_invalid")
                raise ValueError(DOWNLOAD_FAILURES.get(cause, outcome["status"]))
        owned.update(a["file"] for a in missing)


# Readiness probes import and check versions only. They never load model weights.
MAIN_PROBE = """
import importlib.metadata as md, importlib.util, json, pathlib, sys
import torch
sys.path.insert(0, sys.argv[2])
from stemwerk_component_setup import (
    MAIN_GROUP_DISTRIBUTIONS,
    _expected_main_pins,
    cuda_stack_available,
    evaluate_main_runtime_dependencies,
    is_cuda_qualified_adapter,
)
spec = importlib.util.spec_from_file_location(
    "_stemwerk_setup_devices",
    str(pathlib.Path(sys.argv[1]) / "stemwerk_core/devices.py"),
)
devices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(devices)
hip = torch.version.hip
cuda_stack = cuda_stack_available(require_device=False)
cuda_device = plus_cuda_device = False
if cuda_stack:
    try:
        cuda_adapters = [row for row in devices.discover_cuda_devices() if is_cuda_qualified_adapter(row)]
        cuda_device = bool(cuda_adapters)
        plus_cuda_device = any(devices.cuda_plus_memory_ok(row["vram_bytes"]) for row in cuda_adapters)
    except (Exception, SystemExit):
        cuda_device = plus_cuda_device = False
rocm7_stack = torch.__version__ == "2.10.0+rocm7.0" and hip == "7.0.51831"
# The runtime of 2.3 for AMD cards other than the RX 9070 series. It keeps working for Stem Split.
rocm_stack = rocm7_stack or (
    torch.__version__ in ("2.5.1+rocm6.1", "2.5.1+rocm6.2")
    and str(hip or "").startswith(torch.__version__.partition("+rocm")[2] + ".")
)
cpu_stack = cuda_stack or rocm_stack or (
    torch.__version__ in ("2.5.1", "2.5.1+cpu") and not hip and not torch.version.cuda
)
base_deps = evaluate_main_runtime_dependencies(scope="main")
if cuda_stack:
    base_pins = _expected_main_pins(profile=None, scope="main")
    cuda_errors = list(base_deps["errors"])
    for dist_name, expected in _expected_main_pins(profile="cuda", scope="main").items():
        if dist_name in base_pins or dist_name in MAIN_GROUP_DISTRIBUTIONS:
            continue
        try:
            actual = md.version(dist_name)
        except Exception:
            cuda_errors.append(f"missing_pinned_distribution:{dist_name}")
        else:
            if actual != expected:
                cuda_errors.append(f"pin_mismatch:{dist_name}:{actual}!={expected}")
    dep_errors = sorted(set(cuda_errors))
    cuda_deps_ok = not dep_errors
else:
    dep_errors = base_deps["errors"]
    cuda_deps_ok = base_deps["ok"]
rocm_device = plus_rocm_device = False
if rocm_stack:
    try:
        _, adapters, arches = devices.discover_hip_devices()
        rocm_device = bool(devices.rocm_usable_adapters(torch.__version__, adapters, arches))
        plus_rocm_device = rocm7_stack and any(
            not devices.rocm_plus_capability_error(i, adapters, arches) for i in range(len(adapters)))
    except ValueError:
        pass
groups = base_deps["component_dependencies"]
demucs = groups["demucs"]["ok"]
viperx = groups["roformer"]["ok"]
foxjoy = groups["foxjoy"]["ok"]
cpu = cpu_stack and base_deps["ok"] and demucs
gpu = rocm_stack and rocm_device and base_deps["ok"] and demucs
plus_gpu = gpu and plus_rocm_device
cuda = cuda_stack and cuda_device and cuda_deps_ok and demucs
plus_cuda = cuda and plus_cuda_device
print(json.dumps({
    "python_abi": f"cp{sys.version_info.major}{sys.version_info.minor}",
    "torch_stack": {"cpu": cpu_stack, "rocm": rocm_stack, "cuda": cuda_stack},
    "device_qualified": {"rocm": rocm_device, "cuda": cuda_device},
    "dependency_consistency": {
        "ok": cuda_deps_ok if cuda_stack else base_deps["ok"],
        "errors": dep_errors,
    },
    "component_dependency_consistency": groups,
    "main": {"cpu": cpu, "rocm": gpu, "cuda": cuda},
    "viperx": {"cpu": cpu and viperx, "rocm": plus_gpu and viperx, "cuda": plus_cuda and viperx},
    "foxjoy": {"cpu": cpu and foxjoy, "rocm": plus_gpu and foxjoy, "cuda": plus_cuda and foxjoy},
}))
"""
DRUM_PROBE = """
import importlib.metadata as md, importlib.util, json, pathlib, sys
import torch
source = sys.argv[2]
setup_dir = sys.argv[3] if len(sys.argv) > 3 else str(pathlib.Path(sys.argv[1]).parents[2] / "_internal")
sys.path.insert(0, setup_dir)
from stemwerk_component_setup import (
    DRUMSEP_ROCM_PROFILES, evaluate_drumsep_runtime_dependencies, is_cuda_qualified_adapter,
)
spec = importlib.util.spec_from_file_location(
    "_stemwerk_setup_devices",
    str(pathlib.Path(sys.argv[1]) / "stemwerk_core/devices.py"),
)
devices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(devices)
dep_report = evaluate_drumsep_runtime_dependencies(source=source, backend="cpu", check_torch=True)
versions = dict(dep_report.get("installed_versions") or {})
versions["torch"] = getattr(torch, "__version__", "")
cpu = dep_report["ok"]
gpu = False
names = []
cuda_adapters = []
if source == "cuda" and dep_report["ok"]:
    try:
        cuda_adapters = [row for row in devices.discover_cuda_devices() if is_cuda_qualified_adapter(row)]
        names = [row["name"] for row in cuda_adapters]
    except (ValueError, RuntimeError):
        pass
if source == "rocm" and dep_report["ok"]:
    rocm_profile = next((name for name, spec in DRUMSEP_ROCM_PROFILES.items()
                         if spec["torch"] == versions["torch"]), "rocm7.0")
    rocm_dep_report = evaluate_drumsep_runtime_dependencies(
        source="rocm", backend="rocm", rocm_profile=rocm_profile, check_torch=True
    )
    if rocm_dep_report["ok"]:
        try:
            _, adapters, arches = devices.discover_hip_devices()
            gpu = bool(devices.rocm_usable_adapters(versions["torch"], adapters, arches))
            names = [adapter.name for adapter in adapters]
        except ValueError:
            pass
print(json.dumps({
    "drum": {"cpu": cpu, "rocm": gpu, "cuda": bool(cuda_adapters)},
    "dependency_consistency": {
        "ok": dep_report["ok"],
        "errors": dep_report["errors"],
        "legacy_julius_candidate": dep_report["legacy_julius_candidate"],
        "dependency_contract": dep_report["dependency_contract"],
        "python_optimize": dep_report["python_optimize"],
    },
    "evidence": {"versions": versions, "torch_hip": torch.version.hip or "", "device_names": names,
                 "cuda_adapters": cuda_adapters},
}))
"""


WINDOWS_MAIN_PROBE = """
import importlib, importlib.util, json, pathlib, sys
import torch
sys.path.insert(0, sys.argv[2])
from stemwerk_component_setup import evaluate_main_runtime_dependencies
spec = importlib.util.spec_from_file_location(
    "_stemwerk_setup_devices", str(pathlib.Path(sys.argv[1]) / "stemwerk_core/devices.py"))
devices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(devices)
names, directml_installed = [], False
try:
    import torch_directml
    directml_installed = True
    names = [str(torch_directml.device_name(i)).split(chr(0))[0].strip()
             for i in range(torch_directml.device_count())]
except Exception:
    pass
cuda_build = bool(torch.version.cuda)
variant = "directml" if directml_installed else ("cuda" if cuda_build else "cpu")
deps = evaluate_main_runtime_dependencies(profile="windows-" + variant, scope="main")
groups = deps["component_dependencies"]
version = torch.__version__.split("+")[0]
cpu_stack = version in (("2.7.1",) if cuda_build else ("2.4.1",))
cpu = cpu_stack and deps["ok"] and groups["demucs"]["ok"]
cuda = cpu and cuda_build and bool(torch.cuda.is_available())
directml = False
if cpu and names:
    try:
        import onnxruntime
        value = torch.ones((2, 2), device=torch_directml.device()).sum().item()
        directml = value == 4 and "DmlExecutionProvider" in onnxruntime.get_available_providers()
    except Exception:
        directml = False
plus_directml = directml and any(devices.directml_capability_error(n) is None for n in names)
plus_cuda, plus_cuda_error = False, ""
if cuda:
    try:
        plus_cuda = any(devices.cuda_plus_memory_ok(row["vram_bytes"]) for row in devices.discover_cuda_devices())
        plus_cuda_error = "" if plus_cuda else "no_card_with_enough_memory"
    except Exception as exc:
        plus_cuda_error = str(exc)
viperx, foxjoy = groups["roformer"]["ok"], groups["foxjoy"]["ok"]
print(json.dumps({
    "python_abi": f"cp{sys.version_info.major}{sys.version_info.minor}",
    "torch_stack": {"cpu": cpu_stack, "cuda": cuda_build},
    "device_qualified": {"cuda": cuda, "directml": directml},
    "plus_cuda_error": plus_cuda_error,
    "directml_adapters": names,
    "dependency_consistency": {"ok": deps["ok"], "errors": deps["errors"]},
    "component_dependency_consistency": groups,
    "main": {"cpu": cpu, "directml": directml, "cuda": cuda},
    "viperx": {"cpu": cpu and viperx, "directml": plus_directml and viperx, "cuda": plus_cuda and viperx},
    "foxjoy": {"cpu": cpu and foxjoy, "directml": plus_directml and foxjoy, "cuda": plus_cuda and foxjoy},
}))
"""
WINDOWS_DRUM_PROBE = """
import importlib, importlib.metadata as md, json, sys
source, expected = sys.argv[1], sys.argv[2]
errors = []
for name in ("audio_separator.separator.architectures.mdxc_separator", "torch", "numpy",
             "onnxruntime", "onnx2torch", "librosa", "samplerate", "soundfile"):
    try:
        importlib.import_module(name)
    except Exception as exc:
        errors.append("import_failed:%s:%s" % (name, type(exc).__name__))
try:
    found = md.version("audio-separator")
    if found != expected:
        errors.append("pin_mismatch:audio-separator:%s!=%s" % (found, expected))
except Exception:
    errors.append("missing_pinned_distribution:audio-separator")
ok = not errors
directml = cuda = False
if ok:
    import torch
    if source == "cuda":
        cuda = bool(torch.cuda.is_available())
    if source == "directml":
        try:
            import torch_directml
            directml = torch_directml.device_count() > 0
        except Exception:
            directml = False
print(json.dumps({
    "drum": {"cpu": ok, "directml": directml, "cuda": cuda},
    "dependency_consistency": {"ok": ok, "errors": errors, "legacy_julius_candidate": False,
                               "dependency_contract": "drumsep-mdxc", "python_optimize": 0},
}))
"""


# A cold start on a busy disk can take well over 25 seconds. Giving up early
# reports an intact environment as broken.
PROBE_TIMEOUT_SECONDS = 120
# Inconclusive: the check did not finish. Never evidence that a runtime is broken.
PROBE_TIMEOUT_REASON = "runtime_check_timeout"


def run_probe(python, code, *args):
    if not python.is_file():
        return {}
    env = {**os.environ, "STEMWERK_PROCESSING_MAY_DOWNLOAD": "no"}
    try:
        result = subprocess.run([str(python), "-I", "-B", "-c", code, *args],
                                env=env, capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS)
        if result.returncode == 0:
            return json.loads(result.stdout.splitlines()[-1])
    except subprocess.TimeoutExpired:
        return {"probe_timeout": True}
    except (OSError, ValueError, IndexError):
        pass
    return {}


APPLE_MPS_PROBE = """
import importlib, json, pathlib, sys
import torch
mps_built = bool(getattr(getattr(torch, "backends", None), "mps", None) and torch.backends.mps.is_built())
mps_available = bool(mps_built and torch.backends.mps.is_available())
imports_ok = True
missing = []
for mod_name in ("torchaudio", "audio_separator", "onnxruntime", "numpy"):
    try:
        __import__(mod_name)
    except Exception:
        imports_ok = False
        missing.append(mod_name)
core_ok = False
core_source = ""
core_error = ""
vendor_arg = sys.argv[1] if len(sys.argv) > 1 else ""
if not vendor_arg:
    core_error = "missing_vendored_core_arg"
else:
    vendor_dir = pathlib.Path(vendor_arg).resolve()
    vendor_pkg = vendor_dir / "stemwerk_core"
    vendor_init = vendor_pkg / "__init__.py"
    vendor_devices = vendor_pkg / "devices.py"
    if not vendor_init.is_file() or not vendor_devices.is_file():
        core_error = "missing_vendored_core"
    elif (
        not vendor_pkg.resolve().is_relative_to(vendor_dir)
        or not vendor_init.resolve().is_relative_to(vendor_pkg.resolve())
        or not vendor_devices.resolve().is_relative_to(vendor_pkg.resolve())
    ):
        core_error = "vendored_core_path_mismatch"
    else:
        vendor_pkg_resolved = vendor_pkg.resolve()
        vendor_str = str(vendor_dir)
        if vendor_str in sys.path:
            sys.path.remove(vendor_str)
        sys.path.insert(0, vendor_str)
        # Clear any pre-loaded stemwerk_core modules so only the vendored copy is verified.
        for mod_key in list(sys.modules):
            if mod_key == "stemwerk_core" or mod_key.startswith("stemwerk_core."):
                sys.modules.pop(mod_key, None)
        try:
            core_mod = importlib.import_module("stemwerk_core")
            devices_mod = importlib.import_module("stemwerk_core.devices")
            core_file = pathlib.Path(getattr(core_mod, "__file__", "") or "").resolve()
            devices_file = pathlib.Path(getattr(devices_mod, "__file__", "") or "").resolve()
            if core_file.is_relative_to(vendor_pkg_resolved) and devices_file.is_relative_to(vendor_pkg_resolved):
                core_ok = True
                core_source = "vendored"
            else:
                core_error = "vendored_core_path_mismatch"
        except Exception as exc:
            core_error = f"vendored_core_import_failed:{type(exc).__name__}"
base_ok = imports_ok and core_ok
cpu_ok = base_ok
mps_ok = base_ok and mps_available
print(json.dumps({
    "platform": "darwin-arm64",
    "mps_built": mps_built,
    "mps_available": mps_available,
    "imports_ok": imports_ok,
    "core_ok": core_ok,
    "core_source": core_source,
    "core_error": core_error,
    "missing": missing,
    "main": {"cpu": cpu_ok, "mps": mps_ok},
    "viperx": {"cpu": cpu_ok, "mps": mps_ok},
    "foxjoy": {"cpu": cpu_ok, "mps": mps_ok},
    "drum_sources": {"cpu": cpu_ok, "mps": mps_ok},
}))
"""


def _ffmpeg_pair_ready(base):
    candidates = [base / "bin/ffmpeg", base / "ffmpeg/ffmpeg", shutil.which("ffmpeg")]
    try:
        for line in (base / "state/bootstrap.env").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key == "FFMPEG_PATH" and Path(value).is_absolute():
                candidates.append(Path(value))
    except (OSError, UnicodeError):
        pass
    for candidate in candidates:
        if not candidate or not os.access(candidate, os.X_OK):
            continue
        try:
            if subprocess.run([str(candidate), "-version"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=3).returncode == 0:
                ffprobe = Path(candidate).with_name("ffprobe")
                if (ffprobe.is_file() and os.access(ffprobe, os.X_OK)) or shutil.which("ffprobe"):
                    return True
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False


def detected_apple_mps(probes=None, system=None, machine=None):
    sys_name = system or platform.system()
    if not is_apple_silicon(sys_name, machine):
        return []
    if probes and probes.get("platform") == "darwin-arm64" and probes.get("mps_available"):
        return [{"vendor": "apple", "name": "Apple Silicon MPS", "mps_available": True, "mps_built": bool(probes.get("mps_built"))}]
    return []


def _windows_ffmpeg_ready(base):
    candidates = [base / "bin/ffmpeg.exe", base / "ffmpeg/ffmpeg.exe"]
    try:
        for line in (base / "state/bootstrap.env").read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition("=")
            if key == "FFMPEG_PATH" and value:
                candidates.insert(0, Path(value.strip()))
    except OSError:
        pass
    candidates.append(shutil.which("ffmpeg"))
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            if subprocess.run([str(candidate), "-version"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=30).returncode == 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False


def windows_runtime_probes(base):
    vendor_core = str(HERE.parent / "vendor/stemwerk-core/src")
    with ThreadPoolExecutor() as pool:
        main = pool.submit(run_probe, venv_python(base / ".venv"), WINDOWS_MAIN_PROBE, vendor_core, str(HERE))
        drums = {source: pool.submit(run_probe, drum_python(base, source), WINDOWS_DRUM_PROBE, source,
                                     WINDOWS_DRUMSEP_AUDIO_SEPARATOR_VERSION)
                 for source in ("cpu", "directml", "cuda")}
    probes = {**main.result(), "platform": "windows"}
    for source, future in drums.items():
        result = future.result()
        if result.get("probe_timeout"):
            probes.setdefault("drum_timeouts", []).append(source)
        if "drum" in result:
            probes.setdefault("drum_sources", {})[source] = result["drum"]
        if "dependency_consistency" in result:
            probes.setdefault("drum_dependency_consistency", {})[source] = result["dependency_consistency"]
    if not _windows_ffmpeg_ready(base):
        probes.pop("main", None)
    return probes


def runtime_probes(base, system, machine=None):
    if system == "Windows":
        return windows_runtime_probes(base)
    if is_macos(system):
        vendor_core = str(HERE.parent / "vendor/stemwerk-core/src")
        result = run_probe(venv_python(base / ".venv"), APPLE_MPS_PROBE, vendor_core)
        if not result and is_apple_silicon(system, machine):
            # No PyTorch to ask yet. Every Apple Silicon Mac has the graphics that MPS needs, so
            # Setup plans for it at once; Apply asks PyTorch after the installation.
            return {"platform": "darwin-arm64", "mps_built": True, "mps_available": True, "mps_assumed": True}
        if not result or result.get("probe_timeout"):
            return result or {}
        if not is_apple_silicon(system, machine):
            # Stem Split on the CPU only, also when an Intel Mac has a graphics card that offers MPS.
            result = {**result, "platform": "darwin-x86_64", "mps_built": False, "mps_available": False,
                      "main": {"cpu": bool(result.get("main", {}).get("cpu"))}}
            for name in ("viperx", "foxjoy", "drum_sources"):
                result.pop(name, None)
        if not _ffmpeg_pair_ready(base):
            result.pop("main", None)
        return result
    if system != "Linux":
        return {}
    vendor_core = str(HERE.parent / "vendor/stemwerk-core/src")
    # Each probe imports torch in its own environment. Run them side by side.
    with ThreadPoolExecutor() as pool:
        main = pool.submit(run_probe, venv_python(base / ".venv"), MAIN_PROBE, vendor_core, str(HERE))
        drums = {source: pool.submit(run_probe, drum_python(base, source), DRUM_PROBE, vendor_core, source, str(HERE))
                 for source in DRUM_VENVS}
    probes = main.result()
    # The drum bootstraps use a separate dependency set. Read their own envs
    # independently, even when the main env can execute both CPU and ROCm.
    for source in DRUM_VENVS:
        result = drums[source].result()
        if result.get("probe_timeout"):
            probes.setdefault("drum_timeouts", []).append(source)
        if "drum" in result:
            probes.setdefault("drum_sources", {})[source] = result["drum"]
        if "dependency_consistency" in result:
            probes.setdefault("drum_dependency_consistency", {})[source] = result["dependency_consistency"]
    # The existing Linux setup requires FFmpeg; a standalone ffprobe is
    # optional on Linux and required separately by the macOS package.
    candidates = [base / "bin/ffmpeg", base / "ffmpeg/ffmpeg", shutil.which("ffmpeg")]
    try:
        for line in (base / "state/bootstrap.env").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key == "FFMPEG_PATH" and Path(value).is_absolute():
                candidates.append(Path(value))
    except (OSError, UnicodeError):
        pass
    for candidate in candidates:
        if not candidate or not os.access(candidate, os.X_OK):
            continue
        try:
            if subprocess.run([str(candidate), "-version"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=3).returncode == 0:
                return probes
        except (OSError, subprocess.TimeoutExpired):
            continue
    probes.pop("main", None)
    return probes


def _gfx_name_from_target_version(raw_value):
    try:
        ver = int(raw_value)
    except (TypeError, ValueError):
        return ""
    if ver <= 0:
        return ""
    major = ver // 10000
    minor = (ver // 100) % 100
    step = ver % 100
    return f"gfx{major}{minor}{step:x}"


def _kfd_gpu_nodes():
    nodes_by_pci = {}
    root = Path("/sys/devices/virtual/kfd/kfd/topology/nodes")
    if not root.is_dir():
        return nodes_by_pci
    for node in sorted(root.glob("*")):
        try:
            gpu_id = (node / "gpu_id").read_text(encoding="utf-8").strip()
            if not gpu_id or gpu_id == "0":
                continue
            props = {}
            for line in (node / "properties").read_text(encoding="utf-8").splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) == 2:
                    props[parts[0]] = parts[1]
            loc = int(props.get("location_id", "0"))
            domain = int(props.get("domain", "0"))
            bus = (loc >> 8) & 0xFF
            dev = (loc >> 3) & 0x1F
            fn = loc & 0x07
            pci = f"{domain:04x}:{bus:02x}:{dev:02x}.{fn}"
            arch = _gfx_name_from_target_version(props.get("gfx_target_version"))
            simd = int(props["simd_count"]) if "simd_count" in props else None
            nodes_by_pci[pci] = {"arch": arch, "simd_count": simd}
        except (OSError, ValueError):
            continue
    return nodes_by_pci


def _rocminfo_gpu_agents():
    binary = shutil.which("rocminfo") or ("/opt/rocm/bin/rocminfo" if Path("/opt/rocm/bin/rocminfo").is_file() else None)
    if not binary:
        return []
    clean_env = {
        k: v for k, v in os.environ.items()
        if k not in {"HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES", "CUDA_VISIBLE_DEVICES"}
        and not k.startswith("HSA_OVERRIDE_GFX_VERSION")
    }
    try:
        proc = subprocess.run([binary], env=clean_env, capture_output=True, text=True, timeout=3)
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    except (OSError, subprocess.TimeoutExpired):
        return []
    agents = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Agent "):
            if current and current.get("is_gpu") and str(current.get("arch", "")).startswith("gfx"):
                agents.append(current)
            current = {"arch": "", "marketing_name": "", "uuid": "", "is_gpu": False}
            continue
        if current is None or ":" not in line:
            continue
        key, val = [part.strip() for part in line.split(":", 1)]
        if key == "Device Type":
            current["is_gpu"] = "GPU" in val
        elif key == "Name" and not current["arch"] and val.startswith("gfx"):
            current["arch"] = val.partition(":")[0]
        elif key == "Marketing Name" and val:
            current["marketing_name"] = val
        elif key == "Uuid" and val:
            current["uuid"] = val
    if current and current.get("is_gpu") and str(current.get("arch", "")).startswith("gfx"):
        agents.append(current)
    return agents


def _short_amd_label(product, marketing_name="", simd_count=None):
    text = str(marketing_name or "").strip()
    if text:
        rx = re.search(r"\b(RX\s*\d+(?:\s*(?:XTX|XT|GRE|M))?)\b", text, flags=re.IGNORECASE)
        if rx:
            return re.sub(r"\s+", " ", rx.group(1)).upper().replace("RX", "RX ") .replace("RX  ", "RX ")
        igpu = re.search(r"\b(Radeon\s+\d+M)\b", text, flags=re.IGNORECASE)
        if igpu:
            cleaned = re.sub(r"\s+", " ", igpu.group(1))
            return "Radeon " + cleaned.split(" ", 1)[1].upper()
        stripped = re.sub(r"(?i)^AMD\s+", "", text)
        stripped = re.sub(r"(?i)\s+Graphics$", "", stripped).strip()
        if stripped:
            return stripped
    lower = str(product or "").lower()
    if lower == "0x7550":
        if simd_count == 112:
            return "RX 9070"
        if simd_count == 128:
            return "RX 9070 XT"
        if simd_count == 96:
            return "RX 9070 GRE"
        return "AMD Navi 48"
    if lower == "0x15bf":
        return "Radeon 780M"
    return f"AMD {product}"


def detected_amd():
    kfd_map = _kfd_gpu_nodes()
    agents = _rocminfo_gpu_agents()
    unused_agents = list(agents)
    override = has_rocm_gfx_override()
    pci_rows = []
    for device in sorted(Path("/sys/bus/pci/devices").glob("*"), key=lambda entry: entry.name):
        try:
            vendor = (device / "vendor").read_text(encoding="utf-8").strip().lower()
            kind = (device / "class").read_text(encoding="utf-8").strip().lower()
            product = (device / "device").read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if vendor == "0x1002" and kind.startswith("0x03"):
            pci_rows.append((device, vendor, product))
    count_7550 = sum(1 for _, _, prod in pci_rows if prod == "0x7550")
    count_gfx1201 = sum(1 for a in agents if a.get("arch") == "gfx1201")
    devices = []
    for device, vendor, product in pci_rows:
        sub_vendor, sub_device = "", ""
        try:
            sub_vendor = (device / "subsystem_vendor").read_text(encoding="utf-8").strip().lower()
            sub_device = (device / "subsystem_device").read_text(encoding="utf-8").strip().lower()
        except OSError:
            pass
        kfd = kfd_map.get(device.name, {})
        arch = kfd.get("arch", "")
        simd_count = kfd.get("simd_count")
        matched_agent = None
        if arch:
            for idx, agent in enumerate(unused_agents):
                if agent.get("arch") == arch:
                    matched_agent = unused_agents.pop(idx)
                    break
        elif product == "0x7550" and count_7550 == 1 and count_gfx1201 == 1:
            for idx, agent in enumerate(unused_agents):
                if agent.get("arch") == "gfx1201":
                    matched_agent = unused_agents.pop(idx)
                    arch = "gfx1201"
                    break
        elif product == "0x15bf":
            for idx, agent in enumerate(unused_agents):
                if agent.get("arch") == "gfx1103":
                    matched_agent = unused_agents.pop(idx)
                    arch = "gfx1103"
                    break
        marketing_name = matched_agent.get("marketing_name", "") if matched_agent else ""
        label = _short_amd_label(product, marketing_name, simd_count)
        record = {
            "pci": device.name,
            "device": product,
            "pci_id": f"{vendor[2:]}:{product[2:]}",
            "label": label,
            "gfx_override": override,
        }
        if sub_vendor.startswith("0x") and sub_device.startswith("0x"):
            record["subsystem"] = f"{sub_vendor[2:]}:{sub_device[2:]}"
        if product in PCI_FAMILIES:
            record["family"] = PCI_FAMILIES[product]
        if arch:
            record["arch"] = arch
        if simd_count is not None:
            record["simd_count"] = simd_count
        if marketing_name:
            record["marketing_name"] = marketing_name
        record["rocm_qualified"] = is_rocm_qualified_adapter(record)
        try:
            record["vram_bytes"] = int((device / "mem_info_vram_total").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        devices.append(record)
    for record in rocm_supported_cards(devices):
        record["rocm_supported"] = True
        record["plus_qualified"] = rocm_plus_card([record])
    return devices


STATE_NAME = "components.json"


def load_state(base, cache, system, machine, *, status_cache=None):
    path = base / "state" / STATE_NAME
    if is_link(path):
        raise ValueError("unsafe_setup_path")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return migrate(cache, system, machine, status_cache=status_cache)
    if state.get("schema") != 1:
        raise ValueError("invalid_component_state")
    resolve(state["selected"], system, machine)
    return state


def publish_text(target, content):
    """Atomically replace target with content.

    The temporary file is closed before the rename: Windows refuses to replace
    from an open handle. A reader or scanner can also hold the old target open
    for a moment there, so that case is retried briefly.
    """
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(20):
            try:
                os.replace(temp, target)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 19:
                    raise
                time.sleep(0.05)
        provision._fsync_dir(str(target.parent))
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def save_state(base, state):
    publish_text(base / "state" / STATE_NAME, json.dumps(state) + "\n")


def migrate_drum_receipts(base, cache, legacy_setup):
    """Upgrade verified successes in one state transaction under the Apply lock."""
    import fcntl
    if is_link(base / "state") or is_link(base):
        raise ValueError("unsafe_setup_path")
    directory = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("operation_in_progress") from exc
        state_path = base / "state" / STATE_NAME
        if is_link(state_path) or not state_path.is_file():
            raise ValueError("existing_state_required")
        original = state_path.read_bytes()
        state = load_state(base, cache, "Linux", platform.machine())
        receipts = dict(state.get("drum_verification", {}))
        changed = {}
        audited = {}
        for backend, receipt in receipts.items():
            if backend not in DRUM_VENVS or not isinstance(receipt, dict):
                raise ValueError("invalid_drum_receipt")
            if receipt.get("status") != "ok":
                continue
            if receipt.get("identity_version") == 2:
                if not verified_drum_source(base, cache, state, backend)[0]:
                    raise ValueError("runtime_changed")
                continue
            source = receipt.get("source")
            mode = receipt.get("verification_mode", "auxiliary_cpu" if source != backend else "primary")
            if ("identity_version" in receipt or receipt.get("verified_backend", backend) != backend
                    or mode not in ("primary", "auxiliary_cpu")
                    or (mode == "auxiliary_cpu" and (backend != "cpu" or source == "cpu"))):
                raise ValueError("invalid_drum_receipt")
            previous = None
            if source == "cuda":
                if legacy_setup is None:
                    raise ValueError("legacy_setup_required")
                if hashlib.sha256(Path(__file__).read_bytes()).hexdigest() != drum_v2.MIGRATION_SETUP_SHA256:
                    raise ValueError("migration_source_unrecognized")
                previous = legacy_setup.read_bytes()
                if hashlib.sha256(previous).hexdigest() != "b2f6478745b3a972b3ef0f95bc7c7e8f6d3904c70f0a530d10b63361c588b946":
                    raise ValueError("legacy_setup_unrecognized")
            verified, reason = verified_drum_source(base, cache, state, backend, legacy_setup=previous)
            if not verified:
                raise ValueError(reason or "runtime_changed")
            if source not in audited:
                try:
                    audited[source] = audited_drum_identity(base, cache, source)
                except drum_v2.UnsupportedFilesystemError:
                    # Leave legacy v1 receipt untouched on filesystems without stable identity.
                    continue
            changed[backend] = {**receipt, "identity_version": 2, "verified_backend": backend,
                                "verification_mode": mode, "identity": drum_v2.bind_receipt(
                                    audited[source], source, backend, mode)}
        if changed:
            if any(asset_status(cache / asset["file"], {**asset, "model": "drumsep"}) != "ok"
                   for asset in MODELS["drumsep"]["assets"]):
                raise ValueError("model_integrity_failed")
            if original != state_path.read_bytes() or any(
                    drum_identity(base, cache, src, stable=True) != identity for src, identity in audited.items()):
                raise ValueError("runtime_changed")
            save_state(base, {**state, "drum_verification": {**receipts, **changed}})
        return len(changed)
    finally:
        os.close(directory)


def write_provisioning_attempt(base, record, *, publish_latest=True):
    """Publish the latest attempt and retain its exact per-attempt provenance."""
    state = base / "state"
    history = state / "provisioning_attempts"
    if is_link(state) or is_link(history):
        raise ValueError("unsafe_setup_path")
    history.mkdir(parents=True, exist_ok=True)
    content = "".join(f"{key}={str(value).replace(chr(10), ' ').replace(chr(13), ' ')}\n"
                      for key, value in record.items())
    targets = [history / (record["ATTEMPT_ID"] + ".env"),
               state / ("provisioning_latest_" + record["COMPONENT"] + ".env")]
    if publish_latest:
        targets.append(state / "provisioning_attempt.env")
    for target in targets:
        publish_text(target, content)


def new_provisioning_attempt(base, mode, backend, component):
    log = base / "logs/components.log"
    if is_link(log.parent) or is_link(log):
        raise ValueError("unsafe_setup_path")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch(exist_ok=True)
    now = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {"SCHEMA": 1, "ATTEMPT_ID": uuid.uuid4().hex, "MODE": mode,
              "COMPONENT": component,
              "BACKEND": backend, "STARTED_UTC": now(), "FINISHED_UTC": "",
              "STATUS": "running", "STATUS_REASON": "", "EXIT_CODE": "",
              "LOG_NAME": "components.log", "LOG_START_BYTES": log.stat().st_size if log.exists() else 0,
              "LOG_END_BYTES": ""}
    for key, path in {
        "SOURCE_SHA256": HERE.parent / bootstrap_script_name(),
        "SETUP_SOURCE_SHA256": Path(__file__),
        "POLICY_SOURCE_SHA256": HERE / "stemwerk_components.json",
        "WHEEL_CACHE_SOURCE_SHA256": HERE / "stemwerk_wheel_cache.py",
        "DEVICES_SOURCE_SHA256": HERE.parent / "vendor/stemwerk-core/src/stemwerk_core/devices.py",
    }.items():
        record[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    if mode in {"component-apply", "component-verify", "component-deselected"}:
        previous = read_attempt(base / "state" / ("provisioning_latest_" + component + ".env"))
        if re.fullmatch("[0-9a-f]{32}", previous.get("ATTEMPT_ID", "")):
            record["PREVIOUS_ATTEMPT_ID"] = previous["ATTEMPT_ID"]
    return record


def read_attempt(path):
    if is_link(path) or is_link(path.parent):
        raise ValueError("unsafe_setup_path")
    try:
        return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    except FileNotFoundError:
        return {}


def supersede_unselected_attempts(base, selected, backend):
    """Retain failures as history when a successful Apply removes their intent."""
    for component in REGISTRY["components"]:
        cid = component["id"]
        previous = base / "state" / ("provisioning_latest_" + cid + ".env")
        if cid in selected or not previous.is_file():
            continue
        old = dict(line.split("=", 1) for line in previous.read_text(encoding="utf-8").splitlines() if "=" in line)
        record = new_provisioning_attempt(base, "component-deselected", backend, cid)
        record.update(STATUS="superseded", STATUS_REASON="component_unselected", EXIT_CODE=0,
                      SUPERSEDES_ATTEMPT_ID=old.get("ATTEMPT_ID", "unknown"),
                      FINISHED_UTC=record["STARTED_UTC"], LOG_END_BYTES=record["LOG_START_BYTES"])
        write_provisioning_attempt(base, record, publish_latest=False)


def bootstrap_script_name():
    # The macOS packages hold only their own script; reading another one stopped every installation there.
    if platform.system() == "Darwin":
        return "STEMwerk_Bootstrap_macOS.sh"
    return "STEMwerk_Bootstrap_Windows.ps1" if is_windows() else "STEMwerk_Bootstrap_Linux.sh"


def bootstrap(base, cache, mode, backend, *, drum_source=None, verify_cpu=False):
    # This receipt records provisioning, never model readiness or inference.
    if mode != "component-main" and mode not in DRUM_INSTALL_MODES.values():
        return _bootstrap_process(base, cache, mode, backend, drum_source=drum_source, verify_cpu=verify_cpu)
    log = base / "logs/components.log"
    now = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = new_provisioning_attempt(base, mode, backend,
        "normal_stems" if mode == "component-main" else "drum_separation")
    parent = read_attempt(base / "state/provisioning_attempt.env")
    # Multiple bootstrap calls (e.g. ROCm drums plus its CPU auxiliary) may
    # leave the preceding child as the latest receipt while Apply still runs.
    parent_id = parent.get("PARENT_ATTEMPT_ID", "")
    if re.fullmatch("[0-9a-f]{32}", parent_id):
        candidate = read_attempt(base / "state/provisioning_attempts" / (parent_id + ".env"))
        if parent.get("ATTEMPT_ID") in candidate.get("CHILD_ATTEMPT_IDS", "").split(","):
            parent = candidate
    if (parent.get("MODE") in {"component-apply", "component-verify"}
            and parent.get("STATUS") == "running" and parent.get("COMPONENT") == record["COMPONENT"]):
        record["PARENT_ATTEMPT_ID"] = parent["ATTEMPT_ID"]
        children = parent.get("CHILD_ATTEMPT_IDS", "").split(",") if parent.get("CHILD_ATTEMPT_IDS") else []
        children.append(record["ATTEMPT_ID"])
        parent["CHILD_ATTEMPT_IDS"] = ",".join(children)
        write_provisioning_attempt(base, parent)
    write_provisioning_attempt(base, record)
    try:
        result = _bootstrap_process(base, cache, mode, backend, drum_source=drum_source,
                                    verify_cpu=verify_cpu, attempt_id=record["ATTEMPT_ID"])
    except BaseException as exc:
        record.update(STATUS="failed" if isinstance(exc, Exception) else "interrupted",
                      STATUS_REASON=str(exc) or type(exc).__name__,
                      EXIT_CODE=getattr(exc, "returncode", "unknown"))
        raise
    else:
        record.update(STATUS="ok", STATUS_REASON="bootstrap_verified", EXIT_CODE=0)
        return result
    finally:
        if mode == "component-main":
            try:
                state = dict(line.split("=", 1) for line in (base / "state/bootstrap.env").read_text(
                    encoding="utf-8", errors="replace").splitlines() if "=" in line)
            except (OSError, UnicodeError):
                state = {}
            if state.get("PROVISIONING_ATTEMPT_ID") == record["ATTEMPT_ID"]:
                record.update(BOOTSTRAP_STATUS=state.get("STATUS", "unknown"),
                              BOOTSTRAP_STATUS_REASON=state.get("STATUS_REASON", ""))
        elif mode in DRUM_INSTALL_MODES.values():
            marker = drum_marker(base, backend)
            if marker:
                record.update(
                    BOOTSTRAP_STATUS=marker.get("STATUS", "unknown"),
                    BOOTSTRAP_STATUS_REASON=marker.get("STATUS_REASON", ""),
                )
                detail_key = "DRUMSEP_ROCM_FAILURE_DETAIL" if backend == "rocm" else "DRUMSEP_FAILURE_DETAIL"
                failure_detail = _sanitize_failure_detail(marker.get(detail_key, ""))
                if failure_detail:
                    record["FAILURE_DETAIL"] = failure_detail
        record.update(FINISHED_UTC=now(), LOG_END_BYTES=log.stat().st_size if log.exists() else 0)
        write_provisioning_attempt(base, record)


def log_failed_check(base, component, backend, verdict, probes):
    """Write down why the final check refuses a component; the installation itself logged no error."""
    consistency = probes.get("dependency_consistency") or {}
    if component in DIRECTML_PLUS_COMPONENTS and probes.get("plus_cuda_error"):
        consistency = {"errors": [*consistency.get("errors", ()), "plus_cuda:" + probes["plus_cuda_error"]]}
    lines = [f"COMPONENT_CHECK={component} backend={backend} state={verdict.get(backend)}"
             f" detail={verdict.get('runtime_details', {}).get(backend, '')}"]
    lines += [f"COMPONENT_CHECK_ERROR={_sanitize_failure_detail(error)}" for error in consistency.get("errors", ())]
    groups = probes.get("drum_dependency_consistency" if component == "drum_separation"
                        else "component_dependency_consistency")
    lines += [f"COMPONENT_CHECK_ERROR={_sanitize_failure_detail(error)}"
              for group in (groups or {}).values()
              for error in group.get("errors", ())]
    try:
        with (base / "logs" / "components.log").open("a", encoding="utf-8") as log:
            log.write("\n".join(lines) + "\n")
    except OSError:
        pass


def _windows_bootstrap_process(base, cache, mode, backend, *, drum_source=None, verify_cpu=False,
                               attempt_id=""):
    env = {**os.environ, "STEMWERK_COMPONENT_MODEL_DIR": str(cache),
           "PYTHONDONTWRITEBYTECODE": "1",
           "STEMWERK_PROVISIONING_ATTEMPT_ID": attempt_id}
    for name in ("PIP_NO_CACHE_DIR", "PYTHONHOME", "PYTHONPATH", "AUDIO_SEPARATOR_MODEL_DIR"):
        env.pop(name, None)
    log = base / "logs" / "components.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    state_name = {"component-main": "bootstrap.env", "ready-to-go-verify": "ready_to_go_verify.env"}.get(
        mode, "components-drum.env")
    # The script appends to its own log file; keeping that file open here would
    # make those appends fail on Windows.
    args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(HERE.parent / bootstrap_script_name()),
            "-RuntimeBase", str(base), "-StateFile", str(base / "state" / state_name),
            "-LogFile", str(log), "-Mode", mode, "-ComponentBackend", backend]
    if drum_source is not None:
        args.extend(("-DrumsepSource", drum_source))
    if verify_cpu:
        args.append("-VerifyDrumsepCpu")
    console = base / "logs" / "components-console.log"
    with console.open("ab") as stream:
        start = stream.tell()
        result = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                                timeout=900 if drum_source else None)
    with console.open("rb") as stream:
        stream.seek(start)
        output = stream.read().decode("utf-8", "replace")
    verdicts = [line.split("=", 1)[1].strip() for line in output.splitlines()
                if line.startswith("STEMWERK_VERDICT=")]
    if result.returncode:
        reason = verdicts[0] if verdicts else None
        if reason is None and mode in DRUM_INSTALL_MODES.values():
            reason = drum_marker(base, backend).get("STATUS_REASON")
        if reason in DRUM_FAILURES:
            raise ValueError(reason)
        failure = ValueError("verify_failed" if drum_source else "runtime_provision_failed")
        failure.returncode = result.returncode
        raise failure
    if drum_source and (not verdicts or verdicts[0] != "ok"):
        raise ValueError("verify_failed")
    if verify_cpu:
        return verdicts[1] if len(verdicts) == 2 else "verify_failed"


def _bootstrap_process(base, cache, mode, backend, *, drum_source=None, verify_cpu=False, attempt_id=""):
    if is_windows():
        return _windows_bootstrap_process(base, cache, mode, backend, drum_source=drum_source,
                                          verify_cpu=verify_cpu, attempt_id=attempt_id)

    wc_root = wheel_cache.cache_root(base)
    env = {**os.environ, "AUDIO_SEPARATOR_MODEL_DIR": str(cache),
           "PYTHONDONTWRITEBYTECODE": "1",
           "STEMWERK_WHEEL_CACHE_DIR": str(wc_root),
           "STEMWERK_PROVISIONING_ATTEMPT_ID": attempt_id}
    env.pop("PIP_NO_CACHE_DIR", None)
    log = base / "logs" / "components.log"
    log.parent.mkdir(exist_ok=True)
    args = ["/bin/bash", str(HERE.parent / "STEMwerk_Bootstrap_Linux.sh"),
            "--runtime-base", str(base), "--state-file", str(base / ("state/bootstrap.env" if mode == "component-main" else "state/components-drum.env")),
            "--log-file", str(log), "--mode", mode, "--component-backend", backend]
    if drum_source is not None:
        args.extend(("--drumsep-source", drum_source))
    if verify_cpu:
        args.append("--verify-drumsep-cpu")
    if backend == "rocm" or drum_source == "rocm":
        hardware = detected_amd()
        runtime = rocm_runtime_for_host(hardware)
        if runtime and not any(is_rocm_qualified_adapter(row) for row in hardware):
            args.extend(("--rocm-runtime", runtime))
            env["STEMWERK_ROCM_VERIFY_GFX"] = rocm_verification_override(hardware)
    if backend == "cuda" and cuda_profile_for_host(detected_cuda()) is CUDA_PROFILE_CU126:
        args.extend(("--cuda-profile", "cu126"))
    with log.open("a", encoding="utf-8") as f:
        result = subprocess.run(args, env=env, stdout=subprocess.PIPE if drum_source else f,
                                stderr=f, text=True, timeout=120 if drum_source else None)
    verdicts = result.stdout.splitlines() if drum_source else []
    if result.returncode:
        if drum_source is not None:
            reason = verdicts[0] if verdicts else None
        elif mode in DRUM_INSTALL_MODES.values():
            reason = drum_marker(base, backend).get("STATUS_REASON")
        else:
            reason = read_attempt(base / "state/bootstrap.env").get("STATUS_REASON")
            if reason != GPU_CHECK_FAILED:
                reason = None
        if reason in DRUM_FAILURES or reason == GPU_CHECK_FAILED:
            raise ValueError(reason)
        failure = ValueError("runtime_provision_failed")
        failure.returncode = result.returncode
        raise failure
    if drum_source and (not verdicts or verdicts[0] != "ok"):
        raise ValueError("verify_failed")
    if verify_cpu:
        return verdicts[1] if len(verdicts) == 2 else "verify_failed"


COMPONENT_RUNTIME_PROBES = {
    "normal_stems": ("main",),
    "vocals_hq": ("main", "viperx"),
    "vocal_dereverb": ("main", "viperx", "foxjoy"),
}


def component_backend(readiness_map, cid, backend):
    """The backend a component is verified on when the installation uses ``backend``."""
    return readiness_map.get(cid, {}).get("backend_map", {}).get(backend, backend)


def component_runtime_ready(cid, backend, probes):
    return all(probes.get(name, {}).get(backend) for name in COMPONENT_RUNTIME_PROBES[cid])


def ensure_runtime(cid, base, cache, backend, probes, emit, *, permit=None, verify_backend=None):
    if cid in COMPONENT_RUNTIME_PROBES and not component_runtime_ready(cid, verify_backend or backend, probes):
        if permit:
            permit(cid, "component-main", backend, venv_python(base / ".venv").is_file())
        emit({"event": "stage", "stage": "runtime_install", "component": cid, "backend": backend})
        emit({"event": "runtime", "component": cid, "backend": backend})
        bootstrap(base, cache, "component-main", backend)


CPU_AUXILIARY_SOURCES = ("rocm", "directml")


_UNRECOVERABLE_DRUM_VERIFY_REASONS = frozenset({
    "model_missing",
    "model_integrity_failed",
    "model_load_failed",
})
# Most severe first: an integrity failure outranks a load failure or a missing model.
_DRUM_TERMINAL_PRECEDENCE = ("model_integrity_failed", "model_load_failed", "model_missing")


def existing_drum_sources(base, backend):
    sources = ("cpu", "rocm", "cuda", "directml") if backend == "cpu" else (backend,)
    return [source for source in sources if drum_python(base, source).is_file()]


def _successful_drum_receipt(base, source, backend, identity, verification_mode, *, stable=True):
    probes = runtime_probes(base, platform.system())
    dependency = probes.get("drum_dependency_consistency", {}).get(source, {})
    receipt = {
        "status": "ok",
        "source": source,
        "identity": drum_v2.bind_receipt(identity, source, backend, verification_mode) if stable else identity,
        "dependency_contract": dependency.get("dependency_contract", "drumsep-mdxc"),
        "verified_backend": backend,
        "verification_mode": verification_mode,
    }
    if stable:
        receipt["identity_version"] = 2
    if verification_mode == "auxiliary_cpu":
        receipt["reason"] = None
    return receipt


def audited_drum_identity(base, cache, source):
    """Compute stable v2 runtime identity; Phase 07 package-manifest audit is not gated in D3."""
    before = drum_identity(base, cache, source, stable=True)
    if not before:
        raise ValueError("runtime_identity_unavailable")
    return before


def drum_receipt_identity(base, cache, source, *, existing=None):
    """Return (identity, is_stable). Falls back to legacy v1 only on unsupported FS and non-v2 state."""
    if not sys.platform.startswith("linux"):
        # Stable v2 identities use Linux filesystem identifiers.
        return drum_identity(base, cache, source), False
    try:
        return audited_drum_identity(base, cache, source), True
    except drum_v2.UnsupportedFilesystemError as exc:
        if isinstance(existing, dict) and "identity_version" in existing:
            raise ValueError("runtime_identity_unavailable") from exc
        legacy = drum_identity(base, cache, source)
        if not legacy:
            raise ValueError("runtime_identity_unavailable") from exc
        return legacy, False


def ensure_drum_runtime(base, cache, backend, receipts, emit, *, verify_only, permit=None):
    existing = existing_drum_sources(base, backend)
    mode = DRUM_INSTALL_MODES[backend]
    prior_receipt = receipts.get(backend)
    if not existing:
        if verify_only:
            raise ValueError("drum_runtime_missing")
        if permit:
            permit("drum_separation", mode, backend, False, "drum_runtime_missing")
        emit({"event": "stage", "stage": "runtime_install", "component": "drum_separation", "backend": backend})
        emit({"event": "runtime", "component": "drum_separation", "backend": backend})
        bootstrap(base, cache, mode, backend)
        identity, is_stable = drum_receipt_identity(base, cache, backend, existing=prior_receipt)
        receipts[backend] = _successful_drum_receipt(base, backend, backend, identity, "primary", stable=is_stable)
        if backend == "cuda":
            _verify_cuda_drum_cpu(base, cache, receipts, identity, emit, stable=is_stable)
        return

    emit({"event": "stage", "stage": "verify", "component": "drum_separation", "backend": backend})
    # Every existing runtime source is verified and recorded, as is the
    # auxiliary CPU check of a ROCm runtime. A terminal model verdict from any
    # of them decides the request: no other success or repairable verdict can
    # turn it into readiness or authorize repair.
    per_source = {}
    failures = []
    healthy = []
    verify_cpu = backend in CPU_AUXILIARY_SOURCES and not drum_python(base, "cpu").exists()
    for source in existing:
        identity, is_stable = drum_receipt_identity(base, cache, source, existing=prior_receipt)
        try:
            cpu_reason = bootstrap(base, cache, "drumsep-verify-only", backend, drum_source=source,
                                   verify_cpu=verify_cpu)
            if identity is None or identity != drum_identity(base, cache, source, stable=is_stable):
                raise ValueError("runtime_changed")
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else (
                "probe_timeout" if isinstance(exc, subprocess.TimeoutExpired) else "io_error")
            per_source[source] = {"status": "failed", "reason": reason}
            failures.append({"status": "failed", "source": source, "identity": identity, "reason": reason})
            continue
        per_source[source] = {"status": "ok"}
        healthy.append((source, identity, cpu_reason, is_stable))

    terminal = [f for f in failures if f["reason"] in _UNRECOVERABLE_DRUM_VERIFY_REASONS]
    if healthy and not terminal:
        source, identity, cpu_reason, is_stable = healthy[0]
        receipts[backend] = {
            **_successful_drum_receipt(base, source, backend, identity, "primary", stable=is_stable),
            "sources": per_source,
        }
        if verify_cpu:
            _record_auxiliary_cpu(base, receipts, source, identity, cpu_reason, emit, stable=is_stable)
        if backend == "cuda":
            _verify_cuda_drum_cpu(base, cache, receipts, identity, emit, stable=is_stable)
        return
    if terminal:
        decisive = min(terminal, key=lambda f: _DRUM_TERMINAL_PRECEDENCE.index(f["reason"]))
        receipts[backend] = {**decisive, "terminal": True, "sources": per_source}
        raise ValueError(decisive["reason"])
    receipts[backend] = {**failures[-1], "sources": per_source}
    last_reason = receipts[backend]["reason"]
    if verify_only:
        raise ValueError(last_reason)

    if permit:
        permit("drum_separation", mode, backend, True, last_reason)
    emit({"event": "stage", "stage": "runtime_install", "component": "drum_separation", "backend": backend})
    emit({"event": "runtime", "component": "drum_separation", "backend": backend})
    try:
        bootstrap(base, cache, mode, backend)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else (
            "probe_timeout" if isinstance(exc, subprocess.TimeoutExpired) else "io_error")
        receipts[backend] = {
            "status": "failed",
            "source": backend,
            "identity": drum_identity(base, cache, backend),
            "reason": reason,
        }
        raise ValueError(reason) from exc

    identity, is_stable = drum_receipt_identity(base, cache, backend, existing=prior_receipt)
    receipts[backend] = _successful_drum_receipt(base, backend, backend, identity, "primary", stable=is_stable)
    if backend in CPU_AUXILIARY_SOURCES and not drum_python(base, "cpu").exists():
        try:
            # A CPU-backend verify of the GPU source succeeds only on an "ok" verdict.
            bootstrap(base, cache, "drumsep-verify-only", "cpu", drum_source=backend, verify_cpu=False)
            cpu_reason = "ok"
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            cpu_reason = str(exc) if isinstance(exc, ValueError) else (
                "probe_timeout" if isinstance(exc, subprocess.TimeoutExpired) else "io_error")
        _record_auxiliary_cpu(base, receipts, backend, identity, cpu_reason, emit, stable=is_stable)
    if backend == "cuda":
        _verify_cuda_drum_cpu(base, cache, receipts, identity, emit, stable=is_stable)


def _verify_cuda_drum_cpu(base, cache, receipts, identity, emit, *, stable=True):
    # Keep an independently verified CPU or ROCm CPU auxiliary receipt.
    receipt = receipts.get("cpu", {})
    source = receipt.get("source")
    if (source in ("cpu", "rocm") and receipt.get("status") == "ok"
            and verified_drum_source(base, cache, {"drum_verification": receipts}, "cpu")[0] == source):
        return
    if not stable and isinstance(receipt, dict) and "identity_version" in receipt:
        raise ValueError("runtime_identity_unavailable")
    try:
        bootstrap(base, cache, "drumsep-verify-only", "cpu", drum_source="cuda")
        reason = "ok"
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else (
            "probe_timeout" if isinstance(exc, subprocess.TimeoutExpired) else "io_error")
    if reason == "ok" and identity != drum_identity(base, cache, "cuda", stable=stable):
        raise ValueError("runtime_changed")
    _record_auxiliary_cpu(base, receipts, "cuda", identity, reason, emit, stable=stable)


def _record_auxiliary_cpu(base, receipts, source, identity, cpu_reason, emit, *, stable=True):
    # A repairable auxiliary CPU verdict leaves the ROCm component usable and
    # is reported; a terminal one fails the whole component transaction.
    if cpu_reason == "ok":
        if not stable and isinstance(receipts.get("cpu"), dict) and "identity_version" in receipts["cpu"]:
            raise ValueError("runtime_identity_unavailable")
        receipts["cpu"] = _successful_drum_receipt(base, source, "cpu", identity, "auxiliary_cpu", stable=stable)
        return
    receipts["cpu"] = {"status": "failed", "source": source, "identity": identity, "reason": cpu_reason}
    if cpu_reason in _UNRECOVERABLE_DRUM_VERIFY_REASONS:
        receipts["cpu"]["terminal"] = True
        raise ValueError(cpu_reason)
    emit({"event": "backend_unverified", "component": "drum_separation", "backend": "cpu", "reason": cpu_reason})


def retire_assets(cache, names):
    # Remove only verified Setup-owned model files left with zero owners.
    for name in sorted(names):
        (cache / name).unlink(missing_ok=True)
    if names:
        provision._fsync_dir(str(cache))


class ReplanRequired(ValueError):
    def __init__(self, cause, component=None, verification_reason=None):
        super().__init__("replan_required")
        self.details = {"cause": cause}
        if component:
            self.details["component"] = component
        if verification_reason:
            self.details["verification_reason"] = verification_reason


class SetupCancelled(Exception):
    """The person running Setup asked to stop; finished components stay."""


def cancel_requested(env=None):
    path = (os.environ if env is None else env).get("STEMWERK_CANCEL_FILE")
    return bool(path) and os.path.exists(path)


def runtime_operation(mode, backend, exists):
    return {"mode": mode, "backend": backend, "action": "repair" if exists else "install"}


@contextlib.contextmanager
def setup_lock(base):
    """Exclusive per-runtime lock that cannot survive the holding process."""
    base.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        key = os.path.normcase(os.path.abspath(base)).encode("utf-8", "surrogatepass")
        handle = kernel32.CreateMutexW(None, False, "Local\\STEMwerkSetup-" + hashlib.sha256(key).hexdigest())
        if not handle:
            raise ValueError("unsafe_setup_path")
        try:
            # WAIT_OBJECT_0, or WAIT_ABANDONED after an interrupted holder.
            if kernel32.WaitForSingleObject(handle, 0) not in (0x0, 0x80):
                raise ValueError("operation_in_progress")
            try:
                yield
            finally:
                kernel32.ReleaseMutex(handle)
        finally:
            kernel32.CloseHandle(handle)
        return
    import fcntl
    # Lock on the runtime directory itself; no lock file survives interruptions.
    directory = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("operation_in_progress") from exc
        yield
    finally:
        os.close(directory)


def detected_hardware(system, machine, probes):
    if is_apple_silicon(system, machine):
        return detected_apple_mps(probes, system, machine)
    if is_macos(system):
        return []
    if is_windows(system):
        return detected_windows()
    return detected_amd() + detected_cuda()


def bootstrap_macos(base, backend, emit):
    script = HERE.parent / "STEMwerk_Bootstrap_macOS.sh"
    if not script.is_file():
        raise ValueError("bootstrap_missing")
    (base / "state").mkdir(parents=True, exist_ok=True)
    (base / "logs").mkdir(parents=True, exist_ok=True)
    emit({"event": "stage", "stage": "runtime_install", "component": "normal_stems", "backend": backend})
    emit({"event": "runtime", "component": "normal_stems", "backend": backend})
    result = subprocess.run(
        [
            "sh",
            str(script),
            "--runtime-base", str(base),
            "--state-file", str(base / "state/bootstrap.env"),
            "--log-file", str(base / "logs/components.log"),
            "--mode", "repair",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        # Two causes that only the user can solve get their own message.
        outcome = read_attempt(base / "state/bootstrap.env")
        if outcome.get("STATUS") == "missing_ffmpeg":
            raise ValueError("ffmpeg_missing")
        if outcome.get("STATUS_REASON") == "macos_version_unsupported":
            raise ValueError("macos_version_unsupported")
        raise ValueError("runtime_provision_failed")


def planned_operations(base, plan, before, state, backend, probes, ready, *, verify_only, drum_runtime="cpu",
                       system="Linux", machine=None):
    operations = {"runtime": {}, "models": {}, "remove_components": [], "remove_assets": []}
    if verify_only:
        return operations
    if is_macos(system):
        exists = venv_python(base / ".venv").is_file()
        needs_runtime = any(
            (not probes.get("drum_sources", {}).get(backend))
            if cid == "drum_separation"
            else (not component_runtime_ready(cid, backend, probes))
            for cid in plan["components"]
        )
        if not exists or needs_runtime:
            operations["runtime"]["normal_stems"] = runtime_operation("macos-bootstrap", backend, exists)
    else:
        runtime = operations["runtime"]
        for cid in COMPONENT_RUNTIME_PROBES:
            if cid in plan["components"] and not component_runtime_ready(
                    cid, component_backend(ready, cid, backend), probes):
                runtime[cid] = runtime_operation("component-main", backend, venv_python(base / ".venv").is_file())
        if "drum_separation" in plan["components"]:
            target = drum_target(backend, drum_runtime)
            existing = existing_drum_sources(base, target)
            verdict = ready["drum_separation"]
            reason = verdict.get("runtime_details", {}).get(target)
            if not existing or (verdict[target] in {"not_installed", "runtime_unverified", "backend_unverified"}
                                and reason not in _UNRECOVERABLE_DRUM_VERIFY_REASONS):
                mode = DRUM_INSTALL_MODES[target]
                runtime["drum_separation"] = runtime_operation(mode, target, bool(existing))
    operations["models"] = {
        name: {key: asset[key] for key in ("source", "state", "size", "sha256")}
        for name, asset in plan["assets"].items() if asset["state"] != "ok"
    }
    operations["remove_components"] = sorted(set(state["selected"]) - set(plan["components"]))
    operations["remove_assets"] = sorted(removable(before, plan, set(state.get("owned", []))))
    return operations


# The runtime is there, only its check is missing or out of date.
_UNCHECKED_DRUM_REASONS = frozenset({
    "receipt_missing", "runtime_changed", "drumsep_dependency_legacy_unverified", PROBE_TIMEOUT_REASON,
})


def checked_before_repair(base, operations, readiness_map, probes, target):
    """Components with a planned repair that has no known cause.

    Apply checks the existing DrumSep runtime first and repairs it only when
    that check fails. The person has to read that, not "repair".
    """
    if operations["runtime"].get("drum_separation", {}).get("action") != "repair":
        return []
    row = readiness_map["drum_separation"]
    dependencies = probes.get("drum_dependency_consistency") or {}
    if (row.get("verification_failed")
            or (row.get("runtime_details") or {}).get(target) not in _UNCHECKED_DRUM_REASONS
            or any((dependencies.get(source) or {}).get("ok") is False
                   for source in existing_drum_sources(base, target))):
        return []
    return ["drum_separation"]


def plan_identity(base, cache, system, machine, components, requested, effective, operations, *, verify_only,
                  drum_runtime="saved"):
    # This is a digest of the displayed operation set, not a credential. The
    # caller still confirms that plan explicitly. Estimates and free space may
    # fluctuate without changing the operations that were authorized.
    scope = ["component-plan-v1", str(base), str(cache), system, machine, components, requested, effective,
             verify_only, wheel_cache.is_offline_env(), str(wheel_cache.cache_root(base)), operations]
    if drum_runtime != "saved":
        # An explicit DrumSep runtime choice is recorded by Apply, so it is part of the authorization.
        scope.append(["drum-runtime", drum_runtime])
    return hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def apply_selection(base, cache, plan, system, machine, backend, source, emit, *,
                    verify_only=False, plan_only=False, plan_id=None, drum_runtime="saved"):
    verify_only = verify_only or plan_only
    macos = is_macos(system)
    windows = is_windows(system)
    if system != "Linux" and not windows and not macos:
        raise ValueError("platform_provision_unavailable")
    if provision.processing_downloads_disabled(os.environ):
        raise ValueError("blocked_processing_context")
    managed = (base, base / "state", base / "logs", base / "wheelcache", cache, base / STATE_NAME,
               base / "state" / STATE_NAME, base / ".venv", *(base / name for name in DRUM_VENVS.values()),
               *(drum_marker_path(base, name) for name in DRUM_VENVS))
    if is_link(base):
        raise ValueError("unsafe_setup_path")
    with setup_lock(base):
        if any(is_link(path) for path in managed):
            raise ValueError("unsafe_setup_path")
        emit({"event": "stage", "stage": "hardware_detect"})
        probes = runtime_probes(base, system, machine) if macos else None
        hardware = detected_hardware(system, machine, probes)
        requested_backend = backend
        effective_backend = resolve_backend(backend, system, hardware, machine=machine)
        if ((effective_backend == "cuda" and not windows
                and not any(is_cuda_qualified_adapter(row) for row in hardware))
                or (windows and effective_backend in ("cuda", "directml")
                    and windows_backend(hardware) != effective_backend)
                or (effective_backend == "rocm" and rocm_runtime_for_host(hardware) is None)
                or (effective_backend == "mps" and not any(is_apple_mps_qualified_adapter(row) for row in hardware))):
            if plan_id is not None:
                raise ReplanRequired("backend_changed")
            raise ValueError("backend_unverified")
        check_drum_runtime_request(drum_runtime, effective_backend)
        state = load_state(base, cache, system, machine)
        drum_preference = drum_runtime_preference(state, drum_runtime, system, hardware)
        drum_backend = effective_backend if macos else drum_target(effective_backend, drum_preference)
        emit({"event": "stage", "stage": "resolve"})
        before = make_plan(state["selected"], cache, system, machine)
        emit({"event": "stage", "stage": "model_check"})
        plan = make_plan(plan["components"], cache, system, machine, local_source=source)
        if not verify_only and (plan["free_model_bytes"] is None or plan["free_model_bytes"] < plan["model_space_peak_bytes"]):
            raise ValueError("insufficient_space")
        emit({"event": "stage", "stage": "runtime_check", "backend": effective_backend})
        if probes is None:
            probes = runtime_probes(base, system, machine)
        current = readiness(plan, probes, base, hardware, cache=cache, state=state, drum_runtime=drum_preference)
        operations = planned_operations(base, plan, before, state, effective_backend, probes, current,
                                        verify_only=verify_only, drum_runtime=drum_preference,
                                        system=system, machine=machine)
        if plan_id is not None and plan_id != plan_identity(
            base, cache, system, machine, plan["components"], requested_backend, effective_backend,
            operations, verify_only=verify_only, drum_runtime=drum_runtime,
        ):
            raise ReplanRequired("plan_changed")
        if plan_only:
            if not can_verify_drum_only(plan, state, current, effective_backend, drum_preference):
                raise ValueError("verify_plan_changed")

        def permit_runtime(cid, mode, target, exists, reason=None):
            if operations["runtime"].get(cid) != runtime_operation(mode, target, exists):
                raise ReplanRequired("runtime_repair" if exists else "runtime_install", cid, reason)

        (base / "state").mkdir(exist_ok=True)
        preverified_drum = None
        drum_precheck_error = None
        if (not macos and plan_id is not None and not verify_only and "drum_separation" in plan["components"]
                and "drum_separation" not in operations["runtime"] and current["drum_separation"]["models_ready"]):
            # Resolve unplanned repair before any model publication or removal.
            target = drum_backend
            preverified_drum = dict(state.get("drum_verification", {}))
            for key in (("cpu", target) if target in CPU_AUXILIARY_SOURCES else (target,)):
                preverified_drum.pop(key, None)
            try:
                ensure_drum_runtime(base, cache, target, preverified_drum, emit,
                                    verify_only=False, permit=permit_runtime)
            except ReplanRequired as exc:
                if reason := exc.details.get("verification_reason"):
                    failures = dict(state.get("component_verification", {}))
                    failures["drum_separation"] = {"status": "failed", "backend": target, "reason": reason}
                    save_state(base, {**state, "component_verification": failures})
                raise
            except (ValueError, OSError) as exc:
                # Publish a terminal verifier failure through the usual receipt
                # path without rerunning the verifier.
                drum_precheck_error = exc
        errors = {}
        # Keep previous intent until a component passes verification. New
        # successful components are published even when an optional one fails.
        selected = set(state["selected"])
        owned = set(state["owned"])
        targets = ["drum_separation"] if plan_only else plan["components"]
        component_targets = {cid: component_backend(current, cid, effective_backend) for cid in targets}
        def report_unless_cancelled(event):
            # Only used before a component's runtime is touched, so stopping
            # here leaves every installed component as it was.
            if cancel_requested():
                raise SetupCancelled()
            emit(event)

        for position, cid in enumerate(targets, 1):
            if cancel_requested():
                raise SetupCancelled()
            emit({"event": "component_start", "component": cid, "index": position, "count": len(targets)})
            before_component = state
            target_backend = drum_backend if cid == "drum_separation" else component_targets[cid]
            attempt = new_provisioning_attempt(base, "component-verify" if verify_only else "component-apply", target_backend, cid)
            write_provisioning_attempt(base, attempt)
            try:
                if cid == "drum_separation":
                    receipts = dict(state.get("drum_verification", {}))
                    attempted = (("cpu", target_backend) if target_backend in CPU_AUXILIARY_SOURCES
                                 else (target_backend,))
                    for target in attempted:
                        receipts.pop(target, None)
                    state = {**state, "drum_verification": receipts}
                    save_state(base, state)
                emit({"event": "stage", "stage": "model_check", "component": cid})
                if macos and not verify_only:
                    runtime_missing = (
                        not probes.get("drum_sources", {}).get(target_backend)
                        if cid == "drum_separation"
                        else not component_runtime_ready(cid, target_backend, probes)
                    )
                    if runtime_missing:
                        exists = venv_python(base / ".venv").is_file()
                        permit_runtime("normal_stems", "macos-bootstrap", target_backend, exists)
                        mps_assumed = probes.get("mps_assumed")
                        bootstrap_macos(base, target_backend, emit)
                        probes = runtime_probes(base, system, machine)
                        if (mps_assumed and requested_backend == "auto" and target_backend == "mps"
                                and not probes.get("mps_available") and (probes.get("main") or {}).get("cpu")):
                            # PyTorch cannot use the graphics here after all: the person confirms the CPU plan.
                            raise ReplanRequired("plan_changed")
                        still_missing = (
                            not probes.get("drum_sources", {}).get(target_backend)
                            if cid == "drum_separation"
                            else not component_runtime_ready(cid, target_backend, probes)
                        )
                        if still_missing:
                            raise ValueError("runtime_unverified" if target_backend == "cpu" else "backend_unverified")
                if verify_only:
                    for asset in plan["assets"].values():
                        if cid in asset["owners"] and asset["state"] != "ok":
                            raise ValueError("model_missing" if asset["state"] == "missing" else "model_integrity_failed")
                else:
                    verify_models(plan, cache, cid, source, report_unless_cancelled, owned, operations["models"])
                if cid == "drum_separation":
                    if macos:
                        emit({"event": "stage", "stage": "verify", "component": cid, "backend": target_backend})
                        if not probes.get("drum_sources", {}).get(target_backend):
                            raise ValueError("runtime_unverified")
                        # One runtime serves the CPU and MPS, and the probe has just tried both.
                        for name in ("cpu", "mps"):
                            if probes["drum_sources"].get(name):
                                receipts[name] = {"status": "ok", "source": name, "verified_backend": name}
                        state = {**state, "drum_verification": receipts}
                    elif preverified_drum is None:
                        ensure_drum_runtime(base, cache, target_backend, receipts, emit,
                                            verify_only=verify_only, permit=permit_runtime)
                    else:
                        receipts.update(preverified_drum)
                        if drum_precheck_error:
                            raise drum_precheck_error
                    if not macos and target_backend in CPU_AUXILIARY_SOURCES and "cpu" not in receipts:
                        try:
                            ensure_drum_runtime(base, cache, "cpu", receipts, emit, verify_only=True)
                        except ValueError as exc:
                            if str(exc) in _UNRECOVERABLE_DRUM_VERIFY_REASONS:
                                raise
                            emit({"event": "backend_unverified", "component": cid, "backend": "cpu", "reason": str(exc)})
                else:
                    if not verify_only and not macos:
                        ensure_runtime(cid, base, cache, effective_backend, probes, emit, permit=permit_runtime,
                                       verify_backend=target_backend)
                    emit({"event": "stage", "stage": "verify", "component": cid, "backend": target_backend})
                if cid in COMPONENT_RUNTIME_PROBES or cid == "drum_separation":
                    probes = runtime_probes(base, system, machine)
                current = make_plan([cid], cache, system, machine)
                # Ignore prior stale failure for cid itself when evaluating its fresh verification attempt.
                fresh_ver = {k: v for k, v in state.get("component_verification", {}).items() if k != cid}
                check_state = {**state, "component_verification": fresh_ver}
                verdict = readiness(current, probes, base, hardware, cache=cache, state=check_state,
                                    drum_runtime=drum_preference)[cid]
                if verdict[target_backend] != "ready":
                    log_failed_check(base, cid, target_backend, verdict, probes)
                    raise ValueError("verification_failed")
                asset_stamps = {}
                for asset in current["assets"].values():
                    if cid in asset["owners"]:
                        try:
                            st = (cache / asset["file"]).stat()
                            asset_stamps[asset["file"]] = [st.st_size, st.st_mtime_ns]
                        except OSError:
                            pass
                comp_ver = dict(state.get("component_verification", {}))
                comp_ver[cid] = {"status": "ok", "backend": target_backend, "asset_stamps": asset_stamps}
                state = {**state, "component_verification": comp_ver}
                selected.add(cid)
                if cid == "drum_separation":
                    # Record the explicit choice together with the verified DrumSep runtime,
                    # including verify-only Apply.
                    state = record_drum_runtime_choice(state, drum_runtime)
                if verify_only and cid == "drum_separation":
                    state = {**state, "ambiguous": [name for name in state.get("ambiguous", []) if name != cid]}
            except SetupCancelled:
                save_state(base, before_component)
                attempt.update(STATUS="failed", STATUS_REASON="cancelled", EXIT_CODE=2,
                               FINISHED_UTC=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
                write_provisioning_attempt(base, attempt)
                raise
            except ReplanRequired:
                # A guard denial is a transaction result, not a component failure
                # that can be reconciled by continuing other mutations.
                attempt.update(STATUS="failed", STATUS_REASON="replan_required", EXIT_CODE=2,
                               FINISHED_UTC=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
                write_provisioning_attempt(base, attempt)
                raise
            except (ValueError, OSError) as exc:
                errors[cid] = str(exc) if isinstance(exc, ValueError) else "io_error"
                comp_ver = dict(state.get("component_verification", {}))
                entry = {"status": "failed", "backend": target_backend, "reason": errors[cid]}
                if cid == "drum_separation":
                    marker = drum_marker(base, target_backend)
                    detail_key = "DRUMSEP_ROCM_FAILURE_DETAIL" if target_backend == "rocm" else "DRUMSEP_FAILURE_DETAIL"
                    detail = _sanitize_failure_detail(marker.get(detail_key, ""))
                    if detail:
                        entry["detail"] = detail
                comp_ver[cid] = entry
                state = {**state, "component_verification": comp_ver}
                if cid == "drum_separation":
                    for target in attempted:
                        if receipts.get(target, {}).get("status") == "ok":
                            receipts.pop(target)
            state = {**state, "selected": sorted(selected), "owned": sorted(owned)}
            save_state(base, state)
            # Include model-only failures and the component's final verification,
            # not just failures that reached the runtime bootstrap subprocess.
            retained = read_attempt(base / "state/provisioning_attempts" / (attempt["ATTEMPT_ID"] + ".env"))
            if retained.get("CHILD_ATTEMPT_IDS"):
                attempt["CHILD_ATTEMPT_IDS"] = retained["CHILD_ATTEMPT_IDS"]
                attempt["CHILD_ATTEMPT_ID"] = retained["CHILD_ATTEMPT_IDS"].split(",")[-1]
                child = read_attempt(base / "state/provisioning_attempts" / (attempt["CHILD_ATTEMPT_ID"] + ".env"))
                for key in ("BOOTSTRAP_STATUS", "BOOTSTRAP_STATUS_REASON", "FAILURE_DETAIL"):
                    if key in child:
                        attempt[key] = child[key]
            log = base / "logs/components.log"
            attempt.update(STATUS="failed" if cid in errors else "ok", STATUS_REASON=errors.get(cid, "component_verified"),
                           EXIT_CODE=1 if cid in errors else 0,
                           FINISHED_UTC=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                           LOG_END_BYTES=log.stat().st_size if log.exists() else 0)
            write_provisioning_attempt(base, attempt)
            if cid not in errors:
                emit({"event": "component_ready", "component": cid, "backend": target_backend})
            elif cid == "normal_stems":
                break
        if not errors and not verify_only:
            emit({"event": "stage", "stage": "finalize"})
            removed_cids = set(state.get("selected", [])) - set(plan["components"])
            selected.intersection_update(plan["components"])
            retired = removable(before, plan, owned)
            retired = {name for name in retired if asset_status(cache / name, before["assets"][name]) == "ok"}
            if not (removed_cids.issubset(operations["remove_components"])
                    and retired.issubset(operations["remove_assets"])):
                raise ReplanRequired("removals_changed")
            comp_ver = dict(state.get("component_verification", {}))
            for removed_cid in removed_cids:
                comp_ver.pop(removed_cid, None)
            # Publish intent before retirement. A crash leaves extra verified
            # files in the cache rather than a selected component missing files.
            state = {
                **state,
                "selected": sorted(selected),
                "owned": sorted(owned - retired),
                "ambiguous": [],
                "component_verification": comp_ver,
                "backend_mode": requested_backend,
                "backend": effective_backend,
            }
            if "drum_separation" not in selected:
                state.pop("drum_verification", None)
                state.pop("drum_runtime", None)
            save_state(base, state)
            retire_assets(cache, retired)
            supersede_unselected_attempts(base, selected, effective_backend)
        if windows and not plan_only:
            refresh_windows_ready_state(base, cache, effective_backend)
        return errors


def refresh_windows_ready_state(base, cache, backend):
    """Republish the Windows readiness snapshot that older REAPER screens read."""
    try:
        bootstrap(base, cache, "ready-to-go-verify", backend)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        pass  # Diagnostic only: component receipts remain authoritative.


def can_verify_drum_only(plan, state, readiness_map, backend, drum_runtime="cpu"):
    target = drum_target(backend, drum_runtime)
    drum_row = readiness_map.get("drum_separation", {})
    detail = (drum_row.get("runtime_details") or {}).get(target, "")
    if drum_row.get("verification_failed") or (detail and detail not in {"receipt_missing", "runtime_changed", PROBE_TIMEOUT_REASON}):
        return False
    return (
        set(plan["components"]) == set(state["selected"])
        and "drum_separation" in plan["components"]
        and plan["model_bytes"] == 0
        and drum_row.get(target) in {"runtime_unverified", "backend_unverified"}
        and all(readiness_map.get(cid, {}).get(component_backend(readiness_map, cid, backend)) == "ready"
                for cid in plan["components"] if cid != "drum_separation")
    )


def compute_storage_estimate(base, plan, readiness_map, wc_summary, effective_backend, *,
                             verify_only=False, operations=None, drum_runtime="cpu"):
    main_state = readiness_map.get("normal_stems", {}).get(effective_backend)
    drum_state = readiness_map.get("drum_separation", {}).get(drum_target(effective_backend, drum_runtime))
    main_needed = ("normal_stems" in plan["components"]) and main_state in {"not_installed", "runtime_unverified", "backend_unverified"}
    drum_needed = ("drum_separation" in plan["components"]) and drum_state in {"not_installed", "runtime_unverified", "backend_unverified"}
    runtime_needed = bool(main_needed or drum_needed) and not verify_only
    if operations is not None:
        runtime_needed = bool(operations["runtime"])
    wc_status = wc_summary.get("estimate_status")
    wc_integrity_verified = bool(wc_summary.get("integrity_verified", False))
    wc_bytes = None if wc_status == "unknown" else wc_summary["cached_bytes"]
    torch_wc_bytes = None if wc_status == "unknown" else wc_summary["torch_cached_bytes"]
    return {
        "model_download_bytes": plan["download_bytes"],
        "model_local_bytes": plan["local_bytes"],
        # Repairs quarantine invalid files, so plan for the full new model
        # bytes without assuming a reduction in occupied disk space.
        "model_storage_delta_bytes": plan["model_bytes"],
        "cached_wheel_bytes": wc_bytes,
        "cached_wheel_bytes_estimated": wc_bytes is not None and not wc_integrity_verified,
        "cached_wheel_integrity_verified": wc_integrity_verified,
        "cached_wheel_verified_bytes": wc_summary.get("integrity_verified_bytes", 0),
        "cached_wheel_status": wc_status or ("verified" if wc_integrity_verified else "estimated"),
        "reused_torch_wheel_bytes": torch_wc_bytes,
        "runtime_needed": runtime_needed,
        "runtime_download_bytes": None if runtime_needed else 0,
        "runtime_download_unknown": runtime_needed,
        "peak_temp_bytes": plan["model_space_peak_bytes"],
        "verification_scratch_bytes": None if verify_only else 0,
        "runtime_installed_delta_bytes": None if runtime_needed else 0,
        "free_bytes": plan["free_model_bytes"],
    }


def _initial_preferred_backend(state, probes, base, supported_backends):
    saved_mode = state.get("backend_mode")
    if saved_mode in supported_backends:
        return saved_mode
    if probes.get("main", {}).get("cuda") and "cuda" in supported_backends:
        return "cuda"
    if probes.get("main", {}).get("directml") and "directml" in supported_backends:
        return "directml"
    if probes.get("main", {}).get("rocm") and "rocm" in supported_backends:
        return "rocm"
    if probes.get("main", {}).get("mps") and "mps" in supported_backends:
        return "mps"
    if venv_python(base / ".venv").is_file() and probes.get("main", {}).get("cpu") and not probes.get("main", {}).get("rocm"):
        return "cpu"
    return "auto" if "auto" in supported_backends else "cpu"


@contextlib.contextmanager
def hidden_child_windows():
    """Keep programs started from a job without a console from opening their own window.

    REAPER starts the job with pythonw.exe, so Windows would give every console
    child (PowerShell, ffmpeg, a probe interpreter) a new visible one.
    """
    if os.name != "nt":
        yield
        return
    original = subprocess.Popen

    class HiddenPopen(original):
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = HiddenPopen
    try:
        yield
    finally:
        subprocess.Popen = original


def run_job(prefix, argv):
    """Write one read-only run's events, errors, process id and exit code to files.

    The Windows REAPER host starts this helper without a shell, so it cannot
    redirect output itself. REAPER installs nothing there, so only inspect and
    plan are accepted.
    """
    code = 2
    with open(prefix + ".events", "w", encoding="utf-8", newline="\n") as events, \
            open(prefix + ".errors", "w", encoding="utf-8", newline="\n") as errors:
        Path(prefix + ".pid").write_text(str(os.getpid()), encoding="ascii")
        with contextlib.redirect_stdout(events), contextlib.redirect_stderr(errors), hidden_child_windows():
            try:
                if argv[:1] not in (["inspect"], ["plan"]):
                    print("job mode is read-only", file=sys.stderr)
                else:
                    code = main(argv)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
            except Exception:
                traceback.print_exc()
                code = 1
    Path(prefix + ".done").write_text(str(code), encoding="ascii")
    return code


def log_unexpected_stop(base, action, exc):
    """Setup can stop before any component has a receipt; without this line the log stayed empty."""
    log = base / "logs/components.log"
    if action != "apply" or not log.is_file() or is_link(log):
        return
    try:
        with log.open("a", encoding="utf-8") as out:
            out.write("Setup stopped: %s: %s\n" % (exc.__class__.__name__, exc))
    except OSError:
        pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["--job-prefix"] and len(argv) >= 2:
        return run_job(argv[1], argv[2:])
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("inspect", "plan", "apply", "verify-models", "recover-drum", "drum-status", "migrate-drum-receipts"))
    parser.add_argument("--legacy-setup", type=Path, help="cebf23bb Setup source for legacy CUDA receipts")
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--selected", default="")
    parser.add_argument("--backend", choices=("auto", "cpu", "rocm", "cuda", "mps", "directml"), default="auto")
    parser.add_argument("--drum-runtime", choices=DRUM_RUNTIME_REQUESTS, default="saved",
                        help="DrumSep runtime for an NVIDIA CUDA main runtime: keep the saved choice (default), "
                             "cpu, or the optional CUDA DrumSep runtime")
    parser.add_argument("--local-source", type=Path)
    parser.add_argument("--consent", action="store_true")
    parser.add_argument("--plan-id", help="plan_id from the confirmed Component Setup plan")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--progress-events", action="store_true")
    parser.add_argument("--wheelcache-compatibility", action="store_true",
                        help="Include full read-only wheelcache validation in inspect or plan output")
    args = parser.parse_args(argv)
    if args.wheelcache_compatibility and args.action not in {"inspect", "plan"}:
        parser.error("--wheelcache-compatibility requires inspect or plan")
    system, machine = platform.system(), platform.machine()

    def emit(result):
        print(json.dumps(result, ensure_ascii=True), flush=True)

    stage_emit = emit if (args.progress_events or args.action == "apply") else (lambda _: None)

    try:
        if not args.base.is_absolute() or not args.models.is_absolute():
            raise ValueError("unsafe_setup_path")
        if args.action == "migrate-drum-receipts":
            if system != "Linux" or not args.consent or provision.processing_downloads_disabled(os.environ):
                raise ValueError("migration_not_authorized")
            count = migrate_drum_receipts(args.base, args.models, args.legacy_setup)
            emit({"ok": True, "migrated": count})
            return 0
        if args.action == "verify-models":
            plan = make_plan(args.selected.split(",") if args.selected else [], args.models, system, machine)
            return 0 if plan["model_bytes"] == 0 else 2
        desired = list(filter(None, args.selected.split(",")))
        if args.action in {"apply", "recover-drum"}:
            recovery = args.action == "recover-drum"
            if not args.consent:
                raise ValueError("declined_no_consent")
            if not recovery and not re.fullmatch(r"[0-9a-f]{64}", args.plan_id or ""):
                raise ReplanRequired("missing_plan_authorization")
            stage_emit({"event": "stage", "stage": "resolve"})
            plan = resolve(["drum_separation"] if recovery else desired, system, machine)
            errors = apply_selection(args.base, args.models, plan, system, machine,
                                     args.backend, args.local_source, emit,
                                     verify_only=recovery or args.verify_only, plan_only=args.verify_only,
                                     plan_id=args.plan_id if not recovery else None,
                                     drum_runtime="saved" if recovery else args.drum_runtime)
            details = {}
            if errors:
                try:
                    post_state = load_state(args.base, args.models, system, machine)
                except (ValueError, OSError):
                    post_state = {}
                for cid in errors:
                    detail = _sanitize_failure_detail(
                        post_state.get("component_verification", {}).get(cid, {}).get("detail", "")
                    )
                    if detail:
                        details[cid] = detail
            payload = {"event": "result", "errors": errors, "ok": not errors}
            if details:
                payload["details"] = details
            emit(payload)
            return 2 if errors else 0
        asset_cache = {} if args.action in {"inspect", "plan"} else None
        state = load_state(args.base, args.models, system, machine, status_cache=asset_cache)
        apple_silicon = is_apple_silicon(system, machine)
        if args.action == "drum-status":
            if "drum_separation" not in state["selected"]:
                return 2
            if apple_silicon:
                p = runtime_probes(args.base, system, machine)
                ready = [b for b in ("mps", "cpu") if p.get("drum_sources", {}).get(b)]
                print(" ".join(ready))
                return 0 if ready else 2
            if system not in ("Linux", "Windows"):
                return 2
            ready = [backend for backend in DRUM_VENVS
                     if verified_drum_source(args.base, args.models, state, backend)[0]]
            print(" ".join(ready))
            return 0
        if args.action == "inspect":
            desired = state["selected"]
        stage_emit({"event": "stage", "stage": "hardware_detect"})
        stage_emit({"event": "stage", "stage": "runtime_check"})
        available = [entry["id"] for entry in REGISTRY["components"] if supported(entry, system, machine)]
        # Hash the model files while the runtime probes run. Every later plan reuses these results.
        with ThreadPoolExecutor(1) as pool:
            hashed = pool.submit(make_plan, available, args.models, system, machine, status_cache=asset_cache,
                                 local_source=args.local_source)
            probes = runtime_probes(args.base, system, machine)
            stage_emit({"event": "stage", "stage": "model_check"})
            inventory = hashed.result()
        hardware = detected_hardware(system, machine, probes)
        plan = make_plan(desired, args.models, system, machine, status_cache=asset_cache,
                         local_source=args.local_source)
        estimates = {}
        for cid in available:
            missing = [asset for asset in inventory["assets"].values()
                       if cid in asset["owners"] and asset["state"] != "ok"]
            estimates[cid] = {
                "model_bytes": sum(asset["size"] for asset in missing),
                "download_bytes": sum(asset["size"] for asset in missing if asset["source"] == "download"),
                "local_bytes": sum(asset["size"] for asset in missing if asset["source"] == "local"),
            }
        supported_backends = supported_backends_for_host(system, hardware, machine=machine)
        recommended_backend = recommended_backend_for_host(system, hardware, machine=machine)
        preferred_backend = _initial_preferred_backend(state, probes, args.base, supported_backends)
        requested_mode = preferred_backend if args.action == "inspect" else args.backend
        if requested_mode not in supported_backends:
            requested_mode = preferred_backend
        effective_backend = resolve_backend(requested_mode, system, hardware, machine=machine)
        drum_request = args.drum_runtime if args.action == "plan" else "saved"
        check_drum_runtime_request(drum_request, effective_backend)
        drum_preference = drum_runtime_preference(state, drum_request, system, hardware)
        before_plan = make_plan(state["selected"], args.models, system, machine, status_cache=asset_cache)
        retired = removable(before_plan, plan, set(state.get("owned", [])))
        readiness_map = readiness(inventory, probes, args.base, hardware, cache=args.models, state=state,
                                  drum_runtime=drum_preference)
        wc_summary = wheel_cache.inspect_wheelcache_summary(
            wheel_cache.cache_root(args.base), system, machine, effective_backend, probes,
            py_abi=probes.get("python_abi", "cp312")
        )
        if args.wheelcache_compatibility:
            wc_summary["compatibility"] = wheel_cache.inspect_wheelcache_compatibility(
                Path(wc_summary["root"]), system, machine, py_abi=wc_summary["py_abi"],
            )
        managed_platform = system in ("Linux", "Windows") or is_macos(system)
        verify_only = (managed_platform
                       and can_verify_drum_only(plan, state, readiness_map, effective_backend, drum_preference))
        operations = approved_id = None
        check_first = []
        if managed_platform:
            operations = planned_operations(args.base, plan, before_plan, state, effective_backend, probes, readiness_map,
                                            verify_only=verify_only, drum_runtime=drum_preference,
                                            system=system, machine=machine)
            approved_id = plan_identity(args.base, args.models, system, machine, plan["components"],
                                        requested_mode, effective_backend, operations, verify_only=verify_only,
                                        drum_runtime=drum_request)
            check_first = checked_before_repair(args.base, operations, readiness_map, probes,
                                                drum_target(effective_backend, drum_preference))
        storage_estimate = compute_storage_estimate(
            args.base, plan, readiness_map, wc_summary, effective_backend, verify_only=verify_only,
            operations=operations, drum_runtime=drum_preference,
        )
        emit({
            "event": "result",
            "ok": True,
            "plan": plan,
            "plan_id": approved_id,
            "operations": operations,
            "check_first": check_first,
            "state": state,
            "available": available,
            "estimates": estimates,
            "readiness": readiness_map,
            "hardware": hardware,
            "supported_backends": supported_backends,
            "recommended_backend": recommended_backend,
            "preferred_backend": preferred_backend,
            "backend_mode": requested_mode,
            "effective_backend": effective_backend,
            "drum_runtime": drum_preference,
            "removable_count": len(retired),
            "runtime_present": venv_python(args.base / ".venv").is_file(),
            "wheelcache": wc_summary,
            "storage_estimate": storage_estimate,
            "verify_only": verify_only,
            "paths": {
                "runtime_base": str(args.base),
                "model_cache": str(args.models),
                "wheelcache": wc_summary["root"],
                "log_file": str(args.base / "logs" / "components.log"),
            },
        })
        return 0
    except ReplanRequired as exc:
        emit({"event": "result", "ok": False, "reason": "replan_required", "replan": exc.details})
        return 2
    except SetupCancelled:
        emit({"event": "result", "ok": False, "reason": "cancelled"})
        return 2
    except (ValueError, OSError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "io_error"
        log_unexpected_stop(args.base, args.action, exc)
        emit({"event": "result", "ok": False, "reason": reason})
        return 2


if __name__ == "__main__":
    sys.exit(main())
