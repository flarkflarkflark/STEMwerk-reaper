"""H3b: detect leftover delete trash at Setup start and offer ONE consented, guarded cleanup.

Released STEMwerk (v2.3.1.x) could leave orphaned trash behind after "Delete models" / "Delete runtime"
(see test_h3_delete_launch.py for the defect itself). H3b finds exactly those folders at Setup start on
Linux and macOS, asks once, and only on a Yes reuses the H3 guarded background delete. Nothing is ever
removed without that Yes.

The behaviour is tested by tests/support/run_leftover_trash_h3b_headless.lua against the PLATFORM-FAITHFUL
ExecProcess model of tests/support/execprocess_model.py (no shell, literal argv, terminated at the timeout,
macOS without PATH search), with disposable fake trees only. No network.
"""

from __future__ import annotations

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
SETUP = REAPER / "_internal" / "STEMwerk_Setup_Internal.lua"
HARNESS = ROOT / "tests" / "support" / "run_leftover_trash_h3b_headless.lua"
LANG_FILES = [ROOT / "i18n" / "languages.lua", REAPER / "i18n" / "languages.lua"]

_DEAD = "http://127.0.0.1:1"
DEAD_PROXY_ENV = {"HTTPS_PROXY": _DEAD, "https_proxy": _DEAD, "HTTP_PROXY": _DEAD, "http_proxy": _DEAD,
                  "ALL_PROXY": _DEAD, "all_proxy": _DEAD, "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}

LUAS = [pytest.param(path, id=name) for name in ("lua", "luajit") if (path := shutil.which(name))]
needs_lua = pytest.mark.skipif(not LUAS, reason="no Lua interpreter available")

SETUP_TEXT = SETUP.read_text(encoding="utf-8")
NEW_KEYS = ["setup_leftover_trash_prompt", "setup_leftover_trash_size_unknown", "setup_leftover_trash_started",
            "setup_leftover_trash_partial", "setup_leftover_trash_changed", "setup_leftover_trash_uncertain"]

SLOW_RM = """#!/bin/sh
# slow rm shim (test only): while $H3B_TMP/slow.flag exists, delete operand folders entry by entry
if [ -n "$H3B_TMP" ] && [ -e "$H3B_TMP/slow.flag" ]; then
  for a in "$@"; do
    case "$a" in -*) continue;; esac
    if [ -d "$a" ] && [ ! -L "$a" ]; then
      for c in "$a"/* "$a"/.[!.]*; do
        [ -e "$c" ] || [ -L "$c" ] || continue
        if [ -d "$c" ] && [ ! -L "$c" ]; then
          for g in "$c"/* "$c"/.[!.]*; do
            [ -e "$g" ] || [ -L "$g" ] || continue
            /bin/rm -rf -- "$g"; sleep 0.05
          done
        fi
        /bin/rm -rf -- "$c"
      done
    fi
    /bin/rm -rf -- "$a"
  done
  exit 0
fi
exec /bin/rm "$@"
"""

SCENARIOS = [
    "no-leftovers-means-no-prompt-and-no-side-effects",
    "one-leftover-asks-exactly-once-and-no-keeps-everything",
    "several-leftovers-have-the-right-count-and-size",
    "yes-launches-the-guarded-cleanup-once-per-folder",
    "the-answer-survives-a-restart-and-a-changed-set-asks-again",
    "a-changed-missing-or-unsafe-target-after-consent-fails-closed",
    "only-exact-trash-shapes-are-eligible",
    "the-shell-listing-is-only-a-proposal",
    "unsafe-and-foreign-runtime-bases-are-rejected",
    "a-launch-failure-is-reported-truthfully-and-never-retried",
    "large-trees-do-not-block-the-ui-and-the-size-is-bounded",
    "awkward-names-are-handled-or-refused-safely",
    "h3-delete-models-and-runtime-are-unchanged-and-independent",
    "consent-is-fresh-after-a-failed-partial-or-interrupted-cleanup",
    "a-reopened-setup-during-an-active-cleanup-is-silent-and-starts-no-second-job",
    "a-stale-busy-state-never-suppresses-the-question-for-long",
    "the-refusal-is-bound-to-the-folder-identity",
    "the-disk-usage-is-only-shown-when-it-is-complete-and-exact",
    "the-prompt-and-the-reports-are-translated",
    "the-setup-startup-path-asks-once-and-keeps-the-normal-flow",
]
HARNESS_MARKERS = (["PASS " + name for name in SCENARIOS] + ["PASS %s [macos]" % name for name in SCENARIOS]
                   + ["ALL PASS run_leftover_trash_h3b_headless"])


def _run_harness(lua: str, tmp_path: Path, root: Path = ROOT, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    shim = tmp_path / "shim"
    shim.mkdir()
    rm = shim / "rm"
    rm.write_text(SLOW_RM, encoding="utf-8")
    rm.chmod(rm.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    home = tmp_path / "home"
    work = tmp_path / "work"
    for d in (home, work, tmp_path / "xdg", tmp_path / "cache"):
        d.mkdir()
    env = {
        "PATH": "%s:%s" % (shim, os.environ.get("PATH", "/usr/bin:/bin")),
        "HOME": str(home), "XDG_DATA_HOME": str(tmp_path / "xdg"), "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "H3B_TMP": str(work), "H3B_EXECPROC": str(root / "tests" / "support" / "execprocess_model.py"), "H3B_PYTHON": sys.executable,
    }
    env.update(DEAD_PROXY_ENV)
    env.update(extra_env or {})
    return subprocess.run([lua, str(root / "tests" / "support" / "run_leftover_trash_h3b_headless.lua")], cwd=root, capture_output=True,
                          text=True, env=env, timeout=900)


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
def test_leftover_trash_headless(lua, tmp_path):
    result = _run_harness(lua, tmp_path)
    assert result.returncode == 0, "H3b headless harness failed:\n%s\n%s" % (result.stdout, result.stderr)
    for marker in HARNESS_MARKERS:
        assert marker in result.stdout, "missing marker: %s\n%s" % (marker, result.stdout)


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
def test_the_startup_trace_differs_from_the_baseline_only_by_the_one_prompt(lua, tmp_path):
    """Without leftovers (and for a declined first run) the start-up path is exactly the pre-H3b path."""
    result = _run_harness(lua, tmp_path, extra_env={"H3B_TRACE_ONLY": "1"})
    assert result.returncode == 0, result.stdout + result.stderr
    traces = [line for line in result.stdout.splitlines() if line.startswith("TRACE ")]
    # the numbers below are the ones the UNPATCHED baseline (9d4908afd) produces for the same scenarios, ExtState traffic included
    assert "TRACE linux no-leftovers boxes=[] defers=1 menuTickDefers=1 gfxInit=1 extWrites=7" in traces, traces
    assert "TRACE macos no-leftovers boxes=[] defers=1 menuTickDefers=1 gfxInit=1 extWrites=5" in traces, traces
    assert "TRACE linux first-run-declined boxes=[4] defers=0 menuTickDefers=0 gfxInit=0 extWrites=7" in traces, traces
    assert "TRACE macos first-run-declined boxes=[4] defers=0 menuTickDefers=0 gfxInit=0 extWrites=5" in traces, traces
    # with leftovers on existing runtime: no blocking msgBox; opens in-window leftover-trash modal and acquires busy lease
    assert "TRACE linux leftovers-present boxes=[] defers=1 menuTickDefers=1 gfxInit=1 extWrites=9" in traces, traces
    assert "TRACE macos leftovers-present boxes=[] defers=1 menuTickDefers=1 gfxInit=1 extWrites=7" in traces, traces


# ---------------------------------------------------------------------------
# Strings: EN/NL/DE complete, both copies identical
# ---------------------------------------------------------------------------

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
    assert all(values.values()), "%s missing or empty: %r" % (key, values)
    tokens = {code: sorted(re.findall(r"<(\w+)>", v)) for code, v in values.items()}
    assert tokens["en"] == tokens["nl"] == tokens["de"], "placeholder mismatch for %s: %r" % (key, tokens)
    assert values["nl"] != values["en"] and values["de"] != values["en"], "%s must be translated" % key
    for code, v in values.items():
        assert not re.search(r"[{}=]", v), "%s/%s contains a character the i18n tooling mis-parses" % (code, key)


def _words(text: str):
    return re.findall(r"[a-zA-ZäöüÄÖÜß]+", re.sub(r"<\w+>", " ", text.replace("\\n", " ")))


@pytest.mark.parametrize("key", NEW_KEYS)
def test_nl_and_de_texts_are_really_translated_not_partly_english(key):
    """No run of four consecutive English words (placeholders and product names aside) may survive in NL / DE."""
    text = LANG_FILES[0].read_text(encoding="utf-8")
    en = [w.lower() for w in _words(_value(_language_block(text, "en"), key))]
    grams = {tuple(en[i:i + 4]) for i in range(len(en) - 3)}
    for code in ("nl", "de"):
        other = [w.lower() for w in _words(_value(_language_block(text, code), key))]
        shared = [g for g in (tuple(other[i:i + 4]) for i in range(len(other) - 3)) if g in grams]
        assert not shared, "%s/%s still contains English text: %r" % (code, key, shared)


def test_prompt_placeholders_and_key_parity():
    text = LANG_FILES[0].read_text(encoding="utf-8")
    for code in ("en", "nl", "de"):
        prompt = _value(_language_block(text, code), "setup_leftover_trash_prompt")
        assert sorted(re.findall(r"<(\w+)>", prompt)) == ["count", "folders", "size"], code
        assert "Yes" in prompt or "Ja" in prompt, "the question names the answer that removes anything (%s)" % code
    keysets = {code: set(re.findall(r"^\s+(\w+) = ", _language_block(text, code), re.MULTILINE)) for code in ("en", "nl", "de")}
    assert keysets["en"] == keysets["nl"] == keysets["de"], "key parity across en/nl/de"
    assert set(NEW_KEYS) <= keysets["en"]
    used = set(re.findall(r'"(setup_leftover_trash_\w+)"', SETUP_TEXT))
    assert used == set(NEW_KEYS), sorted(used ^ set(NEW_KEYS))


def test_existing_h3_strings_are_preserved():
    text = LANG_FILES[0].read_text(encoding="utf-8")
    for key in ("setup_delete_models_bg_done", "setup_delete_runtime_bg_done", "setup_delete_bg_failed", "setup_delete_trash_refused"):
        for code in ("en", "nl", "de"):
            assert _value(_language_block(text, code), key), (code, key)


def test_the_messages_never_claim_that_anything_has_already_been_removed_or_finished():
    text = LANG_FILES[0].read_text(encoding="utf-8")
    claims = {"en": r"\b(has|have) been (removed|deleted|cleaned)\b|\bwere (removed|deleted)\b|\bcleanup (is|was) (done|finished|complete)",
              "nl": r"\bis (opgeruimd|verwijderd|gewist)\b|\bzijn (opgeruimd|verwijderd|gewist)\b",
              "de": r"\bwurde[n]? (entfernt|gelöscht)\b"}
    for key in ("setup_leftover_trash_prompt", "setup_leftover_trash_started", "setup_leftover_trash_partial", "setup_leftover_trash_uncertain"):
        for code, pattern in claims.items():
            value = _value(_language_block(text, code), key)
            assert not re.search(pattern, value, re.MULTILINE), "%s/%s claims completion: %s" % (code, key, value)


# ---------------------------------------------------------------------------
# Source pins (what the headless run cannot see)
# ---------------------------------------------------------------------------

BLOCK_START = SETUP_TEXT.index("-- H3b: leftover trash of the released delete defect.")
BLOCK_END = SETUP_TEXT.index("\nend\n", SETUP_TEXT.index("function setupLeftoverTrashOffer(")) + 5
BLOCK = SETUP_TEXT[BLOCK_START:BLOCK_END]
BLOCK_CODE = "\n".join(line for line in BLOCK.splitlines() if not line.lstrip().startswith("--"))


def _function(name: str) -> str:
    """Source of a (global, local or assigned) function; ends at the first `end` with the opening indentation."""
    match = re.search(r"^( *)(?:local )?(?:function %s\(|%s = function\()" % (name, name), SETUP_TEXT, re.MULTILINE)
    assert match, name
    start = match.start()
    return SETUP_TEXT[start:SETUP_TEXT.index("\n%send\n" % match.group(1), start) + len(match.group(1)) + 5]


def test_the_block_declares_no_top_level_local_and_adds_no_module():
    assert not re.search(r"^local ", BLOCK_CODE, re.MULTILINE), "this file is at the 200-local limit"
    assert not re.search(r"(dofile|require)\(", BLOCK_CODE)


def test_the_only_deleting_primitive_is_the_h3_guarded_launch():
    assert BLOCK_CODE.count("setupStartTrashDelete(") == 1
    # the only place the text "rm -rf" occurs is the liveness MATCH in setupLeftoverTrashActive (it reads a process list, it runs nothing)
    deleting = BLOCK_CODE.replace(_function("setupLeftoverTrashActive"), "")
    for forbidden in ("os.remove", "io.popen", "os.execute", "rm -rf", "rm -r", "os.rename", "rmdir", "removeDirRecursive"):
        assert forbidden not in deleting, forbidden
    assert "exec(" not in _function("setupLeftoverTrashActive").replace('exec("/bin/sh -c \'ps -A -o args= 2>/dev/null\' sh", 8000)', "")
    # discovery never recurses: no find, no tree walk
    assert "find " not in BLOCK_CODE and "-R" not in BLOCK_CODE


def test_every_candidate_goes_through_the_h3_guard_including_the_h2_rejected_base_rule():
    discover = _function("setupLeftoverTrashDiscover")
    assert "setupDeleteGuard(loc.kind, loc.source, path, runtime)" in discover
    locations = _function("setupLeftoverTrashLocations")
    assert "runtime.rejectedOverride" in locations and "if rejected then" in locations
    assert 'OS ~= "Linux" and OS ~= "macOS"' in locations


def test_the_scripts_are_constant_text_with_positional_parameters_only():
    discover = _function("setupLeftoverTrashDiscover")
    script = discover[discover.index("local script ="):discover.index("for _, loc in ipairs(locations)")]
    # the script expression is nothing but Lua string literals joined by '..' (no variable, no call)
    literals = re.findall(r"'([^']*)'", script)
    assert len(literals) == 3, literals
    leftover = re.sub(r"'[^']*'", "", script).replace("local script =", "")
    assert re.fullmatch(r"[\s.]*", leftover), "only literals and '..' in the script text: %r" % leftover
    body = "".join(literals)
    assert "'" not in body and "$d" in body and "$p" in body and "$f" in body
    assert "rm" not in body.split() and "rm -" not in body, "the listing script never deletes"
    # the caller values travel as positional parameters of an absolute /bin/sh
    assert 'exec("/bin/sh -c \'" .. script .. "\' sh " .. parentArg .. " " .. kindArg, 5000)' in discover
    measure = _function("setupLeftoverTrashMeasureKb")
    assert """exec("/bin/sh -c 'du -sk -- \\"$@\\" 2>/dev/null' sh " .. table.concat(args, " "), 6000)""" in measure
    # the listing and the size use absolute programs only (a bare program name never starts on macOS)
    for text in (discover, measure):
        assert re.findall(r'exec\("([^ ]+)', text) == ["/bin/sh"]


def test_the_cleanup_revalidates_the_exact_set_before_the_first_launch():
    cleanup = _function("setupLeftoverTrashCleanup")
    assert cleanup.index("setupLeftoverTrashPending(runtime)") < cleanup.index("setupLeftoverTrashSameSet(consented, current)") < cleanup.index("setupStartTrashDelete(")
    assert "#consented == 0" in cleanup and "not current" in cleanup, "an empty set and an undecidable job state fail closed"
    same = _function("setupLeftoverTrashSameSet")
    assert "inode" in same and "path" in same and "kind" in same and "#a ~= #b" in same


def test_only_a_refusal_is_remembered_and_a_yes_is_never_stored():
    ask = _function("setupLeftoverTrashAsk")
    assert ask.count("setupLeftoverTrashRememberRefusal(set)") == 1
    accept = ask[ask.index("local function acceptLeftoverTrash"):ask.index("local function declineLeftoverTrash")]
    assert "Remember" not in accept and "setExt" not in accept and "SetExtState" not in accept, "a Yes writes nothing"
    assert ask.index("setupLeftoverTrashMeasureKb(set)") < ask.index("setupOpenConfirmModal(") < ask.index("msgBox(") < ask.index("answer == 6")
    assert "leftoverTrashAnswered" not in SETUP_TEXT, "the v1 'answered' memory is gone"
    assert BLOCK_CODE.count('setExt("leftoverTrashRefused"') == 1 and BLOCK_CODE.count("setExt(") == 1
    inner = _function("setupLeftoverTrashOfferInner")
    assert "setupLeftoverTrashMeasureKb" not in inner, "a refused set is never measured"
    assert inner.index("setupLeftoverTrashPending(runtime)") < inner.index("setupLeftoverTrashIsRefused(set)") < inner.index("pcall(setupLeftoverTrashAsk, runtime, set, lease, measured)")


def test_the_refusal_identity_is_path_plus_directory_identity():
    ident = _function("setupLeftoverTrashId")
    assert "item.path" in ident and "item.inode" in ident
    assert "setupLeftoverTrashId(item)" in _function("setupLeftoverTrashIsRefused")
    assert "setupLeftoverTrashId(item)" in _function("setupLeftoverTrashRememberRefusal")
    # the identity must not contain anything that changes while a folder is emptied (size, mtime, file count)
    assert not re.search(r"\b(size|mtime|count|kb|time)\b", ident), ident


def test_job_state_comes_from_a_live_process_list_with_constant_script_and_fails_closed():
    active = _function("setupLeftoverTrashActive")
    assert """exec("/bin/sh -c 'ps -A -o args= 2>/dev/null' sh", 8000)""" in active
    assert "if rc ~= 0 or not out:find(\"%S\") then return nil end" in active
    assert '"rm -rf -- " .. item.path' in active and "background cleanup finished" in active
    pending = _function("setupLeftoverTrashPending")
    assert pending.index("#set == 0") < pending.index("setupLeftoverTrashActive(set)"), "no process list without leftovers"
    assert "if not active then return nil" in pending
    inner = _function("setupLeftoverTrashOfferInner")
    assert 'return "unknown"' in inner and 'return "active"' in inner


def test_the_disk_usage_must_be_complete_and_exact():
    measure = _function("setupLeftoverTrashMeasureKb") + _function("setupLeftoverTrashParseKb")
    assert "local rc, out = exec(" in measure and "if rc ~= 0 then return nil end" in measure
    assert "if not kb or sizes[path] then return nil end" in measure and "if lines ~= #set then return nil end" in measure
    assert measure.count(", 6000)") == 1, "the bounded timeout is unchanged"


def test_there_is_exactly_one_entry_point_in_the_setup_start_and_none_elsewhere():
    outside = SETUP_TEXT[:BLOCK_START] + SETUP_TEXT[BLOCK_END:]
    calls = re.findall(r"setupLeftoverTrashOffer\(", outside)
    assert calls == ["setupLeftoverTrashOffer(", "setupLeftoverTrashOffer("], calls
    first_run_call = outside.index("setupLeftoverTrashOffer(runtime, { skipMeasurement = true })")
    menu_start = outside.index("startExistingRuntimeSetupMenu(runtime, separatorScript)", first_run_call)
    existing_call = outside.index("setupLeftoverTrashOffer(runtime)", menu_start)
    assert first_run_call < menu_start < existing_call
    # both startup paths sit after the H2 refusal flow and behind a Linux/macOS check
    assert outside.rindex("if runtime.rejectedOverride then", 0, first_run_call) < first_run_call
    assert 'not runtimeLooksPresent(runtime)' in outside[first_run_call - 250:first_run_call]
    # never from Repair, the menu tick or the delete flows
    for name in ("existingRuntimeSetupMenuTick", "startLinuxSetup", "linuxSetupTick", "verifyExistingSetup"):
        assert "setupLeftoverTrashOffer(" not in _function(name), name
    for name in ("deleteDownloadedModels", "deleteRuntimeBase"):
        body = SETUP_TEXT[SETUP_TEXT.index("local function %s(" % name):]
        assert "setupLeftoverTrashOffer(" not in body[:body.index("\nend\n")], name


def test_no_window_defer_or_mouse_state_is_involved():
    for token in ("reaper.defer", "gfx.", "mouseWasDown"):
        assert token not in BLOCK_CODE, token
    # H3b may only reference SETUP_MENU to attach its reusable in-window modal (never directly driving gfx/defer)
    assert "setupOpenConfirmModal(context.menu" in BLOCK_CODE


def test_a_failure_inside_never_stops_setup_and_is_never_retried():
    offer = _function("setupLeftoverTrashOffer")
    assert "pcall(setupLeftoverTrashOfferInner, runtime, options)" in offer and offer.count("setupLeftoverTrashOfferInner") == 1
    assert "appendDeleteAudit(" in offer and "return \"error\"" in offer, "logged, never retried"
    inner = _function("setupLeftoverTrashOfferInner")
    # Discovery, liveness and refusal precede any ownership writes; no extra no-leftover state.
    assert inner.index("setupLeftoverTrashPending(runtime)") < inner.index("setupLeftoverTrashIsRefused(set)") < inner.index("setupLeftoverTrashAcquireLease()")
    acquire = _function("setupLeftoverTrashAcquireLease")
    assert acquire.count("reaper.SetExtState(EXT_SECTION") == 2
    assert '"leftoverTrashLeaseSerial", nextSerial, false)' in acquire
    assert '"leftoverTrashBusy", lease.raw, false)' in acquire
    assert 'math.abs(now - lease.since) < 600' in _function("setupLeftoverTrashLeaseFresh")
    release = _function("setupLeftoverTrashReleaseLease")
    assert release.index('~= lease.raw then return false') < release.index('"leftoverTrashBusy", "", false)')
    assert 'return reaper.GetExtState(EXT_SECTION, "leftoverTrashBusy") == ""' in release
    standalone = inner[inner.index("local ok, outcome = pcall(setupLeftoverTrashAsk, runtime, set, lease, measured)"):]
    assert standalone.index("pcall(setupLeftoverTrashAsk, runtime, set, lease, measured)") < standalone.index("setupLeftoverTrashReleaseLease(lease, false)") < standalone.index("error(outcome, 0)")
    asynchronous = inner[inner.index("if SETUP_MENU and SetupOperations then"):inner.index("local ok, outcome = pcall(setupLeftoverTrashAsk")]
    assert asynchronous.index("pcall(SetupOperations.measure") < asynchronous.index("setupLeftoverTrashReleaseLease(lease, false)") < asynchronous.index("error(outcome, 0)")
    assert "DeleteExtState" not in BLOCK_CODE, "the busy flag is released with an empty value, not deleted"
    assert "setExt(" not in acquire and "getExt(" not in acquire, "ownership is never persisted"
