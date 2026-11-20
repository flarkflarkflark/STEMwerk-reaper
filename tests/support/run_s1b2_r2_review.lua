-- Independent S1b.2 review probes. Loads the REAL Setup module (staged copy) headlessly.
-- argv: TARGET(setup lua) SCEN PLATFORM(linux|macos) SANDBOX MODEL PYTHON
local TARGET, SCEN, PLATFORM, S, MODEL, PY = arg[1], arg[2], arg[3], arg[4], arg[5], arg[6]
local function q(s) return "'" .. (tostring(s):gsub("'", "'\\''")) .. "'" end
local function sh(c) local h = io.popen(c .. " 2>&1"); local o = h:read("*a"); h:close(); return o end
local function exists(p) return sh("test -e " .. q(p) .. " && echo Y || echo N"):match("^Y") ~= nil end
local R = { scenario = SCEN, platform = PLATFORM, execs = {}, boxes = {}, setext = {} }
local ext = {}
local execMode = "model"
local realRename = os.rename
os.rename = function(a, b)
  if a ~= b then R.moves = (R.moves or 0) + 1 end
  return realRename(a, b)
end
local originalDofile = dofile
dofile = function(path)
  local m = originalDofile(path)
  if path:match("STEMwerk_Path_Helper.lua$") then
    local realScripts = m.getCanonicalInstallRoot
    m.getCanonicalInstallRoot = function(...)
      return os.getenv("PROBE_SCRIPTS") or realScripts(...)
    end
    if os.getenv("PROBE_RESOURCE_EMPTY") then m.getReaperResourcePath = function() return "" end end
  end
  return m
end
local function modelExec(cmd, timeout)
  local h = io.popen("EXECPROC_PLATFORM=" .. PLATFORM .. " " .. q(PY) .. " -I " .. q(MODEL) .. " " .. tostring(timeout) .. " " .. q(cmd) .. " 2>&1")
  local o = h:read("*a"); h:close(); return o
end
STEMWERK_SETUP_HEADLESS_TEST = (SCEN ~= "startup_stop")
STEMWERK_SETUP_TEST_HOOKS = {}
reaper = {
  ShowMessageBox = function(t, title, k) R.boxes[#R.boxes + 1] = tostring(t):sub(1, 160); if k == 4 then R.confirmations = (R.confirmations or 0) + 1 end; return 6 end,
  GetOS = function() return (SCEN == "win_no_localappdata") and "Win64" or (PLATFORM == "macos" and "OSX64" or "Other") end,
  GetExtState = function(_, k) return ext[k] or "" end,
  SetExtState = function(_, k, v) R.setext[#R.setext + 1] = k end,
  HasExtState = function() return false end, DeleteExtState = function() end,
  ShowConsoleMsg = function() end, defer = function() end,
  GetResourcePath = function() return os.getenv("PROBE_RESOURCE") or (S .. "/resource") end,
  get_action_context = function() return "", "" end,
  ExecProcess = function(cmd, timeout)
    R.execs[#R.execs + 1] = cmd:sub(1, 200)
    if execMode == "none" then return "-999" end
    local failPath, reply = os.getenv("PROBE_FAIL_PATH"), os.getenv("PROBE_REPLY")
    if failPath and cmd:find("pwd -P", 1, true) and cmd:find(failPath, 1, true) then
      return reply or "-999"
    end
    if cmd:find('rm -rf -- "$1"', 1, true) then
      R.direct_rm_launched = true
      if os.getenv("PROBE_BLOCK_DIRECT_RM") then return "0\nremoved" end
    end
    if cmd:find("rm -rf -- \"$t\"", 1, true) then R.trash_rm_launched = true; return "0\n" end -- record, never run
    return modelExec(cmd, timeout)
  end,
}
gfx = setmetatable({ w = 560, h = 220, mouse_cap = 0, mouse_x = 0, mouse_y = 0, mouse_wheel = 0 },
  { __index = function(t, k) return function() return 0 end end })
if SCEN == "startup_stop" then execMode = "none" end
if os.getenv("PROBE_OVERRIDE") then ext.runtimeBase = os.getenv("PROBE_OVERRIDE") end
local ok, err = pcall(dofile, TARGET)
R.load_ok = ok; R.load_err = ok and nil or tostring(err):sub(1, 300)
local H = STEMWERK_SETUP_TEST_HOOKS
if ok and (SCEN == "inspection_failure_flow" or SCEN == "permitted_models") then
  local base = os.getenv("PROBE_BASE")
  local rt = { base = base, runtimeState = base .. "/state", runtimeLogs = base .. "/logs", venvDir = base .. "/.venv" }
  local okm, msg = H.deleteDownloadedModels(rt, { skipConfirm = false, noDialogs = false })
  R.models_ok, R.models_msg = okm, tostring(msg):sub(1, 200)
  R.payload_present = exists(base .. "/models/m.onnx")
elseif ok and (SCEN == "reaper_resource_backslash" or SCEN == "protected" or SCEN == "permitted_runtime") then
  local base = os.getenv("PROBE_OVERRIDE")
  local rt = { base = base, runtimeState = base .. "/state", runtimeLogs = base .. "/logs", venvDir = base .. "/.venv" }
  local okr, msg = H.deleteRuntimeBase(rt, { skipConfirm = false, noDialogs = false })
  R.runtime_ok, R.runtime_msg = okr, tostring(msg):sub(1, 400)
  R.scripts_still_in_place = exists(os.getenv("PROBE_RESOURCE") .. "/Scripts/STEMwerk/STEMwerk-reaper/payload.lua")
elseif ok and SCEN == "win_no_localappdata" then
  local rt = H.getRuntimePaths()
  R.base = rt.base; R.directoryWritable = tostring(rt.directoryWritable)
elseif ok and SCEN == "unreadable_existing_dir" then
  local rt = H.getRuntimePaths(); R.base = rt.base; R.directoryWritable = tostring(rt.directoryWritable)
elseif ok and SCEN == "dangling_override" then
  ext.runtimeBase = os.getenv("PROBE_OVERRIDE")
  local rt = H.getRuntimePaths(); R.base = rt.base; R.directoryWritable = tostring(rt.directoryWritable)
  R.target_created = exists(os.getenv("PROBE_DANGLING_TARGET"))
elseif ok and SCEN == "startup_stop" then
  R.setext_runtimeBase = false
  for _, k in ipairs(R.setext) do if k == "runtimeBase" then R.setext_runtimeBase = true end end
elseif ok and SCEN == "traversal_flow" then
  local rt = H.getRuntimePaths()
  rt.venvDir = rt.base .. "/parent/../.venv"
  startLinuxSetup(rt, TARGET .. ".not-a-script", "rebuild-venv")
  R.payload_present = exists(rt.base .. "/.venv/payload")
elseif ok and SCEN == "probe_cleanup" then
  local rt = H.getRuntimePaths()
  R.base = rt.base
elseif ok and (SCEN == "optional_cont" or SCEN == "optional_card") then
  local called, reopened = 0, 0
  OptionalModels.reopenMenu = function() reopened = reopened + 1 end
  local base = os.getenv("PROBE_BASE")
  local rt = {base=base, runtimeState=base .. "/blocked/state", runtimeLogs=base .. "/logs"}
  R.install_ok = OptionalModels.startInstall(rt, "separator", {id="synthetic", name="Synthetic"}, "synthetic",
    SCEN == "optional_cont" and function() called = called + 1 end or nil)
  R.continued, R.reopened = called, reopened
elseif ok and SCEN == "native_transport" then
  local nativeExec = reaper.ExecProcess
  local originalPopen = io.popen
  reaper.ExecProcess = function(cmd, timeout)
    R.native_calls = (R.native_calls or 0) + 1
    assert(cmd:sub(1, 8) == "/bin/sh ")
    assert(timeout == 1234)
    -- This is only the faithful model's transport, not a production popen fallback.
    io.popen = originalPopen
    local result = nativeExec(cmd, timeout)
    io.popen = function() error("unbounded native fallback") end
    return result
  end
  io.popen = function() error("unbounded native fallback") end
  local path = os.getenv("PROBE_LITERAL")
  local rc, out = setupPosixFilesystemCapture('printf "%s" "$1"', path, 1234)
  assert(rc == 0 and out == path, "literal path was not preserved")
  R.literal_preserved = true
end
local function enc(v)
  if type(v) == "table" then local p = {} ; local arr = #v > 0
    for k, x in pairs(v) do p[#p + 1] = arr and enc(x) or (string.format("%q", k) .. ":" .. enc(x)) end
    return arr and ("[" .. table.concat(p, ",") .. "]") or ("{" .. table.concat(p, ",") .. "}") end
  if type(v) == "string" then return (string.format("%q", v):gsub("\\\n", "\\n")) end
  if v == nil then return "null" end
  return tostring(v)
end
R.execs_count = #R.execs; R.execs = nil
print("PROBE_RESULT " .. enc(R))
