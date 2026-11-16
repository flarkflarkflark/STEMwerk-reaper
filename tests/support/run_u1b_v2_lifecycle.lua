function cases.v2_escape_completion()
    local _,_,path,task=fresh("v2-escape")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker result ready")
    SetupOperations.read=taskRead
    frame(27)
    assertf(task.state=="cancelled" and menu().confirmModal==nil,"Escape belongs to measurement, not a successor consent")
    assertf((EXT.values.leftoverTrashRefused or "")=="" and exists(path),"unseen consent never persists No")
    frame();assertf(menu().confirmModal==nil,"event delivered exactly once")
end
function cases.v2_unknown_identity()
    for _,mode in ipairs({"false","throw"}) do
        local _,_,path,measurement=fresh("v2-identity-"..mode)
        assertf(waitFor(function() return exists(measurement.dir.."/result") end,5),"measurement complete")
        SetupOperations.read=taskRead;frame();frame()
        local original=reaper.ExecProcess
        local dispatches=0
        reaper.ExecProcess=function(cmd,timeout)
            if contains(cmd,"rm -rf --") then
                dispatches=dispatches+1
                assertf(original(cmd,timeout):match("^0"),"actual guarded launch")
                if mode=="throw" then error("lost ack after dispatch") end
                return "-1005\n"
            end
            return original(cmd,timeout)
        end
        local b=modalBtn("yes");gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=b.x+2,b.y+2,1;frame()
        reaper.ExecProcess=original
        local task=menu().setupTasks[#menu().setupTasks]
        assertf(task.kind=="cleanup" and task.launchOutcome=="unknown" and task.dir==nil,"unknown dispatch has no reliable identity")
        assertf(waitFor(function() return not exists(path) end,5),"target really disappears")
        frame()
        assertf(task.state=="outcome_unknown","N11: disappearance without identity is not successful completion")
        assertf(not contains(menu().confirmModal.body,setupText("setup_task_completed_successfully")),"no success in production status presentation")
        for i=1,8 do frame() end
        assertf(dispatches==1 and task.state=="outcome_unknown","no automatic retry or later promotion")
    end
end
function cases.v2_newer_modal()
    local _,_,path,task=fresh("v2-new-modal")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"result ready")
    local m=menu()
    assertf(setupOpenConfirmModal(m,{id="successor-slot",body="Newer supported modal",replaceModal=true,
        buttons={{id="close",label="Close",role="cancel"}}}),"supported modal replacement API")
    local successor=m.confirmModal
    SetupOperations.read=taskRead;frame();frame()
    assertf(m.confirmModal==successor and not successor.resolved,"N27: original measurement cannot replace the newer modal")
    assertf(task.state=="cancelled" and (EXT.values.leftoverTrashBusy or "")=="" and exists(path),"abandoned slot releases only its lease, without action")
end

local function fastWorker()
    local original=SetupOperations.workerSource
    SetupOperations.workerSource=function()
        return original():gsub("WORK_SECONDS = 6.0","WORK_SECONDS = 0.25"):gsub("GROUP_SECONDS = 8.0","GROUP_SECONDS = 0.8")
            :gsub("CLEANUP_RETENTION = 600.0","CLEANUP_RETENTION = 0.6"):gsub("STEP = 0.05","STEP = 0.01")
    end
end
local function gate(name,on)
    local path=os.getenv("U1B_GATE").."/"..name
    if on then writeFile(path,"") else realExecute("/bin/rm -f "..q(path)) end
end
local function live(pid)
    local state=sh("ps -o stat= -p "..assert(tostring(pid):match("^%d+$")).." 2>/dev/null"):match("(%S+)")
    return state~=nil and state:sub(1,1)~="Z"
end
local function pids(name)
    local out={}
    for pid in readAll(os.getenv("U1B_GATE").."/"..name..".pids"):gmatch("%d+") do out[#out+1]=pid end
    return out
end
local function alive(name)
    local n=0;for _,pid in ipairs(pids(name)) do if live(pid) then n=n+1 end end;return n
end
local function wall()
    return tonumber(sh("date +%s.%N"):match("[%d.]+"))
end
local function bounded(label,action)
    gate("du",true)
    local _,rt,path,task=fresh(label,fastWorker)
    assertf(waitFor(function() return exists(os.getenv("U1B_GATE").."/du.pid") end,3),"worker reached gate")
    if action=="close" then frame(-1)
    elseif action=="replace" then
        startExistingRuntimeSetupMenu(rt,"fake.py")
        while #world.deferred>1 do table.remove(world.deferred,1) end
    elseif action=="timeout" then task.deadline=0;frame()
    else frame(27) end
    assertf(waitFor(function() return alive("du")==0 end,2),"actual du lifecycle is bounded without releasing gate")
    assertf(waitFor(function() return not exists(task.dir) end,2),"measurement artifact retires without original UI")
    assertf(exists(path) and (EXT.values.leftoverTrashRefused or "")=="","lifecycle handling cannot consent or persist No")
end
function cases.v2_cancel_worker() bounded("cancel-worker","cancel") end
function cases.v2_close_worker() bounded("close-worker","close") end
function cases.v2_replace_worker() bounded("replace-worker","replace") end
function cases.v2_deadline_worker() bounded("deadline-worker","timeout") end
local function groupCount(groups)
    local n=0
    for id,state in sh("ps -A -o pgid=,stat="):gmatch("(%d+)%s+(%S+)") do
        if groups[id] and state:sub(1,1)~="Z" then n=n+1 end
    end
    return n
end
function cases.v2_five_workers()
    gate("du",true)
    local dirs,groups={},{};local started=wall();local maxTick=0
    for i=1,5 do
        local _,_,_,task=fresh("five-"..i)
        dirs[#dirs+1]=task.dir
        local group=readAll(task.dir.."/owner"):match('"group"%s*:%s*(%d+)');assertf(group~=nil,"owned process group recorded");groups[group]=true
        local t=wall();frame(27);maxTick=math.max(maxTick,wall()-t)
    end
    assertf(waitFor(function() return #pids("du")==5 end,3),"five real workers started")
    local peak=alive("du")
    print(string.format("METRIC five-worker peak=%d peak_group_members=%d max_cancel_tick=%.4fs",peak,groupCount(groups),maxTick))
    assertf(peak>0 and peak<=5 and maxTick<0.25,"real workers overlap while UI remains responsive")
    assertf(waitFor(function() return alive("du")==0 end,10),"five workers self-terminate while gate remains closed")
    assertf(waitFor(function() for _,d in ipairs(dirs) do if exists(d) then return false end end return true end,4),"all five artifacts reclaimed")
    assertf(waitFor(function() return groupCount(groups)==0 end,2),"every owned group member exits")
    print(string.format("METRIC five-worker terminal=%d terminal_group_members=%d total_lifetime=%.3fs",alive("du"),groupCount(groups),wall()-started))
end
function cases.v2_descendants()
    gate("du",true)
    local _,_,_,task=fresh("descendants",fastWorker)
    local child=os.getenv("U1B_GATE").."/descendant.pid"
    assertf(waitFor(function() return exists(child) end,3),"descendant started")
    local pid=readAll(child):match("%d+")
    assertf(waitFor(function() return not live(pid) and alive("du")==0 end,2),"TERM-resistant worker and descendant are killed in owned group")
    assertf(waitFor(function() return not exists(task.dir) end,2),"descendant lock releases before artifact reclamation")
end
function cases.v2_success_artifact()
    local _,_,path,task=fresh("success-artifact",fastWorker)
    assertf(waitFor(function() return exists(task.dir.."/result") end,3),"real successful result available")
    SetupOperations.read=taskRead;frame()
    assertf(task.state=="awaiting_consent" and exists(path),"numeric result authorizes nothing")
    assertf(waitFor(function() return not exists(task.dir) end,2),"successful ephemeral artifact retires independently")
end
function cases.v2_unrelated_process()
    local flag=os.getenv("U1B_GATE").."/unrelated.pid"
    -- Start a second unrelated process asynchronously, whose argv looks like a du wrapper.
    realExecute("/bin/sh -c "..q("sleep 3 & echo $! > \"$1\"; wait").." du "..q(flag).." -sk -- >/dev/null 2>&1 &")
    assertf(waitFor(function() return exists(flag) end,1),"unrelated process recorded")
    local pid=readAll(flag):match("%d+")
    bounded("unrelated-safe","cancel")
    assertf(live(pid),"measurement deadline cannot signal unrelated process")
end
local function pythonRun(code,...)
    local args={...};for i,value in ipairs(args) do args[i]=q(value) end
    local ok=realExecute(q(PYTHON).." -I -c "..q(code).." "..table.concat(args," "))
    assertf(ok==true or ok==0,"disposable Python fixture failed")
end
local function seed(home,kind,variant)
    local name=".stemwerk-setup-"..kind..".0123456789abcdef"
    pythonRun([[import os,sys,json,time
h,n,k,v=sys.argv[1:];p=h+"/"+n
os.mkdir(p,0o700)
for f in ("owner","lock","result"):
 with open(p+"/"+f,"w") as out:
  out.write(json.dumps(dict(version=2,dir=p,kind=k,uid=os.getuid(),created=time.time()-1000,expires=time.monotonic()-1)) if f=="owner" else "fixture")
if v=="symlink":
 os.unlink(p+"/result");os.symlink(h+"/canary",p+"/result")
if v=="extra":open(p+"/foreign","w").close()
if v=="unmarked":os.unlink(p+"/owner")
]],home,name,kind,variant)
    return home.."/"..name
end
function cases.v2_restart_recovery()
    local stale
    local h,_,_,task=fresh("recover",function(h) fastWorker();stale=seed(h.home,"measure","normal") end)
    assertf(waitFor(function() return not exists(stale) end,2),"unlocked abandoned owned artifact recovered on fresh operation")
    assertf(waitFor(function() return not exists(task.dir) end,2),"new artifact also retires")
    assertf(exists(h.base),"recovery never deletes runtime")
end
function cases.v2_unsafe_artifacts()
    for _,variant in ipairs({"symlink","extra","unmarked"}) do
        local stale
        local h,_,_,task=fresh("unsafe-"..variant,function(h)
            fastWorker();writeFile(h.home.."/canary","keep");stale=seed(h.home,"measure",variant)
            realExecute("ln -s "..q(h.home).." "..q(h.home.."/.stemwerk-setup-measure.fedcba9876543210"))
        end)
        assertf(waitFor(function() return not exists(task.dir) end,2),"normal artifact retired")
        assertf(exists(stale) and readAll(h.home.."/canary")=="keep" and exists(h.home.."/.stemwerk-setup-measure.fedcba9876543210/canary"),"unsafe/ambiguous artifacts rejected without following symlinks")
    end
end
function cases.v2_owner_exit()
    gate("du",true)
    local _,_,_,task=fresh("owner-exit",fastWorker)
    writeFile(os.getenv("U1B_GATE").."/owner-exit",task.dir)
    print("PASS u1b-v2_owner_exit")
    os.exit(0) -- The actual Lua owner disappears; Python runner checks independent reclamation.
end
function cases.v2_visible_consent_escape()
    local _,_,_,task=fresh("visible-escape")
    frame()
    assertf(waitFor(function() return exists(task.dir.."/result") end,3),"measurement complete")
    SetupOperations.read=taskRead;frame()
    local modal=menu().confirmModal
    assertf(modal.id=="leftover-trash" and modal.rendered,"successor rendered before receiving input")
    frame(27)
    assertf((EXT.values.leftoverTrashRefused or "")~="" and modal.resolved,"armed visible consent retains decline semantics")
end
function cases.v2_activation_completion()
    for _,key in ipairs({13,32}) do
        local _,_,path,task=fresh("activation-"..key)
        frame()
        assertf(waitFor(function() return exists(task.dir.."/result") end,3),"result ready")
        SetupOperations.read=taskRead;frame(key)
        assertf(task.state=="cancelled" and menu().confirmModal==nil and exists(path),"activation belongs to visible measuring Cancel")
        assertf((EXT.values.leftoverTrashRefused or "")=="","measurement activation is not consent No")
    end
end
function cases.v2_close_completion()
    local _,_,path,task=fresh("close-completion")
    assertf(waitFor(function() return exists(task.dir.."/result") end,3),"ready")
    SetupOperations.read=taskRead;local old=frame(-1)
    old()
    assertf(task.state=="cancelled" and #world.deferred==0 and (EXT.values.leftoverTrashRefused or "")=="" and exists(path),"window close owns the transition and cannot persist consent")
end
function cases.v2_rapid_cancel()
    local _,rt,path,task=fresh("rapid-cancel")
    local old=frame(27)
    assertf(setupLeftoverTrashOffer(rt)=="measuring","new request after cancellation")
    local successor=menu().setupTasks[#menu().setupTasks]
    assertf(successor.identity~=task.identity,"fresh operation identity")
    old();assertf(#world.deferred==1,"old callback cannot add a chain")
    assertf(waitFor(function() return exists(successor.dir.."/result") end,3),"new result")
    SetupOperations.read=taskRead;frame();frame()
    assertf(menu().confirmModal.id=="leftover-trash" and exists(path) and (EXT.values.leftoverTrashRefused or "")=="","only new request can present consent")
end
function cases.v2_active_cleanup_artifacts()
    gate("rm",true)
    local h,rt,path,measurement=fresh("active-evidence",fastWorker)
    assertf(waitFor(function() return exists(measurement.dir.."/result") end,3),"size available")
    SetupOperations.read=taskRead;frame();frame()
    local b=modalBtn("yes");gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=b.x+2,b.y+2,1;frame()
    local job=menu().setupTasks[#menu().setupTasks]
    assertf(waitFor(function() return exists(os.getenv("U1B_GATE").."/rm.pid") end,3),"cleanup running")
    frame(27);gfx.mouse_cap=0
    pythonRun([[import json,sys,time
p=sys.argv[1]+"/owner"
v=json.load(open(p));v["created"]=time.time()-1000;v["expires"]=time.monotonic()-1
with open(p,"w") as f:json.dump(v,f)
]],job.dir)
    mkTrash(h,"models","20261115-202020")
    assertf(setupLeftoverTrashOffer(rt)=="measuring","same HOME recovery while old cleanup remains active")
    local scan=menu().setupTasks[#menu().setupTasks];frame(27)
    assertf(waitFor(function() return not exists(scan.dir) end,2),"cancelled measurement retires")
    assertf(exists(path) and exists(job.dir.."/running") and alive("rm")==1,"active cleanup evidence and process survive measurement cancellation and collection")
    gate("rm",false)
    assertf(waitFor(function() return exists(job.dir.."/result") end,3),"active job completes with matching evidence")
    assertf(waitFor(function() return not exists(job.dir) end,2),"terminal cleanup diagnostics have independent bounded retention")
end
function cases.v2_identity_refusal()
    fresh("identity-refusal",fastWorker)
    pythonRun([[import ast,os,sys
source=bytes.fromhex(sys.argv[1]).decode();tree=ast.parse(source)
fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="terminate_measurement_group")
class Probe:
 def __init__(self):self.calls=[]
 def getpgrp(self):return 123
 def getsid(self,p):return 456
 def killpg(self,g,s):self.calls.append((g,s))
p=Probe();env={"os":p};exec(compile(ast.Module(body=[fn],type_ignores=[]),"worker","exec"),env)
try:env["terminate_measurement_group"](123,9)
except RuntimeError:pass
assert p.calls==[],"a mismatched session may not receive any signal"
p.getsid=lambda _:123
try:env["terminate_measurement_group"](999,9)
except RuntimeError:pass
assert p.calls==[],"a stale/foreign group identity may not receive any signal"
fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="until")
class Clock:
 def __init__(self):self.values=iter((0.99,1.01));self.sleeps=[]
 def monotonic(self):return next(self.values)
 def sleep(self,n):assert n>=0,"worker deadline crossed into a negative sleep";self.sleeps.append(n)
c=Clock();env={"time":c,"STEP":0.05};exec(compile(ast.Module(body=[fn],type_ignores=[]),"worker","exec"),env)
env["until"](1.0)
assert len(c.sleeps)<=1

]],(SetupOperations.workerSource():gsub(".",function(c)return string.format("%02x",c:byte())end)))
end
function cases.v2_worker_exception()
    local _,_,path,task=fresh("worker-exception",function()
        fastWorker()
        local code=SetupOperations.workerSource
        SetupOperations.workerSource=function()
            local text,n=code():gsub("        p1, p2, %*targets = sys%.argv%[3:%]",'        raise RuntimeError("injected worker exception")\n        p1, p2, *targets = sys.argv[3:]')
            assertf(n==1,"worker fault injection is unique")
            return text
        end
    end)
    assertf(waitFor(function() return not exists(task.dir) end,2),"watchdog/janitor survive main worker exception")
    task.deadline=0;SetupOperations.read=taskRead;frame()
    assertf(task.state=="outcome_unknown" and exists(path) and (EXT.values.leftoverTrashRefused or "")=="","exception is not consent or success")
end
function cases.v2_construction_exception()
    for _,key in ipairs({27,-1}) do
        local h,rt=openMenu("Other",{label="constructor-"..key})
        h.state=h.base.."/state";rt.runtimeState=h.state
        realExecute("mkdir -p "..q(h.state));local path=mkTrash(h,"models","20261115-151515")
        fastWorker();local original=SetupOperations.workerSource
        SetupOperations.workerSource=function()
            local text,n=original():gsub("    dfd = os.open%(",'    raise RuntimeError("constructor failure")\n    dfd = os.open(')
            assertf(n==1,"unique construction fault")
            return text
        end
        assertf(setupLeftoverTrashOffer(rt)=="measuring","failed worker still has owned truthful presentation")
        local task=menu().setupTasks[1]
        assertf(task.state=="outcome_unknown" and task.dir==nil,"failed construction produces no reliable result identity")
        pythonRun([[import os,sys
assert not any(n.startswith(".stemwerk-setup-") for n in os.listdir(sys.argv[1])),"partial construction artifact leaked"
]],h.home)
        frame(key)
        assertf(task.state=="cancelled" and (EXT.values.leftoverTrashRefused or "")=="" and exists(path),"an unseen successor cannot persist a decision")
        if key<0 then assertf(#world.deferred==0,"close stays closed") else assertf(menu().confirmModal==nil,"Escape withdraws unseen request") end
    end
end
function cases.v2_interrupted_retirement()
    local retired
    local h,_,_,task=fresh("retirement-restart",function(h)
        fastWorker();local old=seed(h.home,"measure","normal")
        pythonRun([[import os,sys
p=sys.argv[1];s=os.stat(p);n=".stemwerk-setup-retired.measure.%x.%x.%x.%s"%(s.st_dev,s.st_ino,s.st_uid,p.rsplit(".",1)[1]);dest=os.path.dirname(p)+"/"+n
os.rename(p,dest);os.unlink(dest+"/owner");os.unlink(dest+"/result")
with open(sys.argv[2],"w") as f:f.write(dest)
]],old,h.home.."/retired-path")
        retired=readAll(h.home.."/retired-path")
    end)
    assertf(waitFor(function() return not exists(retired) end,2),"identity-bound interrupted retirement recovered without owner-file guessing")
    assertf(waitFor(function() return not exists(task.dir) end,2),"current ephemeral artifact retires")
    assertf(exists(h.base),"retirement cannot remove runtime")
end

function cases.v2_runtime_interpreter()
    for _,mode in ipairs({"external","managed"}) do
        local h=mkHome("runtime-interpreter-"..mode,true)
        if platform~="linux" then
            local parent=h.home.."/Library/Application Support"
            realExecute("mkdir -p "..q(parent).." && mv "..q(h.base).." "..q(parent.."/STEMwerk"))
            h.xdg,h.base=parent,parent.."/STEMwerk";h.models,h.logs,h.state=h.base.."/models",h.base.."/logs",h.base.."/.runtime_state"
        end
        local py=h.base.."/.venv/bin/python"
        if mode=="external" then
            realExecute("/bin/rm -f "..q(py).." && ln -s "..q(PYTHON).." "..q(py))
        else
            realExecute("mkdir -p "..q(h.base.."/python/bin"))
            local shim="#!/bin/sh\ncase \"$*\" in *STEMWERK_SETUP_WORKER_V2*) exec "..q(PYTHON).." \"$@\";; esac\nprintf \"%s\\n\" "..q(h.base.."/python/bin/python3").."\n"
            writeFile(py,shim);writeFile(h.base.."/python/bin/python3",shim)
            realExecute("chmod 755 "..q(py).." "..q(h.base.."/python/bin/python3"))
        end
        local _,rt=openMenu(reportedOS,{home=h})
        gfx.mouse_cap=0;frame()
        local d=findDrawn(setupText("setup_choice_delete_runtime_label","Delete runtime..."),12)
        assertf(d~=nil,"runtime action visible")
        gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=d.x+2,d.y+2,1;frame();gfx.mouse_cap=0;frame()
        local b=modalBtn("yes");gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=b.x+2,b.y+2,1;frame();gfx.mouse_cap=0;frame()
        b=modalBtn("delete");gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=b.x+2,b.y+2,1;frame()
        local task=menu().setupTasks[#menu().setupTasks]
        assertf(task.launchOutcome=="started" and task.dir~=nil,"runtime move retains a usable keeper interpreter")
        if mode=="managed" then assertf(task.owner.workerPython==task.path.."/python/bin/python3","canonical managed executable follows the guarded move")
        else assertf(task.owner.workerPython:sub(1,#h.base)~=h.base,"external base executable remains outside deleted runtime") end
        assertf(waitFor(function() return exists(task.dir.."/result") end,5),"real guarded runtime cleanup completed")
        gfx.mouse_cap=0;frame()
        assertf(task.state=="completed_successfully" and not exists(task.path) and exists(PYTHON),"completion is verified; real interpreter target is untouched")
        frame(-1)
    end
end
local name=assert(arg[1]);assert(cases[name],name)();print("PASS u1b-"..name)
