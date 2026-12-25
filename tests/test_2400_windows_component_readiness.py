"""Windows optional workflow readiness when no components.json exists (2.3.x installs)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

SETUP = Path(__file__).resolve().parents[1] / "scripts" / "reaper" / "_internal" / "STEMwerk_Runtime_Setup.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua")

pytestmark = pytest.mark.skipif(LUA is None, reason="Lua interpreter unavailable")

DRUM = {"aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt": (437652699, b"PK\x03\x04"),
        "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml": (2417, b"audio:\n")}

PROBE = r"""
local setup = dofile(arg[1])
local base, models = arg[2], arg[3]
-- The DirectML venv path ends in a literal "Scripts\python.exe"; map it for other hosts.
local function fileExists(path)
    local f = io.open((path:gsub("\\", package.config:sub(1, 1))), "rb")
    if f then f:close(); return true end
    return false
end
setup.configure({ OS = "Windows", PATH_SEP = package.config:sub(1, 1), fileExists = fileExists,
    getDefaultModelCacheDir = function() return models end, getPythonPath = function() return "" end })
setup.getRuntimePaths = function() return { base = base, runtimeState = base .. package.config:sub(1, 1) .. "state" } end
for _, component in ipairs({ "drum_separation", "vocals_hq", "vocal_dereverb" }) do
    setup.invalidateComponentReadinessCache()
    local r = setup.getComponentReadiness(component)
    print(component .. "=" .. tostring(r.ready) .. ":" .. tostring(r.reason))
end
"""


def legacy_install(tmp_path: Path, *, drum_venv: bool, drum_models: bool) -> tuple[Path, Path]:
    base = tmp_path / "STEMwerk"
    models = base / "models"
    models.mkdir(parents=True)
    (base / "state").mkdir()
    (base / "state" / "bootstrap.env").write_text("STATUS=ok\nPYTHON_PATH=python.exe\n")
    main_python = base / ".venv" / "Scripts" / "python.exe"
    main_python.parent.mkdir(parents=True)
    main_python.write_bytes(b"MZ")
    if drum_venv:
        python = base / ".venv-drumsep-directml" / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"MZ")
    if drum_models:
        for name, (size, head) in DRUM.items():
            with open(models / name, "wb") as handle:
                handle.write(head)
                handle.truncate(size)
    return base, models


def readiness(base: Path, models: Path) -> dict[str, str]:
    result = subprocess.run([LUA, "-", str(SETUP), str(base), str(models)], input=PROBE,
                            capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return dict(line.split("=", 1) for line in result.stdout.split())


def test_working_legacy_drumsep_stays_available_and_plus_is_not_assumed(tmp_path):
    state = readiness(*legacy_install(tmp_path, drum_venv=True, drum_models=True))
    assert state == {"drum_separation": "true:ready", "vocals_hq": "false:models_missing",
                     "vocal_dereverb": "false:models_missing"}


@pytest.mark.parametrize("venv,models,reason", [(False, True, "runtime_missing"), (True, False, "models_missing")])
def test_incomplete_legacy_drumsep_is_not_reported_ready(tmp_path, venv, models, reason):
    state = readiness(*legacy_install(tmp_path, drum_venv=venv, drum_models=models))
    assert state["drum_separation"] == f"false:{reason}"
