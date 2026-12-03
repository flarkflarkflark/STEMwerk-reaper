#!/usr/bin/env python3
"""Complete production DrumSep CPU bootstrap qualification (DS-03E).

Runs the production orchestrator ``stemwerk_component_setup.bootstrap(base,
models, "drumsep-runtime", "cpu")``. That executes the unmodified Linux
bootstrap with the production arguments and environment, from a fresh runtime
base, through every package step: managed Python reuse, venv creation,
pip/setuptools/wheel, CPU torch and torchvision, audio-separator, the MDXC
dependency closure and the package integrity check. No dependency list is
reconstructed here.

Component (modular) provisioning never downloads models, so with an empty
model directory the run ends at the model boundary with
``model_download_failed``; model provisioning, Stage G loading and inference
are later gates. The harness records the target inventory on success and on
failure and exits non-zero when the observed outcome differs from --expect.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ALLOWED_PIP_CHECK = "audio-separator 0.34.1 requires diffq, which is not installed."
PACKAGE_BOUNDARY = "model_download_failed"

_INVENTORY = r"""
import importlib.metadata as md, json
print(json.dumps(sorted({(d.metadata["Name"], d.version) for d in md.distributions()})))
"""

_RUNTIME_REPORT = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
report = {}
try:
    import torch, torchvision
    report["torch"] = {"version": str(torch.__version__), "cuda": torch.version.cuda,
                       "hip": getattr(torch.version, "hip", None), "torchvision": str(torchvision.__version__)}
except Exception as exc:  # recorded, never raised
    report["torch"] = {"error": f"{type(exc).__name__}: {exc}"}
from stemwerk_component_setup import evaluate_drumsep_runtime_dependencies
dep = evaluate_drumsep_runtime_dependencies(source="cpu", backend="cpu", check_torch=True)
report["dependency_consistency"] = {k: dep[k] for k in ("ok", "errors", "missing_packages", "conflicting_packages")}
print(json.dumps(report))
"""


def _run_json(python: Path, code: str, *args: str) -> object:
    proc = subprocess.run([str(python), "-I", "-B", "-c", code, *args], capture_output=True, text=True)
    if proc.returncode != 0:
        return {"error": (proc.stderr or proc.stdout).strip().splitlines()[-1:]}
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _du(path: Path) -> int:
    total = 0
    for entry in path.rglob("*") if path.exists() else ():
        try:
            if entry.is_file() and not entry.is_symlink():
                total += entry.stat().st_size
        except OSError:
            pass
    return total


def _cache_inventory(wc, root: Path) -> dict:
    buckets = {}
    for bucket in sorted(root.glob("*/*")) if root.is_dir() else ():
        if not bucket.is_dir():
            continue
        abi_plat = bucket.parent.name
        abi, _, plat = abi_plat.partition("-")
        rows = []
        for whl in sorted(bucket.glob("*.whl")):
            parsed = wc.parse_wheel_filename(whl.name)
            rows.append({
                "file": whl.name,
                "bytes": whl.stat().st_size,
                "sha256": wc._sha256_file(whl),
                "sidecar_verified": wc.verify_cached_wheel(whl, abi, plat, bucket.name, quarantine=False),
                "accelerator": bool(parsed and (wc._is_accelerator_dependency(parsed[0])
                                                or "+cu" in parsed[1] or "+rocm" in parsed[1])),
            })
        buckets[f"{abi_plat}/{bucket.name}"] = {
            "wheels": rows, "count": len(rows), "bytes": sum(r["bytes"] for r in rows),
        }
    return buckets


def _read_env_file(path: Path) -> dict:
    try:
        return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    except OSError:
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scripts", type=Path, required=True, help="scripts/reaper directory under test")
    parser.add_argument("--base", type=Path, required=True, help="fresh runtime base (must not exist)")
    parser.add_argument("--wheelcache", type=Path, required=True, help="STEMWERK_WHEEL_CACHE_DIR")
    parser.add_argument("--managed-python", type=Path, required=True, help="managed Python tree to reuse")
    parser.add_argument("--offline", action="store_true", help="set STEMWERK_OFFLINE=1")
    parser.add_argument("--expect", default=f"boundary:{PACKAGE_BOUNDARY}",
                        help="boundary:<reason> for a complete package phase, or failure:<reason>")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    scripts = args.scripts.resolve()
    internal = scripts / "_internal"
    sys.path.insert(0, str(internal))
    import stemwerk_component_setup as setup
    import stemwerk_wheel_cache as wc

    base = args.base
    if base.exists():
        raise SystemExit(f"fixture exists: {base}")
    models = base / "models"
    models.mkdir(parents=True)
    shutil.copytree(args.managed_python, base / "python", symlinks=True)
    managed = base / "python/bin/python3.12"
    audit_log = base.parent / f"{base.name}.wheelcache-audit.jsonl"
    audit_log.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="venv-mechanism-") as scratch:
        subprocess.run([str(managed), "-I", "-m", "venv", str(Path(scratch) / "v")], check=True)
        venv_mechanism = _run_json(Path(scratch) / "v/bin/python", _INVENTORY)
    record = {
        "schema": "stemwerk.ds03.complete_bootstrap_qualification.v1",
        "entry_point": "stemwerk_component_setup.bootstrap(base, models, 'drumsep-runtime', 'cpu')",
        "bootstrap_sha256": hashlib.sha256((scripts / "STEMwerk_Bootstrap_Linux.sh").read_bytes()).hexdigest(),
        "helper_sha256": hashlib.sha256((internal / "stemwerk_wheel_cache.py").read_bytes()).hexdigest(),
        "offline_policy": bool(args.offline),
        "managed_python": {"source": str(args.managed_python),
                           "sha256": hashlib.sha256(managed.resolve().read_bytes()).hexdigest()},
        "starting_inventory": {
            "managed_python_distributions": _run_json(managed, _INVENTORY),
            "venv_creation_distributions": venv_mechanism,
            "drumsep_venv_present": (base / ".venv-drumsep").exists(),
            "wheelcache_present": args.wheelcache.exists(),
        },
    }

    os.environ["STEMWERK_WHEEL_CACHE_DIR"] = str(args.wheelcache)
    os.environ["STEMWERK_WHEELCACHE_AUDIT_LOG"] = str(audit_log)
    if args.offline:
        os.environ["STEMWERK_OFFLINE"] = "1"
    else:
        os.environ.pop("STEMWERK_OFFLINE", None)

    started = time.monotonic()
    error = None
    try:
        setup.bootstrap(base, models, "drumsep-runtime", "cpu")
    except Exception as exc:  # the orchestrator reports failure by exception
        error = {"type": type(exc).__name__, "reason": str(exc), "returncode": getattr(exc, "returncode", None)}
    elapsed = time.monotonic() - started

    drum_py = base / ".venv-drumsep/bin/python"
    marker = setup.drum_marker(base, "cpu")
    attempt = _read_env_file(base / "state/provisioning_attempt.env")
    record["outcome"] = {
        "orchestrator_error": error,
        "marker": marker,
        "provisioning_attempt": attempt,
        "elapsed_seconds": round(elapsed, 1),
    }
    if drum_py.exists():
        pip_check = subprocess.run([str(drum_py), "-I", "-B", "-m", "pip", "check"], capture_output=True, text=True)
        record["target"] = {
            "distributions": _run_json(drum_py, _INVENTORY),
            "runtime": _run_json(drum_py, _RUNTIME_REPORT, str(internal)),
            "pip_check": {"returncode": pip_check.returncode, "output": pip_check.stdout.strip()},
        }
    else:
        record["target"] = {"distributions": [], "venv_present": False}
    record["leftover_constraint_files"] = sorted(p.name for p in (base / "state").glob("drumsep_pip_constraints*"))
    record["model_dir_entries"] = sorted(p.name for p in models.iterdir())
    record["wheelcache"] = _cache_inventory(wc, args.wheelcache)
    record["audit"] = [json.loads(line) for line in audit_log.read_text().splitlines()] if audit_log.exists() else []
    record["downloaded_urls"] = sorted({u for a in record["audit"] for u in a.get("result", {}).get("download_urls", [])})
    record["network_hosts"] = sorted({h for a in record["audit"] for h in a.get("result", {}).get("download_hosts", [])})
    record["storage_bytes"] = {"venv": _du(base / ".venv-drumsep"), "wheelcache": _du(args.wheelcache)}

    kind, _, expected_reason = args.expect.partition(":")
    reason = marker.get("STATUS_REASON", "")
    pins = {**setup.DRUMSEP_CPU_TORCH_PINS, **setup.DRUMSEP_MDXC_PINS}
    target = record["target"]
    distributions = target.get("distributions", []) if isinstance(target.get("distributions"), list) else []
    installed = {wc._canonicalize_name(name): ver for name, ver in distributions}
    if kind == "boundary":
        runtime = target.get("runtime", {})
        torch_id = runtime.get("torch", {}) if isinstance(runtime, dict) else {}
        checks = {
            "boundary_reason": reason == expected_reason,
            "all_pins_exact": all(installed.get(wc._canonicalize_name(n)) == v for n, v in pins.items()),
            "cpu_torch_identity": torch_id.get("version") == pins["torch"]
            and not torch_id.get("cuda") and not torch_id.get("hip"),
            "dependency_consistency": runtime.get("dependency_consistency", {}).get("ok") is True,
            "pip_check": target.get("pip_check", {}).get("output") in ("", ALLOWED_PIP_CHECK),
            "no_accelerator_artifacts": not any(
                w["accelerator"] for b in record["wheelcache"].values() for w in b["wheels"]),
            "cache_sidecars_verified": all(
                w["sidecar_verified"] for b in record["wheelcache"].values() for w in b["wheels"]),
            "no_model_bytes": record["model_dir_entries"] == [],
            "no_leftover_constraints": record["leftover_constraint_files"] == [],
            "receipt_records_failure_at_boundary": attempt.get("BOOTSTRAP_STATUS_REASON") == expected_reason,
        }
    else:
        checks = {"failure_reason": reason == expected_reason}
    record["checks"] = checks
    record["qualified"] = all(checks.values())
    args.out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"qualified": record["qualified"], "reason": reason, "checks": checks}, sort_keys=True))
    return 0 if record["qualified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
