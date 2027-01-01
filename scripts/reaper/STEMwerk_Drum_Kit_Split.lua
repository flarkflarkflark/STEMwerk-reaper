-- @description Stemwerk: Kit Split
-- @author flarkAUDIO <flarkaudio@pm.me>
-- @version 2.4.0.0
-- @changelog
--   Takes the drums out of a mix and splits them into six parts.
-- @link Repository https://github.com/flarkflarkflark/STEMwerk

local EXT_SECTION = "STEMwerk"

reaper.SetExtState(EXT_SECTION, "quick_run", "1", false)
reaper.SetExtState(EXT_SECTION, "quick_preset", "dks_extract", false)
reaper.SetExtState(EXT_SECTION, "active_workflow_mode", "drumkit", false)
reaper.SetExtState(EXT_SECTION, "active_workflow_source", "dks_extract", false)

local info = debug.getinfo(1, "S")
local script_path = info and info.source and info.source:match("@?(.*[/\\])") or ""
dofile(script_path .. "STEMwerk.lua")
