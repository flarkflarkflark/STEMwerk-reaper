"""STEMwerk 2.3.2.x additive model catalog (Slice 1).

Stdlib-only source of truth for the two new optional model identities added
in 2.3.2.x:

  * Vocals HQ  -- ``model_bs_roformer_ep_317_sdr_12.9755.ckpt`` (+ YAML)
  * De-Reverb  -- ``Reverb_HQ_By_FoxJoy.onnx``

Metadata (URLs, SHA-256, expected sizes) is transcribed verbatim from the
verified STEMwerkPLUS ``catalog/model_contract.json`` (contract v2, snapshot
2026-07-21). This module intentionally imports nothing beyond the standard
library so the bootstrap preflight and unit tests can load it in a clean
interpreter (no torch / audio_separator / yaml).

It is purely additive: it does not change how Demucs (``stemwerk_core.models``)
or DrumSep (``audio_separator_process.py`` DIRECT_DKS_* constants) resolve.
"""

from __future__ import annotations

import hashlib
import os
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Model descriptors (canonical metadata from STEMwerkPLUS model_contract.json)
# ---------------------------------------------------------------------------

VOCALS_HQ_MODEL = {
    "logical_id": "vocals_hq",
    "display_name": "Vocals HQ (BS-Roformer-Viperx-1297)",
    "catalog_group": "MDXC",
    "catalog_entry_name": "Roformer Model: BS-Roformer-Viperx-1297",
    "model_family": "bs_roformer",
    "primary_asset": "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
    "assets": [
        {
            "file": "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
            "url": "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt",
            "size": 639331213,
            "sha256": "5b84f37e8d444c8cb30c79d77f613a41c05868ff9c9ac6c7049c00aefae115aa",
        },
        {
            "file": "model_bs_roformer_ep_317_sdr_12.9755.yaml",
            "url": "https://raw.githubusercontent.com/TRvlvr/application_data/main/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml",
            "size": 2273,
            "sha256": "2bfdd16c656bd9519aba757cc4f8834b7ede675eb1e00ec4772d74ae1c41af7f",
        },
    ],
}

DEREVERB_MODEL = {
    "logical_id": "dereverb",
    "display_name": "De-Reverb (Reverb HQ By FoxJoy)",
    "catalog_group": "MDX",
    "catalog_entry_name": "MDX-Net Model: Reverb HQ By FoxJoy",
    "model_family": "mdx_net",
    "primary_asset": "Reverb_HQ_By_FoxJoy.onnx",
    "assets": [
        {
            "file": "Reverb_HQ_By_FoxJoy.onnx",
            "url": "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/Reverb_HQ_By_FoxJoy.onnx",
            "size": 66780123,
            "sha256": "233bb5c6aaa365e568659a0a81211746fa881f8f47f82d9e864fce1f7692db80",
        },
    ],
}

MODEL_CATALOG: Dict[str, Dict] = {
    "vocals_hq": VOCALS_HQ_MODEL,
    "dereverb": DEREVERB_MODEL,
}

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
    """Asset filenames required for a logical id ([] when unknown)."""
    model = get_model(logical_id)
    if model is None:
        return []
    return [a.get("file") for a in model.get("assets", [])]


def _asset_by_filename(filename: str) -> Optional[Dict]:
    for model in MODEL_CATALOG.values():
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


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_model_asset(path: str, filename: str) -> str:
    """Offline integrity check for a single cached model asset.

    Returns one of ``ok`` / ``missing`` / ``invalid``. Never performs any
    download; a missing or mismatched file is reported, never repaired.
    """
    if not os.path.exists(path):
        return "missing"
    sha = expected_sha256(filename)
    size = expected_size(filename)
    if size is not None and os.path.getsize(path) != size:
        return "invalid"
    if sha and _sha256_file(path) != sha:
        return "invalid"
    return "ok"


def catalog_completeness() -> Dict[str, List[str]]:
    """Report missing metadata per logical id.

    Returns ``{logical_id: [missing_field, ...]}``; an empty list means the
    descriptor is complete. An empty dict result means the whole catalog is
    complete. Missing fields are things like primary_asset, assets, sha256 or
    size entries that would make provisioning/integrity checks impossible.
    """
    report: Dict[str, List[str]] = {}
    for logical_id, model in MODEL_CATALOG.items():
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
            if not asset.get("sha256"):
                missing.append(f"{prefix}.sha256")
            if not isinstance(asset.get("size"), int) or asset.get("size", 0) <= 0:
                missing.append(f"{prefix}.size")
        report[logical_id] = missing
    return report
