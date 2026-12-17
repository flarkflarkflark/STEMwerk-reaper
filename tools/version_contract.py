"""Version identities shared by release-metadata checks."""

import re
from pathlib import Path


def read_versions(root: Path) -> tuple[str, str]:
    """Return the runtime version and the version of the checked-in publication."""
    runtime = (root / "VERSION").read_text(encoding="utf-8").strip()
    if not runtime:
        raise ValueError("VERSION is empty")
    try:
        published = (root / "PUBLISHED_VERSION").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        # Older trees used one version for both identities.
        return runtime, runtime
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", published):
        raise ValueError("PUBLISHED_VERSION must contain four numeric components")
    return runtime, published
