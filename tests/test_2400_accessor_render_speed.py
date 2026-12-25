"""2.4.0.0: the take export packs samples a block at a time.

One Lua call per sample cost about 9 s on a song of 5:33, far more than reading the audio. The bytes written
must stay exactly what the per-sample loop wrote.
"""
from pathlib import Path
import math
import shutil
import struct
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRAMES = 22050  # two whole blocks and a part of one
SAMPLES = FRAMES * 2

# (Lua literal, value) pairs, repeated over the whole render.
PLAIN = [("0.5", 0.5), ("-0.5", -0.5), ("1.0", 1.0), ("-1.0", -1.0), ("-0.0", -0.0), ("1e-40", 1e-40),
         ("0.1", 0.1), ("-0.987654321", -0.987654321)]
OVER = [("1.5", 1.5), ("-2.5", -2.5), ("3e38", 3e38), ("-3e38", -3e38)]
BROKEN = [("0/0", math.nan), ("math.huge", math.inf), ("-math.huge", -math.inf)]

PROGRAM = r'''
local calls = 0
local realPack = string.pack
string.pack = function(...) calls = calls + 1; return realPack(...) end
local values = { %(values)s }
local position = 0
reaper = {
    CreateTakeAudioAccessor = function() return {} end,
    DestroyAudioAccessor = function() end,
    ValidatePtr = function() return true end,
    GetMediaItemTake_Item = function() return nil end,
    new_array = function()
        local buf = {}
        %(table_method)s
        return buf
    end,
    GetAudioAccessorSamples = function(_, _, channels, _, frames, buf)
        for i = 1, frames * channels do
            buf[i] = values[position %% #values + 1]
            position = position + 1
        end
        return 1
    end,
}
%(render)s
local ok, detail = renderTakeAccessorToWav({}, 0, %(frames)d / 44100, arg[1], %(exact)s)
assert(ok, detail)
io.write(calls)
'''

# reaper.array hands out a block as a plain table; the mocks of older tests do not.
TABLE_METHOD = r'''buf.table = function(offset, size)
            local copy = {}
            for i = 1, size do copy[i] = buf[offset - 1 + i] end
            return copy
        end'''


def _render_source():
    main = (ROOT / "scripts/reaper/STEMwerk.lua").read_text(encoding="utf-8")
    start = main.index("local function renderTakeAccessorToWav")
    return main[start:main.index("-- Stage H2a:", start)]


def _expected(value, exact):
    if not exact:
        value = 0.0 if not math.isfinite(value) else max(-1.0, min(1.0, value))
    return struct.pack("<f", value)


@pytest.mark.parametrize("table_method", [True, False], ids=["reaper-array", "plain-table"])
@pytest.mark.parametrize("exact", [True, False], ids=["exact", "clamped"])
def test_samples_are_packed_in_blocks_and_stay_identical(tmp_path, exact, table_method):
    lua = shutil.which("lua5.4") or shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    pattern = PLAIN + OVER + ([] if exact else BROKEN)
    out = tmp_path / "render.wav"
    program = PROGRAM % {
        "values": ", ".join(literal for literal, _ in pattern),
        "table_method": TABLE_METHOD if table_method else "",
        "render": _render_source(), "frames": FRAMES, "exact": "true" if exact else "false",
    }
    done = subprocess.run([lua, "-", str(out)], input=program, text=True, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    expected = b"".join(_expected(pattern[i % len(pattern)][1], exact) for i in range(SAMPLES))
    assert out.read_bytes()[44:] == expected
    assert int(done.stdout) < FRAMES / 100, f"{done.stdout} pack calls for {SAMPLES} samples"
