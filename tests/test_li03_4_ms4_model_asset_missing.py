"""Behavioral contracts for the L6 stage-preflight reason `model_asset_missing`.

Runtime contract §5 (row "Model deleted after Setup"): immediately before model load the
worker checks the stage's own asset list (existence and size only, no re-hash). A required
model asset that is absent at that moment fails with `model_asset_missing:<model>:<file>`,
mapped to "Run Setup Repair"; readiness does not survive the missing file and nothing is
downloaded or substituted.

`<model>` is the model registry identity, the same namespace `component_dependency_missing`
uses: every identity asserted here is derived from the registry itself
(`stemwerk_components.json` plus `stemwerk_core_models.json` and `stemwerk_model_catalog.py`),
so the reason cannot report an invented identity. The machine-readable code stays
language-independent; only its user-visible presentation is localized, through the i18n key
read with `T()`.

The FoxJoy half of this file is read-only coverage: model-directory verification must work
against a read-only directory without creating, writing or removing anything. No loader code
is changed by this slice, so these tests exercise the existing read-only verification together
with the preflight that reports it. Unowned files in the model directory are ignored by
readiness and never deleted.
"""

import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.i18n.test_languages import extract_language_block, extract_string_value
from tests.test_b0_model_preflight import LUA, ROOT, _b0_source

INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
CAT_PATH = INTERNAL / "stemwerk_model_catalog.py"
CORE_MODELS_PATH = INTERNAL / "stemwerk_core_models.json"
COMPONENTS_PATH = INTERNAL / "stemwerk_components.json"
SETUP_INTERNAL = INTERNAL / "STEMwerk_Setup_Internal.lua"
I18N_MODULE = INTERNAL / "STEMwerk_I18N.lua"
LANG_FILES = (ROOT / "i18n" / "languages.lua", INTERNAL.parent / "i18n" / "languages.lua")
I18N_MODULE_PATH = "scripts/reaper/_internal/STEMwerk_I18N.lua"


def _s(value) -> str:
    """Quote a value for the Lua harness without escaping the non-ASCII text under test."""
    return json.dumps(value, ensure_ascii=False)


REASON_CODE = "model_asset_missing"
REASON_KEY = "components_" + REASON_CODE

FOXJOY_FILE = "Reverb_HQ_By_FoxJoy.onnx"
FAST_WEIGHT = "955717e8-8726e21a.th"
FAST_DESCRIPTOR = "htdemucs.yaml"
DIRECT_CKPT = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"
UNOWNED_FILE = "download_checks.json"

RUN_MODEL = "htdemucs"
QUALITY_MODEL = "htdemucs_ft"
SIXSTEM_MODEL = "htdemucs_6s"

# Pinned per-locale presentation. `<model>` and `<file>` are the placeholder tokens the i18n
# tooling already uses (see OM.fill / optmodel_result_quarantined); the machine reason is a
# code string, so the key value carries tokens only.
EXPECTED_TEXT = {
    "en": "The required model file <file> for <model> is missing. Run Setup Repair to install it again.",
    "nl": "Het vereiste modelbestand <file> voor <model> ontbrekt. Voer Setup-herstel uit om het opnieuw te installeren.",
    "de": "Die erforderliche Modelldatei <file> für <model> fehlt. Setup-Reparatur ausführen, um sie neu zu installieren.",
}

# The 2.3.1.1 Repair guidance pinned by test_2311_setup_ui_policy.py: it must still reach the
# shown message as the OS-specific copy, unchanged.
PINNED_REPAIR_COPY = "Open STEMwerk Setup and run Repair to install the required models before processing."

DEREVERB_OPTIONS = "DEREVERB_WORKFLOW.buildDereverbRunOptions()"
DIRECT_OPTIONS = "DKS_WORKFLOW.buildDirectRunOptions()"
EXTRACT_OPTIONS = "DKS_WORKFLOW.buildExtractRunOptions()"
NORMAL_OPTIONS = '{ workflowMode = "", workflowSource = "" }'


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cat = _load("stemwerk_model_catalog_ms4", CAT_PATH)

# The model registry as the tooling assembles it: core models plus the additive catalog.
REGISTRY = {
    **json.loads(CORE_MODELS_PATH.read_text(encoding="utf-8")),
    **cat.MODEL_CATALOG,
}
COMPONENTS = json.loads(COMPONENTS_PATH.read_text(encoding="utf-8"))


def _registry_identity_for_asset(asset_file: str) -> str:
    """The registry model that owns an asset file. Derived, never written into this test."""
    owners = [
        model_id
        for model_id, model in REGISTRY.items()
        if asset_file in [asset["file"] for asset in model["assets"]]
    ]
    assert len(owners) == 1, f"{asset_file} is owned by {owners}"
    return owners[0]


def _registry_identity_for_run_model(run_model: str) -> str:
    """The registry model a run model name refers to, via its primary asset."""
    owners = [
        model_id for model_id, model in REGISTRY.items() if model["primary_asset"] == f"{run_model}.yaml"
    ]
    assert len(owners) == 1, f"{run_model} maps to {owners}"
    return owners[0]


def _registry_assets(model_id: str) -> list[str]:
    return [asset["file"] for asset in REGISTRY[model_id]["assets"]]


def _lua_fill(value: str, model: str, file: str, tmp_path: Path) -> str:
    """Fill the tokens with the shipped implementation, not a copy of it."""
    if not LUA:
        pytest.skip("no Lua interpreter available")
    harness = (
        "local I18N = dofile(" + _s(I18N_MODULE_PATH) + ")\n"
        + "io.write(I18N.fill(" + _s(value) + ", { model = " + _s(model)
        + ", file = " + _s(file) + " }) .. \"\\n\")\n"
    )
    harness_path = tmp_path / "fill_harness.lua"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run([LUA, str(harness_path)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    return output.strip()


def _fill(value: str, model: str, file: str, tmp_path: Path) -> str:
    return _lua_fill(value, model, file, tmp_path)


def _function_source(source: str, marker: str) -> str:
    """A function taken byte-for-byte from the real source."""
    start = source.index(marker)
    end = source.index("\nend\n", start)
    return source[start:end + len("\nend\n")]


def _reason_source() -> str:
    """The Setup reason mapping executed verbatim from the real source.

    `setupText`, `OM.fill`, `OM.text`, `allowedReasons` and `reason()` are the shipped code,
    byte-for-byte; nothing is re-implemented here. `I18N` is the shipped i18n module, so the token
    fill is the single implementation, and `T` is injected as the shipped language value.
    """
    source = SETUP_INTERNAL.read_text(encoding="utf-8", errors="replace")
    reason_start = source.index("local allowedReasons = {")
    reason_end = source.index("local function componentNow()", reason_start)
    return (
        "local I18N = dofile(" + _s(I18N_MODULE_PATH) + ")\n"
        + _function_source(source, "function setupText(key, fallback)")
        + "\nlocal OM = {}\n"
        + _function_source(source, "function OM.fill(template, tokens)")
        + _function_source(source, "function OM.text(key, tokens)")
        + "OptionalModels = OM\n"
        + source[reason_start:reason_end]
    )


def _run_setup_reason(tmp_path: Path, t_value: str, code: str) -> tuple[str, list[str]]:
    """Render a Setup reason through the shipped mapping.

    `T` is injected as the shipped language value and records the key it is asked for, so the
    test can see which key the mapping actually reads.
    """
    if not LUA:
        pytest.skip("no Lua interpreter available")
    harness = (
        "T = function(key) t_keys[#t_keys + 1] = key return " + _s(t_value) + " end\n"
        + "t_keys = {}\n"
        + _reason_source()
        + "\nlocal rendered = reason(" + _s(code) + ")\n"
        + "io.write(rendered .. \"\\n\")\n"
        + "io.write(\"TKEYS=\" .. table.concat(t_keys, \",\") .. \"\\n\")\n"
    )
    harness_path = tmp_path / "reason_harness.lua"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run([LUA, str(harness_path)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    lines = output.splitlines()
    return lines[0], lines[1].removeprefix("TKEYS=").split(",") if len(lines) > 1 else []


def _run_preflight(
    tmp_path: Path,
    options_expr: str,
    t_value: str | None = None,
    model: str = RUN_MODEL,
) -> dict:
    """Run the real B0 preflight source through the existing Class C harness style.

    Mirrors `tests/test_b0_model_preflight.py::_run_preflight_raw` and adds what that harness
    does not have: `DEREVERB_WORKFLOW` loaded from the real module so the De-Reverb asset list
    is the production one; the real `STEMwerk_I18N.lua` module so token fill is the shipped
    implementation; an optional `T` stub returning a shipped language value, which proves the
    failure text is read through i18n rather than hardcoded; and an `ExecProcess` counter, so a
    preflight that reaches for a subprocess (worker launch or download) before the asset check is
    visible in the result. The model directory is kept separate from the harness file so a
    directory-listing assertion cannot be polluted by the harness itself.
    """
    if not LUA:
        pytest.skip("no Lua interpreter available")

    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    t_stub = ""
    if t_value is not None:
        t_stub = (
            "T = function(key) if key == " + _s(REASON_KEY)
            + " then return " + _s(t_value) + " end return nil end\n"
        )

    harness = f"""
PATH_SEP = "/"
OS = "Linux"
SETTINGS = {{ model = {_s(model)} }}
effectiveRunModel = function() return SETTINGS.model end
getRuntimePaths = function() return nil end
getHome = function() return "" end
PYTHON_PATH = ""
SEPARATOR_SCRIPT = ""
progressState = {{}}
quoteArg = function(v) return tostring(v) end
shellQuoteSingle = function(v) return tostring(v) end
reaper = {{ ExecProcess = function(_, _) exec_attempts = exec_attempts + 1 return nil end }}
SYSTEM = {{ parseExecProcessResult = function(_) return nil end }}
uiNow = function() return 0 end
refreshPythonPathFromExtState = function() end
local log_detail, log_message, ui_title, ui_body = "", "", "", ""
exec_attempts = 0
SW_LOG = {{
    logExecResult = function(msg, _, detail)
        if detail then log_detail = tostring(detail) end
        if msg then log_message = tostring(msg) end
    end
}}
debugLog = function(_) end
showMessage = function(title, body, _, _)
    ui_title = tostring(title or "")
    ui_body = tostring(body or "")
end
DKS_WORKFLOW = dofile("scripts/reaper/_internal/STEMwerk_DrumKit_Workflow.lua")
DEREVERB_WORKFLOW = dofile("scripts/reaper/_internal/STEMwerk_Dereverb_Workflow.lua")
I18N = dofile("scripts/reaper/_internal/STEMwerk_I18N.lua")
{_b0_source()}
B0_getDefaultModelCacheDir = function() return {_s(str(models))} end
{t_stub}
local runOptions = {options_expr}
local ready = verifyProcessingAssetsReady(runOptions)
io.write("READY=" .. tostring(ready) .. "\\n")
io.write("LOG_DETAIL=" .. tostring(log_detail or "") .. "\\n")
io.write("LOG_MESSAGE=" .. tostring(log_message or "") .. "\\n")
io.write("TITLE=" .. ui_title .. "\\n")
io.write("UI_MESSAGE=" .. (ui_body:gsub("\\n", " | ")) .. "\\n")
io.write("EXEC_ATTEMPTS=" .. tostring(exec_attempts) .. "\\n")
"""
    harness_path = tmp_path / "harness.lua"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run([LUA, str(harness_path)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output

    def _field(prefix: str) -> str:
        return next(
            (line.removeprefix(prefix) for line in output.splitlines() if line.startswith(prefix)),
            "",
        )

    return {
        "ready": "READY=true" in output,
        "detail": _field("LOG_DETAIL="),
        "log_message": _field("LOG_MESSAGE="),
        "title": _field("TITLE="),
        "message": _field("UI_MESSAGE="),
        "exec_attempts": int(_field("EXEC_ATTEMPTS=") or "0"),
        "models": models,
    }


def _entry(route: str, path: Path, model: str, file: str) -> str:
    return f"{route}:{path}[{REASON_CODE}:{model}:{file}]"


def test_foxjoy_asset_absent_at_preflight_reports_the_contract_reason(tmp_path):
    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
    model = _registry_identity_for_asset(FOXJOY_FILE)

    assert not result["ready"]
    entry = _entry("De-Reverb", result["models"] / FOXJOY_FILE, model, FOXJOY_FILE)
    assert entry in result["detail"], f"detail format changed: {result['detail']}"
    assert result["log_message"].startswith("b0_preflight_blocked")
    assert "worker_started=no download_started=no catalog_download_started=no" in result["log_message"]
    # Existence and size only, before any model load: nothing executed, so no worker launch,
    # no download and nothing written into the model directory.
    assert result["exec_attempts"] == 0
    assert set(result["models"].iterdir()) == set(), "the preflight must not create anything"
    assert result["title"] == "Model Not Installed"
    assert _fill(EXPECTED_TEXT["en"], model, FOXJOY_FILE, tmp_path) in result["message"]
    assert PINNED_REPAIR_COPY in result["message"]


def test_the_reason_reports_the_registry_model_that_owns_each_missing_asset(tmp_path):
    # Each identity is derived from the registry: the model that owns the asset, not a name
    # written into this test. The component registry must agree with the model registry.
    fast_identity = _registry_identity_for_asset(FAST_WEIGHT)
    drumsep_identity = _registry_identity_for_asset(DIRECT_CKPT)
    dereverb_identity = _registry_identity_for_asset(FOXJOY_FILE)
    for component_id, identity in (
        ("normal_stems", fast_identity),
        ("drum_separation", drumsep_identity),
        ("vocal_dereverb", dereverb_identity),
    ):
        models = [c["models"] for c in COMPONENTS["components"] if c["id"] == component_id]
        assert len(models) == 1 and identity in models[0], f"{component_id} does not own {identity}"

    result = _run_preflight(tmp_path, EXTRACT_OPTIONS)
    assert not result["ready"]
    assert _entry("Normal Stems", result["models"] / FAST_WEIGHT, fast_identity, FAST_WEIGHT) in result["detail"]
    assert _entry("Kit Split", result["models"] / DIRECT_CKPT, drumsep_identity, DIRECT_CKPT) in result["detail"]

    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
    assert not result["ready"]
    assert _entry("De-Reverb", result["models"] / FOXJOY_FILE, dereverb_identity, FOXJOY_FILE) in result["detail"]


def test_the_preflights_model_identity_is_the_registry_identity_for_every_run_model(tmp_path):
    # The preflight carries no independent naming: for every run model it reports the registry
    # model that owns that run model's assets, and the shown text names the same identity.
    for run_model in (RUN_MODEL, QUALITY_MODEL, SIXSTEM_MODEL):
        registry_model = _registry_identity_for_run_model(run_model)
        result = _run_preflight(tmp_path, NORMAL_OPTIONS, model=run_model)
        assert not result["ready"]
        weight = next(f for f in _registry_assets(registry_model) if f != REGISTRY[registry_model]["primary_asset"])
        # The entry is the route label the preflight already uses plus the registry identity.
        entry = next(
            part for part in result["detail"].removeprefix("missing_assets=").split("|")
            if part.endswith(f"[{REASON_CODE}:{registry_model}:{weight}]")
        )
        assert f"{result['models'] / weight}" in entry, f"{run_model} reported {result['detail']}"
        # A run model name is a preset label, not a model identity: it must not become <model>,
        # and the shown text names the registry identity.
        assert f"{REASON_CODE}:{run_model}:" not in result["detail"]
        assert _fill(EXPECTED_TEXT["en"], registry_model, weight, tmp_path) in result["message"]
        assert run_model not in result["message"]


def test_the_reason_is_not_extended_to_cases_that_are_not_an_absent_asset(tmp_path):
    # Boundary guard: a present-but-too-small file is not "missing", and an absent descriptor
    # keeps its own existing code. Only the absent-asset case carries the L6 reason.
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    (models / FOXJOY_FILE).write_bytes(b"x" * 64)
    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
    assert not result["ready"]
    assert f"De-Reverb:{models / FOXJOY_FILE}[asset_too_small]" in result["detail"]
    assert REASON_CODE not in result["detail"]

    (models / FAST_WEIGHT).write_bytes(b"w" * 1024)
    result = _run_preflight(tmp_path, NORMAL_OPTIONS)
    assert not result["ready"]
    assert "descriptor_missing" in result["detail"]
    assert REASON_CODE not in result["detail"]


def test_failure_text_is_read_through_i18n_for_every_shipped_language(tmp_path):
    for file_path in LANG_FILES:
        assert file_path.read_bytes() == LANG_FILES[0].read_bytes(), f"{file_path} must stay byte-identical"

    model = _registry_identity_for_asset(FOXJOY_FILE)
    for code, expected in EXPECTED_TEXT.items():
        value = extract_string_value(extract_language_block(LANG_FILES[0], code), REASON_KEY)
        assert value == expected, f"{code}.{REASON_KEY} missing or drifted: {value!r}"
        tokens = sorted(re.findall(r"<(\w+)>", value))
        assert tokens == ["file", "model"], f"{code}.{REASON_KEY} token mismatch: {tokens}"
        assert not re.search(r"[{}=]", value), f"{code}.{REASON_KEY} has a character the i18n tooling mis-parses"
        if code != "en":
            assert value != EXPECTED_TEXT["en"], f"{code}.{REASON_KEY} must be translated, not copied"

        result = _run_preflight(tmp_path, DEREVERB_OPTIONS, t_value=value)
        assert not result["ready"]
        assert _fill(expected, model, FOXJOY_FILE, tmp_path) in result["message"]
        assert "<model>" not in result["message"] and "<file>" not in result["message"]
        assert PINNED_REPAIR_COPY in result["message"]


def test_failure_text_falls_back_to_english_when_i18n_is_not_loaded(tmp_path):
    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
    model = _registry_identity_for_asset(FOXJOY_FILE)
    assert _fill(EXPECTED_TEXT["en"], model, FOXJOY_FILE, tmp_path) in result["message"]
    assert "Run Setup Repair" in result["message"]


def test_the_setup_reason_maps_the_code_to_the_localized_copy(tmp_path):
    model = _registry_identity_for_asset(FOXJOY_FILE)
    for code, expected in EXPECTED_TEXT.items():
        value = extract_string_value(extract_language_block(LANG_FILES[0], code), REASON_KEY)

        rendered, keys = _run_setup_reason(tmp_path, value, f"{REASON_CODE}:{model}:{FOXJOY_FILE}")
        assert keys == [REASON_KEY], f"{code}: the mapping reads {keys}, not the key it owns"
        assert rendered == _fill(expected, model, FOXJOY_FILE, tmp_path), f"{code} reason mapping: {rendered!r}"

        # A code without the model and file parts keeps the plain copy, with no placeholders
        # left in the shown text.
        rendered, keys = _run_setup_reason(tmp_path, value, REASON_CODE)
        assert keys == [REASON_KEY] and rendered == expected, f"{code} bare code: {rendered!r}"

        # Other codes keep their existing mapping.
        rendered, keys = _run_setup_reason(tmp_path, value, "verification_failed")
        assert keys == ["components_verification_failed"], f"{code} fell through to {keys}"
        assert rendered == value, f"{code}: {rendered!r}"
        rendered, keys = _run_setup_reason(tmp_path, value, "wheelcache_offline_miss")
        assert keys == ["components_wheelcache_offline_miss"] and rendered == value, f"{code}: {rendered!r}"

        # An unrecognised code still falls back to the generic copy, not to this one.
        rendered, keys = _run_setup_reason(tmp_path, value, "something_else")
        assert keys == ["components_generic_error"], f"{code}: {keys}"


def test_key_parity_across_en_nl_de(tmp_path):
    keysets = {
        code: set(re.findall(r"^\s+(\w+) = ", extract_language_block(LANG_FILES[0], code), re.MULTILINE))
        for code in ("en", "nl", "de")
    }
    assert keysets["en"] == keysets["nl"] == keysets["de"], "key parity across en/nl/de"
    for code in ("en", "nl", "de"):
        assert REASON_KEY in keysets[code], f"{code}.{REASON_KEY} missing"
        assert extract_string_value(extract_language_block(LANG_FILES[0], code), REASON_KEY)


def test_the_preflight_and_the_setup_reason_use_one_fill_implementation(tmp_path):
    # One implementation of the "<token>" fill, in the i18n module that owns the localized text:
    # the preflight calls it, the Setup reason mapping reaches the same one through OM.fill, and
    # neither side carries its own copy or a copied sentence.
    i18n_source = I18N_MODULE.read_text(encoding="utf-8")
    assert "local function fill(template, tokens)" in i18n_source
    assert "    fill = fill," in i18n_source, "fill must be exported by the i18n module"

    b0 = _b0_source()
    assert "I18N.fill" in b0, "the preflight must use the i18n module's fill"
    assert 'gsub("<' not in b0, "the preflight must not carry its own token substitution"

    setup_source = SETUP_INTERNAL.read_text(encoding="utf-8", errors="replace")
    om_fill = _function_source(setup_source, "function OM.fill(template, tokens)")
    assert "I18N.fill(template, tokens)" in om_fill, f"OM.fill does not delegate: {om_fill!r}"

    branch = setup_source[setup_source.index('if baseCode == "model_asset_missing"'):]
    branch = branch[:branch.index("\n            end")]
    assert 'OptionalModels.text("components_model_asset_missing"' in branch, branch
    assert "Expected" not in branch and "Run Setup Repair" not in branch, (
        "the reason mapping must read the key, not a copied sentence"
    )

    # The fallback copy is the English key value, byte for byte, so a run that cannot resolve the
    # key says the same thing the English language file says.
    en_fallback = _b0_source()
    fallback = re.search(r'^B0_MODEL_ASSET_MISSING_EN = "([^"]*)"', en_fallback, re.MULTILINE)
    assert fallback, "no English fallback copy in the preflight"
    assert fallback.group(1) == extract_string_value(extract_language_block(LANG_FILES[0], "en"), REASON_KEY)


def test_the_preflights_registry_projection_matches_the_registry(tmp_path):
    # The preflight must not invent identities: every pair in its projection is a real
    # `primary_asset` -> `logical_id` relationship, and the ordering the projection relies on
    # (primary asset first in a model's asset list) is the registry's own.
    block = _b0_source()
    block = block[block.index("B0_MODEL_REGISTRY_PRIMARY_ASSET = {"):]
    block = block[:block.index("}") + 1]
    projection = dict(re.findall(r'\["([^"]+)"\] = "([^"]+)"', block))

    for asset, identity in projection.items():
        assert identity in REGISTRY, f"{identity} is not a registry model"
        assert REGISTRY[identity]["primary_asset"] == asset, (
            f"{asset} is not {identity}'s primary asset"
        )

    # Every model a stage requirement can name is covered by the projection.
    for identity in ("normal.fast", "normal.quality", "normal.sixstem", "drumsep", "dereverb"):
        assert REGISTRY[identity]["primary_asset"] in projection, f"{identity} is not covered"

    for model_id, model in REGISTRY.items():
        assert model["assets"][0]["file"] == model["primary_asset"], (
            f"{model_id} does not list primary_asset first"
        )

    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
    for name in ("download", "sha256", "hash"):
        assert name not in result["detail"], "the preflight must report, not verify or repair"


def test_foxjoy_model_directory_is_verified_read_only(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("directory permissions require an unprivileged POSIX user")
    models.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            (models / "write-probe").touch()
        assert cat.verify_model_asset(str(models / FOXJOY_FILE), FOXJOY_FILE) == "missing"
        assert cat.resolve_models_dir(env={"AUDIO_SEPARATOR_MODEL_DIR": str(models)}) == str(models)
        assert set(models.iterdir()) == set(), "read-only verification must not create anything"
        assert models.stat().st_mode & 0o777 == 0o500, "verification must not change the directory mode"
    finally:
        models.chmod(0o700)


def test_read_only_directory_preflight_reports_the_reason_without_writing(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("directory permissions require an unprivileged POSIX user")
    models.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            (models / "write-probe").touch()
        result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
        assert not result["ready"]
        model = _registry_identity_for_asset(FOXJOY_FILE)
        assert _entry("De-Reverb", models / FOXJOY_FILE, model, FOXJOY_FILE) in result["detail"]
        assert result["exec_attempts"] == 0
        assert set(models.iterdir()) == set(), "nothing may be created in a read-only model directory"
        assert models.stat().st_mode & 0o777 == 0o500
    finally:
        models.chmod(0o700)


def test_unowned_model_file_is_ignored_and_never_deleted(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    unowned = models / UNOWNED_FILE
    original = b'{"unowned": true}\n'
    unowned.write_bytes(original)

    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)

    assert not result["ready"]
    assert UNOWNED_FILE not in result["detail"], "an unowned file is not a required asset"
    assert UNOWNED_FILE not in cat.model_files("dereverb")
    assert unowned.read_bytes() == original, "unowned files are never deleted"
    assert set(models.iterdir()) == {unowned}
    assert result["exec_attempts"] == 0


def test_preflight_reaches_no_download_or_delete_path(tmp_path):
    source = _b0_source()
    for name in ("stemwerk_model_provision", "install_model", "os.remove", "urlopen", "requests", "pip_install"):
        assert name not in source, f"the L6 preflight must not reach for {name}"
    assert "download_started=no" in source, "the no-download disclosure must stay"

    models = tmp_path / "models"
    models.mkdir()
    (models / FOXJOY_FILE).write_bytes(b"x" * 64)
    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
    assert not result["ready"]
    assert result["exec_attempts"] == 0
    assert set(models.iterdir()) == {models / FOXJOY_FILE}


def test_read_only_verification_reports_a_present_asset_untouched(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    path = models / FOXJOY_FILE
    path.write_bytes(b"pinned stand-in")
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("directory permissions require an unprivileged POSIX user")
    models.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            (models / "write-probe").touch()
        assert cat.verify_model_asset(str(path), FOXJOY_FILE) == "invalid"
        assert set(models.iterdir()) == {path}
        assert path.read_bytes() == b"pinned stand-in"
    finally:
        models.chmod(0o700)
