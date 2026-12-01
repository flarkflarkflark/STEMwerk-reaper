-- Focused module tests. The real callback is exercised by the production-chain driver.
local here = debug.getinfo(1, 'S').source:match('@?(.*[/\\])') or ''
local M = dofile(here .. '../../scripts/reaper/_internal/STEMwerk_Dereverb_Import.lua')
local passed, failed = 0, 0
local function check(value, name)
    if value then passed = passed + 1; print('PASS ' .. name)
    else failed = failed + 1; print('FAIL ' .. name) end
end
local paths = {dry='/current/dry.wav', reverb='/current/reverb.wav'}
local function response(dry, reverb)
    return 'OK:' .. #dry .. ':' .. dry .. #reverb .. ':' .. reverb
end
local state = {outputDir='/current', inputFile='/current/input.wav', runId='run-1',
    stdoutFile='/current/stdout.txt', doneFile='/current/done.txt',
    exitCodeFile='/current/exit_code.txt', pythonPath='python',
    validatorScript='validator.py', quoteArg=function(x) return x end,
    execProcess=function() return 0, response(paths.dry, paths.reverb) end}
local function approved() local valid, _, map = M.gateDereverbImport(state); assert(valid); return map end
local ok, reason, result = M.gateDereverbImport(state)
check(ok and reason=='ok' and result.dry==paths.dry and result.reverb==paths.reverb, 'validated path map returned')
local bad = {}
for k,v in pairs(state) do bad[k]=v end
bad.execProcess=function() return 2, 'ERROR:invalid_dry' end
check(M.gateDereverbImport(bad)==false, 'validator failure rejects')
bad.execProcess=function() return 0, 'OK:broken' end
check(M.gateDereverbImport(bad)==false, 'malformed receipt rejects')
bad.runId=''
check(M.gateDereverbImport(bad)==false, 'missing run id rejects')
check(M.assertNewTracksOnly({createNewTracks=true,stemFileDestination='temp'})==true, 'safe settings accepted')
for _, setting in ipairs({'deleteOriginal','deleteOriginalTrack','muteOriginal','muteOriginalTrack','muteSelection','deleteSelection'}) do
    local s={createNewTracks=true,stemFileDestination='temp'}; s[setting]=true
    check(M.assertNewTracksOnly(s)==false, setting .. ' rejected')
end
check(M.assertNewTracksOnly({createNewTracks=false,stemFileDestination='temp'})==false, 'in place rejected')
check(M.assertNewTracksOnly({createNewTracks=true,stemFileDestination='custom'})==false, 'custom destination rejected')

local function mock(opts)
    opts=opts or {}
    local state={tracks={}, insertCalls=0, deleteCalls=0, undoBegin=0, undoEnd=0,
        undoCalls=0, createdSources=0, attachedSources=0}
    local r={}
    function r.CountTracks() return #state.tracks end
    function r.Undo_BeginBlock() state.undoBegin=state.undoBegin+1; state.snapshot=#state.tracks end
    function r.Undo_EndBlock() state.undoEnd=state.undoEnd+1 end
    function r.Undo_DoUndo2()
        state.undoCalls=state.undoCalls+1
        if opts.failUndo then error('undo failed') end
        while #state.tracks>state.snapshot do table.remove(state.tracks) end
    end
    function r.InsertTrackAtIndex(idx)
        state.insertCalls=state.insertCalls+1
        if opts.failInsert and state.insertCalls==opts.failInsert then return end
        table.insert(state.tracks,idx+1,{items={}})
    end
    function r.GetTrack(_,idx)
        if opts.failGetTrack and state.insertCalls==opts.failGetTrack then return nil end
        return state.tracks[idx+1]
    end
    function r.GetSetMediaTrackInfo_String(tr, _, name, set) tr.name=name; return true,name end
    function r.AddMediaItemToTrack(tr)
        if opts.failItem and state.insertCalls==opts.failItem then return nil end
        local item={position=0,length=0}; table.insert(tr.items,item); return item
    end
    function r.AddTakeToMediaItem(item)
        if opts.failTake and state.insertCalls==opts.failTake then return nil end
        local take={}; item.take=take; return take
    end
    function r.PCM_Source_CreateFromFile(path)
        if opts.failSource and state.insertCalls==opts.failSource then return nil end
        state.createdSources=state.createdSources+1; return {path=path}
    end
    function r.SetMediaItemTake_Source(take,src)
        if not opts.failAttach then take.source=src; state.attachedSources=state.attachedSources+1 end
    end
    function r.GetMediaItemTake_Source(take) return take.source end
    function r.GetMediaSourceFileName(src) return src.path end
    function r.GetMediaSourceLength(src) return 5, false end
    function r.GetMediaSourceSampleRate(src) return 44100 end
    function r.GetMediaSourceNumChannels(src) return 2 end
    function r.SetMediaItemInfo_Value(item,key,value)
        if key=='D_POSITION' then item.position=value elseif key=='D_LENGTH' then item.length=value end
    end
    function r.GetMediaItemInfo_Value(item,key)
        if key=='D_POSITION' then return item.position elseif key=='D_LENGTH' then return item.length end
    end
    function r.DeleteTrack(tr)
        state.deleteCalls=state.deleteCalls+1
        if opts.failDelete then error('delete failed') end
        for i=#state.tracks,1,-1 do if state.tracks[i]==tr then table.remove(state.tracks,i); return end end
    end
    return r,state
end
local r,s=mock()
local yes,why,count=M.importDereverbStems(r,result,10,5)
check(yes and why=='ok' and count==2, 'two-track import succeeds')
check(#s.tracks==2 and s.tracks[1].name=='Dry' and s.tracks[2].name=='Reverb', 'track identities')
check(s.createdSources==2 and s.attachedSources==2, 'two attached audio sources')
check(s.tracks[1].items[1].take.source.path==paths.dry and s.tracks[2].items[1].take.source.path==paths.reverb, 'correct source paths')
check(s.tracks[1].items[1].position==10 and s.tracks[2].items[1].length==5, 'timeline alignment')
check(s.undoBegin==1 and s.undoEnd==1, 'balanced successful undo')
for _,case in ipairs({{failInsert=2},{failGetTrack=2},{failItem=2},{failTake=2},{failSource=2},{failAttach=true}}) do
    local rr,ss=mock(case)
    local good=M.importDereverbStems(rr,approved(),10,5)
    check(good==false and #ss.tracks==0, 'failure rolls back: '..(next(case) or '?'))
    check(ss.undoBegin==ss.undoEnd, 'failure balances undo')
end
r,s=mock({failSource=2,failDelete=true})
local resultOk,resultReason=M.importDereverbStems(r,approved(),10,5)
check(not resultOk and #s.tracks==0 and s.undoCalls==1, 'DeleteTrack failure uses operation undo')
r,s=mock({failSource=2,failDelete=true,failUndo=true})
resultOk,resultReason=M.importDereverbStems(r,approved(),10,5)
check(not resultOk and #s.tracks>0 and resultReason:find('rollback_incomplete',1,true), 'failed rollback reported')
check(M.importDereverbStems(r,{dry='x'},10,5)==false, 'incomplete output set rejected')
check(M.importDereverbStems(r,{dry=paths.dry,reverb=paths.reverb},10,5)==false, 'copied unvalidated map rejected')
local changed=approved(); changed.dry='/substituted/dry.wav'
check(M.importDereverbStems(r,changed,10,5)==false, 'mutated validated map rejected')

-- Plus import applies snapshot stem colors to track and item through the
-- configured host callbacks; entries without colors are left untouched.
local applied = {}
M.configure({
    rgbToReaperColor=function(red, green, blue) return red * 65536 + green * 256 + blue end,
    applyTrackColor=function(track, color) applied[#applied + 1] = {'track', track, color} end,
    applyItemColor=function(item, color) applied[#applied + 1] = {'item', item, color} end,
})
local plusPaths = {vocals='/current/vocals.wav', instrumental='/current/instrumental.wav'}
local plusState = {outputDir='/current', inputFile='/current/input.wav', runId='run-2',
    stdoutFile='/current/stdout.txt', doneFile='/current/done.txt',
    exitCodeFile='/current/exit_code.txt', pythonPath='python',
    validatorScript='validator.py', quoteArg=function(x) return x end,
    execProcess=function() return 0, response(plusPaths.vocals, plusPaths.instrumental) end,
    plusRun={workflowMode='vocals_hq', entries={{id='vocals'}, {id='instrumental'}}}}
local plusOk, _, plusMap = M.gateDereverbImport(plusState)
check(plusOk and plusMap.vocals==plusPaths.vocals and plusMap.instrumental==plusPaths.instrumental,
    'plus validated path map returned')
local snapshot = {itemPos=10, itemLen=5, selectedCount=2, title='Vocals HQ', entries={
    {id='vocals', name='Vocals', selected=true, color={255, 100, 100}},
    {id='instrumental', name='Instrumental', selected=true, color={100, 255, 150}},
}}
r,s=mock()
local plusYes,plusWhy,plusCount=M.importPlusStems(r,plusMap,snapshot)
check(plusYes and plusWhy=='ok' and plusCount==2, 'plus import succeeds')
check(#applied==4, 'colors applied to both tracks and both items')
check(applied[1][1]=='track' and applied[1][2]==s.tracks[1] and applied[1][3]==255*65536+100*256+100,
    'vocals track color')
check(applied[2][1]=='item' and applied[2][2]==s.tracks[1].items[1] and applied[2][3]==255*65536+100*256+100,
    'vocals item color')
check(applied[3][1]=='track' and applied[3][2]==s.tracks[2] and applied[3][3]==100*65536+255*256+150,
    'instrumental track color')
check(applied[4][1]=='item' and applied[4][2]==s.tracks[2].items[1] and applied[4][3]==100*65536+255*256+150,
    'instrumental item color')
applied={}
r,s=mock()
check(M.importDereverbStems(r,approved(),10,5)==true and #applied==0,
    'legacy import without entry colors applies nothing')
print(string.format('DEREREVERB CHAIN: %d passed, %d failed',passed,failed))
os.exit(failed==0 and 0 or 1)
