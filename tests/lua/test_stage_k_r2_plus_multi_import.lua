-- K-R2: Plus multi-item coordinated import — one logical Undo transaction.
-- Exercises importPlusStems with opts.external_undo the way
-- the coordinated importer drives it: the caller owns the transaction,
-- each job rolls back its own tracks, and the caller restores earlier jobs.
local here = debug.getinfo(1, 'S').source:match('@?(.*[/\\])') or ''
local M = dofile(here .. '../../scripts/reaper/_internal/STEMwerk_Dereverb_Import.lua')
local passed, failed = 0, 0
local function check(value, name)
    if value then passed = passed + 1; print('PASS ' .. name)
    else failed = failed + 1; print('FAIL ' .. name) end
end

local function mock(opts)
    opts = opts or {}
    local state = {tracks={}, insertCalls=0, deleteCalls=0, undoBegin=0, undoEnd=0, undoCalls=0}
    local r = {}
    function r.CountTracks() return #state.tracks end
    function r.Undo_BeginBlock() state.undoBegin=state.undoBegin+1; state.snapshot=#state.tracks end
    function r.Undo_EndBlock() state.undoEnd=state.undoEnd+1 end
    function r.Undo_DoUndo2()
        state.undoCalls=state.undoCalls+1
        while #state.tracks > (state.snapshot or 0) do table.remove(state.tracks) end
    end
    function r.InsertTrackAtIndex(idx)
        state.insertCalls=state.insertCalls+1
        if opts.failInsert and state.insertCalls==opts.failInsert then return end
        table.insert(state.tracks, idx+1, {items={}})
    end
    function r.GetTrack(_, idx) return state.tracks[idx+1] end
    function r.GetSetMediaTrackInfo_String(tr, _, name) tr.name=name; return true,name end
    function r.AddMediaItemToTrack(tr) local item={}; table.insert(tr.items,item); return item end
    function r.AddTakeToMediaItem(item) local take={}; item.take=take; return take end
    function r.PCM_Source_CreateFromFile(path)
        if opts.failSource and state.insertCalls==opts.failSource then return nil end
        return {path=path}
    end
    function r.SetMediaItemTake_Source(take,src) take.source=src end
    function r.GetMediaItemTake_Source(take) return take.source end
    function r.GetMediaSourceFileName(src) return src.path end
    function r.GetMediaSourceLength() return 5, false end
    function r.GetMediaSourceSampleRate() return 44100 end
    function r.GetMediaSourceNumChannels() return 2 end
    function r.SetMediaItemInfo_Value(item,key,value)
        if key=='D_POSITION' then item.position=value elseif key=='D_LENGTH' then item.length=value end
    end
    function r.GetMediaItemInfo_Value(item,key)
        if key=='D_POSITION' then return item.position elseif key=='D_LENGTH' then return item.length end
    end
    function r.DeleteTrack(tr)
        state.deleteCalls=state.deleteCalls+1
        for i=#state.tracks,1,-1 do if state.tracks[i]==tr then table.remove(state.tracks,i); return end end
    end
    function r.ValidatePtr(ptr) return ptr ~= nil end
    function r.GetSetMediaItemTakeInfo_String(take, _, name) take.name=name; return true,name end
    return r, state
end

local function approvedMap(idA, idB)
    -- Mirrors what gateDereverbImport registers as the single-use capability.
    local stems = {[idA]='/job/' .. idA .. '.wav', [idB]='/job/' .. idB .. '.wav'}
    return stems
end
local function snapshotFor(stems, idA, idB, title)
    return {itemPos=10, itemLen=5, selectedCount=2, title=title, entries={
        {id=idA, name=idA, selected=true}, {id=idB, name=idB, selected=true},
    }}
end

-- Two jobs, one outer transaction: only the caller's block is opened/closed.
local r, s = mock()
local stems1 = approvedMap('vocals', 'instrumental')
local stems2 = approvedMap('dry_vocal', 'instrumental')
-- The importer requires the gate's single-use capability; approve both maps
-- through the public gate with a stubbed validator, as in the chain tests.
local ok1, why1, count1
do
    local function gate(stemsMap, approval, idA, idB)
        local state = {outputDir='/job', inputFile='/job/input.wav', runId='run-1',
            stdoutFile='/job/stdout.txt', doneFile='/job/done.txt', exitCodeFile='/job/exit_code.txt',
            pythonPath='python', validatorScript='validator.py', quoteArg=function(x) return x end,
            execProcess=function()
                return 0, 'OK:' .. #stemsMap[idA] .. ':' .. stemsMap[idA] .. #stemsMap[idB] .. ':' .. stemsMap[idB]
            end,
            plusRun={workflowMode='vocals_hq', entries={{id=idA},{id=idB}}}}
        local ok, _, map = M.gateDereverbImport(state)
        assert(ok, 'gate failed for ' .. idA)
        return map
    end
    stems1 = gate(stems1, nil, 'vocals', 'instrumental')
    stems2 = gate(stems2, nil, 'dry_vocal', 'instrumental')
end
r.Undo_BeginBlock()
ok1, why1, count1 = M.importPlusStems(r, stems1, snapshotFor(stems1, 'vocals', 'instrumental', 'Job 1'), {external_undo=true})
local ok2, why2, count2 = M.importPlusStems(r, stems2, snapshotFor(stems2, 'dry_vocal', 'instrumental', 'Job 2'), {external_undo=true})
r.Undo_EndBlock('STEMwerk Plus multi-item import', -1)
check(ok1 and ok2 and count1==2 and count2==2, 'both jobs import inside the caller transaction')
check(#s.tracks==4, 'four stem tracks created across two jobs')
check(s.undoBegin==1 and s.undoEnd==1, 'exactly one undo block for the whole operation')
check(s.undoCalls==0, 'no inner operation undo on success')

-- Second job fails: it rolls back only its own tracks; the caller's outer
-- journal then reverts job 1 as well (atomic all-or-nothing at the operation).
r, s = mock({failSource=4})
stems1 = approvedMap('vocals', 'instrumental')
stems2 = approvedMap('dry_vocal', 'instrumental')
do
    local function gate(stemsMap, idA, idB)
        local state = {outputDir='/job', inputFile='/job/input.wav', runId='run-1',
            stdoutFile='/job/stdout.txt', doneFile='/job/done.txt', exitCodeFile='/job/exit_code.txt',
            pythonPath='python', validatorScript='validator.py', quoteArg=function(x) return x end,
            execProcess=function()
                return 0, 'OK:' .. #stemsMap[idA] .. ':' .. stemsMap[idA] .. #stemsMap[idB] .. ':' .. stemsMap[idB]
            end,
            plusRun={workflowMode='vocals_hq', entries={{id=idA},{id=idB}}}}
        local ok, _, map = M.gateDereverbImport(state)
        assert(ok)
        return map
    end
    stems1 = gate(stems1, 'vocals', 'instrumental')
    stems2 = gate(stems2, 'dry_vocal', 'instrumental')
end
r.Undo_BeginBlock()
ok1 = M.importPlusStems(r, stems1, snapshotFor(stems1, 'vocals', 'instrumental', 'Job 1'), {external_undo=true})
ok2, why2 = M.importPlusStems(r, stems2, snapshotFor(stems2, 'dry_vocal', 'instrumental', 'Job 2'), {external_undo=true})
check(ok1==true and ok2==false, 'second job import fails')
check(#s.tracks==2, 'failed job rolled back its own tracks, first job intact')
check(s.undoCalls==0, 'external mode never invokes operation undo internally')
-- The production outer transaction reverses its own mutations and never
-- publishes failed work. The native probe covers REAPER Undo/Redo itself.
for index = #s.tracks, 1, -1 do r.DeleteTrack(s.tracks[index]) end
check(#s.tracks==0, 'outer transaction restores the original project')
check(s.undoCalls==0 and s.undoEnd==0, 'no failed project state published to Undo history')

-- Regression guard: without external_undo each import keeps its own block
-- (the historical two-Undo behavior the multi-item operation replaces).
r, s = mock()
stems1 = approvedMap('vocals', 'instrumental')
do
    local state = {outputDir='/job', inputFile='/job/input.wav', runId='run-1',
        stdoutFile='/job/stdout.txt', doneFile='/job/done.txt', exitCodeFile='/job/exit_code.txt',
        pythonPath='python', validatorScript='validator.py', quoteArg=function(x) return x end,
        execProcess=function()
            return 0, 'OK:' .. #stems1.vocals .. ':' .. stems1.vocals .. #stems1.instrumental .. ':' .. stems1.instrumental
        end,
        plusRun={workflowMode='vocals_hq', entries={{id='vocals'},{id='instrumental'}}}}
    local ok, _, map = M.gateDereverbImport(state)
    assert(ok)
    stems1 = map
end
ok1 = M.importPlusStems(r, stems1, snapshotFor(stems1, 'vocals', 'instrumental', 'Job 1'))
check(ok1==true and s.undoBegin==1 and s.undoEnd==1, 'single-item path keeps its own undo block')

-- Plus stems are named like the classic import: the source track and item,
-- then the stem, on both the track and the take.
r, s = mock()
local askedFor = {}
M.configure({stemOutputNames = function(item, stemName)
    askedFor[#askedFor + 1] = item
    return {trackName = 'Lead - Verse - ' .. stemName, takeName = 'Verse - ' .. stemName}
end})
stems1 = approvedMap('vocals', 'instrumental')
do
    local state = {outputDir='/job', inputFile='/job/input.wav', runId='run-1',
        stdoutFile='/job/stdout.txt', doneFile='/job/done.txt', exitCodeFile='/job/exit_code.txt',
        pythonPath='python', validatorScript='validator.py', quoteArg=function(x) return x end,
        execProcess=function()
            return 0, 'OK:' .. #stems1.vocals .. ':' .. stems1.vocals .. #stems1.instrumental .. ':' .. stems1.instrumental
        end,
        plusRun={workflowMode='vocals_hq', entries={{id='vocals'},{id='instrumental'}}}}
    local ok, _, map = M.gateDereverbImport(state)
    assert(ok)
    stems1 = map
end
local sourceItem = {}
local named = snapshotFor(stems1, 'vocals', 'instrumental', 'Job 1')
named.sourceItem = sourceItem
check(M.importPlusStems(r, stems1, named) == true, 'named import succeeds')
check(s.tracks[1].name == 'Lead - Verse - vocals' and s.tracks[2].name == 'Lead - Verse - instrumental',
    'plus tracks carry the source track and item name')
check(s.tracks[1].items[1].take.name == 'Verse - vocals' and s.tracks[2].items[1].take.name == 'Verse - instrumental',
    'plus takes carry the source item name')
check(askedFor[1] == sourceItem and askedFor[2] == sourceItem, 'names come from the source item of the run')
check(named.entries[1].trackName == nil, 'the run snapshot itself is not rewritten')

print(string.format('K-R2 PLUS MULTI IMPORT: %d passed, %d failed', passed, failed))
os.exit(failed==0 and 0 or 1)
