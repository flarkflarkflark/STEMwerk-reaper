#!/usr/bin/env python3
"""Build a Linux CPython 3.12 x86_64 wheelhouse for STEMwerk installer payloads."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass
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
)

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


def contract_pins(repo_root: Path, runtime: str, backend: str) -> Dict[str, str]:
    """Exact DrumSep pins from the authoritative production contract.

    The DrumSep runtime installs every one of these with a digest-bound
    constraint file, so the wheelhouse must carry exactly these versions.
    """
    if runtime != "drumsep":
        return {}
    sys.path.insert(0, str(repo_root / "scripts" / "reaper" / "_internal"))
    import stemwerk_component_setup as setup

    text = setup.drumsep_constraints_text("rocm", "rocm6.4") if backend == "rocm" else setup.drumsep_constraints_text("cpu")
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


def verify_drumsep_steps(out_dir: Path, pins: Dict[str, str]) -> None:
    """Resolve each production DrumSep bootstrap step offline against the house."""
    constraints = out_dir.parent / f".{out_dir.name}-constraints.txt"
    constraints.write_text("".join(f"{n}=={v}\n" for n, v in pins.items()), encoding="utf-8")
    torch_roots = [f"{n}=={pins[n]}" for n in ("torch", "torchvision", "torchaudio") if n in pins]
    # Mirrors the production order: audio-separator alone with --no-deps (its
    # Demucs-only diffq edge is unused), then the MDXC roots with constraints.
    mdxc = [f"{n}=={v}" for n, v in pins.items() if n not in {"torch", "torchvision", "torchaudio", "audio-separator"}]
    steps = (
        ("bootstrap tools", ["pip", "setuptools", "wheel"], []),
        ("torch stack", torch_roots, []),
        ("audio-separator", [f"audio-separator=={pins['audio-separator']}"], ["--no-deps"]),
        ("mdxc closure", torch_roots + mdxc, ["-c", str(constraints)]),
    )
    try:
        for label, step_roots, extra in steps:
            cmd = [sys.executable, "-m", "pip", "install", "--isolated", "--disable-pip-version-check",
                   "--dry-run", "--ignore-installed", "--no-index", "--find-links", str(out_dir),
                   "--target", str(out_dir.parent / ".resolver-check"), *TARGET_PLATFORM_ARGS, *extra, *step_roots]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                raise SystemExit(f"wheelhouse does not resolve the {label} step offline:\n{proc.stderr[-2000:]}")
            print(f"resolver check passed: {label}")
    finally:
        constraints.unlink(missing_ok=True)


def main() -> int:
    args = parse_args()
    spec = SPECS[(args.runtime, args.backend)]
    skipped = {canonicalize_name(name) for name in spec.skipped_dependency_names}
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    repo_root = Path(__file__).resolve().parents[1]
    pins = contract_pins(repo_root, args.runtime, args.backend)
    copy_extra_wheels(out_dir, args.extra_wheel_dir)
    run_bootstrap_downloads(out_dir)

    roots = [Requirement(r) for r in BOOTSTRAP_REQUIREMENTS]
    if pins:
        roots += [Requirement(f"{name}=={version}") for name, version in pins.items()]
    else:
        roots += [Requirement(r) for r in spec.requirements]
    build_closure(out_dir, spec, roots, pins, skipped)
    if pins:
        verify_drumsep_steps(out_dir, pins)

    print(f"Wheelhouse ready at {out_dir}")
    print(f"runtime={args.runtime} backend={args.backend} wheels={len(list(out_dir.glob('*.whl')))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
