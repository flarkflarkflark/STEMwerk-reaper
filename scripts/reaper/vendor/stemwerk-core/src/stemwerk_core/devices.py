from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_DEVICE_SKIPS: List[Dict[str, str]] = []
_ROCMINFO_ARCHES: Optional[List[str]] = None


def _windows_no_window_kwargs() -> Dict[str, int]:
    if platform.system() == "Windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _is_macos_apple_silicon() -> bool:
    machine = ""
    try:
        machine = platform.machine().lower()
    except Exception:
        machine = ""
    return platform.system() == "Darwin" and machine in {"arm64", "aarch64"}


def _is_mps_available() -> bool:
    if not _is_macos_apple_silicon():
        return False
    try:
        import torch

        mps = getattr(getattr(torch, "backends", None), "mps", None)
        return bool(mps is not None and mps.is_available())
    except Exception:
        return False


def _rocm_arches_from_rocminfo() -> List[str]:
    """Best-effort list of GPU arch names (gfx...) in enumeration order."""
    try:
        proc = subprocess.run(
            ["rocminfo"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    except Exception:
        return []

    arches: List[str] = []
    in_agent = False
    is_gpu = False
    arch: Optional[str] = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Agent "):
            if in_agent and is_gpu and arch and arch.startswith("gfx"):
                arches.append(arch)
            in_agent = True
            is_gpu = False
            arch = None
            continue
        if not in_agent:
            continue
        if line.startswith("Device Type:"):
            is_gpu = "GPU" in line
        elif line.startswith("Name:"):
            val = line.split(":", 1)[1].strip() if ":" in line else ""
            if val:
                arch = val
    if in_agent and is_gpu and arch and arch.startswith("gfx"):
        arches.append(arch)
    return arches


def _get_cached_rocm_arches() -> List[str]:
    global _ROCMINFO_ARCHES
    if _ROCMINFO_ARCHES is None:
        _ROCMINFO_ARCHES = _rocm_arches_from_rocminfo()
    return _ROCMINFO_ARCHES


def _rocblas_has_tensile_for_arch(arch: Optional[str]) -> bool:
    if not arch or not isinstance(arch, str):
        return True
    arch = arch.split(":", 1)[0].strip()
    if not arch.startswith("gfx"):
        return True
    rocblas_lib_dir = Path("/opt/rocm/lib/rocblas/library")
    try:
        if not rocblas_lib_dir.exists():
            return True
        matches = list(rocblas_lib_dir.glob(f"*{arch}*.dat"))
        return len(matches) > 0
    except Exception:
        return True


def _torch_has_kernels_for_arch(torch, arch: Optional[str]) -> bool:
    """The ROCm PyTorch brings its own rocBLAS; a system copy can know fewer cards."""
    arch = str(arch or "").split(":", 1)[0]
    try:
        library = Path(torch.__file__).parent / "lib/rocblas/library"
        return arch.startswith("gfx") and any(library.glob(f"*{arch}*"))
    except (OSError, TypeError):
        return False


def _rocm_integrated_beside_card(torch, index: int) -> bool:
    """An override makes the integrated GPU look usable; keep it out when there is a real card."""
    try:
        arches = _get_cached_rocm_arches()
        if not has_rocm_gfx_override() and rocm_effective_arches(arches) == arches:
            return False
        integrated = [bool(getattr(torch.cuda.get_device_properties(i), "is_integrated", False))
                      for i in range(torch.cuda.device_count())]
        return integrated[index] and not all(integrated)
    except Exception:
        return False


def _windows_gpu_names() -> List[str]:
    if platform.system() != "Windows":
        return []

    names: List[str] = []
    try:
        proc = subprocess.run(
            ["wmic", "path", "win32_VideoController", "get", "name"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3.0,
            **_windows_no_window_kwargs(),
        )
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line or line.lower() == "name":
                continue
            names.append(line)
    except Exception:
        names = []

    if names:
        return names

    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=3.0,
            **_windows_no_window_kwargs(),
        )
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if line:
                names.append(line)
    except Exception:
        return []

    return names


def get_available_devices() -> List[Dict[str, str]]:
    """Get list of available compute devices."""
    global _DEVICE_SKIPS
    _DEVICE_SKIPS = []
    devices = [
        {"id": "auto", "name": "Auto", "type": "auto"},
        {"id": "cpu", "name": "CPU", "type": "cpu"},
    ]

    try:
        import torch
    except ImportError:
        return devices

    is_linux = platform.system() == "Linux"
    try:
        torch_hip = getattr(getattr(torch, "version", None), "hip", None)
    except Exception:
        torch_hip = None
    torch_version = str(getattr(torch, "__version__", ""))
    is_rocm = bool(is_linux and (torch_hip or ("rocm" in torch_version.lower())))

    def _device_rocm_arch(idx: int) -> Optional[str]:
        try:
            arches = _get_cached_rocm_arches()
            if idx < len(arches):
                return rocm_effective_arches(arches)[idx] or arches[idx]
        except Exception:
            pass
        try:
            props = torch.cuda.get_device_properties(idx)
            return getattr(props, "gcnArchName", None) or getattr(props, "gcnArch", None)
        except Exception:
            return None

    if torch.cuda.is_available():
        for i in range(torch.cuda.device_count()):
            name = torch.cuda.get_device_name(i)
            if is_rocm:
                arch = _device_rocm_arch(i)
                if _rocm_integrated_beside_card(torch, i):
                    _DEVICE_SKIPS.append({"id": f"cuda:{i}", "name": name, "reason": "integrated GPU beside a graphics card"})
                    continue
                if not (_rocblas_has_tensile_for_arch(arch) or _torch_has_kernels_for_arch(torch, arch)):
                    _DEVICE_SKIPS.append(
                        {
                            "id": f"cuda:{i}",
                            "name": name,
                            "reason": (
                                "ROCm rocBLAS Tensile library missing for arch "
                                f"{arch} (see /opt/rocm/lib/rocblas/library)."
                            ),
                        }
                    )
                    continue
            devices.append({"id": f"cuda:{i}", "name": name, "type": "cuda"})

    if _is_mps_available():
        devices.append({"id": "mps", "name": "Apple MPS", "type": "mps"})

    try:
        import torch_directml

        dml_device_count = torch_directml.device_count()
        win_names = _windows_gpu_names()
        for i in range(dml_device_count):
            name = win_names[i] if i < len(win_names) else f"DirectML GPU {i}"
            device_id = f"directml:{i}" if dml_device_count > 1 else "directml"
            devices.append({"id": device_id, "name": name, "type": "directml"})
    except ImportError:
        pass
    except Exception:
        pass

    return devices


def select_device(requested_device: str = "auto") -> Tuple[str, str]:
    """Select the compute device based on user preference."""
    try:
        import torch
    except ImportError:
        torch = None

    available = get_available_devices()
    available_ids = [d["id"] for d in available]
    skipped_ids = {d.get("id") for d in (_DEVICE_SKIPS or []) if d.get("id")}
    requested_device = requested_device or "auto"

    def first_backend_device(backend: str) -> Optional[Tuple[str, str]]:
        for dev in available:
            dev_id = str(dev.get("id", ""))
            dev_type = str(dev.get("type", ""))
            if dev_type == backend or dev_id == backend or dev_id.startswith(f"{backend}:"):
                return str(dev["id"]), str(dev["name"])
        return None

    if requested_device == "auto":
        for dev in available:
            if dev["type"] in ("cuda", "directml"):
                return dev["id"], dev["name"]
        return "cpu", "CPU"

    if requested_device == "cpu":
        return "cpu", "CPU"

    if requested_device == "mps":
        if torch is not None and _is_mps_available():
            return "mps", "Apple MPS"
        warnings.warn("MPS requested but not available; using CPU.")
        return "cpu", "CPU"

    if requested_device in available_ids:
        for dev in available:
            if dev["id"] == requested_device:
                return dev["id"], dev["name"]

    if requested_device == "directml":
        fallback = first_backend_device("directml")
        if fallback:
            return fallback

    if isinstance(requested_device, str) and requested_device.startswith("directml:"):
        if requested_device in skipped_ids:
            for skip in (_DEVICE_SKIPS or []):
                if skip.get("id") == requested_device:
                    warnings.warn(
                        f"Requested device '{requested_device}' is not usable: {skip.get('reason')}"
                    )
                    break
        fallback = first_backend_device("directml")
        if fallback:
            warnings.warn(
                f"Requested device '{requested_device}' not available; falling back to {fallback[0]}"
            )
            return fallback

    if isinstance(requested_device, str) and requested_device.startswith("cuda:"):
        if requested_device in skipped_ids:
            for skip in (_DEVICE_SKIPS or []):
                if skip.get("id") == requested_device:
                    warnings.warn(
                        f"Requested device '{requested_device}' is not usable: {skip.get('reason')}"
                    )
                    break
        for dev in available:
            if dev.get("type") == "cuda" and str(dev.get("id", "")).startswith("cuda:"):
                warnings.warn(
                    f"Requested device '{requested_device}' not available; falling back to {dev['id']}"
                )
                return dev["id"], dev["name"]

    warnings.warn(f"Requested device '{requested_device}' not available; using CPU.")
    return "cpu", "CPU"


def _torch_cuda_flavor() -> str:
    """Return "rocm" or "cuda" for torch's CUDA-style device namespace.

    ROCm builds of torch expose AMD GPUs through the same ``cuda:N`` ids, so the
    id alone cannot distinguish the two runtimes. Mirrors the detection used by
    get_available_devices() above.
    """
    try:
        import torch
    except Exception:
        return "cuda"
    try:
        torch_hip = getattr(getattr(torch, "version", None), "hip", None)
    except Exception:
        torch_hip = None
    torch_version = str(getattr(torch, "__version__", ""))
    if torch_hip or "rocm" in torch_version.lower():
        return "rocm"
    return "cuda"


def runtime_kind_for_device(device_id: Optional[str]) -> str:
    """Classify a resolved device id into a STEMwerk runtime kind.

    Returns one of: ``directml``, ``cuda``, ``rocm``, ``mps``, ``cpu`` or
    ``unknown``. This is evidence, not policy: it never changes device
    selection, and an unrecognised/unresolved id stays ``unknown`` rather than
    being guessed into a concrete runtime.
    """
    device = str(device_id or "").strip().lower()
    if device == "":
        return "unknown"
    if device == "cpu":
        return "cpu"
    if device == "mps":
        return "mps"
    if device == "directml" or device.startswith("directml:"):
        return "directml"
    if device.startswith("privateuseone"):
        # torch-directml's own device namespace.
        return "directml"
    if device == "rocm" or device.startswith("rocm:"):
        return "rocm"
    if device == "cuda" or device.startswith("cuda:"):
        return _torch_cuda_flavor()
    return "unknown"


class RocmDeviceUnavailable(ValueError):
    """HIP could not enumerate or bind the requested device."""


def discover_hip_devices():
    """Enumerate the process-visible HIP namespace and compiled targets."""
    try:
        import torch

        if not getattr(getattr(torch, "version", None), "hip", None):
            raise ValueError("the Plus ROCm route requires HIP-enabled PyTorch")
        adapters = (
            [torch.cuda.get_device_properties(i) for i in range(torch.cuda.device_count())]
            if torch.cuda.is_available()
            else []
        )
        supported_arches = torch.cuda.get_arch_list() if adapters else []
    except (ImportError, OSError, RuntimeError) as exc:
        raise RocmDeviceUnavailable(f"could not enumerate HIP devices: {exc}") from exc
    return torch, adapters, supported_arches


# GPU architectures that each PyTorch build from Setup can run.
# The lists follow the rocBLAS kernels inside the wheels; PyTorch itself sees more cards than it can use.
ROCM_TORCH_ARCHES = {
    "2.10.0": frozenset({"gfx908", "gfx90a", "gfx942", "gfx950", "gfx1030", "gfx1100", "gfx1101", "gfx1102",
                         "gfx1200", "gfx1201"}),
    # Kit Split runtimes of 2.3 for cards other than the RX 9070 series.
    "2.9.1": frozenset({"gfx908", "gfx90a", "gfx942", "gfx1030", "gfx1100", "gfx1101", "gfx1102", "gfx1200"}),
    # The main runtime of 2.3 for those cards, and the only build for the Radeon RX Vega and Radeon VII.
    "2.5.1": frozenset({"gfx900", "gfx906", "gfx908", "gfx90a", "gfx942", "gfx1030", "gfx1100"}),
}
ROCM_INTEGRATED_ARCHES = frozenset({
    "gfx902", "gfx909", "gfx90c", "gfx1033", "gfx1035", "gfx1036", "gfx1037", "gfx1103",
    "gfx1150", "gfx1151", "gfx1152", "gfx1153",
})
# The RX 6700, 6600 and 6500 series run the kernels of the RX 6800 (gfx1030). ROCm wants
# HSA_OVERRIDE_GFX_VERSION=10.3.0 for that, and that setting reaches every card in the PC.
RDNA2_AS_GFX1030 = frozenset({"gfx1031", "gfx1032", "gfx1034"})
RDNA2_ARCHES = RDNA2_AS_GFX1030 | {"gfx1030", "gfx1033", "gfx1035", "gfx1036", "gfx1037"}


def rocm_effective_arches(arches, environ=None):
    """Return the architecture that ROCm runs every card as, or None where the override cannot apply.

    HSA_OVERRIDE_GFX_VERSION is the user's own choice. Without it, STEMwerk sets 10.3.0 when a
    card needs it and every GPU is RDNA 2, see resolveGfx1031RocmOverrideEnv in STEMwerk.lua.
    """
    environ = os.environ if environ is None else environ
    arches = [str(arch or "").partition(":")[0] for arch in arches]
    wanted = {value for key, value in environ.items() if value and key.startswith("HSA_OVERRIDE_GFX_VERSION")}
    if wanted:
        parts = wanted.pop().split(".")
        if wanted or len(parts) != 3 or not all(part.isascii() and part.isdigit() for part in parts):
            return [None] * len(arches)
        major, minor, step = map(int, parts)
        family, target = f"gfx{major}", f"gfx{major}{minor}{step:x}"
        # gfx90a, gfx1030: everything before the last two characters is the generation.
        return [target if arch[:-2] == family else None for arch in arches]
    if RDNA2_AS_GFX1030.intersection(arches) and RDNA2_ARCHES.issuperset(arches):
        return ["gfx1030"] * len(arches)
    return arches


def rocm_usable_adapters(torch_version, adapters, supported_arches):
    """Return the indexes of the discrete AMD cards this PyTorch runs Stem Split and Kit Split on."""
    build = ROCM_TORCH_ARCHES.get(str(torch_version).partition("+")[0], frozenset())
    arches = [str(getattr(adapter, "gcnArchName", "")).partition(":")[0] for adapter in adapters]
    return [
        index for index, (adapter, arch) in enumerate(zip(adapters, rocm_effective_arches(arches)))
        if arch in build and arch in supported_arches and adapter.total_memory
        and not getattr(adapter, "is_integrated", False) and arches[index] not in ROCM_INTEGRATED_ARCHES
    ]


def rocm_plus_memory_ok(memory):
    """Whether a Radeon card on Linux has the memory for the Plus models; an unknown size counts as too little.

    Measured on an RX 9070 on 1 January 2027 with four minutes of audio: Vocals HQ took 2.7 GiB and
    De-Reverb 3.6 GiB of the card. So the limit is the one for NVIDIA; DirectML on Windows needs far more.
    """
    return bool(memory) and memory >= PLUS_CUDA_MIN_DEDICATED_BYTES


def rocm_plus_capability_error(index, adapters, supported_arches):
    """Say why the card cannot run the Plus models on the PyTorch 2.10 ROCm runtime, else None."""
    adapter = adapters[index]
    if index not in rocm_usable_adapters("2.10.0", adapters, supported_arches):
        arch = str(getattr(adapter, "gcnArchName", "")).partition(":")[0]
        return f"is {adapter.name} ({arch or 'unknown architecture'}), which this PyTorch cannot use"
    if not rocm_plus_memory_ok(adapter.total_memory):
        return f"is {adapter.name} with {adapter.total_memory / 1024 ** 3:.1f} GB of video memory; 6 GB is needed"
    return None


def check_gpu_math(device):
    """Run the kinds of layers the models use on the GPU and on the CPU, and compare the results.

    Setup calls this once for cards we could not test ourselves. A GPU that gives other
    numbers is refused, so it never makes damaged stems. Returns a problem, or None.
    """
    import torch

    generator = torch.Generator().manual_seed(2401)
    wave = torch.randn(2, 4, 16384, generator=generator)
    tokens = torch.randn(2, 256, 384, generator=generator)
    torch.manual_seed(2401)
    layers = {
        "conv1d": (torch.nn.Sequential(torch.nn.Conv1d(4, 48, 8, 4, 2), torch.nn.GroupNorm(4, 48), torch.nn.GELU(),
                                       torch.nn.Conv1d(48, 96, 1), torch.nn.GLU(1)), wave),
        "conv2d": (torch.nn.Sequential(torch.nn.Conv2d(4, 48, (8, 1), (4, 1), (2, 0)), torch.nn.GELU(),
                                       torch.nn.Conv2d(48, 48, 3, 1, 1)), wave.reshape(2, 4, 128, 128)),
        "transposed convolution": (torch.nn.ConvTranspose1d(4, 16, 8, 4), wave),
        "attention": (torch.nn.TransformerEncoderLayer(384, 8, 1536, 0.0, batch_first=True, norm_first=True), tokens),
        "lstm": (torch.nn.LSTM(384, 192, 2, bidirectional=True, batch_first=True), tokens),
    }

    def run(layer, data):
        result = layer(data)
        return (result[0] if isinstance(result, tuple) else result).float().cpu()

    def spectrum(data):
        window = torch.hann_window(4096, device=data.device)
        flat = data.reshape(8, -1)
        spec = torch.stft(flat, 4096, 1024, window=window, return_complex=True)
        return torch.istft(spec, 4096, 1024, window=window, length=flat.shape[-1]).float().cpu()

    with torch.inference_mode():
        pairs = []
        for name, (layer, data) in layers.items():
            layer.eval()
            expected = run(layer, data)
            pairs.append((name, expected, run(layer.to(device), data.to(device))))
        pairs.append(("spectrum", spectrum(wave), spectrum(wave.to(device))))
    for name, expected, actual in pairs:
        if not torch.isfinite(actual).all():
            return f"{name}: the GPU result is not a number"
        difference = float((actual - expected).norm() / expected.norm())
        if difference > 1e-3:
            return f"{name}: the GPU result differs from the CPU ({difference:.2g})"
    return None


def has_rocm_gfx_override():
    return any(value and key.startswith("HSA_OVERRIDE_GFX_VERSION") for key, value in os.environ.items())


class DirectmlDeviceUnavailable(ValueError):
    """torch-directml could not enumerate the requested adapter."""


# The Plus models need about 10 GB of video memory. A card reports a little less than it is sold
# with (a 16 GB RX 9070 reports 15.87 GiB), so the limit sits between the 10 GB and 12 GB classes.
PLUS_MIN_DEDICATED_BYTES = 11 * 1024 ** 3


def dxgi_dedicated_memory():
    """Return (adapter name, dedicated video memory in bytes) from DXGI; empty when it cannot be read."""
    if platform.system() != "Windows":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class Guid(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD),
                        ("d", ctypes.c_ubyte * 8)]

        class AdapterDesc(ctypes.Structure):  # DXGI_ADAPTER_DESC1
            _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", wintypes.UINT),
                        ("DeviceId", wintypes.UINT), ("SubSysId", wintypes.UINT), ("Revision", wintypes.UINT),
                        ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                        ("SharedSystemMemory", ctypes.c_size_t), ("LuidLow", wintypes.DWORD),
                        ("LuidHigh", wintypes.LONG), ("Flags", wintypes.UINT)]

        def method(pointer, index, *argtypes):
            table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])

        iid = Guid(0x770AAE78, 0xF26F, 0x4DBA,  # IDXGIFactory1
                   (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
        factory = ctypes.c_void_p()
        if ctypes.WinDLL("dxgi").CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)):
            return []
        adapters = []
        try:
            enum_adapters = method(factory, 12, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))
            for index in range(64):
                adapter = ctypes.c_void_p()
                if enum_adapters(factory, index, ctypes.byref(adapter)):
                    break
                try:
                    desc = AdapterDesc()
                    if not method(adapter, 10, ctypes.POINTER(AdapterDesc))(adapter, ctypes.byref(desc)):
                        adapters.append((desc.Description, int(desc.DedicatedVideoMemory)))
                finally:
                    method(adapter, 2)(adapter)  # Release
        finally:
            method(factory, 2)(factory)
        return adapters
    except (AttributeError, OSError, ValueError):
        return []


def dedicated_video_memory(name):
    """Bytes of dedicated video memory of the adapter with this name, or None when unknown.

    torch-directml gives only a name. Cards that share a name can differ in memory, so the smallest counts.
    """
    wanted = str(name).split("\x00")[0].strip().casefold()
    sizes = [size for found, size in dxgi_dedicated_memory() if found.strip().casefold() == wanted]
    return min(sizes) if sizes and min(sizes) > 0 else None


def directml_capability_problem(name):
    """Why an adapter cannot run the Plus models: "adapter", "low_memory", "memory_unknown" or None.

    torch-directml crashes or resets the driver on the Radeon 780M with ViperX, and other integrated
    adapters are untested, so only discrete Radeon RX adapters with enough memory are accepted. A memory
    size that cannot be read counts as not enough.
    """
    if not re.search(r"\bradeon\s+rx\b", str(name), re.IGNORECASE):
        return "adapter"
    memory = dedicated_video_memory(name)
    if memory is None:
        return "memory_unknown"
    return "low_memory" if memory < PLUS_MIN_DEDICATED_BYTES else None


def directml_capability_error(name):
    """Describe why an adapter cannot run the Plus models, or None."""
    problem = directml_capability_problem(name)
    if problem == "adapter":
        return f"is {name}, expected a discrete AMD Radeon RX adapter"
    if problem == "low_memory":
        return f"is {name} with less than 12 GB of dedicated video memory; these models need about 10 GB"
    if problem == "memory_unknown":
        return f"is {name}, and its dedicated video memory size could not be read"
    return None


def directml_adapters():
    """Return torch-directml's own adapter names in its index order."""
    try:
        import torch_directml

        return [
            str(torch_directml.device_name(index)).split("\x00")[0].strip()
            for index in range(torch_directml.device_count())
        ]
    except (ImportError, OSError, RuntimeError) as exc:
        raise DirectmlDeviceUnavailable(f"could not enumerate DirectML adapters: {exc}") from exc


def bind_directml_plus_device(selector):
    """Bind the adapter named by "directml" or "directml:N"; never another one."""
    match = re.fullmatch(r"directml(?::(0|[1-9][0-9]*))?", str(selector))
    if not match:
        raise ValueError(f"invalid DirectML selector {selector!r}")
    names = directml_adapters()
    index = int(match[1] or 0)
    if index >= len(names):
        raise DirectmlDeviceUnavailable(f"DirectML adapter {index} is not present ({len(names)} found)")
    error = directml_capability_error(names[index])
    if error:
        raise ValueError(f"DirectML adapter {index} {error}")
    import torch_directml

    return torch_directml.device(index), names[index]


def bind_rocm_device(selector):
    """Bind an AMD card using the index in the process-visible HIP device list."""
    match = re.fullmatch(r"cuda:(0|[1-9][0-9]*)", str(selector))
    if not match:
        raise ValueError("expected an indexed ROCm device such as cuda:1")
    if not sys.platform.startswith("linux"):
        raise ValueError("the Plus ROCm route requires Linux")

    torch, adapters, supported_arches = discover_hip_devices()
    index = int(match[1])
    if index >= len(adapters):
        raise RocmDeviceUnavailable(f"{selector} is not visible to HIP ({len(adapters)} visible devices)")
    if reason := rocm_plus_capability_error(index, adapters, supported_arches):
        raise ValueError(f"{selector} {reason}")

    try:
        torch.cuda.set_device(index)
        if torch.cuda.current_device() != index:
            raise RuntimeError("current HIP device differs from the requested index")
    except (OSError, RuntimeError) as exc:
        raise RocmDeviceUnavailable(f"could not bind {selector}: {exc}") from exc
    return torch.device(str(selector)), adapters


class CudaDeviceUnavailable(ValueError):
    """CUDA could not enumerate or bind the selected NVIDIA adapter."""


def is_nvidia_cuda_build():
    try:
        import torch
    except (ImportError, OSError, RuntimeError):
        return False
    version = getattr(torch, "version", None)
    return bool(getattr(version, "cuda", None)) and not getattr(version, "hip", None)


# PyTorch and audio-separator of the NVIDIA runtime that STEMwerk installs on each platform.
PLUS_CUDA_RUNTIMES = {"linux": ("2.10.0+cu128", "0.23.0"), "win32": ("2.7.1+cu128", "0.24.4")}
# Linux has a second build of the same PyTorch for the GTX 900 and 10 series, see cuda_profile_cu126
# in stemwerk_components.json.
LINUX_CUDA_BUILDS = {"2.10.0+cu128": "12.8", "2.10.0+cu126": "12.6"}
# A 6 GB NVIDIA card is enough; it reports a little less than it is sold with.
PLUS_CUDA_MIN_DEDICATED_BYTES = 11 * 1024 ** 3 // 2


def plus_cuda_runtime():
    """(PyTorch, audio-separator) that the Plus CUDA route requires on this platform."""
    try:
        return PLUS_CUDA_RUNTIMES[sys.platform]
    except KeyError:
        raise ValueError("the Plus CUDA route requires Linux or Windows") from None


def cuda_plus_memory_ok(memory):
    """Whether an NVIDIA card has the memory for the Plus models; an unknown size counts as too little."""
    return memory is not None and memory >= PLUS_CUDA_MIN_DEDICATED_BYTES


def discover_cuda_devices():
    """Return compatible adapters in PyTorch's process-visible CUDA namespace."""
    import hashlib
    from collections import Counter
    from uuid import UUID

    required_torch, _audio_separator = plus_cuda_runtime()
    if not is_nvidia_cuda_build():
        raise ValueError("the Plus CUDA route requires NVIDIA CUDA-enabled PyTorch")

    import torch

    builds = LINUX_CUDA_BUILDS if required_torch in LINUX_CUDA_BUILDS else {required_torch: "12.8"}
    if torch.version.cuda != builds.get(torch.__version__, ""):
        raise ValueError(f"the Plus CUDA route requires PyTorch {required_torch} and CUDA {builds[required_torch]}")
    try:
        if not torch.cuda.is_available():
            return []
        # Initialize through CUDA so adapter properties use the runtime's
        # ordinals, including CUDA_VISIBLE_DEVICES and CUDA_DEVICE_ORDER.
        torch.cuda.init()
        properties = [torch.cuda.get_device_properties(i) for i in range(torch.cuda.device_count())]
        targets = [
            (int(match[1]), int(match[2]))
            for arch in torch.cuda.get_arch_list()
            if (match := re.fullmatch(r"sm_([0-9]+)([0-9])", arch))
        ]
    except (OSError, RuntimeError, AssertionError) as exc:
        raise CudaDeviceUnavailable(f"could not enumerate NVIDIA CUDA devices: {exc}") from exc

    uuids = []
    for props in properties:
        raw_uuid = str(getattr(props, "uuid", "")).lower().removeprefix("gpu-")
        try:
            uuid = UUID(raw_uuid)
        except ValueError:
            uuid = None
        uuids.append(str(uuid) if uuid and uuid.int else "")
    counts = Counter(uuids)

    adapters = []
    for index, (props, uuid) in enumerate(zip(properties, uuids, strict=True)):
        # CUDA cubins run on the same compute major with an equal or newer minor.
        if not (uuid and counts[uuid] == 1 and props.total_memory > 0
                and "MIG" not in props.name.upper()
                and any(major == props.major and minor <= props.minor for major, minor in targets)):
            continue
        adapters.append({
            "device": f"cuda:{index}",
            "name": props.name,
            "uuid": f"gpu-{uuid}",
            "identity": hashlib.sha256(f"nvidia-cuda:{uuid}".encode("ascii")).hexdigest(),
            "compute_capability": f"{props.major}.{props.minor}",
            "vram_bytes": props.total_memory,
        })
    return adapters


def bind_cuda_device(selector, expected_adapter):
    """Bind a visible ordinal only if it still identifies the selected NVIDIA GPU."""
    if not re.fullmatch(r"cuda:(0|[1-9][0-9]*)", str(selector)):
        raise ValueError("expected an indexed NVIDIA device such as cuda:1")
    if not expected_adapter:
        raise ValueError("the Plus CUDA route requires the selected adapter identity")
    adapters = discover_cuda_devices()
    adapter = next((row for row in adapters if row["device"] == selector), None)
    if adapter is None:
        raise CudaDeviceUnavailable(f"{selector} is not visible or compatible with this CUDA build")
    if adapter["identity"] != expected_adapter:
        raise CudaDeviceUnavailable("the visible adapter changed since selection")

    import torch

    index = int(selector.split(":")[1])
    try:
        torch.cuda.set_device(index)
        if torch.cuda.current_device() != index:
            raise RuntimeError("current CUDA device differs from the requested index")
    except (OSError, RuntimeError) as exc:
        raise CudaDeviceUnavailable(f"could not bind {selector}: {exc}") from exc
    return torch.device(selector), adapter
