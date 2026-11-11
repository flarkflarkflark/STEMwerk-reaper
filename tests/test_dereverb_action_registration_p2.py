"""De-Reverb is registered as a REAPER action only: no toolbar button, no icon.

STEMwerk_Setup_Toolbar.lua is the only code that registers actions
(reaper.AddRemoveReaScript over its scriptFiles list). Drum Kit Split is the
precedent for "action registered, not on the toolbar", and De-Reverb follows it
everywhere Drum Kit Split is listed as an action. These tests run the real
toolbar script headlessly against a mock REAPER and read the user-facing action
lists that name Drum Kit Split.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
TOOLBAR = ROOT / "scripts" / "reaper" / "STEMwerk_Setup_Toolbar.lua"
DEREVERB_SCRIPT = ROOT / "scripts" / "reaper" / "STEMwerk_De-Reverb.lua"

DEREVERB = "STEMwerk_De-Reverb.lua"
DKS = "STEMwerk_Drum_Kit_Split.lua"

# Registration list as it was before De-Reverb was added, in order.
PRE_EXISTING_REGISTRATIONS = [
    "STEMwerk.lua",
    "STEMwerk-SETUP.lua",
    "STEMwerk_Save_Support_Bundle.lua",
    DKS,
    "STEMwerk_Explode_Takes.lua",
    "STEMwerk_Karaoke.lua",
    "STEMwerk_Vocals_Only.lua",
    "STEMwerk_Drums_Only.lua",
    "STEMwerk_Bass_Only.lua",
    "STEMwerk_All_Stems.lua",
]

# Scripts that have a button on the dedicated STEMwerk toolbar.
TOOLBAR_SCRIPTS = {
    "STEMwerk-SETUP.lua",
    "STEMwerk.lua",
    "STEMwerk_All_Stems.lua",
    "STEMwerk_Vocals_Only.lua",
    "STEMwerk_Drums_Only.lua",
    "STEMwerk_Bass_Only.lua",
    "STEMwerk_Karaoke.lua",
    "STEMwerk_Explode_Takes.lua",
}

LUA_INTERPRETERS = sorted({path for path in (shutil.which("lua"), shutil.which("luajit")) if path})
requires_lua = pytest.mark.skipif(not LUA_INTERPRETERS, reason="no lua interpreter available on this host")

# Mock REAPER. AddRemoveReaScript returns an id derived from the path, so a
# repeated registration of the same path yields the same command id (REAPER
# keeps one action per script path).
HARNESS = r"""
local SCRIPT = @SCRIPT@
local PROFILE = @PROFILE@
local LOG = @LOG@
local MESSAGES = @MESSAGES@

local function idFor(path)
    local h = 7
    for i = 1, #path do h = (h * 31 + path:byte(i)) % 2147483629 end
    return 100000 + h
end

local log = assert(io.open(LOG, "wb"))
local messages = assert(io.open(MESSAGES, "wb"))
-- Like real REAPER, ReverseNamedCommandLookup returns the named command id
-- WITHOUT a leading underscore ("RS<hash>") for a registered script and nil
-- for anything it does not know; the toolbar script adds the "_" itself.
local namedCommands = {}

reaper = {
    GetOS = function() return "Linux" end,
    GetResourcePath = function() return PROFILE end,
    GetExtState = function() return "" end,
    ShowConsoleMsg = function() end,
    RecursiveCreateDirectory = function(path) os.execute("mkdir -p '" .. path .. "'") return 1 end,
    AddRemoveReaScript = function(add, section, path, commit)
        assert(add == true and section == 0, "unexpected AddRemoveReaScript arguments")
        local id = idFor(path)
        namedCommands[id] = "RSmock" .. tostring(id)
        log:write("REG\t", path:match("[^/\\]+$"), "\t", tostring(commit), "\t", tostring(id), "\n")
        return id
    end,
    ReverseNamedCommandLookup = function(id) return namedCommands[id] end,
    ShowMessageBox = function(text) messages:write(tostring(text), "\n=====MSG=====\n") return 6 end,
}

local chunk = assert(loadfile(SCRIPT))
local ok, err = pcall(chunk)
log:close()
messages:close()
if not ok then
    io.stderr:write("HARNESS ERROR: " .. tostring(err) .. "\n")
    os.exit(1)
end
"""


def _lua_string(value: object) -> str:
    """Return value as a double-quoted Lua string literal (backslashes, quotes, newlines escaped)."""
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{text}"'


def _toolbar_item_id(command_id: str) -> str:
    """The id the toolbar script writes for a registered script.

    The mock's ReverseNamedCommandLookup returns "RSmock<id>"; the script
    normalises it to "_RSmock<id>" (normalizeNamedCommandId) before it writes
    the item_N= line into reaper-menu.ini.
    """
    return f"_RSmock{command_id}"


def _run_toolbar(lua: str, workdir: Path, profile: Path, tag: str):
    profile.mkdir(parents=True, exist_ok=True)
    log = workdir / f"{tag}.log"
    messages = workdir / f"{tag}.messages"
    harness = workdir / f"{tag}.lua"
    harness.write_text(
        HARNESS.replace("@SCRIPT@", _lua_string(TOOLBAR))
        .replace("@PROFILE@", _lua_string(profile))
        .replace("@LOG@", _lua_string(log))
        .replace("@MESSAGES@", _lua_string(messages)),
        encoding="utf-8",
    )
    result = subprocess.run([lua, str(harness)], text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr
    registrations = [line.split("\t") for line in log.read_text(encoding="utf-8").splitlines()]
    return (
        [{"name": r[1], "commit": r[2] == "true", "id": r[3]} for r in registrations],
        messages.read_text(encoding="utf-8"),
    )


def _stemwerk_toolbar_items(menu_text: str) -> list[str]:
    """Return the action ids on the section titled STEMwerk (separators excluded)."""
    for block in re.split(r"(?m)^(?=\[)", menu_text):
        if re.match(r"\[Floating toolbar \d+\]", block) and "title=STEMwerk" in block.splitlines():
            return [item for item in re.findall(r"(?m)^item_\d+=(\S+)", block) if item != "-1"]
    raise AssertionError("no STEMwerk toolbar section was written")


@requires_lua
@pytest.mark.parametrize("lua", LUA_INTERPRETERS, ids=[Path(p).name for p in LUA_INTERPRETERS])
def test_dereverb_is_registered_once_and_existing_registrations_are_unchanged(lua: str, tmp_path: Path) -> None:
    registrations, _ = _run_toolbar(lua, tmp_path, tmp_path / "profile", "run")
    names = [r["name"] for r in registrations]

    assert names.count(DEREVERB) == 1
    assert names.count(DKS) == 1
    assert len(names) == len(set(names)), f"duplicate registrations: {names}"
    assert [n for n in names if n != DEREVERB] == PRE_EXISTING_REGISTRATIONS
    # De-Reverb sits directly after Drum Kit Split, like in every other list.
    assert names.index(DEREVERB) == names.index(DKS) + 1
    # REAPER refreshes the action list only on the commit flag: it stays on the
    # final registration, as before.
    assert [r["commit"] for r in registrations] == [False] * (len(names) - 1) + [True]
    assert len({r["id"] for r in registrations}) == len(registrations)


@requires_lua
@pytest.mark.parametrize("lua", LUA_INTERPRETERS, ids=[Path(p).name for p in LUA_INTERPRETERS])
def test_dereverb_is_not_on_the_toolbar_and_drum_kit_split_still_is_not(lua: str, tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    registrations, messages = _run_toolbar(lua, tmp_path, profile, "run")
    ids = {r["name"]: _toolbar_item_id(r["id"]) for r in registrations}

    items = _stemwerk_toolbar_items((profile / "reaper-menu.ini").read_text(encoding="utf-8"))
    assert sorted(items) == sorted(ids[name] for name in TOOLBAR_SCRIPTS)
    assert ids[DEREVERB] not in items
    assert ids[DKS] not in items

    menu = (profile / "reaper-menu.ini").read_text(encoding="utf-8").lower()
    assert "de-reverb" not in menu and "dereverb" not in menu
    # Neither the recommended order nor any dialog mentions De-Reverb.
    assert "de-reverb" not in messages.lower()
    # No icon strip was installed for it.
    icons = list((profile / "Data" / "toolbar_icons").rglob("*"))
    assert icons, "toolbar icons were not installed; the icon check would be vacuous"
    assert not [p for p in icons if "reverb" in p.name.lower()]


@requires_lua
@pytest.mark.parametrize("lua", LUA_INTERPRETERS, ids=[Path(p).name for p in LUA_INTERPRETERS])
def test_rerunning_the_helper_keeps_registrations_and_user_toolbars_stable(lua: str, tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    user_toolbar = "[Floating toolbar 1]\ntitle=My Own Toolbar\nitem_0=_SOME_USER_ACTION My action\n"
    (profile / "reaper-menu.ini").write_text(user_toolbar, encoding="utf-8")

    first_regs, _ = _run_toolbar(lua, tmp_path, profile, "first")
    after_first = (profile / "reaper-menu.ini").read_text(encoding="utf-8")
    second_regs, _ = _run_toolbar(lua, tmp_path, profile, "second")
    after_second = (profile / "reaper-menu.ini").read_text(encoding="utf-8")

    assert second_regs == first_regs
    assert after_second == after_first
    assert after_first.startswith(user_toolbar)
    assert after_second.count("title=STEMwerk\n") == 1
    assert after_second.count("My Own Toolbar") == 1


def test_action_wrapper_exists_and_names_the_action_used_in_the_docs() -> None:
    assert DEREVERB_SCRIPT.is_file()
    description = re.search(r"(?m)^-- @description (.+)$", DEREVERB_SCRIPT.read_text(encoding="utf-8"))
    assert description and description.group(1) == "Stemwerk: De-Reverb (Dry + Reverb)"


# (id, file, text that already lists Drum Kit Split, text that must follow it directly)
DOC_LISTS = [
    ("after_install-manual-load", "installer/windows/after_install.txt", f"- {DKS}\n", f"- {DEREVERB}\n"),
    ("readme-actions", "README.md", "- `STEMwerk: Drum Kit Split`\n", "- `STEMwerk: De-Reverb (Dry + Reverb)`\n"),
    ("readme-manual-load", "README.md", f"`{DKS}`, ", f"`{DEREVERB}`, and "),
]
for _lang, _name in (("en", "STEMwerk_Windows_Setup_Guide.md"), ("nl", "STEMwerk_Windows_Setup_Guide.nl.md"), ("de", "STEMwerk_Windows_Setup_Guide.de.md")):
    _path = f"installer/windows/{_name}"
    DOC_LISTS.append((f"guide-{_lang}-actions", _path, "- `Stemwerk: Drum Kit Split`\n", "- `Stemwerk: De-Reverb (Dry + Reverb)`\n"))
    DOC_LISTS.append((f"guide-{_lang}-manual-load", _path, f"`{DKS}`, ", f"`{DEREVERB}`, "))


@pytest.mark.parametrize(
    "relative,dks_entry,dereverb_entry",
    [entry[1:] for entry in DOC_LISTS],
    ids=[entry[0] for entry in DOC_LISTS],
)
def test_action_lists_name_dereverb_directly_after_drum_kit_split(relative: str, dks_entry: str, dereverb_entry: str) -> None:
    text = (ROOT / relative).read_text(encoding="utf-8")
    assert text.count(dks_entry) == 1, "the Drum Kit Split entry must stay exactly as it was"
    assert text.count(dks_entry + dereverb_entry) == 1
