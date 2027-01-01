#!/usr/bin/env python3
"""Write display-only provenance for the commit a package is built from.

Packaging generates the file. It is never committed, because a commit cannot contain its own hash.
If the package inputs are not exactly HEAD, the file names no revision.
STEMWERK_BUILD_CHANNEL=release marks the package of a public release; that one must name its commit.
"""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PAYLOAD_DIRS = ("scripts/reaper/", "i18n/", "installer/")
# The two lines joined by the 2.4.0.0 integration merge.
LINEAGE = (
    "amd_parent=407853cfad001c8024f2266038183d2572c09043",
    "nvidia_parent=2c255975452dbb4ad1a9fd26bcc92642b2326bf9",
)


def git(*args: str) -> str:
    result = subprocess.run(
        ["git", "--no-optional-locks", *args], cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or "git failed")
    return result.stdout


def source_identity() -> tuple[str, str]:
    """Return the commit and tree of HEAD, or raise ValueError if they do not describe the package inputs."""
    try:
        if git("rev-parse", "--show-prefix").strip():
            raise ValueError("the source directory is not the root of a Git checkout")
        for entry in git("status", "--porcelain", "-z", "--untracked-files=all").split("\0"):
            if entry and (not entry.startswith("?? ") or entry[3:].startswith(PAYLOAD_DIRS)):
                raise ValueError(f"the checkout differs from HEAD: {entry[3:]}")
        revision, tree = git("show", "-s", "--format=%H %T", "HEAD").split()
    except OSError as exc:
        raise ValueError(f"git is unavailable: {exc}") from exc
    return revision, tree


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-commit", action="store_true", help="Fail unless the inputs are exactly HEAD")
    args = parser.parse_args()

    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", version):
        parser.error("VERSION must contain four numeric components")
    channel = "release" if os.environ.get("STEMWERK_BUILD_CHANNEL") == "release" else "development"
    lines = [
        "# STEMwerk build provenance (display only)",
        f"display_version={version}",
        f"channel={channel}",
    ]
    try:
        revision, tree = source_identity()
    except ValueError as exc:
        if args.require_commit or channel == "release":
            parser.error(str(exc))
        print(f"WARNING: BUILD_INFO names no revision: {exc}", file=sys.stderr)
    else:
        lines += [f"source_revision={revision}", f"candidate_tree={tree}", *LINEAGE]
    args.output.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
