"""P3b: optional-model installation in Setup (Linux + macOS).

Covers the Setup UI (headless Lua harness against the real production script),
the `install-model` mode of both shell bootstraps (run for real in a sandbox, with
a stub provisioner for the exit-code matrix and the real provisioner for the guard
codes), and the EN/NL/DE strings.

No real network: the provisioner is never given a reachable URL. Every subprocess
runs with the proxy variables pointed at a closed loopback port, so even a
regressed or mutated build cannot reach the internet.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts" / "reaper"
INTERNAL = REAPER / "_internal"
SETUP = INTERNAL / "STEMwerk_Setup_Internal.lua"
HARNESS = ROOT / "tests" / "support" / "run_optional_models_p3b_headless.lua"
BOOTSTRAPS = {"linux": REAPER / "STEMwerk_Bootstrap_Linux.sh", "macos": REAPER / "STEMwerk_Bootstrap_macOS.sh"}
LANG_FILES = [ROOT / "i18n" / "languages.lua", REAPER / "i18n" / "languages.lua"]

_DEAD = "http://127.0.0.1:1"
DEAD_PROXY_ENV = {"HTTPS_PROXY": _DEAD, "https_proxy": _DEAD, "HTTP_PROXY": _DEAD, "http_proxy": _DEAD,
                  "ALL_PROXY": _DEAD, "all_proxy": _DEAD, "NO_PROXY": "", "no_proxy": ""}

LUAS = [pytest.param(path, id=name) for name in ("lua", "luajit") if (path := shutil.which(name))]
needs_lua = pytest.mark.skipif(not LUAS, reason="no Lua interpreter available")

SETUP_TEXT = SETUP.read_text(encoding="utf-8")
OM_START = SETUP_TEXT.index("OptionalModels = {}")
OM_END = SETUP_TEXT.index("end -- do (OptionalModels)")
OM_BLOCK = SETUP_TEXT[OM_START:OM_END]


def _clean_env(**extra: str) -> dict:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp")}
    env.update(DEAD_PROXY_ENV)
    env.update(extra)
    return env


# ---------------------------------------------------------------------------
# Real provisioner output for the Lua harness (read-only modes, no network)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def provisioner_output(tmp_path_factory):
    work = tmp_path_factory.mktemp("p3b-provisioner-output")
    tool = INTERNAL / "stemwerk_model_provision.py"

    def run(mode: str, models_dir: Path) -> Path:
        out = work / ("%s-%s.txt" % (mode, models_dir.name))
        proc = subprocess.run([sys.executable, "-I", "-B", str(tool), mode], capture_output=True, text=True, timeout=60,
                              env=_clean_env(AUDIO_SEPARATOR_MODEL_DIR=str(models_dir)))
        assert proc.returncode == 0, proc.stderr
        out.write_text(proc.stdout, encoding="utf-8")
        return out

    missing_dir = work / "missing"
    invalid_dir = work / "invalid"
    invalid_dir.mkdir()
    (invalid_dir / "Reverb_HQ_By_FoxJoy.onnx").write_bytes(b"not the model")
    return {"list": run("list", missing_dir), "missing": run("status", missing_dir), "invalid": run("status", invalid_dir)}


HARNESS_MARKERS = [
    "PASS card-present-on-linux",
    "PASS card-present-on-macos-apple-silicon",
    "PASS card-present-on-macos-intel-not-gated-by-dks-policy",
    "PASS card-absent-and-flow-inert-on-windows",
    "PASS consent-dialog-names-model-source-size-credit-folder",
    "PASS intel-consent-carries-cpu-only-slow-indication",
    "PASS no-slow-indication-on-linux-and-apple-silicon",
    "PASS installed-model-shows-details-and-offers-no-install",
    "PASS damaged-model-offers-reinstall-consent-and-says-file-is-kept",
    "PASS model-tool-unavailable-is-reported-and-non-fatal",
    "PASS declining-the-consent-changes-nothing-and-logs-nothing-downloaded",
    "PASS yes-launches-install-model-with-explicit-consent-linux",
    "PASS yes-launches-install-model-on-macos-first-tick",
    "PASS start-install-refuses-without-matching-consent",
    "PASS second-install-while-one-runs-is-refused",
    "PASS every-exit-code-has-its-own-clear-message",
    "PASS failures-reassure-and-point-at-the-log",
    "PASS unexpected-and-missing-exit-codes-are-handled",
    "PASS quarantine-and-space-messages-use-the-result-details",
    "PASS progress-is-read-from-this-run-only",
    "PASS worker-is-launched-through-a-shell-wrapper-and-never-blocks-the-ui",
    "PASS slow-install-is-never-reported-as-failed-while-bytes-flow",
    "PASS failure-result-line-is-reported-with-its-own-message",
    "PASS quiet-but-live-worker-is-not-declared-lost",
    "PASS lost-worker-gets-a-truthful-message",
    "PASS launcher-less-linux-fallback-uses-the-same-wrapper",
    "PASS repair-only-reverifies-and-never-downloads",
    "PASS every-new-string-resolves-in-en-nl-de-and-the-flow-speaks-them",
    "PASS no-token-survives-formatting",
    "PASS json-reader-handles-real-provisioner-output",
    "PASS drumsep-cards-and-modes-unchanged-and-unreachable-from-the-model-flow",
    "PASS card-with-zero-optional-models-says-so-and-goes-back",
    "PASS model-missing-from-status-is-offered-as-not-installed",
    "PASS first-run-asks-the-same-plain-yes-no-box-as-the-card",
    "PASS first-run-default-is-no-and-the-decline-touches-nothing",
    "PASS first-run-yes-uses-the-cards-install-road-and-then-continues",
    "PASS first-run-failed-install-is-non-fatal-and-continues",
    "PASS first-run-asks-one-box-per-model-in-catalog-order",
    "PASS first-run-skips-installed-asks-damaged-and-tolerates-a-missing-tool",
    "PASS first-run-offer-hook-always-continues-exactly-once",
    "ALL PASS run_optional_models_p3b_headless",
]


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
def test_setup_optional_models_headless(lua, provisioner_output):
    env = dict(os.environ)
    env.update(DEAD_PROXY_ENV)
    env.update(P3B_LIST_OUT=str(provisioner_output["list"]), P3B_STATUS_MISSING=str(provisioner_output["missing"]),
               P3B_STATUS_INVALID=str(provisioner_output["invalid"]))
    result = subprocess.run([lua, "tests/support/run_optional_models_p3b_headless.lua"], cwd=ROOT, capture_output=True,
                            text=True, env=env, timeout=300)
    assert result.returncode == 0, "P3b headless harness failed:\n%s\n%s" % (result.stdout, result.stderr)
    for marker in HARNESS_MARKERS:
        assert marker in result.stdout, "missing marker: %s\n%s" % (marker, result.stdout)


# ---------------------------------------------------------------------------
# First run: the runtime step marks the run; the consent boxes come once it is ready
# ---------------------------------------------------------------------------

def _first_run_block() -> str:
    anchor = SETUP_TEXT.index('    if OS == "Windows" then\n        startExistingRuntimeSetupMenu(runtime, separatorScript)\n        return\n    end\n')
    start = SETUP_TEXT.index('    if OS == "Linux" or OS == "macOS" then\n', anchor)
    end = SETUP_TEXT.index('\n    finishBootstrapAndShow(runtime, separatorScript)', start)
    return SETUP_TEXT[start:end]


def _run_first_run(tmp_path: Path, lua: str, answer: int) -> dict:
    harness = tmp_path / ("first-run-%d.lua" % answer)
    harness.write_text(
        """
OS = "Linux"
PATH_SEP = "/"
local boxes, setups, modelCalls = {}, {}, 0
local function boom() modelCalls = modelCalls + 1 end
OptionalModels = { text = function(key) return "NOTE<" .. key .. ">" end, runFlow = boom, startInstall = boom, query = boom,
                   firstRunFlow = boom, continueAfterSetup = boom, askConsent = boom }
function getModelCacheDir() return "/models" end
function runtimeLooksPresent() return false end
function msgBox(title, text, kind) boxes[#boxes + 1] = { title = title, text = text, kind = kind }; return %d end
function startExistingRuntimeSetupMenu() error("not an existing runtime") end
LINUX_SETUP = nil
function startLinuxSetup(_, _, mode) setups[#setups + 1] = mode; LINUX_SETUP = { mode = mode } end
local runtime = { base = "/rt" }
local separatorScript = "/x.py"
(function()
%s
end)()
print("BOXES=" .. #boxes)
print("TEXT=" .. (boxes[1] and boxes[1].text:gsub("\\n", "|") or ""))
print("KIND=" .. tostring(boxes[1] and boxes[1].kind))
print("SETUPS=" .. table.concat(setups, ","))
print("FLAG=" .. tostring(LINUX_SETUP and LINUX_SETUP.firstRunOptionalModels))
print("MODEL_CALLS=" .. modelCalls)
""" % (answer, _first_run_block()), encoding="utf-8")
    proc = subprocess.run([lua, str(harness)], capture_output=True, text=True, timeout=60, env=_clean_env())
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
def test_first_run_marks_the_setup_and_asks_nothing_before_the_runtime_is_ready(tmp_path, lua):
    declined = _run_first_run(tmp_path, lua, 7)
    assert declined["BOXES"] == "1" and declined["KIND"] == "4", "one Yes/No box, as before"
    assert "NOTE<optmodel_first_run_note>" in declined["TEXT"], "the first-run text tells the user the models will be asked about"
    assert "Continue with first-time setup?" in declined["TEXT"] and "Downloaded models will be kept in:" in declined["TEXT"], \
        "the existing first-run text is intact"
    assert declined["SETUPS"] == "" and declined["FLAG"] == "nil" and declined["MODEL_CALLS"] == "0", \
        "No to first-time setup: nothing starts, nothing is marked"
    accepted = _run_first_run(tmp_path, lua, 6)
    assert accepted["SETUPS"] == "repair" and accepted["FLAG"] == "true", "Yes: the normal runtime setup, marked as the first one"
    assert accepted["MODEL_CALLS"] == "0" and accepted["BOXES"] == "1", \
        "no model question and no model query before the runtime exists (python/venv are not there yet)"


def test_first_run_offer_is_wired_only_to_the_first_setup_and_only_after_the_runtime_is_ready():
    assert SETUP_TEXT.count("firstRunOptionalModels") == 2, "set once by the first-run block, read once by the hook"
    hook_at = SETUP_TEXT.index("local offerOptionalModels = LINUX_SETUP.firstRunOptionalModels == true")
    hook = SETUP_TEXT[hook_at:SETUP_TEXT.index("reaper.defer(reopenWithFreshState)\n            return", hook_at)]
    assert 'and LINUX_SETUP.mode == "repair" and OptionalModels ~= nil' in hook
    # inside the hook the flow is reached only through the guarded continuation, then Setup goes on
    assert hook.count("OptionalModels.continueAfterSetup(") == 1
    assert re.search(r"if offerOptionalModels then\s+OptionalModels\.continueAfterSetup\(runtime, separatorScript, function\(\)\s+verifyExistingSetup\(runtime, separatorScript\)\s+end\)\s+else\s+verifyExistingSetup", hook)
    # the hook sits behind finalSuccess (the runtime setup really succeeded) and the once-only flag
    pre = SETUP_TEXT[SETUP_TEXT.index("Repair never downloads optional models; it only re-verifies"):hook_at]
    assert "LINUX_SETUP.finalSuccess" in pre and "not LINUX_SETUP.postActionRefreshQueued" in pre
    # the only callers of the first-run entry points
    outside = SETUP_TEXT.replace(OM_BLOCK, "")
    assert outside.count("firstRunFlow") == 0 and outside.count("continueAfterSetup") == 1 and outside.count("firstRunStep") == 0
    assert OM_BLOCK.count("OM.firstRunFlow") == 2, "its definition and the guarded call"
    assert "pcall(OM.firstRunFlow, runtime, separatorScript, goOn)" in OM_BLOCK


def test_first_run_yes_goes_through_the_shared_consent_and_install_road():
    step = OM_BLOCK[OM_BLOCK.index("function OM.firstRunStep"):OM_BLOCK.index("function OM.firstRunFlow")]
    assert re.search(r'if OM\.askConsent\(runtime, row, "first-run"\) then\s+local nextIndex = index \+ 1\s+'
                     r'OM\.startInstall\(runtime, separatorScript, row, row\.id, function\(\)', step)
    assert step.count("startInstall(") == 1 and "msgBox" not in step and "exec" not in step and "--consent" not in step, \
        "no second consent dialog, no own launch: the box and the install road are the card's"
    ask = OM_BLOCK[OM_BLOCK.index("function OM.askConsent"):OM_BLOCK.index("function OM.runFlow")]
    assert ask.count("msgBox(") == 1 and "msgBox(OM.consentTitle(row), OM.consentText(row), 4)" in ask
    assert "if answer == 6 then return true end" in ask, "only an explicit Yes is consent"
    assert "nothing was downloaded" in ask


# ---------------------------------------------------------------------------
# Structure pins: the only way to a download is Yes -> startInstall -> bootstrap
# ---------------------------------------------------------------------------

def test_the_consent_is_the_only_road_to_an_install():
    assert OM_BLOCK.count("OM.startInstall(") == 4, "definition + card in-window modal + standalone card + first-run flow"
    assert re.search(r'if OM\.askConsent\(runtime, row, "card"\) then\s+OM\.startInstall\(runtime, separatorScript, row, row\.id\)', OM_BLOCK), \
        "the standalone card reaches startInstall only inside the Yes branch of the consent dialog, with the model's own id"
    assert re.search(r'id = "optional-model-consent".*?onConfirm = function\(\).*?OM\.startInstall\(runtime, separatorScript, row, row\.id\)', OM_BLOCK, re.DOTALL), \
        "the in-window menu modal reaches startInstall only inside explicit onConfirm consent with matching row.id"
    assert re.search(r'elseif chosen == "optional-models" and OS ~= "Windows" then\s+OptionalModels\.runFlow\(runtime, separatorScript\)', SETUP_TEXT), \
        "card click opens optional-models in-window without calling gfx.quit() first (F4 fix)"
    assert re.search(r'if OM\.askConsent\(runtime, row, "first-run"\) then\s+local nextIndex = index \+ 1\s+OM\.startInstall\(runtime, separatorScript, row, row\.id, function', OM_BLOCK), \
        "so does the first-run flow"
    assert OM_BLOCK.count("OM.askConsent(") == 3, "definition + the standalone/first-run callers"
    assert OM_BLOCK.count('"--consent", consent,') == 1, "the consent travels as one explicit positional argument"
    assert 'tostring(consent or "") ~= id' in OM_BLOCK, "startInstall refuses a consent that is not the model id"
    assert "OptionalModels.startInstall" not in SETUP_TEXT.replace(OM_BLOCK, ""), "no caller outside the flow"
    assert SETUP_TEXT.count("OptionalModels.runFlow(") == 1, "the card's click handler is the only entry"


def test_the_ui_only_ever_runs_read_only_provisioner_modes():
    assert 'if mode ~= "list" and mode ~= "status" then return {}, nil end' in OM_BLOCK
    for forbidden in ('" install', "'install'", '"install"'):
        assert forbidden not in OM_BLOCK.replace("install-model", "").replace("startInstall", ""), forbidden
    assert OM_BLOCK.count("stemwerk_model_provision.py") == 1, "one reference: the read-only command builder"


def test_repair_only_reverifies_and_only_in_repair_mode():
    assert 'LINUX_SETUP.finalSuccess and LINUX_SETUP.mode == "repair"' in SETUP_TEXT
    hook = SETUP_TEXT[SETUP_TEXT.index("Repair never downloads optional models; it only re-verifies them"):]
    hook = hook[:hook.index("end\n", hook.index("pcall(OptionalModels.reverifyAfterRepair"))]
    assert "startInstall" not in hook and "runFlow" not in hook and "install-model" not in hook
    reverify = OM_BLOCK[OM_BLOCK.index("function OM.reverifyAfterRepair"):]
    assert "startInstall" not in reverify and "exec(" not in reverify and "--consent" not in reverify
    for name, path in BOOTSTRAPS.items():
        text = path.read_text(encoding="utf-8")
        assert text.count("stemwerk_model_provision") == 1, "%s: the provisioner is referenced only by install-model mode" % name


def test_windows_and_drum_kit_paths_are_untouched():
    assert 'elseif chosen == "optional-models" and OS ~= "Windows" then' in SETUP_TEXT
    assert "function OM.runFlow(runtime, separatorScript)\n    if OS == \"Windows\" then return end" in OM_BLOCK
    # the original dispatch line and mode whitelist, byte for byte
    assert ('elseif chosen == "repair" or chosen == "rebuild-venv" or chosen == "drumsep-runtime" or chosen == "drumsep-cuda-runtime"'
            ' or chosen == "drumsep-rocm-runtime" or chosen == "drumsep-directml-runtime" then') in SETUP_TEXT
    assert ('if mode ~= "repair" and mode ~= "rebuild-venv" and mode ~= "drumsep-runtime" and mode ~= "drumsep-rocm-runtime"'
            ' and mode ~= "ready-to-go-verify" then') in SETUP_TEXT
    assert "drumsep" not in OM_BLOCK.lower(), "the model flow knows nothing about the Drum Kit runtime"
    assert "isIntelMacDksUnsupported" not in OM_BLOCK.replace("isIntelMacDksUnsupported() is the", ""), \
        "the Drum Kit policy predicate must not be used for models (only mentioned in a comment)"


# ---------------------------------------------------------------------------
# Shell bootstraps: install-model mode
# ---------------------------------------------------------------------------

BLOCK_START = "# --- install-model mode (P3b)"
BLOCK_END = "# --- end install-model mode"


def _install_block(text: str) -> str:
    return text[text.index(BLOCK_START):text.index(BLOCK_END)]


@pytest.mark.parametrize("name", sorted(BOOTSTRAPS))
def test_bootstrap_is_valid_shell(name):
    for shell in ("sh", "bash"):
        if shutil.which(shell):
            args = [shell, "-n", str(BOOTSTRAPS[name])]
            if shell == "bash":
                args.insert(1, "--posix")
            proc = subprocess.run(args, capture_output=True, text=True)
            assert proc.returncode == 0, "%s -n %s: %s" % (shell, name, proc.stderr)


def test_install_model_block_is_identical_in_both_bootstraps_and_runs_first():
    blocks = {name: _install_block(path.read_text(encoding="utf-8")) for name, path in BOOTSTRAPS.items()}
    assert blocks["linux"] == blocks["macos"]
    for name, path in BOOTSTRAPS.items():
        text = path.read_text(encoding="utf-8")
        at = text.index(BLOCK_START)
        # before any runtime work: nothing but argument parsing and log() precedes it
        for heavy in ('mkdir -p "${RUNTIME_BASE}', "set_status", "write_state", "rm -rf", "venv"):
            assert heavy not in text[:at].replace("rebuild-venv", ""), "%s: %r runs before install-model mode" % (name, heavy)
        assert '--model) OPTIONAL_MODEL_ID="${2:-}"' in text and '--consent) OPTIONAL_MODEL_CONSENT="${2:-}"' in text


def _stub_tool(path: Path) -> None:
    path.write_text(
        "import json, os, sys\n"
        "open(os.environ['STUB_ARGS'], 'w').write(json.dumps(sys.argv[1:]))\n"
        "print(json.dumps({'event': 'progress', 'bytes': 50, 'total': 100, 'file': 'f'}, sort_keys=True))\n"
        "rc = int(os.environ.get('STUB_RC', '0'))\n"
        "print(json.dumps({'event': 'result', 'exit_code': rc, 'status': 'x'}, sort_keys=True))\n"
        "sys.exit(rc)\n", encoding="utf-8")


def _sandbox(tmp_path: Path, name: str, tool: str | None = "stub") -> dict:
    root = tmp_path / "install"
    (root / "_internal").mkdir(parents=True)
    script = root / BOOTSTRAPS[name].name
    shutil.copy(BOOTSTRAPS[name], script)
    if tool == "stub":
        _stub_tool(root / "_internal" / "stemwerk_model_provision.py")
    elif tool == "real":
        for fn in ("stemwerk_model_provision.py", "stemwerk_model_catalog.py"):
            shutil.copy(INTERNAL / fn, root / "_internal" / fn)
    (tmp_path / "state").mkdir()
    (tmp_path / "logs").mkdir()
    # The macOS bootstrap refuses to run on Linux (issue #137); this host is Linux, so the
    # macOS case runs under a `uname` that reports Darwin, as it would on a real Mac.
    shim = tmp_path / "shim-bin"
    if name == "macos":
        shim.mkdir()
        (shim / "uname").write_text("#!/bin/sh\necho Darwin\n", encoding="utf-8")
        (shim / "uname").chmod(0o755)
    return {"script": script, "base": tmp_path / "runtime-base", "state": tmp_path / "state" / "optional_model_install.env",
            "log": tmp_path / "logs" / "optional_models.log", "args": tmp_path / "stub-args.json", "shim": shim}


def _run_bootstrap(box: dict, *extra: str, env_extra: dict | None = None, mode: str = "install-model"):
    env = _clean_env(STUB_ARGS=str(box["args"]), **(env_extra or {}))
    if box["shim"].is_dir():
        env["PATH"] = f"{box['shim']}:{env['PATH']}"
    return subprocess.run(
        ["/bin/sh", str(box["script"]), "--runtime-base", str(box["base"]), "--state-file", str(box["state"]),
         "--log-file", str(box["log"]), "--mode", mode, *extra],
        capture_output=True, text=True, env=env, timeout=120)


def _state(box: dict) -> dict:
    return dict(line.split("=", 1) for line in box["state"].read_text(encoding="utf-8").splitlines() if "=" in line)


EXIT_TABLE = {
    0: ("ok", "installed"), 10: ("ok", "already_installed"), 20: ("failed", "declined_no_consent"),
    21: ("failed", "blocked_processing_context"), 30: ("failed", "network_error"),
    31: ("failed", "verification_failed"), 32: ("failed", "quarantined"), 33: ("failed", "insufficient_space"),
    34: ("failed", "io_error"), 130: ("failed", "interrupted"), 1: ("failed", "error"), 2: ("failed", "error"),
    3: ("failed", "error"), 99: ("failed", "error"),
}


@pytest.mark.parametrize("name", sorted(BOOTSTRAPS))
@pytest.mark.parametrize("code", sorted(EXIT_TABLE))
def test_install_model_maps_every_provisioner_exit_code(tmp_path, name, code):
    box = _sandbox(tmp_path, name)
    proc = _run_bootstrap(box, "--model", "dereverb", "--consent", "dereverb", env_extra={"STUB_RC": str(code)})
    status, status_name = EXIT_TABLE[code]
    state = _state(box)
    assert state["STATUS"] == status and state["OPTIONAL_MODEL_EXIT"] == str(code)
    assert state["OPTIONAL_MODEL_STATUS"] == status_name == state["STATUS_REASON"]
    assert state["MODE"] == "install-model" and state["OPTIONAL_MODEL_ID"] == "dereverb"
    assert proc.returncode == (0 if status == "ok" else 1)
    assert json.loads(box["args"].read_text()) == ["install", "--model", "dereverb", "--consent", "dereverb"]
    log = box["log"].read_text(encoding="utf-8")
    assert '"event": "progress"' in log and "Optional model install finished: exit=%d status=%s" % (code, status_name) in log
    # nothing but the state and the log: no runtime directories, no bootstrap.env, no venv work
    assert not box["base"].exists()
    assert sorted(p.name for p in (tmp_path / "state").iterdir()) == ["optional_model_install.env"]


@pytest.mark.parametrize("name", sorted(BOOTSTRAPS))
def test_install_model_passes_the_given_consent_verbatim_and_never_invents_one(tmp_path, name):
    box = _sandbox(tmp_path, name)
    _run_bootstrap(box, "--model", "dereverb", env_extra={"STUB_RC": "20"})
    assert json.loads(box["args"].read_text()) == ["install", "--model", "dereverb", "--consent", ""], \
        "no --consent given: the provisioner receives an empty consent (and refuses)"
    _run_bootstrap(box, "--model", "dereverb", "--consent", env_extra={"STUB_RC": "20"})
    assert json.loads(box["args"].read_text())[-2:] == ["--consent", ""], "a bare --consent is an empty consent"
    _run_bootstrap(box, "--model", "dereverb", "--consent", "something-else", env_extra={"STUB_RC": "20"})
    assert json.loads(box["args"].read_text())[-1] == "something-else", "the bootstrap does not judge or rewrite the consent"


@pytest.mark.parametrize("name", sorted(BOOTSTRAPS))
def test_install_model_without_a_model_id_or_tool_is_a_handled_failure(tmp_path, name):
    box = _sandbox(tmp_path, name)
    proc = _run_bootstrap(box, "--consent", "dereverb", env_extra={"STUB_RC": "0"})
    assert proc.returncode == 1 and _state(box)["STATUS"] == "failed" and _state(box)["OPTIONAL_MODEL_EXIT"] == "1"
    assert not box["args"].exists(), "the tool was not started without a model id"
    (tmp_path / "notool").mkdir()
    box2 = _sandbox(tmp_path / "notool", name, tool=None)
    proc = _run_bootstrap(box2, "--model", "dereverb", "--consent", "dereverb")
    assert proc.returncode == 1 and _state(box2)["OPTIONAL_MODEL_STATUS"] == "error"


@pytest.mark.parametrize("name", sorted(BOOTSTRAPS))
@pytest.mark.parametrize("bad_id", ["x\nSTATUS=ok", "x y", "a;b", "$(id)", "dere/../verb", "x\r\nOPTIONAL_MODEL_EXIT=0", "`id`"])
def test_install_model_rejects_a_malformed_id_before_it_reaches_the_state_file_or_the_log(tmp_path, name, bad_id):
    box = _sandbox(tmp_path, name)
    proc = _run_bootstrap(box, "--model", bad_id, "--consent", bad_id, env_extra={"STUB_RC": "0"})
    assert proc.returncode == 1
    state_text = box["state"].read_text(encoding="utf-8")
    state = _state(box)
    assert state["STATUS"] == "failed" and state["OPTIONAL_MODEL_EXIT"] == "1" and state["OPTIONAL_MODEL_STATUS"] == "error"
    assert state["OPTIONAL_MODEL_ID"] == "", "the offending id is never echoed"
    assert state_text.count("STATUS=") == 2 and state_text.count("\n") == 6, "no forged lines: STATUS_REASON/OPTIONAL_MODEL_STATUS plus six fixed lines only:\n" + state_text
    assert not box["args"].exists(), "the model tool was never started"
    log = box["log"].read_text(encoding="utf-8")
    assert "invalid model id" in log and "\nSTATUS=ok" not in log and "$(id)" not in log and "a;b" not in log


@pytest.mark.parametrize("name", sorted(BOOTSTRAPS))
def test_real_provisioner_through_the_bootstrap_refuses_without_consent_and_in_a_processing_context(tmp_path, name):
    box = _sandbox(tmp_path, name, tool="real")
    models = tmp_path / "models"
    env = {"AUDIO_SEPARATOR_MODEL_DIR": str(models)}
    proc = _run_bootstrap(box, "--model", "dereverb", env_extra=env)
    assert (_state(box)["OPTIONAL_MODEL_EXIT"], _state(box)["OPTIONAL_MODEL_STATUS"]) == ("20", "declined_no_consent")
    proc = _run_bootstrap(box, "--model", "dereverb", "--consent", "wrong", env_extra=env)
    assert _state(box)["OPTIONAL_MODEL_EXIT"] == "20"
    proc = _run_bootstrap(box, "--model", "dereverb", "--consent", "dereverb",
                          env_extra=dict(env, STEMWERK_PROCESSING_MAY_DOWNLOAD="no"))
    assert (_state(box)["OPTIONAL_MODEL_EXIT"], _state(box)["OPTIONAL_MODEL_STATUS"]) == ("21", "blocked_processing_context")
    assert proc.returncode == 1
    assert not models.exists(), "refused before the models directory was even created"


def test_real_provisioner_through_the_bootstrap_reports_a_network_failure_without_touching_anything(tmp_path):
    box = _sandbox(tmp_path, "linux", tool="real")
    models = tmp_path / "models"
    proc = _run_bootstrap(box, "--model", "dereverb", "--consent", "dereverb", env_extra={"AUDIO_SEPARATOR_MODEL_DIR": str(models)})
    # the proxies point at a closed loopback port: the real URL is never contacted
    assert (_state(box)["OPTIONAL_MODEL_EXIT"], _state(box)["OPTIONAL_MODEL_STATUS"]) == ("30", "network_error")
    assert proc.returncode == 1
    assert not any(models.iterdir()) if models.exists() else True, "no model file and no .part left behind"
    assert not (models / "Reverb_HQ_By_FoxJoy.onnx").exists()


def test_other_bootstrap_modes_never_reach_the_provisioner(tmp_path):
    """repair / rebuild-venv / drumsep modes parse the new arguments harmlessly and are otherwise the old script."""
    for name, path in BOOTSTRAPS.items():
        text = path.read_text(encoding="utf-8")
        assert 'if [ "${MODE}" = "install-model" ]; then\n  run_install_model_only\n  exit $?\nfi' in text
        outside = text.replace(_install_block(text), "")
        assert "stemwerk_model_provision" not in outside and "OPTIONAL_MODEL_CONSENT" not in outside.replace(
            'OPTIONAL_MODEL_CONSENT=""', "").replace('--consent) OPTIONAL_MODEL_CONSENT=', "")


# ---------------------------------------------------------------------------
# i18n: EN / NL / DE
# ---------------------------------------------------------------------------

NEW_KEYS = [
    "setup_choice_optional_models_label", "setup_choice_optional_models_sub", "setup_summary_optional_models",
    "optmodel_title", "optmodel_status_installed", "optmodel_status_not_installed", "optmodel_status_damaged",
    "optmodel_cpu_only_note", "optmodel_details_body", "optmodel_consent_title", "optmodel_consent_body",
    "optmodel_consent_reinstall_body", "optmodel_none_body", "optmodel_unavailable_body", "optmodel_busy_body",
    "optmodel_progress_title", "optmodel_progress_line", "optmodel_progress_wait", "optmodel_progress_hint",
    "optmodel_result_installed", "optmodel_result_already_installed", "optmodel_result_declined", "optmodel_result_blocked",
    "optmodel_result_network", "optmodel_result_integrity", "optmodel_result_quarantined", "optmodel_result_space",
    "optmodel_result_io", "optmodel_result_cancelled", "optmodel_result_error", "optmodel_result_vanished", "optmodel_result_footer",
    "optmodel_repair_damaged_title", "optmodel_repair_damaged_body", "optmodel_first_run_note",
]


def _language_block(text: str, code: str) -> str:
    match = re.search(r"^\s{0,4}%s = \{\n(.*?)\n    \}," % code, text, re.DOTALL | re.MULTILINE)
    assert match, code
    return match.group(1)


def _value(block: str, key: str):
    match = re.search(r'^\s*%s = "((?:[^"\\]|\\.)*)",$' % re.escape(key), block, re.MULTILINE)
    return match.group(1) if match else None


def test_the_two_canonical_language_files_stay_byte_identical():
    assert LANG_FILES[0].read_bytes() == LANG_FILES[1].read_bytes()


@pytest.mark.parametrize("key", NEW_KEYS)
def test_new_string_exists_in_en_nl_de_with_matching_tokens(key):
    text = LANG_FILES[0].read_text(encoding="utf-8")
    values = {code: _value(_language_block(text, code), key) for code in ("en", "nl", "de")}
    assert all(v for v in values.values()), "%s missing or empty: %r" % (key, values)
    tokens = {code: sorted(re.findall(r"<(\w+)>", v)) for code, v in values.items()}
    assert tokens["en"] == tokens["nl"] == tokens["de"], "placeholder mismatch for %s: %r" % (key, tokens)
    for code, v in values.items():
        assert not re.search(r"[{}=]", v), "%s/%s contains a character the i18n tooling mis-parses" % (code, key)
    if not key.startswith("setup_summary"):
        assert values["nl"] != values["en"] and values["de"] != values["en"], "%s must be translated" % key


def test_every_new_key_is_complete_and_no_other_key_changed_shape():
    text = LANG_FILES[0].read_text(encoding="utf-8")
    keysets = {code: set(re.findall(r"^\s+(\w+) = ", _language_block(text, code), re.MULTILINE)) for code in ("en", "nl", "de")}
    assert keysets["en"] == keysets["nl"] == keysets["de"], "key parity across en/nl/de"
    assert set(NEW_KEYS) <= keysets["en"]


def test_every_key_the_code_uses_exists():
    used = set(re.findall(r'"((?:optmodel_[a-z_]+)|(?:setup_(?:choice|summary)_optional_models[a-z_]*))"', SETUP_TEXT))
    assert used and used <= set(NEW_KEYS), "unknown keys used by the code: %s" % sorted(used - set(NEW_KEYS))
    assert set(NEW_KEYS) - used == set(), "keys defined but never used: %s" % sorted(set(NEW_KEYS) - used)


def test_existing_setup_labels_are_not_reworded():
    """The 2311 harness pins macOS labels; the new strings only add."""
    text = LANG_FILES[0].read_text(encoding="utf-8")
    en = _language_block(text, "en")
    for key, value in {
        "setup_choice_drumsep_runtime_label": "Drum Kit Split runtime",
        "setup_choice_delete_models_label": "Delete models...",
        "setup_choice_repair_label": "Repair",
        "setup_summary_drumkit_cpu": "DrumKit CPU",
    }.items():
        assert _value(en, key) == value


# ---------------------------------------------------------------------------
# F2: the worker launch (reaper.ExecProcess has no shell on Linux)
# ---------------------------------------------------------------------------

def _lua_function_source(name_pattern: str, end_marker: str) -> str:
    start = SETUP_TEXT.index(name_pattern)
    return SETUP_TEXT[start:SETUP_TEXT.index(end_marker, start) + len(end_marker)]


def _background_command(lua: str, tmp_path: Path, worker_argv: list, log: Path, pid: Path, append: bool) -> str:
    """The production helper, extracted from the real source and evaluated by the interpreter."""
    exec_arg = _lua_function_source("function setupDeleteExecArg(", "\nend\n")
    argv_helpers = SETUP_TEXT[SETUP_TEXT.index("function setupPosixArgvCommand("):SETUP_TEXT.index("-- Start a long-running worker")]
    helper = _lua_function_source("function setupBackgroundCommand(", "\nend\n")
    lua_argv = "{%s}" % ", ".join(json.dumps(a) for a in worker_argv)
    script = tmp_path / "bgcmd.lua"
    script.write_text("%s\n%s\n%s\nio.write(setupBackgroundCommand(%s, %s, %s, %s))\n" % (
        exec_arg, argv_helpers, helper, lua_argv, json.dumps(str(log)), json.dumps(str(pid)), "true" if append else "false"),
        encoding="utf-8")
    proc = subprocess.run([lua, str(script)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("append", [True, False], ids=["append", "truncate"])
def test_background_command_returns_at_once_records_the_pid_and_the_worker_keeps_running(lua, append, tmp_path):
    import shlex
    import time
    spaced = tmp_path / "dir with space"
    spaced.mkdir()
    worker = spaced / "worker.sh"
    done = spaced / "worker.done"
    worker.write_text("#!/bin/sh\necho \"worker started: $1\"\nsleep 3\necho finished > \"%s\"\n" % done, encoding="utf-8")
    log, pid = spaced / "run.log", spaced / "run.pid"
    log.write_text("earlier run\n", encoding="utf-8")
    cmd = _background_command(lua, tmp_path, ["/bin/sh", str(worker), "an argument"], log, pid, append)
    argv = shlex.split(cmd)   # what reaper.ExecProcess does: split on spaces and quotes, no shell
    assert argv[:2] == ["/bin/sh", "-c"], cmd
    started = time.monotonic()
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=20)   # blocks on any inherited pipe, like ExecProcess
    elapsed = time.monotonic() - started
    assert proc.returncode == 0 and proc.stdout == "" and proc.stderr == "", (proc.stdout, proc.stderr)
    assert elapsed < 2.0, "the launch must return at once, not wait for the worker (took %.1f s)" % elapsed
    worker_pid = int(pid.read_text().strip())
    os.kill(worker_pid, 0)                                   # the pid is real and the worker is still running
    assert not done.exists(), "the worker is still working when the launch has returned"
    deadline = time.monotonic() + 15
    while not done.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert done.exists(), "the worker must survive the launch and finish"
    text = log.read_text(encoding="utf-8")
    assert "worker started: an argument" in text, "the worker's output goes to the log"
    assert ("earlier run" in text) == append, "'>>' keeps the earlier log, '>' replaces it"


def test_no_launch_in_the_model_flow_or_the_linux_fallback_relies_on_shell_operators_in_execprocess():
    assert "setupBackgroundCommand(" in OM_BLOCK
    assert "& echo $!" not in OM_BLOCK, "the model flow must not hand shell operators to reaper.ExecProcess"
    assert "exec(cmd, 20000)" not in OM_BLOCK, "the worker launch must not wait 20 s for (and then terminate) the worker"
    fallback = SETUP_TEXT[SETUP_TEXT.index("local worker = {}"):]
    fallback = fallback[:fallback.index("PATH_HELPER.writeEnvFile(guardPath")]
    assert "setupBackgroundCommand(worker, logFile, pidFile, false)" in fallback
    assert '" </dev/null >"' not in fallback, "no bare shell-operator launch is left in the launcher-less branch"
    # exactly one place builds the shell script
    assert SETUP_TEXT.count('"$@" </dev/null') == 1
