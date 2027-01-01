"""The macOS package speaks EN, NL and DE, shows its logo in dark mode and leads to Setup."""
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

MACOS = Path(__file__).resolve().parents[1] / "installer/macos"
POSTINSTALL = (MACOS / "scripts/postinstall").read_text(encoding="utf-8")
KEYS = ("installed", "reaper_is_open", "no_reaper", "wrong_package", "open_reaper", "later", "download_page", "close")
pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX/bash installer")


def commands(tmp_path, language, answer=""):
    """Stand-ins for the commands of macOS; every call is written down."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in {
        "sudo": 'shift 2; [ "$1" = open ] && { shift; echo "open $*" >> "$CALLS"; exit 0; }; exec "$@"',
        "defaults": f"printf '(\n    \"{language}\",\n    \"en-US\"\n)\n'",
        "osascript": f'cat >/dev/null; shift; printf "ask %s\n" "$@" >> "$CALLS"; printf "%s" "{answer}"',
        "pgrep": '[ -n "${REAPER_RUNS:-}" ]',
    }.items():
        (bin_ / name).write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        (bin_ / name).chmod(0o755)
    return {**os.environ, "PATH": f"{bin_}:/usr/bin:/bin", "CALLS": str(tmp_path / "calls")}


def run(tmp_path, script, environment, **extra):
    done = subprocess.run(["bash", "-c", "set -euo pipefail\n" + script], env={**environment, **extra},
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    calls = tmp_path / "calls"
    return done.stdout, calls.read_text(encoding="utf-8") if calls.exists() else ""


MESSAGES = POSTINSTALL[POSTINSTALL.index("# --- messages"):POSTINSTALL.index("# --- end of messages")]
END = POSTINSTALL[POSTINSTALL.index("command -v osascript >/dev/null 2>&1 || exit 0"):]


@pytest.mark.parametrize("language, expected", [("nl-NL", "nl"), ("de-DE", "de"), ("en-GB", "en"), ("fr-FR", "en")])
def test_every_message_is_there_in_the_language_of_the_user(tmp_path, language, expected):
    script = f'CONSOLE_USER=me\n{MESSAGES}\nchoose_language\necho "$MESSAGE_LANGUAGE"\n'
    script += "".join(f'[ -n "$(message {key})" ]\n' for key in KEYS)
    assert run(tmp_path, script, commands(tmp_path, language))[0].strip() == expected


@pytest.mark.parametrize("language, answer", [("en-US", "Open REAPER"), ("nl-NL", "Open REAPER"), ("de-DE", "REAPER öffnen")])
@pytest.mark.parametrize("running", ["", "1"])
def test_the_button_starts_reaper_with_the_toolbar_script(tmp_path, language, answer, running):
    home = tmp_path / "home dir"
    (home / "Applications/REAPER.app").mkdir(parents=True)
    script = f'CONSOLE_USER=me HOME_DIR="{home}" TARGET="{home}/Scripts/STEMwerk-reaper"\n{MESSAGES}\n{END}'
    _, calls = run(tmp_path, script, commands(tmp_path, language, answer), REAPER_RUNS=running)
    assert f"open -a {home}/Applications/REAPER.app --args {home}/Scripts/STEMwerk-reaper/STEMwerk_Setup_Toolbar.lua" in calls
    warned = any(words in calls for words in ("quit REAPER", "sluit REAPER", "beende REAPER"))
    assert warned is bool(running)


def test_later_opens_nothing(tmp_path):
    home = tmp_path / "home"
    (home / "Applications/REAPER.app").mkdir(parents=True)
    script = f'CONSOLE_USER=me HOME_DIR="{home}" TARGET="{home}/x"\n{MESSAGES}\n{END}'
    assert "open " not in run(tmp_path, script, commands(tmp_path, "en-US", "Later"))[1].replace("is open now", "")


def test_without_reaper_the_folder_is_shown(tmp_path):
    script = f'CONSOLE_USER=me HOME_DIR="{tmp_path}" TARGET="{tmp_path}/x"\n{MESSAGES}\n{END}'
    calls = run(tmp_path, script, commands(tmp_path, "de-DE", "Schließen"))[1]
    assert "STEMwerk_Setup_Toolbar.lua" in calls and f"open {tmp_path}/x" in calls


def test_dark_mode_has_a_logo_file_of_its_own():
    """productbuild can crash when both backgrounds name the same file."""
    root = ET.parse(MACOS / "Distribution.xml").getroot()
    light, dark = root.find("background").attrib, root.find("background-darkAqua").attrib
    assert light["file"] != dark["file"] and {**light, "file": ""} == {**dark, "file": ""}
    builder = (MACOS / "build_pkg.sh").read_text(encoding="utf-8")
    assert f'cp "$INSTALLER_RESOURCES/{light["file"]}" "$INSTALLER_RESOURCES/{dark["file"]}"' in builder
    assert builder.index("stemwerk-dark.png") < builder.index("productbuild \\")


@pytest.mark.parametrize("language", ["en", "nl", "de"])
def test_the_welcome_text_is_there_and_plain_ascii(language):
    assert ET.parse(MACOS / "Distribution.xml").getroot().find("welcome").attrib["file"] == "welcome.rtf"
    text = (MACOS / f"resources/{language}.lproj/welcome.rtf").read_bytes().decode("ascii")
    assert text.startswith("{\\rtf1") and text.count("{") == text.count("}") and "textColor" in text
