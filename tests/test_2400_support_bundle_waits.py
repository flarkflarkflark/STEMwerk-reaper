"""The Support Bundle on Windows: one PowerShell start instead of dozens, and a window that keeps responding."""
import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
SOURCE = (REAPER / "STEMwerk_Save_Support_Bundle.lua").read_text(encoding="utf-8")
LUA = shutil.which("lua5.4") or shutil.which("lua")
PWSH = shutil.which("pwsh")
needs_lua = pytest.mark.skipif(LUA is None, reason="needs Lua")


def between(start, end):
    first = SOURCE.index(start)
    return SOURCE[first:SOURCE.index(end, first)]


READER = r"""
OS, PATH_SEP, SCRIPT_DIR, INSTALL = "Windows", "\\", "%(scripts)s", {}
starts, broken, hangs = 0, %(broken)s, %(hangs)d
local function slashes(path) return (tostring(path):gsub("\\", "/")) end
function fileExists(path) local f = io.open(slashes(path), "rb"); if f then f:close(); return true end; return false end
reaper = { ExecProcess = function(command)
    starts = starts + 1
    if broken then return "1\n" end
    if starts <= hangs then return "259\n" end
    local script = command:match('%%-Command" "(.*)"$')
    local file = "%(tmp)s/script.ps1"
    local f = assert(io.open(file, "wb")); f:write("\239\187\191" .. script); f:close()
    local pipe = io.popen("pwsh -NoProfile -File '" .. file .. "' 2>/dev/null")
    local out = pipe:read("a"); local ok, _, code = pipe:close()
    return (ok and 0 or code or 1) .. "\n" .. out
end }
%(helpers)s
runtimeBase = "%(base)s"
%(reader)s
local context = PROVISIONING.context(runtimeBase)
for _, name in ipairs({ %(names)s }) do
    print(name, context.safeFile(joinPath(runtimeBase, name)))
end
for key, hash in pairs(context.sources) do print(key, hash) end
print("starts", starts)
"""


def read(tmp_path, base, names, broken=False, hangs=0):
    script = READER % {
        "scripts": REAPER, "tmp": tmp_path, "base": base, "broken": "true" if broken else "false", "hangs": hangs,
        "names": ", ".join(f'"{name}"' for name in names),
        "helpers": between("local function trim(value)", "local function fileExists(path)")
        + between("local function quoteArg(arg)", "local function openPath(path)"),
        "reader": between("PROVISIONING = {", "function PROVISIONING.references(receipt)"),
    }
    done = subprocess.run([LUA, "-"], input=script.encode(), capture_output=True, timeout=300)
    assert done.returncode == 0, done.stderr.decode()
    return dict(line.split("\t") for line in done.stdout.decode().splitlines())


@needs_lua
@pytest.mark.skipif(PWSH is None, reason="needs PowerShell")
def test_one_start_answers_everything(tmp_path):
    base = tmp_path / "Jörg O'Muñoz" / "STEMwerk"
    attempts = [f"state/provisioning_attempts/{index:032x}.env" for index in range(30)]
    present = ["state/provisioning_attempt.env", "state/provisioning_latest_vocals_hq.env", "state/bootstrap.env",
               "logs/components.log", *attempts]
    for name in present:
        (base / name).parent.mkdir(parents=True, exist_ok=True)
        (base / name).write_text("SCHEMA=1\n", encoding="utf-8")
    link = "state/provisioning_latest_drum_separation.env"
    (base / link).symlink_to(base / attempts[0])
    missing = "state/provisioning_latest_vocal_dereverb.env"
    answers = read(tmp_path, base, [*present, link, missing])
    assert {name: answers[name] for name in present} == dict.fromkeys(present, "true")
    assert answers[link] == answers[missing] == "false"
    setup = (REAPER / "_internal/stemwerk_component_setup.py").read_bytes()
    assert answers["SETUP_SOURCE_SHA256"] == hashlib.sha256(setup).hexdigest()
    assert all(len(answers[key]) == 64 for key in answers if key.endswith("_SHA256"))
    assert answers["starts"] == "1"


@needs_lua
def test_without_an_answer_every_file_is_asked_as_before(tmp_path):
    base = tmp_path / "STEMwerk"
    (base / "state").mkdir(parents=True)
    (base / "state/bootstrap.env").write_text("SCHEMA=1\n", encoding="utf-8")
    answers = read(tmp_path, base, ["state/bootstrap.env", "state/provisioning_attempt.env"], broken=True)
    assert answers["state/bootstrap.env"] == answers["state/provisioning_attempt.env"] == "false"
    assert answers["starts"] == "8"  # the common question twice, five checksums, one existing file


@needs_lua
@pytest.mark.skipif(PWSH is None, reason="needs PowerShell")
def test_a_start_that_hangs_is_tried_once_more(tmp_path):
    """On 29 Dec 2026 the only start hung for 20 seconds, and 30 separate questions took 24 seconds more."""
    base = tmp_path / "STEMwerk"
    (base / "state").mkdir(parents=True)
    (base / "state/bootstrap.env").write_text("SCHEMA=1\n", encoding="utf-8")
    answers = read(tmp_path, base, ["state/bootstrap.env"], hangs=1)
    assert answers["state/bootstrap.env"] == "true"
    assert answers["starts"] == "2"
    assert "ipairs({ 6000, 14000 })" in SOURCE


STEPS = r"""
OS = "Windows"
local later, shown, tips = {}, {}, {}
reaper = { defer = function(f) later[#later + 1] = f end,
    TrackCtl_SetToolTip = function(text) tips[#tips + 1] = text end }
gfx = { init = function() print("window") end, quit = function() print("window closed") end,
    set = function() end, rect = function() end, setfont = function() end, drawstr = function() end,
    update = function() end, w = 700, h = 140 }
function trim(value) return tostring(value or "") end
function dirname(path) return path end
function openPath() end
function msgBox(_, text) print("message", (text:gsub("\n.*", ""))); return 7 end
function showCollectingStatus() tips[#tips + 1] = "busy" end
function performBundleCollection()
    for step = 1, 3 do if coroutine.isyieldable() then coroutine.yield(step) end; print("step", step) end
    %(ending)s
end
%(body)s
runWithBusyWindow(%(embedded)s)
if %(embedded)s then runWithBusyWindow(true) end  -- a second click
local turns = 0
while #later > 0 do turns = turns + 1; table.remove(later, 1)() end
print("turns", turns)
print("tips", table.concat(tips, ","))
print("running", STEMWERK_SUPPORT_BUNDLE_RUNNING)
"""


def steps(embedded, ending='return true, { bundleDir = "x", bundleParent = "x", zipPath = "x.zip", zipCreated = true }'):
    body = between("local function runWithBusyWindow(embedded)", "\nrunWithBusyWindow(...)")
    script = STEPS % {"body": body, "embedded": embedded, "ending": ending}
    done = subprocess.run([LUA, "-"], input=script, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


@needs_lua
def test_reaper_gets_a_turn_between_the_steps():
    lines = steps("false")
    assert lines[0] == "window" and lines.count("window closed") == 1
    assert [line for line in lines if line.startswith("step")] == ["step\t1", "step\t2", "step\t3"]
    assert "message\tSTEMwerk support bundle ZIP created:" in lines
    assert int(lines[-3].split("\t")[1]) >= 4


@needs_lua
def test_from_component_setup_it_says_that_it_is_busy_and_ignores_a_second_click():
    lines = steps("true")
    assert "window" not in lines
    assert len([line for line in lines if line.startswith("step")]) == 3
    assert lines[-2].startswith("tips\tbusy") and lines[-2].endswith(",")  # cleared at the end
    assert lines[-1] == "running\tnil"


@needs_lua
def test_an_error_in_a_step_is_still_reported():
    lines = steps("true", 'error("disk full")')
    assert "message\tCould not create the STEMwerk support bundle." in lines
    assert lines[-1] == "running\tnil"
