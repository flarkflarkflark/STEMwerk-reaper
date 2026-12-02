"""Managed, ABI/platform/index-keyed shared wheel cache for STEMwerk environments."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit
import zipfile

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None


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


def _wheel_compatible_with_bucket(
    filename: str,
    expected_index_slug: str,
    *,
    expected_platform: str = "",
    wheel_metadata: dict | None = None,
) -> bool:
    """Reject backend-incompatible, untagged accelerator, and mismatched dependency wheels."""
    parsed = parse_wheel_filename(filename)
    if not parsed:
        return False
    pkg, ver, _, _, _ = parsed
    slug = (expected_index_slug or "pypi").strip().lower()
    plat = (expected_platform or "").strip().lower()
    is_darwin = plat.startswith("darwin_")
    local_tag = ver.split("+", 1)[1].strip().lower() if "+" in ver else ""

    if wheel_metadata is not None:
        meta_name = _canonicalize_name(wheel_metadata.get("name", ""))
        meta_ver = str(wheel_metadata.get("version", "")).strip()
        if meta_name and meta_name != pkg:
            return False
        if meta_ver and meta_ver != ver:
            return False
        if not _requires_dist_compatible(
            wheel_metadata.get("requires_dist", ()), slug, plat
        ):
            return False

    acc_kind = _is_accelerator_dependency(pkg)
    if acc_kind is not None:
        if slug in {"pypi", "cpu"}:
            return False
        if slug.startswith("cu"):
            if acc_kind != "cuda":
                return False
            if local_tag and local_tag != slug:
                return False
            slug_major = _cuda_slug_major(slug)
            pkg_cu = _CUDA_PKG_SUFFIX_RE.search(pkg)
            if slug_major and pkg_cu:
                cu_digits = pkg_cu.group(1)
                pkg_major = cu_digits[:2] if len(cu_digits) >= 2 else cu_digits
                if pkg_major != slug_major:
                    return False
            if slug_major and pkg == "cuda-toolkit":
                ver_major = re.match(r"^(\d+)", ver)
                if ver_major and ver_major.group(1) != slug_major:
                    return False
            return True
        if slug.startswith("rocm"):
            if acc_kind != "rocm":
                return False
            return (not local_tag) or (local_tag == slug)
        if slug == "directml":
            return acc_kind == "directml"
        if acc_kind in {"rocm", "directml"}:
            return False
        return (not local_tag) or (local_tag == slug)

    if pkg in _TORCH_CORE_PACKAGES:
        if slug == "pypi":
            return is_darwin and not local_tag
        if slug == "cpu":
            if is_darwin:
                return local_tag in {"", "cpu"}
            return local_tag == "cpu"
        if slug.startswith(("cu", "rocm")):
            return local_tag == slug
        if slug == "directml":
            return local_tag in {"", "cpu"}
        # Custom CUDA PyPI index slugs (e.g. pypi.org-<hash>) allow untagged CUDA torch
        if local_tag:
            return local_tag == slug
        return True

    if local_tag and slug == "pypi":
        return False
    if local_tag and (slug == "cpu" or slug.startswith(("cu", "rocm"))):
        return local_tag == slug
    return True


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
        "implementation_name": "cpython",
        "platform_python_implementation": "CPython",
        "extra": "",
    }


def _requires_dist_compatible(
    requires_dist: list[str] | tuple[str, ...],
    slug: str,
    plat: str,
    *,
    expected_abi: str = "cp312",
) -> bool:
    is_darwin = plat.startswith("darwin_")
    for raw in requires_dist:
        text = str(raw or "").strip()
        if not text:
            continue
        req_part, _, marker_part = text.partition(";")
        if marker_part:
            # Skip optional extras; only evaluate unconditional / runtime markers.
            if re.search(r"\bextra\s*==", marker_part):
                continue
            try:
                from packaging.markers import Marker
            except ImportError:
                try:
                    from pip._vendor.packaging.markers import Marker
                except ImportError:
                    Marker = None
            if Marker is not None:
                try:
                    if not Marker(marker_part.strip()).evaluate(_marker_environment_for(expected_abi, plat)):
                        continue
                except Exception:
                    pass
        dep_name = _canonicalize_name(re.split(r"[<>=!~;\s\[\]]+", req_part.strip(), maxsplit=1)[0])
        acc_kind = _is_accelerator_dependency(dep_name)
        if acc_kind is None:
            continue
        if slug in {"cpu", "pypi"} and not is_darwin:
            return False
        if slug.startswith("rocm") and acc_kind in {"cuda", "directml"}:
            return False
        if slug.startswith("cu") and acc_kind in {"rocm", "directml"}:
            return False
        if slug == "directml" and acc_kind in {"cuda", "rocm"}:
            return False
    return True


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


@contextlib.contextmanager
def bucket_lock(bucket: Path):
    bucket.mkdir(parents=True, exist_ok=True)
    lock_path = bucket / ".lock"
    if fcntl is not None:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    else:
        yield


def _clean_stale_temps(bucket: Path) -> None:
    if not bucket.is_dir():
        return
    for entry in bucket.iterdir():
        if entry.name.startswith(".tmp-"):
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                with contextlib.suppress(OSError):
                    entry.unlink()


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
    abi_ok = False
    if expected_abi in abi_tags:
        abi_ok = True
    elif "none" in abi_tags and any(t in {"py3", "py2.py3", expected_abi, "cp3"} for t in py_tags):
        abi_ok = True
    elif "abi3" in abi_tags and any(t.startswith(("cp3", "py3")) for t in py_tags):
        abi_ok = True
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


def _read_wheel_archive_metadata(path: Path) -> dict | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if zf.testzip() is not None:
                return None
            names = zf.namelist()
            wheel_file = next((name for name in names if name.endswith(".dist-info/WHEEL")), None)
            if not wheel_file:
                return None
            wheel_text = zf.read(wheel_file).decode("utf-8", errors="replace")
            wheel_tags = []
            for line in wheel_text.splitlines():
                if line.startswith("Tag:"):
                    tag_val = line.split(":", 1)[1].strip()
                    parts = tag_val.split("-")
                    if len(parts) == 3:
                        wheel_tags.append(tuple(parts))
            meta_file = next((name for name in names if name.endswith(".dist-info/METADATA")), None)
            name_val = ""
            ver_val = ""
            requires_dist = []
            if meta_file:
                meta_text = zf.read(meta_file).decode("utf-8", errors="replace")
                for line in meta_text.splitlines():
                    if not line.strip():
                        break
                    if line.startswith("Name:") and not name_val:
                        name_val = line.split(":", 1)[1].strip()
                    elif line.startswith("Version:") and not ver_val:
                        ver_val = line.split(":", 1)[1].strip()
                    elif line.startswith("Requires-Dist:"):
                        requires_dist.append(line.split(":", 1)[1].strip())
            return {
                "name": name_val,
                "version": ver_val,
                "requires_dist": requires_dist,
                "wheel_tags": wheel_tags,
            }
    except (zipfile.BadZipFile, OSError, ValueError):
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
    if expected_abi and expected_platform and info["wheel_tags"]:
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
            (sz for apkg, aver, sz in available if apkg == pkg and (ver is None or aver == ver)),
            None,
        )
        if hit is None:
            missing.append(spec)
        else:
            matched_bytes += hit
    return (len(missing) == 0), missing, matched_bytes


def promote_downloaded_wheels(
    stage_dir: Path,
    bucket: Path,
    py_abi: str,
    plat: str,
    index_slug: str,
    *,
    skip_names: set[str] | frozenset[str] | None = None,
    pinned_constraints: dict[str, str] | None = None,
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
    prepared = []
    verified_at = int(time.time())
    for whl in staged_entries:
        if whl.name in skip_set:
            # pip download copies --find-links wheels into --dest; do not duplicate
            # or retag wheels already verified in sibling buckets or this bucket.
            with contextlib.suppress(OSError):
                whl.unlink()
            continue
        if not wheel_matches_target(whl.name, py_abi, plat):
            raise ValueError(f"downloaded_wheel_corrupt:{whl.name}")
        wheel_info = _verify_zip_wheel(whl, expected_abi=py_abi, expected_platform=plat)
        if wheel_info is None:
            raise ValueError(f"downloaded_wheel_corrupt:{whl.name}")
        if not _wheel_compatible_with_bucket(
            whl.name, index_slug, expected_platform=plat, wheel_metadata=wheel_info
        ):
            raise ValueError(f"wheelcache_incompatible_backend_wheel:{whl.name}:{index_slug}")
        if pinned_constraints:
            parsed = parse_wheel_filename(whl.name)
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


_TRUSTED_VENDOR_WHEELS = {
    "diffq-0.2.4-cp312-cp312-linux_x86_64.whl": "b829202cba2df9883815f95323f1d40294d657dd9c7a7d1c9706b57932d0a203",
}


def _parse_exact_constraints(
    constraints_path: str | Path | None,
    expected_abi: str,
    expected_platform: str,
) -> dict[str, str]:
    pins: dict[str, str] = {}
    if not constraints_path:
        return pins
    path = Path(constraints_path)
    if not path.is_file():
        return pins
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return pins
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        req_part, _, marker_part = line.partition(";")
        if marker_part:
            try:
                from packaging.markers import Marker
            except ImportError:
                try:
                    from pip._vendor.packaging.markers import Marker
                except ImportError:
                    Marker = None
            if Marker is not None:
                try:
                    if not Marker(marker_part.strip()).evaluate(
                        _marker_environment_for(expected_abi, expected_platform)
                    ):
                        continue
                except Exception:
                    continue
        if "==" in req_part:
            name_part, ver_part = req_part.split("==", 1)
            name_clean = _canonicalize_name(re.sub(r"\[[^\]]*\]", "", name_part))
            ver_clean = ver_part.strip()
            if name_clean and ver_clean:
                pins[name_clean] = ver_clean
    return pins


def _load_external_manifest_digests(directory: Path) -> dict[str, tuple[str, int | None]]:
    """Load explicit SHA-256 digests for bundled/vendor find-links directories."""
    digests: dict[str, tuple[str, int | None]] = {}
    if not directory.is_dir() or directory.is_symlink():
        return digests

    # 1. Per-wheel .meta.json sidecars
    for whl in sorted(directory.glob("*.whl")):
        meta_path = meta_path_for(whl)
        if meta_path.is_file() and not meta_path.is_symlink():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                sha = meta.get("sha256")
                sz = meta.get("size")
                if (
                    isinstance(meta, dict)
                    and meta.get("filename") == whl.name
                    and isinstance(sha, str)
                    and _SHA256_RE.fullmatch(sha)
                ):
                    digests[whl.name] = (sha, sz if isinstance(sz, int) and not isinstance(sz, bool) else None)
            except (OSError, UnicodeError, json.JSONDecodeError):
                pass

    # 2. JSON manifest (wheel-manifest.json)
    json_manifest = directory / "wheel-manifest.json"
    if json_manifest.is_file() and not json_manifest.is_symlink():
        try:
            payload = json.loads(json_manifest.read_text(encoding="utf-8"))
            entries = payload.get("wheels", payload) if isinstance(payload, dict) else {}
            if isinstance(entries, dict):
                for fname, info in entries.items():
                    sha = info.get("sha256") if isinstance(info, dict) else info
                    sz = info.get("size") if isinstance(info, dict) else None
                    if isinstance(sha, str) and _SHA256_RE.fullmatch(sha):
                        digests.setdefault(Path(fname).name, (sha, sz if isinstance(sz, int) else None))
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass

    # 3. SHA256SUMS in directory
    sums = directory / "SHA256SUMS"
    if sums.is_file() and not sums.is_symlink():
        try:
            for raw in sums.read_text(encoding="utf-8").splitlines():
                parts = raw.strip().split()
                if len(parts) >= 2 and _SHA256_RE.fullmatch(parts[0]):
                    fname = Path(parts[-1].lstrip("*")).name
                    if fname.endswith(".whl"):
                        digests.setdefault(fname, (parts[0], None))
        except (OSError, UnicodeError):
            pass

    # 4. payload-manifest.txt in directory or parent payload root
    for candidate_root in (directory, directory.parent, directory.parent.parent):
        pm = candidate_root / "payload-manifest.txt"
        if pm.is_file() and not pm.is_symlink():
            try:
                rel_prefix = "" if candidate_root == directory else directory.relative_to(candidate_root).as_posix() + "/"
                for raw in pm.read_text(encoding="utf-8").splitlines():
                    if not raw or raw.startswith("#"):
                        continue
                    cols = raw.split("\t")
                    if len(cols) >= 3 and _SHA256_RE.fullmatch(cols[2]):
                        rel = cols[0].replace("\\", "/")
                        if rel.startswith(rel_prefix) and "/" not in rel[len(rel_prefix):]:
                            fname = rel[len(rel_prefix):]
                            if fname.endswith(".whl"):
                                sz = int(cols[1]) if cols[1].isdigit() else None
                                digests.setdefault(fname, (cols[2], sz))
            except (OSError, UnicodeError, ValueError):
                pass

    # 5. Built-in trust manifest for shipped vendor wheels
    if directory.name == "linux-x86_64-cp312" and directory.parent.name == "wheels":
        for fname, sha in _TRUSTED_VENDOR_WHEELS.items():
            digests.setdefault(fname, (sha, None))

    return digests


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
) -> tuple[bool, Path | None, str]:
    """Copy a candidate wheel into private staging and verify the copy itself."""
    if src_whl.is_symlink() or not src_whl.is_file():
        return False, None, "invalid_wheel_entry"
    parsed = parse_wheel_filename(src_whl.name)
    if not parsed:
        return False, None, "invalid_wheel_name"
    if not wheel_matches_target(src_whl.name, expected_abi, expected_platform):
        return False, None, "incompatible_target"
    if not _wheel_compatible_with_bucket(
        src_whl.name, expected_slug, expected_platform=expected_platform
    ):
        return False, None, "incompatible_backend"
    if pinned_constraints and parsed[0] in pinned_constraints and parsed[1] != pinned_constraints[parsed[0]]:
        return False, None, "constraint_mismatch"

    tmp_copy = stage_dir / f".copy-{src_whl.name}"
    final_copy = stage_dir / src_whl.name
    if final_copy.exists():
        return True, final_copy, "already_staged"
    try:
        with src_whl.open("rb") as reader, tmp_copy.open("wb") as writer:
            while chunk := reader.read(1024 * 1024):
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(tmp_copy, final_copy)
    except OSError:
        with contextlib.suppress(OSError):
            tmp_copy.unlink()
        return False, None, "copy_failed"

    try:
        st = final_copy.stat()
        if expected_size is not None and st.st_size != expected_size:
            final_copy.unlink(missing_ok=True)
            return False, None, "size_mismatch"
        wheel_info = _verify_zip_wheel(
            final_copy, expected_abi=expected_abi, expected_platform=expected_platform
        )
        if wheel_info is None:
            final_copy.unlink(missing_ok=True)
            return False, None, "corrupt_zip"
        if not _wheel_compatible_with_bucket(
            final_copy.name,
            expected_slug,
            expected_platform=expected_platform,
            wheel_metadata=wheel_info,
        ):
            final_copy.unlink(missing_ok=True)
            return False, None, "incompatible_metadata"
        if _sha256_file(final_copy) != expected_sha256:
            final_copy.unlink(missing_ok=True)
            return False, None, "sha256_mismatch"
        return True, final_copy, "ok"
    except OSError:
        with contextlib.suppress(OSError):
            final_copy.unlink()
        return False, None, "verify_failed"


def _stage_verified_sources(
    stage_dir: Path,
    bucket: Path,
    extra_links: list[Path],
    expected_abi: str,
    expected_platform: str,
    idx_slug: str,
    *,
    pinned_constraints: dict[str, str] | None = None,
    allowed_pkgs: set[str] | None = None,
    quarantine_primary: bool = True,
) -> dict:
    """Populate private staging wheelhouse strictly from verified artifacts."""
    staged_wheels: dict[str, dict] = {}
    corrupt_removed: list[str] = []
    cache_namespace = bucket.parent.resolve()

    def _process_managed_dir(src_dir: Path, src_slug: str, *, is_primary: bool) -> None:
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
            if not _wheel_compatible_with_bucket(
                whl.name, src_slug, expected_platform=expected_platform
            ):
                continue
            meta_path = meta_path_for(whl)
            if whl.is_symlink() or not whl.is_file() or meta_path.is_symlink() or not meta_path.is_file():
                if is_primary and quarantine_primary:
                    _quarantine_wheel(whl)
                    corrupt_removed.append(whl.name)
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
                    if is_primary and quarantine_primary and meta.get("index_slug") == src_slug:
                        _quarantine_wheel(whl)
                        corrupt_removed.append(whl.name)
                    continue
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                if is_primary and quarantine_primary:
                    _quarantine_wheel(whl)
                    corrupt_removed.append(whl.name)
                continue

            if whl.name in staged_wheels:
                continue
            ok, staged_path, reason = _copy_and_verify_wheel_into_stage(
                whl,
                stage_dir,
                expected_abi=expected_abi,
                expected_platform=expected_platform,
                expected_slug=src_slug,
                expected_sha256=sha_val,
                expected_size=size_val,
                pinned_constraints=pinned_constraints,
            )
            if ok and staged_path is not None:
                staged_wheels[whl.name] = {
                    "path": staged_path,
                    "source_path": whl.resolve(),
                    "pkg": parsed[0],
                    "version": parsed[1],
                    "size": staged_path.stat().st_size,
                    "sha256": sha_val,
                    "from_cache": True,
                }
            elif is_primary and quarantine_primary and reason in {"size_mismatch", "corrupt_zip", "sha256_mismatch"}:
                _quarantine_wheel(whl)
                corrupt_removed.append(whl.name)

    _process_managed_dir(bucket, idx_slug, is_primary=True)

    for link in extra_links:
        if not link or link.is_symlink() or not link.is_dir():
            continue
        resolved_link = link.resolve()
        if resolved_link == bucket.resolve():
            continue
        if link.parent.resolve() == cache_namespace:
            _process_managed_dir(link, link.name, is_primary=False)
            continue
        # External/bundled directory: require explicit digest manifest/sidecar; never mutate.
        manifest = _load_external_manifest_digests(link)
        if not manifest:
            continue
        for whl in sorted(link.glob("*.whl")):
            if whl.name in staged_wheels or whl.name not in manifest:
                continue
            parsed = parse_wheel_filename(whl.name)
            if not parsed:
                continue
            if allowed_pkgs is not None and parsed[0] not in allowed_pkgs:
                continue
            sha_val, size_val = manifest[whl.name]
            ok, staged_path, _ = _copy_and_verify_wheel_into_stage(
                whl,
                stage_dir,
                expected_abi=expected_abi,
                expected_platform=expected_platform,
                expected_slug=idx_slug,
                expected_sha256=sha_val,
                expected_size=size_val,
                pinned_constraints=pinned_constraints,
            )
            if ok and staged_path is not None:
                staged_wheels[whl.name] = {
                    "path": staged_path,
                    "source_path": whl.resolve(),
                    "pkg": parsed[0],
                    "version": parsed[1],
                    "size": staged_path.stat().st_size,
                    "sha256": sha_val,
                    "from_cache": False,
                }

    return {"wheels": staged_wheels, "corrupt_removed": corrupt_removed}


def _verify_staged_digests(staged_wheels: dict[str, dict]) -> bool:
    for info in staged_wheels.values():
        path = info["path"]
        if path.is_symlink() or not path.is_file():
            return False
        if _sha256_file(path) != info["sha256"]:
            return False
    return True


def _dry_run_offline_ok(
    python_exe: str,
    verified_stage: Path,
    find_links: list[Path],
    pip_flags: list[str],
    specs: list[str],
) -> bool:
    cmd = [python_exe, "-m", "pip", "install", "--dry-run", "--no-index", "--find-links", str(verified_stage)]
    for fl in find_links:
        if fl and Path(fl).is_dir():
            cmd.extend(("--find-links", str(fl)))
    cmd.extend(pip_flags)
    cmd.extend(specs)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode == 0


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
        result = subprocess.run([*command, "--report", str(report)], stdout=sys.stderr)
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
) -> dict:
    py_abi, sys_name, arch = python_abi_info(python_exe)
    plat = normalize_platform(sys_name, arch)
    idx_slug = normalize_index_slug(index_url, backend)
    bucket = bucket_dir(cache_base, py_abi, plat, idx_slug)
    pypi_bucket = bucket_dir(cache_base, py_abi, plat, "pypi")
    extra_links = [Path(p) for p in (find_links or []) if p]
    if idx_slug != "pypi" and pypi_bucket.is_dir():
        extra_links.append(pypi_bucket)

    pip_flags = list(binary_flags or [])
    if no_deps:
        pip_flags.append("--no-deps")
    if upgrade:
        pip_flags.append("--upgrade")
    if force_reinstall:
        pip_flags.append("--force-reinstall")
    if constraints:
        pip_flags.extend(("-c", str(constraints)))

    offline_active = offline or is_offline_env()
    pinned_constraints = _parse_exact_constraints(constraints, py_abi, plat)
    allowed_pkgs = None
    if no_deps and not any(_is_local_project_target(s) for s in specs):
        parsed_pkgs = {
            req[0] for s in specs if (req := parse_spec_requirement(s)) is not None
        }
        if parsed_pkgs:
            allowed_pkgs = parsed_pkgs

    if any(_is_local_project_target(s) for s in specs):
        if prepare_only:
            raise ValueError("wheelcache_prepare_local_project_unsupported")
        bucket.mkdir(parents=True, exist_ok=True)
        with bucket_lock(bucket):
            _clean_stale_temps(bucket)
            with tempfile.TemporaryDirectory(prefix=".tmp-verified-", dir=bucket) as vtmp:
                vstage = Path(vtmp)
                os.chmod(vstage, 0o700)
                _stage_verified_sources(
                    vstage,
                    bucket,
                    extra_links,
                    py_abi,
                    plat,
                    idx_slug,
                    pinned_constraints=pinned_constraints,
                    quarantine_primary=False,
                )
                cmd = [python_exe, "-m", "pip", "install", "--find-links", str(vstage)]
                if offline_active:
                    cmd.append("--no-index")
                cmd.extend(pip_flags)
                cmd.extend(specs)
                proc = subprocess.run(cmd, stdout=sys.stderr)
                if proc.returncode != 0:
                    raise ValueError(f"wheelcache_install_failed:{proc.returncode}")
        return {
            "bucket": str(bucket),
            "py_abi": py_abi,
            "platform": plat,
            "index_slug": idx_slug,
            "cache_hit": offline_active,
            "downloaded": [],
            "corrupt_removed": [],
        }
    with bucket_lock(bucket):
        _clean_stale_temps(bucket)
        with tempfile.TemporaryDirectory(prefix=".tmp-verified-", dir=bucket) as vtmp:
            vstage = Path(vtmp)
            os.chmod(vstage, 0o700)
            staged = _stage_verified_sources(
                vstage,
                bucket,
                extra_links,
                py_abi,
                plat,
                idx_slug,
                pinned_constraints=pinned_constraints,
                allowed_pkgs=allowed_pkgs,
                quarantine_primary=True,
            )
            staged_wheels = staged["wheels"]
            corrupt_removed = staged["corrupt_removed"]
            existing = {
                info["path"].resolve()
                for info in staged_wheels.values()
                if info.get("from_cache")
            }
            known_names = set(staged_wheels.keys())
            spec_ok, missing_specs, _ = specs_satisfied_by_wheels(specs, staged_wheels, None)
            cache_hit = spec_ok and _dry_run_offline_ok(python_exe, vstage, [], pip_flags, specs)
            downloaded = []
            if not cache_hit:
                if offline_active:
                    detail = ",".join(missing_specs) if missing_specs else ",".join(specs)
                    raise ValueError(f"wheelcache_offline_miss:{detail}")
                if no_deps:
                    download_specs = missing_specs
                else:
                    download_specs = [
                        s for s in specs
                        if not (
                            specs_satisfied_by_wheels([s], staged_wheels, None)[0]
                            and _dry_run_offline_ok(python_exe, vstage, [], pip_flags, [s])
                        )
                    ]
                if not download_specs:
                    download_specs = list(specs)
                with tempfile.TemporaryDirectory(prefix=".tmp-dl-", dir=bucket) as tmp:
                    tmp_path = Path(tmp)
                    dl_cmd = [
                        python_exe, "-m", "pip", "download", "--dest", str(tmp_path),
                        "--find-links", str(vstage),
                    ]
                    if index_url:
                        dl_cmd.extend(("--index-url", index_url))
                    if constraints:
                        dl_cmd.extend(("-c", str(constraints)))
                    if no_deps:
                        dl_cmd.append("--no-deps")
                    dl_cmd.extend(binary_flags or [])
                    dl_cmd.extend(download_specs)
                    proc = subprocess.run(dl_cmd, stdout=sys.stderr)
                    if proc.returncode != 0:
                        raise ValueError(f"wheelcache_download_failed:{proc.returncode}")
                    promoted = promote_downloaded_wheels(
                        tmp_path,
                        bucket,
                        py_abi,
                        plat,
                        idx_slug,
                        skip_names=known_names,
                        pinned_constraints=pinned_constraints,
                    )
                    downloaded = [p.name for p in promoted if p.name not in known_names]
                    print(f"wheelcache_downloaded_count={len(downloaded)}", file=sys.stderr)
                if not prepare_only and downloaded:
                    post_staged = _stage_verified_sources(
                        vstage,
                        bucket,
                        [],
                        py_abi,
                        plat,
                        idx_slug,
                        pinned_constraints=pinned_constraints,
                        allowed_pkgs=allowed_pkgs,
                        quarantine_primary=False,
                    )
                    staged_wheels.update(post_staged["wheels"])

            if prepare_only:
                return {
                    "bucket": str(bucket),
                    "py_abi": py_abi,
                    "platform": plat,
                    "index_slug": idx_slug,
                    "cache_hit": cache_hit,
                    "downloaded": downloaded,
                    "corrupt_removed": corrupt_removed,
                }
            if not _verify_staged_digests(staged_wheels):
                raise ValueError("wheelcache_staging_integrity_failed")
            install_cmd = [
                python_exe, "-m", "pip", "install",
                "--no-index", "--no-cache-dir", "--find-links", str(vstage),
            ]
            install_cmd.extend(pip_flags)
            install_cmd.extend(specs)
            install_status = install_with_usage_report(install_cmd, bucket, existing)
            if install_status != 0:
                raise ValueError(f"wheelcache_install_failed:{install_status}")
            return {
                "bucket": str(bucket),
                "py_abi": py_abi,
                "platform": plat,
                "index_slug": idx_slug,
                "cache_hit": cache_hit,
                "downloaded": downloaded,
                "corrupt_removed": corrupt_removed,
            }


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
    index_slugs = ["pypi", "rocm7.0"] if backend == "rocm" else (["pypi", "cu128", "cpu"] if backend == "cuda" else ["pypi", "cpu"])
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="STEMwerk shared managed wheelcache")
    sub = parser.add_subparsers(dest="cmd", required=True)
    inst = sub.add_parser("pip-install")
    inst.add_argument("--python", required=True)
    inst.add_argument("--cache-dir", required=True, type=Path)
    inst.add_argument("--backend", default="")
    inst.add_argument("--offline", action="store_true")
    inst.add_argument("--prepare-only", action="store_true")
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
            )
            if args.prepare_only:
                print(outcome["bucket"])
            return 0
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2 if str(exc).startswith("wheelcache_offline_miss:") else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
