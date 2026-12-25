"""Regression tests for main GUI workflow visibility on Apple Silicon macOS."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_SETUP = ROOT / "scripts/reaper/_internal/STEMwerk_Runtime_Setup.lua"
MAIN_LUA = ROOT / "scripts/reaper/STEMwerk.lua"


def _run_readiness_lua(runtime_base: Path, model_dir: Path, os_name: str, arch: str, state_obj=None):
    (runtime_base / "state").mkdir(parents=True, exist_ok=True)
    # Written before the drive is dropped: a path without one points at this process's drive.
    if state_obj is not None:
        (runtime_base / "state/components.json").write_text(json.dumps(state_obj), encoding="utf-8")
    cwd = None
    if os.name == "nt":
        # A simulated macOS host only accepts POSIX absolute paths. Dropping the
        # drive keeps them valid on this host as long as cwd is on that drive.
        cwd = runtime_base.anchor
        runtime_base, model_dir = (Path(p.as_posix()[len(p.drive):]) for p in (runtime_base, model_dir))
    lua_code = f"""
local mod = dofile({json.dumps(str(RUNTIME_SETUP))})
mod.configure({{
  OS = {json.dumps(os_name)},
  ARCH = {json.dumps(arch)},
  PATH_SEP = "/",
  script_path = {json.dumps(str(ROOT / "scripts/reaper"))} .. "/",
  debugLog = function() end,
  logExecResult = function() end,
  fileExists = function(p)
    local f = io.open(p, "rb")
    if f then f:close(); return true end
    return false
  end,
  getHome = function() return "/tmp" end,
  getExtStateValue = function(k)
    if k == "runtimeBase" then return {json.dumps(runtime_base.as_posix())} end
    return ""
  end,
  setExtStateValue = function() end,
  isAbsolutePath = function(p) return tostring(p):sub(1,1) == "/" end,
  quoteArg = function(s) return "'" .. tostring(s) .. "'" end,
  execProcess = function() return -1, "" end,
  canRunPython = function() return true end,
  canRunFfmpeg = function() return true end,
  findPython = function() return "" end,
  findSeparatorScript = function() return "" end,
  setPythonPath = function() end,
  setSeparatorScript = function() end,
  getDefaultModelCacheDir = function() return "/nonexistent/prod/models" end,
}})
for _, cid in ipairs({{"normal_stems","drum_separation","vocals_hq","vocal_dereverb"}}) do
  local r = mod.getComponentReadiness(cid)
  print(cid .. "|" .. tostring(r.ready) .. "|" .. tostring(r.reason))
end
"""
    env = {**os.environ, "AUDIO_SEPARATOR_MODEL_DIR": model_dir.as_posix()}
    res = subprocess.run(["lua", "-e", lua_code], capture_output=True, text=True, env=env, cwd=cwd)
    assert res.returncode == 0, res.stderr
    out = {}
    for line in res.stdout.strip().splitlines():
        cid, ready, reason = line.split("|", 2)
        out[cid] = (ready == "true", reason)
    return out


def _seed_fake_runtime_and_models(base: Path, model_dir: Path):
    py = base / ".venv/bin/python"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_bytes(b"py")
    model_dir.mkdir(parents=True, exist_ok=True)
    sizes = {
        "htdemucs.yaml": 21, "955717e8-8726e21a.th": 84141911,
        "htdemucs_ft.yaml": 149, "f7e0c4bc-ba3fe64a.th": 84141271,
        "d12395a8-e57c48e6.th": 84141271, "92cfc3b6-ef3bcb9c.th": 84141271,
        "04573f0d-f3cf25b2.th": 84141271, "htdemucs_6s.yaml": 21,
        "5c90dfd2-34c22ccb.th": 54996327,
        "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt": 437652699,
        "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml": 2417,
        "model_bs_roformer_ep_317_sdr_12.9755.ckpt": 639331213,
        "model_bs_roformer_ep_317_sdr_12.9755.yaml": 2273,
        "Reverb_HQ_By_FoxJoy.onnx": 66780123,
    }
    for name, sz in sizes.items():
        if name.endswith(".yaml"):
            header = b"model: test\n"
        elif name.endswith(".onnx"):
            header = b"\x08\x07\x12\x07pytorch"
        else:
            header = b"PK\x03\x04\x00\x00\x00\x00"
        with (model_dir / name).open("wb") as f:
            f.write(header)
            f.truncate(sz)


def test_stemwerk_lua_passes_arch_to_runtime_setup():
    src = MAIN_LUA.read_text(encoding="utf-8")
    assert "SW_SETUP.configure({\n    OS = OS,\n    ARCH = ARCH," in src


def test_apple_silicon_all_four_components_ready_with_env_model_dir(tmp_path):
    base = tmp_path / "rt"
    models = tmp_path / "models"
    _seed_fake_runtime_and_models(base, models)
    state = {
        "schema": 1,
        "selected": ["drum_separation", "normal_stems", "vocal_dereverb", "vocals_hq"],
        "ambiguous": [],
        "drum_verification": {"mps": {"status": "ok", "source": "mps", "verified_backend": "mps"}},
        "component_verification": {
            c: {"status": "ok", "backend": "mps"}
            for c in ("normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb")
        },
    }
    res = _run_readiness_lua(base, models, "macOS", "arm64", state)
    assert res == {
        "normal_stems": (True, "ready"),
        "drum_separation": (True, "ready"),
        "vocals_hq": (True, "ready"),
        "vocal_dereverb": (True, "ready"),
    }


def test_apple_silicon_unselected_or_unverified_components_stay_unavailable(tmp_path):
    base = tmp_path / "rt"
    models = tmp_path / "models"
    _seed_fake_runtime_and_models(base, models)
    state = {
        "schema": 1,
        "selected": ["normal_stems", "drum_separation"],
        "ambiguous": [],
        "drum_verification": {},
        "component_verification": {"normal_stems": {"status": "ok", "backend": "mps"}},
    }
    res = _run_readiness_lua(base, models, "macOS", "arm64", state)
    assert res["normal_stems"] == (True, "ready")
    assert res["drum_separation"] == (False, "runtime_unverified")
    assert res["vocals_hq"] == (False, "component_not_selected")
    assert res["vocal_dereverb"] == (False, "component_not_selected")


def test_intel_macos_does_not_treat_unified_venv_as_drumsep(tmp_path):
    base = tmp_path / "rt"
    models = tmp_path / "models"
    _seed_fake_runtime_and_models(base, models)
    state = {
        "schema": 1,
        "selected": ["normal_stems", "drum_separation"],
        "ambiguous": [],
        "drum_verification": {"mps": {"status": "ok", "source": "mps", "verified_backend": "mps"}},
    }
    res = _run_readiness_lua(base, models, "macOS", "x86_64", state)
    assert res["normal_stems"] == (True, "ready")
    assert res["drum_separation"][0] is False
