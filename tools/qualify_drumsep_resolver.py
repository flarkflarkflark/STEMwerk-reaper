#!/usr/bin/env python3
"""Bounded production-equivalent DrumSep CPU resolver qualification harness (DS-02E)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def _extract_shell_prelude(boot_text: str) -> str:
    """Extract production DrumSep constants and wheelcache/install shell functions."""
    lines = []
    for m in re.finditer(
        r"^(?:DRUMSEP_\w+|PINNED_\w+|SCRIPT_DIR|BUNDLED_PAYLOAD_DIR)=.*$",
        boot_text,
        re.M,
    ):
        line = m.group(0)
        if not line.startswith(("SCRIPT_DIR=", "BUNDLED_PAYLOAD_DIR=")):
            lines.append(line)

    fn_names = (
        "log",
        "log_step",
        "bundled_drumsep_wheelhouse_dir",
        "stemwerk_wheelcache_dir",
        "wheelcache_pip_available",
        "prepare_drumsep_torch_wheelcache",
        "pip_install_with_scope",
        "write_drumsep_pip_constraints",
        "install_drumsep_mdxc_packages",
        "verify_drumsep_package_integrity",
    )
    fn_bodies = []
    for name in fn_names:
        match = re.search(rf"^{name}\(\)\s*\{{.*?^\}}", boot_text, re.M | re.S)
        if not match:
            raise RuntimeError(f"Could not extract function {name} from STEMwerk_Bootstrap_Linux.sh")
        fn_bodies.append(match.group(0))
    return "\n".join(lines) + "\n" + "\n".join(fn_bodies) + "\n"


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            total += p.stat().st_size
    return total


def _bucket_inventory(bucket: Path) -> dict:
    wheels = []
    total_bytes = 0
    if bucket.is_dir():
        for whl in sorted(bucket.glob("*.whl")):
            sz = whl.stat().st_size
            total_bytes += sz
            wheels.append({
                "filename": whl.name,
                "size_bytes": sz,
                "sha256": hashlib.sha256(whl.read_bytes()).hexdigest(),
                "has_meta": (bucket / (whl.name + ".meta.json")).is_file(),
            })
    return {
        "path": str(bucket),
        "wheel_count": len(wheels),
        "total_bytes": total_bytes,
        "wheels": wheels,
    }


def _run_production_drumsep_install(
    repo_root: Path,
    base_dir: Path,
    venv_dir: Path,
    base_python: str,
    cache_dir: Path,
    *,
    offline: bool,
    log_path: Path,
) -> dict:
    (base_dir / "state").mkdir(parents=True, exist_ok=True)
    (base_dir / "logs").mkdir(parents=True, exist_ok=True)
    subprocess.run([base_python, "-m", "venv", str(venv_dir)], check=True)
    venv_py = venv_dir / "bin/python"

    boot_path = repo_root / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh"
    prelude = _extract_shell_prelude(boot_path.read_text(encoding="utf-8"))
    arg_log = base_dir / "logs/wheelcache-invocations.jsonl"
    arg_log.unlink(missing_ok=True)

    # Wrap only to record exact argv passed to stemwerk_wheel_cache.py while executing it unchanged.
    wrapper_body = f"""set -eu
SCRIPT_DIR={str(repo_root / "scripts/reaper")!r}
BUNDLED_PAYLOAD_DIR={str(base_dir / "_no_bundle")!r}
RUNTIME_BASE={str(base_dir)!r}
LOG_FILE={str(log_path)!r}
_drumsep_log={str(log_path)!r}
COMPONENT_BACKEND="cpu"
BACKEND="cpu"
STEMWERK_ACTIVE_DRUMSEP_TORCH_CACHE=""
DRUMSEP_CONSTRAINTS_FILE=""
{prelude}
_orig_pip_install_with_scope() {{ :; }}
pip_install_with_scope_orig=$(declare -f pip_install_with_scope)
eval "${{pip_install_with_scope_orig/pip_install_with_scope/pip_install_with_scope_real}}"
pip_install_with_scope() {{
  {str(venv_py)!r} -B -c 'import json, sys; open(sys.argv[1], "a").write(json.dumps(sys.argv[2:]) + "\\n")' {str(arg_log)!r} "$@"
  pip_install_with_scope_real "$@"
}}
prepare_drumsep_torch_wheelcache "cpu" {str(venv_py)!r} "${{DRUMSEP_CPU_TORCH_INDEX_URL}}"
pip_install_with_scope drumsep {str(venv_py)!r} --index-url "${{DRUMSEP_CPU_TORCH_INDEX_URL}}" \
  "torch==${{DRUMSEP_TORCH_VERSION}}+cpu" "torchvision==${{DRUMSEP_TORCHVISION_VERSION}}+cpu"
write_drumsep_pip_constraints {str(venv_py)!r} "cpu"
install_drumsep_mdxc_packages {str(venv_py)!r}
verify_drumsep_package_integrity {str(venv_py)!r}
"""
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "STEMWERK_WHEEL_CACHE_DIR": str(cache_dir),
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    if offline:
        env["STEMWERK_OFFLINE"] = "1"
    else:
        env.pop("STEMWERK_OFFLINE", None)
        env.pop("HF_HUB_OFFLINE", None)

    proc = subprocess.run(["/bin/bash", "-c", wrapper_body], env=env, capture_output=True, text=True)
    dep_check = None
    installed_pkgs = []
    if proc.returncode == 0:
        dep_proc = subprocess.run(
            [
                str(venv_py), "-I", "-B", "-c",
                "import importlib.metadata as md, json, sys; "
                "sys.path.insert(0, sys.argv[1]); "
                "import stemwerk_component_setup as s; "
                "rep = s.evaluate_drumsep_runtime_dependencies(source='cpu', backend='cpu', check_imports=True, check_metadata=True, check_torch=True); "
                "pkgs = sorted((d.metadata['Name'], d.version) for d in md.distributions()); "
                "print(json.dumps({'dep_report': rep, 'installed': pkgs}))",
                str(repo_root / "scripts/reaper/_internal"),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        parsed = json.loads(dep_proc.stdout.splitlines()[-1])
        dep_check = parsed["dep_report"]
        installed_pkgs = parsed["installed"]

    invocations = []
    if arg_log.is_file():
        invocations = [json.loads(line) for line in arg_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    constraints_file = base_dir / "state/drumsep_pip_constraints.txt"
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "invocations": invocations,
        "constraints": constraints_file.read_text(encoding="utf-8").splitlines() if constraints_file.is_file() else [],
        "dep_report": dep_check,
        "installed_packages": installed_pkgs,
        "venv_bytes": _dir_size_bytes(venv_dir),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--base-python", required=True)
    parser.add_argument("--mode", choices=("online", "offline", "incomplete"), required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    work = args.work_dir.resolve()
    cache_dir = work / "wheelcache"
    if args.mode == "online":
        base_dir = work / "online-base"
        shutil.rmtree(base_dir, ignore_errors=True)
        shutil.rmtree(cache_dir, ignore_errors=True)
        res = _run_production_drumsep_install(
            args.repo_root.resolve(),
            base_dir,
            base_dir / ".venv-drumsep",
            args.base_python,
            cache_dir,
            offline=False,
            log_path=base_dir / "logs/drumsep.log",
        )
    elif args.mode == "offline":
        base_dir = work / "offline-base"
        shutil.rmtree(base_dir, ignore_errors=True)
        res = _run_production_drumsep_install(
            args.repo_root.resolve(),
            base_dir,
            base_dir / ".venv-drumsep",
            args.base_python,
            cache_dir,
            offline=True,
            log_path=base_dir / "logs/drumsep.log",
        )
    else:
        base_dir = work / "incomplete-base"
        inc_cache = work / "incomplete-wheelcache"
        shutil.rmtree(base_dir, ignore_errors=True)
        shutil.rmtree(inc_cache, ignore_errors=True)
        shutil.copytree(cache_dir, inc_cache)
        pypi_dir = inc_cache / "cp312-linux_x86_64/pypi"
        for victim in list(pypi_dir.glob("numba-*.whl*")):
            victim.unlink()
        res = _run_production_drumsep_install(
            args.repo_root.resolve(),
            base_dir,
            base_dir / ".venv-drumsep",
            args.base_python,
            inc_cache,
            offline=True,
            log_path=base_dir / "logs/drumsep.log",
        )

    cpu_inv = _bucket_inventory(cache_dir / "cp312-linux_x86_64/cpu")
    pypi_inv = _bucket_inventory(cache_dir / "cp312-linux_x86_64/pypi")
    accelerator_hits = [
        w["filename"]
        for inv in (cpu_inv, pypi_inv)
        for w in inv["wheels"]
        if any(tok in w["filename"].lower() for tok in ("nvidia", "cuda", "triton", "+cu", "+rocm"))
    ]
    payload = {
        "mode": args.mode,
        "result": res,
        "cache_summary": {
            "cpu": cpu_inv,
            "pypi": pypi_inv,
            "retained_cache_bytes": _dir_size_bytes(cache_dir),
            "accelerator_contamination": accelerator_hits,
        },
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
