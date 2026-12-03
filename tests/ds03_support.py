"""Shared fixtures for DS-03 provisioning-contract tests (not a test module)."""
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh"


from tests.test_nv_cuda_setup import shell_function  # noqa: E402,F401


def bootstrap_constants():
    """Production DRUMSEP_* constant assignments, verbatim from the bootstrap."""
    return "\n".join(re.findall(r"^DRUMSEP_\w+=.*$", BOOT.read_text(encoding="utf-8"), re.M))


def clean_python(tmp_path: Path) -> Path:
    """A pip-less venv interpreter with no third-party distributions installed."""
    venv = tmp_path / "clean-venv"
    if not (venv / "bin/python").exists():
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    return venv / "bin/python"


def contract_delegating_python(path: Path, clean: Path, calls: Path, extra: str = "") -> Path:
    """Fake runtime interpreter: logs argv; runs stdin contract scripts for real.

    Scripts that use the authoritative DrumSep contract run unmodified in the
    clean interpreter, so constraint bytes and digests are the production ones.
    """
    path.write_text(
        f"#!{sys.executable}\n"
        "import os, subprocess, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(calls)!r}, 'a').write(' '.join(args) + '\\n')\n"
        + extra +
        "if args[:3] == ['-I', '-B', '-']:\n"
        "    code = sys.stdin.read()\n"
        "    if 'drumsep_constraints_text' in code or 'drumsep_mdxc_install_specs' in code:\n"
        f"        raise SystemExit(subprocess.run([{str(clean)!r}, *args], input=code, text=True).returncode)\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


DRUMSEP_CONTRACT_FUNCTIONS = (
    "log", "log_step", "isolated_pip", "drumsep_rocm_profile_name", "clear_drumsep_constraints",
    "write_drumsep_pip_constraints", "drumsep_constraints_verified_specs", "install_drumsep_mdxc_packages",
)
