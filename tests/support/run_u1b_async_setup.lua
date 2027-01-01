local cases = {}
local taskRead
local platform = arg[2] or "linux"
local reportedOS = platform == "macos-arm" and "OSX64" or platform == "macos-intel" and "OSX64" or "Other"
local function frame(key)
    assertf(#world.deferred == 1, "one owned callback")
    world.draws = {}
    world.nextKey = key or 0
    local fn = table.remove(world.deferred, 1)
    fn()
    return fn
end
local function fresh(label, beforeOffer)
    local fixture = mkHome("u1b-"..label,true)
    if platform~="linux" then
        local parent=fixture.home.."/Library/Application Support"
        realExecute("mkdir -p "..q(parent).." && mv "..q(fixture.base).." "..q(parent.."/STEMwerk"))
        fixture.xdg,fixture.base=parent,parent.."/STEMwerk"
        fixture.models,fixture.logs,fixture.state=fixture.base.."/models",fixture.base.."/logs",fixture.base.."/.runtime_state"
    end
    local h, rt = openMenu(reportedOS, {label="u1b-"..label,home=fixture,macArch=platform=="macos-intel" and "x86_64" or "arm64"})
    h.state = h.base .. "/state"; rt.runtimeState = h.state
    realExecute("mkdir -p " .. q(h.state))
    local path = mkTrash(h, "models", "20261115-091010")
    taskRead = SetupOperations.read
    SetupOperations.read = function() return nil end
    if platform=="macos-intel" then MAC_ARCH="x86_64" end
    local now = 10
    reaper.time_precise = function() return now end
    if beforeOffer then beforeOffer(h) end
    assertf(setupLeftoverTrashOffer(rt) == "measuring", "interactive offer must return while measurement is pending")
    local task = menu().setupTasks[1]
    assertf(task.state == "measuring" and task.owner.menu == menu(), "task has captured owner")
    assertf(menu().confirmModal.id == "leftover-trash-measure", "measurement has its own cancellable modal")
    return h, rt, path, task, function(t) now=t end
end
local function finish(task, content)
    SetupOperations.read = taskRead
    writeFile(task.dir .. "/result", content)
    frame()
end
function cases.async_measurement()
    local _, _, path, task = fresh("async")
    local count = #world.execs
    for i=1,20 do local fn=frame(); fn() end
    assertf(#world.execs == count and #world.deferred==1, "pending task polls files without subprocesses or duplicate chains")
    assertf(waitFor(function() return exists(task.dir .. "/result") end, 5), "real detached read-only worker completes")
    SetupOperations.read = taskRead
    frame()
    assertf(task.state == "awaiting_consent" and menu().confirmModal.id == "leftover-trash", "result advances only to consent")
    assertf(not contains(menu().confirmModal.body,"unknown"),"complete successful worker provides a numeric total")
    assertf(exists(path) and (EXT.values.leftoverTrashRefused or "")=="", "measurement never authorizes or deletes")
end
function cases.timeout()
    local _, _, path, task, clock = fresh("timeout")
    task.dir = task.dir .. "-missing"
    clock(17); frame()
    assertf(task.state == "outcome_unknown" and contains(menu().confirmModal.body, "unknown"), "bounded deadline presents unknown size")
    assertf(exists(path), "timeout never dispatches")
end
function cases.cancel()
    local _, _, path, task = fresh("cancel")
    frame(27)
    assertf(task.state=="cancelled" and menu().confirmModal==nil and exists(path), "Escape cancels only measurement")
    assertf((EXT.values.leftoverTrashRefused or "")=="" and (EXT.values.leftoverTrashBusy or "")=="", "cancellation stores no consent/refusal and releases only its lease")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"cancelled read-only worker may finish")
    SetupOperations.read=taskRead
    for i=1,4 do frame() end
    assertf(menu().confirmModal==nil and exists(path),"late result after cancellation cannot authorize or reopen consent")
end
function cases.stale_owner()
    local _, rt, path, task = fresh("stale")
    local old = table.remove(world.deferred,1)
    startExistingRuntimeSetupMenu(rt,"fake.py")
    local successor=menu(); successor.noticeText="successor"
    old(); frame(); old()
    assertf(task.state=="cancelled" and successor.noticeText=="successor" and successor.confirmModal==nil and exists(path), "stale result cannot reacquire a replacement")
end
function cases.partial()
    local _, _, path, task = fresh("partial")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5), "worker finished")
    local data=readAll(task.dir.."/result")
    data=data:gsub("SIZE\n0\n.-END\n", "SIZE\n0\nEND\n")
    finish(task,data)
    assertf(contains(menu().confirmModal.body,"unknown"), "partial total never presented as complete")
end
function cases.changed_set()
    local h, _, path, task = fresh("changed")
    mkTrash(h,"models","20261115-101010")
    -- A late full inventory must differ, even when requested du output was complete.
    task.testChanged = true
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker finished")
    local data=readAll(task.dir.."/result")
    data=data:gsub("END\n", "999 "..h.base.."/state/model-trash/models-20261115-101010\nEND\n")
    finish(task,data)
    assertf(task.state=="failed" and menu().confirmModal.id~="leftover-trash" and exists(path),"changed target snapshot is discarded")
end
function cases.same_path_replacement()
    local _, _, path, task = fresh("replacement")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker finished")
    local data=readAll(task.dir.."/result"):gsub("INVENTORY\n%d+ ","INVENTORY\n999999999 ")
    finish(task,data)
    assertf(task.state=="failed" and menu().confirmModal.id~="leftover-trash" and exists(path),"inode replacement discards result")
end
local function cleanup(label)
    local h, rt, path, measurement = fresh(label)
    assertf(waitFor(function() return exists(measurement.dir.."/result") end,5),"measurement done")
    SetupOperations.read=taskRead; frame()
    frame() -- release input before independent affirmative consent
    local b=modalBtn("yes"); gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=b.x+2,b.y+2,1
    frame()
    local task=menu().setupTasks[#menu().setupTasks]
    assertf(task.kind=="cleanup" and task.id~=measurement.id,"cleanup identity is independent of measurement/display")
    return h,rt,path,task
end
function cases.cleanup_success()
    local _,_,path,task=cleanup("success")
    assertf(task.launchOutcome=="started" and task.state=="dispatch_confirmed","acknowledgement is dispatch only")
    assertf(task.dir and waitFor(function() return exists(task.dir.."/result") end,5),"job-specific record published")
    frame()
    assertf(task.state=="completed_successfully" and not exists(path),"success needs matching rc and absence evidence")
    assertf(contains(menu().confirmModal.body,"Completed"),"completion shown in originating window")
end
function cases.cleanup_missing()
    local _,_,_,task=cleanup("missing")
    task.dir=task.dir.."-missing"; task.deadline=0; frame()
    assertf(task.state=="outcome_unknown","missing evidence cannot become success")
    local n=#world.execs
    for i=1,5 do frame() end
    assertf(#world.execs==n,"no automatic retries")
end

local function resultRecord(task, rc, gone, overrides)
    overrides=overrides or {}
    return "U1B-CLEANUP\n"..(overrides.id or task.dir).."\n"..(overrides.kind or task.targetKind).."\n"..(overrides.path or task.path).."\n"..(overrides.inode or task.inode or "1").."\n"..tostring(rc).."\n"..tostring(gone).."\n"
end
local function terminalVariant(label, rc, gone, overrides, expected)
    local _,_,_,task=cleanup(label)
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"real worker ended before evidence fault injection")
    local before=#world.execs
    writeFile(task.dir.."/result",resultRecord(task,rc,gone,overrides)); frame()
    assertf(#world.execs==before,"a terminal observation cannot dispatch a retry")
    assertf(task.state==expected,"expected "..expected..", got "..task.state)
    local calls=#world.execs
    for i=1,4 do frame() end
    assertf(#world.execs==calls,"terminal results never trigger an automatic retry")
end
function cases.cleanup_nonzero() terminalVariant("nonzero",1,1,nil,"failed") end
function cases.cleanup_partial() terminalVariant("partial-cleanup",0,0,nil,"failed") end
function cases.cleanup_mismatched() terminalVariant("mismatch",0,1,{path="/wrong/target"},"outcome_unknown") end
function cases.cleanup_stale() terminalVariant("stale-record",0,1,{id="old-invocation"},"outcome_unknown") end
function cases.cleanup_wrong_inode() terminalVariant("wrong-inode",0,1,{inode="999999"},"outcome_unknown") end
function cases.cleanup_malformed()
    local _,_,_,task=cleanup("malformed")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"real worker ended")
    writeFile(task.dir.."/result","garbage\n"); frame()
    assertf(task.state=="outcome_unknown","corrupt evidence is unknown")
end
function cases.cleanup_running_evidence()
    local _,_,_,task=cleanup("running")
    local read=SetupOperations.read
    SetupOperations.read=function(path)
        if path==task.dir.."/result" then return nil end
        if path==task.dir.."/running" then return "U1B-CLEANUP\n"..task.dir.."\n"..task.targetKind.."\n"..task.path.."\n" end
        return read(path)
    end
    frame()
    assertf(task.observedStart and task.state=="dispatch_confirmed","start record alone never proves current liveness or success")
    assertf(not task.settled,"observation continues until evidence/deadline")
end
function cases.cleanup_close_reopen()
    local _,rt,_,task=cleanup("close-reopen")
    frame(-1)
    assertf(task.abandoned and task.state~="cancelled","dispatched cleanup survives UI close; it is not cancelled")
    gfx.mouse_cap=0; startExistingRuntimeSetupMenu(rt,"fake.py"); local successor=menu(); successor.noticeText="new owner"
    for i=1,4 do frame() end
    assertf(successor.noticeText=="new owner" and successor.confirmModal==nil,"late completion cannot alter reopened menu")
end
function cases.cleanup_mixed_outcomes()
    local h,rt,path,measurement=fresh("mixed")
    -- Fresh exact consent for three targets; measurement below is a new snapshot, never substituted.
    frame(27)
    mkTrash(h,"models","20261115-111111"); mkTrash(h,"models","20261115-121212")
    SetupOperations.read=taskRead
    assertf(setupLeftoverTrashOffer(rt)=="measuring","fresh set measured")
    measurement=menu().setupTasks[#menu().setupTasks]
    assertf(waitFor(function() return exists(measurement.dir.."/result") end,5),"set measured")
    frame(); frame()
    local calls=0
    setupStartTrashDelete=function() calls=calls+1; if calls==1 then return true,0,"started" end; return false,-1005,"unknown" end
    local b=modalBtn("yes"); gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=b.x+2,b.y+2,1; frame()
    local body=menu().confirmModal.body
    assertf(calls==2 and contains(body,"1 of 3") and contains(body,"Not attempted:"),"mixed launch outcomes stop at first uncertainty")
    frame(); frame(); assertf(calls==2 and exists(path),"polls cannot repeat dispatch")
end
function cases.no_leftovers()
    local _,rt=openMenu("Other",{label="no-leftovers"})
    local before=#world.execs
    assertf(setupLeftoverTrashOffer(rt)=="none" and menu().setupTasks==nil,"no task/worker without eligible targets")
    for i=before+1,#world.execs do assertf(not contains(world.execs[i],"du -sk"),"no unnecessary measure worker") end
end
function cases.measure_failure()
    local _,_,_,task=fresh("failure")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker finished")
    finish(task,readAll(task.dir.."/result"):gsub("SIZE\n0\n","SIZE\n1\n"))
    assertf(contains(menu().confirmModal.body,"unknown"),"nonzero worker result cannot provide numeric total")
end
function cases.measure_malformed()
    local _,_,_,task=fresh("malformed-measure")
    finish(task,"invalid\n")
    assertf(contains(menu().confirmModal.body,"unknown") and task.state=="awaiting_consent","malformed output shows unknown, never size or consent")
end
function cases.measure_mismatched_id()
    local _,_,_,task=fresh("measure-id")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker finished")
    local data=readAll(task.dir.."/result"):gsub("U1B%-MEASURE\n[^\n]+\n","U1B-MEASURE\nold-worker\n")
    finish(task,data)
    assertf(contains(menu().confirmModal.body,"unknown"),"mismatched worker cannot publish size")
end
function cases.measure_late_result()
    local _,_,_,task,clock=fresh("late")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker finished")
    clock(17); SetupOperations.read=taskRead; frame()
    assertf(task.state=="outcome_unknown" and contains(menu().confirmModal.body,"unknown"),"deadline dominates late numeric result")
end
function cases.measure_close()
    local _,_,path,task=fresh("close")
    local old=frame(-1)
    assertf(task.abandoned and task.state=="cancelled" and #world.deferred==0 and exists(path),"window close cancels undelivered read-only measurement")
    old(); assertf(#world.deferred==0,"closed callback cannot restart its loop")
end
function cases.measure_diagnostic_fault()
    local _,_,path,task=fresh("diagnostic")
    SetupOperations.read=function() error("read failed") end
    local realOpen=io.open
    io.open=function(path,mode) if mode=="a" then error("audit failed") end return realOpen(path,mode) end
    frame(); io.open=realOpen
    assertf(task.state=="outcome_unknown" and exists(path) and #world.deferred==1,"observer and diagnostics faults never authorize cleanup or kill the loop")
end
function cases.reentrant_poll()
    local _,_,_,task=fresh("reentrant")
    local count=0
    SetupOperations.read=function() count=count+1; SetupOperations.poll(menu()); return nil end
    local old=frame();old()
    assertf(count==1 and #world.deferred==1 and task.state=="measuring","reentry and replay leave one live loop and one read")
end
function cases.held_input_transition()
    local _,_,path,task=fresh("held-input")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker finished")
    world.heldKeys[13],world.heldKeys[32]=true,true
    gfx.mouse_cap=1
    SetupOperations.read=taskRead; frame(13)
    local modal=menu().confirmModal
    assertf(modal.id=="leftover-trash" and modal.focusedIndex==2 and modal.waitKeyRelease and modal.waitMouseRelease,"consent transition keeps default No and physical input latches")
    for i=1,4 do frame(32) end
    assertf(exists(path) and menu().confirmModal==modal,"held input cannot consent")
end
function cases.status_scales()
    for _,lang in ipairs({"en","nl","de"}) do
        for _,scale in ipairs({0.85,1,1.25,1.5,3}) do
            local _,_,_,task=fresh("scale-"..lang..scale)
            setLanguage(lang); menu().fontScale=scale
            gfx.w,gfx.h=640,480
            frame()
            local render=menu().confirmModal.rendered
            assertf(render and render.innerW>0,"measurement renders")
            for _,b in ipairs(render.buttons) do
                assertf(b.x>=0 and b.y>=0 and b.x+b.w<=gfx.w+1 and b.y+b.h<=gfx.h+1,"Cancel remains reachable at supported scale")
            end
            gfx.setfont(1,"Arial",render.bodyFontSize)
            for _,line in ipairs(render.bodyLines) do assertf(gfx.measurestr(line)<=render.innerW+2,"wrapped status text fits") end
            frame(27); assertf(task.state=="cancelled","localized cancel works")
        end
    end
end

function cases.slow_process()
    local _,_,path,task=fresh("slow-real-process")
    local gate=os.getenv("U1B_GATE")
    assertf(waitFor(function() return exists(gate.."/du.pid") end,5),"real du child reached deterministic gate")
    SetupOperations.read=taskRead
    local calls=#world.execs
    for i=1,25 do local fn=frame();fn() end
    assertf(task.state=="measuring" and #world.execs==calls and not exists(task.dir.."/result") and exists(path),"UI keeps ticking while real child is blocked")
    realExecute("/bin/rm -f "..q(gate.."/du"))
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"unblocked child publishes complete result")
    frame(); assertf(task.state=="awaiting_consent","real worker result delivers only consent")
end
function cases.interrupted_measurement()
    local _,_,path,task=fresh("interrupted-measurement")
    local gate=os.getenv("U1B_GATE")
    assertf(waitFor(function() return exists(gate.."/du.pid") end,5),"own du child ready")
    local pid=readAll(gate.."/du.pid"):match("^(%d+)")
    assertf(pid~=nil,"only signal identified disposable child")
    writeFile(gate.."/du.interrupt", "")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker records interrupted du exit")
    SetupOperations.read=taskRead; frame()
    assertf(contains(menu().confirmModal.body,"unknown") and exists(path),"interrupted measurement never publishes a partial total")
end
function cases.interrupted_cleanup()
    local _,rt,path,task=cleanup("interrupted-cleanup")
    local gate=os.getenv("U1B_GATE")
    assertf(waitFor(function() return exists(gate.."/rm.pid") end,5),"own rm child ready")
    local pid=readAll(gate.."/rm.pid"):match("^(%d+)")
    assertf(pid~=nil,"only signal identified disposable child")
    writeFile(gate.."/rm.interrupt", "")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker records interrupted delete")
    frame(); assertf(task.state=="failed" and exists(path),"interrupted cleanup reports failure and remaining target")
    local calls=#world.execs; for i=1,5 do frame() end
    assertf(#world.execs==calls,"interruption never retries automatically")
    frame(27); gfx.mouse_cap=0
    assertf(setupLeftoverTrashOffer(rt)=="measuring","failed cleanup is eligible for a fresh explicit consent flow")
end
function cases.invalid_names_ignored()
    local _,_,path,task=fresh("invalid-name",function(h) mkTrash(h,"models","20261115-091010-") end)
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"worker complete")
    SetupOperations.read=taskRead; frame()
    assertf(task.state=="awaiting_consent" and not contains(menu().confirmModal.body,"unknown") and exists(path),"invalid trash names are excluded consistently from the exact validated set")
end
function cases.status_reopen()
    local _,_,_,task=cleanup("status-reopen")
    local identity=task.identity
    frame(27); gfx.mouse_cap=0; frame()
    local d=findDrawn(setupText("setup_task_status_label","Cleanup status"),12)
    assertf(d~=nil,"status action remains reachable after result dismissal")
    gfx.mouse_x,gfx.mouse_y,gfx.mouse_cap=d.x+2,d.y+2,1;frame();gfx.mouse_cap=0;frame()
    assertf(menu().confirmModal and menu().confirmModal.id=="setup-task-status" and task.identity==identity,"status action observes the same job without dispatch")
    assertf(#menu().confirmModal.buttons==1 and menu().confirmModal.buttons[1].id=="close","dispatched work offers Close, never a false Cancel")
    for _,scale in ipairs({0.85,1,1.5,3}) do
        menu().fontScale=scale; gfx.w,gfx.h=640,480;frame()
        local render=menu().confirmModal.rendered
        gfx.setfont(1,"Arial",render.bodyFontSize)
        for _,line in ipairs(render.bodyLines) do assertf(gfx.measurestr(line)<=render.innerW+2,"cleanup status wraps") end
        for _,b in ipairs(render.buttons) do assertf(b.y+b.h<=gfx.h+1 and b.x+b.w<=gfx.w+1,"Close remains reachable") end
    end
end
function cases.real_partial_cleanup()
    local _,_,path,task=cleanup("real-partial")
    assertf(waitFor(function() return exists(task.dir.."/result") end,5),"real partial worker ended")
    frame()
    assertf(task.state=="failed" and exists(path) and not exists(path.."/sub/f.bin"),"exit zero plus partial removal is a failure, never successful completion")
    local calls=#world.execs;for i=1,4 do frame() end
    assertf(#world.execs==calls,"partial removal cannot retry automatically")
end
function cases.reopen_active_process()
    local _,rt,path,task=cleanup("real-active")
    local gate=os.getenv("U1B_GATE")
    assertf(waitFor(function() return exists(gate.."/rm.pid") end,5),"own live cleanup reached gate")
    frame(-1); gfx.mouse_cap=0
    assertf(task.abandoned and task.state~="cancelled","closing window cannot cancel dispatched worker")
    startExistingRuntimeSetupMenu(rt,"fake.py")
    local calls=#world.execs
    assertf(setupLeftoverTrashOffer(rt)=="active","reopen observes real process liveness")
    local observer=menu().setupTasks[1]
    assertf(observer~=task and observer.kind=="cleanup_observation" and observer.state=="running" and observer.owner.menu==menu(),"new owner gets a distinct liveness observation")
    for i=calls+1,#world.execs do assertf(not contains(world.execs[i],"rm -rf --"),"reopening never dispatches a second job") end
    realExecute("/bin/rm -f "..q(gate.."/rm"))
    assertf(waitFor(function() return not exists(path) end,5),"original dispatched job continues to completion")
    frame()
    assertf(contains(menu().confirmModal.body,setupText("setup_task_running")),"snapshot truthfully says last check; old completion cannot become a new-owner guarantee")
end
function cases.first_run_no_recursive_scan()
    local h=mkHome("first-run-no-runtime",false)
    if platform~="linux" then
        h.xdg=h.home.."/Library/Application Support";h.base=h.xdg.."/STEMwerk"
    end
    local path=mkTrash(h,"runtime","20261115-010101")
    installStubs(reportedOS,{entry=true,home=h,resource=h.resource,answer=function() return 7 end})
    assertf(#world.boxes==2 and contains(world.boxes[1].text,"unknown") and exists(path),"pre-window first run reports unknown size and remains safe")
    for _,cmd in ipairs(world.execs) do assertf(not contains(cmd,"du -sk"),"first-run UI thread cannot recurse for disk usage") end
    assertf(world.gfxInit==0 and #world.deferred==0,"no ownerless scheduler is introduced before first-run consent")
end
local name=assert(arg[1]); assert(cases[name],name)(); print("PASS u1b-"..name)
