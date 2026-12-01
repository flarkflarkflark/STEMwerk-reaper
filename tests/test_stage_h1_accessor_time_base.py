"""Stage H1: take AudioAccessor time base.

The isolated REAPER 7.84 probe showed that a take accessor spans take-local
time [0, item length]. A project-time request that numerically fits that
range reads the wrong region. renderTakeAccessorToWav must therefore always
map arrange-time requests to item-local time when the owning item is known.
"""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _render_source():
    main = (ROOT / "scripts/reaper/STEMwerk.lua").read_text()
    start = main.index("local function renderTakeAccessorToWav")
    end = main.index("-- Render selected item", start)
    return main[start:end]


MOCK = r'''
local function debugLog() end
local item = {}
local reads = {}
reaper = {
    CreateTakeAudioAccessor=function() return {} end,
    DestroyAudioAccessor=function() end,
    ValidatePtr=function() return true end,
    GetMediaItemTake_Item=function() return item end,
    GetMediaItemInfo_Value=function(_, key)
        if key == "D_POSITION" then return tonumber(arg[2]) end
        if key == "D_LENGTH" then return tonumber(arg[3]) end
    end,
    GetAudioAccessorStartTime=function() return 0 end,
    GetAudioAccessorEndTime=function() return tonumber(arg[3]) end,
    new_array=function() return {} end,
    GetAudioAccessorSamples=function(_, rate, channels, start, frames, buf)
        reads[#reads + 1] = start
        for i=1,frames*channels do buf[i] = 0.5 end
        return 1
    end,
}
'''

ASSERT = r'''
local ok, detail = renderTakeAccessorToWav({}, tonumber(arg[4]), tonumber(arg[5]), arg[1], true)
if arg[6] == "ok" then
    assert(ok, detail)
    local expected = tonumber(arg[7])
    assert(math.abs(reads[1] - expected) < 1e-9, "first read at " .. tostring(reads[1]) .. " expected " .. expected)
else
    assert(not ok, "expected failure")
end
'''


@pytest.mark.parametrize(
    "item_pos,item_len,req_start,req_end,outcome,first_read",
    [
        # Item at 0.5 s, partial range inside the item: the old code read
        # take-local 0.5 s (project time) instead of 0.0 s.
        (0.5, 3.0, 0.5, 1.5, "ok", 0.0),
        (0.5, 3.0, 1.0, 2.0, "ok", 0.5),
        # Item far from zero: unchanged item-local mapping.
        (12.0, 3.0, 13.0, 14.0, "ok", 1.0),
        # Item at zero: project and take-local time coincide.
        (0.0, 3.0, 0.0, 3.0, "ok", 0.0),
        # Request outside the owning item fails closed for exact callers.
        (0.5, 3.0, 0.0, 1.0, "fail", 0.0),
    ],
)
def test_take_accessor_reads_item_local_time(tmp_path, item_pos, item_len, req_start, req_end, outcome, first_read):
    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    out = tmp_path / "render.wav"
    subprocess.run(
        [lua, "-", str(out), str(item_pos), str(item_len), str(req_start), str(req_end), outcome, str(first_read)],
        input=MOCK + _render_source() + ASSERT, text=True, check=True, timeout=20,
    )
    if outcome == "fail":
        assert not out.exists()
