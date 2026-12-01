from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
INTERNAL = REAPER / "_internal"


def test_complete_distinguishes_dismiss_and_back():
    main = (REAPER / "STEMwerk.lua").read_text()
    assert 'return "back"' in main
    assert 'return "dismiss"' in main
    assert 'if action == "back" then' in main
    assert 'if char == -1 or char == 27 then return "dismiss" end' in main


def test_take_fx_refusal_explains_fidelity_and_dry_alternative():
    languages = (REAPER / "i18n/languages.lua").read_text()
    messages = [line for line in languages.splitlines() if "source_take_fx_active =" in line]
    assert len(messages) == 3
    for message, clues in zip(messages, [
        ("faithfully", "dry", "render", "after separation"),
        ("getrouw", "droge", "render", "na de scheiding"),
        ("originalgetreu", "trockene", "Rendere", "nach der Trennung"),
    ]):
        assert all(clue.casefold() in message.casefold() for clue in clues)



def test_footer_wrap_retains_full_hardware_identity(tmp_path):
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    probe = tmp_path / "footer.lua"
    probe.write_text(r'''
local drawn = {}
gfx = {
    texth = 12, measurestr = function(s) return utf8.len(s) * 7 end,
    drawstr = function(s) drawn[#drawn + 1] = {s, gfx.x, gfx.y} end,
}
local ui = dofile(arg[1])
local left = "Elapsed: 0:35 | Method: Mixed"
local right = "AMD Radeon RX 9070 + AMD Ryzen Threadripper PRO 7995WX Processor Kompatibilitätsadapter"
local row = ui.measureFooterRow(left, right, 300, 12)
assert(#row.left > 1 and #row.right > 1)
assert(table.concat(row.left, " ") == left)
assert(table.concat(row.right, " ") == right)
ui.drawFooterRow(row, 10, 40, 300)
for _, entry in ipairs(drawn) do
    assert(entry[2] >= 10 and entry[2] + gfx.measurestr(entry[1]) <= 310)
    assert(entry[3] >= 40 and entry[3] + gfx.texth <= 40 + row.height)
end
local word = "Ö" .. string.rep("L", 80)
assert(table.concat(ui._wrapTextToWidth(word, 88, true)) == word)
''')
    subprocess.run([lua, str(probe), str(INTERNAL / "STEMwerk_UI_Draw.lua")], check=True)


def test_canonical_language_copy_and_j4_key_parity():
    runtime = REAPER / "i18n/languages.lua"
    assert runtime.read_bytes() == (ROOT / "i18n/languages.lua").read_bytes()
    for key in ("complete_back_to_main", "close_stemwerk", "source_take_fx_title",
                "main_confirm_source_stale", "main_confirm_explode_media", "plus_select_stem"):
        assert runtime.read_text().count(f"        {key} = ") == 3
