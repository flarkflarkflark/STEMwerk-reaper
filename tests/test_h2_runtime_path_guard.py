"""Regression coverage for issue #137: a runtime location that belongs to another
operating system (typically a stale persisted REAPER ExtState ``runtimeBase``
copied from a Mac) must be refused clearly and early, never silently replaced or
re-saved, and the Linux/macOS bootstrap entrypoints must refuse to run on the
wrong operating system before touching anything.

The Lua behavior lives in two harnesses that run the real production scripts:
tests/support/run_runtime_base_guard_headless.lua (Setup startup flow and the
classifier parity matrix) and the extended
tests/support/run_runtime_setup_platform_policy_headless.lua (the in-REAPER
resolver). Both are executed under every Lua interpreter on the host.
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts" / "reaper"
LANG_COPIES = (ROOT / "i18n" / "languages.lua", REAPER / "i18n" / "languages.lua")

INTERPRETERS = [name for name in ("lua", "luajit") if shutil.which(name)]
NEW_KEYS = ("rtbase_foreign_body", "rtbase_reset_question", "rtbase_runtime_hint")


def _run_lua(interpreter: str, harness: str, tmp_path: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "TMPDIR": str(tmp_path), "LOCALAPPDATA": "/virtual/stemwerk-localappdata"}
    return subprocess.run(
        [shutil.which(interpreter), harness], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300
    )


@pytest.mark.skipif(not INTERPRETERS, reason="no Lua interpreter on this host")
@pytest.mark.parametrize("interpreter", INTERPRETERS)
def test_setup_runtime_base_guard_headless(interpreter: str, tmp_path: Path) -> None:
    result = _run_lua(interpreter, "tests/support/run_runtime_base_guard_headless.lua", tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    for marker in (
        "PASS classifier-matrix-setup-and-runtime-agree",
        "PASS linux-with-macos-origin-extstate-is-refused-and-left-untouched-unless-confirmed",
        "PASS linux-with-windows-origin-extstate-is-refused-and-left-untouched-unless-confirmed",
        "PASS macos-with-linux-origin-extstate-is-refused-and-left-untouched-unless-confirmed",
        "PASS yes-clears-the-saved-value-and-continues-with-the-default-only-after-consent",
        "PASS consent-with-a-failed-clear-saves-nothing-and-stops",
        "PASS refused-value-is-never-saved-even-when-clearing-is-impossible",
        "PASS linux-default-xdg-unset-unchanged",
        "PASS linux-normal-xdg-data-home-unchanged",
        "PASS linux-xdg-data-home-with-spaces-and-unicode-unchanged",
        "PASS linux-xdg-data-home-ending-in-library-application-support-is-not-refused",
        "PASS linux-valid-custom-override-with-spaces-and-unicode",
        "PASS linux-ambiguous-library-application-support-override-is-honored",
        "PASS macos-default-application-support-unchanged",
        "PASS macos-valid-application-support-override-is-honored",
        "PASS macos-valid-custom-override-with-spaces-and-unicode",
        "PASS windows-valid-custom-runtime-base-is-honored",
        "PASS windows-refuses-a-macos-origin-value",
        "ALL PASS run_runtime_base_guard_headless",
    ):
        assert marker in result.stdout, f"missing {marker!r} in:\n{result.stdout}"


@pytest.mark.skipif(not INTERPRETERS, reason="no Lua interpreter on this host")
@pytest.mark.parametrize("interpreter", INTERPRETERS)
def test_runtime_resolver_platform_policy_headless(interpreter: str, tmp_path: Path) -> None:
    result = _run_lua(interpreter, "tests/support/run_runtime_setup_platform_policy_headless.lua", tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    for marker in (
        "PASS runtime-linux-refuses-macos-origin-runtime-base",
        "PASS runtime-linux-refuses-windows-origin-runtime-base",
        "PASS runtime-macos-refuses-linux-origin-runtime-base",
        "PASS runtime-diagnostic-uses-translations",
        "PASS runtime-valid-and-ambiguous-overrides-are-honored-unchanged",
        "PASS runtime-default-resolution-with-xdg-data-home-unchanged",
        "ALL PASS runtime-setup-platform-policy",
    ):
        assert marker in result.stdout, f"missing {marker!r} in:\n{result.stdout}"


# ---------------------------------------------------------------------------
# i18n: complete in EN/NL/DE, both copies identical, existing strings untouched
# ---------------------------------------------------------------------------

def _language_blocks(text: str) -> dict[str, str]:
    blocks: dict[str, str] = {}
    current = None
    for line in text.splitlines():
        header = re.match(r"^\s*(en|nl|de) = \{$", line)
        if header:
            current = header.group(1)
            blocks[current] = ""
        elif current:
            blocks[current] += line + "\n"
    return blocks


def test_new_messages_are_complete_in_en_nl_de() -> None:
    blocks = _language_blocks(LANG_COPIES[0].read_text(encoding="utf-8"))
    assert set(blocks) == {"en", "nl", "de"}
    for code, block in blocks.items():
        for key in NEW_KEYS:
            match = re.search(rf'^\s+{key} = "(.*)",$', block, re.M)
            assert match and match.group(1).strip(), f"{code}: {key} missing or empty"
        body = re.search(r'^\s+rtbase_foreign_body = "(.*)",$', block, re.M).group(1)
        for token in ("<os>", "<path>", "<origin>"):
            assert token in body, f"{code}: rtbase_foreign_body lost {token}"
        assert "<default>" in re.search(r'^\s+rtbase_reset_question = "(.*)",$', block, re.M).group(1)
    for key in NEW_KEYS:
        en, nl, de = (re.search(rf'^\s+{key} = "(.*)",$', blocks[c], re.M).group(1) for c in ("en", "nl", "de"))
        assert nl != en and de != en, f"{key} must be translated, not copied"


def test_both_languages_copies_are_identical() -> None:
    assert LANG_COPIES[0].read_bytes() == LANG_COPIES[1].read_bytes()


def test_existing_strings_are_byte_unchanged() -> None:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout")
    for path in LANG_COPIES:
        rel = path.relative_to(ROOT).as_posix()
        head = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True, check=False)
        if head.returncode != 0:
            pytest.skip("no HEAD revision to compare against")
        old = head.stdout.decode("utf-8").splitlines(keepends=True)
        new = path.read_bytes().decode("utf-8").splitlines(keepends=True)
        removed = [line for line in difflib.unified_diff(old, new, n=0) if line.startswith("-") and not line.startswith("---")]
        assert removed == [], f"{rel}: existing lines changed or removed: {removed[:3]}"


# ---------------------------------------------------------------------------
# Bootstrap OS guards: wrong OS exits promptly, before anything is written
# ---------------------------------------------------------------------------

GUARDS = {
    "STEMwerk_Bootstrap_Linux.sh": ("Darwin", "Linux"),
    "STEMwerk_Bootstrap_Linux_Launcher.sh": ("Darwin", "Linux"),
    "STEMwerk_Bootstrap_macOS.sh": ("Linux", "Darwin"),
}


def _shim(tmp_path: Path, uname_output: str | None) -> Path:
    shim = tmp_path / "shim"
    shim.mkdir(exist_ok=True)
    body = f"#!/bin/sh\necho {uname_output}\n" if uname_output else "#!/bin/sh\nexit 1\n"
    (shim / "uname").write_text(body, encoding="utf-8")
    (shim / "uname").chmod(0o755)
    return shim


def _invoke(script: str, tmp_path: Path, uname_output: str | None, mode: str = "repair") -> tuple[subprocess.CompletedProcess, dict]:
    # Run a private copy so a script that gets past the guard finds no provisioner or payload next to it.
    install = tmp_path / "install"
    install.mkdir(exist_ok=True)
    copy = install / script
    shutil.copy(REAPER / script, copy)
    paths = {
        "base": tmp_path / "runtime-base",
        "state": tmp_path / "state" / "bootstrap.env",
        "log": tmp_path / "logs" / "bootstrap.log",
        "pid": tmp_path / "pidfile",
    }
    args = ["/bin/sh", str(copy), "--runtime-base", str(paths["base"]), "--state-file", str(paths["state"]),
            "--log-file", str(paths["log"]), "--mode", mode]
    if script.endswith("Launcher.sh"):
        args += ["--pid-file", str(paths["pid"]), "--bootstrap-script", str(tmp_path / "missing.sh")]
    else:
        args += ["--model", "dereverb"]
    env = {"PATH": f"{_shim(tmp_path, uname_output)}:{os.environ.get('PATH', '/usr/bin:/bin')}", "HOME": str(tmp_path / "home"),
           "HTTPS_PROXY": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": "127.0.0.1"}
    # A hang is a failure: the wrong-OS guard must answer promptly.
    return subprocess.run(args, capture_output=True, text=True, timeout=20, env=env), paths


@pytest.mark.parametrize("script", sorted(GUARDS))
def test_wrong_os_bootstrap_exits_promptly_with_clear_diagnostic_and_touches_nothing(script: str, tmp_path: Path) -> None:
    wrong_os, _ = GUARDS[script]
    result, paths = _invoke(script, tmp_path, wrong_os)
    assert result.returncode == 64, result.stdout + result.stderr
    assert "STEMwerk:" in result.stderr and "Nothing was changed" in result.stderr
    assert script in result.stderr
    assert "Run STEMwerk Setup from REAPER" in result.stderr
    for name, path in paths.items():
        assert not path.exists(), f"{script}: {name} was created by a wrong-OS run"
    assert not (tmp_path / "state").exists() and not (tmp_path / "logs").exists() and not (tmp_path / "home").exists()


@pytest.mark.parametrize("script", sorted(GUARDS))
@pytest.mark.parametrize("reported", ["own", "unknown", "arm64"])
def test_guard_does_not_fire_on_the_right_or_an_unidentified_os(script: str, reported: str, tmp_path: Path) -> None:
    _, own_os = GUARDS[script]
    uname_output = {"own": own_os, "unknown": None, "arm64": "arm64"}[reported]
    # With no provisioner next to it, install-model ends at once without touching a runtime, and the
    # launcher ends at once on its missing bootstrap script: either way the guard's code 64 must not appear.
    result, _ = _invoke(script, tmp_path, uname_output, mode="install-model")
    assert result.returncode != 64, result.stdout + result.stderr
    assert "Nothing was changed. Run STEMwerk Setup" not in result.stderr


def test_guards_are_the_first_executable_statement() -> None:
    # Nothing (argument parsing, mkdir, logging) may run before the OS check.
    for script, (wrong_os, _) in GUARDS.items():
        lines = (REAPER / script).read_text(encoding="utf-8").splitlines()
        statements = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
        assert statements[0] == "set -u"
        assert statements[1] == f'if [ "$(uname -s 2>/dev/null)" = "{wrong_os}" ]; then', script


def test_main_script_hands_its_translator_to_the_runtime_resolver() -> None:
    # The runtime diagnostic is translated through the translator that STEMwerk.lua passes at configure time.
    source = (REAPER / "STEMwerk.lua").read_text(encoding="utf-8")
    configure = source[source.index("SW_SETUP.configure({"):]
    configure = configure[: configure.index("\n})")]
    assert "    T = function(key)\n        return T and T(key) or nil\n    end," in configure
