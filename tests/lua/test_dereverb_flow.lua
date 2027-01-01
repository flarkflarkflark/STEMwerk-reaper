-- Pure-Lua driver for the De-Reverb workflow/import modules.
-- Run under `lua` or `luajit`. Exits 0 on success, 1 on failure.

local src = arg and arg[0] or ""
local dir = src:match("^(.*)[/\\]") or "."
local internal = dir .. "/../../scripts/reaper/_internal"

local WORKFLOW = dofile(internal .. "/STEMwerk_Dereverb_Workflow.lua")
local IMPORT = dofile(internal .. "/STEMwerk_Dereverb_Import.lua")

local failures = 0
local function check(cond, label)
    if cond then
        print("PASS " .. label)
    else
        print("FAIL " .. label)
        failures = failures + 1
    end
end

-- Workflow module
local opts = WORKFLOW.buildDereverbRunOptions()
check(opts.workflowMode == "dereverb" and opts.workflowSource == "normal", "buildDereverbRunOptions")
check(WORKFLOW.isDereverbMode("dereverb") == true, "isDereverbMode dereverb")
check(WORKFLOW.isDereverbMode("stems") == false, "isDereverbMode stems")
check(WORKFLOW.isDereverbSource("normal") == true, "isDereverbSource normal")
check(WORKFLOW.isDereverbSource("dks_direct") == false, "isDereverbSource non-normal")
local assets = WORKFLOW.dereverbAssets()
check(#assets == 1 and assets[1].name == "Reverb_HQ_By_FoxJoy.onnx" and assets[1].minBytes == 66780123, "dereverbAssets")

-- Import module arithmetic + verdicts
check(IMPORT.expectedTracksForItems(1) == 2, "expectedTracksForItems(1)")
check(IMPORT.expectedTracksForItems(3) == 6, "expectedTracksForItems(3)")
check(IMPORT.expectedTracksForItems(0) == 0, "expectedTracksForItems(0)")
local ok, reason = IMPORT.validateImportResult(2, 2)
check(ok == true and reason == "ok", "validateImportResult exact")
ok, reason = IMPORT.validateImportResult(2, 1)
check(ok == false and reason == "dereverb_import_count_mismatch", "validateImportResult mismatch")
ok, reason = IMPORT.validateImportResult(0, 0)
check(ok == false and reason == "dereverb_expected_outputs_missing", "validateImportResult missing")

if failures == 0 then
    print("ALL DEREREVERB LUA TESTS PASSED")
    os.exit(0)
else
    print(tostring(failures) .. " FAILURES")
    os.exit(1)
end
