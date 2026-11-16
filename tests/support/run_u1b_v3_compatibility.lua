-- Report-49 reproductions, using the existing real worker and owned callback harness.
local function homeVariant(home, variant)
    if variant=="trailing" then return home.."/" end
    if variant=="repeated" then return (home:gsub("/home$","//home")) end
    if variant=="dot" then return home.."/./" end
    if variant=="double_leading" then return "/"..home end
    if variant=="triple_leading" then return "//"..home end
    return home
end
local function newWorld(label)
    local h=mkHome(label,true)
    if platform~="linux" then
        local parent=h.home.."/Library/Application Support"
        realExecute("mkdir -p "..q(parent).." && mv "..q(h.base).." "..q(parent.."/STEMwerk"))
        h.xdg,h.base=parent,parent.."/STEMwerk";h.models,h.logs,h.state=h.base.."/models",h.base.."/logs",h.base.."/.runtime_state"
    end
    return openMenu(reportedOS,{home=h,macArch=platform=="macos-intel" and "x86_64" or "arm64"})
end
local function launches()
    local n=0;for _,cmd in ipairs(world.execs) do if contains(cmd,"rm -rf --") then n=n+1 end end;return n
end
local function click(label)
    gfx.mouse_cap=0;frame()
    local d=findDrawn(label,12);assertf(d~=nil,"control visible: "..label)
    gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=d.x+2,d.y+2,1;frame();gfx.mouse_cap=0;frame()
end
local function completed(task)
    assertf(task.launchOutcome=="started" and task.dir~=nil,"guarded keeper confirmed dispatch with identity")
    assertf(waitFor(function()return exists(task.dir.."/result")end,5),"real guarded completion record")
    SetupOperations.read=taskRead;frame();assertf(task.state=="completed_successfully" and not exists(task.path),"matching completion and real target absence")
end
for _,v in ipairs({"canonical","trailing","repeated","dot","spaces","double_leading","triple_leading"}) do
    local variant=v
    cases["v3_home_"..variant]=function()
        local h,_,path,task=fresh("v3-home-"..variant..(variant=="spaces" and " with spaces" or ""),function(h)
            envMap.HOME=homeVariant(h.home,variant)
        end)
        local expected=variant=="double_leading" and "/"..h.home or h.home
        assertf(task.dir:sub(1,#expected+1)==expected.."/","HOME spelling normalized once; double-leading semantics retained")
        assertf(waitFor(function()return exists(task.dir.."/result")end,5),"equivalent HOME supports real measurement")
        SetupOperations.read=taskRead;frame();frame()
        assertf(task.state=="awaiting_consent" and not contains(menu().confirmModal.body,"unknown"),"complete measured total is numeric")
        assertf(exists(path) and launches()==0,"measurement grants no deletion consent")
        click(setupText("yes","Yes"));local job=menu().setupTasks[#menu().setupTasks];completed(job)
        assertf(not exists(path) and launches()==1,"leftover cleanup dispatched exactly once")
        frame(27)
        click(setupText("setup_choice_delete_models_label","Delete models..."))
        click(setupText("yes","Yes"));click(setupText("setup_delete_button_label","Delete"))
        if variant=="double_leading" and platform~="linux" then
            -- H2 treats this ambiguous spelling as a foreign UNC model-cache path.
            -- Preserve its existing refusal; never collapse // into / to bypass it.
            assertf(launches()==1 and exists(h.models) and exists(h.base),"ambiguous // namespace retains H2 refusal without another dispatch")
        else
            local modelsJob=menu().setupTasks[#menu().setupTasks]
            assertf(modelsJob~=job,"Delete Models creates its own cleanup identity")
            completed(modelsJob)
            assertf(exists(h.base) and launches()==2,"Delete Models preserves the runtime and does not retry")
        end
        frame(-1)
        -- The exact v2 runtime-interpreter production flow, with each HOME spelling.
        local originalOpen,originalMake=openMenu,mkHome
        if variant=="spaces" then mkHome=function(label,...)return originalMake(label.." with spaces",...)end end
        openMenu=function(...)
            local a,b,c=originalOpen(...);envMap.HOME=homeVariant(a.home,variant);return a,b,c
        end
        if variant=="double_leading" and platform~="linux" then
            local ambiguous=newWorld("v3-ambiguous-runtime")
            envMap.HOME=homeVariant(ambiguous.home,variant)
            click(setupText("setup_choice_delete_runtime_label","Delete runtime..."))
            click(setupText("yes","Yes"));click(setupText("setup_delete_button_label","Delete"))
            assertf(launches()==0 and exists(ambiguous.base) and menu().confirmModal~=nil,"ambiguous // runtime namespace retains the existing H2/H3 refusal")
            frame(-1)
        else cases.v2_runtime_interpreter() end
        openMenu,mkHome=originalOpen,originalMake
    end
end
function cases.v3_home_safety()
    local h,rt=newWorld("v3-home-safety")
    local prefix=SetupOperations.workerSource():match("^(.-)homefd = os.open")
    assertf(prefix~=nil,"worker root-validation boundary")
    -- Run the actual validation statements with a fake open, never an actual root HOME.
    pythonRun([[import ast,os,sys,types
source=bytes.fromhex(sys.argv[1]).decode();tree=ast.parse(source)
# getHome canonicalization is exercised separately through the actual Lua offer.
checks=[n for n in tree.body if isinstance(n,(ast.If,ast.Assign)) and n.lineno>=source[:source.index('home, mode =')].count('\n')+1]
for home,mode in [('/', 'measure'),('//','measure'),('relative/home','measure'),('', 'measure'),('/tmp','invalid')]:
 env={'os':os,'sys':types.SimpleNamespace(argv=['worker',home,mode]),'FILES':{'measure':set(),'cleanup':set()}}
 try:exec(compile(ast.Module(body=checks,type_ignores=[]),'worker-root','exec'),env)
 except SystemExit:continue
 raise AssertionError('unsafe root/mode accepted: '+repr((home,mode)))
]],(prefix:gsub('.',function(c)return string.format('%02x',c:byte())end)))
    local raw=SetupOperations.workerSource
    for _,suffix in ipairs({"", "/", "/./"}) do
        local alias=h.root.."/alias";realExecute("ln -s "..q(h.home).." "..q(alias).." 2>/dev/null")
        local arg=setupDeleteExecArg(alias..suffix)
        local cmd=q(PYTHON).." -I -S -B -c "..setupDeleteExecArg(SetupOperations.workerCode()).." "..arg.." measure "..q(h.state).." "..q(h.state).." "..q(h.base)
        local ack=reaper.ExecProcess(cmd,1000);assertf(type(ack)=="string" and ack:match("^1\n"),"HOME symlink rejected even with redundant suffix")
    end
    for _,home in ipairs({h.home.."/../home",h.home.."/missing/../home","relative/home"}) do
        local cmd=q(PYTHON).." -I -S -B -c "..setupDeleteExecArg(SetupOperations.workerCode()).." "..q(home).." measure "..q(h.state).." "..q(h.state).." "..q(h.base)
        local ack=reaper.ExecProcess(cmd,1000);assertf(type(ack)=="string" and ack:match("^1\n"),"parent traversal and relative HOME remain refused")
    end
    for _,suffix in ipairs({"/../home","/missing/../home"}) do
        local bad,brt=newWorld("v3-traversal-"..suffix:gsub("/","-"))
        bad.state=bad.base.."/state";brt.runtimeState=bad.state;realExecute("mkdir -p "..q(bad.state));mkTrash(bad,"models","20261115-091010")
        envMap.HOME=bad.home..suffix
        local result=setupLeftoverTrashOffer(brt)
        local task=menu().setupTasks and menu().setupTasks[1]
        assertf(launches()==0 and (not task or (task.dir==nil and task.state=="outcome_unknown")),"HOME parent components are never collapsed into an authorized root")
        assertf(result=="measuring" or result=="none" or result=="error","invalid HOME fails closed at discovery or measurement")
        if result=="measuring" then frame(27) end
    end
    assertf(setupDeleteExecArg(h.home.."\n")==nil and setupDeleteExecArg(h.home.."\0")==nil,"malformed HOME cannot cross the argv boundary")
    assertf(launches()==0 and exists(h.base),"invalid roots authorize nothing")
end
function cases.v3_keeper_ack()
    local h,_,path=fresh("v3-keeper-ack")
    local function refused(target,code)
        local before=launches();local ok,rc,outcome=setupStartTrashDelete("models",target)
        local task=menu().setupTasks[#menu().setupTasks]
        assertf(not ok and rc==code and outcome=="unknown","actual guarded-shell exit propagates: "..code)
        assertf(task.state=="outcome_unknown" and task.dir==nil,"guard refusal cannot confirm dispatch or invent identity")
        for i=1,8 do frame() end
        assertf(launches()==before+1 and task.state=="outcome_unknown" and exists(path),"refusal causes no retry or unauthorized deletion")
    end
    refused(h.base.."/state/model-trash/models-20990101-000000",3)
    refused(h.base.."/state/not-a-trash/models-1",2)
    local before=#world.execs;local ok,rc,outcome=setupStartTrashDelete("models","bad\npath")
    assertf(not ok and rc==-1 and outcome=="not_started" and #world.execs==before,"explicit rejection is pre-dispatch")
    local started,zero,status=setupStartTrashDelete("models",path)
    assertf(started and zero==0 and status=="started","real guarded dispatch acknowledged")
    completed(menu().setupTasks[#menu().setupTasks])
end
function cases.v3_keeper_wire()
    for _,replacement in ipairs({'b"not-json\\n"','b"\\n"','b"[0]\\n"'}) do
        local _,_,path=fresh("v3-wire")
        local source=SetupOperations.workerSource
        SetupOperations.workerSource=function()
            -- Use a literal replacement to avoid coupling the oracle to gsub escaping.
            local needle='(json.dumps([rc, text]) + "\\n").encode()'
            local at=source():find(needle,1,true);assertf(at~=nil,"actual keeper notification boundary")
            return source():sub(1,at-1)..replacement..source():sub(at+#needle)
        end
        local ok,rc,status=setupStartTrashDelete("models",path)
        local task=menu().setupTasks[#menu().setupTasks]
        assertf(not ok and rc~=0 and status=="unknown" and task.dir==nil,"missing/malformed keeper acknowledgement stays unknown")
        assertf(waitFor(function()return not exists(path)end,5),"wire corruption can lose a real dispatch acknowledgement")
        local count=launches();for i=1,8 do frame() end
        assertf(task.state=="outcome_unknown" and launches()==count,"no success inference or automatic retry after lost acknowledgement")
    end
end
function cases.v3_artifact_ownership()
    local retained={};local expired
    local h,_,_,task=fresh("v3-artifact-validation",function(h)
        fastWorker()
        pythonRun([[import os,sys,json,time
h=sys.argv[1]
for i,variant in enumerate(('mode','dir','kind','version','uid','cleanup-fresh','measure-fresh','expired')):
 kind='cleanup' if variant=='cleanup-fresh' else 'measure';p=h+'/.stemwerk-setup-'+kind+'.%016x'%i
 os.mkdir(p,0o700);owner=dict(version=2,dir=p,kind=kind,uid=os.getuid(),created=time.time()-1000,expires=time.monotonic()-1)
 if variant=='mode':os.chmod(p,0o755)
 if variant=='dir':owner['dir']=h+'/wrong'
 if variant=='kind':owner['kind']='cleanup'
 if variant=='version':owner['version']=1
 if variant=='uid':owner['uid']+=1
 if variant.endswith('-fresh'):owner['expires']=time.monotonic()+99999
 for f in ('owner','lock','result'):
  with open(p+'/'+f,'w')as out:out.write(json.dumps(owner)if f=='owner'else 'fixture')
]],h.home)
        for i=0,6 do retained[#retained+1]=h.home.."/.stemwerk-setup-"..(i==5 and "cleanup" or "measure")..string.format(".%016x",i) end
        expired=h.home.."/.stemwerk-setup-measure.0000000000000007"
    end)
    assertf(waitFor(function()return not exists(expired)end,2),"control: valid expired owned state is reclaimed")
    for _,path in ipairs(retained) do assertf(exists(path.."/result"),"mode/owner/expiry rejection preserves state: "..path) end
    assertf(waitFor(function()return not exists(task.dir)end,2),"new worker still reclaims its own state")
    assertf(exists(h.base),"collector never removes runtime")
end
function cases.v3_term_phase()
    gate("du",true)
    local _,_,_,task=fresh("v3-term-phase")
    local begin=wall()
    assertf(waitFor(function()return exists(os.getenv("U1B_GATE").."/term")end,7.3),"TERM must occur around six seconds, before the eight-second KILL ceiling")
    local elapsed=wall()-begin
    assertf(elapsed>4.8 and elapsed<7.3,"native TERM phase timing")
    assertf(waitFor(function()return alive("du")==0 end,1),"TERM-responsive worker exits before KILL")
    assertf(waitFor(function()return not exists(task.dir)end,3),"native artifact reclamation remains bounded")
    print(string.format("METRIC native_term=%.3fs terminal_du=%d",elapsed,alive("du")))
end
function cases.v3_unseen_enter()
    for _,key in ipairs({13,32}) do
        local h,rt=newWorld("v3-unseen-"..key)
        h.state=h.base.."/state";rt.runtimeState=h.state;realExecute("mkdir -p "..q(h.state));local path=mkTrash(h,"models","20261115-091010")
        writeFile(h.base.."/.venv/bin/python","#!/bin/sh\nexit 3\n")
        assertf(setupLeftoverTrashOffer(rt)=="measuring","immediate failure retains unknown-size question")
        local modal=menu().confirmModal;assertf(modal and not modal.firstVisible and modal.measurementTask,"successor created outside tick is still unseen")
        world.heldKeys[key]=true
        for i=1,5 do frame(key) end
        assertf(not modal.resolved and (EXT.values.leftoverTrashRefused or "")=="" and launches()==0 and exists(path),"held Enter/Space into unseen successor cannot persist No")
        world.heldKeys[key]=nil;frame(0);frame(0)
        assertf(not modal.resolved and launches()==0,"release alone never activates")
        frame(13);assertf(modal.resolved and (EXT.values.leftoverTrashRefused or "")~="" and exists(path),"independent visible default-No activation retains decline semantics")
    end
end
function cases.v3_missing_python()
    for _,decision in ipairs({"no","yes","unavailable-shell"}) do
        local h,rt=newWorld("v3-missing-python-"..decision)
        h.state=h.base.."/state";rt.runtimeState=h.state;realExecute("mkdir -p "..q(h.state));local path=mkTrash(h,"models","20261115-091010")
        realExecute("/bin/rm -f "..q(h.base.."/.venv/bin/python"))
        assertf(setupLeftoverTrashOffer(rt)=="measuring","missing Python retains an owned unknown-size offer")
        local modal=menu().confirmModal
        assertf(modal and modal.id=="leftover-trash" and contains(modal.body,"unknown") and contains(modal.body,setupText("setup_task_python_unavailable")),"visible reason explains unavailable measurement")
        assertf(launches()==0 and exists(path),"no implicit consent, install or repair")
        frame();frame()
        if decision=="no" then frame(27);assertf(exists(path) and launches()==0,"No remains non-destructive")
        else
            if decision=="unavailable-shell" then
                local original=reaper.ExecProcess
                reaper.ExecProcess=function(cmd,to)if contains(cmd,"rm -rf --")then world.execs[#world.execs+1]=cmd;return "127\nlauncher unavailable" end;return original(cmd,to)end
            end
            click(setupText("yes","Yes"));local task=menu().setupTasks[#menu().setupTasks]
            if decision=="yes" then assertf(waitFor(function()return not exists(path)end,5),"explicit Yes uses the existing guarded shell launcher")
            else assertf(exists(path) and task.launchOutcome=="unknown","unavailable launcher never confirms dispatch") end
            for i=1,8 do frame() end
            assertf(task.state=="outcome_unknown" and task.dir==nil and launches()==1,"no diagnostic identity means unknown completion, never retry")
        end
    end
end
local name=assert(arg[1]);assert(cases[name],name)();print("PASS u1b-"..name)
