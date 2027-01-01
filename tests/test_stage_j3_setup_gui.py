"""Focused contracts for the Stage J3 Setup presentation."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))

import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wheel_cache


def test_cache_consumption_requires_a_pip_report_with_a_preexisting_wheel(tmp_path):
    existing = tmp_path / "old wheel.whl"
    acquired = tmp_path / "new.whl"
    outside = tmp_path.parent / existing.name
    report = {"install": [
        {"download_info": {"url": existing.as_uri()}},
        {"download_info": {"url": existing.as_uri()}},
        {"download_info": {"url": acquired.as_uri()}},
        {"download_info": {"url": outside.as_uri()}},
        {"download_info": {"url": "https://example.invalid/old%20wheel.whl"}},
        {},
    ]}
    assert wheel_cache.reused_wheel_count(report, {existing: 123}) == 1
    assert wheel_cache.reused_wheel_count({"install": []}, {existing: 123}) == 0


@pytest.mark.parametrize(("contract", "script"), [
    ("minimum readable geometry", '''
        local w, h = model.minimumClient(4)
        assert(w < 900 and model.windowScale(w, h, 4) == 1)
        local compact = model.windowScale(700, 470, 4)
        assert(compact < 1 and compact >= 0.8)
        local larger = model.windowScale(w * 1.5, h * 1.5, 4)
        assert(larger > 1 and larger < 1.5)
        assert(model.windowScale(w / 2, h / 2, 4) == model.GEOMETRY.minScale)
        assert(model.FONT.caption >= 12)
    '''),
    ("backend and asset states", '''
        local row = {cpu = "models_missing", rocm = "unsupported"}
        assert(model.backendClass(nil, "cpu") == "unknown")
        assert(model.backendClass(row, "rocm") == "unsupported")
        assert(model.backendClass(row, "cpu") == "models_missing")
        row.invalid = {"damaged"}
        assert(model.backendClass(row, "cpu") == "models_invalid")
        row.cpu = "runtime_unverified"
        assert(model.backendClass(row, "cpu") == "unverified")
        row.verification_failed = "cpu"
        assert(model.backendClass(row, "cpu") == "verification_failed")
        assert(model.backendClass({cpu = "not_installed"}, "cpu") == "not_installed")
    '''),
    ("selection independent of installation", '''
        local view = {readiness = {vocals_hq = {cpu = "ready", models_ready = true}},
                      state = {selected = {"normal_stems"}}}
        local optional = model.componentVerdict(view, "vocals_hq", false, "cpu")
        assert(optional.action == nil and not optional.installed and optional.class == "assets_available")
        assert(model.componentVerdict(view, "vocals_hq", true, "cpu").action == "verify")
        view.readiness.vocals_hq = {cpu = "runtime_unverified", models_verified = 0}
        assert(model.componentVerdict(view, "vocals_hq", false, "cpu").class == "not_installed")
        view.readiness.vocals_hq = {cpu = "ready", models_ready = true}
        assert(model.componentVerdict(view, "normal_stems", true, "cpu").class == "unknown")
        view.state.selected[2] = "vocals_hq"
        assert(model.componentVerdict(view, "vocals_hq", false, "cpu").action == "remove")
        assert(model.componentVerdict(view, "vocals_hq", true, "cpu").action == "keep")
    '''),
    ("acquisition storage and compatible cache inventory", '''
        local rows = {}
        for _, row in ipairs(model.planRows({plan = {download_bytes = 100},
            storage_estimate = {cached_wheel_bytes = 50, model_storage_delta_bytes = 100,
                                runtime_needed = true, runtime_download_unknown = true}})) do
            rows[row.id] = row
        end
        assert(rows.wheels_cached.group == "reuse" and rows.wheels_cached.value == 50)
        assert(rows.download_models.value == 100 and rows.installed_models.value == 100)
        assert(not rows.download_runtime.known and not rows.installed_runtime.known
            and not rows.peak_runtime.known)
    '''),
    ("active phases and truthful measurement", '''
        local s = model.progressState({stage = "model_download", bytes = 40, total = 100})
        assert(s.counter.kind == "bytes" and s.fraction == 0.4)
        assert(model.progressState({stage = "model_download", bytes = 100, total = 100}).fraction < 1)
        assert(not model.progressState({stage = "verify", bytes = 100, total = 100}).determinate)
        assert(not model.progressState({stage = "runtime_install", percent = 75}).determinate)
        assert(model.progressState({stage = "resolve"}).phase == "resolving")
        assert(model.progressState({stage = "finalize"}).phase == "finalizing")
    '''),
    ("deduplication and UTF-8 token wrapping", '''
        local log = model.newLog(3)
        model.logStartRun(log, "Apply")
        assert(model.logPush(log, "info", "A"))
        assert(not model.logPush(log, "info", "A"))
        assert(log.lines[2].repeats == 2)
        model.logStartRun(log, "Apply")
        assert(model.logPush(log, "info", "A"))
        assert(#log.lines == 3)
        local token = "üé漢🙂Straße"
        local lines = model.wrapText(token, 3, utf8.len)
        assert(table.concat(lines) == token)
        for _, line in ipairs(lines) do assert(utf8.len(line) <= 3) end
    '''),
])
def test_setup_presentation_contract(contract, script):
    lua = shutil.which("lua")
    assert lua, "Stage J3 native Lua is required"
    subprocess.run(
        [lua, "-", str(INTERNAL / "STEMwerk_Setup_Model.lua")],
        input="local model = dofile(arg[1])\n" + script, text=True, check=True,
    )


@pytest.mark.parametrize("language", ["en", "nl", "de"])
def test_fresh_platform_setup_requires_integrated_consent(language):
    lua = shutil.which("lua")
    assert lua, "Stage J3 native Lua is required"
    subprocess.run([
        lua, str(ROOT / "tests/support/run_modular_setup_headless.lua"),
        str(ROOT), language, "reaper_native", "light", "", "platform_fresh",
    ], check=True)


def test_repair_does_not_credit_quarantined_bytes_as_free_space(tmp_path, monkeypatch):
    cache = tmp_path / "models"
    cache.mkdir()
    resources = setup.resolve(["normal_stems"], "Linux", "x86_64")
    name = next(iter(resources["assets"]))
    (cache / name).write_bytes(b"corrupt")
    monkeypatch.setattr(setup, "asset_status", lambda path, entry: "invalid" if path.is_file() else "missing")

    plan = setup.make_plan(["normal_stems"], cache, "Linux", "x86_64")
    estimates = setup.compute_storage_estimate(tmp_path, plan, {"normal_stems": {"cpu": "models_missing"}}, {
        "cached_bytes": 500, "torch_cached_bytes": 500,
    }, "cpu")

    assert estimates["model_storage_delta_bytes"] == plan["model_bytes"]
    assert estimates["model_download_bytes"] == plan["model_bytes"]
    assert estimates["peak_temp_bytes"] == plan["model_bytes"]


def test_real_inspect_and_plan_keep_absent_managed_paths_absent(tmp_path):
    base, models = tmp_path / "runtime", tmp_path / "models"
    tool = INTERNAL / "stemwerk_component_setup.py"
    for action in ("inspect", "plan"):
        process = subprocess.run(
            [sys.executable, "-I", "-B", str(tool), action, "--base", str(base),
             "--models", str(models), "--selected", "normal_stems,vocal_dereverb",
             "--backend", "cpu", "--progress-events"],
            capture_output=True, text=True, check=True,
        )
        result = json.loads(process.stdout.splitlines()[-1])
        assert result["event"] == "result" and result["ok"]
        assert result["readiness"]["normal_stems"]["cpu"] == "not_installed"
        assert result["plan"]["components"][0] == "normal_stems"
        assert ("vocal_dereverb" in result["plan"]["components"]) == (action == "plan")
        assert "vocals_hq" not in result["plan"]["components"]
        assert not base.exists() and not models.exists()


def test_mandatory_failure_is_recorded_before_stopping_optional_verification(tmp_path, monkeypatch):
    base, cache = tmp_path / "runtime", tmp_path / "models"
    cache.mkdir()
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "runtime_probes", lambda base, system: {})

    def fail_normal(plan, cache, component, source, emit, owned, approved):
        assert component == "normal_stems"
        raise ValueError("verification_failed")

    monkeypatch.setattr(setup, "verify_models", fail_normal)
    plan = setup.make_plan(["drum_separation"], cache, "Linux", "x86_64")
    errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", "cpu", None, lambda event: None)
    assert errors == {"normal_stems": "verification_failed"}
    state = setup.load_state(base, cache, "Linux", "x86_64")
    assert state["component_verification"]["normal_stems"] == {
        "status": "failed", "backend": "cpu", "reason": "verification_failed",
    }
    assert "drum_separation" not in state["selected"]


@pytest.mark.parametrize("scenario", [
    "apply_success", "apply_contradiction", "apply_stale", "apply_refresh_failed", "apply_refresh_timeout",
    "apply_provisioning_failed", "apply_partial",
])
def test_setup_apply_outcome_reconciles_with_readiness(scenario):
    subprocess.run([
        "lua", str(ROOT / "tests/support/run_modular_setup_headless.lua"),
        str(ROOT), "en", "classic", "dark", "", scenario,
    ], check=True)


def test_support_zip_replaces_timing_member(tmp_path):
    import zipfile

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    timing = bundle / "support_bundle_timings.txt"
    timing.write_text("finished timings\n")
    archive = tmp_path / "bundle.zip"
    member = "bundle/support_bundle_timings.txt"
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.writestr(member, "old timings\n")
        zip_file.writestr("bundle/diagnostics.txt", "diagnostics survive\n")

    source = (INTERNAL.parent / "STEMwerk_Save_Support_Bundle.lua").read_text()
    helper = source[source.index("local function updateZipTimingFile("):
                    source.index("local function classifyFileForBundle(")]
    harness = tmp_path / "timing.lua"
    harness.write_text(r'''
local function trim(s) return s end
local function fileExists(path)
    local file = io.open(path, "rb")
    if file then file:close(); return true end
end
local function joinPath(parent, name) return parent .. "/" .. name end
local function writeFile(path, data, mode)
    local file = assert(io.open(path, mode))
    file:write(data)
    return file:close()
end
local function execCommand(executable, args)
    local function quote(s) return "'" .. s:gsub("'", "'\\''") .. "'" end
    local command = quote(executable)
    for _, value in ipairs(args) do command = command .. " " .. quote(value) end
    local ok, _, code = os.execute(command)
    return ok and 0 or code, ""
end
''' + helper + "\nassert(updateZipTimingFile(arg[1], arg[2], arg[3], arg[4]))\n")
    subprocess.run(["lua", str(harness), str(archive), str(bundle), str(timing), sys.executable],
                   check=True)
    with zipfile.ZipFile(archive) as zip_file:
        assert zip_file.testzip() is None
        assert zip_file.namelist().count(member) == 1
        assert zip_file.read(member) == timing.read_bytes()
        assert zip_file.read("bundle/diagnostics.txt") == b"diagnostics survive\n"
