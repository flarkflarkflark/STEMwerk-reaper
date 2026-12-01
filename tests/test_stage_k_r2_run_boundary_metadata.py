"""Regression coverage for the K-R2 run-boundary runtime-metadata reset.

Explicit-CPU multi-item runs reported AMD ROCm / GPU / Mixed (GPU + CPU)
because queue-level stage and device evidence (stage1Runtime, stage2Runtime,
deviceName, ...) was never reset at run start: only runtimeSelected,
backendRuntime and effectiveDevice were cleared. A previous run's GPU stage
metadata then leaked into a later CPU run's completion reporting.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STEMWERK_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
HEADLESS_HARNESS = "tests/support/run_k_r2_runtime_metadata_reset_headless.lua"


@pytest.mark.skipif(
    shutil.which("lua") is None and shutil.which("lua5.4") is None,
    reason="Lua interpreter required for headless reset coverage",
)
def test_run_boundary_runtime_metadata_reset_behavioral() -> None:
    lua = shutil.which("lua") or shutil.which("lua5.4")
    result = subprocess.run(
        [lua, HEADLESS_HARNESS],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"headless reset harness failed:\n{result.stdout}\n{result.stderr}"
    )
    assert "OK: run-boundary runtime metadata reset" in result.stdout


def test_queue_init_resets_every_runtime_evidence_field() -> None:
    """Source guard: the init site delegates to the reset, and the reset
    covers every queue field the completion/result reporting reads."""
    script = STEMWERK_LUA.read_text(encoding="utf-8")
    assert "resetMultiTrackRuntimeMetadata(multiTrackQueue)" in script
    for field in (
        "runtimeSelected", "backendRuntime", "effectiveDevice", "drumsepHelperDeviceArg",
        "runtimeMetadataConfirmed", "deviceName", "cpuDeviceName",
        "stage1Runtime", "stage1DeviceName", "stage2Runtime", "stage2DeviceName", "stage2Status",
    ):
        assert f"queue.{field} = nil" in script, field
