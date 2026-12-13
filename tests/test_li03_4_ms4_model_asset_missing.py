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

The localized copy names the route that exists on the running platform. On Windows, Repair does
not exist inside REAPER (the fail-closed guard refuses the mutating actions and the shipped guide
states that install and repair are owned by the installer), so the same key has a `_windows`
variant with the installer copy. One selection rule in the i18n module is used by both sides.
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
REASON_KEY_WINDOWS = REASON_KEY + "_windows"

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

# The Windows copy of the same key. The state clause is the same in every language; only the
# recommended route changes, because Repair does not exist inside REAPER on Windows: the
# fail-closed guard refuses the mutating actions there and the shipped Windows guide states that
# install and repair are owned by the installer. A Windows copy that still recommended Repair
# would tell the user to do something the product refuses to do, and would contradict the pinned
# Windows block message shown above it.
EXPECTED_TEXT_WINDOWS = {
    "en": "The required model file <file> for <model> is missing. Re-run the STEMwerk installer to install it again.",
    "nl": "Het vereiste modelbestand <file> voor <model> ontbrekt. Voer de STEMwerk-installer opnieuw uit om het opnieuw te installeren.",
    "de": "Die erforderliche Modelldatei <file> für <model> fehlt. STEMwerk-Installer erneut ausführen, um sie neu zu installieren.",
}

# A Windows copy must name the route Windows actually has, and must not name the one it refuses.
WINDOWS_ROUTE_WORDS = {"en": ("repair", "setup"), "nl": ("herstel", "setup"), "de": ("reparatur", "setup")}
WINDOWS_INSTALLER_WORDS = {"en": "installer", "nl": "installer", "de": "installer"}

# The 2.3.1.1 Repair guidance pinned by test_2311_setup_ui_policy.py: it must still reach the
# shown message as the OS-specific copy, unchanged.
PINNED_REPAIR_COPY = "Open STEMwerk Setup and run Repair to install the required models before processing."
PINNED_WINDOWS_COPY = "Re-run the STEMwerk installer to install the required models before processing."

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


def _resolve_key(key: str, os_name: str, tmp_path: Path, loaded: bool = False) -> str:
    """Resolve a key through the shipped platform rule, not a copy of it.

    `loaded` runs the rule with the shipped language file loaded; without it the rule has no
    language table, which is the state the caller's own English copy covers.
    """
    if not LUA:
        pytest.skip("no Lua interpreter available")
    prepare = ("I18N.setLanguage(\"en\")\n") if loaded else ""
    harness = (
        "local I18N = dofile(" + _s(I18N_MODULE_PATH) + ")\n"
        + prepare
        + "io.write(I18N.platformKey(" + _s(key) + ", " + _s(os_name) + ") .. \"\\n\")\n"
    )
    harness_path = tmp_path / "key_harness.lua"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run([LUA, str(harness_path)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    return output.strip()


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


def _run_setup_reason(
    tmp_path: Path,
    t_values: dict[str, str],
    code: str,
    os_name: str = "Linux",
) -> tuple[str, list[str]]:
    """Render a Setup reason through the shipped mapping.

    `T` is injected as the shipped language value and records the key it is asked for, so the
    test can see which key the mapping actually reads. `OS` is the platform the mapping is run
    on, so the copy can be checked on each platform.
    """
    if not LUA:
        pytest.skip("no Lua interpreter available")
    pairs = ", ".join(f"[{_s(key)}] = {_s(value)}" for key, value in t_values.items())
    harness = (
        "tv = {" + pairs + "}\n"
        + "T = function(key) t_keys[#t_keys + 1] = key return tv[key] end\n"
        + "t_keys = {}\n"
        + "OS = " + _s(os_name) + "\n"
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
    t_values: dict[str, str] | None = None,
    model: str = RUN_MODEL,
    os_name: str = "Linux",
) -> dict:
    """Run the real B0 preflight source through the existing Class C harness style.

    Mirrors `tests/test_b0_model_preflight.py::_run_preflight_raw` and adds what that harness
    does not have: `DEREVERB_WORKFLOW` loaded from the real module so the De-Reverb asset list
    is the production one; the real `STEMwerk_I18N.lua` module so token fill is the shipped
    implementation; an optional `T` stub returning shipped language values, which proves the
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
    if t_values:
        pairs = ", ".join(f"[{_s(key)}] = {_s(value)}" for key, value in t_values.items())
        t_stub = (
            "tv = {" + pairs + "}\n"
            + "T = function(key) return tv[key] end\n"
        )

    harness = f"""
PATH_SEP = "/"
OS = {_s(os_name)}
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

        result = _run_preflight(tmp_path, DEREVERB_OPTIONS, t_values={REASON_KEY: value})
        assert not result["ready"]
        assert _fill(expected, model, FOXJOY_FILE, tmp_path) in result["message"]
        assert "<model>" not in result["message"] and "<file>" not in result["message"]
        assert PINNED_REPAIR_COPY in result["message"]


def test_failure_text_falls_back_to_english_when_i18n_is_not_loaded(tmp_path):
    result = _run_preflight(tmp_path, DEREVERB_OPTIONS)
    model = _registry_identity_for_asset(FOXJOY_FILE)
    assert _fill(EXPECTED_TEXT["en"], model, FOXJOY_FILE, tmp_path) in result["message"]
    assert "Run Setup Repair" in result["message"]

    # An unresolved key must not make a Windows run recommend a route Windows refuses: the
    # fallback is the English copy for the platform that is running.
    result = _run_preflight(tmp_path, DEREVERB_OPTIONS, os_name="Windows")
    assert _fill(EXPECTED_TEXT_WINDOWS["en"], model, FOXJOY_FILE, tmp_path) in result["message"]
    assert "repair" not in result["message"].lower(), result["message"]

    # The fallback table is indexed by the key spelling the rule resolves, and each entry is the
    # English key value byte for byte, so an unresolved key says what the language file says.
    table = _b0_source()
    table = table[table.index("B0_MODEL_ASSET_MISSING_EN = {"):]
    table = table[:table.index("}") + 1]
    entries = dict(re.findall(r'\[([^\]]+)\] = "([^"]*)"', table))
    en = extract_language_block(LANG_FILES[0], "en")
    assert entries == {
        "B0_MODEL_ASSET_MISSING_KEY": extract_string_value(en, REASON_KEY),
        'B0_MODEL_ASSET_MISSING_KEY .. "_windows"': extract_string_value(en, REASON_KEY_WINDOWS),
    }, f"the fallback is not the English key values: {entries}"
    assert 'B0_MODEL_ASSET_MISSING_EN[key]' in _b0_source(), "the fallback must be looked up for the resolved key"


def test_the_setup_reason_maps_the_code_to_the_localized_copy(tmp_path):
    model = _registry_identity_for_asset(FOXJOY_FILE)
    for code, expected in EXPECTED_TEXT.items():
        value = extract_string_value(extract_language_block(LANG_FILES[0], code), REASON_KEY)

        rendered, keys = _run_setup_reason(tmp_path, {REASON_KEY: value}, f"{REASON_CODE}:{model}:{FOXJOY_FILE}")
        assert keys == [REASON_KEY], f"{code}: the mapping reads {keys}, not the key it owns"
        assert rendered == _fill(expected, model, FOXJOY_FILE, tmp_path), f"{code} reason mapping: {rendered!r}"

        # A code without the model and file parts keeps the plain copy, with no placeholders
        # left in the shown text.
        rendered, keys = _run_setup_reason(tmp_path, {REASON_KEY: value}, REASON_CODE)
        assert keys == [REASON_KEY] and rendered == expected, f"{code} bare code: {rendered!r}"

        # Other codes keep their existing mapping: each reads its own key, and the value it reads
        # is that key's value in the same language. `something_else` is not an allowed reason, so
        # it reads the generic key rather than a key named after the code.
        block = extract_language_block(LANG_FILES[0], code)
        for other, other_key in (
            ("verification_failed", "components_verification_failed"),
            ("wheelcache_offline_miss", "components_wheelcache_offline_miss"),
            ("something_else", "components_generic_error"),
        ):
            other_value = extract_string_value(block, other_key)
            assert other_value, f"{code}.{other_key} missing"
            rendered, keys = _run_setup_reason(tmp_path, {REASON_KEY: value, other_key: other_value}, other)
            assert keys == [other_key], f"{code}.{other}: reads {keys}, not its own key"
            assert rendered == other_value, f"{code}.{other}: {rendered!r}"


def test_key_parity_across_en_nl_de(tmp_path):
    keysets = {
        code: set(re.findall(r"^\s+(\w+) = ", extract_language_block(LANG_FILES[0], code), re.MULTILINE))
        for code in ("en", "nl", "de")
    }
    assert keysets["en"] == keysets["nl"] == keysets["de"], "key parity across en/nl/de"
    for code in ("en", "nl", "de"):
        assert REASON_KEY in keysets[code], f"{code}.{REASON_KEY} missing"
        assert extract_string_value(extract_language_block(LANG_FILES[0], code), REASON_KEY)
        # The platform rule resolves to the Windows copy on Windows, so every language must carry
        # it; a language that lacks it would resolve to a key the file does not have.
        assert REASON_KEY_WINDOWS in keysets[code], f"{code}.{REASON_KEY_WINDOWS} missing"
        assert extract_string_value(extract_language_block(LANG_FILES[0], code), REASON_KEY_WINDOWS)


def test_the_windows_copy_names_the_installer_not_the_route_windows_refuses(tmp_path):
    for file_path in LANG_FILES:
        assert file_path.read_bytes() == LANG_FILES[0].read_bytes(), f"{file_path} must stay byte-identical"

    for code, expected in EXPECTED_TEXT_WINDOWS.items():
        value = extract_string_value(extract_language_block(LANG_FILES[0], code), REASON_KEY_WINDOWS)
        assert value == expected, f"{code}.{REASON_KEY_WINDOWS} missing or drifted: {value!r}"
        tokens = sorted(re.findall(r"<(\w+)>", value))
        assert tokens == ["file", "model"], f"{code}.{REASON_KEY_WINDOWS} token mismatch: {tokens}"
        assert not re.search(r"[{}=]", value), f"{code}.{REASON_KEY_WINDOWS} has a character the i18n tooling mis-parses"
        assert value != EXPECTED_TEXT[code], f"{code}.{REASON_KEY_WINDOWS} must be the platform copy, not the base value"
        lower = value.lower()
        for word in WINDOWS_ROUTE_WORDS[code]:
            assert word not in lower, f"{code}.{REASON_KEY_WINDOWS} recommends the route Windows refuses: {value!r}"
        assert "installer" in lower, f"{code}.{REASON_KEY_WINDOWS} must name the route Windows has: {value!r}"


def test_the_platform_copy_rule_is_one_implementation_used_by_both_sides(tmp_path):
    i18n_source = I18N_MODULE.read_text(encoding="utf-8")
    assert "local function platformKey(key, osName)" in i18n_source
    assert "    platformKey = platformKey," in i18n_source, "the rule must be exported by the i18n module"

    # Executed through the shipped module, not restated here.
    assert _resolve_key(REASON_KEY, "Linux", tmp_path) == REASON_KEY
    assert _resolve_key(REASON_KEY, "macOS", tmp_path) == REASON_KEY
    assert _resolve_key(REASON_KEY, "Windows", tmp_path) == REASON_KEY_WINDOWS
    # With the language file loaded, the rule can only resolve a copy that exists: it must not
    # invent a Windows spelling for a key no language has.
    assert _resolve_key(REASON_KEY, "Windows", tmp_path, loaded=True) == REASON_KEY_WINDOWS
    assert _resolve_key("components_generic_error", "Windows", tmp_path, loaded=True) == "components_generic_error", (
        "the rule invented a Windows copy a language does not have"
    )

    # Both sides call that one rule and carry no platform test of their own for this key.
    setup_source = SETUP_INTERNAL.read_text(encoding="utf-8", errors="replace")
    branch = setup_source[setup_source.index('if baseCode == "model_asset_missing"'):]
    branch = branch[:branch.index("\n            end")]
    assert "I18N.platformKey(" in branch and "OS ==" not in branch, branch
    b0 = _b0_source()
    assert "I18N.platformKey(B0_MODEL_ASSET_MISSING_KEY, OS)" in b0, b0
    text_fn = _function_source(b0, "function B0_modelAssetMissingText(model, file)")
    assert "OS ==" not in text_fn, (
        "the key selection must go through the shared rule, not a platform test of its own; the "
        "preflight's existing platform tests (the pinned 2.3.1.1 block copy, the Windows path "
        "resolution, the quoting choice) stay as they are"
    )
    assert 'B0_MODEL_BLOCK_MESSAGE = (OS == "Windows")' in b0, b0


def test_the_shown_windows_copy_names_the_installer_on_both_surfaces(tmp_path):
    model = _registry_identity_for_asset(FOXJOY_FILE)
    for code, expected in EXPECTED_TEXT_WINDOWS.items():
        # The preflight message: the pinned Windows block copy plus the localized line.
        result = _run_preflight(
            tmp_path, DEREVERB_OPTIONS,
            t_values={REASON_KEY: EXPECTED_TEXT[code], REASON_KEY_WINDOWS: expected},
            os_name="Windows",
        )
        assert not result["ready"]
        assert result["title"] == "Model Not Installed"
        assert PINNED_WINDOWS_COPY in result["message"], "the pinned Windows block copy must still be shown"
        assert _fill(expected, model, FOXJOY_FILE, tmp_path) in result["message"]
        for word in WINDOWS_ROUTE_WORDS[code]:
            assert word not in result["message"].lower(), f"{code} on Windows shows the refused route: {result['message']!r}"
        assert "<model>" not in result["message"] and "<file>" not in result["message"]

        # The Setup reason mapping reads the same key on the same platform.
        rendered, keys = _run_setup_reason(
            tmp_path, {REASON_KEY_WINDOWS: expected}, f"{REASON_CODE}:{model}:{FOXJOY_FILE}", os_name="Windows"
        )
        assert keys == [REASON_KEY_WINDOWS], f"{code} on Windows reads {keys}, not the Windows copy"
        assert rendered == _fill(expected, model, FOXJOY_FILE, tmp_path), f"{code} on Windows: {rendered!r}"

        # A bare code has no tokens to fill, but the platform copy is still the copy for the
        # platform that is running.
        rendered, keys = _run_setup_reason(tmp_path, {REASON_KEY_WINDOWS: expected}, REASON_CODE, os_name="Windows")
        assert keys == [REASON_KEY_WINDOWS] and rendered == expected, f"{code} bare code on Windows: {rendered!r}"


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
    assert 'I18N.platformKey("components_model_asset_missing", OS)' in branch, branch
    assert "OS ==" not in branch, "the mapping must use the shared platform rule, not its own platform test"
    assert "Expected" not in branch and "Run Setup Repair" not in branch, (
        "the reason mapping must read the key, not a copied sentence"
    )

    # The preflight uses the same rule as the mapping; the rule's own assertions are in
    # test_the_platform_copy_rule_is_one_implementation_used_by_both_sides.
    assert "I18N.platformKey(B0_MODEL_ASSET_MISSING_KEY, OS)" in b0, b0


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
