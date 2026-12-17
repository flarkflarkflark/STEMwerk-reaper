#!/usr/bin/env python3
"""Release gate for ReaPack/package completeness and runtime dependency safety."""
from __future__ import annotations

import argparse
import subprocess
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Iterable
from urllib.parse import urlparse

if __package__:
    from .version_contract import read_versions
else:
    from version_contract import read_versions

ROOT = Path(__file__).resolve().parents[1]
INDEX_XML = ROOT / "index.xml"
PRODUCTION_PAYLOAD_CONTRACT = ROOT / "tools" / "production_payload_contract.txt"
CONTRACT_PLATFORMS = ("common", "linux", "macos", "windows")
CONTRACT_REQUIREMENT_CLASSES = ("required", "optional")

REQUIRED_TOP_LEVEL_SCRIPTS = (
    "scripts/reaper/STEMwerk.lua",
    "scripts/reaper/STEMwerk-SETUP.lua",
    "scripts/reaper/STEMwerk_Save_Support_Bundle.lua",
)

RUNTIME_DEP_REGRESSION_TARGET = "scripts/reaper/_internal/STEMwerk_Timing.lua"
BOOTSTRAP_MACOS = "scripts/reaper/STEMwerk_Bootstrap_macOS.sh"
SAMPLERATE_GUARD_REL = "_internal/stemwerk_samplerate_guard.py"
SAMPLERATE_GUARD_PAYLOAD_PATH = f"scripts/reaper/{SAMPLERATE_GUARD_REL}"

# Edges reached only through a variable built from directory-resolution +
# a literal filename, then dofile(var)/pcall(dofile, var) -- e.g.
# `local x = someDir() .. "Target.lua"; pcall(dofile, x)`. The static scan
# above only extracts literals that appear directly inside the
# dofile/loadfile/pcall(dofile, ...) call parentheses, so it cannot see
# these. Verified by manual trace of every dynamic dofile/pcall(dofile, ...)
# call site in scripts/reaper as of 2.3.1.0 release prep.
#
# Each entry only fires when its source file exists AND its text contains
# the literal filename substring (the same evidence the static scan above
# requires, just indirected through a variable) -- so this stays inert
# against unrelated/synthetic trees instead of unconditionally demanding
# these targets everywhere. Add a new (source, literal, target) entry here
# whenever a new dynamic dispatch of this shape is introduced.
DYNAMIC_PRODUCTION_DEPENDENCIES = (
    ("scripts/reaper/_internal/STEMwerk_Setup_Internal.lua", "STEMwerk.lua", "scripts/reaper/STEMwerk.lua"),
    ("scripts/reaper/_internal/STEMwerk_Setup_Internal.lua", "STEMwerk_Save_Support_Bundle.lua", "scripts/reaper/STEMwerk_Save_Support_Bundle.lua"),
    ("scripts/reaper/_internal/STEMwerk_Setup_Internal.lua", "STEMwerk_Set_FFmpegPath.lua", "scripts/reaper/STEMwerk_Set_FFmpegPath.lua"),
    ("scripts/reaper/STEMwerk-SETUP.lua", "STEMwerk_Setup_Internal.lua", "scripts/reaper/_internal/STEMwerk_Setup_Internal.lua"),
    ("scripts/reaper/_internal/STEMwerk_I18N.lua", "stemwerk_language_wrapper.lua", "scripts/reaper/i18n/stemwerk_language_wrapper.lua"),
)


def collect_dynamic_production_dependencies(root: Path) -> set[str]:
    deps: set[str] = set()
    for source_rel, literal, target_rel in DYNAMIC_PRODUCTION_DEPENDENCIES:
        source_path = root / source_rel
        if not source_path.exists():
            continue
        if literal in read_text(source_path):
            deps.add(target_rel)
    return deps


@dataclass
class ProductionPayloadContract:
    required: dict[str, set[str]]
    optional: dict[str, set[str]]


_WINDOWS_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _validate_contract_path(rel_path: str, path: Path, lineno: int) -> None:
    """Validate a raw, unstripped path field. Rejects rather than
    normalizes: any whitespace character anywhere in the string (ASCII or
    Unicode -- space, tab, NBSP, and the Unicode line/paragraph separators
    U+2028/U+2029 alike, not just at the edges), any C0 control character
    or DEL anywhere in the string, and any Windows-drive-letter form (both
    'C:/...' and drive-relative 'C:...') are hard failures, not silently
    cleaned up. A real repo-relative path never legitimately contains
    whitespace or control characters at any position, so this is a single
    whole-string scan rather than an edges-only check. Canonical identity
    must be exact -- see the module-level contract file header for why.
    """
    if not rel_path:
        raise ValueError(f"{path}:{lineno}: empty path")
    for ch in rel_path:
        cp = ord(ch)
        if cp < 0x20 or cp == 0x7F:
            raise ValueError(
                f"{path}:{lineno}: control character U+{cp:04X} not allowed in path: {rel_path!r}"
            )
        if ch.isspace():
            raise ValueError(
                f"{path}:{lineno}: whitespace character U+{cp:04X} not allowed in path: {rel_path!r}"
            )
    if rel_path.startswith("/"):
        raise ValueError(f"{path}:{lineno}: absolute path not allowed: {rel_path!r}")
    if _WINDOWS_DRIVE_PREFIX_RE.match(rel_path):
        raise ValueError(f"{path}:{lineno}: Windows drive-letter path not allowed: {rel_path!r}")
    if "\\" in rel_path:
        raise ValueError(f"{path}:{lineno}: backslash not allowed, use forward slashes: {rel_path!r}")
    segments = rel_path.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        raise ValueError(f"{path}:{lineno}: empty segment or path traversal not allowed: {rel_path!r}")
    normalized = str(PurePosixPath(rel_path))
    if normalized != rel_path:
        raise ValueError(f"{path}:{lineno}: path is not normalized: {rel_path!r} (expected {normalized!r})")


def parse_production_payload_contract(path: Path) -> ProductionPayloadContract:
    """Parse tools/production_payload_contract.txt into required/optional
    {platform: {paths}} maps.

    This is the normative production payload definition for 2.3.1.0 --
    independent of, and not derived from, any single distribution route.
    Source-code reachability scanning (extract_internal_deps,
    collect_dynamic_production_dependencies) stays supplemental
    defense-in-depth; it does not define this contract.

    Fails closed on malformed/ambiguous input: unknown requirement class or
    platform, empty/absolute/backslashed/non-normalized/traversal paths,
    exact duplicate entries, the same path declared with two different
    requirement classes, and the same path declared both 'common' and any
    specific platform (redundant/contradictory, since 'common' already
    covers every platform). The same path declared under two *different*
    non-common platforms (e.g. both 'macos' and 'linux') is legitimate and
    allowed -- that is how a shared-but-not-universal requirement is
    expressed.

    Fields are validated on their raw, unstripped text -- not sanitized
    then validated. Leading/trailing whitespace (ASCII or Unicode, e.g.
    NBSP) around the requirement/platform/path fields is a hard failure,
    not silently trimmed: a requirement/platform value with stray
    whitespace simply fails exact match against the known set (raising
    "unknown ..."), and the path field is checked explicitly (see
    _validate_contract_path). Blank-line and '#'-comment-line detection
    intentionally keeps the old permissive/trimmed check, since those
    lines carry no semantic identity to corrupt.

    Lines are split on '\\n' only (with a trailing '\\r' stripped per line
    for CRLF support) -- not via str.splitlines(), whose broader Unicode
    line-boundary definition (e.g. U+000B, U+000C, U+2028, U+2029) would
    otherwise silently fragment a path containing one of those characters
    into a bogus extra "line" instead of surfacing it as the invalid
    control/separator character it is.
    """
    required: dict[str, set[str]] = {p: set() for p in CONTRACT_PLATFORMS}
    optional: dict[str, set[str]] = {p: set() for p in CONTRACT_PLATFORMS}
    seen: dict[str, list[tuple[str, str]]] = {}

    text = read_text(path)
    for lineno, raw_line in enumerate(text.split("\n"), start=1):
        raw = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        if raw.strip() == "" or raw.strip().startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) != 3:
            raise ValueError(
                f"{path}:{lineno}: expected '<required|optional>\\t<platform>\\t<path>', got: {raw!r}"
            )
        requirement, platform, rel_path = parts
        if requirement not in CONTRACT_REQUIREMENT_CLASSES:
            raise ValueError(f"{path}:{lineno}: unknown requirement class {requirement!r}")
        if platform not in CONTRACT_PLATFORMS:
            raise ValueError(f"{path}:{lineno}: unknown platform {platform!r}")
        _validate_contract_path(rel_path, path, lineno)

        prior_entries = seen.setdefault(rel_path, [])
        for prior_requirement, prior_platform in prior_entries:
            if prior_requirement != requirement:
                raise ValueError(
                    f"{path}:{lineno}: {rel_path!r} already declared {prior_requirement!r}, "
                    f"cannot also declare {requirement!r} for the same path"
                )
            if platform == prior_platform:
                raise ValueError(f"{path}:{lineno}: exact duplicate entry for {rel_path!r} ({platform!r})")
            if "common" in (platform, prior_platform):
                raise ValueError(
                    f"{path}:{lineno}: {rel_path!r} declared both platform {prior_platform!r} and "
                    f"{platform!r} -- 'common' already covers every platform, remove the "
                    "redundant/conflicting entry"
                )
        prior_entries.append((requirement, platform))

        target = required if requirement == "required" else optional
        target[platform].add(rel_path)

    return ProductionPayloadContract(required=required, optional=optional)


def required_files_for_platform(contract: ProductionPayloadContract, platform: str) -> set[str]:
    if platform == "reapack":
        # ReaPack serves every platform from one shared catalog: it needs
        # the union of common plus every platform-specific entry.
        result: set[str] = set()
        for plat in CONTRACT_PLATFORMS:
            result.update(contract.required[plat])
        return result
    return contract.required["common"] | contract.required.get(platform, set())


def optional_files_for_platform(contract: ProductionPayloadContract, platform: str) -> set[str]:
    if platform == "reapack":
        result: set[str] = set()
        for plat in CONTRACT_PLATFORMS:
            result.update(contract.optional[plat])
        return result
    return contract.optional["common"] | contract.optional.get(platform, set())


@dataclass
class Section:
    name: str
    status: str = "PASS"  # PASS | WARN | FAIL
    messages: list[str] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.status = "FAIL"
        self.messages.append(msg)

    def warn(self, msg: str) -> None:
        if self.status != "FAIL":
            self.status = "WARN"
        self.messages.append(msg)

    def note(self, msg: str) -> None:
        self.messages.append(msg)


@dataclass
class SourceEntry:
    file_attr: str
    url: str
    repo_path: str | None


def posix_path(path: Path) -> str:
    return path.as_posix().lstrip("./")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_index(index_path: Path) -> tuple[ET.ElementTree | None, str, list[str]]:
    warnings: list[str] = []
    raw = ""
    try:
        raw = read_text(index_path)
    except FileNotFoundError:
        return None, raw, [f"index.xml not found at {index_path}"]
    except OSError as exc:
        return None, raw, [f"failed reading index.xml: {exc}"]

    try:
        tree = ET.parse(index_path)
    except ET.ParseError as exc:
        return None, raw, [f"index.xml XML parse error: {exc}"]

    return tree, raw, warnings


def infer_repo_path(file_attr: str, url: str) -> str | None:
    file_attr = (file_attr or "").strip()
    url = (url or "").strip()

    if url:
        parsed = urlparse(url)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 5 and parts[0] and parts[1]:
            # raw.githubusercontent.com/<owner>/<repo>/<ref>/<path...>
            if "raw.githubusercontent.com" in (parsed.netloc or ""):
                suffix = parts[3:]
                if suffix:
                    return str(PurePosixPath(*suffix))

    if file_attr:
        rel = file_attr
        while rel.startswith("../"):
            rel = rel[3:]
        rel = rel.lstrip("./")
        if not rel:
            return None
        if rel.startswith("_internal/") or rel.startswith("constraints/") or rel.startswith("vendor/") or rel.startswith("assets/"):
            return str(PurePosixPath("scripts/reaper") / rel)
        if rel.startswith("i18n/"):
            return str(PurePosixPath(rel))
        if "/" not in rel:
            return str(PurePosixPath("scripts/reaper") / rel)
        return str(PurePosixPath(rel))

    return None


def collect_sources(tree: ET.ElementTree) -> tuple[list[SourceEntry], list[str]]:
    warnings: list[str] = []
    entries: list[SourceEntry] = []
    for src in tree.findall(".//source"):
        file_attr = src.get("file", "")
        url = (src.text or "").strip()
        repo_path = infer_repo_path(file_attr, url)
        if repo_path is None:
            warnings.append(f"could not infer repo path for source file='{file_attr}' url='{url}'")
        entries.append(SourceEntry(file_attr=file_attr, url=url, repo_path=repo_path))
    return entries, warnings


def iter_lua_files(root: Path) -> Iterable[Path]:
    yield from sorted((root / "scripts/reaper").glob("*.lua"))
    yield from sorted((root / "scripts/reaper/_internal").glob("*.lua"))


def extract_internal_deps(root: Path, lua_path: Path, text: str) -> tuple[set[str], list[str]]:
    deps: set[str] = set()
    warnings: list[str] = []
    rel = posix_path(lua_path.relative_to(root))

    patterns = {
        "dofile_or_loadfile": re.compile(r"\b(?:dofile|loadfile)\s*\(([^)]*)\)"),
        "pcall_dofile": re.compile(r"\bpcall\s*\(\s*dofile\s*,\s*([^)]+)\)"),
        "loadModule": re.compile(r"\bloadModule\s*\(\s*([^,\n]+)"),
    }

    def add_from_expr(expr: str) -> bool:
        found = False
        literals = re.findall(r"['\"]([^'\"]+)['\"]", expr)
        for lit in literals:
            lit = lit.replace("\\", "/")
            if "_internal/" in lit and lit.endswith(".lua"):
                sub = lit[lit.find("_internal/") :]
                deps.add(str(PurePosixPath("scripts/reaper") / sub))
                found = True
            elif lit.endswith(".lua") and rel.startswith("scripts/reaper/_internal/") and "/" not in lit:
                deps.add(str(PurePosixPath("scripts/reaper/_internal") / lit))
                found = True
        return found

    for tag, rx in patterns.items():
        for m in rx.finditer(text):
            expr = m.group(1).strip()
            if not add_from_expr(expr):
                if "_internal" in expr:
                    warnings.append(f"{rel}: dynamic {tag} expression not statically resolved: {expr}")

    return deps, warnings


def check_xml_and_version(
    root: Path, tree: ET.ElementTree | None, version: str | None, *, is_custom_index: bool
) -> Section:
    section = Section("A. XML/index sanity")
    if tree is None:
        section.fail("index.xml missing or invalid XML")
        return section

    versions = [entry.get("name") for entry in tree.findall("./category/reapack/version")]
    if not versions or any(not name for name in versions):
        section.fail("index.xml has no named ReaPack version")
    elif version is not None and not is_custom_index:
        if set(versions) != {version}:
            section.fail(f"index.xml declares {versions!r}, expected release version {version}")
        else:
            section.note(f"index.xml declares release version {version}")
    elif version is not None and version not in versions:
        section.warn(f"alternate index declares {versions!r}, not runtime version {version}")

    main_lua = root / "scripts/reaper/STEMwerk.lua"
    if not main_lua.exists():
        section.fail("scripts/reaper/STEMwerk.lua missing")
    elif version is not None and not is_custom_index:
        headers = re.findall(r"^--\s*@version\s+(\S+)", read_text(main_lua), re.M)
        if headers != [version]:
            section.fail(f"scripts/reaper/STEMwerk.lua @version is {headers!r}, expected {version}")

    return section


def check_payload_completeness(root: Path, sources: list[SourceEntry], source_warnings: list[str]) -> tuple[Section, set[str]]:
    section = Section("B. ReaPack payload completeness")
    for w in source_warnings:
        section.warn(w)

    if not sources:
        section.fail("index.xml has no <source> entries")
        return section, set()

    payload_paths: set[str] = set()
    scripts_reaper_sources = 0
    missing: list[str] = []

    for s in sources:
        if not s.repo_path:
            continue
        payload_paths.add(s.repo_path)
        if s.repo_path.startswith("scripts/reaper/"):
            scripts_reaper_sources += 1
        if not (root / s.repo_path).exists():
            missing.append(s.repo_path)

    if scripts_reaper_sources == 0:
        section.fail("no scripts/reaper sources found in index.xml payload")

    if missing:
        section.fail("index.xml references missing local files:")
        for path in sorted(missing):
            section.note(f" - {path}")

    for rel in REQUIRED_TOP_LEVEL_SCRIPTS:
        if not (root / rel).exists():
            section.fail(f"required top-level script missing: {rel}")

    if not missing and scripts_reaper_sources > 0:
        section.note(f"validated {len(payload_paths)} payload paths ({scripts_reaper_sources} under scripts/reaper)")

    return section, payload_paths


def load_deferred_development_payload(
    root: Path, tree: ET.ElementTree | None, version: str | None, is_custom_index: bool = False
) -> set[str]:
    """Defer unreleased 2.3.2 development modules only while checked-in index.xml
    is still audited as the 2.3.1.3 publication. Custom --index
    snapshots and any post-2.3.1.3 release bump enforce strict parity with zero exemptions.
    """
    if is_custom_index or tree is None or version != "2.3.1.3":
        return set()
    ver_el = tree.find("./category/reapack/version")
    if ver_el is None or (ver_el.get("name") or "").strip() != "2.3.1.3":
        return set()
    builder_path = root / "tools" / "build_modular_setup_resources.py"
    if not builder_path.exists():
        return set()
    import importlib.util

    spec = importlib.util.spec_from_file_location("_sw_mod_builder", builder_path)
    if spec is None or spec.loader is None:
        return set()
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    dev_names = getattr(mod, "DEVELOPMENT_PAYLOAD", ())
    return {f"scripts/reaper/_internal/{name}" for name in dev_names}


def check_runtime_dependencies(
    root: Path, payload_paths: set[str], deferred: set[str] | None = None
) -> Section:
    section = Section("C. Runtime dependency completeness")
    deps: set[str] = set()
    dynamic_warnings: list[str] = []
    deferred_set = deferred or set()

    for lua_file in iter_lua_files(root):
        text = read_text(lua_file)
        found, warns = extract_internal_deps(root, lua_file, text)
        deps.update(found)
        dynamic_warnings.extend(warns)

    static_dep_count = len(deps)
    dynamic_deps = collect_dynamic_production_dependencies(root)
    deps.update(dynamic_deps)

    missing_local = sorted([d for d in deps if not (root / d).exists()])
    if missing_local:
        section.fail("runtime dependencies missing locally:")
        for d in missing_local:
            section.note(f" - {d}")

    missing_in_payload = sorted(
        [d for d in deps if d not in payload_paths and d not in deferred_set]
    )
    if missing_in_payload:
        section.fail("runtime dependencies missing from index.xml payload:")
        for d in missing_in_payload:
            section.note(f" - {d}")

    deferred_in_payload = sorted(
        [d for d in deps if d in deferred_set and d not in payload_paths]
    )
    if deferred_in_payload:
        section.note(
            "deferred to next release index (DEVELOPMENT_PAYLOAD): "
            + ", ".join(deferred_in_payload)
        )

    if dynamic_warnings:
        for w in dynamic_warnings:
            section.warn(w)

    timing_path = RUNTIME_DEP_REGRESSION_TARGET
    if not (root / timing_path).exists():
        section.fail(f"regression guard: missing local dependency {timing_path}")
    if timing_path not in payload_paths:
        section.fail(f"regression guard: missing index.xml payload entry for {timing_path}")

    section.note(
        f"runtime deps checked: {len(deps)} "
        f"({static_dep_count} statically detected, "
        f"{len(dynamic_deps)} dynamic-dispatch)"
    )
    return section


def check_bootstrap_guard_payload(root: Path, payload_paths: set[str]) -> Section:
    section = Section("D. Bootstrap helper payload linkage")
    bootstrap_path = root / BOOTSTRAP_MACOS
    if not bootstrap_path.exists():
        section.fail(f"missing bootstrap script: {BOOTSTRAP_MACOS}")
        return section

    bootstrap_text = read_text(bootstrap_path)
    if SAMPLERATE_GUARD_REL not in bootstrap_text:
        section.note(
            f"{BOOTSTRAP_MACOS} does not reference {SAMPLERATE_GUARD_REL}; guard linkage check not required"
        )
        return section

    if not (root / SAMPLERATE_GUARD_PAYLOAD_PATH).exists():
        section.fail(f"bootstrap references missing local helper: {SAMPLERATE_GUARD_PAYLOAD_PATH}")
    if SAMPLERATE_GUARD_PAYLOAD_PATH not in payload_paths:
        section.fail(
            "bootstrap references helper missing from index.xml payload: "
            f"{SAMPLERATE_GUARD_PAYLOAD_PATH}"
        )
    else:
        section.note(f"payload includes bootstrap helper: {SAMPLERATE_GUARD_PAYLOAD_PATH}")

    return section


VENDOR_WHEELS_ROOT = "scripts/reaper/vendor/wheels"


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_vendor_wheel_index_parity(root: Path, sources: list[SourceEntry], network: bool = False) -> Section:
    """Every vendor wheel has exactly one <source> in index.xml and vice versa.

    diffq lesson (2.3.0.7): a wheel without a <source> line is not distributed by ReaPack.
    With --network each wheel-source URL is fetched and its bytes must hash-match the repo file.
    """
    section = Section("E. Vendor wheel ↔ index parity")
    wheels_root = root / VENDOR_WHEELS_ROOT
    disk_wheels = {
        posix_path(p.relative_to(root))
        for p in sorted(wheels_root.rglob("*.whl"))
    } if wheels_root.exists() else set()

    wheel_sources: dict[str, list[SourceEntry]] = {}
    for s in sources:
        if s.repo_path and s.repo_path.startswith(f"{VENDOR_WHEELS_ROOT}/") and s.repo_path.endswith(".whl"):
            wheel_sources.setdefault(s.repo_path, []).append(s)

    for wheel in sorted(disk_wheels):
        count = len(wheel_sources.get(wheel, []))
        if count == 0:
            section.fail(f"vendor wheel without index.xml <source>: {wheel}")
        elif count > 1:
            section.fail(f"vendor wheel with {count} index.xml <source> entries (expected 1): {wheel}")
    for repo_path in sorted(wheel_sources):
        if repo_path not in disk_wheels:
            section.fail(f"index.xml wheel <source> without repo file: {repo_path}")

    if not disk_wheels and not wheel_sources:
        section.note("no vendor wheels present")
    elif section.status != "FAIL":
        section.note(f"{len(disk_wheels)} vendor wheels, each with exactly one index.xml <source>")

    if network and wheel_sources:
        import urllib.request

        for repo_path in sorted(wheel_sources):
            for s in wheel_sources[repo_path]:
                if not s.url:
                    section.warn(f"no URL for wheel source: {repo_path}")
                    continue
                try:
                    with urllib.request.urlopen(s.url, timeout=60) as resp:
                        import hashlib

                        remote_sha = hashlib.sha256(resp.read()).hexdigest()
                except Exception as exc:  # noqa: BLE001 - release gate reports, never raises
                    section.fail(f"could not fetch wheel URL {s.url}: {exc}")
                    continue
                local_sha = sha256_file(root / repo_path)
                if remote_sha != local_sha:
                    section.fail(
                        f"wheel URL hash mismatch for {repo_path}: remote {remote_sha} != local {local_sha}"
                    )
                else:
                    section.note(f"hash-match remote ↔ repo: {repo_path}")

    return section


FULL_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
FLOATING_REF_NAMES = {"main", "master", "head", "latest"}
FLOATING_URL_MARKERS = ("/refs/heads/", "/latest/")


def extract_source_ref(url: str) -> str | None:
    parsed = urlparse(url)
    if "raw.githubusercontent.com" not in (parsed.netloc or ""):
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 3:
        # raw.githubusercontent.com/<owner>/<repo>/<ref>/<path...>
        return parts[2]
    return None


def check_immutable_payload_refs(
    sources: list[SourceEntry], version: str | None, network: bool = False
) -> Section:
    """Fail-closed gate: every ReaPack <source> payload URL must resolve its
    bytes from an immutable git ref (the exact release tag or a full commit
    SHA), never a moving branch/alias -- a floating ref means the bytes a
    user downloads can change silently after the release ships.

    This only inspects <source> payload URLs inside index.xml. The ReaPack
    subscription/discovery URL that points users at index.xml itself
    (published in README.md, not a <source> entry) is intentionally exempt:
    it is expected to keep tracking the default branch so existing
    subscribers see new releases appear. Historical release notes/links
    and post-release recovery/"latest" download links live outside
    index.xml entirely and are likewise untouched by this gate.

    With network=True, each payload URL is also HEAD-requested to confirm
    the pinned ref actually resolves. This is reported as a warning, not a
    failure: before the release is tagged and pushed, the pinned tag
    legitimately does not exist on the remote yet, so this mode is meant
    for post-tag verification, not the ordinary offline release gate.
    """
    section = Section("G. Immutable payload ref gate")
    expected_tag = f"v{version}" if version else None

    checked = 0
    floating: set[str] = set()
    non_immutable: set[str] = set()

    for s in sources:
        if not s.url:
            continue
        label = s.repo_path or s.file_attr or s.url

        for marker in FLOATING_URL_MARKERS:
            if marker in s.url:
                floating.add(f"{label}: floating marker {marker!r} in URL ({s.url})")

        ref = extract_source_ref(s.url)
        if ref is None:
            continue
        checked += 1
        if ref.lower() in FLOATING_REF_NAMES:
            floating.add(f"{label}: floating ref {ref!r} ({s.url})")
            continue
        if FULL_COMMIT_SHA_RE.match(ref.lower()):
            continue
        if expected_tag is not None and ref == expected_tag:
            continue
        non_immutable.add(
            f"{label}: ref {ref!r} is neither the release tag {expected_tag!r} nor a full commit SHA ({s.url})"
        )

    if floating:
        section.fail("payload sources pinned to a floating/moving ref:")
        for m in sorted(floating):
            section.note(f" - {m}")
    if non_immutable:
        section.fail("payload sources not pinned to an immutable ref:")
        for m in sorted(non_immutable):
            section.note(f" - {m}")

    if not floating and not non_immutable:
        if checked:
            section.note(f"{checked} payload source ref(s) verified immutable (tag {expected_tag!r} or full commit SHA)")
        else:
            section.note("no raw.githubusercontent.com payload sources found to check")

    if network and checked and not floating and not non_immutable:
        import urllib.request

        for s in sources:
            if not s.url:
                continue
            try:
                req = urllib.request.Request(s.url, method="HEAD")
                with urllib.request.urlopen(req, timeout=30) as resp:
                    if resp.status >= 400:
                        section.warn(f"payload URL returned HTTP {resp.status}: {s.url}")
            except Exception as exc:  # noqa: BLE001 - network parity check reports, never raises
                section.warn(
                    f"could not verify payload URL reachability (expected before the release tag is pushed): "
                    f"{s.url}: {exc}"
                )

    return section


def check_production_payload_contract(
    root: Path, payload_paths: set[str], deferred: set[str] | None = None
) -> Section:
    """Validate index.xml against tools/production_payload_contract.txt --
    the normative production payload definition (see that file's header).
    This is the primary completeness authority for 2.3.1.0; the static
    scan in check_runtime_dependencies() is supplemental defense-in-depth
    and does not define this contract.
    """
    section = Section("F. Production payload contract completeness")
    contract_path = root / "tools" / "production_payload_contract.txt"
    if not contract_path.exists():
        section.fail(f"production payload contract not found: {contract_path}")
        return section

    try:
        contract = parse_production_payload_contract(contract_path)
    except ValueError as exc:
        section.fail(f"could not parse production payload contract: {exc}")
        return section

    deferred_set = deferred or set()
    required = required_files_for_platform(contract, "reapack")

    missing_local = sorted(r for r in required if not (root / r).exists())
    if missing_local:
        section.fail("contract-required files missing locally:")
        for r in missing_local:
            section.note(f" - {r}")

    missing_in_payload = sorted(
        r for r in required if r not in payload_paths and r not in deferred_set
    )
    if missing_in_payload:
        section.fail("contract-required files missing from index.xml payload:")
        for r in missing_in_payload:
            section.note(f" - {r}")

    deferred_in_payload = sorted(
        r for r in required if r in deferred_set and r not in payload_paths
    )
    if deferred_in_payload:
        section.note(
            "deferred to next release index (DEVELOPMENT_PAYLOAD): "
            + ", ".join(deferred_in_payload)
        )

    # Drift guard: anything the static/dynamic scan finds that the contract
    # doesn't cover (as required or optional) is a signal the contract needs
    # a review pass, not a release blocker on its own (the scan is
    # non-exhaustive by design).
    optional = optional_files_for_platform(contract, "reapack")
    scanned: set[str] = set()
    for lua_file in iter_lua_files(root):
        found, _ = extract_internal_deps(root, lua_file, read_text(lua_file))
        scanned.update(found)
    scanned.update(collect_dynamic_production_dependencies(root))
    uncontracted = sorted(s for s in scanned if s not in required and s not in optional)
    if uncontracted:
        section.warn("source-detected dependencies not present in the production payload contract (review the contract):")
        for u in uncontracted:
            section.note(f" - {u}")

    # Optional entries never fail completeness; report presence only.
    if optional:
        missing_optional = sorted(o for o in optional if o not in payload_paths)
        section.note(
            f"optional entries: {len(optional) - len(missing_optional)}/{len(optional)} present in payload"
            + (f"; not packaged: {missing_optional}" if missing_optional else "")
        )

    section.note(f"contract requires {len(required)} files for ReaPack (common + linux + macos + windows)")
    return section


def check_shell_payload(root: Path, payload_dir: Path | None = None) -> Section:
    """Check committed bytes and the actual shell scripts selected for packaging."""
    section = Section("H. REAPER shell payload bytes")
    scripts = root / "scripts/reaper"
    payload = scripts if payload_dir is None else payload_dir
    if not payload.is_dir():
        if payload_dir is not None:
            section.fail(f"missing shell payload directory: {payload}")
        return section

    for path in sorted(payload.glob("*.sh")):
        try:
            content = path.read_bytes()
            if b"\r\n" in content:
                section.fail(f"payload contains CRLF: {path.name}")
            if payload_dir is not None and content != (scripts / path.name).read_bytes():
                section.fail(f"packaged shell bytes differ from source: {path.name}")
        except OSError as exc:
            section.fail(f"could not read shell payload {path.name}: {exc}")

    if not (root / ".git").exists():
        return section
    try:
        paths = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", "-z", "HEAD", "--", "scripts/reaper"],
            cwd=root, stderr=subprocess.PIPE,
        )
        for name in paths.decode().split("\0"):
            path = PurePosixPath(name)
            if path.parent != PurePosixPath("scripts/reaper") or path.suffix != ".sh":
                continue
            content = subprocess.check_output(["git", "show", f"HEAD:{name}"], cwd=root, stderr=subprocess.PIPE)
            if b"\r\n" in content:
                section.fail(f"committed shell script contains CRLF: {name}")
    except (OSError, UnicodeError, subprocess.CalledProcessError) as exc:
        section.fail(f"could not read committed shell scripts: {exc}")
    return section


def run_check(
    root: Path, network: bool = False, index_path: Path | None = None, *, published: bool = False
) -> tuple[list[Section], int]:
    sections: list[Section] = []
    target_index = index_path if index_path is not None else (root / "index.xml")
    is_custom_index = index_path is not None and index_path.resolve() != (root / "index.xml").resolve()
    if published and index_path is not None:
        raise ValueError("the published audit uses the checked-in index.xml")
    tree, _, parse_errors = parse_index(target_index)
    version = None
    version_error = None
    try:
        runtime_version, published_version = read_versions(root)
        version = published_version if published else runtime_version
        if not (published or is_custom_index) and runtime_version != published_version:
            version_error = (
                f"Runtime VERSION {runtime_version} differs from PUBLISHED_VERSION {published_version}."
            )
    except (OSError, ValueError) as exc:
        version_error = str(exc)

    sanity = check_xml_and_version(root, tree, version, is_custom_index=is_custom_index)
    if version_error:
        sanity.fail(version_error)
    for err in parse_errors:
        sanity.fail(err)
    sections.append(sanity)

    sources: list[SourceEntry] = []
    payload_paths: set[str] = set()
    if tree is not None:
        sources, source_warnings = collect_sources(tree)
        payload_section, payload_paths = check_payload_completeness(root, sources, source_warnings)
    else:
        payload_section = Section("B. ReaPack payload completeness")
        payload_section.fail("skipped: index.xml could not be parsed")
    shell_payload = check_shell_payload(root)
    if shell_payload.status == "FAIL":
        for message in shell_payload.messages:
            payload_section.fail(message)
    sections.append(payload_section)

    # Only the CI audit of the checked-in publication may defer modules. Release checks never do.
    deferred = load_deferred_development_payload(root, tree, version, is_custom_index) if published else set()
    runtime_section = check_runtime_dependencies(root, payload_paths, deferred=deferred)
    sections.append(runtime_section)
    sections.append(check_bootstrap_guard_payload(root, payload_paths))
    sections.append(check_vendor_wheel_index_parity(root, sources, network=network))
    sections.append(check_immutable_payload_refs(sources, version, network=network))
    sections.append(check_production_payload_contract(root, payload_paths, deferred=deferred))

    fail_count = sum(1 for s in sections if s.status == "FAIL")
    return sections, fail_count


def print_report(sections: list[Section], fail_count: int) -> None:
    for sec in sections:
        print(f"[{sec.status}] {sec.name}")
        if sec.messages:
            for msg in sec.messages:
                print(f"  - {msg}")
        else:
            print("  - ok")
    warn_count = sum(1 for s in sections if s.status == "WARN")
    print()
    if fail_count:
        print(f"SUMMARY: FAIL ({fail_count} failing section(s), {warn_count} warning section(s))")
    else:
        print(f"SUMMARY: PASS ({warn_count} warning section(s))")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="STEMwerk release gate / ReaPack payload audit")
    parser.add_argument("--check", action="store_true", help="Run release gate checks")
    parser.add_argument("--network", action="store_true", help="Also verify wheel <source> URLs hash-match the repo files")
    index_mode = parser.add_mutually_exclusive_group()
    index_mode.add_argument("--index", type=Path, help="Audit an alternate ReaPack index (strict mode, no dev exemptions)")
    index_mode.add_argument("--published", action="store_true", help="Audit the checked-in publication using PUBLISHED_VERSION")
    parser.add_argument("--shell-payload-dir", type=Path, help="Check shell bytes in a staged package directory")
    args = parser.parse_args(argv)

    if args.shell_payload_dir is not None:
        section = check_shell_payload(ROOT, args.shell_payload_dir)
        fail_count = int(section.status == "FAIL")
        print_report([section], fail_count)
        return fail_count

    if not args.check:
        parser.error("use --check or --shell-payload-dir")

    sections, fail_count = run_check(ROOT, network=args.network, index_path=args.index, published=args.published)
    print_report(sections, fail_count)
    return 1 if fail_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
