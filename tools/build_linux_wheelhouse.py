#!/usr/bin/env python3
"""Build a Linux CPython 3.12 x86_64 wheelhouse for STEMwerk installer payloads."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version


BOOTSTRAP_REQUIREMENTS = (
    "pip",
    "setuptools",
    "wheel",
)

TORCH_REQUIREMENTS = (
    "torch",
    "torchaudio",
    "torchvision",
)

TORCH_INDEX_DEPENDENCY_PREFIXES = (
    "pytorch-triton",
    "triton-rocm",
)

# The ROCm profile of a bundle when none is named: the one for AMD GPUs in general.
DEFAULT_ROCM_PROFILE = "rocm6.4"

# audio-separator exposes several model families, but STEMwerk's Linux
# DrumSep runtimes load only the managed MDX23C model. diffq is imported only
# by audio-separator's Demucs implementation and has no CPython 3.12 Linux
# wheel on PyPI, so following that broad metadata edge would require a compiler.
DRUMSEP_UNUSED_DEPENDENCIES = (
    "diffq",
)

TARGET_ENV = {
    "sys_platform": "linux",
    "platform_system": "Linux",
    "platform_machine": "x86_64",
    "python_version": "3.12",
    "python_full_version": "3.12.13",
    "implementation_name": "cpython",
    "platform_python_implementation": "CPython",
    "extra": "",
}

TARGET_PLATFORM_ARGS = [
    "--only-binary=:all:",
    "--platform",
    "manylinux2014_x86_64",
    "--platform",
    "manylinux_2_28_x86_64",
    "--python-version",
    "312",
    "--implementation",
    "cp",
    "--abi",
    "cp312",
]

TORCH_PLATFORM_ARGS = [
    "--platform",
    "linux_x86_64",
]


@dataclass(frozen=True)
class WheelhouseSpec:
    requirements: tuple[str, ...]
    index_url: Optional[str] = None
    extra_index_url: Optional[str] = None
    skipped_dependency_names: tuple[str, ...] = ()


SPECS: Dict[tuple[str, str], WheelhouseSpec] = {
    ("main", "cpu"): WheelhouseSpec(
        requirements=(
            "audio-separator==0.23.0",
            "numpy==1.26.4",
            "numba==0.59.1",
            "llvmlite==0.42.0",
            "scipy==1.17.1",
            "onnxruntime",
            "torch==2.5.1",
            "torchvision==0.20.1",
            "torchaudio==2.5.1",
        ),
        index_url="https://download.pytorch.org/whl/cpu",
    ),
    ("main", "cuda"): WheelhouseSpec(
        requirements=(
            "audio-separator[gpu]==0.23.0",
            "numpy==1.26.4",
            "numba==0.59.1",
            "llvmlite==0.42.0",
            "scipy==1.17.1",
            "onnxruntime",
            "torch==2.5.1",
            "torchvision==0.20.1",
            "torchaudio==2.5.1",
        ),
    ),
    ("main", "rocm"): WheelhouseSpec(
        requirements=(
            "audio-separator==0.23.0",
            "numpy==1.26.4",
            "numba==0.59.1",
            "llvmlite==0.42.0",
            "scipy==1.17.1",
            "onnxruntime",
        ),
        index_url="https://download.pytorch.org/whl/rocm6.4",
        # The Linux bootstrap selects the main ROCm torch stack dynamically
        # at install time. Do not bake a mismatched service-line torch set into
        # the main ROCm wheelhouse or pip repair will resolve against the wrong
        # local wheels and duplicate multi-GB torch payloads in the AppImage.
        skipped_dependency_names=(
            "torch",
            "torchaudio",
            "torchvision",
            "pytorch-triton",
            "pytorch-triton-rocm",
        ),
    ),
    ("drumsep", "cpu"): WheelhouseSpec(
        requirements=(
            "audio-separator==0.34.1",
            "numpy==2.4.6",
            "onnxruntime==1.26.0",
            "onnx==1.21.0",
            "onnx2torch==1.5.15",
            "onnx2torch-py313==1.6.0",
            "torch==2.12.0+cpu",
            "torchvision==0.27.0+cpu",
            "numba==0.65.1",
        ),
        index_url="https://download.pytorch.org/whl/cpu",
        skipped_dependency_names=DRUMSEP_UNUSED_DEPENDENCIES,
    ),
    ("drumsep", "cuda"): WheelhouseSpec(
        requirements=(
            "audio-separator==0.34.1",
            "numpy==2.4.6",
            "onnxruntime-gpu==1.24.4",
            "onnx==1.21.0",
            "onnx2torch==1.5.15",
            "torch==2.4.1+cu121",
            "torchvision==0.19.1+cu121",
            "torchaudio==2.4.1+cu121",
            "numba==0.65.1",
        ),
        index_url="https://download.pytorch.org/whl/cu121",
        skipped_dependency_names=DRUMSEP_UNUSED_DEPENDENCIES,
    ),
    ("drumsep", "rocm"): WheelhouseSpec(
        requirements=(
            "audio-separator==0.34.1",
            "numpy==2.4.6",
            "onnxruntime==1.26.0",
            "onnx==1.21.0",
            "onnx2torch==1.5.15",
            "onnx2torch-py313==1.6.0",
            "torch==2.9.1+rocm6.4",
            "torchvision==0.24.1+rocm6.4",
            "torchaudio==2.9.1+rocm6.4",
            "numba==0.65.1",
        ),
        index_url="https://download.pytorch.org/whl/rocm6.4",
        skipped_dependency_names=DRUMSEP_UNUSED_DEPENDENCIES,
    ),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", choices=("main", "drumsep"), required=True)
    parser.add_argument("--backend", choices=("cpu", "cuda", "rocm"), required=True)
    parser.add_argument("--rocm-profile", help=f"runtime contract profile for --backend rocm (default {DEFAULT_ROCM_PROFILE})")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--extra-wheel-dir", action="append", default=[])
    return parser.parse_args()


def requirement_name(requirement: str) -> str:
    return canonicalize_name(Requirement(requirement).name)


def uses_torch_index(requirement: str) -> bool:
    name = requirement_name(requirement)
    return name in TORCH_REQUIREMENTS or any(name.startswith(prefix) for prefix in TORCH_INDEX_DEPENDENCY_PREFIXES)


def run_pip_download(requirement: str, out_dir: Path, spec: WheelhouseSpec) -> None:
    cmd = [sys.executable, "-m", "pip", "download", "--dest", str(out_dir), "--no-deps", *TARGET_PLATFORM_ARGS]
    if uses_torch_index(requirement):
        cmd += TORCH_PLATFORM_ARGS
    if spec.index_url and uses_torch_index(requirement):
        cmd += ["--index-url", spec.index_url]
    if spec.extra_index_url and uses_torch_index(requirement):
        cmd += ["--extra-index-url", spec.extra_index_url]
    cmd.append(requirement)
    subprocess.run(cmd, check=True)


def run_bootstrap_downloads(out_dir: Path) -> None:
    for requirement in BOOTSTRAP_REQUIREMENTS:
        cmd = [sys.executable, "-m", "pip", "download", "--dest", str(out_dir), "--no-deps", *TARGET_PLATFORM_ARGS, requirement]
        subprocess.run(cmd, check=True)


def extract_requirements_from_wheel(wheel_path: Path) -> List[Requirement]:
    reqs: List[Requirement] = []
    with zipfile.ZipFile(wheel_path, "r") as zf:
        metadata_name = next((name for name in zf.namelist() if name.endswith(".dist-info/METADATA")), None)
        if not metadata_name:
            return reqs
        data = zf.read(metadata_name).decode("utf-8", errors="ignore")
    for line in data.splitlines():
        if not line.startswith("Requires-Dist:"):
            continue
        try:
            reqs.append(Requirement(line.split(":", 1)[1].strip()))
        except Exception:
            continue
    return reqs


def requirement_applies(req: Requirement) -> bool:
    if req.marker is None:
        return True
    try:
        return bool(req.marker.evaluate(TARGET_ENV))
    except Exception:
        return False


def requirement_to_spec(req: Requirement) -> str:
    return f"{req.name}{req.specifier}" if req.specifier else req.name


def copy_extra_wheels(dest_dir: Path, wheel_dirs: Iterable[str]) -> None:
    for wheel_dir in wheel_dirs:
        path = Path(wheel_dir).expanduser().resolve()
        if not path.is_dir():
            continue
        for wheel in sorted(path.glob("*.whl")):
            shutil.copy2(wheel, dest_dir / wheel.name)


def wheel_distribution_name(wheel_path: Path) -> Optional[str]:
    with zipfile.ZipFile(wheel_path, "r") as zf:
        metadata_name = next((name for name in zf.namelist() if name.endswith(".dist-info/METADATA")), None)
        if not metadata_name:
            return None
        data = zf.read(metadata_name).decode("utf-8", errors="ignore")
    for line in data.splitlines():
        if line.startswith("Name:"):
            return canonicalize_name(line.split(":", 1)[1].strip())
    return None


def component_setup(repo_root: Path):
    sys.path.insert(0, str(repo_root / "scripts" / "reaper" / "_internal"))
    import stemwerk_component_setup as setup

    return setup


def rocm_profile_contract(repo_root: Path, rocm_profile: Optional[str]) -> tuple[str, dict]:
    """Name and contract entry of a supported ROCm profile."""
    name = rocm_profile or DEFAULT_ROCM_PROFILE
    profiles = component_setup(repo_root).DRUMSEP_ROCM_PROFILES
    if name not in profiles:
        raise SystemExit(f"unknown ROCm profile {name}; the runtime contract has: {', '.join(sorted(profiles))}")
    return name, profiles[name]


def main_rocm_pins(repo_root: Path, rocm_profile: Optional[str]) -> Dict[str, str]:
    """Exact main runtime pins for a ROCm profile that fixes the main torch stack, else {}.

    For most AMD GPUs the bootstrap derives the main torch stack from the
    installed ROCm release, so a wheelhouse cannot carry it. The versions and
    constraints come from the bootstrap itself; nothing is repeated here.
    """
    _, profile = rocm_profile_contract(repo_root, rocm_profile)
    text = (repo_root / "scripts" / "reaper" / "STEMwerk_Bootstrap_Linux.sh").read_text(encoding="utf-8")
    shell = dict(re.findall(r'^([A-Z0-9_]+)="([^"$]*)"$', text, re.M))
    slug = profile["index_url"].rstrip("/").rsplit("/", 1)[-1]
    stack = {
        name: f"{shell.get(f'ROCM7_GFX1201_{name.upper()}_VERSION')}+{slug}" for name in TORCH_REQUIREMENTS
    }
    if any(stack[name] != profile[name] for name in TORCH_REQUIREMENTS):
        return {}
    _, found, block = text.partition('CONSTRAINTS_FILE="${RUNTIME_BASE}/state/pip_constraints.txt"')
    block = block.partition('} > "${CONSTRAINTS_FILE}"')[0]
    pins = dict(stack)
    for name, version in re.findall(r'^\s*echo "([A-Za-z0-9_.-]+)==([^"]+)"$', block, re.M):
        variable = re.fullmatch(r"\$\{([A-Z0-9_]+)\}", version)
        pins[canonicalize_name(name)] = shell.get(variable.group(1), "") if variable else version
    pins["imageio-ffmpeg"] = shell.get("PINNED_IMAGEIO_FFMPEG_VERSION", "")
    pins.update({canonicalize_name(name): version for name, version
                 in component_setup(repo_root)._expected_main_pins().items()})
    required = {*TORCH_REQUIREMENTS, "audio-separator", "imageio-ffmpeg", "librosa", "llvmlite", "numba", "numpy",
                "onnx", "onnx2torch", "onnxruntime"}
    if not found or not required <= pins.keys() or not all(re.fullmatch(r"\d[\w.+]*", v) for v in pins.values()):
        raise SystemExit("cannot read the main ROCm pins from the Linux bootstrap")
    return pins


def wheelhouse_spec(repo_root: Path, runtime: str, backend: str, rocm_profile: Optional[str] = None) -> WheelhouseSpec:
    """The specification for one wheelhouse. Only ROCm has more than one profile."""
    spec = SPECS[(runtime, backend)]
    if backend != "rocm":
        if rocm_profile:
            raise SystemExit("--rocm-profile needs --backend rocm")
        return spec
    _, profile = rocm_profile_contract(repo_root, rocm_profile)
    if runtime == "drumsep":
        others = tuple(req for req in spec.requirements if requirement_name(req) not in TORCH_REQUIREMENTS)
        torch = tuple(f"{name}=={profile[name]}" for name in TORCH_REQUIREMENTS)
        return replace(spec, requirements=others + torch, index_url=profile["index_url"])
    pins = main_rocm_pins(repo_root, rocm_profile)
    if not pins:
        return spec
    return WheelhouseSpec(requirements=tuple(f"{name}=={version}" for name, version in pins.items()),
                          index_url=profile["index_url"])


def contract_pins(repo_root: Path, runtime: str, backend: str, rocm_profile: Optional[str] = None) -> Dict[str, str]:
    """Exact DrumSep pins from the authoritative production contract.

    The DrumSep runtime installs every one of these with a digest-bound
    constraint file, so the wheelhouse must carry exactly these versions.
    """
    if runtime != "drumsep":
        return {}
    setup = component_setup(repo_root)
    if backend == "rocm":
        text = setup.drumsep_constraints_text("rocm", rocm_profile_contract(repo_root, rocm_profile)[0])
    else:
        text = setup.drumsep_constraints_text("cpu")
    pins = {}
    for line in text.splitlines():
        name, _, version = line.partition("==")
        pins[canonicalize_name(name)] = version
    return pins


def wheel_identity(wheel_path: Path) -> Optional[tuple[str, Version]]:
    parts = wheel_path.name[:-4].split("-")
    try:
        return canonicalize_name(parts[0]), Version(parts[1])
    except (IndexError, InvalidVersion):
        return None


def build_closure(out_dir: Path, spec: WheelhouseSpec, roots: List[Requirement], pins: Dict[str, str],
                  skipped: Set[str]) -> None:
    """Close the wheelhouse over every applicable requirement specifier.

    A distribution is satisfied only when some wheel in the house matches the
    requirement's full specifier (and the contract pin, when one exists).
    Otherwise a matching version is added beside any version already present,
    so the bootstrap tools and runtime requirements can each be met (for
    example setuptools for pip/wheel and setuptools<82 for CPU torch).
    """
    expanded: Set[str] = set()
    queue: List[Requirement] = list(roots)
    seen: Set[str] = set()
    while queue:
        req = queue.pop(0)
        if not requirement_applies(req):
            continue
        name = canonicalize_name(req.name)
        if name in skipped or str(req) in seen:
            continue
        seen.add(str(req))
        pin = pins.get(name)
        if pin is not None and not req.specifier.contains(Version(pin), prereleases=True):
            raise SystemExit(f"contract pin {name}=={pin} does not satisfy {req}")

        def matching() -> List[Path]:
            found = []
            for wheel_path in sorted(out_dir.glob("*.whl")):
                ident = wheel_identity(wheel_path)
                if ident and ident[0] == name and req.specifier.contains(ident[1], prereleases=True) and (
                        pin is None or ident[1] == Version(pin)):
                    found.append(wheel_path)
            return found

        candidates = matching()
        if not candidates:
            run_pip_download(f"{name}=={pin}" if pin else f"{name}{req.specifier}", out_dir, spec)
            candidates = matching()
            if not candidates:
                raise SystemExit(f"no wheel satisfies {req}")
        chosen = max(candidates, key=lambda w: wheel_identity(w)[1])
        if chosen.name in expanded:
            continue
        expanded.add(chosen.name)
        queue.extend(extract_requirements_from_wheel(chosen))


def download_main_rocm(out_dir: Path, spec: WheelhouseSpec, pins: Dict[str, str]) -> None:
    """Fill the main wheelhouse with pip's own resolver, in the bootstrap's order.

    The numpy 1.x pin rules out the newest release of several dependencies.
    Only a resolver that can step back to an older release finds a set that
    fits together. pip evaluates markers for the interpreter that runs it.
    """
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("the main ROCm wheelhouse must be built with CPython 3.12, the version it is for")
    constraints = out_dir.parent / f".{out_dir.name}-constraints.txt"
    constraints.write_text("".join(f"{n}=={v}\n" for n, v in pins.items()), encoding="utf-8")
    torch = [f"{name}=={pins[name]}" for name in TORCH_REQUIREMENTS]
    others = [f"{name}=={version}" for name, version in pins.items() if name not in TORCH_REQUIREMENTS]
    cmd = [sys.executable, "-m", "pip", "download", "--dest", str(out_dir), *TARGET_PLATFORM_ARGS,
           *TORCH_PLATFORM_ARGS, "--find-links", str(out_dir), "-c", str(constraints)]
    try:
        # setuptools and wheel also build the bundled stemwerk-core, which needs soundfile.
        subprocess.run([*cmd, "--index-url", spec.index_url, *torch], check=True)
        subprocess.run([*cmd, *torch, *others, "soundfile", "setuptools>=68", "wheel"], check=True)
    finally:
        constraints.unlink(missing_ok=True)


def verify_main_rocm_steps(out_dir: Path, pins: Dict[str, str]) -> None:
    """Resolve each main bootstrap step offline against the house."""
    def pinned(*names: str) -> List[str]:
        return [f"{name}=={pins[name]}" for name in names]

    verify_steps(out_dir, pins, lambda c: (
        ("bootstrap tools", ["pip", "setuptools", "wheel"], []),
        ("torch stack", pinned(*TORCH_REQUIREMENTS, "numpy", "llvmlite", "numba", "librosa"), []),
        ("stemwerk-core", ["soundfile", "setuptools>=68", "wheel"], c),
        ("audio-separator", pinned("audio-separator"), c),
        ("ONNX Runtime and FFmpeg", pinned("onnxruntime", "imageio-ffmpeg"), c),
    ))


def verify_drumsep_steps(out_dir: Path, pins: Dict[str, str]) -> None:
    """Resolve each production DrumSep bootstrap step offline against the house."""
    torch_roots = [f"{n}=={pins[n]}" for n in ("torch", "torchvision", "torchaudio") if n in pins]
    # Mirrors the production order: audio-separator alone with --no-deps (its
    # Demucs-only diffq edge is unused), then the MDXC roots with constraints.
    mdxc = [f"{n}=={v}" for n, v in pins.items() if n not in {"torch", "torchvision", "torchaudio", "audio-separator"}]
    verify_steps(out_dir, pins, lambda c: (
        ("bootstrap tools", ["pip", "setuptools", "wheel"], []),
        ("torch stack", torch_roots, []),
        ("audio-separator", [f"audio-separator=={pins['audio-separator']}"], ["--no-deps"]),
        ("mdxc closure", torch_roots + mdxc, c),
    ))


def verify_steps(out_dir: Path, pins: Dict[str, str], steps) -> None:
    constraints = out_dir.parent / f".{out_dir.name}-constraints.txt"
    constraints.write_text("".join(f"{n}=={v}\n" for n, v in pins.items()), encoding="utf-8")
    try:
        for label, step_roots, extra in steps(["-c", str(constraints)]):
            cmd = [sys.executable, "-m", "pip", "install", "--isolated", "--disable-pip-version-check",
                   "--dry-run", "--ignore-installed", "--no-index", "--find-links", str(out_dir),
                   "--target", str(out_dir.parent / ".resolver-check"), *TARGET_PLATFORM_ARGS,
                   *TORCH_PLATFORM_ARGS, *extra, *step_roots]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                raise SystemExit(f"wheelhouse does not resolve the {label} step offline:\n{proc.stderr[-2000:]}")
            print(f"resolver check passed: {label}")
    finally:
        constraints.unlink(missing_ok=True)


def main() -> int:
    args = parse_args()
    repo_root = Path(__file__).resolve().parents[1]
    spec = wheelhouse_spec(repo_root, args.runtime, args.backend, args.rocm_profile)
    main_rocm = main_rocm_pins(repo_root, args.rocm_profile) if (args.runtime, args.backend) == ("main", "rocm") else {}
    skipped = {canonicalize_name(name) for name in spec.skipped_dependency_names}
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pins = contract_pins(repo_root, args.runtime, args.backend, args.rocm_profile)
    copy_extra_wheels(out_dir, args.extra_wheel_dir)
    run_bootstrap_downloads(out_dir)

    roots = [Requirement(r) for r in BOOTSTRAP_REQUIREMENTS]
    if pins:
        roots += [Requirement(f"{name}=={version}") for name, version in pins.items()]
    else:
        roots += [Requirement(r) for r in spec.requirements]
    if main_rocm:
        download_main_rocm(out_dir, spec, main_rocm)
        verify_main_rocm_steps(out_dir, main_rocm)
    else:
        build_closure(out_dir, spec, roots, pins, skipped)
    if pins:
        verify_drumsep_steps(out_dir, pins)

    print(f"Wheelhouse ready at {out_dir}")
    print(f"runtime={args.runtime} backend={args.backend} wheels={len(list(out_dir.glob('*.whl')))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
