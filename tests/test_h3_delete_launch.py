"""H3: "Delete models" / "Delete runtime" must really delete on Linux AND macOS (ExecProcess has no shell).

reaper.ExecProcess runs no shell on Linux and on macOS, and on macOS it does not search PATH either.
The old `exec("rm -rf <trash> >/dev/null 2>&1 &", 1000)` therefore ran rm in the FOREGROUND with the
operators as extra operands and ExecProcess terminated it after 1 s on Linux (a big trash folder, already
moved there, stayed half deleted), and on macOS the bare `rm` never started at all (everything stayed
behind). The fix launches the delete through the absolute `/bin/sh -c '<constant script>'` with the paths as
positional parameters, guards the target, and tells the truth in the UI.

Everything here runs against a PLATFORM-FAITHFUL ExecProcess model (tests/support/execprocess_model.py: no
shell, literal argv, quotes group, no escapes, terminated at the timeout; Linux = PATH search, macOS = no
PATH search, a bare program name returns -999), never shlex, and really executes what the production code
launches. No network.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts" / "reaper"
SETUP = REAPER / "_internal" / "STEMwerk_Setup_Internal.lua"
HARNESS = ROOT / "tests" / "support" / "run_delete_launch_h3_headless.lua"
MODEL = ROOT / "tests" / "support" / "execprocess_model.py"
LANG_FILES = [ROOT / "i18n" / "languages.lua", REAPER / "i18n" / "languages.lua"]

_DEAD = "http://127.0.0.1:1"
DEAD_PROXY_ENV = {"HTTPS_PROXY": _DEAD, "https_proxy": _DEAD, "HTTP_PROXY": _DEAD, "http_proxy": _DEAD,
                  "ALL_PROXY": _DEAD, "all_proxy": _DEAD, "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}

LUAS = [pytest.param(path, id=name) for name in ("lua", "luajit") if (path := shutil.which(name))]
needs_lua = pytest.mark.skipif(not LUAS, reason="no Lua interpreter available")

SETUP_TEXT = SETUP.read_text(encoding="utf-8")
NEW_KEYS = ["setup_delete_models_bg_done", "setup_delete_runtime_bg_done", "setup_delete_bg_failed", "setup_delete_trash_refused"]

SLOW_RM = """#!/bin/sh
# slow rm shim (test only): while $H3_TMP/slow.flag exists, delete operand folders entry by entry
if [ -n "$H3_TMP" ] && [ -e "$H3_TMP/slow.flag" ]; then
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

HARNESS_MARKERS = [
    "PASS execprocess-model-is-faithful-to-the-proven-facts",
    "PASS old-command-shape-is-cut-off-and-leaves-a-half-deleted-trash",
    "PASS models-are-fully-removed-and-the-message-is-truthful",
    "PASS runtime-is-fully-removed-and-the-message-is-truthful",
    "PASS messages-are-translated-and-never-claim-completion",
    "PASS a-launch-failure-is-reported-truthfully",
    "PASS the-guard-refuses-every-unsafe-target-and-passes-the-legitimate-ones",
    "PASS a-symlinked-folder-is-refused-before-anything-moves",
    "PASS a-foreign-runtime-base-is-never-a-delete-target",
    "PASS paths-with-quotes-spaces-unicode-and-newlines-are-handled-or-refused-safely",
    "PASS the-launch-script-rechecks-name-and-symlink-when-it-runs",
    "PASS no-caller-string-is-ever-part-of-the-script-text",
    "PASS the-setup-window-stays-open-and-shows-the-result-after-delete-models",
    "PASS delete-runtime-still-hands-over-to-the-verify-flow",
    "PASS execprocess-model-is-faithful-to-the-proven-facts [macos]",
    "PASS old-command-shape-never-starts-and-leaves-everything-behind [macos]",
    "PASS models-are-fully-removed-and-the-message-is-truthful [macos]",
    "PASS runtime-is-fully-removed-and-the-message-is-truthful [macos]",
    "PASS messages-are-translated-and-never-claim-completion [macos]",
    "PASS a-launch-failure-is-reported-truthfully [macos]",
    "PASS the-guard-refuses-every-unsafe-target-and-passes-the-legitimate-ones [macos]",
    "PASS a-symlinked-folder-is-refused-before-anything-moves [macos]",
    "PASS a-foreign-runtime-base-is-never-a-delete-target [macos]",
    "PASS the-launch-script-rechecks-name-and-symlink-when-it-runs [macos]",
    "PASS no-caller-string-is-ever-part-of-the-script-text [macos]",
    "PASS the-setup-window-stays-open-and-shows-the-result-after-delete-models [macos]",
    "PASS delete-runtime-still-hands-over-to-the-verify-flow [macos]",
    "PASS windows-still-refuses-both-actions",
    "ALL PASS run_delete_launch_h3_headless",
]


def _run_harness(lua: str, tmp_path: Path, root: Path = ROOT) -> subprocess.CompletedProcess:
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
        "H3_TMP": str(work), "H3_EXECPROC": str(root / "tests" / "support" / "execprocess_model.py"), "H3_PYTHON": sys.executable,
    }
    env.update(DEAD_PROXY_ENV)
    return subprocess.run([lua, str(root / "tests" / "support" / "run_delete_launch_h3_headless.lua")], cwd=root, capture_output=True,
                          text=True, env=env, timeout=600)


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
def test_delete_launch_headless(lua, tmp_path):
    result = _run_harness(lua, tmp_path)
    assert result.returncode == 0, "H3 headless harness failed:\n%s\n%s" % (result.stdout, result.stderr)
    for marker in HARNESS_MARKERS:
        assert marker in result.stdout, "missing marker: %s\n%s" % (marker, result.stdout)


# ---------------------------------------------------------------------------
# The ExecProcess model itself (the facts proven live in report 33)
# ---------------------------------------------------------------------------

def _model(timeout_ms: int, command: str, platform: str = "linux") -> subprocess.CompletedProcess:
    env = dict(os.environ, EXECPROC_PLATFORM=platform)
    return subprocess.run([sys.executable, "-I", str(MODEL), str(timeout_ms), command], capture_output=True, text=True, timeout=60, env=env)


def test_model_has_no_shell_groups_on_quotes_and_processes_no_escapes():
    assert _model(5000, '/bin/echo "a  b" \'c  d\' e$HOME f&g').stdout == "0\na  b c  d e$HOME f&g\n"
    semi = _model(5000, "sleep 3;echo x").stdout
    assert semi.startswith("1\n") and "invalid time interval" in semi, semi
    assert _model(5000, r"/bin/echo a\b").stdout == "0\na\\b\n", "a backslash is an ordinary character"
    assert _model(5000, r'/bin/echo \"x\"').stdout == "0\n\\x\\\n", "an escaped quote still opens a quote (proven live: probe W4 of report 33)"


def test_macos_model_has_no_path_search_and_no_shell():
    """The maintainer's probes on REAPER/macOS (M1 Air and Intel MacBook Pro, identical)."""
    assert _model(5000, "echo hi", "macos").stdout == "-999", "a bare program name never starts"
    assert _model(5000, "/bin/echo a;echo b", "macos").stdout == "0\na;echo b\n", "no shell: operators are literal arguments"
    assert _model(5000, "/bin/sh -c 'echo a; echo b'", "macos").stdout == "0\na\nb\n", "/bin/sh -c works"
    assert _model(5000, "echo hi", "linux").stdout == "0\nhi\n", "Linux searches PATH"


@pytest.mark.parametrize("platform", ["linux", "macos"])
def test_model_groups_on_double_and_single_quotes_like_reaper(platform):
    """The maintainer's quote probe on REAPER/macOS: a path with a space ("Application Support") survives as ONE argument."""
    probe = """/bin/sh -c 'printf "[%s]\\n" "$@"' sh "a b" c"""
    assert _model(5000, probe, platform).stdout == "0\n[a b]\n[c]\n"
    assert _model(5000, """/bin/sh -c 'printf "[%s]\\n" "$@"' sh 'a "b" c' "d 'e'" """, platform).stdout == "0\n[a \"b\" c]\n[d 'e']\n"


def test_old_delete_command_under_the_macos_model_never_starts():
    assert _model(1000, "rm -rf /nonexistent-h3-dir >/dev/null 2>&1 &", "macos").stdout == "-999"


def test_model_terminates_a_foreground_process_at_the_timeout():
    start = time.monotonic()
    out = _model(400, "sleep 5").stdout
    assert out.startswith("-1005") and time.monotonic() - start < 3, out


def test_model_waits_for_a_background_child_that_keeps_the_pipe_open_but_not_for_a_detached_one(tmp_path):
    held = "/bin/sh -c 'sleep 3 &'"
    start = time.monotonic()
    assert _model(1500, held).stdout.startswith("-1005"), "a child holding stdout open keeps the call blocked until the timeout"
    start = time.monotonic()
    out = _model(5000, "/bin/sh -c 'sleep 3 </dev/null >/dev/null 2>&1 &'").stdout
    assert out.startswith("0\n") and time.monotonic() - start < 2, "a fully detached child returns at once: " + out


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
    assert tokens["en"] == tokens["nl"] == tokens["de"] and tokens["en"], "placeholder mismatch for %s: %r" % (key, tokens)
    assert values["nl"] != values["en"] and values["de"] != values["en"], "%s must be translated" % key
    for code, v in values.items():
        assert not re.search(r"[{}=]", v), "%s/%s contains a character the i18n tooling mis-parses" % (code, key)


def test_every_new_key_is_in_all_three_languages_and_used_by_the_code():
    text = LANG_FILES[0].read_text(encoding="utf-8")
    keysets = {code: set(re.findall(r"^\s+(\w+) = ", _language_block(text, code), re.MULTILINE)) for code in ("en", "nl", "de")}
    assert keysets["en"] == keysets["nl"] == keysets["de"], "key parity across en/nl/de"
    assert set(NEW_KEYS) <= keysets["en"]
    used = set(re.findall(r'"(setup_delete_(?:models_bg_done|runtime_bg_done|bg_failed|trash_refused))"', SETUP_TEXT))
    assert used == set(NEW_KEYS), sorted(used ^ set(NEW_KEYS))


def test_the_messages_never_claim_that_the_files_are_already_deleted():
    text = LANG_FILES[0].read_text(encoding="utf-8")
    claims = {"en": r"\b(were|was|has been|have been|is) deleted\b", "nl": r"\b(zijn|is) (verwijderd|gewist)\b", "de": r"\bwurde[n]? gelöscht\b"}
    for key in ("setup_delete_models_bg_done", "setup_delete_runtime_bg_done", "setup_delete_bg_failed"):
        for code, pattern in claims.items():
            value = _value(_language_block(text, code), key)
            assert not re.search(pattern, value), "%s/%s claims completion: %s" % (code, key, value)


# ---------------------------------------------------------------------------
# Source pins
# ---------------------------------------------------------------------------

def _function(name: str) -> str:
    start = SETUP_TEXT.index("function %s(" % name)
    return SETUP_TEXT[start:SETUP_TEXT.index("\nend\n", start) + 5]


def test_the_launch_script_is_built_from_literals_only():
    body = _function("setupTrashDeleteCommand")
    script = body[body.index("local script ="):body.index("return ", body.index("local script ="))]
    assert not re.search(r"\b(trashPath|auditPath|label|pathArg|auditArg|labelArg)\b", script), "no caller value in the script text"
    assert body.count("local script =") == 1


def test_the_delete_results_remain_in_the_owned_window_and_reschedule():
    start = SETUP_TEXT.index("    local function executeConfirmedDelete(confirmedModal)")
    branch = SETUP_TEXT[start:SETUP_TEXT.index("    local function openDeleteModal", start)]
    assert "setupLeftoverTrashReportSafe(" in branch and "setupScheduleMenuTick(m)" in branch
    assert "setupLeftoverTrashContext()" in branch and "context = context" in branch
    assert "msgBox(" not in branch
    assert 'm.noticeText = msg or "Model cache deleted."' not in SETUP_TEXT


def test_both_delete_flows_use_the_guarded_launch_on_every_platform_and_no_bare_program_is_launched():
    assert SETUP_TEXT.count('setupDeleteGuard("models", modelDir, trashPath, runtime)') == 1
    assert SETUP_TEXT.count('setupDeleteGuard("runtime", runtimeDir, trashPath, runtime)') == 1
    assert SETUP_TEXT.count('setupStartTrashDelete("models", trashPath, nil, opts.context)') == 1
    assert SETUP_TEXT.count('setupStartTrashDelete("runtime", trashPath, nil, opts.context)') == 1
    # the old command shape is gone everywhere (it never started on macOS and was cut off after 1 s on Linux)
    assert 'exec("rm -rf "' not in SETUP_TEXT and ">/dev/null 2>&1 &\", 1000)" not in SETUP_TEXT
    # no platform gate in front of the guard or the launch
    for name in ("deleteDownloadedModels", "deleteRuntimeBase"):
        body = SETUP_TEXT[SETUP_TEXT.index("local function %s(" % name):]
        body = body[:body.index("\nend\n")]
        assert 'OS == "Linux"' not in body and 'OS == "macOS"' not in body and 'OS ~= "Windows"' not in body.split('OS == "Windows" then')[-1]
    # every program the launch and the symlink check start is an absolute path (a bare name never starts on macOS)
    assert '"/bin/sh -c \'' in _function("setupTrashDeleteCommand") or '"/bin/sh -c \'"' in _function("setupTrashDeleteCommand")
    assert 'exec("/bin/sh -c ' in _function("setupPathIsSymlink") and "test -L" not in _function("setupPathIsSymlink")
