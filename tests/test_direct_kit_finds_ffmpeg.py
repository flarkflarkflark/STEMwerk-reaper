"""Direct Kit must look up FFmpeg before it cuts the audio out of the item.

RC5, 31 December 2026, Mac M1: REAPER opened from the Finder has no FFmpeg in
its PATH. Direct Kit skipped the check that stores the path, logged "ffmpeg:
command not found" and refused an item at another playback rate with
"Extraction Failed". The start of a run, the lookup and the extraction come
from the real script, with the real ffmpeg outside the PATH.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_import_source_range as base  # noqa: E402

pytestmark = base.pytestmark
MAIN = base.ROOT / "scripts/reaper/STEMwerk.lua"


def _run(tmp_path, direct, rate, pitch=0.0, stored=True):
    src = base._noise(tmp_path / "a.wav", 4)
    out = tmp_path / "input.wav"
    empty = tmp_path / "empty path"
    empty.mkdir()
    driver = tmp_path / "driver.lua"
    driver.write_text(f"""
TMP = "{tmp_path}"
loadfile("{base.HARNESS}")("{base.ROOT}")
local f = assert(io.open("{MAIN}", "rb"))
local main = f:read("*a"):gsub("\\r\\n", "\\n")
f:close()
local function slice(from, to)
    local a = assert(main:find(from, 1, true), from)
    return main:sub(a, assert(main:find(to, a, true), to) - 1)
end
STORED, CHECKS = {{ ffmpegPath = {'"' + shutil.which("ffmpeg") + '"' if stored else "nil"} }}, 0
EXT_SECTION, script_path, DEBUG = "STEMwerk", "", {{}}
function getExtStateValue(key) return STORED[key] end
function isAbsolutePath(p) return p:sub(1, 1) == "/" end
function reaper.SetExtState(_, key, value) STORED[key] = value end
function execProcess() return 127, "" end
function resolveCommandPath() return nil end
function getRuntimePaths() return {{ runtimeBin = TMP .. "/none", runtimeFfmpeg = TMP .. "/none" }} end
assert(load(slice("FFMPEG_PATH = nil", "\\nend\\n") .. "\\nend\\n", "=lookup"))()
-- The complete check looks up FFmpeg as well, and needs the runtime of Stem Split.
function verifyDependenciesReadyForProcessing() CHECKS = CHECKS + 1 return canRunFfmpeg() end
function setWorkflowContextForRun() end
assert(load("local isDirectDKS, plusSpec, trustedWindowsRuntime = ... "
    .. slice("    if not plusSpec and (not trustedWindowsRuntime) and (not isDirectDKS)", "    -- Capture time selection ONCE")
    , "=start of a run"))({str(direct).lower()}, nil, nil)
P.tracks[1] = newTrack("Drums")
local item = addItem(P.tracks[1], {{ path = "{src}", source = 4, offs = 1, len = 2, rate = {rate}, loop = 0, pitch = {pitch} }})
local ok, err = RENDER.single(item, "{out}")
print("checks=" .. CHECKS, ok and "ok" or err)
""", encoding="utf-8")
    result = subprocess.run([base.LUA, str(driver)], capture_output=True, text=True, timeout=60, cwd=tmp_path,
                            env={"PATH": str(empty), "HOME": str(tmp_path)})
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout, out


@pytest.mark.parametrize("rate,pitch", [(1.0, 0.0), (1.1, 0.0), (1.0, 2.0)])
def test_direct_kit_first_in_a_new_window(tmp_path, rate, pitch):
    text, out = _run(tmp_path, True, rate, pitch)
    assert "ok" in text and "checks=0" in text, text
    assert abs(len(base._samples(out)) - round(2 * rate * base.RATE)) <= 1


def test_the_other_workflows_keep_their_complete_check(tmp_path):
    text, _ = _run(tmp_path, False, 1.1)
    assert "ok" in text and "checks=1" in text, text
