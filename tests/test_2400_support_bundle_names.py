"""No Support Bundle may show a user name, also not when it holds letters such as "ö" (28 December 2026)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_support_bundle_home_path_privacy_od13 as od13  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCE = od13.SUPPORT_BUNDLE.read_text(encoding="utf-8")
SETUP_BUNDLE = (ROOT / "installer/windows/STEMwerk_Setup_Support.ps1").read_text(encoding="utf-8-sig")
PWSH = shutil.which("pwsh")
NAMES = ["Jörg Muñoz", "Özgür", "Zoë", "Łukasz Żak", "Иван", "山田 太郎", "Jan 😀 Smit", "flark"]


def lines(name):
    home = f"C:\\Users\\{name}"
    data = {"virtual_env": home + "\\AppData\\Local\\STEMwerk\\.venv", "drive": "D:\\music", "quote": 'a "b" \u00e9'}
    return [
        json.dumps(data), json.dumps(data, ensure_ascii=False), json.dumps(data).lower(),
        json.dumps({home.lower() + "\\appdata|cuda": 1}), json.dumps({"text": json.dumps({"p": home + "\\x"}, ensure_ascii=False)}),
        json.dumps({"text": json.dumps({"p": home + "\\x"})}),
        f'loading "{home}\\AppData\\x.py"', f"loading {home}\\AppData\\x.py",
    ]


def check(name, before, after):
    for old, new in zip(before, after, strict=True):
        for part in name.split():
            for form in (part, json.dumps(part)[1:-1]):
                if len(part) > 2 or not part.isascii():
                    assert form.lower() not in new.lower(), new
        assert "[HOME_DIR]" in new, new
        if old.startswith("{") and '"text"' not in old:
            json.loads(new)  # still readable
    assert json.loads(after[0])["drive"] == "D:\\music" and json.loads(after[0])["quote"] == 'a "b" \u00e9'


@od13.pytestmark_lua
@pytest.mark.parametrize("function", ["sanitizeTextContent", "redactIdentity"])
@pytest.mark.parametrize("name", NAMES)
def test_bundle_in_reaper(tmp_path, name, function):
    before = lines(name)
    fixture = od13._fixture(tmp_path, "log.txt", "\n".join(before) + "\n")
    home = od13._literal(f"C:\\Users\\{name}")
    program = (od13._preamble(SOURCE, "Linux").replace('OS = "Linux"', 'OS = "Windows"')
               + f"local real = os.getenv\nos.getenv = function(key) if key == 'USERPROFILE' then return {home} end end\n"
               + f"io.write({function}(readFile({od13._literal(str(fixture))}, 'rb')))")
    check(name, before, od13._run_lua(program, tmp_path).splitlines())


@od13.pytestmark_lua
def test_a_short_name_is_not_cut_out_of_a_longer_one(tmp_path):
    program = (od13._preamble(SOURCE, "Linux").replace('OS = "Linux"', 'OS = "Windows"')
               + "os.getenv = function(key) if key == 'USERPROFILE' then return 'C:\\\\Users\\\\J' end end\n"
               + "print(redactIdentity('C:\\\\Users\\\\J\u00f6rg\\\\x'))\nprint(redactIdentity('u00f6 \\\\\\\\u00f6 \\\\u000a'))")
    assert od13._run_lua(program, tmp_path).splitlines() == ["[HOME_DIR]\\x", "u00f6 ö \\u000a"]


@od13.pytestmark_lua
@pytest.mark.parametrize("name,encoding", [
    ("Jörg Muñoz", "cp850"), ("Jörg Muñoz", "cp437"), ("Jörg Muñoz", "cp1252"), ("Łukasz Żak", "cp852"),
    ("Łukasz Żak", "ascii"), ("Иван Петров", "cp866"), ("山田 太郎", "cp932"),
])
def test_logs_in_the_code_page_of_the_console(tmp_path, name, encoding):
    """components-console.log of a real bundle still held "Mu?oz" after the first space."""
    path = f"C:\\Users\\{name}\\AppData\\Local\\STEMwerk\\.venv"
    fixture = tmp_path / "log.txt"
    fixture.write_bytes(f"Requirement satisfied in {path}\\Lib (1.0)\n".encode(encoding, "replace"))
    home = od13._literal(f"C:\\Users\\{name}")
    program = (od13._preamble(SOURCE, "Linux").replace('OS = "Linux"', 'OS = "Windows"')
               + f"os.getenv = function(key) if key == 'USERPROFILE' then return {home} end end\n"
               + f"io.write(sanitizeTextContent(readFile({od13._literal(str(fixture))}, 'rb')))")
    expected = "Requirement satisfied in [HOME_DIR]\\AppData\\Local\\STEMwerk\\.venv\\Lib (1.0)\n"
    assert od13._run_lua(program, tmp_path) == expected


@od13.pytestmark_lua
def test_titles_in_our_own_log_are_hidden(tmp_path):
    fixture = od13._fixture(tmp_path, "log.txt", 'a source_track_name="My \\"new\\" song" source_item_name="My song.wav"\n'
                                                 'b source_track_name="" source_item_name="x" n=6\n')
    program = od13._preamble(SOURCE, "Linux") + f"io.write(sanitizeTextContent(readFile({od13._literal(str(fixture))}, 'rb')))"
    assert od13._run_lua(program, tmp_path).splitlines() == [
        'a source_track_name="[MEDIA_NAME]" source_item_name="[MEDIA_NAME]"',
        'b source_track_name="" source_item_name="[MEDIA_NAME]" n=6']


@od13.pytestmark_lua
@pytest.mark.parametrize("line,expected", [
    # As found in the bundle of 30 December 2026.
    ("caller=...lark/.config/REAPER/Scripts/STEMwerk-reaper/STEMwerk.lua:2351",
     "caller=.../Scripts/STEMwerk-reaper/STEMwerk.lua:2351"),
    ("caller=.../flark/.config/REAPER/Scripts/STEMwerk-reaper/STEMwerk.lua:9", "caller=.../Scripts/STEMwerk-reaper/STEMwerk.lua:9"),
    ("...rs/flark/Library/Application Support/REAPER/Scripts/x/a.lua:1: oops", ".../Scripts/x/a.lua:1: oops"),
    ("...g Mu\u00f1oz\\AppData\\Roaming\\REAPER\\Scripts\\STEMwerk-reaper\\a.lua:7", "...\\Scripts\\STEMwerk-reaper\\a.lua:7"),
    ("...an Smit/REAPER portable/Scripts/STEMwerk-reaper/a.lua:7", ".../Scripts/STEMwerk-reaper/a.lua:7"),
    ("...lark/.local/share/STEMwerk/logs/x.log", ".../.local/share/STEMwerk/logs/x.log"),
    # Nothing to hide here.
    (".../Scripts/STEMwerk-reaper/STEMwerk.lua:251", ".../Scripts/STEMwerk-reaper/STEMwerk.lua:251"),
    ("Loading... /opt/Scripts/a.lua", "Loading... /opt/Scripts/a.lua"),
    ("checking...[STEMWERK_TEMP_DIR]/Scripts/a", "checking...[STEMWERK_TEMP_DIR]/Scripts/a"),
])
@pytest.mark.parametrize("function", ["sanitizeTextContent", "redactIdentity"])
def test_a_path_that_lua_shortened_keeps_no_part_of_the_name(tmp_path, function, line, expected):
    program = od13._preamble(SOURCE, "Linux") + f"io.write({function}({od13._literal(line)}))"
    assert od13._run_lua(program, tmp_path) == expected


@pytest.mark.skipif(PWSH is None, reason="needs PowerShell")
@pytest.mark.parametrize("name", NAMES)
def test_bundle_of_setup(tmp_path, name):
    before = lines(name)
    (tmp_path / "log.txt").write_text("\n".join(before), encoding="utf-8")
    start = SETUP_BUNDLE.index("$replacements = New-Object")
    body = SETUP_BUNDLE[start:SETUP_BUNDLE.index("# The end of a long log")]
    script = tmp_path / "protect.ps1"
    script.write_text(f"{body}\n[IO.File]::WriteAllText('{tmp_path}/out.txt', "
                      f"(Protect-Text ([IO.File]::ReadAllText('{tmp_path}/log.txt'))))", encoding="utf-8-sig")
    environment = {**os.environ, "USERPROFILE": f"C:\\Users\\{name}", "USERNAME": name, "COMPUTERNAME": "LAPTOP-1"}
    done = subprocess.run([PWSH, "-NoProfile", "-File", str(script)], env=environment, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    check(name, before, (tmp_path / "out.txt").read_text(encoding="utf-8").splitlines())
