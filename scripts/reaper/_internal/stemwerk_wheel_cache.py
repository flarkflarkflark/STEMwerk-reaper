"""Managed, ABI/platform/index-keyed shared wheel cache for STEMwerk environments."""

# Setup may start on the Python 3.9 of Apple, before STEMwerk has its own Python.
from __future__ import annotations

import argparse
import base64
import contextlib
import email.parser
import email.policy
import hashlib
import html
import http.client
import importlib
import json
import os
from pathlib import Path
import platform
import re
import selectors
import shutil
import socket
import socketserver
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, unquote, urlsplit
import zipfile

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None


_TRUTH = {"1", "true", "yes", "on"}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TORCH_CORE_PACKAGES = frozenset({"torch", "torchvision", "torchaudio"})
_TRITON_CUDA_PACKAGES = frozenset({"triton", "pytorch-triton"})
_TRITON_ROCM_PACKAGES = frozenset({"triton-rocm", "pytorch-triton-rocm"})
_DIRECTML_PACKAGES = frozenset({"torch-directml"})
_ACCELERATOR_EXACT_PACKAGES = frozenset({
    "cuda-toolkit",
    "cuda-bindings",
    "cuda-pathfinder",
    "cuda-python",
    "cudnn",
    "nccl",
    "cupy",
})
_BACKEND_LOCAL_PACKAGES = frozenset(
    _TORCH_CORE_PACKAGES | _TRITON_CUDA_PACKAGES | _TRITON_ROCM_PACKAGES
)
_CUDA_PKG_SUFFIX_RE = re.compile(r"-cu(\d+)$")


def _canonicalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", str(name or "")).strip().lower()


def _is_accelerator_dependency(pkg_name: str) -> str | None:
    """Return accelerator family ('cuda', 'rocm', 'directml') if pkg is accelerator-only."""
    pkg = _canonicalize_name(pkg_name)
    if not pkg:
        return None
    if pkg in _TRITON_ROCM_PACKAGES or pkg == "rocm" or pkg.startswith(("rocm-", "hip-")):
        return "rocm"
    if pkg in _DIRECTML_PACKAGES:
        return "directml"
    if (
        pkg in _TRITON_CUDA_PACKAGES
        or pkg in _ACCELERATOR_EXACT_PACKAGES
        or pkg.startswith(("nvidia-", "cuda-", "cupy-"))
    ):
        return "cuda"
    return None


def _cuda_slug_major(slug: str) -> str | None:
    m = re.match(r"^cu(\d+)", slug)
    if not m:
        return None
    digits = m.group(1)
    # cu128 -> "12", cu130 -> "13", cu12 -> "12"
    return digits[:2] if len(digits) >= 2 else digits


def _packaging():
    """Return (Requirement, InvalidRequirement, Marker, Version, InvalidVersion)."""
    try:
        from packaging.markers import Marker
        from packaging.requirements import InvalidRequirement, Requirement
        from packaging.version import InvalidVersion, Version
    except ImportError:
        from pip._vendor.packaging.markers import Marker
        from pip._vendor.packaging.requirements import InvalidRequirement, Requirement
        from pip._vendor.packaging.version import InvalidVersion, Version
    return Requirement, InvalidRequirement, Marker, Version, InvalidVersion


def _torch_profile_slug(slug: str) -> bool:
    """Slugs that may legitimately carry a backend-specific torch family."""
    return bool(slug) and slug != "pypi"


def _backend_policy_violation(pkg: str, ver: str, slug: str, plat: str) -> str | None:
    """Filename-identity backend policy for one distribution in one bucket."""
    is_darwin = plat.startswith("darwin_")
    local_tag = ver.split("+", 1)[1].strip().lower() if "+" in ver else ""
    acc_kind = _is_accelerator_dependency(pkg)
    if acc_kind is not None:
        if slug in {"pypi", "cpu"}:
            return "accelerator_distribution"
        if slug.startswith("cu"):
            if acc_kind != "cuda":
                return "accelerator_family_mismatch"
            if local_tag and local_tag != slug:
                return "local_tag_mismatch"
            slug_major = _cuda_slug_major(slug)
            pkg_cu = _CUDA_PKG_SUFFIX_RE.search(pkg)
            if slug_major and pkg_cu:
                cu_digits = pkg_cu.group(1)
                if (cu_digits[:2] if len(cu_digits) >= 2 else cu_digits) != slug_major:
                    return "cuda_major_mismatch"
            if slug_major and pkg == "cuda-toolkit":
                ver_major = re.match(r"^(\d+)", ver)
                if ver_major and ver_major.group(1) != slug_major:
                    return "cuda_major_mismatch"
            return None
        if slug.startswith("rocm"):
            if acc_kind != "rocm":
                return "accelerator_family_mismatch"
            return None if (not local_tag or local_tag == slug) else "local_tag_mismatch"
        if slug == "directml":
            return None if acc_kind == "directml" else "accelerator_family_mismatch"
        if acc_kind in {"rocm", "directml"}:
            return "accelerator_family_mismatch"
        return None if (not local_tag or local_tag == slug) else "local_tag_mismatch"

    if pkg in _TORCH_CORE_PACKAGES:
        if slug == "pypi":
            return None if (is_darwin and not local_tag) else "torch_in_shared_bucket"
        if slug == "cpu":
            ok = local_tag in {"", "cpu"} if is_darwin else local_tag == "cpu"
            return None if ok else "local_tag_mismatch"
        if slug.startswith(("cu", "rocm")):
            return None if local_tag == slug else "local_tag_mismatch"
        if slug == "directml":
            return None if local_tag in {"", "cpu"} else "local_tag_mismatch"
        # Custom CUDA PyPI index slugs (e.g. pypi.org-<hash>) allow untagged CUDA torch
        if local_tag:
            return None if local_tag == slug else "local_tag_mismatch"
        return None

    if local_tag and slug == "pypi":
        return "local_tag_in_shared_bucket"
    if local_tag and (slug == "cpu" or slug.startswith(("cu", "rocm"))):
        return None if local_tag == slug else "local_tag_mismatch"
    return None


def _metadata_policy_violation(
    pkg: str,
    ver: str,
    wheel_metadata: dict,
    slug: str,
    plat: str,
    *,
    expected_abi: str,
    target_env: dict | None = None,
    extras=(),
) -> str | None:
    """Validated-identity and dependency policy for one parsed wheel."""
    _, _, _, Version, InvalidVersion = _packaging()
    meta_name = _canonicalize_name(wheel_metadata.get("name", ""))
    meta_ver = str(wheel_metadata.get("version", "")).strip()
    if not meta_name or not meta_ver:
        return "metadata_identity_missing"
    if meta_name != pkg:
        return "metadata_name_mismatch"
    try:
        if Version(meta_ver) != Version(ver):
            return "metadata_version_mismatch"
    except InvalidVersion:
        return "metadata_version_invalid"
    return _requires_dist_violation(
        wheel_metadata.get("requires_dist", ()), slug, plat,
        expected_abi=expected_abi, target_env=target_env, extras=extras,
    )


def _wheel_compatible_with_bucket(
    filename: str,
    expected_index_slug: str,
    *,
    expected_platform: str = "",
    wheel_metadata: dict | None = None,
    expected_abi: str = "cp312",
    target_env: dict | None = None,
    extras=(),
) -> bool:
    """Reject backend-incompatible, untagged accelerator, and mismatched dependency wheels."""
    parsed = parse_wheel_filename(filename)
    if not parsed:
        return False
    pkg, ver, _, _, _ = parsed
    slug = (expected_index_slug or "pypi").strip().lower()
    plat = (expected_platform or "").strip().lower()
    if wheel_metadata is not None and _metadata_policy_violation(
        pkg, ver, wheel_metadata, slug, plat,
        expected_abi=expected_abi, target_env=target_env, extras=extras,
    ):
        return False
    return _backend_policy_violation(pkg, ver, slug, plat) is None


def _marker_environment_for(expected_abi: str, expected_platform: str) -> dict[str, str]:
    py_ver = "3.12"
    m = re.match(r"^cp(\d)(\d+)$", str(expected_abi or ""))
    if m:
        py_ver = f"{m.group(1)}.{m.group(2)}"
    plat = (expected_platform or "").lower()
    if plat.startswith("win_"):
        sys_plat, os_name, sys_name = "win32", "nt", "Windows"
        machine = "AMD64" if "amd64" in plat else "ARM64"
    elif plat.startswith("darwin_"):
        sys_plat, os_name, sys_name = "darwin", "posix", "Darwin"
        machine = "arm64" if "arm64" in plat else "x86_64"
    else:
        sys_plat, os_name, sys_name = "linux", "posix", "Linux"
        machine = "aarch64" if "aarch64" in plat else "x86_64"
    return {
        "python_version": py_ver,
        "python_full_version": f"{py_ver}.0",
        "sys_platform": sys_plat,
        "os_name": os_name,
        "platform_system": sys_name,
        "platform_machine": machine,
        "platform_release": "",
        "platform_version": "",
        "implementation_name": "cpython",
        "implementation_version": f"{py_ver}.0",
        "platform_python_implementation": "CPython",
        "extra": "",
    }


def _requirement_applies(req, env: dict, extras) -> bool:
    """True when the requirement applies to the target for any requested extra.

    Marker evaluation errors are not treated as "does not apply"; they raise
    and the caller rejects the artifact.
    """
    if req.marker is None:
        return True
    for extra in ("", *sorted({_canonicalize_name(e) for e in extras if e})):
        if req.marker.evaluate({**env, "extra": extra}):
            return True
    return False


def _requires_dist_violation(
    requires_dist,
    slug: str,
    plat: str,
    *,
    expected_abi: str = "cp312",
    target_env: dict | None = None,
    extras=(),
) -> str | None:
    Requirement, InvalidRequirement, _, _, _ = _packaging()
    env = dict(target_env or _marker_environment_for(expected_abi, plat))
    target_plat = str(env.get("sys_platform", ""))
    for raw in requires_dist:
        text = str(raw or "").strip()
        if not text:
            return "requirement_empty"
        try:
            req = Requirement(text)
            applies = _requirement_applies(req, env, extras)
        except InvalidRequirement:
            return "requirement_malformed"
        except Exception:
            return "requirement_marker_invalid"
        # A later resolver may enable an extra or evaluate a different marker.
        # Never pass wheels with external dependency URLs to local resolution.
        if req.url:
            return "direct_reference_dependency"
        if not applies:
            continue
        acc_kind = _is_accelerator_dependency(req.name)
        if acc_kind is None:
            continue
        if target_plat == "darwin":
            return "accelerator_dependency_on_darwin"
        if slug in {"cpu", "pypi"}:
            return "accelerator_dependency"
        if slug.startswith("rocm") and acc_kind in {"cuda", "directml"}:
            return "accelerator_family_mismatch"
        if slug.startswith("cu") and acc_kind in {"rocm", "directml"}:
            return "accelerator_family_mismatch"
        if slug == "directml" and acc_kind in {"cuda", "rocm"}:
            return "accelerator_family_mismatch"
    return None


def _requires_dist_compatible(
    requires_dist: list[str] | tuple[str, ...],
    slug: str,
    plat: str,
    *,
    expected_abi: str = "cp312",
    target_env: dict | None = None,
    extras=(),
) -> bool:
    return _requires_dist_violation(
        requires_dist, slug, plat, expected_abi=expected_abi, target_env=target_env, extras=extras
    ) is None


_PYTHON_ENV_DROP = frozenset({
    "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONINSPECT",
    "PYTHONSAFEPATH", "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__",
})


def _isolated_pip_env() -> dict[str, str]:
    """Environment for every resolver subprocess.

    pip reads index, find-links, constraint and requirement settings from
    PIP_* variables and from global, site and user configuration files. None
    of those are part of the authorized artifact set, so every one of them is
    removed; PIP_CONFIG_FILE=os.devnull makes pip skip all configuration
    files, and --isolated (added to each pip command) ignores the environment.
    """
    env = {
        k: v for k, v in os.environ.items()
        if not k.upper().startswith("PIP_") and k.upper() not in _PYTHON_ENV_DROP
    }
    env.update({
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_INPUT": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    return env


def _pip(python_exe: str, subcommand: str, *args: str) -> list[str]:
    # --isolated also ignores PIP_DISABLE_PIP_VERSION_CHECK, so the self
    # version check (a network request) is disabled on the command line.
    return [str(python_exe), "-m", "pip", subcommand, "--isolated", "--disable-pip-version-check", *args]


_PROXY_ENV = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"})


def _run_pip(command: list[str], *, cwd: Path, capture: bool = False,
             guard: "_OriginGuard | None" = None) -> subprocess.CompletedProcess:
    env = _isolated_pip_env()
    if guard is not None:
        # Every request pip makes is tunnelled through the origin guard; no
        # environment proxy setting may route around it.
        env = {k: v for k, v in env.items() if k.upper() not in _PROXY_ENV}
        command = [*command[:6], f"--proxy={guard.url}", *command[6:]]
    if capture:
        return subprocess.run(command, cwd=str(cwd), env=env, capture_output=True, text=True)
    return subprocess.run(command, cwd=str(cwd), env=env, stdout=sys.stderr)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def normalize_platform(system: str | None = None, machine: str | None = None) -> str:
    sys_name = (system or platform.system() or "").strip().lower()
    arch = (machine or platform.machine() or "").strip().lower()
    if arch in {"amd64", "x64"}:
        arch = "x86_64"
    elif arch in {"aarch64", "arm64"}:
        arch = "arm64" if sys_name == "darwin" else "aarch64"
    if sys_name == "darwin":
        return f"darwin_{arch or 'arm64'}"
    if sys_name == "windows":
        return f"win_{'amd64' if arch in {'x86_64', ''} else arch}"
    return f"{sys_name or 'linux'}_{arch or 'x86_64'}"


def python_abi_info(python_exe: str | Path) -> tuple[str, str, str]:
    py = str(python_exe)
    code = (
        "import platform, sys; "
        "print(f'cp{sys.version_info[0]}{sys.version_info[1]}|{platform.system()}|{platform.machine()}')"
    )
    proc = subprocess.run([py, "-c", code], capture_output=True, text=True, check=True, timeout=10)
    raw = proc.stdout.strip().splitlines()[-1]
    abi, sys_name, arch = raw.split("|", 2)
    return abi, sys_name, arch


_TARGET_INFO_CODE = r"""
import json, os, platform, sys
try:
    from packaging.tags import sys_tags
except ImportError:
    from pip._vendor.packaging.tags import sys_tags
tags = [str(tag) for tag in sys_tags()]
impl = sys.implementation.version
iver = "{0.major}.{0.minor}.{0.micro}".format(impl)
if impl.releaselevel != "final":
    iver += impl.releaselevel[0] + str(impl.serial)
print(json.dumps({
    "abi": "cp%d%d" % sys.version_info[:2],
    "system": platform.system(),
    "machine": platform.machine(),
    "env": {
        "implementation_name": sys.implementation.name,
        "implementation_version": iver,
        "os_name": os.name,
        "platform_machine": platform.machine(),
        "platform_release": platform.release(),
        "platform_system": platform.system(),
        "platform_version": platform.version(),
        "python_full_version": platform.python_version(),
        "platform_python_implementation": platform.python_implementation(),
        "python_version": ".".join(platform.python_version_tuple()[:2]),
        "sys_platform": sys.platform,
    },
    "tags": tags,
}))
"""


def python_target_info(python_exe: str | Path) -> dict:
    """ABI, platform and PEP 508 marker environment of the target interpreter."""
    proc = subprocess.run(
        [str(python_exe), "-I", "-B", "-c", _TARGET_INFO_CODE],
        capture_output=True, text=True, check=True, timeout=20, env=_isolated_pip_env(),
    )
    info = json.loads(proc.stdout.strip().splitlines()[-1])
    if not isinstance(info, dict) or not isinstance(info.get("env"), dict):
        raise ValueError("wheelcache_target_identity_invalid")
    if not isinstance(info.get("tags"), list) or not info["tags"]:
        raise ValueError("wheelcache_target_identity_invalid")
    return info


# Exact supported-tag sets of target interpreters seen by this process, keyed
# by (abi, platform). When present they decide wheel eligibility; the
# approximation below is only for inventory without a target interpreter.
_TARGET_TAGS: dict[tuple[str, str], frozenset[str]] = {}


def register_target_tags(expected_abi: str, expected_platform: str, tags) -> None:
    _TARGET_TAGS[(expected_abi, expected_platform)] = frozenset(str(t) for t in tags)


def normalize_index_slug(index_url: str | None, backend: str = "") -> str:
    if not index_url:
        return "pypi"
    parsed = urlsplit(str(index_url).strip())
    path = parsed.path.strip("/")
    if parsed.netloc == "download.pytorch.org" and path.startswith("whl/"):
        slug = path[4:].strip("/") or "pytorch"
        return re.sub(r"[^A-Za-z0-9._-]+", "_", slug)
    if backend and backend in path:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", backend)
    digest = hashlib.sha256(str(index_url).strip().encode("utf-8")).hexdigest()[:12]
    host = re.sub(r"[^A-Za-z0-9._-]+", "_", parsed.netloc or "index")
    return f"{host}-{digest}"


def cache_root(base: str | Path | None = None, explicit: str | Path | None = None) -> Path:
    if explicit:
        return Path(explicit)
    env_dir = os.environ.get("STEMWERK_WHEEL_CACHE_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if base:
        return Path(base) / "wheelcache"
    raise ValueError("missing_wheelcache_root")


def bucket_dir(root: Path, py_abi: str, plat: str, index_slug: str) -> Path:
    return root / f"{py_abi}-{plat}" / index_slug


def _reject_symlinked_path(path: Path, stop: Path | None = None) -> None:
    """Refuse a bucket path whose own entry or any ancestor below stop is a symlink."""
    current = path
    while True:
        if current.is_symlink():
            raise ValueError(f"wheelcache_unsafe_bucket:{path}")
        if stop is not None and current == stop:
            return
        if current.parent == current:
            return
        current = current.parent


@contextlib.contextmanager
def _lock_one(bucket: Path, *, exclusive: bool):
    if exclusive:
        bucket.mkdir(parents=True, exist_ok=True)
    elif not bucket.is_dir():
        yield
        return
    if bucket.is_symlink():
        raise ValueError(f"wheelcache_unsafe_bucket:{bucket}")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(bucket / ".lock"), flags, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        elif msvcrt is not None:
            # msvcrt offers only exclusive byte-range locks: readers serialize too.
            os.lseek(fd, 0, os.SEEK_SET)
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    time.sleep(0.2)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            raise ValueError("wheelcache_lock_unavailable")
    finally:
        os.close(fd)


@contextlib.contextmanager
def bucket_lock(bucket: Path):
    with _lock_one(bucket, exclusive=True):
        yield


@contextlib.contextmanager
def _bucket_locks(primary: Path, shared: list[Path]):
    """Exclusive primary lock plus shared sibling locks, taken in one global order.

    A single sorted acquisition order prevents two operations whose primary
    and sibling buckets are swapped from deadlocking, and shared sibling locks
    give staging a consistent view of a sibling bucket against its writer.
    """
    wanted = {primary: True}
    for path in shared:
        wanted.setdefault(path, False)
    with contextlib.ExitStack() as stack:
        for path in sorted(wanted, key=lambda item: str(item)):
            stack.enter_context(_lock_one(path, exclusive=wanted[path]))
        yield


def _clean_interrupted_staging(bucket: Path) -> None:
    """Remove only private staging directories abandoned under the bucket lock."""
    for entry in bucket.iterdir():
        if entry.name.startswith((".tmp-verified-", ".tmp-dl-", ".tmp-build-")):
            if not entry.is_symlink() and entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)


def parse_wheel_filename(filename: str) -> tuple[str, str, list[str], list[str], list[str]] | None:
    if not filename.endswith(".whl"):
        return None
    stem = filename[:-4]
    parts = stem.split("-")
    if len(parts) < 5:
        return None
    if len(parts) == 6:
        dist, ver, _build, py_tag, abi_tag, plat_tag = parts
    elif len(parts) == 5:
        dist, ver, py_tag, abi_tag, plat_tag = parts
    else:
        return None
    return (
        re.sub(r"[-_.]+", "-", dist).lower(),
        ver,
        py_tag.split("."),
        abi_tag.split("."),
        plat_tag.split("."),
    )


def _tags_match_target(
    py_tags: list[str],
    abi_tags: list[str],
    plat_tags: list[str],
    expected_abi: str,
    expected_platform: str,
) -> bool:
    exact = _TARGET_TAGS.get((expected_abi, expected_platform))
    if exact is not None:
        return any(f"{p}-{a}-{x}" in exact for p in py_tags for a in abi_tags for x in plat_tags)
    target_minor = re.fullmatch(r"cp3(\d+)", expected_abi or "")
    abi_ok = False
    if expected_abi in abi_tags:
        abi_ok = expected_abi in py_tags or any(t in {"py3", "cp3"} for t in py_tags)
    elif "none" in abi_tags and any(t in {"py3", "py2.py3", expected_abi, "cp3"} for t in py_tags):
        abi_ok = True
    elif "abi3" in abi_tags and target_minor:
        # abi3 wheels declare a minimum CPython version (cp3X); newer floors are incompatible.
        abi_ok = any(
            (m := re.fullmatch(r"cp3(\d*)", t)) and (not m.group(1) or int(m.group(1)) <= int(target_minor.group(1)))
            for t in py_tags
        )
    if not abi_ok:
        return False

    if "any" in plat_tags:
        return True
    if expected_platform == "linux_x86_64":
        return any(t == "linux_x86_64" or (t.startswith(("manylinux", "musllinux")) and t.endswith("x86_64")) for t in plat_tags)
    if expected_platform == "linux_aarch64":
        return any(t == "linux_aarch64" or (t.startswith(("manylinux", "musllinux")) and t.endswith("aarch64")) for t in plat_tags)
    if expected_platform == "darwin_arm64":
        return any(t.startswith("macosx_") and t.endswith(("arm64", "universal2")) for t in plat_tags)
    if expected_platform == "darwin_x86_64":
        return any(t.startswith("macosx_") and t.endswith(("x86_64", "universal2")) for t in plat_tags)
    if expected_platform == "win_amd64":
        return "win_amd64" in plat_tags
    if expected_platform == "win_arm64":
        return "win_arm64" in plat_tags
    return expected_platform in plat_tags


def wheel_matches_target(filename: str, expected_abi: str, expected_platform: str) -> bool:
    parsed = parse_wheel_filename(filename)
    if not parsed:
        return False
    _, _, py_tags, abi_tags, plat_tags = parsed
    return _tags_match_target(py_tags, abi_tags, plat_tags, expected_abi, expected_platform)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _parse_headers(text: str):
    """RFC 822 core-metadata/WHEEL parsing: case-insensitive, folded headers."""
    parser = email.parser.HeaderParser(policy=email.policy.compat32)
    message = parser.parsestr(text)
    if message.defects:
        raise ValueError("metadata_header_defect")
    return message


def _header_value(message, name: str) -> str:
    values = message.get_all(name) or []
    if len(values) != 1:
        raise ValueError(f"metadata_header_count:{name}")
    return " ".join(str(values[0]).split())


def _expanded_filename_tags(py_tags, abi_tags, plat_tags) -> set[tuple[str, str, str]]:
    return {(py, abi, plat) for py in py_tags for abi in abi_tags for plat in plat_tags}


def _read_wheel_archive_metadata(path: Path) -> dict | None:
    """Parse and validate wheel identity; return None for any malformed or ambiguous wheel.

    Required: a valid ZIP, exactly one top-level .dist-info directory named
    for the filename's distribution and version, a WHEEL file with
    Wheel-Version 1.x and a nonempty Tag set equal to the filename tags, and a
    METADATA file with one Metadata-Version, Name and Version. Every
    Requires-Dist must parse; evaluation happens per target in the policy.
    """
    if path.is_symlink() or not path.is_file():
        return None
    parsed = parse_wheel_filename(path.name)
    if not parsed:
        return None
    pkg, ver, py_tags, abi_tags, plat_tags = parsed
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if zf.testzip() is not None:
                return None
            names = zf.namelist()
            if len(names) != len(set(names)):
                return None
            for name in names:
                if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                    return None
            dist_infos = sorted({
                name.split("/", 1)[0] for name in names
                if "/" in name and name.split("/", 1)[0].endswith(".dist-info")
            })
            if len(dist_infos) != 1:
                return None
            dist_info = dist_infos[0]
            di_name, _, di_ver = dist_info[: -len(".dist-info")].rpartition("-")
            if _canonicalize_name(di_name) != pkg:
                return None
            wheel_file = f"{dist_info}/WHEEL"
            meta_file = f"{dist_info}/METADATA"
            if wheel_file not in names or meta_file not in names:
                return None
            wheel_msg = _parse_headers(zf.read(wheel_file).decode("utf-8"))
            wheel_version = _header_value(wheel_msg, "Wheel-Version")
            if not re.fullmatch(r"1\.\d+", wheel_version):
                return None
            wheel_tags = []
            for raw in wheel_msg.get_all("Tag") or []:
                parts = " ".join(str(raw).split()).split("-")
                if len(parts) != 3 or not all(parts):
                    return None
                wheel_tags.append(tuple(parts))
            if not wheel_tags or set(wheel_tags) != _expanded_filename_tags(py_tags, abi_tags, plat_tags):
                return None
            meta_msg = _parse_headers(zf.read(meta_file).decode("utf-8"))
            _header_value(meta_msg, "Metadata-Version")
            name_val = _header_value(meta_msg, "Name")
            ver_val = _header_value(meta_msg, "Version")
            requires_dist = [" ".join(str(v).split()) for v in (meta_msg.get_all("Requires-Dist") or [])]
            _, _, _, Version, InvalidVersion = _packaging()
            try:
                if Version(di_ver) != Version(ver_val):
                    return None
            except InvalidVersion:
                return None
            return {
                "name": name_val,
                "version": ver_val,
                "requires_dist": requires_dist,
                "wheel_tags": wheel_tags,
            }
    except (zipfile.BadZipFile, OSError, ValueError, UnicodeError, KeyError, RuntimeError):
        return None


def _verify_zip_wheel(
    path: Path,
    *,
    expected_abi: str | None = None,
    expected_platform: str | None = None,
) -> dict | None:
    info = _read_wheel_archive_metadata(path)
    if info is None:
        return None
    if expected_abi and expected_platform:
        if not any(
            _tags_match_target([py], [abi], [plat], expected_abi, expected_platform)
            for py, abi, plat in info["wheel_tags"]
        ):
            return None
    return info


def meta_path_for(whl_path: Path) -> Path:
    return whl_path.with_name(whl_path.name + ".meta.json")


def _quarantine_wheel(whl_path: Path) -> None:
    for p in (whl_path, meta_path_for(whl_path)):
        with contextlib.suppress(OSError):
            p.unlink()


def verify_cached_wheel(
    whl_path: Path,
    expected_abi: str,
    expected_platform: str,
    expected_index_slug: str,
    *,
    quarantine: bool = True,
) -> bool:
    meta_path = meta_path_for(whl_path)
    if whl_path.is_symlink() or not whl_path.is_file() or meta_path.is_symlink() or not meta_path.is_file():
        if quarantine:
            _quarantine_wheel(whl_path)
        return False
    if not wheel_matches_target(whl_path.name, expected_abi, expected_platform):
        return False
    if not _wheel_compatible_with_bucket(
        whl_path.name, expected_index_slug, expected_platform=expected_platform
    ):
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        st = whl_path.stat()
        if (
            meta.get("filename") != whl_path.name
            or int(meta.get("size", -1)) != st.st_size
            or meta.get("py_abi") != expected_abi
            or meta.get("platform") != expected_platform
            or meta.get("index_slug") != expected_index_slug
        ):
            if quarantine:
                _quarantine_wheel(whl_path)
            return False
        wheel_info = _verify_zip_wheel(
            whl_path, expected_abi=expected_abi, expected_platform=expected_platform
        )
        if wheel_info is None:
            if quarantine:
                _quarantine_wheel(whl_path)
            return False
        if not _wheel_compatible_with_bucket(
            whl_path.name,
            expected_index_slug,
            expected_platform=expected_platform,
            wheel_metadata=wheel_info,
            expected_abi=expected_abi,
        ):
            return False
        if _sha256_file(whl_path) != meta.get("sha256"):
            if quarantine:
                _quarantine_wheel(whl_path)
            return False
        return True
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        if quarantine:
            _quarantine_wheel(whl_path)
        return False


def parse_spec_requirement(spec: str) -> tuple[str, str | None] | None:
    text = str(spec or "").strip()
    if not text or text.startswith("-"):
        return None
    text = re.sub(r"\[[^\]]*\]", "", text)
    if "==" in text:
        name, ver = text.split("==", 1)
        ver = ver.split(";", 1)[0].strip()
        return re.sub(r"[-_.]+", "-", name.strip()).lower(), ver
    if text.endswith(".whl") and Path(text).name:
        parsed = parse_wheel_filename(Path(text).name)
        if parsed:
            return parsed[0], parsed[1]
    name = re.split(r"[<>=!~;\s]+", text, maxsplit=1)[0]
    return re.sub(r"[-_.]+", "-", name.strip()).lower(), None


def inspect_cached_wheel_metadata(
    whl_path: Path,
    expected_abi: str,
    expected_platform: str,
    expected_index_slug: str,
) -> tuple[bool, str, int | None]:
    """Read-only metadata and size check for informational cache inventory.

    Never deletes, quarantines, repairs, writes metadata, decompresses ZIP
    entries, or hashes wheel payloads. Matching metadata and file size is an
    inventory estimate only and does not prove wheel integrity.
    """
    if whl_path.is_symlink() or not whl_path.is_file():
        return False, "invalid_wheel_entry", None
    if not wheel_matches_target(whl_path.name, expected_abi, expected_platform):
        return False, "incompatible_target", None
    if not _wheel_compatible_with_bucket(
        whl_path.name, expected_index_slug, expected_platform=expected_platform
    ):
        return False, "incompatible_backend", None
    meta_path = meta_path_for(whl_path)
    if meta_path.is_symlink():
        return False, "unsafe_metadata", None
    if not meta_path.is_file():
        return False, "missing_metadata", None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False, "malformed_metadata", None
    if not isinstance(meta, dict):
        return False, "malformed_metadata", None
    size_val = meta.get("size")
    sha_val = meta.get("sha256")
    verified_at = meta.get("verified_at")
    if (
        meta.get("filename") != whl_path.name
        or not isinstance(size_val, int)
        or isinstance(size_val, bool)
        or size_val < 0
        or not isinstance(sha_val, str)
        or not _SHA256_RE.fullmatch(sha_val)
        or meta.get("py_abi") != expected_abi
        or meta.get("platform") != expected_platform
        or meta.get("index_slug") != expected_index_slug
        or ("verified_at" in meta and (not isinstance(verified_at, int) or isinstance(verified_at, bool) or verified_at < 0))
    ):
        return False, "invalid_metadata", None
    try:
        st = whl_path.stat()
    except OSError:
        return False, "stat_failed", None
    if size_val != st.st_size:
        return False, "size_mismatch", None
    return True, "metadata_matched", st.st_size


def list_estimated_wheels(
    bucket: Path,
    expected_abi: str,
    expected_platform: str,
    expected_index_slug: str,
) -> dict:
    """Read-only bucket scan returning metadata-estimated wheels without mutation."""
    wheels = {}
    unverified = []
    invalid_metadata = 0
    if bucket.is_symlink() or not bucket.is_dir():
        return {"wheels": wheels, "unverified": unverified, "invalid_metadata": invalid_metadata}
    for whl in sorted(bucket.glob("*.whl")):
        ok, reason, size = inspect_cached_wheel_metadata(
            whl, expected_abi, expected_platform, expected_index_slug
        )
        if ok and size is not None:
            parsed = parse_wheel_filename(whl.name)
            if parsed:
                wheels[whl.name] = {
                    "path": whl,
                    "pkg": parsed[0],
                    "version": parsed[1],
                    "size": size,
                }
                continue
        unverified.append({"name": whl.name, "reason": reason})
        if reason not in {"incompatible_target", "incompatible_backend"}:
            invalid_metadata += 1
    return {"wheels": wheels, "unverified": unverified, "invalid_metadata": invalid_metadata}


def list_verified_wheels(
    bucket: Path,
    expected_abi: str,
    expected_platform: str,
    expected_index_slug: str,
    *,
    quarantine: bool = True,
) -> dict:
    verified = {}
    corrupt = []
    if not bucket.is_dir():
        return {"wheels": verified, "corrupt": corrupt}
    for whl in sorted(bucket.glob("*.whl")):
        if verify_cached_wheel(
            whl, expected_abi, expected_platform, expected_index_slug, quarantine=quarantine
        ):
            parsed = parse_wheel_filename(whl.name)
            if parsed:
                verified[whl.name] = {
                    "path": whl,
                    "pkg": parsed[0],
                    "version": parsed[1],
                    "size": whl.stat().st_size,
                }
        elif quarantine and whl.exists() is False:
            corrupt.append(whl.name)
    return {"wheels": verified, "corrupt": corrupt}


def _version_satisfies(spec: str, candidate: str) -> bool:
    """PEP 440 match of one staged version against a root's specifier.

    A public pin (torch==2.5.1) matches local-tagged artifacts (2.5.1+cpu) the
    way pip does; an exact local pin (torch==2.5.1+cpu) matches only itself.
    """
    Requirement, InvalidRequirement, _, Version, InvalidVersion = _packaging()
    try:
        req = Requirement(re.sub(r"\[[^\]]*\]", "", spec, count=1))
        return req.specifier.contains(Version(candidate), prereleases=True)
    except (InvalidRequirement, InvalidVersion):
        return False


def specs_satisfied_by_wheels(specs: list[str], verified_wheels: dict, bundled_dirs: list[Path] | None = None) -> tuple[bool, list[str], int]:
    available = [(info["pkg"], info["version"], info["size"]) for info in verified_wheels.values()]
    for bdir in bundled_dirs or []:
        if not bdir or not Path(bdir).is_dir():
            continue
        for whl in Path(bdir).glob("*.whl"):
            parsed = parse_wheel_filename(whl.name)
            if parsed and whl.is_file():
                available.append((parsed[0], parsed[1], whl.stat().st_size))
    missing = []
    matched_bytes = 0
    for spec in specs:
        req = parse_spec_requirement(spec)
        if not req:
            continue
        pkg, ver = req
        hit = next(
            (sz for apkg, aver, sz in available
             if apkg == pkg and (ver is None or aver == ver or _version_satisfies(spec, aver))),
            None,
        )
        if hit is None:
            missing.append(spec)
        else:
            matched_bytes += hit
    return (len(missing) == 0), missing, matched_bytes


def require_offline_exact_wheels(specs, *, cache_root, py_abi, platform, backend):
    specs = list(specs)
    for spec in specs:
        parsed = parse_spec_requirement(spec)
        if parsed is None or parsed[1] is None:
            raise ValueError(f"wheelcache_offline_miss:{spec}")
    verified = {}
    for bucket_name in dict.fromkeys((backend, "pypi")):
        bucket = bucket_dir(Path(cache_root), py_abi, platform, bucket_name)
        found = list_verified_wheels(
            bucket,
            py_abi,
            platform,
            bucket_name,
            quarantine=False,
        )
        verified.update(found["wheels"])
    ok, missing, matched_bytes = specs_satisfied_by_wheels(specs, verified)
    if not ok:
        raise ValueError("wheelcache_offline_miss:" + ",".join(missing))
    return {"ok": True, "matched_bytes": matched_bytes}


def promote_downloaded_wheels(
    stage_dir: Path,
    bucket: Path,
    py_abi: str,
    plat: str,
    index_slug: str,
    *,
    skip_names: set[str] | frozenset[str] | None = None,
    pinned_constraints: dict[str, str] | None = None,
    known_digests: dict[str, str] | None = None,
    target_env: dict | None = None,
    extras_by_name: dict[str, set[str]] | None = None,
    conflicted: set[str] | frozenset[str] | None = None,
) -> list[Path]:
    staged_entries = sorted(p for p in stage_dir.iterdir() if not p.name.endswith(".whl.meta.json"))
    non_wheels = [
        p.name for p in staged_entries
        if p.is_symlink() or not p.is_file() or not p.name.endswith(".whl")
    ]
    if non_wheels:
        detail = ",".join(non_wheels)
        print(
            f"wheelcache_sdist_unsupported: managed wheelcache requires binary wheels; "
            f"cannot silently discard downloaded non-wheel artifact(s): {detail}",
            file=sys.stderr,
        )
        raise ValueError(f"wheelcache_sdist_unsupported:{detail}")

    skip_set = set(skip_names or ())
    known = dict(known_digests or {})
    prepared = []
    verified_at = int(time.time())
    for whl in staged_entries:
        if conflicted and whl.name in conflicted:
            raise ValueError(f"wheelcache_artifact_conflict:{whl.name}")
        if whl.name in skip_set or whl.name in known:
            # pip download copies --find-links wheels into --dest. Identical bytes
            # are already verified; a different artifact under a verified name is
            # a conflict, never a silent replacement.
            if whl.name in known and _sha256_file(whl) != known[whl.name]:
                raise ValueError(f"wheelcache_artifact_conflict:{whl.name}")
            with contextlib.suppress(OSError):
                whl.unlink()
            continue
        if not wheel_matches_target(whl.name, py_abi, plat):
            raise ValueError(f"downloaded_wheel_corrupt:{whl.name}")
        wheel_info = _verify_zip_wheel(whl, expected_abi=py_abi, expected_platform=plat)
        if wheel_info is None:
            raise ValueError(f"downloaded_wheel_corrupt:{whl.name}")
        parsed = parse_wheel_filename(whl.name)
        if not _wheel_compatible_with_bucket(
            whl.name, index_slug, expected_platform=plat, wheel_metadata=wheel_info,
            expected_abi=py_abi, target_env=target_env,
            extras=(extras_by_name or {}).get(parsed[0], ()),
        ):
            raise ValueError(f"wheelcache_incompatible_backend_wheel:{whl.name}:{index_slug}")
        if pinned_constraints:
            if parsed and parsed[0] in pinned_constraints and parsed[1] != pinned_constraints[parsed[0]]:
                raise ValueError(f"wheelcache_incompatible_backend_wheel:{whl.name}:{index_slug}")
        digest = _sha256_file(whl)
        meta = {
            "filename": whl.name,
            "size": whl.stat().st_size,
            "sha256": digest,
            "py_abi": py_abi,
            "platform": plat,
            "index_slug": index_slug,
            "verified_at": verified_at,
        }
        tmp_meta = stage_dir / (whl.name + ".meta.json")
        with tmp_meta.open("w", encoding="utf-8") as f:
            json.dump(meta, f, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        prepared.append((whl, tmp_meta))

    promoted = []
    for whl, tmp_meta in prepared:
        target_whl = bucket / whl.name
        target_meta = meta_path_for(target_whl)
        os.replace(tmp_meta, target_meta)
        os.replace(whl, target_whl)
        promoted.append(target_whl)
    if promoted:
        _fsync_dir(bucket)
    return promoted


def is_offline_env() -> bool:
    for key in ("STEMWERK_OFFLINE", "HF_HUB_OFFLINE"):
        if os.environ.get(key, "").strip().lower() in _TRUTH:
            return True
    return False


# Shipped artifacts pinned in code. A pin is authoritative wherever the file is
# found and always takes precedence over any manifest record.
_TRUSTED_VENDOR_WHEELS = {
    "diffq-0.2.4-cp312-cp312-linux_x86_64.whl": "b829202cba2df9883815f95323f1d40294d657dd9c7a7d1c9706b57932d0a203",
}
# Verified runtime locks. A lock names, for one torch profile bucket, every
# artifact of the pinned torch stack closure with its SHA-256 and the exact
# approved-origin URL it is acquired from. With --runtime-lock, the profile
# bucket is filled from these URLs only (no live index resolution), and in
# every operation each torch-family or accelerator distribution that would be
# downloaded or installed must be exactly a locked file. Provenance of the
# cu128 lock: each digest equals the digest the named origin publishes for that
# file (PyTorch index for torch/torchvision/torchaudio/triton, PyPI for the
# rest) and the digest of the closure verified on 2026-12-02.
_RUNTIME_LOCKS = {
    "cu128": {
        "py_abi": "cp312",
        "platform": "linux_x86_64",
        "files": {
        "cuda_bindings-12.9.4-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl": (
            "fda147a344e8eaeca0c6ff113d2851ffca8f7dfc0a6c932374ee5c47caa649c8",
            "https://files.pythonhosted.org/packages/a9/c1/dabe88f52c3e3760d861401bb994df08f672ec893b8f7592dc91626adcf3/cuda_bindings-12.9.4-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl",
        ),
        "cuda_pathfinder-1.6.0-py3-none-any.whl": (
            "1503af579d8379c24bdd65528379bc57039b0455be9f5f9686cf8e473a1fce51",
            "https://files.pythonhosted.org/packages/fc/b4/d088047afe39827556df21118cac9ffd20cc3f968c99a7681494d1eb333c/cuda_pathfinder-1.6.0-py3-none-any.whl",
        ),
        "filelock-4.2.4-py3-none-any.whl": (
            "301241438c57936ef93f4243a94f2559022268bfcf9b375a9a72eb0f8db8358e",
            "https://files.pythonhosted.org/packages/e0/1b/5e74289a1878e666bb4b65fe5805a04cafcac2aa5f519ef1ead67ef91c56/filelock-4.2.4-py3-none-any.whl",
        ),
        "fsspec-2026.9.0-py3-none-any.whl": (
            "8dd6e646e99ea382bd85f97a45e6b526a442d79423a7dc673f1e2756d05fcb5f",
            "https://files.pythonhosted.org/packages/6c/c0/a98505f18594f1bce828bb159cec0fcf9860562f1a2c85913409fc8f3d9e/fsspec-2026.9.0-py3-none-any.whl",
        ),
        "jinja2-3.1.6-py3-none-any.whl": (
            "85ece4451f492d0c13c5dd7c13a64681a86afae63a5f347908daf103ce6d2f67",
            "https://files.pythonhosted.org/packages/62/a1/3d680cbfd5f4b8f15abc1d571870c5fc3e594bb582bc3b64ea099db13e56/jinja2-3.1.6-py3-none-any.whl",
        ),
        "markupsafe-3.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl": (
            "d6dd0be5b5b189d31db7cda48b91d7e0a9795f31430b7f271219ab30f1d3ac9d",
            "https://files.pythonhosted.org/packages/3c/2e/8d0c2ab90a8c1d9a24f0399058ab8519a3279d1bd4289511d74e909f060e/markupsafe-3.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl",
        ),
        "mpmath-1.3.0-py3-none-any.whl": (
            "a0b2b9fe80bbcd81a6647ff13108738cfb482d481d826cc0e02f5b35e5c88d2c",
            "https://files.pythonhosted.org/packages/43/e3/7d92a15f894aa0c9c4b49b8ee9ac9850d6e63b03c9c32c0367a13ae62209/mpmath-1.3.0-py3-none-any.whl",
        ),
        "networkx-3.7-py3-none-any.whl": (
            "e3fd2c13a7814cee3746340d8d7f8598a67f16a58bf47fb7f8793fab6efca1b0",
            "https://files.pythonhosted.org/packages/7e/cd/fe58041e9011f307c490e3e17dd48cc516448f7c698a3f2d9d9d65d7e6a8/networkx-3.7-py3-none-any.whl",
        ),
        "numpy-2.5.4-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl": (
            "fbde6962867ee75b48b0ee29b2b9372ec5d617799dbaf38e82dc0596f2f7738a",
            "https://files.pythonhosted.org/packages/43/a3/c799c62e19c337e6d3770b08e475887fb30ce8477d3c09efca6b2f0228a6/numpy-2.5.4-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
        ),
        "nvidia_cublas_cu12-12.8.4.1-py3-none-manylinux_2_27_x86_64.whl": (
            "8ac4e771d5a348c551b2a426eda6193c19aa630236b418086020df5ba9667142",
            "https://files.pythonhosted.org/packages/dc/61/e24b560ab2e2eaeb3c839129175fb330dfcfc29e5203196e5541a4c44682/nvidia_cublas_cu12-12.8.4.1-py3-none-manylinux_2_27_x86_64.whl",
        ),
        "nvidia_cuda_cupti_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "ea0cb07ebda26bb9b29ba82cda34849e73c166c18162d3913575b0c9db9a6182",
            "https://files.pythonhosted.org/packages/f8/02/2adcaa145158bf1a8295d83591d22e4103dbfd821bcaf6f3f53151ca4ffa/nvidia_cuda_cupti_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "nvidia_cuda_nvrtc_cu12-12.8.93-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl": (
            "a7756528852ef889772a84c6cd89d41dfa74667e24cca16bb31f8f061e3e9994",
            "https://files.pythonhosted.org/packages/05/6b/32f747947df2da6994e999492ab306a903659555dddc0fbdeb9d71f75e52/nvidia_cuda_nvrtc_cu12-12.8.93-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl",
        ),
        "nvidia_cuda_runtime_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "adade8dcbd0edf427b7204d480d6066d33902cab2a4707dcfc48a2d0fd44ab90",
            "https://files.pythonhosted.org/packages/0d/9b/a997b638fcd068ad6e4d53b8551a7d30fe8b404d6f1804abf1df69838932/nvidia_cuda_runtime_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "nvidia_cudnn_cu12-9.10.2.21-py3-none-manylinux_2_27_x86_64.whl": (
            "949452be657fa16687d0930933f032835951ef0892b37d2d53824d1a84dc97a8",
            "https://files.pythonhosted.org/packages/ba/51/e123d997aa098c61d029f76663dedbfb9bc8dcf8c60cbd6adbe42f76d049/nvidia_cudnn_cu12-9.10.2.21-py3-none-manylinux_2_27_x86_64.whl",
        ),
        "nvidia_cufft_cu12-11.3.3.83-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "4d2dd21ec0b88cf61b62e6b43564355e5222e4a3fb394cac0db101f2dd0d4f74",
            "https://files.pythonhosted.org/packages/1f/13/ee4e00f30e676b66ae65b4f08cb5bcbb8392c03f54f2d5413ea99a5d1c80/nvidia_cufft_cu12-11.3.3.83-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "nvidia_cufile_cu12-1.13.1.3-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "1d069003be650e131b21c932ec3d8969c1715379251f8d23a1860554b1cb24fc",
            "https://files.pythonhosted.org/packages/bb/fe/1bcba1dfbfb8d01be8d93f07bfc502c93fa23afa6fd5ab3fc7c1df71038a/nvidia_cufile_cu12-1.13.1.3-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "nvidia_curand_cu12-10.3.9.90-py3-none-manylinux_2_27_x86_64.whl": (
            "b32331d4f4df5d6eefa0554c565b626c7216f87a06a4f56fab27c3b68a830ec9",
            "https://files.pythonhosted.org/packages/fb/aa/6584b56dc84ebe9cf93226a5cde4d99080c8e90ab40f0c27bda7a0f29aa1/nvidia_curand_cu12-10.3.9.90-py3-none-manylinux_2_27_x86_64.whl",
        ),
        "nvidia_cusolver_cu12-11.7.3.90-py3-none-manylinux_2_27_x86_64.whl": (
            "4376c11ad263152bd50ea295c05370360776f8c3427b30991df774f9fb26c450",
            "https://files.pythonhosted.org/packages/85/48/9a13d2975803e8cf2777d5ed57b87a0b6ca2cc795f9a4f59796a910bfb80/nvidia_cusolver_cu12-11.7.3.90-py3-none-manylinux_2_27_x86_64.whl",
        ),
        "nvidia_cusparse_cu12-12.5.8.93-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "1ec05d76bbbd8b61b06a80e1eaf8cf4959c3d4ce8e711b65ebd0443bb0ebb13b",
            "https://files.pythonhosted.org/packages/c2/f5/e1854cb2f2bcd4280c44736c93550cc300ff4b8c95ebe370d0aa7d2b473d/nvidia_cusparse_cu12-12.5.8.93-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "nvidia_cusparselt_cu12-0.7.1-py3-none-manylinux2014_x86_64.whl": (
            "f1bb701d6b930d5a7cea44c19ceb973311500847f81b634d802b7b539dc55623",
            "https://files.pythonhosted.org/packages/56/79/12978b96bd44274fe38b5dde5cfb660b1d114f70a65ef962bcbbed99b549/nvidia_cusparselt_cu12-0.7.1-py3-none-manylinux2014_x86_64.whl",
        ),
        "nvidia_nccl_cu12-2.27.5-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "ad730cf15cb5d25fe849c6e6ca9eb5b76db16a80f13f425ac68d8e2e55624457",
            "https://files.pythonhosted.org/packages/6e/89/f7a07dc961b60645dbbf42e80f2bc85ade7feb9a491b11a1e973aa00071f/nvidia_nccl_cu12-2.27.5-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "nvidia_nvjitlink_cu12-12.8.93-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl": (
            "81ff63371a7ebd6e6451970684f916be2eab07321b73c9d244dc2b4da7f73b88",
            "https://files.pythonhosted.org/packages/f6/74/86a07f1d0f42998ca31312f998bd3b9a7eff7f52378f4f270c8679c77fb9/nvidia_nvjitlink_cu12-12.8.93-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl",
        ),
        "nvidia_nvshmem_cu12-3.4.5-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "042f2500f24c021db8a06c5eec2539027d57460e1c1a762055a6554f72c369bd",
            "https://files.pythonhosted.org/packages/b5/09/6ea3ea725f82e1e76684f0708bbedd871fc96da89945adeba65c3835a64c/nvidia_nvshmem_cu12-3.4.5-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "nvidia_nvtx_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
            "5b17e2001cc0d751a5bc2c6ec6d26ad95913324a4adb86788c944f8ce9ba441f",
            "https://files.pythonhosted.org/packages/a2/eb/86626c1bbc2edb86323022371c39aa48df6fd8b0a1647bc274577f72e90b/nvidia_nvtx_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        ),
        "pillow-13.0.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl": (
            "42d63be3af4f9b951b199b0a9d23365d37ab14687e6d77b74940432c8515c4ca",
            "https://files.pythonhosted.org/packages/e6/99/fdf65cc539e266ab93546c261bdf98411fe165c6e4e13f9dbf597097192b/pillow-13.0.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
        ),
        "setuptools-84.2.1-py3-none-any.whl": (
            "ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2",
            "https://files.pythonhosted.org/packages/ef/55/6dc6d6bb953bdfc52519a0059592c52b6e3b8ad51cf8256dffceb55b0610/setuptools-84.2.1-py3-none-any.whl",
        ),
        "sympy-1.14.0-py3-none-any.whl": (
            "e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5",
            "https://files.pythonhosted.org/packages/a2/09/77d55d46fd61b4a135c444fc97158ef34a095e5681d0a6c10b75bf356191/sympy-1.14.0-py3-none-any.whl",
        ),
        "torch-2.10.0+cu128-cp312-cp312-manylinux_2_28_x86_64.whl": (
            "628e89bd5110ced7debee2a57c69959725b7fbc64eab81a39dd70e46c7e28ba5",
            "https://download-r2.pytorch.org/whl/cu128/torch-2.10.0%2Bcu128-cp312-cp312-manylinux_2_28_x86_64.whl",
        ),
        "torchaudio-2.10.0+cu128-cp312-cp312-manylinux_2_28_x86_64.whl": (
            "d26b91a173cee6db9abff68b48d64236950ffc5628d06448ecdd7ac56841e10a",
            "https://download-r2.pytorch.org/whl/cu128/torchaudio-2.10.0%2Bcu128-cp312-cp312-manylinux_2_28_x86_64.whl",
        ),
        "torchvision-0.25.0+cu128-cp312-cp312-manylinux_2_28_x86_64.whl": (
            "1255a0ca2bf987acf9f103b96c5c4cfe3415fc4a1eef17fa08af527a04a4f573",
            "https://download-r2.pytorch.org/whl/cu128/torchvision-0.25.0%2Bcu128-cp312-cp312-manylinux_2_28_x86_64.whl",
        ),
        "triton-3.6.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl": (
            "6f5928e6d44c34a97bbe164cceddc0ef2007121c89ebcfba5415cf452de7ee9f",
            "https://download-r2.pytorch.org/whl/triton-3.6.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
        ),
        "typing_extensions-4.16.0-py3-none-any.whl": (
            "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
            "https://files.pythonhosted.org/packages/49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl",
        ),
        },
    },
}

# cu126 lock, for the GTX 900 and 10 series: PyTorch 2.10 for CUDA 12.8 has no kernels for them.
# The closure is that of cu128 with these files in place of their CUDA 12.8 versions; each digest is
# the one the named origin published on 2027-01-01.
_CU126_FILES = {
    "nvidia_cublas_cu12-12.6.4.1-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "08ed2686e9875d01b58e3cb379c6896df8e76c75e0d4a7f7dace3d7b6d9ef8eb",
        "https://files.pythonhosted.org/packages/af/eb/ff4b8c503fa1f1796679dce648854d58751982426e4e4b37d6fce49d259c/nvidia_cublas_cu12-12.6.4.1-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_cuda_cupti_cu12-12.6.80-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "6768bad6cab4f19e8292125e5f1ac8aa7d1718704012a0e3272a6f61c4bce132",
        "https://files.pythonhosted.org/packages/49/60/7b6497946d74bcf1de852a21824d63baad12cd417db4195fc1bfe59db953/nvidia_cuda_cupti_cu12-12.6.80-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_cuda_nvrtc_cu12-12.6.77-py3-none-manylinux2014_x86_64.whl": (
        "35b0cc6ee3a9636d5409133e79273ce1f3fd087abb0532d2d2e8fff1fe9efc53",
        "https://files.pythonhosted.org/packages/75/2e/46030320b5a80661e88039f59060d1790298b4718944a65a7f2aeda3d9e9/nvidia_cuda_nvrtc_cu12-12.6.77-py3-none-manylinux2014_x86_64.whl",
    ),
    "nvidia_cuda_runtime_cu12-12.6.77-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "ba3b56a4f896141e25e19ab287cd71e52a6a0f4b29d0d31609f60e3b4d5219b7",
        "https://files.pythonhosted.org/packages/e1/23/e717c5ac26d26cf39a27fbc076240fad2e3b817e5889d671b67f4f9f49c5/nvidia_cuda_runtime_cu12-12.6.77-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_cufft_cu12-11.3.0.4-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "ccba62eb9cef5559abd5e0d54ceed2d9934030f51163df018532142a8ec533e5",
        "https://files.pythonhosted.org/packages/8f/16/73727675941ab8e6ffd86ca3a4b7b47065edcca7a997920b831f8147c99d/nvidia_cufft_cu12-11.3.0.4-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_cufile_cu12-1.11.1.6-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "cc23469d1c7e52ce6c1d55253273d32c565dd22068647f3aa59b3c6b005bf159",
        "https://files.pythonhosted.org/packages/b2/66/cc9876340ac68ae71b15c743ddb13f8b30d5244af344ec8322b449e35426/nvidia_cufile_cu12-1.11.1.6-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_curand_cu12-10.3.7.77-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "a42cd1344297f70b9e39a1e4f467a4e1c10f1da54ff7a85c12197f6c652c8bdf",
        "https://files.pythonhosted.org/packages/73/1b/44a01c4e70933637c93e6e1a8063d1e998b50213a6b65ac5a9169c47e98e/nvidia_curand_cu12-10.3.7.77-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_cusolver_cu12-11.7.1.2-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "e9e49843a7707e42022babb9bcfa33c29857a93b88020c4e4434656a655b698c",
        "https://files.pythonhosted.org/packages/f0/6e/c2cf12c9ff8b872e92b4a5740701e51ff17689c4d726fca91875b07f655d/nvidia_cusolver_cu12-11.7.1.2-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_cusparse_cu12-12.5.4.2-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "7556d9eca156e18184b94947ade0fba5bb47d69cec46bf8660fd2c71a4b48b73",
        "https://files.pythonhosted.org/packages/06/1e/b8b7c2f4099a37b96af5c9bb158632ea9e5d9d27d7391d7eb8fc45236674/nvidia_cusparse_cu12-12.5.4.2-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "nvidia_nvjitlink_cu12-12.6.85-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl": (
        "eedc36df9e88b682efe4309aa16b5b4e78c2407eac59e8c10a6a47535164369a",
        "https://files.pythonhosted.org/packages/9d/d7/c5383e47c7e9bf1c99d5bd2a8c935af2b6d705ad831a7ec5c97db4d82f4f/nvidia_nvjitlink_cu12-12.6.85-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl",
    ),
    "nvidia_nvtx_cu12-12.6.77-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": (
        "b90bed3df379fa79afbd21be8e04a0314336b8ae16768b58f2d34cb1d04cd7d2",
        "https://files.pythonhosted.org/packages/56/9a/fff8376f8e3d084cd1530e1ef7b879bb7d6d265620c95c1b322725c694f4/nvidia_nvtx_cu12-12.6.77-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
    ),
    "torch-2.10.0+cu126-cp312-cp312-manylinux_2_28_x86_64.whl": (
        "2a7a569206f07965eff69b28e147676540bb0ba6e1a39410802b6e4708cb8356",
        "https://download-r2.pytorch.org/whl/cu126/torch-2.10.0%2Bcu126-cp312-cp312-manylinux_2_28_x86_64.whl",
    ),
    "torchaudio-2.10.0+cu126-cp312-cp312-manylinux_2_28_x86_64.whl": (
        "2e376d2daece155023279b5baa625c74caf5b013f098e0970284c1f31c5d7651",
        "https://download-r2.pytorch.org/whl/cu126/torchaudio-2.10.0%2Bcu126-cp312-cp312-manylinux_2_28_x86_64.whl",
    ),
    "torchvision-0.25.0+cu126-cp312-cp312-manylinux_2_28_x86_64.whl": (
        "5831326b6710366b44c0124ce197b416b7b896efa27340c235081cc7f52870e5",
        "https://download-r2.pytorch.org/whl/cu126/torchvision-0.25.0%2Bcu126-cp312-cp312-manylinux_2_28_x86_64.whl",
    ),
}
_RUNTIME_LOCKS["cu126"] = {
    **_RUNTIME_LOCKS["cu128"],
    "files": {
        **{name: entry for name, entry in _RUNTIME_LOCKS["cu128"]["files"].items()
           if name.split("-")[0] not in {other.split("-")[0] for other in _CU126_FILES}},
        **_CU126_FILES,
    },
}


def _runtime_lock_governs(name: str) -> bool:
    """Torch-family and accelerator distributions may only ever come from the lock."""
    pkg = _canonicalize_name(name)
    return pkg in _TORCH_CORE_PACKAGES or _is_accelerator_dependency(pkg) is not None


def load_runtime_lock(slug: str, py_abi: str, plat: str) -> dict[str, dict]:
    """Lock entries by filename; refuses an unknown lock or a target it was not verified for."""
    lock = _RUNTIME_LOCKS.get(slug)
    if lock is None:
        raise ValueError(f"wheelcache_lock_unknown:{slug}")
    if lock["py_abi"] != py_abi or lock["platform"] != plat:
        raise ValueError(f"wheelcache_lock_target_mismatch:{slug}:{py_abi}-{plat}")
    entries = {}
    for filename, (sha256, url) in lock["files"].items():
        parsed = parse_wheel_filename(filename)
        if parsed is None or not _SHA256_RE.fullmatch(sha256) or urlsplit(url).scheme != "https":
            raise ValueError(f"wheelcache_lock_invalid:{filename}")
        entries[filename] = {"name": parsed[0], "version": parsed[1], "file": filename,
                             "sha256": sha256, "url": url, "host": urlsplit(url).netloc, "slug": slug}
    return entries


def check_runtime_lock(items, lock: dict[str, dict], where: str) -> None:
    """Refuse any governed distribution that is not exactly a locked file.

    items: dicts with "name" and "file" and, where known, "sha256" (a digest
    that will be or was installed) or "published_sha256" (an index digest).
    """
    for item in items:
        if not _runtime_lock_governs(item.get("name", "")):
            continue
        entry = lock.get(item.get("file", ""))
        if entry is None or entry["name"] != _canonicalize_name(item["name"]):
            raise ValueError(f"wheelcache_lock_violation:{where}:{item.get('file', item['name'])}")
        for key in ("sha256", "published_sha256"):
            digest = item.get(key)
            if digest is not None and digest != entry["sha256"]:
                raise ValueError(f"wheelcache_lock_violation:{where}:{item['file']}")


def runtime_lock_constraints(lock: dict[str, dict]) -> str:
    """pip constraints that hold every governed distribution to its locked version.

    One name==version line for each governed distribution of the lock, the
    transitive ones included (cuda-pathfinder is reached only through
    cuda-bindings' range ~=1.1). Every resolution under the lock gets these,
    so a resolver never plans another version of a protected distribution
    because an index offers a newer one. The locked bytes themselves are
    still enforced separately (use_locked_artifacts, check_runtime_lock).
    A lock with two versions of one governed name is invalid.
    """
    pins: dict[str, str] = {}
    for entry in lock.values():
        if not _runtime_lock_governs(entry["name"]):
            continue
        if pins.setdefault(entry["name"], entry["version"]) != entry["version"]:
            raise ValueError(f"wheelcache_lock_invalid:{entry['name']}")
    return "".join(f"{name}=={version}\n" for name, version in sorted(pins.items()))


def _write_lock_constraints(lock: dict[str, dict], directory: Path) -> Path:
    staged = directory / ".runtime-lock-constraints.txt"
    staged.write_text(runtime_lock_constraints(lock), encoding="utf-8")
    os.chmod(staged, 0o400)
    return staged


def use_locked_artifacts(
    wanted: list[dict], lock: dict[str, dict], stage: Path, target: tuple[str, str] | None,
) -> tuple[list[dict], list[dict]]:
    """Split a resolver plan into what may be acquired and the locked artifacts used in its place.

    A governed distribution is never acquired from the resolver's URL. The
    plan item must name a locked artifact exactly (canonical name, version
    and file name); otherwise it is refused. In its place the verified copy
    of that locked artifact already in the stage is used, after checking
    again that its bytes have the locked SHA-256, that the wheel inside is
    that distribution and version with tags equal to its file name, that it
    is compatible with the target, and that its dependencies are allowed
    for the lock's profile. A file name alone never qualifies: an index can
    serve other bytes under the locked name (triton 3.6.0 on PyPI), and
    those are never downloaded. A missing or different stage copy is refused.
    """
    _, _, _, Version, InvalidVersion = _packaging()

    def same_version(a: str, b: str) -> bool:
        try:
            return Version(a) == Version(b)
        except InvalidVersion:
            return False

    acquire, used = [], []
    for item in wanted:
        if not _runtime_lock_governs(item.get("name", "")):
            acquire.append(item)
            continue
        entry = lock.get(item.get("file", ""))
        if (entry is None or entry["name"] != _canonicalize_name(item["name"])
                or not same_version(entry["version"], str(item.get("version", "")))):
            raise ValueError(f"wheelcache_lock_violation:plan:{item.get('file', item['name'])}")
        if target is None:
            raise ValueError(f"wheelcache_lock_target_unknown:{entry['file']}")
        abi, plat = target
        path = stage / entry["file"]
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"wheelcache_lock_artifact_unavailable:{entry['file']}")
        if _sha256_file(path) != entry["sha256"]:
            raise ValueError(f"wheelcache_lock_violation:stage:{entry['file']}")
        info = _verify_zip_wheel(path, expected_abi=abi, expected_platform=plat)
        if (info is None or _canonicalize_name(info["name"]) != entry["name"]
                or not same_version(info["version"], entry["version"])):
            raise ValueError(f"wheelcache_lock_violation:identity:{entry['file']}")
        if not wheel_matches_target(entry["file"], abi, plat) or not _requires_dist_compatible(
                info["requires_dist"], entry["slug"], plat, expected_abi=abi):
            raise ValueError(f"wheelcache_lock_violation:target:{entry['file']}")
        used.append({"name": entry["name"], "version": entry["version"], "file": entry["file"],
                     "sha256": entry["sha256"], "source": "stage:runtime_lock",
                     "offered_url": item.get("url"), "offered_host": item.get("host"),
                     "offered_sha256": item.get("published_sha256")})
        print(f"wheelcache_lock_artifact_used:{entry['file']}:offered={item.get('host')}:"
              f"{item.get('published_sha256') or 'unpublished'}", file=sys.stderr)
    return acquire, used


_BUNDLE_MANIFEST = "payload-manifest.txt"
_BUNDLE_IDENTITY = "bundle-identity.json"


def _parse_constraint_text(text: str) -> list:
    """Strictly parse a constraints file: PEP 508 name/specifier lines only.

    pip honors options (find-links, index URLs, nested -r/-c) and direct
    references inside constraint files; each would add an unverified
    artifact source, so any of them invalidates the file.
    """
    Requirement, InvalidRequirement, _, _, _ = _packaging()
    reqs = []
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].strip() if " #" in raw else raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-") or line.endswith("\\"):
            raise ValueError("wheelcache_constraints_invalid:option_line")
        try:
            req = Requirement(line)
        except InvalidRequirement:
            raise ValueError("wheelcache_constraints_invalid:malformed_line") from None
        if req.url:
            raise ValueError("wheelcache_constraints_invalid:direct_reference")
        if req.extras:
            raise ValueError("wheelcache_constraints_invalid:extras")
        reqs.append(req)
    return reqs


def _exact_pins(reqs, env: dict) -> dict[str, str]:
    pins: dict[str, str] = {}
    for req in reqs:
        if req.marker is not None and not req.marker.evaluate({**env, "extra": ""}):
            continue
        specs = list(req.specifier)
        if len(specs) == 1 and specs[0].operator in {"==", "==="} and "*" not in specs[0].version:
            name = _canonicalize_name(req.name)
            if name in pins and pins[name] != specs[0].version:
                raise ValueError(f"wheelcache_constraints_invalid:conflicting_pin:{name}")
            pins[name] = specs[0].version
    return pins


def _parse_exact_constraints(
    constraints_path: str | Path | None,
    expected_abi: str,
    expected_platform: str,
) -> dict[str, str]:
    if not constraints_path:
        return {}
    path = Path(constraints_path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("wheelcache_constraints_missing")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise ValueError("wheelcache_constraints_unreadable") from None
    return _exact_pins(_parse_constraint_text(text), _marker_environment_for(expected_abi, expected_platform))


def _read_constraints(constraints: str | Path, expected_sha256: str | None) -> bytes:
    src = Path(constraints)
    try:
        fd = os.open(str(src), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise ValueError("wheelcache_constraints_missing") from None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("wheelcache_constraints_missing")
        data = handle.read()
    if expected_sha256 is not None and hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ValueError("wheelcache_constraints_digest_mismatch")
    try:
        _parse_constraint_text(data.decode("utf-8"))
    except UnicodeError:
        raise ValueError("wheelcache_constraints_unreadable") from None
    return data


def _write_constraints(data: bytes, stage: Path) -> Path:
    staged = stage / ".constraints.txt"
    staged.write_bytes(data)
    os.chmod(staged, 0o400)
    return staged


def _stage_constraints(constraints: str | Path, stage: Path, expected_sha256: str | None) -> tuple[Path, bytes]:
    """Snapshot constraints so pip reads the same bytes as the policy check."""
    data = _read_constraints(constraints, expected_sha256)
    return _write_constraints(data, stage), data


def _external_trust_records(directory: Path) -> tuple[dict[str, tuple[str, int | None]], dict[str, str], dict | None]:
    """Digest records for an external (bundled/vendor) find-links directory.

    Trust anchors, in precedence order:
      1. _TRUSTED_VENDOR_WHEELS pins compiled into this helper;
      2. the bundle payload manifest written by the variant builder and staged
         with the installer payload (directory, parent or grandparent).
    Sidecars, SHA256SUMS and ad-hoc JSON beside a wheel are not trust anchors.
    Malformed records are skipped; a filename with two different digests is a
    conflict and is never trusted.
    Returns (digests, conflicts, bundle_identity_entry).
    """
    records: dict[str, set[tuple[str, int | None]]] = {}
    conflicts: dict[str, str] = {}
    identity_entry = None
    if not directory.is_dir() or directory.is_symlink():
        return {}, conflicts, None
    for candidate_root in (directory, directory.parent, directory.parent.parent):
        pm = candidate_root / _BUNDLE_MANIFEST
        if not pm.is_file() or pm.is_symlink():
            continue
        try:
            lines = pm.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        rel_prefix = "" if candidate_root == directory else directory.relative_to(candidate_root).as_posix() + "/"
        manifest_rows: dict[str, tuple[str, int | None]] = {}
        for raw in lines:
            if not raw or raw.startswith("#"):
                continue
            cols = raw.split("\t")
            if len(cols) != 3 or not _SHA256_RE.fullmatch(cols[2]) or not cols[1].isdigit():
                continue
            rel = cols[0].replace("\\", "/")
            if (
                rel in manifest_rows and manifest_rows[rel] != (cols[2], int(cols[1]))
                and rel.startswith(rel_prefix) and "/" not in rel[len(rel_prefix):]
            ):
                conflicts[Path(rel).name] = "manifest_duplicate"
            manifest_rows[rel] = (cols[2], int(cols[1]))
            if rel.startswith(rel_prefix) and "/" not in rel[len(rel_prefix):]:
                fname = rel[len(rel_prefix):]
                if fname.endswith(".whl"):
                    records.setdefault(fname, set()).add((cols[2], int(cols[1])))
        identity_path = candidate_root / _BUNDLE_IDENTITY
        if identity_path.exists():
            identity_entry = _bundle_identity_entry(identity_path, manifest_rows, rel_prefix.rstrip("/"))
        break
    digests: dict[str, tuple[str, int | None]] = {}
    for fname, values in records.items():
        if len({sha for sha, _ in values}) != 1:
            conflicts[fname] = "manifest_conflict"
            continue
        digests[fname] = next(iter(values))
    for fname in list(digests):
        pin = _TRUSTED_VENDOR_WHEELS.get(fname)
        if pin is not None and digests[fname][0] != pin:
            conflicts[fname] = "vendor_pin_conflict"
            del digests[fname]
    for fname in sorted(p.name for p in directory.glob("*.whl")):
        if fname in _TRUSTED_VENDOR_WHEELS and fname not in conflicts:
            digests.setdefault(fname, (_TRUSTED_VENDOR_WHEELS[fname], None))
    for fname in conflicts:
        digests.pop(fname, None)
    return digests, conflicts, identity_entry


def _bundle_identity_entry(identity_path: Path, manifest_rows: dict, rel_dir: str) -> dict:
    """Authenticated wheelhouse identity for rel_dir from bundle-identity.json."""
    if identity_path.is_symlink() or not identity_path.is_file():
        raise ValueError("wheelcache_bundle_identity_untrusted:not_regular")
    row = manifest_rows.get(_BUNDLE_IDENTITY)
    data = identity_path.read_bytes()
    if row is None or hashlib.sha256(data).hexdigest() != row[0] or len(data) != row[1]:
        raise ValueError("wheelcache_bundle_identity_untrusted:manifest_mismatch")
    try:
        payload = json.loads(data.decode("utf-8"))
        houses = payload["wheelhouses"]
        if payload.get("schema") != "stemwerk.linux_bundle_identity.v1" or not isinstance(houses, dict):
            raise ValueError
        entry = houses.get(rel_dir)
        if entry is None:
            raise ValueError
        if not isinstance(entry, dict) or not isinstance(entry.get("backend"), str):
            raise ValueError
        torch_slug = entry.get("torch_slug")
        if torch_slug is not None and not isinstance(torch_slug, str):
            raise ValueError
    except (ValueError, KeyError, TypeError, UnicodeError, AttributeError):
        raise ValueError("wheelcache_bundle_identity_untrusted:malformed") from None
    return {"wheelhouse": rel_dir, "backend": entry["backend"], "torch_slug": torch_slug,
            "runtime": entry.get("runtime")}


def _load_external_manifest_digests(directory: Path) -> dict[str, tuple[str, int | None]]:
    """Trusted SHA-256 digests for a bundled/vendor find-links directory."""
    return _external_trust_records(directory)[0]


def _open_regular_nofollow(path: Path) -> int:
    fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("not a regular file")
    return fd


_FICLONE = 0x40049409


def _clone_or_copy(src_fd: int, dst_fd: int, size: int, stage_dir: Path) -> bool:
    """Reflink when the filesystem supports it, else a space-checked byte copy.

    Either way the staged file is an independent inode: later writes to the
    source cannot change the staged bytes. Returns True when reflinked.
    """
    if fcntl is not None:
        try:
            fcntl.ioctl(dst_fd, _FICLONE, src_fd)
            return True
        except OSError:
            pass
    free = shutil.disk_usage(stage_dir).free
    if free < size + _STAGING_RESERVE_BYTES:
        raise ValueError(f"wheelcache_staging_space_insufficient:{size}:{free}")
    while chunk := os.read(src_fd, 1024 * 1024):
        view = memoryview(chunk)
        while view:
            written = os.write(dst_fd, view)
            view = view[written:]
    return False


_STAGING_RESERVE_BYTES = 256 * 1024 * 1024


def _wheel_candidate_rejection(path: Path, abi: str, platform: str, slug: str, pins) -> str | None:
    if path.is_symlink() or not path.is_file():
        return "invalid_wheel_entry"
    parsed = parse_wheel_filename(path.name)
    if not parsed:
        return "invalid_wheel_name"
    if not wheel_matches_target(path.name, abi, platform):
        return "incompatible_target"
    if not _wheel_compatible_with_bucket(path.name, slug, expected_platform=platform):
        return "incompatible_backend"
    if pins and parsed[0] in pins and parsed[1] != pins[parsed[0]]:
        return "constraint_mismatch"
    return None


def _check_wheel_payload(
    path: Path, abi: str, platform: str, slug: str, sha256: str, size: int | None,
    *, target_env=None, extras=(),
) -> tuple[dict | None, str]:
    try:
        if size is not None and path.stat().st_size != size:
            return None, "size_mismatch"
        if _sha256_file(path) != sha256:
            return None, "sha256_mismatch"
        metadata = _verify_zip_wheel(path, expected_abi=abi, expected_platform=platform)
        if metadata is None:
            return None, "corrupt_zip"
        if not _wheel_compatible_with_bucket(
            path.name, slug, expected_platform=platform, wheel_metadata=metadata,
            expected_abi=abi, target_env=target_env, extras=extras,
        ):
            return None, "incompatible_metadata"
    except OSError:
        return None, "verify_failed"
    return metadata, "ok"


def _copy_and_verify_wheel_into_stage(
    src_whl: Path,
    stage_dir: Path,
    *,
    expected_abi: str,
    expected_platform: str,
    expected_slug: str,
    expected_sha256: str,
    expected_size: int | None = None,
    pinned_constraints: dict[str, str] | None = None,
    target_env: dict | None = None,
    extras=(),
    accounting: dict | None = None,
) -> tuple[bool, Path | None, str]:
    """Copy a candidate wheel into private staging and verify the copy itself."""
    reason = _wheel_candidate_rejection(
        src_whl, expected_abi, expected_platform, expected_slug, pinned_constraints,
    )
    if reason:
        return False, None, reason

    tmp_copy = stage_dir / f".copy-{src_whl.name}"
    final_copy = stage_dir / src_whl.name
    if final_copy.exists():
        # A staged file is reused only when it is the same artifact.
        if final_copy.is_symlink() or _sha256_file(final_copy) != expected_sha256:
            return False, None, "staged_digest_conflict"
        return True, final_copy, "already_staged"
    try:
        src_fd = _open_regular_nofollow(src_whl)
        try:
            dst_fd = os.open(str(tmp_copy), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                reflinked = _clone_or_copy(src_fd, dst_fd, os.fstat(src_fd).st_size, stage_dir)
                os.fsync(dst_fd)
            finally:
                os.close(dst_fd)
        finally:
            os.close(src_fd)
        os.replace(tmp_copy, final_copy)
    except OSError:
        with contextlib.suppress(OSError):
            tmp_copy.unlink()
        return False, None, "copy_failed"
    except ValueError:
        with contextlib.suppress(OSError):
            tmp_copy.unlink()
        raise

    metadata, reason = _check_wheel_payload(
        final_copy, expected_abi, expected_platform, expected_slug, expected_sha256, expected_size,
        target_env=target_env, extras=extras,
    )
    if metadata is None:
        final_copy.unlink(missing_ok=True)
        return False, None, reason
    if accounting is not None:
        size = final_copy.stat().st_size
        accounting["staged_bytes"] = accounting.get("staged_bytes", 0) + size
        if reflinked:
            accounting["reflinked_bytes"] = accounting.get("reflinked_bytes", 0) + size
        accounting.setdefault("metadata", {})[final_copy.name] = metadata
    return True, final_copy, "ok"


def _stage_verified_sources(
    stage_dir: Path | None,
    bucket: Path,
    extra_links: list[Path],
    expected_abi: str,
    expected_platform: str,
    idx_slug: str,
    *,
    pinned_constraints: dict[str, str] | None = None,
    allowed_pkgs: set[str] | None = None,
    torch_bucket: str | None = None,
    target_env: dict | None = None,
    extras_by_name: dict[str, set[str]] | None = None,
    offline: bool = False,
    staged_wheels: dict[str, dict] | None = None,
    conflicts: dict[str, str] | None = None,
    accounting: dict | None = None,
) -> dict:
    """Populate private staging wheelhouse strictly from verified artifacts.

    Admitted sources: the primary bucket; the shared pypi bucket; at most one
    declared torch-profile sibling bucket; external directories whose wheels
    carry a trusted digest (vendor pin or bundle payload manifest). Any other
    managed sibling is refused. A filename seen with two different verified
    digests is a conflict: it is removed from staging and never resolvable.
    With no stage, only verify candidates for the read-only offline preflight.
    """
    staged_wheels = {} if staged_wheels is None else staged_wheels
    conflicts = {} if conflicts is None else conflicts
    accounting = {} if accounting is None else accounting
    cache_namespace = bucket.parent.resolve()
    extras_by_name = extras_by_name or {}
    bundle_identities: list[dict] = []

    def _admit(whl: Path, parsed, src_slug: str, sha_val: str, size_val, *, from_cache: bool, origin: str) -> str:
        # Even when the cache has an identical filename and expected digest,
        # verify the bundle bytes independently before accepting the source.
        if not from_cache and whl.name in staged_wheels:
            reason = _wheel_candidate_rejection(
                whl, expected_abi, expected_platform, src_slug, pinned_constraints,
            )
            if reason:
                return reason
            _, reason = _check_wheel_payload(
                whl, expected_abi, expected_platform, src_slug, sha_val, size_val,
                target_env=target_env, extras=extras_by_name.get(parsed[0], ()),
            )
            if reason != "ok":
                return reason
        if whl.name in conflicts:
            return "conflict"
        prior = staged_wheels.get(whl.name)
        if prior is not None:
            if prior["sha256"] != sha_val:
                conflicts[whl.name] = f"{prior['origin']}!={origin}"
                if stage_dir is not None:
                    with contextlib.suppress(OSError):
                        prior["path"].unlink()
                del staged_wheels[whl.name]
                print(f"wheelcache_artifact_conflict:{whl.name}", file=sys.stderr)
                return "conflict"
            return "duplicate"
        extras = extras_by_name.get(parsed[0], ())
        if stage_dir is None:
            reason = _wheel_candidate_rejection(
                whl, expected_abi, expected_platform, src_slug, pinned_constraints,
            )
            if reason:
                return reason
            metadata, reason = _check_wheel_payload(
                whl, expected_abi, expected_platform, src_slug, sha_val, size_val,
                target_env=target_env, extras=extras,
            )
            if metadata is None:
                return reason
            staged_path = whl
        else:
            ok, staged_path, reason = _copy_and_verify_wheel_into_stage(
                whl, stage_dir, expected_abi=expected_abi, expected_platform=expected_platform,
                expected_slug=src_slug, expected_sha256=sha_val, expected_size=size_val,
                pinned_constraints=pinned_constraints, target_env=target_env, extras=extras, accounting=accounting,
            )
            if not ok or staged_path is None:
                return reason
            metadata = accounting.get("metadata", {}).get(whl.name)
        staged_wheels[whl.name] = {
            "path": staged_path,
            "source_path": whl.resolve(),
            "pkg": parsed[0],
            "version": parsed[1],
            "size": staged_path.stat().st_size,
            "sha256": sha_val,
            "from_cache": from_cache,
            "slug": src_slug,
            "origin": origin,
            "metadata": metadata,
        }
        return reason

    def _process_managed_dir(src_dir: Path, src_slug: str) -> None:
        if src_dir.is_symlink() or not src_dir.is_dir():
            return
        for whl in sorted(src_dir.glob("*.whl")):
            parsed = parse_wheel_filename(whl.name)
            if not parsed:
                continue
            if allowed_pkgs is not None and parsed[0] not in allowed_pkgs:
                continue
            if not wheel_matches_target(whl.name, expected_abi, expected_platform):
                continue
            violation = _backend_policy_violation(parsed[0], parsed[1], src_slug, expected_platform)
            if violation:
                print(f"wheelcache_candidate_rejected:{src_slug}:{whl.name}:{violation}", file=sys.stderr)
                continue
            meta_path = meta_path_for(whl)
            if whl.is_symlink() or not whl.is_file() or meta_path.is_symlink() or not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if not isinstance(meta, dict):
                    raise ValueError("invalid_meta_type")
                size_val = meta.get("size")
                sha_val = meta.get("sha256")
                if (
                    meta.get("filename") != whl.name
                    or not isinstance(size_val, int)
                    or isinstance(size_val, bool)
                    or size_val < 0
                    or not isinstance(sha_val, str)
                    or not _SHA256_RE.fullmatch(sha_val)
                    or meta.get("py_abi") != expected_abi
                    or meta.get("platform") != expected_platform
                    or meta.get("index_slug") != src_slug
                ):
                    continue
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
            pin = _TRUSTED_VENDOR_WHEELS.get(whl.name)
            if pin is not None and pin != sha_val:
                conflicts[whl.name] = "vendor_pin_conflict"
                continue
            reason = _admit(whl, parsed, src_slug, sha_val, size_val, from_cache=True,
                            origin=f"bucket:{src_slug}")
            if reason not in {"ok", "already_staged", "duplicate"}:
                print(f"wheelcache_candidate_rejected:{src_slug}:{whl.name}:{reason}", file=sys.stderr)

    selected_profile = idx_slug if idx_slug != "pypi" else torch_bucket
    siblings = []
    for link in extra_links:
        if not link or link.is_symlink() or not link.is_dir():
            continue
        resolved_link = link.resolve()
        if resolved_link == bucket.resolve():
            continue
        if resolved_link.parent == cache_namespace:
            sibling = resolved_link.name
            if sibling != "pypi" and sibling != torch_bucket:
                raise ValueError(f"wheelcache_sibling_unauthorized:{sibling}")
            siblings.append((link, sibling))
            continue
        # A manifest-backed bundle is verified independently of any cache hits.
        manifest, ext_conflicts, identity = _external_trust_records(link)
        if identity is not None:
            bundle_identities.append(identity)
            mismatch = _bundle_mismatch(identity, selected_profile)
            if mismatch:
                print(mismatch, file=sys.stderr)
                if offline or identity.get("runtime") == "drumsep":
                    raise ValueError(mismatch)
                continue
        for fname, why in ext_conflicts.items():
            conflicts.setdefault(fname, why)
            print(f"wheelcache_artifact_conflict:{fname}", file=sys.stderr)
        bundle_roots = (link, link.parent, link.parent.parent)
        is_bundle = identity is not None or any(
            parent.name == "_bundled" or (parent / _BUNDLE_MANIFEST).exists() for parent in bundle_roots
        )
        filenames = set(manifest)
        if is_bundle:
            filenames.update(path.name for path in link.glob("*.whl"))
        for fname in sorted(filenames):
            whl = link / fname
            parsed = parse_wheel_filename(fname)
            if not parsed:
                if is_bundle:
                    raise ValueError(f"wheelcache_bundle_integrity:{fname}:invalid_wheel_name")
                continue
            if allowed_pkgs is not None and parsed[0] not in allowed_pkgs:
                continue
            if fname in conflicts:
                continue
            if fname not in manifest:
                raise ValueError(f"wheelcache_bundle_integrity:{fname}:missing_manifest_record")
            src_slug = idx_slug
            if src_slug == "pypi" and _backend_policy_violation(
                parsed[0], parsed[1], src_slug, expected_platform,
            ):
                if selected_profile:
                    src_slug = selected_profile
                elif identity is not None and identity.get("torch_slug"):
                    # Generic bootstrap tooling has not selected a torch profile.
                    continue
            sha_val, size_val = manifest[fname]
            reason = _admit(whl, parsed, src_slug, sha_val, size_val, from_cache=False, origin=f"external:{link}")
            if is_bundle and reason not in {"ok", "already_staged", "duplicate", "constraint_mismatch", "conflict"}:
                raise ValueError(f"wheelcache_bundle_integrity:{fname}:{reason}")

    _process_managed_dir(bucket, idx_slug)
    for link, sibling in siblings:
        _process_managed_dir(link, sibling)

    if stage_dir is not None:
        _purge_conflicts(staged_wheels, conflicts)
    else:
        for name in conflicts:
            staged_wheels.pop(name, None)
    return {
        "wheels": staged_wheels,
        "conflicts": conflicts,
        "bundle_identities": bundle_identities,
        "accounting": accounting,
    }


def _purge_conflicts(staged_wheels: dict[str, dict], conflicts: dict[str, str]) -> None:
    """A filename with an unresolved integrity conflict is never installable.

    This holds regardless of discovery order: a copy staged before the
    conflicting record was seen is removed from the stage as well.
    """
    for name in list(staged_wheels):
        if name in conflicts:
            with contextlib.suppress(OSError):
                staged_wheels[name]["path"].unlink()
            del staged_wheels[name]


def _verify_staged_digests(staged_wheels: dict[str, dict]) -> bool:
    for info in staged_wheels.values():
        path = info["path"]
        if path.is_symlink() or not path.is_file():
            return False
        if _sha256_file(path) != info["sha256"]:
            return False
    return True


def _resolve_in_stage(
    python_exe: str,
    vstage: Path,
    pip_flags: list[str],
    specs: list[str],
    *,
    ignore_installed: bool = False,
    catalog: Path | None = None,
) -> tuple[dict | None, str]:
    """Dry-run resolution restricted to verified local wheels."""
    report = vstage / f".report-{len(list(vstage.glob('.report-*')))}.json"
    cmd = _pip(python_exe, "install", "--dry-run", "--no-index", "--find-links", str(catalog or vstage),
               "--only-binary=:all:", "--report", str(report))
    if ignore_installed:
        cmd.append("--ignore-installed")
    cmd.extend(pip_flags)
    cmd.extend(specs)
    proc = _run_pip(cmd, cwd=vstage, capture=True)
    if proc.returncode != 0:
        lines = [line for line in (proc.stderr or "").splitlines() if line.strip()]
        return None, (lines[-1].strip() if lines else f"pip_rc_{proc.returncode}")
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "report_unreadable"
    finally:
        with contextlib.suppress(OSError):
            report.unlink()
    return data, ""


def _dry_run_offline_ok(
    python_exe: str,
    verified_stage: Path,
    find_links: list[Path],
    pip_flags: list[str],
    specs: list[str],
) -> bool:
    return _resolve_in_stage(python_exe, verified_stage, pip_flags, specs)[0] is not None


def _validate_closure(
    report: dict,
    vstage: Path,
    staged_wheels: dict[str, dict],
    *,
    expected_abi: str,
    expected_platform: str,
    target_env: dict,
    conflicts: dict[str, str] | None = None,
) -> list[dict]:
    """Verify that every artifact pip selected is a staged, verified artifact.

    The selected closure is checked item by item: source must be a plain file
    inside the private stage, never a direct reference; it must not carry an
    unresolved conflict from any intake route of this transaction; the bytes
    must hash to the staged digest; reported identity must match the
    filename; and the backend/dependency policy is re-applied with the extras
    pip actually requested for that item.
    """
    if not isinstance(report, dict) or not isinstance(report.get("install"), list):
        raise ValueError("wheelcache_closure_invalid:report")
    stage_root = vstage.resolve()
    closure = []
    for item in report["install"]:
        try:
            info = item["download_info"]
            url = urlsplit(info["url"])
            meta = item["metadata"]
            name = _canonicalize_name(meta["name"])
            version = str(meta["version"])
        except (KeyError, TypeError):
            raise ValueError("wheelcache_closure_invalid:item") from None
        if item.get("is_direct"):
            raise ValueError(f"wheelcache_direct_reference_rejected:{name}")
        if url.scheme != "file" or url.netloc:
            raise ValueError(f"wheelcache_unverified_source:{name}")
        path = Path(unquote(url.path))
        if conflicts and path.name in conflicts:
            raise ValueError(f"wheelcache_artifact_conflict:{path.name}")
        if path.parent.resolve() != stage_root or path.name not in staged_wheels:
            raise ValueError(f"wheelcache_unverified_source:{name}")
        staged = staged_wheels[path.name]
        if staged["pkg"] != name or staged["version"] != version:
            raise ValueError(f"wheelcache_closure_identity_mismatch:{path.name}")
        reported = ((info.get("archive_info") or {}).get("hashes") or {}).get("sha256")
        if reported is not None and reported != staged["sha256"]:
            raise ValueError(f"wheelcache_closure_digest_mismatch:{path.name}")
        metadata = staged.get("metadata")
        if metadata is None:
            raise ValueError(f"wheelcache_closure_identity_mismatch:{path.name}")
        violation = _metadata_policy_violation(
            name, staged["version"], metadata, staged["slug"], expected_platform,
            expected_abi=expected_abi, target_env=target_env,
            extras=item.get("requested_extras") or (),
        ) or _backend_policy_violation(name, staged["version"], staged["slug"], expected_platform)
        if violation:
            raise ValueError(f"wheelcache_closure_policy_violation:{path.name}:{violation}")
        closure.append({"name": name, "version": version, "file": path.name,
                        "sha256": staged["sha256"], "from_cache": staged["from_cache"],
                        "source": staged.get("origin"), "bucket": staged.get("slug")})
    return closure


def _classify_specs(specs: list[str]) -> tuple[list[dict], dict[str, set[str]]]:
    """Split install targets into requirements, verified wheel paths and local projects.

    Direct references (name @ URL, VCS or archive URLs) are rejected: their
    bytes would bypass the verified wheelhouse.
    """
    Requirement, InvalidRequirement, _, _, _ = _packaging()
    entries: list[dict] = []
    extras: dict[str, set[str]] = {}
    for spec in specs:
        text = str(spec or "").strip()
        base = re.sub(r"\[[^\]]*\]$", "", text)
        if _is_local_project_target(text):
            m = re.search(r"\[([^\]]*)\]$", text)
            entries.append({"kind": "local_project", "spec": text, "path": Path(base),
                            "extras": [e.strip() for e in (m.group(1).split(",") if m else []) if e.strip()]})
            continue
        if base.endswith(".whl") and ("/" in base or os.sep in base):
            if "://" in base:
                raise ValueError(f"wheelcache_direct_reference_rejected:{spec}")
            entries.append({"kind": "wheel_path", "spec": text, "path": Path(base)})
            continue
        try:
            req = Requirement(text)
        except InvalidRequirement:
            raise ValueError(f"wheelcache_spec_invalid:{spec}") from None
        if req.url:
            raise ValueError(f"wheelcache_direct_reference_rejected:{spec}")
        name = _canonicalize_name(req.name)
        if req.extras:
            extras.setdefault(name, set()).update(req.extras)
        entries.append({"kind": "requirement", "spec": text, "name": name})
    return entries, extras


def _online_resolution_specs(specs: list[str], staged_wheels: dict) -> tuple[list[str], list[str]]:
    """Keep local roots off the index while resolving their dependencies."""
    Requirement, _, _, Version, _ = _packaging()
    missing, local = [], []
    for spec in specs:
        req = Requirement(spec)
        candidates = [
            info for info in staged_wheels.values()
            if info["pkg"] == _canonicalize_name(req.name) and _version_satisfies(spec, info["version"])
        ]
        if not candidates:
            missing.append(spec)
            continue
        choice = max(candidates, key=lambda info: (Version(info["version"]), not info["from_cache"]))
        extras = f"[{','.join(sorted(req.extras))}]" if req.extras else ""
        local.append(f"{req.name}{extras} @ {choice['path'].resolve().as_uri()}")
    return missing, local


def _preflight_offline_closure(
    python_exe: str, specs: list[str], local: dict, pip_flags: list[str], constraint_bytes: bytes | None,
    *, ignore_installed: bool, runtime_lock: dict[str, dict] | None = None,
) -> None:
    """Resolve a hash-bound catalog before creating a cache lock or staging wheels."""
    missing, _ = _online_resolution_specs(specs, local["wheels"])
    if local["conflicts"] and missing:
        raise ValueError("wheelcache_artifact_conflict:" + ",".join(sorted(local["conflicts"])))
    if missing:
        raise ValueError("wheelcache_offline_miss:" + ",".join(missing))
    if "--no-deps" in pip_flags:
        return
    with tempfile.TemporaryDirectory(prefix="stemwerk-wheel-preflight-") as tmp:
        scratch = Path(tmp)
        catalog = scratch / "wheels.html"
        catalog.write_text("".join(
            f'<a href="{html.escape(info["path"].resolve().as_uri())}#sha256={info["sha256"]}">'
            f'{html.escape(name)}</a>\n'
            for name, info in local["wheels"].items()
        ), encoding="utf-8")
        flags = [*pip_flags, "--no-cache-dir"]
        if constraint_bytes is not None:
            flags.extend(("-c", str(_write_constraints(constraint_bytes, scratch))))
        if runtime_lock is not None:
            flags.extend(("-c", str(_write_lock_constraints(runtime_lock, scratch))))
        report, failure = _resolve_in_stage(
            python_exe, scratch, flags, specs, ignore_installed=ignore_installed, catalog=catalog,
        )
        if report is None:
            print(f"wheelcache_offline_resolution:{failure}", file=sys.stderr)
            if local["conflicts"]:
                raise ValueError("wheelcache_artifact_conflict:" + ",".join(sorted(local["conflicts"])))
            raise ValueError("wheelcache_offline_miss:" + ",".join(specs))


def _is_local_project_target(spec: str) -> bool:
    base_spec = re.sub(r"\[[^\]]*\]$", "", str(spec or "").strip())
    if not base_spec:
        return False
    if base_spec.startswith(("/", "./", "../")):
        return Path(base_spec).is_dir() or (Path(base_spec).is_file() and not base_spec.endswith(".whl"))
    return Path(base_spec).is_dir()


def reused_wheel_count(report: dict, existing) -> int:
    reused = set()
    for item in report.get("install", []):
        url = urlsplit(item.get("download_info", {}).get("url", ""))
        if url.scheme == "file" and not url.netloc:
            path = Path(unquote(url.path))
            if path in existing:
                reused.add(path)
    return len(reused)


def install_with_usage_report(command: list[str], bucket: Path, existing: set[Path]) -> int:
    usage_log = os.getenv("STEMWERK_COMPONENT_WHEEL_USAGE")
    with tempfile.TemporaryDirectory(prefix=".tmp-report-", dir=bucket) as directory:
        report = Path(directory) / "install.json"
        result = subprocess.run([*command, "--report", str(report)], stdout=sys.stderr,
                                env=_isolated_pip_env(), cwd=directory)
        if result.returncode == 0:
            try:
                reused = reused_wheel_count(json.loads(report.read_text(encoding="utf-8")), existing)
                installed = len(json.loads(report.read_text(encoding="utf-8")).get("install", []))
                print(f"wheelcache_installed_count={installed} wheelcache_reused_count={reused}", file=sys.stderr)
                if reused and usage_log:
                    with open(usage_log, "a", encoding="ascii") as stream:
                        stream.write(f"{reused}\n")
            except (OSError, ValueError, TypeError, AttributeError):
                # Reporting must not turn a successful installation into a failure.
                pass
        return result.returncode


def _bundle_mismatch(identity: dict, selected: str | None) -> str | None:
    declared = identity.get("torch_slug")
    if declared is None or selected is None or declared == selected:
        return None
    return f"wheelcache_bundle_bucket_mismatch:{identity['wheelhouse']}:{declared}:{selected}"


def _check_bundle_identities(
    identities: list[dict], idx_slug: str, torch_bucket: str | None, *, offline: bool
) -> list[str]:
    """Compare each bundled wheelhouse's declared torch bucket with this operation's.

    A DrumSep wheelhouse is the declared source for its runtime, so a
    disagreement is always fatal; any wheelhouse disagreement is fatal
    offline. Otherwise it is reported and the wheelhouse is not used.
    """
    selected = idx_slug if idx_slug != "pypi" else torch_bucket
    mismatches = []
    for identity in identities:
        mismatch = _bundle_mismatch(identity, selected)
        if mismatch is None:
            continue
        print(mismatch, file=sys.stderr)
        if offline or identity.get("runtime") == "drumsep":
            raise ValueError(mismatch)
        mismatches.append(mismatch)
    return mismatches


def _project_build_requirements(project: Path) -> list[str]:
    """PEP 518 build requirements of a local project (setuptools default when absent)."""
    pyproject = project / "pyproject.toml"
    if not pyproject.is_file():
        return ["setuptools>=40.8.0", "wheel"]
    import tomllib

    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        requires = data.get("build-system", {}).get("requires", ["setuptools>=40.8.0", "wheel"])
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        raise ValueError("wheelcache_local_build_metadata_invalid") from None
    if not isinstance(requires, list) or not all(isinstance(r, str) for r in requires):
        raise ValueError("wheelcache_local_build_metadata_invalid")
    return requires


def _build_local_project(
    python_exe: str,
    project: Path,
    out_dir: Path,
    vstage: Path,
    *,
    offline: bool = True,
    index_url: str | None = None,
) -> Path:
    """Build a local project into a wheel from verified build requirements only.

    Build requirements are acquired into the verified stage beforehand (by the
    same origin-enforced, hash-pinned acquisition as runtime artifacts), so
    pip's isolated build environment always resolves with --no-index from the
    stage. The built wheel is then digest-recorded, policy-checked and
    hash-installed like any other staged artifact.
    """
    cmd = _pip(python_exe, "wheel", "--no-deps", "--no-cache-dir", "--wheel-dir", str(out_dir),
               "--find-links", str(vstage), "--no-index", str(project))
    proc = _run_pip(cmd, cwd=out_dir)
    if proc.returncode != 0:
        raise ValueError(f"wheelcache_install_failed:{proc.returncode}")
    built = sorted(out_dir.glob("*.whl"))
    if len(built) != 1:
        raise ValueError("wheelcache_local_build_ambiguous")
    return built[0]


# Artifact hosts an index may legitimately redirect file downloads to. Any
# other host in a resolved closure is refused before a byte is downloaded.
_INDEX_ARTIFACT_HOSTS = {
    "pypi.org": frozenset({"files.pythonhosted.org"}),
    # The PyTorch indexes also link some shared dependencies (e.g. fsspec) to PyPI's file host.
    "download.pytorch.org": frozenset({"download.pytorch.org", "download-r2.pytorch.org", "files.pythonhosted.org"}),
}


def _allowed_artifact_hosts(index_url: str) -> frozenset[str]:
    host = urlsplit(index_url).netloc
    return frozenset({host}) | _INDEX_ARTIFACT_HOSTS.get(host, frozenset())


class _OriginGuard:
    """Loopback CONNECT proxy that admits only approved HTTPS origins.

    pip is given this proxy for every online command, so the allowlist is
    enforced on the effective destination of each connection: index pages,
    metadata, artifacts and any redirect target alike. TLS still terminates
    at the origin, so pip also certificate-verifies the admitted host. Each
    tunnel request is recorded per phase; refused hosts never get a byte.
    An environment HTTPS proxy, when configured, is used as the upstream hop.
    """

    def __init__(self, allowed: frozenset[str]):
        self.allowed = frozenset(h.lower() for h in allowed)
        self.events: list[dict] = []
        self.phase = "unset"
        self._lock = threading.Lock()
        self._upstream = self._upstream_proxy()

    @staticmethod
    def _upstream_proxy() -> tuple[str, int, str | None] | None:
        for key in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
            value = os.environ.get(key, "").strip()
            if not value:
                continue
            parts = urlsplit(value if "://" in value else f"http://{value}")
            if parts.scheme != "http" or not parts.hostname:
                raise ValueError("wheelcache_proxy_unsupported")
            auth = None
            if parts.username is not None:
                raw = f"{unquote(parts.username)}:{unquote(parts.password or '')}".encode()
                auth = base64.b64encode(raw).decode("ascii")
            return parts.hostname, parts.port or 80, auth
        return None

    def __enter__(self) -> "_OriginGuard":
        guard = self

        class _Handler(socketserver.BaseRequestHandler):
            def handle(self):
                guard._tunnel(self.request)

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self._server.server_address[1]
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()

    def hosts(self, phase: str, *, admitted: bool = True) -> list[str]:
        with self._lock:
            return sorted({e["host"] for e in self.events if e["phase"] == phase and e["admitted"] is admitted})

    def _connect(self, host: str) -> socket.socket:
        if self._upstream is None:
            return socket.create_connection((host, 443), timeout=60)
        proxy_host, proxy_port, auth = self._upstream
        sock = socket.create_connection((proxy_host, proxy_port), timeout=60)
        request = f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n"
        if auth:
            request += f"Proxy-Authorization: Basic {auth}\r\n"
        sock.sendall((request + "\r\n").encode("ascii"))
        reply = b""
        while b"\r\n\r\n" not in reply and len(reply) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            reply += chunk
        status = reply.split(b"\r\n", 1)[0].split()
        if len(status) < 2 or status[1] != b"200":
            sock.close()
            raise OSError("upstream proxy refused the tunnel")
        return sock

    def _tunnel(self, client: socket.socket) -> None:
        client.settimeout(60)
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = client.recv(4096)
            if not chunk or len(head) > 65536:
                return
            head += chunk
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = line.split()
        target = parts[1] if len(parts) == 3 and parts[0] == "CONNECT" else ""
        host, _, port = target.rpartition(":")
        host = host.lower()
        admitted = port == "443" and host in self.allowed
        with self._lock:
            self.events.append({"phase": self.phase, "host": host or line[:120],
                                "port": port, "admitted": admitted})
        if not admitted:
            client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return
        try:
            upstream = self._connect(host)
        except OSError:
            client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            return
        with upstream:
            client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            rest = head.split(b"\r\n\r\n", 1)[1]
            if rest:
                upstream.sendall(rest)
            with selectors.DefaultSelector() as sel:
                sel.register(client, selectors.EVENT_READ, upstream)
                sel.register(upstream, selectors.EVENT_READ, client)
                while True:
                    ready = sel.select(timeout=300)
                    if not ready:
                        return
                    for key, _ in ready:
                        try:
                            data = key.fileobj.recv(65536)
                        except OSError:
                            return
                        if not data:
                            return
                        key.data.sendall(data)


_PYPI_HOST = "pypi.org"


def _verifying_context() -> ssl.SSLContext:
    """The system store plus the roots pip itself ships with."""
    context = ssl.create_default_context()
    for name in ("certifi", "pip._vendor.certifi"):
        try:
            context.load_verify_locations(cafile=importlib.import_module(name).where())
            break
        except Exception:
            continue
    return context


def _pypi_published_sha256(guard: _OriginGuard, name: str, filename: str) -> str | None:
    """SHA-256 that PyPI publishes for this exact wheel, or None if PyPI has no such file.

    PyPI is the upstream for the shared dependencies the PyTorch indexes
    re-host without a hash. The lookup is a PEP 691 JSON page fetched through
    the origin guard from pypi.org only, certificate-verified, with no
    redirect followed.
    """
    port = urlsplit(guard.url).port
    conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=60, context=_verifying_context())
    conn.set_tunnel(_PYPI_HOST, 443)
    try:
        conn.request("GET", f"/simple/{quote(_canonicalize_name(name))}/",
                     headers={"Accept": "application/vnd.pypi.simple.v1+json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"wheelcache_upstream_lookup_failed:{name}:{response.status}")
        page = json.loads(response.read())
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
        raise ValueError(f"wheelcache_upstream_lookup_failed:{name}") from exc
    finally:
        conn.close()
    wanted = parse_wheel_filename(filename)
    for entry in page.get("files", []) if isinstance(page, dict) else []:
        if not isinstance(entry, dict) or parse_wheel_filename(str(entry.get("filename", ""))) != wanted:
            continue
        digest = (entry.get("hashes") or {}).get("sha256")
        if isinstance(digest, str) and _SHA256_RE.fullmatch(digest):
            return digest
    return None


def _acquire_online(
    python_exe: str,
    vstage: Path,
    dest: Path,
    index_url: str,
    resolution_flags: list[str],
    specs: list[str],
    *,
    no_deps: bool,
    audit: list[dict] | None = None,
    local_specs: tuple[str, ...] = (),
    runtime_lock: dict[str, dict] | None = None,
    locked: list[dict] | None = None,
    target: tuple[str, str] | None = None,
) -> list[dict]:
    """Origin-enforced, checksum-verified acquisition of exactly the resolved closure.

    Every network request of every phase is tunnelled through an
    _OriginGuard, so the allowlist binds the effective destination of each
    connection, redirects included, not only the URLs pip reports. Any
    refused connection attempt fails the acquisition.
    1. Resolve the complete closure (nested dependencies included) against
       the explicit index plus the verified stage, without installing.
    2. Refuse any item that is a direct reference or is reported on a host
       the index is not allowed to use, before a byte is downloaded.
    3. Checksum authority: the SHA-256 the index publishes with the link.
       Where the index publishes none (the PyTorch indexes omit it for some
       re-hosted PyPI files), the SHA-256 PyPI publishes for the identical
       wheel, looked up from pypi.org only. Only when neither exists is the
       artifact accepted trust-on-first-use, and labeled so.
    4. Download index-hashed artifacts by name==version under
       --require-hashes, and every other artifact only from its exact
       validated URL (under --require-hashes when PyPI publishes its digest).
    5. Check that exactly the wanted set arrived and recompute every digest.
    Each record keeps apart the requested source, the effective hosts
    admitted while it was downloaded, the published checksum and its
    authority, and the locally computed digest.
    With runtime_lock, the resolution is constrained to the locked version of
    every governed distribution (runtime_lock_constraints), and no governed
    distribution in the resolved plan is downloaded: each must name a locked
    artifact exactly, and the verified copy of that artifact in the stage is
    used instead (use_locked_artifacts, target = (py_abi, platform)).
    Anything else is refused before a byte is downloaded.
    With locked (entries of a runtime lock), nothing is resolved: exactly
    those files are downloaded from their locked URLs under their locked
    digests, and each URL host must be allowed for the index.
    """
    scratch = dest.parent / f"{dest.name}.resolve"
    scratch.mkdir(mode=0o700)
    allowed = _allowed_artifact_hosts(index_url)
    phases: dict[str, dict] = {}
    lock_artifacts_used: list[dict] = []
    lock_constraints: list[str] = []

    def _close_phase(guard: _OriginGuard, phase: str) -> list[str]:
        refused = guard.hosts(phase, admitted=False)
        admitted = guard.hosts(phase)
        phases[phase] = {"admitted": admitted, "refused": refused}
        if refused:
            raise ValueError(f"wheelcache_unauthorized_origin_attempt:{phase}:{','.join(refused)}")
        return admitted

    try:
        with _OriginGuard(allowed) as guard:
            if locked is not None:
                wanted = []
                for entry in locked:
                    if urlsplit(entry["url"]).scheme != "https" or entry["host"] not in allowed:
                        raise ValueError(f"wheelcache_unauthorized_origin:{entry['name']}:{entry['host']}")
                    wanted.append({"name": entry["name"], "version": entry["version"], "url": entry["url"],
                                   "host": entry["host"], "file": entry["file"], "hash_source": "runtime_lock",
                                   "published_sha256": entry["sha256"], "hash_authority": "runtime_lock",
                                   "trust_on_first_use": False, "resolution_hosts": []})
            else:
                report_path = scratch / "report.json"
                common = ["--only-binary=:all:", "--find-links", str(vstage), "--index-url", index_url,
                          "--cache-dir", str(scratch / "http")]
                if runtime_lock is not None:
                    lock_file = _write_lock_constraints(runtime_lock, scratch)
                    lock_constraints = lock_file.read_text(encoding="utf-8").splitlines()
                    common += ["-c", str(lock_file)]
                cmd = _pip(python_exe, "install", "--dry-run", "--ignore-installed", "--report", str(report_path),
                           *common, *resolution_flags, *specs, *local_specs)
                guard.phase = "resolution"
                proc = _run_pip(cmd, cwd=scratch, capture=True, guard=guard)
                resolution_hosts = _close_phase(guard, "resolution")
                if proc.returncode != 0:
                    lines = [line for line in (proc.stderr or "").splitlines() if line.strip()]
                    print(f"wheelcache_online_resolution:{lines[-1].strip() if lines else proc.returncode}", file=sys.stderr)
                    raise ValueError(f"wheelcache_download_failed:{proc.returncode}")
                report = json.loads(report_path.read_text(encoding="utf-8"))
                stage_root = vstage.resolve()
                local_urls = {spec.rsplit(" @ ", 1)[1] for spec in local_specs}
                wanted: list[dict] = []
                for item in report.get("install", []):
                    info = item.get("download_info") or {}
                    url = urlsplit(str(info.get("url", "")))
                    name = _canonicalize_name((item.get("metadata") or {}).get("name", ""))
                    version = str((item.get("metadata") or {}).get("version", ""))
                    if item.get("is_direct") and url.geturl() not in local_urls:
                        raise ValueError(f"wheelcache_direct_reference_rejected:{name}")
                    if url.scheme == "file" and not url.netloc:
                        path = Path(unquote(url.path))
                        if path.parent.resolve() != stage_root or not path.is_file():
                            raise ValueError(f"wheelcache_unverified_source:{name}")
                        continue
                    if url.scheme != "https" or url.netloc not in allowed:
                        raise ValueError(f"wheelcache_unauthorized_origin:{name}:{url.scheme}://{url.netloc}")
                    digest = ((info.get("archive_info") or {}).get("hashes") or {}).get("sha256")
                    published = isinstance(digest, str) and bool(_SHA256_RE.fullmatch(digest))
                    if not Path(unquote(url.path)).name.endswith(".whl"):
                        raise ValueError(f"wheelcache_unverified_source:{name}")
                    wanted.append({"name": name, "version": version, "url": url._replace(fragment="").geturl(),
                                   "host": url.netloc, "file": Path(unquote(url.path)).name,
                                   "hash_source": "index" if published else "computed",
                                   "published_sha256": digest if published else None,
                                   "hash_authority": urlsplit(index_url).netloc if published else None,
                                   "trust_on_first_use": False, "resolution_hosts": resolution_hosts})
                if runtime_lock is not None:
                    wanted, lock_artifacts_used = use_locked_artifacts(wanted, runtime_lock, vstage, target)
            if not wanted:
                return []
            unhashed = [w for w in wanted if w["hash_source"] == "computed"]
            if unhashed:
                with _OriginGuard(frozenset({_PYPI_HOST})) as upstream:
                    upstream.phase = "corroboration"
                    try:
                        for w in unhashed:
                            pypi_digest = _pypi_published_sha256(upstream, w["name"], w["file"])
                            if pypi_digest is None:
                                w["trust_on_first_use"] = True
                            else:
                                w.update(hash_source="pypi", published_sha256=pypi_digest,
                                         hash_authority=_PYPI_HOST)
                    finally:
                        _close_phase(upstream, "corroboration")
            base = ["--no-deps", "--dest", str(dest), "--only-binary=:all:", "--cache-dir", str(scratch / "http")]
            hashed = [w for w in wanted if w["hash_source"] == "index"]
            if hashed:
                pinned = scratch / "acquire.txt"
                pinned.write_text("".join(f"{w['name']}=={w['version']} --hash=sha256:{w['published_sha256']}\n"
                                          for w in hashed), encoding="utf-8")
                guard.phase = "download:index"
                proc = _run_pip(_pip(python_exe, "download", "--require-hashes", "--index-url", index_url, *base,
                                     "-r", str(pinned)), cwd=scratch, guard=guard)
                hosts = _close_phase(guard, "download:index")
                if proc.returncode != 0:
                    raise ValueError(f"wheelcache_download_failed:{proc.returncode}")
                for w in hashed:
                    w["effective_hosts"] = hosts
            for w in wanted:
                if w["hash_source"] == "index":
                    continue
                phase = f"download:{w['file']}"
                if w["published_sha256"]:
                    pinned = scratch / f"acquire-{len(phases)}.txt"
                    pinned.write_text(f"{w['url']} --hash=sha256:{w['published_sha256']}\n", encoding="utf-8")
                    args = ["--require-hashes", "-r", str(pinned)]
                else:
                    args = [w["url"]]
                guard.phase = phase
                proc = _run_pip(_pip(python_exe, "download", "--no-index", *base, *args), cwd=scratch, guard=guard)
                w["effective_hosts"] = _close_phase(guard, phase)
                if proc.returncode != 0:
                    raise ValueError(f"wheelcache_download_failed:{proc.returncode}")
        arrived = {p.name for p in dest.iterdir()}
        if arrived != {w["file"] for w in wanted}:
            raise ValueError("wheelcache_acquisition_mismatch")
        for w in wanted:
            w["computed_sha256"] = _sha256_file(dest / w["file"])
            if w["published_sha256"] is not None and w["computed_sha256"] != w["published_sha256"]:
                raise ValueError("wheelcache_acquisition_mismatch")
            # The retained identity is always the digest of the bytes kept.
            w["sha256"] = w["computed_sha256"]
        return wanted
    finally:
        if audit is not None:
            audit.append({"index_url": index_url, "allowed_hosts": sorted(allowed), "phases": phases,
                          "lock_constraints": lock_constraints, "lock_artifacts_used": lock_artifacts_used})
        shutil.rmtree(scratch, ignore_errors=True)


_DEFAULT_INDEX_URL = "https://pypi.org/simple"


def cache_and_install(
    python_exe: str,
    cache_base: Path,
    specs: list[str],
    *,
    index_url: str | None = None,
    find_links: list[Path] | None = None,
    constraints: str | None = None,
    no_deps: bool = False,
    upgrade: bool = False,
    force_reinstall: bool = False,
    offline: bool = False,
    backend: str = "",
    prepare_only: bool = False,
    binary_flags: list[str] | None = None,
    torch_bucket: str | None = None,
    constraints_sha256: str | None = None,
    runtime_lock: str | None = None,
) -> dict:
    try:
        target = python_target_info(python_exe)
        py_abi, sys_name, arch = target["abi"], target["system"], target["machine"]
        target_env = {**target["env"], "extra": ""}
        target_tags = target["tags"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, subprocess.SubprocessError):
        py_abi, sys_name, arch = python_abi_info(python_exe)
        target_env = None
        target_tags = None
    plat = normalize_platform(sys_name, arch)
    if target_tags is not None:
        register_target_tags(py_abi, plat, target_tags)
    if target_env is None:
        target_env = _marker_environment_for(py_abi, plat)
    idx_slug = normalize_index_slug(index_url, backend)
    lock_entries = None
    if runtime_lock is not None:
        lock_entries = load_runtime_lock(runtime_lock, py_abi, plat)
        if idx_slug not in {runtime_lock, "pypi"}:
            raise ValueError(f"wheelcache_lock_target_mismatch:{runtime_lock}:{idx_slug}")
    if torch_bucket is not None:
        torch_bucket = torch_bucket.strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]+", torch_bucket) or not _torch_profile_slug(torch_bucket):
            raise ValueError(f"wheelcache_sibling_unauthorized:{torch_bucket}")
        if idx_slug != "pypi" and torch_bucket != idx_slug:
            raise ValueError(f"wheelcache_sibling_unauthorized:{torch_bucket}")
    cache_base = Path(cache_base)
    bucket = bucket_dir(cache_base, py_abi, plat, idx_slug)
    _reject_symlinked_path(bucket, stop=bucket.parent)
    pypi_bucket = bucket_dir(cache_base, py_abi, plat, "pypi")
    extra_links = [Path(p) for p in (find_links or []) if p]
    if idx_slug != "pypi" and pypi_bucket.is_dir():
        extra_links.append(pypi_bucket)
    shared = [
        link.resolve() for link in extra_links
        if link.is_dir() and not link.is_symlink() and link.resolve().parent == bucket.parent.resolve()
    ] if bucket.parent.is_dir() else []

    entries, extras_by_name = _classify_specs(specs)
    if prepare_only and any(e["kind"] == "local_project" for e in entries):
        raise ValueError("wheelcache_prepare_local_project_unsupported")

    pip_flags = list(binary_flags or [])
    if no_deps:
        pip_flags.append("--no-deps")
    if upgrade:
        pip_flags.append("--upgrade")
    if force_reinstall:
        pip_flags.append("--force-reinstall")

    offline_active = offline or is_offline_env()
    constraint_bytes = None
    pinned_constraints: dict[str, str] = {}
    if constraints:
        constraint_bytes = _read_constraints(constraints, constraints_sha256)
        pinned_constraints = _exact_pins(_parse_constraint_text(constraint_bytes.decode("utf-8")), target_env)
    elif constraints_sha256 is not None:
        raise ValueError("wheelcache_constraints_missing")

    Requirement, _, _, _, _ = _packaging()
    entries = [
        entry for entry in entries
        if entry["kind"] != "requirement" or _requirement_applies(Requirement(entry["spec"]), target_env, ())
    ]
    all_requirements = all(e["kind"] == "requirement" for e in entries)
    allowed_pkgs = {e["name"] for e in entries} if no_deps and all_requirements else None
    staging_kwargs = dict(
        pinned_constraints=pinned_constraints, torch_bucket=torch_bucket,
        target_env=target_env, extras_by_name=extras_by_name, offline=offline_active,
    )
    if offline_active and all_requirements and entries:
        local = _stage_verified_sources(
            None, bucket, extra_links, py_abi, plat, idx_slug,
            allowed_pkgs=allowed_pkgs, **staging_kwargs,
        )
        _preflight_offline_closure(
            python_exe, [e["spec"] for e in entries], local, pip_flags, constraint_bytes,
            ignore_installed=prepare_only, runtime_lock=lock_entries,
        )

    with _bucket_locks(bucket, shared):
        _clean_interrupted_staging(bucket)
        with tempfile.TemporaryDirectory(prefix=".tmp-verified-", dir=bucket) as vtmp:
            vstage = Path(vtmp)
            os.chmod(vstage, 0o700)
            if constraint_bytes is not None:
                pip_flags.extend(("-c", str(_write_constraints(constraint_bytes, vstage))))
            stage_flags = list(pip_flags)
            if lock_entries is not None:
                # F1d: every resolution under the lock, from the stage or
                # online, holds each governed distribution to its locked version.
                stage_flags.extend(("-c", str(_write_lock_constraints(lock_entries, vstage))))

            staged = _stage_verified_sources(
                vstage, bucket, extra_links, py_abi, plat, idx_slug,
                allowed_pkgs=allowed_pkgs, **staging_kwargs,
            )
            staged_wheels = staged["wheels"]
            conflicts = staged["conflicts"]
            accounting = staged["accounting"]
            acquired: list[dict] = []
            origin_audit: list[dict] = []
            downloaded: list[str] = []

            def _acquire(acquire_specs: list[str], flags: list[str], *, deps_off: bool,
                         local_specs: tuple[str, ...] = (), locked: list[dict] | None = None) -> None:
                with tempfile.TemporaryDirectory(prefix=".tmp-dl-", dir=bucket) as tmp:
                    tmp_path = Path(tmp)
                    records = _acquire_online(
                        python_exe, vstage, tmp_path, index_url or _DEFAULT_INDEX_URL, flags, acquire_specs,
                        no_deps=deps_off, audit=origin_audit,
                        **({"local_specs": local_specs} if local_specs else {}),
                        runtime_lock=lock_entries, locked=locked, target=(py_abi, plat),
                    )
                    promoted = promote_downloaded_wheels(
                        tmp_path, bucket, py_abi, plat, idx_slug,
                        pinned_constraints=pinned_constraints,
                        known_digests={name: info["sha256"] for name, info in staged_wheels.items()},
                        target_env=target_env, extras_by_name=extras_by_name, conflicted=set(conflicts),
                    )
                acquired.extend(records)
                downloaded.extend(p.name for p in promoted)
                print(f"wheelcache_downloaded_count={len(promoted)}", file=sys.stderr)
                if promoted:
                    _stage_verified_sources(
                        vstage, bucket, [], py_abi, plat, idx_slug,
                        staged_wheels=staged_wheels, conflicts=conflicts, accounting=accounting,
                        **staging_kwargs,
                    )
                    for p in promoted:
                        if p.name in staged_wheels:
                            staged_wheels[p.name]["from_cache"] = False

            def _conflict_or(error: str) -> ValueError:
                if conflicts:
                    return ValueError("wheelcache_artifact_conflict:" + ",".join(sorted(conflicts)))
                return ValueError(error)

            def _late_intake_prior(name: str, sha256: str, origin: str) -> dict | None:
                # Explicit wheels and local builds obey the same conflict set as
                # every staged source: a conflicted name never becomes installable,
                # and a second digest for a staged name is a new conflict.
                if name in conflicts:
                    raise ValueError(f"wheelcache_artifact_conflict:{name}")
                prior = staged_wheels.get(name)
                if prior is not None and prior["sha256"] != sha256:
                    conflicts[name] = f"{prior['origin']}!={origin}"
                    _purge_conflicts(staged_wheels, conflicts)
                    print(f"wheelcache_artifact_conflict:{name}", file=sys.stderr)
                    raise ValueError(f"wheelcache_artifact_conflict:{name}")
                return prior

            # Explicit wheel paths and local projects become verified staged
            # artifacts; the resolver only ever sees name==version for them.
            resolved_specs: list[str] = []
            for entry in entries:
                if entry["kind"] == "requirement":
                    resolved_specs.append(entry["spec"])
                    continue
                if entry["kind"] == "wheel_path":
                    src = entry["path"]
                    digests, ext_conflicts, _ = _external_trust_records(src.parent)
                    record = digests.get(src.name)
                    if record is None or src.name in ext_conflicts:
                        raise ValueError(f"wheelcache_untrusted_artifact:{src.name}")
                    parsed = parse_wheel_filename(src.name)
                    if parsed is None:
                        raise ValueError(f"wheelcache_untrusted_artifact:{src.name}")
                    prior = _late_intake_prior(src.name, record[0], f"external:{src.parent}")
                    if prior is None:
                        ok, staged_path, reason = _copy_and_verify_wheel_into_stage(
                            src, vstage, expected_abi=py_abi, expected_platform=plat,
                            expected_slug=idx_slug, expected_sha256=record[0], expected_size=record[1],
                            pinned_constraints=pinned_constraints, target_env=target_env,
                            accounting=accounting,
                        )
                        if not ok or staged_path is None:
                            raise ValueError(f"wheelcache_untrusted_artifact:{src.name}:{reason}")
                        staged_wheels[src.name] = {
                            "path": staged_path, "source_path": src.resolve(), "pkg": parsed[0],
                            "version": parsed[1], "size": staged_path.stat().st_size, "sha256": record[0],
                            "from_cache": False, "slug": idx_slug, "origin": f"external:{src.parent}",
                            "metadata": accounting["metadata"][src.name],
                        }
                    resolved_specs.append(f"{parsed[0]}=={parsed[1]}")
                    continue
                build_requires = _project_build_requirements(entry["path"])
                if not offline_active and _resolve_in_stage(
                        python_exe, vstage, ["--only-binary=:all:"], build_requires, ignore_installed=True)[0] is None:
                    _acquire(build_requires, [], deps_off=False)
                build_dir = Path(tempfile.mkdtemp(prefix=".tmp-build-", dir=bucket))
                try:
                    built = _build_local_project(python_exe, entry["path"], build_dir, vstage)
                    parsed = parse_wheel_filename(built.name)
                    digest = _sha256_file(built)
                    if _late_intake_prior(built.name, digest, f"local:{entry['path']}") is None:
                        ok, staged_path, reason = _copy_and_verify_wheel_into_stage(
                            built, vstage, expected_abi=py_abi, expected_platform=plat,
                            expected_slug=idx_slug, expected_sha256=digest,
                            pinned_constraints=pinned_constraints, target_env=target_env,
                            extras=entry["extras"], accounting=accounting,
                        )
                        if not ok or staged_path is None or parsed is None:
                            raise ValueError(f"wheelcache_local_build_rejected:{built.name}:{reason}")
                        staged_wheels[built.name] = {
                            "path": staged_path, "source_path": built, "pkg": parsed[0],
                            "version": parsed[1], "size": staged_path.stat().st_size, "sha256": digest,
                            "from_cache": False, "slug": idx_slug, "origin": f"local:{entry['path']}",
                            "metadata": accounting["metadata"][built.name],
                        }
                finally:
                    shutil.rmtree(build_dir, ignore_errors=True)
                extras = f"[{','.join(entry['extras'])}]" if entry["extras"] else ""
                resolved_specs.append(f"{parsed[0]}{extras}=={parsed[1]}")

            def _roots_staged() -> list[str]:
                return specs_satisfied_by_wheels(resolved_specs, staged_wheels, None)[1]

            missing_specs = _roots_staged()
            report = None
            failure = "roots_missing"
            if not missing_specs:
                report, failure = _resolve_in_stage(
                    python_exe, vstage, stage_flags, resolved_specs or specs, ignore_installed=prepare_only
                )
            cache_hit = report is not None
            if not cache_hit:
                if conflicts:
                    raise _conflict_or("wheelcache_resolution_failed")
                if offline_active:
                    detail = ",".join(missing_specs) if missing_specs else ",".join(resolved_specs)
                    print(f"wheelcache_offline_resolution:{failure}", file=sys.stderr)
                    raise _conflict_or(f"wheelcache_offline_miss:{detail}")
                resolution_flags = [f for f in pip_flags if f not in {"--upgrade", "--force-reinstall"}]
                if lock_entries is not None and idx_slug == runtime_lock:
                    # The profile bucket is filled from the lock only: no live
                    # index resolution, so index link changes cannot alter it.
                    locked = [e for e in lock_entries.values() if e["file"] not in staged_wheels]
                    if locked:
                        _acquire([], [], deps_off=True, locked=locked)
                else:
                    missing, local = _online_resolution_specs(resolved_specs, staged_wheels)
                    if missing or (local and not no_deps):
                        _acquire(missing, resolution_flags, deps_off=no_deps,
                                 local_specs=tuple(local) if not no_deps else ())
                missing_specs = _roots_staged()
                if missing_specs:
                    raise _conflict_or(f"wheelcache_resolution_failed:{','.join(missing_specs)}")
                report, failure = _resolve_in_stage(
                    python_exe, vstage, stage_flags, resolved_specs, ignore_installed=prepare_only
                )
                if report is None:
                    raise _conflict_or(f"wheelcache_resolution_failed:{failure}")

            closure = _validate_closure(
                report, vstage, staged_wheels,
                expected_abi=py_abi, expected_platform=plat, target_env=target_env, conflicts=conflicts,
            )
            if lock_entries is not None:
                check_runtime_lock(closure, lock_entries, "closure")
            print(
                f"wheelcache_staged_bytes={accounting.get('staged_bytes', 0)} "
                f"wheelcache_reflinked_bytes={accounting.get('reflinked_bytes', 0)} "
                f"wheelcache_closure_count={len(closure)}",
                file=sys.stderr,
            )
            result = {
                "bucket": str(bucket),
                "py_abi": py_abi,
                "platform": plat,
                "index_slug": idx_slug,
                "cache_hit": cache_hit,
                "downloaded": downloaded,
                "corrupt_removed": [],
                "closure": closure,
                "conflicts": dict(conflicts),
                "acquired": acquired,
                "download_urls": sorted({a["url"] for a in acquired}),
                "download_hosts": sorted({a["host"] for a in acquired}),
                "effective_hosts": sorted({h for a in acquired for h in a.get("effective_hosts", [])}),
                "origin_audit": origin_audit,
            }
            if prepare_only:
                return result
            if not _verify_staged_digests({item["file"]: staged_wheels[item["file"]] for item in closure}):
                raise ValueError("wheelcache_staging_integrity_failed")
            if not closure:
                print("wheelcache_installed_count=0 wheelcache_reused_count=0", file=sys.stderr)
                return result
            hashed = vstage / ".closure-requirements.txt"
            hashed.write_text(
                "".join(f"{item['name']}=={item['version']} --hash=sha256:{item['sha256']}\n" for item in closure),
                encoding="utf-8",
            )
            install_cmd = _pip(
                python_exe, "install", "--no-index", "--no-cache-dir", "--no-deps", "--require-hashes",
                "--only-binary=:all:", "--find-links", str(vstage),
            )
            if force_reinstall:
                install_cmd.append("--force-reinstall")
            install_cmd.extend(("-r", str(hashed)))
            existing = {
                staged_wheels[item["file"]]["path"].resolve() for item in closure if item["from_cache"]
            }
            install_status = install_with_usage_report(install_cmd, bucket, existing)
            if install_status != 0:
                raise ValueError(f"wheelcache_install_failed:{install_status}")
            return result


def inspect_wheelcache_compatibility(root: Path, system: str, machine: str, *, py_abi: str = "cp312") -> dict:
    """Classify existing wheels in their own buckets without locks or writes."""
    platform = normalize_platform(system, machine)
    namespace = root / f"{py_abi}-{platform}"
    report = {"py_abi": py_abi, "platform": platform, "buckets": {}}
    if root.is_symlink() or namespace.is_symlink() or not namespace.is_dir():
        return report
    for bucket in sorted(namespace.iterdir()):
        if bucket.is_symlink() or not bucket.is_dir():
            continue
        reuse, ignored = [], []
        for path in sorted(bucket.glob("*.whl")):
            ok, reason, size = inspect_cached_wheel_metadata(path, py_abi, platform, bucket.name)
            if ok:
                try:
                    meta = json.loads(meta_path_for(path).read_bytes())
                    digest = meta["sha256"]
                    if _TRUSTED_VENDOR_WHEELS.get(path.name, digest) != digest:
                        reason = "vendor_pin_conflict"
                    else:
                        _, reason = _check_wheel_payload(path, py_abi, platform, bucket.name, digest, size)
                except (OSError, ValueError, KeyError, TypeError):
                    reason = "malformed_metadata"
            if reason == "ok":
                reuse.append({"name": path.name, "bytes": size})
            else:
                if size is None and not path.is_symlink():
                    with contextlib.suppress(OSError):
                        size = path.stat().st_size
                ignored.append({"name": path.name, "reason": reason, "bytes": size})
        report["buckets"][bucket.name] = {
            "reusable": reuse, "ignored": ignored,
            "reusable_bytes": sum(row["bytes"] for row in reuse),
            "ignored_bytes": sum(row["bytes"] or 0 for row in ignored),
        }
    return report


def inspect_wheelcache_summary(
    root: Path,
    system: str,
    machine: str,
    backend: str,
    probes: dict,
    *,
    py_abi: str = "cp312",
) -> dict:
    plat = normalize_platform(system, machine)
    index_slugs = ["pypi", "rocm7.0", "rocm6.4", "rocm6.2", "rocm6.1"] if backend == "rocm" else (["pypi", "cu128", "cu126", "cpu"] if backend == "cuda" else ["pypi", "cpu"])
    cached_bytes = 0
    torch_cached_bytes = 0
    unverified_entries = 0
    invalid_metadata_entries = 0
    buckets = {}
    if root.is_dir() and not root.is_symlink():
        for slug in index_slugs:
            bdir = bucket_dir(root, py_abi, plat, slug)
            if not bdir.is_dir() or bdir.is_symlink():
                continue
            listed = list_estimated_wheels(bdir, py_abi, plat, slug)
            estimated = listed["wheels"]
            total = sum(info["size"] for info in estimated.values())
            bucket_unverified = len(listed["unverified"])
            bucket_invalid_meta = listed["invalid_metadata"]
            buckets[slug] = {
                "path": str(bdir),
                "wheel_count": len(estimated),
                "bytes": total,
                "estimated": True,
                "integrity_verified": False,
                "unverified_entries": bucket_unverified,
                "invalid_metadata_entries": bucket_invalid_meta,
            }
            cached_bytes += total
            unverified_entries += bucket_unverified
            invalid_metadata_entries += bucket_invalid_meta
            if slug != "pypi":
                torch_cached_bytes += sum(
                    info["size"] for info in estimated.values()
                    if info["pkg"] in {"torch", "torchvision", "torchaudio", "triton-rocm", "pytorch-triton-rocm"}
                )
    if cached_bytes == 0 and invalid_metadata_entries > 0:
        estimate_status = "unknown"
    elif cached_bytes > 0 and invalid_metadata_entries > 0:
        estimate_status = "partial"
    elif cached_bytes > 0:
        estimate_status = "estimated"
    else:
        estimate_status = "empty"
    return {
        "root": str(root),
        "py_abi": py_abi,
        "platform": plat,
        "inventory_mode": "metadata_estimate",
        "integrity_verified": False,
        "integrity_verified_bytes": 0,
        "cached_bytes": cached_bytes,
        "estimated_cached_bytes": cached_bytes,
        "torch_cached_bytes": torch_cached_bytes,
        "estimated_torch_cached_bytes": torch_cached_bytes,
        "unverified_entries": unverified_entries,
        "invalid_metadata_entries": invalid_metadata_entries,
        "estimate_status": estimate_status,
        "buckets": buckets,
    }


def _write_audit_record(record: dict) -> None:
    """Opt-in provenance: one JSON line per helper invocation (never fatal)."""
    path = os.environ.get("STEMWERK_WHEELCACHE_AUDIT_LOG", "").strip()
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, sort_keys=True, default=str) + "\n")
    except OSError:
        pass


_POLICY_REFUSALS = (
    "wheelcache_unauthorized_origin",
    "wheelcache_incompatible_backend_wheel:",
    "wheelcache_lock_",
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="STEMwerk shared managed wheelcache")
    sub = parser.add_subparsers(dest="cmd", required=True)
    inst = sub.add_parser("pip-install")
    inst.add_argument("--python", required=True)
    inst.add_argument("--cache-dir", required=True, type=Path)
    inst.add_argument("--backend", default="")
    inst.add_argument("--offline", action="store_true")
    inst.add_argument("--prepare-only", action="store_true")
    inst.add_argument("--torch-bucket", default=None,
                      help="torch-profile bucket slug this operation selected; authorizes that sibling only")
    inst.add_argument("--constraints-sha256", default=None,
                      help="required SHA-256 of the constraints file bytes")
    inst.add_argument("--runtime-lock", default=None,
                      help="verified runtime lock (torch profile slug) that governs this operation")
    inst.add_argument("pip_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    if args.cmd == "pip-install":
        raw = list(args.pip_args)
        if raw and raw[0] == "--":
            raw = raw[1:]
        index_url = None
        find_links = []
        constraints = None
        no_deps = False
        upgrade = False
        force_reinstall = False
        specs = []
        binary_flags = []
        i = 0
        while i < len(raw):
            tok = raw[i]
            if tok == "--no-cache-dir":
                i += 1
            elif tok == "--no-deps":
                no_deps = True
                i += 1
            elif tok in {"-U", "--upgrade"}:
                upgrade = True
                i += 1
            elif tok == "--force-reinstall":
                force_reinstall = True
                i += 1
            elif tok in {"--index-url", "-i"} and i + 1 < len(raw) and not raw[i + 1].startswith("-"):
                index_url = raw[i + 1]
                i += 2
            elif tok.startswith("--index-url=") and tok.split("=", 1)[1]:
                index_url = tok.split("=", 1)[1]
                i += 1
            elif tok in {"--find-links", "-f"} and i + 1 < len(raw) and not raw[i + 1].startswith("-"):
                find_links.append(Path(raw[i + 1]))
                i += 2
            elif tok in {"-c", "--constraint"} and i + 1 < len(raw) and not raw[i + 1].startswith("-"):
                constraints = raw[i + 1]
                i += 2
            elif tok.startswith("--find-links=") and tok.split("=", 1)[1]:
                find_links.append(Path(tok.split("=", 1)[1]))
                i += 1
            elif tok.startswith("--constraint=") and tok.split("=", 1)[1]:
                constraints = tok.split("=", 1)[1]
                i += 1
            elif tok in {"--only-binary", "--no-binary"} and i + 1 < len(raw) and not raw[i + 1].startswith("-"):
                binary_flags.extend((tok, raw[i + 1]))
                i += 2
            elif tok.startswith(("--only-binary=", "--no-binary=")) and tok.split("=", 1)[1]:
                binary_flags.append(tok)
                i += 1
            elif tok == "--prefer-binary":
                binary_flags.append(tok)
                i += 1
            elif tok == "--no-index":
                args.offline = True
                i += 1
            elif tok.startswith("-"):
                parser.error(f"unsupported or incomplete pip option: {tok}")
            else:
                specs.append(tok)
                i += 1
        if not specs:
            parser.error("at least one package or local project is required")
        audit = {"argv": list(argv if argv is not None else sys.argv[1:]), "pid": os.getpid(),
                 "started": time.time()}
        try:
            outcome = cache_and_install(
                args.python,
                args.cache_dir,
                specs,
                index_url=index_url,
                find_links=find_links,
                constraints=constraints,
                no_deps=no_deps,
                upgrade=upgrade,
                force_reinstall=force_reinstall,
                offline=args.offline,
                backend=args.backend,
                prepare_only=args.prepare_only,
                binary_flags=binary_flags,
                torch_bucket=args.torch_bucket or None,
                constraints_sha256=args.constraints_sha256 or None,
                runtime_lock=args.runtime_lock or None,
            )
            if args.prepare_only:
                print(outcome["bucket"])
            _write_audit_record({**audit, "status": 0, "result": outcome})
            return 0
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            error = str(exc)
            status = 1
            if error.startswith("wheelcache_offline_miss:"):
                status = 2
            elif error.startswith(("wheelcache_bundle_integrity:", "wheelcache_bundle_identity_untrusted:",
                                   "wheelcache_artifact_conflict:")):
                status = 3
            elif error.startswith(_POLICY_REFUSALS):
                # A refused origin, a wrong backend artifact or a lock violation
                # is never retried another way: callers stop provisioning.
                status = 4
            _write_audit_record({**audit, "status": status, "error": str(exc)})
            return status
        except OSError as exc:
            print(f"wheelcache_io_error:{type(exc).__name__}", file=sys.stderr)
            _write_audit_record({**audit, "status": 1, "error": f"wheelcache_io_error:{type(exc).__name__}"})
            return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
