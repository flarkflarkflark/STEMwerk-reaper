"""Exercise the Windows ready-state writer and Lua model preflight together.

Run directly with Python or through pytest. Fixture models stay in a temporary
directory; no installed runtime, model cache, setup, or download is touched.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Windows.ps1"
MAIN_LUA = ROOT / "scripts/reaper/STEMwerk.lua"
WORKFLOW_LUA = ROOT / "scripts/reaper/_internal/STEMwerk_DrumKit_Workflow.lua"
WEIGHT = "955717e8-8726e21a.th"
DESCRIPTOR = "htdemucs.yaml"
CASES = ("ascii", "with spaces", "with ä", "with ñ")


def _power_shell():
    name = "powershell.exe" if os.name == "nt" else "pwsh"
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"Required production PowerShell host not found: {name}")
    return path


def _lua():
    path = os.environ.get("STEMWERK_LUA") or shutil.which("lua") or shutil.which("lua5.4")
    if not path:
        raise RuntimeError("Required Lua interpreter not found; set STEMWERK_LUA")
    return path


def _quoted_lua(value):
    return json.dumps(str(value), ensure_ascii=False)


def _run_writer(scratch, state_file, model_dir):
    # Parse and execute the actual production function, while stubbing only
    # setup prerequisites. Do not dot-source the whole bootstrap script.
    harness = scratch / "writer.ps1"
    harness.write_text(
        r"""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:STEMWERK_TEST_BOOTSTRAP, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw ($errors | Out-String) }
foreach ($name in 'Test-DrumSeparationDeselected', 'WriteReadyToGoState') {
    $function = $ast.FindAll({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq $name
    }, $true) | Select-Object -First 1
    if ($null -eq $function) { throw "$name not found" }
    Invoke-Expression $function.Extent.Text
}
$script:FfmpegValidated = $true
$RuntimeBase = Split-Path -Parent $env:STEMWERK_TEST_READY_FILE
function GetReadyToGoStatePath { return $env:STEMWERK_TEST_READY_FILE }
$core = @{ model_dir = $env:STEMWERK_TEST_MODEL_DIR;
           fast = 'ok'; quality = 'ok'; sixstem = 'ok' }
$result = WriteReadyToGoState 'cpu' 'ok' 'ok' $core 'ok' 'ok'
if ($result -ne $true) { throw 'Production writer returned failure' }
""",
        encoding="ascii",
    )
    env = os.environ.copy()
    env.update(
        STEMWERK_TEST_BOOTSTRAP=str(BOOTSTRAP),
        STEMWERK_TEST_READY_FILE=str(state_file),
        STEMWERK_TEST_MODEL_DIR=str(model_dir),
    )
    result = subprocess.run(
        [_power_shell(), "-NoProfile", "-NonInteractive", "-File", str(harness)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        raise AssertionError(f"PowerShell writer failed: {result.stderr}")


def _run_lua(scratch, state_dir):
    # These definitions are copied verbatim from production source, as in the
    # repository's existing B0 preflight tests. Instrument io.open but delegate
    # every call to the real Lua file API.
    source = MAIN_LUA.read_text(encoding="utf-8")
    start = source.index("local function fileSizeBytes(p)")
    end = source.index("local TIMING_UNIX_OFFSET", start)
    b0 = source[start:end]
    program = f'''
PATH_SEP = {_quoted_lua(os.sep)}
OS = "Windows"
SETTINGS = {{ model = "htdemucs" }}
effectiveRunModel = function() return SETTINGS.model end
getRuntimePaths = function() return {{ runtimeState = {_quoted_lua(state_dir)} }} end
getHome = function() return "" end
SW_LOG = {{ logExecResult = function(_, _, _) end }}
debugLog = function(_) end
showMessage = function(_, _, _, _) end
DKS_WORKFLOW = dofile({_quoted_lua(WORKFLOW_LUA)})
local original_open = io.open
local opened = {{}}
io.open = function(path, mode)
    local file = original_open(path, mode)
    if path:match("%.yaml$") or path:match("%.th$") then
        opened[#opened + 1] = {{ path = path, success = file ~= nil }}
    end
    return file
end
{b0}
local state = B0_getReadyToGoState()
local selected = B0_getDefaultModelCacheDir()
local ready = verifyProcessingAssetsReady({{ workflowMode = "stems", workflowSource = "normal" }})
local function hex(value)
    return (value:gsub(".", function(c) return string.format("%02x", string.byte(c)) end))
end
io.write("STATUS=" .. tostring(state.READY_TO_GO_STATUS) .. "\\n")
io.write("SELECTED=" .. hex(selected) .. "\\n")
io.write("READY=" .. tostring(ready) .. "\\n")
for _, item in ipairs(opened) do
    io.write("OPEN=" .. hex(item.path) .. ":" .. tostring(item.success) .. "\\n")
end
'''
    harness = scratch / "reader.lua"
    harness.write_text(program, encoding="utf-8")
    result = subprocess.run([_lua(), str(harness)], capture_output=True, timeout=30)
    if result.returncode:
        raise AssertionError(f"Lua reader failed: {result.stderr.decode('utf-8', 'replace')}")
    lines = result.stdout.decode("ascii").splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("OPEN="))
    opened = []
    for line in lines:
        if line.startswith("OPEN="):
            encoded, success = line.removeprefix("OPEN=").rsplit(":", 1)
            opened.append((bytes.fromhex(encoded).decode("utf-8"), success == "true"))
    return {
        "status": values.get("STATUS"),
        "selected": bytes.fromhex(values["SELECTED"]).decode("utf-8"),
        "ready": values["READY"] == "true",
        "opened": opened,
    }


class ReadyStateUnicodeBoundary(unittest.TestCase):
    def _case(self, scratch, name, legacy_bom_crlf=False):
        model_dir = scratch / name / "models"
        state_dir = scratch / name / "state"
        model_dir.mkdir(parents=True)
        state_dir.mkdir()
        (model_dir / DESCRIPTOR).write_bytes(b"models: ['955717e8']\n")
        (model_dir / WEIGHT).write_bytes(b"w" * 1024)
        ready_file = state_dir / "ready_to_go.env"
        _run_writer(scratch, ready_file, model_dir)
        raw = ready_file.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "writer must use UTF-8 without BOM")
        self.assertTrue(raw.endswith(b"\n"), "writer must terminate the last line")
        self.assertNotIn(b"\r", raw, "writer must use LF consistently")
        if legacy_bom_crlf:
            ready_file.write_bytes(b"\xef\xbb\xbf" + raw.replace(b"\n", b"\r\n"))
        outcome = _run_lua(scratch, state_dir)
        self.assertEqual(outcome["status"], "ok")
        self.assertEqual(outcome["selected"], str(model_dir))
        self.assertTrue(outcome["ready"])
        self.assertEqual(outcome["opened"], [
            (str(model_dir / DESCRIPTOR), True),
            (str(model_dir / WEIGHT), True),
        ])
        self.assertIn(("CORE_MODEL_CACHE_DIR=" + str(model_dir) + "\n").encode("utf-8"), raw)

    def test_production_writer_to_lua_file_opens(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("STEMWERK_TEST_TMP")) as temp:
            scratch = Path(temp)
            for name in CASES:
                with self.subTest(path=name):
                    self._case(scratch, name)

    def test_lua_accepts_bom_and_crlf_from_existing_state(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("STEMWERK_TEST_TMP")) as temp:
            scratch = Path(temp)
            for name in CASES:
                with self.subTest(path=name):
                    self._case(scratch, name, legacy_bom_crlf=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
