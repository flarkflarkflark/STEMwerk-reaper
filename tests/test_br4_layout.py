"""Check narrow dialog geometry against all supported locale strings."""

from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1] / "scripts/reaper"
LUA = shutil.which("lua5.4") or shutil.which("lua")


@pytest.mark.skipif(not LUA, reason="Lua required")
@pytest.mark.parametrize("locale", ["en", "nl", "de"])
@pytest.mark.parametrize("utility", ["false", "true"])
def test_missing_model_filenames_stay_above_help_and_close_at_840x600(locale, utility):
    source = (ROOT / "STEMwerk.lua").read_text()
    start = source.index("    local msg = tostring(messageWindowState.message")
    end = source.index("    -- Tooltip for message area", start)
    program = r'''
local i18n = dofile(arg[1])
assert(i18n.setLanguage(arg[2]))
local T = i18n.T
local w, h = 840, 600
local _msgUtility, _isErrorMode = arg[3] == "true", false
local function PS(value) return math.floor(value * (600 / 340) + 0.5) end
local font = PS(14)
local msgFontSize = font
local messageWindowState = {message=T("plus_models_missing") ..
    "\n\nmodel_bs_roformer_ep_317_sdr_12.9755.ckpt: missing" ..
    "\nmodel_bs_roformer_ep_317_sdr_12.9755.yaml: missing" ..
    "\nReverb_HQ_By_FoxJoy.onnx: missing"}
local rendered = {}
gfx = {
    texth=font,
    setfont=function(_, _, size) font = size; gfx.texth = size end,
    measurestr=function(text)
        return math.floor(font * (utf8.len(text) or #text) * 0.51)
    end,
    drawstr=function(text) rendered[#rendered+1] = {text=text, y=gfx.y, height=font} end,
}
local _wrapTextToWidth = dofile(arg[4])._wrapTextToWidth
''' + source[start:end] + r'''
for _, line in ipairs(rendered) do
    assert(line.y + line.height <= btnY - PS(8), "popup text overlaps buttons: " .. line.text)
end
for _, file in ipairs({"12.9755.ckpt", "12.9755.yaml", "Reverb_HQ_By_FoxJoy.onnx"}) do
    local found = false
    for _, line in ipairs(rendered) do found = found or line.text:find(file, 1, true) ~= nil end
    assert(found, "missing model filename clipped: " .. file)
end
'''
    result = subprocess.run(
        [LUA, "-", str(ROOT / "_internal/STEMwerk_I18N.lua"), locale, utility,
         str(ROOT / "_internal/STEMwerk_UI_Draw.lua")],
        input=program, text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
