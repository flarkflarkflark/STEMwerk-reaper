"""A short click on Cancel counts even when it falls between two drawn frames."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(os.environ.get("STEMWERK_TEST_ROOT", Path(__file__).resolve().parents[1]))
SCRIPTS = ROOT / "scripts/reaper"
RENDER = SCRIPTS / "_internal/STEMwerk_Progress_Render.lua"
LUA = shutil.which("lua") or shutil.which("lua5.4") or shutil.which("lua5.3")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.skipif(not LUA, reason="Lua interpreter required")
def test_only_a_new_press_on_the_button_cancels(tmp_path):
    probe = tmp_path / "probe.lua"
    probe.write_text(f"""
local render = dofile([==[{RENDER}]==])
gfx = {{mouse_cap = 0, mouse_x = 0, mouse_y = 0}}
local function tick(state, down, x, y)
    gfx.mouse_cap, gfx.mouse_x, gfx.mouse_y = down and 1 or 0, x or 110, y or 210
    return render.cancelPressed(state)
end
local rect = {{100, 200, 96, 28}}
-- Still held from "Process" when the window opens: not a press.
local state = {{cancelRect = rect}}
assert(not tick(state, true), "held button cancelled")
assert(not tick(state, true))
assert(not tick(state, false))
assert(tick(state, true), "new press ignored")
assert(not tick(state, true), "one press counted twice")
-- A press elsewhere, and dragging onto the button, do not cancel.
assert(not tick(state, false))
assert(not tick(state, true, 10, 10))
assert(not tick(state, true))
-- Before the first frame there is no button to press.
state = {{}}
assert(not tick(state, false))
assert(not tick(state, true))
""", encoding="utf-8")
    result = subprocess.run([LUA, str(probe)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_both_progress_windows_watch_the_button_on_every_tick():
    main = read(SCRIPTS / "STEMwerk.lua")
    workflow = read(SCRIPTS / "_internal/STEMwerk_Workflow.lua")
    assert "C.cancelPressed(state)" in workflow
    assert "UI_PROGRESS.cancelPressed(multiTrackQueue)" in main
    for name in ("progressState", "multiTrackQueue"):
        assert f"{name}.cancelRect = {{cancelBtnX, cancelBtnY, cancelBtnW, cancelBtnH}}" in main
        assert f"{name}.cancelRect, {name}.tickWasMouseDown = nil, nil" in main
