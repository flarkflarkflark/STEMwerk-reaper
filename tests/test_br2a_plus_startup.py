"""Hermetic REAPER Plus startup state and readiness checks."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
LUA = shutil.which("lua5.4") or shutil.which("lua")


@pytest.mark.skipif(not LUA, reason="Lua 5.3+ is required for the REAPER entry point")
@pytest.mark.parametrize(
    "scenario,mode",
    [
        ("success", "vocals_hq"),
        ("success", "vocal_dereverb"),
        ("preflight", "vocal_dereverb"),
        ("preflight-no-response", "vocal_dereverb"),
        ("ffmpeg", "vocal_dereverb"),
        ("render", "vocal_dereverb"),
        ("missing-worker", "vocal_dereverb"),
        ("dispatch", "vocal_dereverb"),
        ("worker-boot", "vocal_dereverb"),
    ],
)
def test_plus_startup_is_single_check_and_failure_is_terminal(tmp_path, scenario, mode):
    result = subprocess.run(
        [
            LUA,
            str(ROOT / "tests/lua/test_br2a_plus_startup.lua"),
            str(ROOT / "scripts/reaper/STEMwerk.lua"),
            scenario,
            mode,
        ],
        cwd=tmp_path,
        env={
            **os.environ,
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "TMPDIR": str(tmp_path),
        },
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
