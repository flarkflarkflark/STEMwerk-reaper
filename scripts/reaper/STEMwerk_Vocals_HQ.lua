-- @description Stemwerk: Vocals HQ
-- @author flarkAUDIO <flarkaudio@pm.me>
-- @version 2.4.0.0
-- @changelog
--   Vocals and instrumental in the best quality.
-- @link Repository https://github.com/flarkflarkflark/STEMwerk

local EXT_SECTION = "STEMwerk"

reaper.SetExtState(EXT_SECTION, "quick_run", "1", false)
reaper.SetExtState(EXT_SECTION, "quick_preset", "vocals_hq", false)
reaper.SetExtState(EXT_SECTION, "active_workflow_mode", "vocals_hq", false)
reaper.SetExtState(EXT_SECTION, "active_workflow_source", "normal", false)

local info = debug.getinfo(1, "S")
local script_path = info and info.source and info.source:match("@?(.*[/\\])") or ""
dofile(script_path .. "STEMwerk.lua")
