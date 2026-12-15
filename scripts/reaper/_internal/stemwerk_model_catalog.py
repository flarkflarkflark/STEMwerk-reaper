"""STEMwerk 2.3.2.x additive model catalog (Slice 1).

Stdlib-only source of truth for the two new optional model identities added
in 2.3.2.x:

  * Vocals HQ  -- ``model_bs_roformer_ep_317_sdr_12.9755.ckpt`` (+ YAML)
  * De-Reverb  -- ``Reverb_HQ_By_FoxJoy.onnx``

Asset identities, hashes and sizes come from the verified STEMwerkPLUS
``catalog/model_contract.json``. The Vocals HQ YAML URL uses the upstream
commit verified in B-1b0. This module intentionally imports nothing beyond the standard
library so the bootstrap preflight and unit tests can load it in a clean
interpreter (no torch / audio_separator / yaml).

Pins are resolved through one merged composition: the registry source
(`stemwerk_core_models.json`) plus `MODEL_CATALOG`, the same composition
`stemwerk_component_setup.py` uses. Completeness and integrity verification are
therefore over every declared model, not this catalog alone, and a pin that
cannot be checked is never reported verified. Identity resolution stays
catalog-only.

Package data a route reads has no registry identity, so its only bound is the installed distribution's own
declaration (its RECORD) through ``manifest_row``: read on first use, read-only, fails closed, and no value
is invented or duplicated from it. A row is the distribution's self-declaration, not proof of an upstream
source, so it answers only when nothing owns the filename.

It is purely additive: it does not change how Demucs (``stemwerk_core.models``)
or DrumSep (``audio_separator_process.py`` DIRECT_DKS_* constants) resolve.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.metadata
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Dict, List, Mapping, Optional, Tuple

# ---------------------------------------------------------------------------
# Model descriptors (canonical metadata from STEMwerkPLUS model_contract.json)
# ---------------------------------------------------------------------------

_VIPERX_CHECKPOINT_URL = (
    "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/"
    "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
)
_VIPERX_YAML_URL = (
    "https://raw.githubusercontent.com/TRvlvr/application_data/"
    "22b79fc01ada8f3b9e3526ad0ed645af414a7cde/mdx_model_data/mdx_c_configs/"
    "model_bs_roformer_ep_317_sdr_12.9755.yaml"
)

VOCALS_HQ_MODEL = {
    "provisioning_source": "local",
    "logical_id": "vocals_hq",
    "display_name": "Vocals HQ (BS-Roformer-Viperx-1297)",
    "catalog_group": "MDXC",
    "catalog_entry_name": "Roformer Model: BS-Roformer-Viperx-1297",
    "model_family": "bs_roformer",
    "primary_asset": "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
    "optional": True,
    "default_selected": False,
    "verification": ["size", "sha256"],
    "credit": "ViperX (weights); Ultimate Vocal Remover project (hosting and configuration)",
    "assets": [
        {
            "file": "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
            "url": _VIPERX_CHECKPOINT_URL,
            "urls": [_VIPERX_CHECKPOINT_URL],
            "size": 639331213,
            "sha256": "5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa",
        },
        {
            "file": "model_bs_roformer_ep_317_sdr_12.9755.yaml",
            "url": _VIPERX_YAML_URL,
            "urls": [_VIPERX_YAML_URL],
            "size": 2273,
            "sha256": "2bfdd16c656bd9519aba757cc4f8834b7ede675eb1e00ec4772d74ae1c41af7f",
        },
    ],
}

DEREVERB_MODEL = {
    "provisioning_source": "local",
    "logical_id": "dereverb",
    "display_name": "De-Reverb (Reverb HQ By FoxJoy)",
    "catalog_group": "MDX",
    "catalog_entry_name": "MDX-Net Model: Reverb HQ By FoxJoy",
    "model_family": "mdx_net",
    "primary_asset": "Reverb_HQ_By_FoxJoy.onnx",
    # Provisioning metadata (P3a). Read only by the provisioning tool;
    # processing never looks at it. "optional" is what makes a model eligible
    # for the provisioner at all (a model without it cannot be installed by it).
    "optional": True,
    "default_selected": False,
    # Checks the provisioner applies in addition to the per-asset pins. "uvr_md5"
    # compares model_md5() of the primary asset with MDX_LOCAL_MODEL_SPECS.
    "verification": ["size", "sha256", "uvr_md5"],
    "credit": "Ultimate Vocal Remover project; FoxJoy",
    "assets": [
        {
            "file": "Reverb_HQ_By_FoxJoy.onnx",
            "url": "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/Reverb_HQ_By_FoxJoy.onnx",
            # Ordered download sources; "url" stays the primary (urls[0]). One
            # maintainer-pinned URL only; the list leaves room for a vetted mirror.
            "urls": [
                "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/Reverb_HQ_By_FoxJoy.onnx",
            ],
            "size": 66780123,
            "sha256": "233bb5c6aaa365e568659a0a81211746fa881f8f47f82d9e864fce1f7692db80",
        },
    ],
}

MODEL_CATALOG: Dict[str, Dict] = {
    "dereverb": DEREVERB_MODEL,
    "vocals_hq": VOCALS_HQ_MODEL,
}

# ---------------------------------------------------------------------------
# The model registry: one composition, one source
# ---------------------------------------------------------------------------
# Every consumer of pins must see the same registry. `stemwerk_component_setup.py` merges
# `stemwerk_core_models.json` with MODEL_CATALOG, and `stemwerk_drumsep_process.py` reads that same
# file, so this is the only composition and no pin is re-declared here. The source is read on first
# use, never at import (the bootstrap preflight loads this module in a clean interpreter), and only
# read: a source that cannot be read fails closed instead of answering `ok`.
REGISTRY_SOURCE_PATH = Path(__file__).with_name("stemwerk_core_models.json")

_CORE_MODELS: Optional[Dict[str, Dict]] = None

# The pin shape a check can actually be run against -- the same rule the provisioner applies in
# `catalog_problems()`, so completeness and verification agree on an uncheckable pin.
_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_B64_SHA256_RE = re.compile(r"\A[A-Za-z0-9_-]+={0,2}\Z")


REQUIRED_CORE_MODEL_IDS: Tuple[str, ...] = (
    "normal.fast",
    "normal.quality",
    "normal.sixstem",
    "drumsep",
)

# Authoritative required core model primary assets and complete read-set membership
# matching stemwerk_core_models.json. Enforced during core_models() loading so a
# partially populated, substituted, duplicate, or unpinned core registry fails closed
# rather than silently downgrading required assets to `unowned`.
REQUIRED_CORE_MODEL_CONTRACT: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "normal.fast": (
        "htdemucs.yaml",
        ("htdemucs.yaml", "955717e8-8726e21a.th"),
    ),
    "normal.quality": (
        "htdemucs_ft.yaml",
        (
            "htdemucs_ft.yaml",
            "f7e0c4bc-ba3fe64a.th",
            "d12395a8-e57c48e6.th",
            "92cfc3b6-ef3bcb9c.th",
            "04573f0d-f3cf25b2.th",
        ),
    ),
    "normal.sixstem": (
        "htdemucs_6s.yaml",
        ("htdemucs_6s.yaml", "5c90dfd2-34c22ccb.th"),
    ),
    "drumsep": (
        "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt",
        (
            "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt",
            "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml",
        ),
    ),
}


def _validate_core_models_structure(parsed: object) -> Dict[str, Dict]:
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("model_registry_source_unreadable")
    for required_id in REQUIRED_CORE_MODEL_IDS:
        if required_id not in parsed:
            raise ValueError("model_registry_source_unreadable")
    seen_files = set()
    for logical_id, entry in parsed.items():
        if not isinstance(logical_id, str) or not logical_id.strip():
            raise ValueError("model_registry_source_unreadable")
        if not isinstance(entry, dict):
            raise ValueError("model_registry_source_unreadable")
        declared_id = entry.get("logical_id")
        if declared_id is not None and declared_id != logical_id:
            raise ValueError("model_registry_source_unreadable")
        assets = entry.get("assets")
        if not isinstance(assets, list) or not assets:
            raise ValueError("model_registry_source_unreadable")
        model_files_seen = set()
        for asset in assets:
            if not isinstance(asset, dict):
                raise ValueError("model_registry_source_unreadable")
            file_name = asset.get("file")
            if not isinstance(file_name, str) or not file_name.strip() or file_name != file_name.strip():
                raise ValueError("model_registry_source_unreadable")
            if file_name in seen_files:
                raise ValueError("model_registry_source_unreadable")
            if not _pin_is_checkable(asset):
                raise ValueError("model_registry_source_unreadable")
            seen_files.add(file_name)
            model_files_seen.add(file_name)
        if logical_id in REQUIRED_CORE_MODEL_CONTRACT:
            expected_primary, expected_files = REQUIRED_CORE_MODEL_CONTRACT[logical_id]
            if entry.get("primary_asset") != expected_primary:
                raise ValueError("model_registry_source_unreadable")
            if len(assets) != len(expected_files) or model_files_seen != set(expected_files):
                raise ValueError("model_registry_source_unreadable")
    return parsed


def core_models() -> Dict[str, Dict]:
    """The registry source, parsed once and cached. Entries are the parsed descriptors themselves."""
    global _CORE_MODELS
    if _CORE_MODELS is None:
        try:
            parsed = json.loads(REGISTRY_SOURCE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("model_registry_source_unreadable") from exc
        _CORE_MODELS = _validate_core_models_structure(parsed)
    return _CORE_MODELS


def model_registry() -> Dict[str, Dict]:
    """The registry as the tooling assembles it: the source, then the additive catalog.

    Same sources and the same order as ``stemwerk_component_setup.MODELS``. The result references the
    live descriptors rather than copying them, so a pin change is seen by every consumer of this
    composition, and no identity or asset from the source is re-declared by the catalog.
    """
    return {**core_models(), **MODEL_CATALOG}


def validate_registry() -> Dict[str, Dict]:
    """Load and validate the authoritative core registry plus additive catalog, failing closed."""
    return model_registry()


def asset_pin_info(filename: str) -> Tuple[bool, Optional[str], bool]:
    """Return ``(owned, sha256, checkable)`` for ``filename`` against the validated merged registry."""
    validate_registry()
    asset = _asset_by_filename(str(filename))
    if asset is None:
        return False, None, False
    return True, asset.get("sha256"), _pin_is_checkable(asset)


def _pin_is_checkable(asset: Dict) -> bool:
    """Whether a declared pin can be verified: a positive integer size and a lowercase 64-hex SHA-256."""
    size = asset.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        return False
    return bool(_SHA256_RE.fullmatch(str(asset.get("sha256") or "")))


# Ordered list of the optional 2.3.2.x model identities this slice provisions.
REQUIRED_MODEL_IDS: Tuple[str, ...] = ("vocals_hq", "dereverb")


def required_model_ids() -> Tuple[str, ...]:
    """Logical ids this slice must be able to provision and verify."""
    return REQUIRED_MODEL_IDS


def get_model(logical_id: str) -> Optional[Dict]:
    """Return the descriptor for a logical id, or None if unknown."""
    return MODEL_CATALOG.get(str(logical_id or "").strip())


def resolve_model_identity(name: str) -> Dict:
    """Resolve a logical id or legacy asset filename to its descriptor.

    Accepts a logical id ("vocals_hq", "dereverb") or any asset filename
    (primary or companion). Returns a dict with ``logical_id``, ``primary_asset``,
    ``required_assets``, ``catalog_group``, ``catalog_entry_name`` and a
    ``resolved`` flag. Unknown names pass through unchanged with ``resolved=False``
    (mirrors ``stemwerk_core.models`` legacy passthrough behaviour).
    """
    requested = str(name or "").strip()
    entry = MODEL_CATALOG.get(requested)
    logical_id = requested
    if entry is None:
        for lid, model in MODEL_CATALOG.items():
            assets = [a.get("file") for a in model.get("assets", [])]
            if requested == model.get("primary_asset") or requested in assets:
                entry = model
                logical_id = lid
                break
    if entry is None:
        return {
            "logical_id": requested,
            "primary_asset": requested,
            "required_assets": [requested] if requested else [],
            "catalog_group": None,
            "catalog_entry_name": None,
            "resolved": False,
        }
    return {
        "logical_id": logical_id,
        "primary_asset": entry.get("primary_asset"),
        "required_assets": [a.get("file") for a in entry.get("assets", [])],
        "catalog_group": entry.get("catalog_group"),
        "catalog_entry_name": entry.get("catalog_entry_name"),
        "resolved": True,
    }


def model_files(logical_id: str) -> List[str]:
    """Asset filenames the merged registry declares for a logical id ([] when unknown)."""
    model = model_registry().get(str(logical_id or "").strip())
    if model is None:
        return []
    return [a.get("file") for a in model.get("assets", [])]


def _asset_by_filename(filename: str) -> Optional[Dict]:
    """The declared asset for a filename, resolved through the merged registry ([] when none owns it)."""
    for model in model_registry().values():
        for asset in model.get("assets", []):
            if asset.get("file") == filename:
                return asset
    return None


def expected_sha256(filename: str) -> Optional[str]:
    """Validated SHA-256 for an asset filename, or None if not in the catalog."""
    asset = _asset_by_filename(str(filename))
    return asset.get("sha256") if asset else None


def expected_size(filename: str) -> Optional[int]:
    """Expected byte size for an asset filename, or None if not in the catalog."""
    asset = _asset_by_filename(str(filename))
    return asset.get("size") if asset else None


# The installed distribution whose package data a route reads is the only thing that declares a package
# data file, so its RECORD is consulted only when no declared identity owns the filename -- the registry
# stays the authority. A row proves the installed tree matches what that distribution declared: its
# self-declaration, not an independent proof of an upstream source. Parsed on first use, never at import
# (the bootstrap preflight loads this module in a clean interpreter), read-only, and it fails closed -- an
# unreadable declaration answers nothing rather than answering verified. A digest row is urlsafe-base64, so
# it is decoded rather than compared as text.
MANIFEST_DISTRIBUTION = "audio-separator"

_MANIFEST_ROWS: Optional[Dict[str, Tuple[str, int, str]]] = None


def _record_digest(value: str) -> Optional[str]:
    """A declared SHA-256 digest as 64-char hex, decoded from urlsafe-base64 when not already hex."""
    text = str(value or "")
    if text.startswith("sha256="):
        text = text.split("=", 1)[1]
    elif "=" in text:
        return None
    if not text:
        return None
    if _SHA256_RE.fullmatch(text):
        return text
    if not _B64_SHA256_RE.fullmatch(text):
        return None
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError:
        return None
    if len(raw) != 32:
        return None
    return raw.hex()


def manifest_rows() -> Dict[str, Tuple[str, int, str]]:
    """The installed distribution's own declared rows (relative path, size, digest), parsed once and cached."""
    global _MANIFEST_ROWS
    if _MANIFEST_ROWS is None:
        rows: Dict[str, Tuple[str, int, str]] = {}
        try:
            dist = importlib.metadata.distribution(MANIFEST_DISTRIBUTION)
            record = next(f for f in dist.files if f.name == "RECORD")
            for line in record.read_text(encoding="utf-8").splitlines():
                parts = line.split(",")
                if len(parts) < 3:
                    continue
                digest = _record_digest(parts[1])
                if digest is None:
                    continue
                try:
                    size = int(parts[2])
                except ValueError:
                    continue
                rows[parts[0]] = (parts[0], size, digest)
        except (AttributeError, OSError, TypeError, ValueError, StopIteration,
                importlib.metadata.PackageNotFoundError):
            # Fails closed: an unreadable declaration is no answer at all, not a verified file.
            _MANIFEST_ROWS = {}
        else:
            _MANIFEST_ROWS = rows
    return _MANIFEST_ROWS


def manifest_row(filename: str) -> Optional[Tuple[str, int, str]]:
    """The declared row for a package file, or None when absent, subpath-mismatched, or ambiguous.

    Matched by the declared relative path, and by a bare filename only when no directory separator
    was specified and the distribution declares a unique row with that basename.
    """
    name = str(filename or "").strip()
    if not name:
        return None
    normalized = name.replace("\\", "/")
    rows = manifest_rows()
    if normalized in rows:
        return rows[normalized]
    if "/" in normalized:
        return None
    matches = [row for key, row in rows.items() if PurePosixPath(key.replace("\\", "/")).name == normalized]
    if len(matches) == 1:
        return matches[0]
    return None


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_model_asset(path: str, filename: str) -> str:
    """Offline integrity check for a single cached model asset.

    Returns one of ``ok`` / ``missing`` / ``invalid`` / ``unpinned`` / ``unowned``. ``ok`` is reserved
    for a member the merged registry declares and pins checkably and that matches its pin, so a file
    L3 cannot pin is never reported verified: ``unpinned`` is a declared asset whose pin cannot be
    checked, and ``unowned`` is a filename no declared identity owns and no distribution declares --
    an unrelated file that stays outside readiness and outside removal decisions. The two are different
    conditions: the first is a pin that must be repaired in the registry, the second is not a registry
    member at all.

    The order of checks is unchanged: presence, then the registry pin, then the installed distribution's
    own declaration, which answers only for a filename no declared identity owns -- so a declared pin wins
    over the declaration it disagrees with. Hashing is over the bytes as installed; a library source guard
    that hashes CRLF-normalised bytes is a different basis, and the two can diverge on a Windows checkout.
    Never performs any download; a missing or mismatched file is reported, never repaired.
    """
    if not os.path.exists(path):
        return "missing"
    asset = _asset_by_filename(str(filename))
    if asset is not None:
        if not _pin_is_checkable(asset):
            return "unpinned"
        if os.path.getsize(path) != asset["size"]:
            return "invalid"
        if _sha256_file(path) != asset["sha256"]:
            return "invalid"
        return "ok"
    row = manifest_row(str(filename))
    if row is None:
        return "unowned"
    if os.path.getsize(path) != row[1]:
        return "invalid"
    if _sha256_file(path) != row[2]:
        return "invalid"
    return "ok"


# ---------------------------------------------------------------------------
# Model cache directory (P3a)
# ---------------------------------------------------------------------------

def resolve_models_dir(
    env: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
    home: Optional[str] = None,
) -> str:
    """Models cache directory, resolved exactly as Python processing does.

    Mirrors ``audio_separator_process._default_model_cache_dir`` (and the
    vendored core's copy): ``AUDIO_SEPARATOR_MODEL_DIR`` when non-empty, else
    Windows ``%LOCALAPPDATA%\\STEMwerk\\models`` (fallback
    ``~/AppData/Local/...``), macOS ``~/Library/Application Support/STEMwerk/models``,
    otherwise ``$XDG_DATA_HOME/STEMwerk/models`` or ``~/.local/share/STEMwerk/models``.
    ``env`` defaults to ``os.environ``, ``platform`` to ``sys.platform`` and
    ``home`` to the current user's home. Pure: nothing is created or touched.
    """
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    is_windows = platform == "win32"
    pure = PureWindowsPath if is_windows else PurePosixPath

    override = env.get("AUDIO_SEPARATOR_MODEL_DIR")
    if override:
        # The worker returns Path(override).expanduser().
        if override.startswith("~"):
            if home is None:
                override = os.path.expanduser(override)
            elif override == "~" or override[1:2] in ("/", "\\"):
                override = str(home) + override[1:]
        return str(pure(override))

    home_path = pure(str(home)) if home is not None else pure(str(Path.home()))
    if is_windows:
        local_appdata = env.get("LOCALAPPDATA")
        if local_appdata:
            return str(pure(local_appdata) / "STEMwerk" / "models")
        return str(home_path / "AppData" / "Local" / "STEMwerk" / "models")
    if platform == "darwin":
        return str(home_path / "Library" / "Application Support" / "STEMwerk" / "models")
    xdg_data_home = env.get("XDG_DATA_HOME")
    if xdg_data_home:
        return str(pure(xdg_data_home) / "STEMwerk" / "models")
    return str(home_path / ".local" / "share" / "STEMwerk" / "models")


def model_urls(asset: Dict) -> List[str]:
    """Ordered download sources for an asset: ``urls`` if present, else ``[url]``."""
    urls = asset.get("urls")
    if isinstance(urls, (list, tuple)) and urls:
        return [str(u) for u in urls]
    url = asset.get("url")
    return [str(url)] if url else []


# model_disk_bytes() and optional_model_ids() are read-only helpers for UI callers
# (the Setup card and installer disk checks, P3b/P3c); the provisioner does not use them.
def model_disk_bytes(logical_id: str) -> int:
    """Total size of every asset of a model (0 when unknown)."""
    model = get_model(logical_id)
    if model is None:
        return 0
    return sum(int(a.get("size") or 0) for a in model.get("assets", []))


def optional_model_ids() -> Tuple[str, ...]:
    """Logical ids flagged ``optional`` (the only ones the provisioner may install)."""
    return tuple(lid for lid, model in MODEL_CATALOG.items() if model.get("optional") is True)


# ---------------------------------------------------------------------------
# Pinned MDX-Net runtime parameters (local-only loading)
# ---------------------------------------------------------------------------
# audio-separator normally resolves an MDX-Net model's runtime parameters by
# looking up the MD5 of the model file in UVR's model-data JSON, which it
# fetches from the network. STEMwerk processing must never do that, so the
# parameters of the one MDX-Net model STEMwerk ships are pinned here instead.
#
# Provenance (read from a git-tracked source, not recalled from memory):
#   Ultimate Vocal Remover GUI repository, commit 5517e0c,
#   models/MDX_Net_Models/model_data/model_data.json, key
#   "cd5b2989ad863f116c855db1dfe24e39".
#   It is the only MDX entry with primary_stem "Reverb". It was added in
#   upstream commit eb1ee99 (2023-09-25), the same commit that added the
#   name-mapper entry "Reverb_HQ_By_FoxJoy" -> "Reverb HQ". Values are copied
#   verbatim.
#
# The link between this MD5 and the actual model file is NOT assumed: it is
# re-checked against the file on every load (md5 of the last 10000 KiB, the
# same method in UVR and in audio-separator 0.23.0/0.24.4). A mismatch fails
# closed; nothing here is ever used for a file whose MD5 differs.
#
# engine_output records what the audio-separator MDX engine really produces
# (0.23.0 and 0.24.4 sources: audio is loaded at Separator.sample_rate, which
# is 44100 and not overridden by STEMwerk, and mono is converted to stereo).
# It does not preserve the source sample rate or channel count.
_MD5_TAIL_BYTES = 10000 * 1024

MDX_LOCAL_MODEL_SPECS = {
    "dereverb": {
        "md5": "cd5b2989ad863f116c855db1dfe24e39",
        "model_data": {
            "compensate": 1.035,
            "mdx_dim_f_set": 3072,
            "mdx_dim_t_set": 9,
            "mdx_n_fft_scale_set": 6144,
            "primary_stem": "Reverb",
        },
        # Exact output labels: primary stem "Reverb"; the secondary stem is
        # audio-separator's "No " + primary stem.
        "stem_identities": {"reverb": "reverb", "no reverb": "dry"},
        "engine_output": {"samplerate": 44100, "channels": 2},
    },
}


def local_mdx_spec(logical_id: str) -> Optional[Dict]:
    """Pinned local-only MDX loading spec for a logical id (copy), or None."""
    spec = MDX_LOCAL_MODEL_SPECS.get(str(logical_id))
    if spec is None:
        return None
    return {
        "md5": spec["md5"],
        "model_data": dict(spec["model_data"]),
        "stem_identities": dict(spec["stem_identities"]),
        "engine_output": dict(spec["engine_output"]),
    }


def model_md5(path: str) -> str:
    """MD5 of a model file exactly as UVR and audio-separator compute it.

    MD5 of the last 10000 KiB, or of the whole file when it is smaller.
    """
    try:
        digest = hashlib.md5(usedforsecurity=False)
    except TypeError:
        digest = hashlib.md5()
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size > _MD5_TAIL_BYTES:
            fh.seek(-_MD5_TAIL_BYTES, 2)
        digest.update(fh.read())
    return digest.hexdigest()


def verify_local_mdx_model(path: str, logical_id: str) -> str:
    """Offline check that a cached file is the model the pinned spec describes.

    Returns ``ok`` / ``missing`` / ``invalid`` (MD5 mismatch) / ``unsupported``
    (no pinned spec for this logical id). Never downloads anything.
    """
    spec = MDX_LOCAL_MODEL_SPECS.get(str(logical_id))
    if spec is None:
        return "unsupported"
    if not os.path.isfile(path):
        return "missing"
    return "ok" if model_md5(path) == spec["md5"] else "invalid"


def catalog_completeness() -> Dict[str, List[str]]:
    """Report missing metadata per logical id across the merged registry.

    Returns ``{logical_id: [missing_field, ...]}``; an empty list means the
    descriptor is complete. An empty dict result means the whole registry is
    complete. Missing fields are things like primary_asset, assets, sha256 or
    size entries that would make provisioning/integrity checks impossible. Every
    declared model is checked, not only the additive catalog: the registry source
    has pins, and a pin this module cannot check is a gap here for the same reason
    ``verify_model_asset`` reports it as ``unpinned``.
    """
    report: Dict[str, List[str]] = {}
    for logical_id, model in model_registry().items():
        missing: List[str] = []
        if not model.get("primary_asset"):
            missing.append("primary_asset")
        assets = model.get("assets") or []
        if not assets:
            missing.append("assets")
        for asset in assets:
            prefix = asset.get("file", "<unknown>")
            if not asset.get("file"):
                missing.append("asset.file")
            if not asset.get("url"):
                missing.append(f"{prefix}.url")
            if not isinstance(asset.get("size"), int) or asset.get("size", 0) <= 0:
                missing.append(f"{prefix}.size")
            if not _SHA256_RE.match(str(asset.get("sha256") or "")):
                missing.append(f"{prefix}.sha256")
            if "urls" in asset:
                urls = asset.get("urls")
                if not isinstance(urls, list) or not urls or not all(isinstance(u, str) and u for u in urls):
                    missing.append(f"{prefix}.urls")
                elif asset.get("url") and urls[0] != asset.get("url"):
                    missing.append(f"{prefix}.urls[0]")
        if model.get("optional") is True and logical_id in MODEL_CATALOG:
            # Everything the provisioner needs to install and verify the model. These obligations
            # belong to the additive catalog's own descriptors: the registry source carries no
            # provenance or UI default, so completeness must not report a gap it cannot expect those
            # descriptors to meet.
            verification = model.get("verification")
            if not isinstance(verification, list) or not verification:
                missing.append("verification")
            elif "uvr_md5" in verification:
                spec = MDX_LOCAL_MODEL_SPECS.get(logical_id)
                if not spec or not spec.get("md5"):
                    missing.append("uvr_md5")
            if not model.get("credit"):
                missing.append("credit")
            if "default_selected" not in model:
                missing.append("default_selected")
        report[logical_id] = missing
    return report
