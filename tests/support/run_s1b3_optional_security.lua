-- Reach the real Optional Models and path-opening functions with synthetic boundaries.
local target, scenario, platform, root, model, python = arg[1], arg[2], arg[3], arg[4], arg[5], arg[6]
local function q(s) return "'" .. tostring(s):gsub("'", "'\\''") .. "'" end
local realExecute, realPopen = os.execute, io.popen
local loaded = false
local result = {execs=0, shells=0, sws=0, continued=0, boxes=0, deferred=0}
local function redirectOpen(command)
    command = command:gsub('/usr/bin/open', root .. '/bin/open')
    command = command:gsub('/usr/bin/xdg%-open', root .. '/bin/xdg-open')
    return command
end
local function executeModel(command, timeout)
    local h = assert(realPopen(q(python) .. ' -I ' .. q(model) .. ' ' .. tostring(timeout) .. ' ' .. q(redirectOpen(command))))
    local out = h:read('*a'); h:close(); return out
end
STEMWERK_SETUP_HEADLESS_TEST = true
STEMWERK_SETUP_TEST_HOOKS = {}
reaper = {
    GetOS=function() return platform == 'macos' and 'OSX64' or 'Other' end,
    ShowMessageBox=function() result.boxes=result.boxes+1; return 7 end,
    GetExtState=function() return '' end, SetExtState=function() end,
    HasExtState=function() return false end, DeleteExtState=function() end,
    ShowConsoleMsg=function() end, GetResourcePath=function() return root .. '/resource' end,
    get_action_context=function() return '', '' end,
    defer=function() result.deferred=result.deferred+1 end,
    ExecProcess=function(command, timeout)
        if not loaded then return '0\n' end
        result.execs=result.execs+1
        local reply=os.getenv('PROBE_REPLY')
        if reply == 'throw' then error('ambiguous dispatch') end
        if reply then return reply end
        return executeModel(command, timeout)
    end,
    RecursiveCreateDirectory=function(path)
        return (realExecute('mkdir -p -- ' .. q(path)) == true) and 1 or 0
    end,
}
gfx=setmetatable({w=560,h=220,mouse_cap=0,mouse_x=0,mouse_y=0,mouse_wheel=0},
    {__index=function() return function() return 0 end end})
os.execute=function(command)
    if not loaded then return true end
    result.shells=result.shells+1
    return realExecute(redirectOpen(command))
end
assert(pcall(dofile,target))
loaded=true
result.boxes=0
if os.getenv('PROBE_API_ABSENT') then reaper.ExecProcess=nil end
local base=assert(os.getenv('PROBE_BASE'))
if os.getenv('PROBE_NUL_BASE') then base=base .. '\0invalid' end
local runtime={
    base=base,
    runtimeState=os.getenv('PROBE_STATE_DIR') or (base .. '/state'),
    runtimeLogs=os.getenv('PROBE_LOG_DIR') or (base .. '/logs'),
    venvPython=base .. '/.venv/bin/python',
    venvDir=base .. '/.venv'
}
local OM=assert(OptionalModels)
local function findUpvalue(fn,targetName)
    for i=1,200 do
        local name,value=debug.getupvalue(fn,i)
        if not name then break end
        if name == targetName then return value end
    end
    return nil
end
if scenario == 'start_linux_setup' then
    local start=startLinuxSetup or findUpvalue(linuxSetupTick,'startLinuxSetup')
    assert(type(start) == 'function','startLinuxSetup is reachable')
    start(runtime,'synthetic-separator.py','repair')
    local setup=findUpvalue(linuxSetupTick,'LINUX_SETUP')
    result.after_start_execs=result.execs
    result.after_start_shells=result.shells
    result.has_linux_setup=setup ~= nil
    result.launch_pending_before_tick=setup and setup.launchPending or false
    if setup then
        linuxSetupTick()
        setup=findUpvalue(linuxSetupTick,'LINUX_SETUP')
        result.after_tick1_execs=result.execs
        result.launch_pending_after_tick1=setup and setup.launchPending or false
        linuxSetupTick()
        result.after_tick2_execs=result.execs
    end
elseif scenario == 'om_start_nul' then
    local cont=function() result.continued=result.continued+1 end
    result.started=OM.startInstall(runtime,'synthetic-separator',{id='dereverb',name='Synthetic'},'dereverb',cont)
    result.active=OPTIONAL_MODEL_INSTALL ~= nil
elseif scenario == 'readonly' then
    local events, last = OM.runReadOnly(runtime,'list')
    result.events=#events
    result.accepted=last ~= nil and last.status == 'ok'
elseif scenario == 'query' then
    result.accepted=OM.query(runtime).ok
elseif scenario == 'install' or scenario == 'cancel' then
    local cont=function() result.continued=result.continued+1 end
    result.started=OM.startInstall(runtime,'synthetic-separator',{id='dereverb',name='Synthetic'},scenario == 'cancel' and '' or 'dereverb',cont)
    result.before_execs=result.execs
    result.before_shells=result.shells
    if scenario == 'install' then
        for _=1,50 do
            if not OPTIONAL_MODEL_INSTALL then break end
            OM.tick()
            realExecute('sleep 0.01')
        end
        if OPTIONAL_MODEL_INSTALL then
            -- Exercise the established vanished-worker outcome without a real wait.
            OPTIONAL_MODEL_INSTALL.startedAt=os.time()-1000
            OPTIONAL_MODEL_INSTALL.lastActivity=os.time()-1000
            OM.tick()
        end
    end
    result.active=OPTIONAL_MODEL_INSTALL ~= nil
else
    if os.getenv('PROBE_SWS') then
        reaper.CF_ShellExecute=function(path)
            result.sws=result.sws+1
            result.sws_exact=path == os.getenv('PROBE_PATH')
            if os.getenv('PROBE_SWS') == 'throw' then error('uncertain native dispatch') end
            return os.getenv('PROBE_SWS') ~= 'false'
        end
    end
    local fn=openCapabilitiesPath
    if scenario == 'open' then
        for i=1,100 do
            local name,value=debug.getupvalue(openCapabilitiesPath,i)
            if not name then break end
            if name == 'openPath' then fn=value; break end
        end
        assert(fn ~= openCapabilitiesPath,'openPath upvalue is reachable')
    end
    local path=os.getenv('PROBE_PATH') or ''
    if os.getenv('PROBE_NUL') then path=path .. '\0invalid' end
    local ok,value=pcall(fn,path)
    result.call_ok=ok; result.returned=value == true
end
local function json(v)
    if type(v)=='boolean' or type(v)=='number' then return tostring(v) end
    return '"' .. tostring(v):gsub('[%z\1-\31\\"]',function(c) return string.format('\\u%04x',c:byte()) end) .. '"'
end
local parts={}
for k,v in pairs(result) do parts[#parts+1]=json(k) .. ':' .. json(v) end
print('PROBE_RESULT {' .. table.concat(parts,',') .. '}')
