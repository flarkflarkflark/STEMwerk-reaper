"""Vocals HQ and De-Reverb must get silence after the end of a source file.

RC6, 31 December 2026, Mac M1: an item 2 s longer than its file, with "Loop
source" off. REAPER reported audio for the blocks after the end but wrote
nothing, so the last block that was read came back again and again. The real
function runs here; only REAPER's side is simulated.
"""
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

MAIN = Path(__file__).resolve().parents[1] / "scripts/reaper/STEMwerk.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua")
RATE = 44100

DRIVER = r"""
local f = assert(io.open(arg[1], "rb"))
local main = f:read("*a"):gsub("\r\n", "\n")
f:close()
local first = assert(main:find("local function renderTakeAccessorToWav(", 1, true))
local code = main:sub(first, assert(main:find("\nend\n", first, true)) + 4)
local length, source = tonumber(arg[3]), math.floor(tonumber(arg[4]) * 44100 + 0.5)
local accessor = {}
reaper = {
    ValidatePtr = function() return true end,
    CreateTakeAudioAccessor = function() return accessor end,
    DestroyAudioAccessor = function() end,
    GetMediaItemTake_Item = function() return accessor end,
    GetMediaItemInfo_Value = function(_, key) return key == "D_LENGTH" and length or 0 end,
    GetAudioAccessorStartTime = function() return 0 end,
    GetAudioAccessorEndTime = function() return length end,
    new_array = function(size)
        local array = {}
        for i = 1, size do array[i] = 9 end -- a new array may hold anything
        function array.clear(value) for i = 1, size do array[i] = value or 0 end end
        function array.table(offset, count) return table.move(array, offset, offset + count - 1, 1, {}) end
        return array
    end,
    GetAudioAccessorSamples = function(_, rate, _, time, frames, array)
        local start = math.floor(time * rate + 0.5)
        for i = 0, frames - 1 do
            if start + i < source then
                array[2 * i + 1], array[2 * i + 2] = (start + i + 1) / 2 ^ 20, -(start + i + 1) / 2 ^ 20
            end
        end
        return 1
    end,
}
local render = assert(load(code .. "\nreturn renderTakeAccessorToWav"))()
assert(render(accessor, 0, length, arg[2], arg[5] == "true"))
"""


@pytest.mark.skipif(not LUA, reason="lua unavailable")
@pytest.mark.parametrize("exact", ["true", "false"])
@pytest.mark.parametrize("length,source", [(3.0, 3.0), (3.0, 2.0), (0.3, 0.1), (3.0, 2.999)])
def test_nothing_is_repeated_after_the_end_of_the_source(tmp_path, exact, length, source):
    out = tmp_path / "out.wav"
    driver = tmp_path / "driver.lua"
    driver.write_text(DRIVER, encoding="utf-8")
    result = subprocess.run([LUA, str(driver), str(MAIN), str(out), str(length), str(source), exact],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    raw = out.read_bytes()
    got = np.frombuffer(raw[raw.index(b"data") + 8:], "<f4").reshape(-1, 2)
    end = round(source * RATE)
    ramp = np.arange(1, end + 1, dtype="<f4") / 2 ** 20
    assert len(got) == round(length * RATE)
    assert np.array_equal(got[:end, 0], ramp) and np.array_equal(got[:end, 1], -ramp), "the audio itself changed"
    assert not got[end:].any(), "audio after the end of the source"
