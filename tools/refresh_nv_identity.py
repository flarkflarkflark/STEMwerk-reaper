"""Refresh exact-source normalization to the verified pre-NVIDIA baseline.

Only use after reviewing that bootstrap edits preserve the DrumSep verifier.
The output remains fail-closed for every source hash not explicitly declared.
"""
import difflib
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "efc3efbf7a2dbbb86c26874de2d1f4948acf0aeb"


def main():
    path = "scripts/reaper/STEMwerk_Bootstrap_Linux.sh"
    current = (ROOT / path).read_bytes()
    baseline = subprocess.check_output(["git", "show", f"{BASELINE}:{path}"], cwd=ROOT)
    a, b = current.decode().splitlines(keepends=True), baseline.decode().splitlines(keepends=True)
    edits = [[i, j, "".join(b[k:l])] for tag, i, j, k, l in
             difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes() if tag != "equal"]
    registry = ROOT / "scripts/reaper/_internal/stemwerk_components.json"
    data = json.loads(registry.read_text())
    data["nvidia_provisioning_identity"][Path(path).name] = {
        "current_sha256": hashlib.sha256(current).hexdigest(),
        "baseline_sha256": hashlib.sha256(baseline).hexdigest(),
        "reverse_line_edits": edits,
    }
    registry.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
