"""Lua allows 200 local variables per chunk, and the support bundle is close to that."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

BUNDLE = Path(__file__).resolve().parents[1] / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua")
# Test probes add their own locals to the bundle; this is the room they have.
SPARE = 9

PROBE = r"""
local f = assert(io.open(arg[1], "rb"))
local source = f:read("a")
f:close()
local extra = {}
for i = 1, tonumber(arg[2]) do extra[i] = "local spare" .. i .. " = 0" end
assert(load(table.concat(extra, "\n") .. "\n" .. source, "=bundle", "t"))
"""


@pytest.mark.skipif(LUA is None, reason="Lua interpreter unavailable")
def test_support_bundle_keeps_its_spare_local_variables():
    result = subprocess.run([LUA, "-", str(BUNDLE), str(SPARE)], input=PROBE,
                            capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
