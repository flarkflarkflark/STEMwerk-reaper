"""Offline component and provisioning contracts."""
import itertools
import sys
from pathlib import Path

import pytest

INTERNAL = Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))

import stemwerk_component_setup as setup


@pytest.mark.parametrize("chosen", tuple(itertools.product((False, True), repeat=3)))
def test_dependency_closure(chosen):
    names = ("drum_separation", "vocals_hq", "vocal_dereverb")
    selected = [name for name, enabled in zip(names, chosen) if enabled]
    plan = setup.resolve(selected, "Linux", "x86_64")
    assert tuple(plan["components"]) == ("normal_stems", *selected)
    assert ("drumsep" in plan["models"]) == chosen[0]
    assert ("vocals_hq" in plan["models"]) == (chosen[1] or chosen[2])
    assert ("dereverb" in plan["models"]) == chosen[2]
    assert len(plan["assets"]) == len(set(plan["assets"]))
    assert {"normal.fast", "normal.quality", "normal.sixstem"} <= set(plan["models"])


def test_independent_dereverb_and_intel_gate():
    plan = setup.resolve(["vocal_dereverb"], "Linux", "x86_64")
    assert "vocals_hq" not in plan["components"]
    assert set(plan["assets"]["model_bs_roformer_ep_317_sdr_12.9755.ckpt"]["owners"]) == {"vocal_dereverb"}
    with pytest.raises(ValueError):
        setup.resolve(["vocal_dereverb"], "Darwin", "x86_64")


def test_manifest_has_full_normal_preset_coverage():
    plan = setup.resolve([], "Linux", "x86_64")
    assert len(plan["assets"]) == 9
    for filename, info in plan["assets"].items():
        assert info["size"] > 0 and len(info["sha256"]) == 64
        if filename.endswith(".th"):
            assert info["sha256"].startswith(filename.split("-")[1].split(".")[0])


PLUS = ["vocals_hq", "vocal_dereverb"]
VIPERX = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
FOXJOY = "Reverb_HQ_By_FoxJoy.onnx"


def test_plan_downloads_plus_models_and_counts_the_shared_one_once(tmp_path):
    plan = setup.make_plan(PLUS, tmp_path, "Linux", "x86_64")
    assert (plan["download_bytes"], plan["local_bytes"]) == (706_113_609 + 475_703_513, 0)
    assert len(plan["assets"][VIPERX]["owners"]) == 2


def test_plan_takes_only_the_files_the_user_folder_holds(tmp_path):
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / FOXJOY).write_bytes(b"checked in full only when it is imported")
    plan = setup.make_plan(PLUS, tmp_path / "cache", "Linux", "x86_64", local_source=folder)
    assert plan["assets"][FOXJOY]["source"] == "local"
    assert plan["assets"][VIPERX]["source"] == "download"
    assert plan["local_bytes"] == 66_780_123
    assert plan["download_bytes"] == 706_113_609 - 66_780_123 + 475_703_513


def test_a_user_folder_never_replaces_models_outside_the_plus_catalog(tmp_path):
    folder = tmp_path / "mine"
    folder.mkdir()
    name = next(iter(setup.resolve(["normal_stems"], "Linux", "x86_64")["assets"]))
    (folder / name).write_bytes(b"x")
    plan = setup.make_plan(["normal_stems"], tmp_path / "cache", "Linux", "x86_64", local_source=folder)
    assert plan["assets"][name]["source"] == "download"


def _plus_fixture(monkeypatch, outcome=None):
    """Small stand-ins for the pinned Plus files, and a downloader that records its calls."""
    contents = {}
    for model_id in ("vocals_hq", "dereverb"):
        for asset in setup.MODELS[model_id]["assets"]:
            contents[asset["file"]] = asset["file"].encode()
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "missing" if not path.is_file()
                        else "ok" if path.read_bytes() == contents[entry["file"]] else "invalid")
    for model_id in ("vocals_hq", "dereverb"):
        for asset in setup.MODELS[model_id]["assets"]:
            monkeypatch.setitem(asset, "size", len(contents[asset["file"]]))
    calls = []

    def install_model(model_id, consent, *, models_dir, **_kwargs):
        calls.append(model_id)
        if outcome:
            return outcome
        for asset in setup.MODELS[model_id]["assets"]:
            target = Path(models_dir) / asset["file"]
            if not target.is_file():
                target.write_bytes(contents[asset["file"]])
        return {"status": "installed"}

    monkeypatch.setattr(setup.provision, "install_model", install_model)
    monkeypatch.setattr(setup.wheel_cache, "is_offline_env", lambda: False)
    return contents, calls


def test_both_plus_components_download_the_shared_model_once(tmp_path, monkeypatch):
    contents, calls = _plus_fixture(monkeypatch)
    cache = tmp_path / "cache"
    cache.mkdir()
    plan = setup.make_plan(PLUS, cache, "Linux", "x86_64")
    for component in PLUS:
        setup.verify_models(plan, cache, component, None, lambda _: None, set())
    assert calls == ["vocals_hq", "dereverb"]
    assert sorted(path.name for path in cache.iterdir()) == sorted(contents)
    # Valid files are reused: a second run asks for nothing.
    calls.clear()
    plan = setup.make_plan(PLUS, cache, "Linux", "x86_64")
    for component in PLUS:
        setup.verify_models(plan, cache, component, None, lambda _: None, set())
    assert calls == []


def test_files_from_the_user_folder_are_copied_and_only_the_rest_is_downloaded(tmp_path, monkeypatch):
    contents, calls = _plus_fixture(monkeypatch)
    cache, folder = tmp_path / "cache", tmp_path / "mine"
    cache.mkdir()
    folder.mkdir()
    for asset in setup.MODELS["vocals_hq"]["assets"]:
        (folder / asset["file"]).write_bytes(contents[asset["file"]])
    plan = setup.make_plan(["vocal_dereverb"], cache, "Linux", "x86_64", local_source=folder)
    owned = set()
    setup.verify_models(plan, cache, "vocal_dereverb", folder, lambda _: None, owned)
    assert calls == ["dereverb"]
    assert set(contents) <= owned | {path.name for path in cache.iterdir()}


@pytest.mark.parametrize("cause, reason", [
    ("network_error", "model_source_unavailable"),
    ("verification_failed", "model_download_invalid"),
    ("insufficient_space", "insufficient_space"),
])
def test_a_failed_download_has_a_readable_reason(tmp_path, monkeypatch, cause, reason):
    _plus_fixture(monkeypatch, outcome={"status": cause, "cause": cause})
    cache = tmp_path / "cache"
    cache.mkdir()
    plan = setup.make_plan(["vocals_hq"], cache, "Linux", "x86_64")
    with pytest.raises(ValueError, match=f"^{reason}$"):
        setup.verify_models(plan, cache, "vocals_hq", None, lambda _: None, set())


def test_offline_setup_does_not_try_to_download(tmp_path, monkeypatch):
    _, calls = _plus_fixture(monkeypatch)
    monkeypatch.setattr(setup.wheel_cache, "is_offline_env", lambda: True)
    plan = setup.make_plan(["vocals_hq"], tmp_path, "Linux", "x86_64")
    with pytest.raises(ValueError, match="model_download_offline"):
        setup.verify_models(plan, tmp_path, "vocals_hq", None, lambda _: None, set())
    assert calls == []


def test_optional_failure_does_not_affect_normal(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "missing" if entry["model"] == "dereverb" else "ok")
    plan = setup.make_plan(["vocal_dereverb"], tmp_path, "Linux", "x86_64")
    rows = setup.readiness(plan, {"main": {"cpu": True}, "viperx": {"cpu": True}, "foxjoy": {"cpu": False}})
    assert rows["normal_stems"]["cpu"] == "ready"
    assert rows["vocal_dereverb"]["cpu"] != "ready"


def test_removal_preserves_assets_shared_or_not_owned(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "ok")
    before = setup.make_plan(["vocals_hq", "vocal_dereverb"], tmp_path, "Linux", "x86_64")
    after = setup.make_plan(["vocal_dereverb"], tmp_path, "Linux", "x86_64")
    assert setup.removable(before, after, set(before["assets"])) == set()
    after = setup.make_plan(["vocals_hq"], tmp_path, "Linux", "x86_64")
    assert setup.removable(before, after, set()) == set()
    assert setup.removable(before, after, set(before["assets"])) == {"Reverb_HQ_By_FoxJoy.onnx"}


def test_legacy_shared_viperx_does_not_imply_two_selections(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "ok" if entry["model"] == "vocals_hq" else "missing")
    legacy = setup.migrate(tmp_path, "Linux", "x86_64")
    assert legacy["selected"] == ["normal_stems"]
    assert set(legacy["ambiguous"]) == {"vocals_hq", "vocal_dereverb"}


def test_local_import_checks_complete_pair_before_publishing(tmp_path, monkeypatch):
    import hashlib

    origin = tmp_path / "source"
    cache = tmp_path / "cache"
    origin.mkdir()
    good = {"file": "model.ckpt", "size": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}
    bad = {"file": "model.yaml", "size": 3, "sha256": good["sha256"]}
    monkeypatch.setitem(setup.MODELS, "vocals_hq", {"verification": ["size", "sha256"]})
    (origin / good["file"]).write_bytes(b"abc")
    (origin / bad["file"]).write_bytes(b"xyz")
    with pytest.raises(ValueError, match="local_source_invalid"):
        setup.import_local("vocals_hq", [good, bad], cache, origin)
    assert not list(cache.iterdir())
    (origin / bad["file"]).write_bytes(b"abc")
    setup.import_local("vocals_hq", [good, bad], cache, origin)
    assert sorted(p.name for p in cache.iterdir()) == [good["file"], bad["file"]]


def test_apply_optional_failure_keeps_successful_normal(tmp_path, monkeypatch):
    base, cache = tmp_path / "runtime", tmp_path / "models"
    plan = setup.resolve(["vocal_dereverb"], "Linux", "x86_64")
    monkeypatch.setattr(setup, "runtime_probes", lambda *args: {"main": {"cpu": True}})
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *args: set())
    monkeypatch.setattr(setup, "bootstrap", lambda *args: None)
    failures = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cpu", None, lambda event: None)
    assert failures == {"vocal_dereverb": "verification_failed"}
    assert setup.load_state(base, cache, "Linux", "x86_64")["selected"] == ["normal_stems"]


def test_dry_plan_neither_creates_cache_nor_runs_runtime(tmp_path):
    import json
    import subprocess

    base, cache = tmp_path / "runtime", tmp_path / "models"
    script = INTERNAL / "stemwerk_component_setup.py"
    p = subprocess.run([sys.executable, "-I", "-B", str(script), "plan", "--selected", "vocal_dereverb",
                        "--base", str(base), "--models", str(cache)], capture_output=True, text=True, check=True)
    result = json.loads(p.stdout)
    assert result["plan"]["components"] == ["normal_stems", "vocal_dereverb"]
    assert result["plan"]["download_bytes"] == 706_113_609 + 475_703_513
    assert result["plan"]["local_bytes"] == 0
    assert not base.exists() and not cache.exists()


@pytest.mark.parametrize("lang,theme,appearance", [("en", "classic", "dark"), ("nl", "ember", "light"), ("de", "reaper_native", "dark")])
def test_modular_setup_opens_and_inherits_stemwerk_preferences(lang, theme, appearance):
    import shutil
    import subprocess

    lua = shutil.which("lua")
    assert lua
    root = INTERNAL.parents[2]
    result = subprocess.run([lua, str(root / "tests/support/run_modular_setup_headless.lua"),
                             str(root), lang, theme, appearance], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_packaging_and_canonical_translation(tmp_path):
    import subprocess
    import xml.etree.ElementTree as ET

    root = INTERNAL.parents[2]
    builder = root / "tools/build_modular_setup_resources.py"
    subprocess.run([sys.executable, "-B", str(builder), "windows", "--check"], check=True)
    index = tmp_path / "index.xml"
    subprocess.run([sys.executable, "-B", str(builder), "reapack",
                    "--source-root", "http://127.0.0.1:8914", "--output", str(index)], check=True)
    sources = {entry.get("file"): entry.text for entry in ET.parse(index).findall(".//source")}
    mac = (root / "installer/macos/payload-manifest.txt").read_text()
    win = (root / "installer/windows/STEMwerk_Windows_Payload.iss").read_text()
    for name in ("stemwerk_components.json", "stemwerk_core_models.json",
                 "stemwerk_component_setup.py", "STEMwerk_Setup_Components.lua"):
        assert sources[f"../_internal/{name}"].endswith(f"/scripts/reaper/_internal/{name}")
        assert f"scripts/reaper/_internal/{name}\t_internal/{name}" in mac
        assert f"scripts\\reaper\\_internal\\{name}" in win
    assert (root / "i18n/languages.lua").read_bytes() == (root / "scripts/reaper/i18n/languages.lua").read_bytes()


def test_setup_launch_uses_single_printable_shell_argument(tmp_path):
    import json
    import os
    import re
    import subprocess
    import time

    host = (INTERNAL / "STEMwerk_Setup_Internal.lua").read_text()
    script = re.search(r"local componentLaunch = \[=\[(.*?)\]=\]", host, re.S).group(1)
    assert all(32 <= ord(char) < 127 for char in script)
    assert "'" not in script
    base = tmp_path / "runtime (clean)"
    models = tmp_path / "model data"
    job = subprocess.check_output(
        ["/bin/sh", "-c", script, "sh", str(INTERNAL / "stemwerk_component_setup.py"), str(base),
         "inspect", "--base", str(base), "--models", str(models)],
        env={**os.environ, "TMPDIR": str(tmp_path)}, text=True, timeout=5,
    )
    directory = Path(job.strip())
    for _ in range(100):
        if (directory / "done").is_file():
            break
        time.sleep(0.02)
    result = json.loads((directory / "events").read_text())
    assert (directory / "done").read_text().strip() == "0"
    assert result["plan"]["components"] == ["normal_stems"]
    assert not base.exists() and not models.exists()


def test_rocm_failure_never_dispatches_cpu(tmp_path, monkeypatch):
    base, cache = tmp_path / "runtime", tmp_path / "cache"
    plan = setup.resolve(["drum_separation"], "Linux", "x86_64")
    monkeypatch.setattr(setup, "detected_amd", lambda: [{"pci": "0000:03:00.0", "device": "0x7550"}])
    with pytest.raises(ValueError, match="backend_unverified"):
        setup.apply_selection(base, cache, plan, "Linux", "x86_64", "rocm", None, lambda event: None)

    monkeypatch.setattr(setup, "detected_amd", lambda: [{
        "pci": "0000:03:00.0", "device": "0x7550", "arch": "gfx1201", "simd_count": 112,
    }])
    monkeypatch.setattr(setup, "runtime_probes", lambda *args: {"main": {"cpu": True}})
    monkeypatch.setattr(setup, "asset_status", lambda *args: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *args: set())
    calls = []

    def failed_bootstrap(_, __, mode, backend):
        calls.append((mode, backend))
        raise ValueError("runtime_provision_failed")

    monkeypatch.setattr(setup, "bootstrap", failed_bootstrap)
    result = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "rocm", None, lambda event: None)
    assert calls == [("component-main", "rocm")]
    assert result == {"normal_stems": "runtime_provision_failed"}


def test_valid_bundled_model_has_no_network_cost_or_fetch(tmp_path, monkeypatch):
    import hashlib

    bundle, cache = tmp_path / "bundle", tmp_path / "models"
    bundle.mkdir()
    (bundle / "small.th").write_bytes(b"abc")
    asset = {"file": "small.th", "size": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}
    monkeypatch.setitem(setup.MODELS, "normal.fast", {"verification": ["size", "sha256"], "assets": [asset]})
    monkeypatch.setattr(setup, "bundled_models", lambda model: bundle)
    monkeypatch.setattr(setup.provision, "install_model",
                        lambda *args, **kwargs: pytest.fail("bundled file must not trigger a network fetch"))
    plan = setup.make_plan([], cache, "Linux", "x86_64")
    assert plan["assets"]["small.th"]["source"] == "bundled"
    assert plan["download_bytes"] == 475_703_513 - 84_141_911 - 21
    owned = set()
    setup.verify_models({"models": {"normal.fast": ["normal_stems"]}}, cache, "normal_stems", None,
                        lambda event: None, owned)
    assert owned == {"small.th"} and (cache / "small.th").read_bytes() == b"abc"


def test_apply_removal_keeps_shared_viperx_and_reclaims_foxjoy(tmp_path, monkeypatch):
    base, cache = tmp_path / "runtime", tmp_path / "models"
    (base / "state").mkdir(parents=True)
    cache.mkdir()
    both = setup.resolve(["vocals_hq", "vocal_dereverb"], "Linux", "x86_64")
    extras = [name for name, asset in both["assets"].items() if "vocals_hq" in asset["owners"] or
              "vocal_dereverb" in asset["owners"]]
    for filename in extras:
        (cache / filename).write_bytes(b"fixture")
    setup.save_state(base, {"schema": 1, "selected": both["components"], "owned": extras, "ambiguous": []})
    monkeypatch.setattr(setup, "runtime_probes", lambda *args: {
        "main": {"cpu": True}, "viperx": {"cpu": True}, "foxjoy": {"cpu": True}})
    monkeypatch.setattr(setup, "asset_status", lambda *args: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *args: None)
    plan = setup.resolve(["vocals_hq"], "Linux", "x86_64")
    assert setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cpu", None, lambda event: None) == {}
    assert sorted(p.name for p in cache.iterdir()) == sorted(set(extras) - {"Reverb_HQ_By_FoxJoy.onnx"})
    assert setup.load_state(base, cache, "Linux", "x86_64")["selected"] == ["normal_stems", "vocals_hq"]


def test_clean_install_inspect_reports_not_installed_and_stage_events(tmp_path):
    import json
    import subprocess

    base, cache = tmp_path / "clean-runtime", tmp_path / "clean-models"
    script = INTERNAL / "stemwerk_component_setup.py"
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(script), "inspect",
         "--base", str(base), "--models", str(cache), "--progress-events"],
        capture_output=True, text=True, check=True,
    )
    events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    stages = [ev["stage"] for ev in events if ev.get("event") == "stage"]
    assert stages == ["hardware_detect", "runtime_check", "model_check"]
    result = events[-1]
    assert result["event"] == "result" and result["ok"] is True
    assert result["runtime_present"] is False
    assert result["readiness"]["normal_stems"]["cpu"] == "not_installed"
    assert result["readiness"]["normal_stems"]["rocm"] in {"not_installed", "unsupported"}
    assert not base.exists() and not cache.exists()


def test_gpu_labelling_and_physical_rocm_qualification(monkeypatch):
    # RX 9070 (0x7550, gfx1201, 112 SIMDs) -> label "RX 9070", qualified unless gfx override set.
    rx9070 = {
        "pci": "0000:03:00.0", "device": "0x7550", "family": "Navi 48",
        "arch": "gfx1201", "marketing_name": "AMD Radeon RX 9070", "simd_count": 112,
    }
    rx9070xt = {
        "pci": "0000:03:00.0", "device": "0x7550", "family": "Navi 48",
        "arch": "gfx1201", "marketing_name": "AMD Radeon RX 9070 XT", "simd_count": 128,
    }
    igpu_780m = {
        "pci": "0000:69:00.0", "device": "0x15bf", "family": "Phoenix",
        "arch": "gfx1103", "marketing_name": "AMD Radeon 780M Graphics", "simd_count": 24,
    }
    rx9070_gre = {
        "pci": "0000:03:00.0", "device": "0x7550", "family": "Navi 48",
        "arch": "gfx1201", "simd_count": 96,
    }
    navi48_unknown = {
        "pci": "0000:03:00.0", "device": "0x7550", "family": "Navi 48",
    }
    assert setup._short_amd_label("0x7550", "AMD Radeon RX 9070", 112) == "RX 9070"
    assert setup._short_amd_label("0x7550", "", 112) == "RX 9070"
    assert setup._short_amd_label("0x7550", "AMD Radeon RX 9070 XT", 128) == "RX 9070 XT"
    assert setup._short_amd_label("0x7550", "", 128) == "RX 9070 XT"
    assert setup._short_amd_label("0x7550", "", 96) == "RX 9070 GRE"
    assert setup._short_amd_label("0x7550", "", None) == "AMD Navi 48"
    assert setup._short_amd_label("0x15bf", "AMD Radeon 780M Graphics", 24) == "Radeon 780M"

    assert setup.is_rocm_qualified_adapter(rx9070, {}) is True
    assert setup.is_rocm_qualified_adapter({"device": "0x7550", "arch": "gfx1201", "simd_count": 112}, {}) is True
    assert setup.is_rocm_qualified_adapter(rx9070, {"HSA_OVERRIDE_GFX_VERSION": "12.0.1"}) is False
    assert setup.is_rocm_qualified_adapter(rx9070xt, {}) is False
    assert setup.is_rocm_qualified_adapter(rx9070_gre, {}) is False
    assert setup.is_rocm_qualified_adapter(navi48_unknown, {}) is False
    assert setup.is_rocm_qualified_adapter(igpu_780m, {}) is False

    assert setup.supported_backends_for_host("Linux", [rx9070, igpu_780m], {}) == ["auto", "cpu", "rocm"]
    assert setup.recommended_backend_for_host("Linux", [rx9070, igpu_780m], {}) == "rocm"
    assert setup.resolve_backend("auto", "Linux", [rx9070, igpu_780m], {}) == "rocm"

    assert setup.supported_backends_for_host("Linux", [igpu_780m], {}) == ["auto", "cpu"]
    assert setup.recommended_backend_for_host("Linux", [igpu_780m], {}) == "cpu"
    assert setup.resolve_backend("auto", "Linux", [igpu_780m], {}) == "cpu"


def test_auto_backend_apply_resolves_qualified_rocm_and_fails_closed(tmp_path, monkeypatch):
    base, cache = tmp_path / "runtime", tmp_path / "cache"
    monkeypatch.setattr(setup, "detected_amd", lambda: [{
        "pci": "0000:03:00.0", "device": "0x7550", "arch": "gfx1201",
        "marketing_name": "AMD Radeon RX 9070", "label": "RX 9070", "rocm_qualified": True,
    }])
    monkeypatch.setattr(setup, "runtime_probes", lambda *args: {"main": {"cpu": True, "rocm": False}})
    monkeypatch.setattr(setup, "asset_status", lambda *args: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *args: None)
    calls = []

    def record_bootstrap(_, __, mode, backend):
        calls.append((mode, backend))
        raise ValueError("runtime_provision_failed")

    monkeypatch.setattr(setup, "bootstrap", record_bootstrap)
    plan = setup.resolve([], "Linux", "x86_64")
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "auto", None, lambda ev: None)
    assert calls == [("component-main", "rocm")]
    assert errors == {"normal_stems": "runtime_provision_failed"}


@pytest.mark.parametrize("scenario", ["cpu_only", "other_navi48", "installed_ready", "timeout"])
def test_modular_setup_scenarios_headless(scenario):
    import shutil
    import subprocess

    lua = shutil.which("lua")
    assert lua
    root = INTERNAL.parents[2]
    result = subprocess.run(
        [lua, str(root / "tests/support/run_modular_setup_headless.lua"),
         str(root), "nl", "classic", "dark", "", scenario],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_all_setup_and_theme_translations_complete_in_en_nl_de():
    import subprocess

    lua = shutil_which_lua()
    root = INTERNAL.parents[2]
    check_script = """
local langs = dofile(arg[1])
local required_langs = {"en", "nl", "de"}
for _, code in ipairs(required_langs) do
    assert(type(langs[code]) == "table", "missing language table: " .. code)
end
local count = 0
for key, en_val in pairs(langs.en) do
    if key:match("^components_") or key:match("^theme_") then
        count = count + 1
        local humanized = key:gsub("_", " ")
        for _, code in ipairs(required_langs) do
            local v = langs[code][key]
            assert(type(v) == "string" and v ~= "", code .. " missing key " .. key)
            assert(v ~= key and v ~= humanized, code .. " exposed raw/humanized key " .. key .. " -> " .. tostring(v))
        end
    end
end
assert(langs.en.theme_reaper_native == "REAPER Native")
assert(langs.nl.theme_reaper_native == "REAPER Native")
assert(langs.de.theme_reaper_native == "REAPER Native")
assert(count >= 90, "expected full component + theme translation set, got " .. tostring(count))
"""
    subprocess.run([lua, "-", str(root / "i18n/languages.lua")], input=check_script, text=True, check=True)


def shutil_which_lua():
    import shutil
    lua = shutil.which("lua")
    assert lua
    return lua


def test_component_launch_wrapper_writes_pid_events_errors_and_done(tmp_path):
    import json
    import os
    import re
    import subprocess
    import time

    internal_lua = (INTERNAL / "STEMwerk_Setup_Internal.lua").read_text(encoding="utf-8")
    match = re.search(r"local componentLaunch = \[=\[(.*?)\]=\]", internal_lua)
    assert match, "componentLaunch definition not found"
    script = match.group(1)
    assert "'" not in script and "\n" not in script and "\r" not in script
    assert all(32 <= ord(ch) <= 126 for ch in script)

    term_match = re.search(r"local componentTerminateOwned = \[=\[(.*?)\]=\]", internal_lua)
    assert term_match, "componentTerminateOwned definition not found"
    term_script = term_match.group(1)
    assert "'" not in term_script and "\n" not in term_script and "\r" not in term_script
    assert all(32 <= ord(ch) <= 126 for ch in term_script)
    assert "APPLY_STALL_TIMEOUT_S" not in internal_lua

    base = tmp_path / "empty_runtime"
    models = tmp_path / "empty_models"
    tmp_run = tmp_path / "tmp"
    tmp_run.mkdir()
    tool = str(INTERNAL / "stemwerk_component_setup.py")

    env = dict(os.environ, TMPDIR=str(tmp_run), PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        ["/bin/sh", "-c", script, "sh", tool, str(base), "inspect",
         "--base", str(base), "--models", str(models), "--backend", "auto", "--progress-events"],
        env=env, capture_output=True, text=True, check=True,
    )
    job_dir = Path(proc.stdout.strip())
    assert job_dir.is_dir() and job_dir.parent == tmp_run
    assert (job_dir / "pid").read_text(encoding="utf-8").strip().isdigit()
    assert (job_dir / "guard").exists()

    deadline = time.monotonic() + 10.0
    while not (job_dir / "done").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (job_dir / "done").read_text(encoding="utf-8").strip() == "0"
    assert (job_dir / "errors").exists()

    # Owned-PID guard must never signal an unrelated PID (e.g. current pytest process).
    unrelated_dir = tmp_run / "unrelated_guard_test"
    unrelated_dir.mkdir()
    (unrelated_dir / "guard").write_text("", encoding="utf-8")
    subprocess.run(
        ["/bin/sh", "-c", term_script, "sh", str(os.getpid()), str(unrelated_dir)],
        check=True,
    )

    events = [json.loads(line) for line in (job_dir / "events").read_text(encoding="utf-8").splitlines() if line.strip()]
    stages = [e["stage"] for e in events if e.get("event") == "stage"]
    assert stages == ["hardware_detect", "runtime_check", "model_check"]
    results = [e for e in events if e.get("event") == "result"]
    assert len(results) == 1 and results[0]["ok"] is True
    assert results[0]["readiness"]["normal_stems"]["cpu"] == "not_installed"
