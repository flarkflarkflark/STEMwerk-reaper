from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
INTERNAL = REAPER / "_internal"


def test_deferred_peaks_yield_and_only_touch_owned_items(tmp_path):
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    probe = tmp_path / "deferred_peaks.lua"
    probe.write_text(r'''
local scheduled, calls = {}, {}
local project, first, removed, replaced = {}, {}, {}, {}
local take1, take2, take3 = {}, {}, {}
local src1, src2, src3 = {}, {}, {}
local valid = {[first] = true, [removed] = true, [replaced] = true}
local takes = {[first] = take1, [removed] = take2, [replaced] = take3}
local sources = {[take1] = src1, [take2] = src2, [take3] = src3}
local steps = 0
reaper = {
    EnumProjects = function() return project end,
    defer = function(callback) scheduled[#scheduled + 1] = callback end,
    ValidatePtr2 = function(proj, item) return proj == project and valid[item] end,
    GetActiveTake = function(item) return takes[item] end,
    GetMediaItemTake_Source = function(take) return sources[take] end,
    PCM_Source_BuildPeaks = function(src, mode)
        assert(src == src1)
        calls[#calls + 1] = mode
        if mode == 0 then return 100 end
        if mode == 1 then steps = steps + 1; return steps < 3 and 50 or 0 end
    end,
    UpdateItemInProject = function(item) assert(item == first); calls[#calls + 1] = "item" end,
    UpdateArrange = function() calls[#calls + 1] = "arrange" end,
}
HELPERS = {}
dofile(arg[1])
HELPERS.configure({isProjectStillOpen = function(p) return p == project end})
HELPERS.deferImportedPeakBuild({first, removed, replaced})
assert(#scheduled == 1 and #calls == 0)
valid[removed] = nil
sources[take3] = {}
while #scheduled > 0 do
    local before = #calls
    local callback = table.remove(scheduled, 1)
    callback()
    assert(#calls - before <= 4)
end
assert(table.concat(calls, ",") == "0,1,1,1,2,item,arrange")
''')
    subprocess.run([lua, str(probe), str(INTERNAL / "STEMwerk_Helpers.lua")], check=True)
