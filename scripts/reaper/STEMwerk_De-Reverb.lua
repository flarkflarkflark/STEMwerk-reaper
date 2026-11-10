-- @description Stemwerk: De-Reverb (Dry + Reverb)
-- @author flarkAUDIO <flarkaudio@pm.me>
-- @version 2.3.2
-- @changelog
--   Quick preset: single-stage De-Reverb into Dry + Reverb (Reverb HQ engine).
-- @link Repository https://github.com/flarkflarkflark/STEMwerk

local EXT_SECTION = "STEMwerk"

reaper.SetExtState(EXT_SECTION, "quick_run", "1", false)
reaper.SetExtState(EXT_SECTION, "quick_preset", "dereverb", false)
reaper.SetExtState(EXT_SECTION, "active_workflow_mode", "dereverb", false)
reaper.SetExtState(EXT_SECTION, "active_workflow_source", "normal", false)

local info = debug.getinfo(1, "S")
local script_path = info and info.source and info.source:match("@?(.*[/\\])") or ""
dofile(script_path .. "STEMwerk.lua")
