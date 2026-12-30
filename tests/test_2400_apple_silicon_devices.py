"""Apple Silicon: MPS from the first installation, and Kit Split on every device that Setup calls ready."""
import json
import subprocess
from pathlib import Path

import pytest

from tests.test_macos_arm64_component_lifecycle import ALL_FOUR, MacArm64Fixture, setup
from tests.test_macos_arm64_main_gui_workflows import RUNTIME_SETUP, _seed_fake_runtime_and_models

ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "scripts/reaper/STEMwerk.lua").read_text(encoding="utf-8")
REAL_PROBES = setup.runtime_probes
WORKS = {name: {"cpu": True, "mps": True} for name in ("main", "viperx", "foxjoy", "drum_sources")}


def new_mac(tmp_path, monkeypatch, capsys, found):
    """No runtime yet; PyTorch answers `found` once the installation script has run."""
    mac = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys, runtime_ok=False)
    setup.save_state(mac.base, {**setup.load_state(mac.base, mac.cache, "Darwin", "arm64"), "selected": ["normal_stems"]})
    python = mac.base / ".venv/bin/python"

    def install(base, backend, emit):
        python.parent.mkdir(parents=True)
        python.write_bytes(b"fake-python")

    monkeypatch.setattr(setup, "bootstrap_macos", install)
    monkeypatch.setattr(setup, "runtime_probes", REAL_PROBES)
    monkeypatch.setattr(setup, "_ffmpeg_pair_ready", lambda base: True)
    monkeypatch.setattr(setup, "run_probe",
                        lambda *a: {"platform": "darwin-arm64", **found} if python.is_file() else {})
    return mac


def test_a_new_mac_is_offered_mps_at_once(tmp_path, monkeypatch, capsys):
    mac = new_mac(tmp_path, monkeypatch, capsys, {"mps_built": True, "mps_available": True, **WORKS})
    code, plan = mac.plan()
    assert code == 0 and plan["supported_backends"] == ["auto", "cpu", "mps"]
    assert plan["effective_backend"] == "mps" and plan["runtime_present"] is False
    assert {row["mps"] for row in plan["readiness"].values()} == {"not_installed"}
    assert plan["operations"]["runtime"]["normal_stems"]["action"] == "install"
    code, applied = mac.run("apply", "--consent", "--plan-id", plan["plan_id"], "--local-source", str(mac.source))
    assert code == 0 and applied["errors"] == {}, applied
    saved = setup.load_state(mac.base, mac.cache, "Darwin", "arm64")
    assert saved["backend"] == "mps" and set(saved["selected"]) == set(ALL_FOUR.split(","))
    assert {name: row["status"] for name, row in saved["drum_verification"].items()} == {"cpu": "ok", "mps": "ok"}


def test_a_mac_that_cannot_use_mps_after_all_asks_again_for_the_cpu(tmp_path, monkeypatch, capsys):
    cpu = {name: {"cpu": True, "mps": False} for name in WORKS}
    mac = new_mac(tmp_path, monkeypatch, capsys, {"mps_built": True, "mps_available": False, **cpu})
    code, plan = mac.plan()
    code, applied = mac.run("apply", "--consent", "--plan-id", plan["plan_id"], "--local-source", str(mac.source))
    assert code == 2 and applied["replan"] == {"cause": "plan_changed"}
    code, again = mac.plan()
    assert again["effective_backend"] == "cpu" and again["operations"]["runtime"] == {}
    code, applied = mac.run("apply", "--consent", "--plan-id", again["plan_id"], "--local-source", str(mac.source))
    assert code == 0 and applied["errors"] == {}
    receipts = setup.load_state(mac.base, mac.cache, "Darwin", "arm64")["drum_verification"]
    assert list(receipts) == ["cpu"]


def test_a_slow_check_claims_nothing(tmp_path, monkeypatch, capsys):
    MacArm64Fixture(tmp_path / "base", monkeypatch, capsys)
    monkeypatch.setattr(setup, "run_probe", lambda *a: {"probe_timeout": True})
    assert REAL_PROBES(tmp_path / "base", "Darwin", "arm64") == {"probe_timeout": True}


def test_an_intel_mac_without_a_runtime_is_not_offered_mps(tmp_path):
    assert REAL_PROBES(tmp_path, "Darwin", "x86_64") == {}


@pytest.mark.parametrize("receipts, allowed", [
    (["mps"], {"auto", "cpu", "mps"}),  # as earlier 2.4 test versions wrote it
    (["cpu", "mps"], {"auto", "cpu", "mps"}),
    (["cpu"], {"auto", "cpu"}),
    ([], set()),
])
def test_kit_split_starts_on_every_verified_device(tmp_path, receipts, allowed):
    base, models = tmp_path / "rt", tmp_path / "models"
    _seed_fake_runtime_and_models(base, models)
    (base / "state").mkdir()
    (base / "state/components.json").write_text(json.dumps({
        "schema": 1, "selected": ["normal_stems", "drum_separation"], "ambiguous": [],
        "drum_verification": {name: {"status": "ok", "source": name, "verified_backend": name} for name in receipts},
        "component_verification": {}}), encoding="utf-8")
    guard = MAIN[MAIN.index("    if isDrumKitWorkflow and compReadiness.backends then"):]
    guard = guard[:guard.index('    if (component ~= "normal_stems" and intelMacDrumsepUnsupported()')]
    code = f"""
local mod = dofile({json.dumps(str(RUNTIME_SETUP))})
mod.configure({{ OS = "macOS", ARCH = "arm64", PATH_SEP = "/", script_path = "/none/",
  debugLog = function() end,
  fileExists = function(p) local f = io.open(p, "rb") if f then f:close() end return f ~= nil end,
  getHome = function() return "/tmp" end,
  getExtStateValue = function(k) return k == "runtimeBase" and {json.dumps(str(base))} or "" end,
  isAbsolutePath = function(p) return tostring(p):sub(1, 1) == "/" end,
  getDefaultModelCacheDir = function() return {json.dumps(str(models))} end }})
local isDrumKitWorkflow = true
for _, device in ipairs({{"auto", "cpu", "mps"}}) do
  local SETTINGS, RUNTIME_DEVICES = {{device = device}}, {{}}
  local compReadiness = mod.getComponentReadiness("drum_separation")
{guard}
  if compReadiness.ready then print(device) end
end
"""
    result = subprocess.run(["lua", "-e", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert set(result.stdout.split()) == allowed
