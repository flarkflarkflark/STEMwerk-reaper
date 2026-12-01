"""F2: real shell/argv boundaries using production Lua and disposable media only."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import wave

import pytest

ROOT = Path(os.environ.get('S1B1_REPO_ROOT', Path(__file__).resolve().parents[1]))
MAIN = ROOT / 'scripts/reaper/STEMwerk.lua'
WF = ROOT / 'scripts/reaper/_internal/STEMwerk_Workflow.lua'
SYSTEM = ROOT / 'scripts/reaper/_internal/STEMwerk_System.lua'
LUAS = [pytest.param(shutil.which(n), id=n) for n in ('lua', 'luajit') if shutil.which(n)]
SHAPES = ['ordinary', 'with spaces', 'β日本語☃', "it's_dir", 'dir_"quoted"',
          '''it's "Mix" $100 `literal` (1) \\ take''', 'cost$100', 'dir\\sub', '-rf',
          'Track $(touch M_F2_SUB)', 'Track `touch M_F2_BT`', 'line\nsecond']
ROUTES = ['ffmpeg', 'single-bg', 'single-fg', 'multi-bg', 'multi-fg', 'legacy']


def lua_string(text):
    eq = '======'
    while ']' + eq + ']' in str(text):
        eq += '='
    return '[' + eq + '[' + str(text) + ']' + eq + ']'


def wav(path):
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(2); f.setsampwidth(2); f.setframerate(44100)
        f.writeframes(b'\0' * 44100)


def section(text, start, end):
    return text[text.index(start):text.index(end, text.index(start))]


WORKER = '''import json,os,pathlib,shutil,sys,time
record = pathlib.Path(os.environ['S1B1_RECORD'])
with record.open('a') as out:
    out.write(json.dumps({'argv':sys.argv[1:],'env':{k:v for k,v in os.environ.items() if k.startswith(('STEMWERK_','HSA_','IMAGEIO_','FFMPEG_','ROCR_','HIP_','CUDA_')) or k == 'AUDIO_SEPARATOR_MODEL_DIR'}})+'\\n')
if os.environ.get('S1B1_MODE') == 'ffmpeg':
    source = sys.argv[sys.argv.index('-i') + 1]
    target = sys.argv[-1]
else:
    source, directory = sys.argv[1:3]
    target = str(pathlib.Path(directory)/'vocals.wav')
print('PROGRESS:37:Recording fixture',flush=True)
while os.environ.get('S1B1_GATE') and pathlib.Path(os.environ['S1B1_GATE']).exists(): time.sleep(.01)
if os.environ.get('S1B1_EXIT'):
    sys.exit(int(os.environ['S1B1_EXIT']))
shutil.copyfile(source,target)
'''


def fixture(tmp_path, shape):
    source = tmp_path / (shape + '.wav'); wav(source)
    output = tmp_path / (shape + '-output'); output.mkdir()
    worker = tmp_path / (shape + '-audio_separator_process.py'); worker.write_text(WORKER)
    python = tmp_path / (shape + '-python'); python.symlink_to(sys.executable)
    ffmpeg = tmp_path / (shape + '-ffmpeg')
    import shlex
    ffmpeg.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' ' + shlex.quote(str(worker)) + ' "$@"\n')
    ffmpeg.chmod(0o755)
    precious = tmp_path / 'unrelated'; precious.write_bytes(b'untouched')
    return source, output, worker, python, ffmpeg, precious


def harness(source, output, worker, python, ffmpeg, route, platform, extra=''):
    main = MAIN.read_text()
    extract = section(main, 'local function runFfmpegExtract(', '-- Fallback extractor:')
    multi = section(main, '_sep.startSeparationProcessForJob = function(', '-- Normalize worker progress')
    values = {k:lua_string(v) for k,v in dict(SOURCE=source,OUTPUT=output,WORKER=worker,PYTHON=python,FFMPEG=ffmpeg,WORKFLOW_PATH=WF,SYSTEM_PATH=SYSTEM).items()}
    text = '''OS=PLATFORM
PATH_SEP='/'
local SYS=dofile(SYSTEM_PATH)
local quoteArg=SYS.quoteArg
local shellQuoteSingle=SYS.shellQuoteSingle
SYSTEM=SYS
PYTHON_PATH=PYTHON
SEPARATOR_SCRIPT=WORKER
FFMPEG_PATH=FFMPEG
SETTINGS={device='cpu',model='htdemucs'}
STEMS={{selected=true,file='vocals.wav',name='vocals'}}
function debugLog(s) print('DEBUG '..tostring(s)) end
function getExtStateValue() return '' end
function checkNumpyCompat() return true end
function canRunFfmpeg() return true end
function normalizeRequestedDeviceForRuntime(v) return v end
function effectiveRunDevice() return SETTINGS.device end
function effectiveRunModel() return SETTINGS.model end
function isDrumKitWorkflowActive() return false end
function appendBenchmarkGpuCapDiagnostics() end
function writeTimingEvent() end
function fileExists(p) return SYS.fileExists(p) end
function isAbsolutePath(p) return SYS.isAbsolutePath(p) end
function canRunPython() return true end
function fileSizeBytes(p) local f=io.open(p,'rb');if not f then return nil end;local n=f:seek('end');f:close();return n end
function suppressStderr() return ' 2>/dev/null' end
function resolveGfx1031RocmOverrideEnv() return nil,'not_linux','' end
function trSafeValue(_,s) return s end
function T() return '' end
SW_TIMING={beginJob=function()end,mark=function()end}
SW_LOG={getLogPath=function()return OUTPUT..'/exec.log'end,
logExecResult=function()end,writeExitCode=function(p,n)local f=assert(io.open(p,'w'));f:write(tostring(n));f:close()end}
multiTrackQueue={sequentialMode=false,runContext={run_id="run 'id' $100",run_dir_name='dir',started_utc='2026-11-16T00:00:00Z'}}
progressState={runContext=multiTrackQueue.runContext}
DKS_WORKFLOW={WORKFLOW_DRUMKIT='drumkit',SOURCE_DIRECT='dks_direct',isDrumKitSource=function(v)return v=='dks_direct'or v=='dks_extract'end}
_sep={}
dofile(WORKFLOW_PATH)
WORKFLOW.configure({progressState=progressState,refreshPythonPathFromExtState=function()end,T=function()return nil end,
 isAbsolutePath=SYS.isAbsolutePath,canRunPython=function()return true end,quoteArg=SYS.quoteArg,shellQuoteSingle=SYS.shellQuoteSingle,
 suppressStderr=suppressStderr,effectiveRunDevice=effectiveRunDevice})
EXTRACT
MULTI
EXTRA
local oldOpen=io.open
if BLOCK then io.open=function(p,m)if p==OUTPUT..'/run_bg.sh' then return nil,'injected launcher-open failure' end;return oldOpen(p,m)end end
if ROUTE=='ffmpeg' then
 local ok,log,rc=runFfmpegExtract(SOURCE,0,0.1,OUTPUT..'/extracted.wav'); print('RESULT '..tostring(ok)..' '..tostring(rc))
elseif ROUTE=='multi-bg' or ROUTE=='multi-fg' then
 _sep.startSeparationProcessForJob({inputFile=SOURCE,trackDir=OUTPUT,index=1})
elseif ROUTE=='legacy' then
 local stems,err=WORKFLOW.runSeparation(SOURCE,OUTPUT,SETTINGS.model);print('RESULT '..tostring(stems~=nil)..' '..tostring(err))
else
 local ok=WORKFLOW.startSeparationProcess(SOURCE,OUTPUT,SETTINGS.model,{workflowMode='stems',workflowSource='normal'})
 print('RESULT '..tostring(ok))
end
'''
    # Long-bracket values are inserted last, so literal filenames cannot become templates.
    import re
    mapping=dict(values,PLATFORM=lua_string(platform),ROUTE=lua_string(route),BLOCK='true' if route.endswith('-fg') else 'false')
    text=re.sub(r'\b('+'|'.join(mapping)+r')\b',lambda m:mapping[m[0]],text)
    return text.replace('EXTRACT',extract).replace('MULTI',multi).replace('EXTRA',extra)


def run(tmp_path, lua, route, platform, shape, *, exit_code=None, extra='', real_ffmpeg=False, stale_output=False, wait_done=True, workflow=None):
    source, output, worker, python, ffmpeg, precious=fixture(tmp_path,shape)
    if stale_output:(output/'extracted.wav').write_bytes(source.read_bytes())
    before={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in (source,precious)}
    record=tmp_path/'argv.jsonl'
    env=dict(os.environ,S1B1_RECORD=str(record),S1B1_MODE='ffmpeg' if route=='ffmpeg' else 'worker')
    if exit_code is not None:env['S1B1_EXIT']=str(exit_code)
    if workflow:
        mode, origin, stage2, model, device = workflow
        extra += '\nSETTINGS.model=' + lua_string(model) + '; SETTINGS.device=' + lua_string(device) + '\n'
        extra += 'local actualStart=WORKFLOW.startSeparationProcess; WORKFLOW.startSeparationProcess=function(i,o,m,opts) return actualStart(i,o,m,{workflowMode='+lua_string(mode)+',workflowSource='+lua_string(origin)+',requestedStage2Model='+lua_string(stage2)+'}) end\n'
        extra += 'local actualMulti=_sep.startSeparationProcessForJob; _sep.startSeparationProcessForJob=function(job,n)job.workflowMode='+lua_string(mode)+';job.workflowSource='+lua_string(origin)+';job.requestedStage2Model='+lua_string(stage2)+';return actualMulti(job,n) end\n'
    script=tmp_path/'harness.lua'
    script.write_text(harness(source,output,worker,python,Path(shutil.which('ffmpeg')) if real_ffmpeg else ffmpeg,route,platform,extra))
    # Observe parent exit independently of a detached shell retaining capture FDs.
    with (tmp_path/'lua.log').open('w') as capture:
        proc=subprocess.run([lua,str(script)],cwd=tmp_path,env=env,stdout=capture,stderr=subprocess.STDOUT,text=True,timeout=20)
    proc.stdout=(tmp_path/'lua.log').read_text();proc.stderr=''
    assert proc.returncode==0,proc.stdout+proc.stderr
    if '-bg' in route and wait_done:
        end=time.monotonic()+5
        while not (output/'done.txt').exists() and time.monotonic()<end:time.sleep(.01)
    assert all(hashlib.sha256(p.read_bytes()).hexdigest()==h for p,h in before.items()),'source/unrelated file modified'
    assert not list(tmp_path.glob('M_F2_*')),'unintended shell execution'
    records=[json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []
    return proc,records,source,output


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('platform',['Linux','macOS'])
@pytest.mark.parametrize('route',ROUTES)
@pytest.mark.parametrize('shape',SHAPES)
def test_literal_paths(tmp_path,lua,platform,route,shape):
    proc,records,source,output=run(tmp_path,lua,route,platform,shape)
    assert len(records)==1,proc.stdout+proc.stderr
    argv=records[0]['argv']
    if route=='ffmpeg':
        assert argv==['-y','-hide_banner','-nostats','-loglevel','error','-i',str(source),'-ss','0.000000','-t','0.100000','-ar','44100','-ac','2',str(output/'extracted.wav')]
        assert 'RESULT true 0' in proc.stdout
        target=output/'extracted.wav'
    else:
        assert argv[:2]==[str(source),str(output)]
        assert argv[2:4]==['--model','htdemucs']
        target=output/'vocals.wav'
        assert records[0]['env'].get('STEMWERK_PROCESSING_MAY_DOWNLOAD')=='no' or route=='legacy'
        if route!='legacy':assert records[0]['env']['STEMWERK_RUN_ID']=="run 'id' $100"
    assert target.read_bytes()==source.read_bytes()
    if route!='ffmpeg' and route!='legacy':
        assert (output/'done.txt').read_text().strip()=='DONE'
        assert (output/'exit_code.txt').read_text().strip()=='0'
        assert 'PROGRESS:37:' in (output/'stdout.txt').read_text()


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('shape',['with spaces', '''it's "Mix" $100 `literal` (1) \\ take''','Track $(touch M_F2_SUB)'])
def test_real_ffmpeg(tmp_path,lua,shape):
    proc,_,source,output=run(tmp_path,lua,'ffmpeg','Linux',shape,real_ffmpeg=True)
    assert 'RESULT true 0' in proc.stdout
    with wave.open(str(output/'extracted.wav')) as audio:
        assert audio.getframerate()==44100 and audio.getnchannels()==2
        assert 0<audio.getnframes()<=4410


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('route',ROUTES)
def test_nonzero_exit_does_not_retry_or_claim_success(tmp_path,lua,route):
    proc,records,source,output=run(tmp_path,lua,route,'Linux','Track $(touch M_F2_SUB)',exit_code=13)
    assert len(records)==1
    assert not (output/'vocals.wav').exists() and not (output/'extracted.wav').exists()
    if route=='ffmpeg':assert 'RESULT false 13' in proc.stdout
    elif route=='legacy':assert 'RESULT false' in proc.stdout
    elif route.endswith('-bg'):
        assert (output/'done.txt').read_text().strip()=='ERROR'
        assert (output/'exit_code.txt').read_text().strip()=='13'
    else:
        assert not (output/'done.txt').exists()
        assert int((output/'exit_code.txt').read_text())>0


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('route',['single-bg','multi-bg'])
def test_ambiguous_launch_does_not_execute_twice(tmp_path,lua,route):
    extra="local realExecute=os.execute; os.execute=function(cmd)realExecute(cmd);return nil,'injected unknown launch' end"
    proc,records,source,output=run(tmp_path,lua,route,'Linux',"it's $100",extra=extra)
    assert len(records)==1
    assert (output/'done.txt').read_text().strip()=='DONE'
    assert (output/'vocals.wav').read_bytes()==source.read_bytes()


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('route',['single-bg','multi-bg'])
@pytest.mark.parametrize('failure',['write','close'])
def test_launcher_construction_failure_never_dispatches(tmp_path,lua,route,failure):
    extra='''local realOpen=io.open
io.open=function(p,m)
 local file,err=realOpen(p,m)
 if file and p:match('/run_bg%.sh$') and m=='w' then
  local count=0
  return {write=function(_,...)count=count+1;if FAILURE=='write' and count==1 then return nil,'injected write failure' end;return file:write(...)end,
   close=function()local ok,err=file:close();if FAILURE=='close' then return nil,'injected close failure'end;return ok,err end}
 end
 return file,err
end
'''.replace('FAILURE',lua_string(failure))
    proc,records,source,output=run(tmp_path,lua,route,'Linux','ordinary',extra=extra)
    assert records==[],proc.stdout
    assert (output/'done.txt').read_text().strip()=='ERROR'
    assert int((output/'exit_code.txt').read_text())!=0
    assert not (output/'vocals.wav').exists()


@pytest.mark.parametrize('lua',LUAS)
def test_nul_is_explicitly_rejected_before_a_shell(tmp_path,lua):
    program='dofile('+lua_string(WF)+''')
local ok,err=pcall(WORKFLOW.quotePosixShellArg,'input'..string.char(0)..'$(touch M_F2_NUL)')
assert(not ok and tostring(err):find('NUL',1,true),tostring(err))
'''
    proc=subprocess.run([lua,'-'],input=program,cwd=tmp_path,capture_output=True,text=True,timeout=5)
    assert proc.returncode==0,proc.stderr
    assert not (tmp_path/'M_F2_NUL').exists()


@pytest.mark.parametrize('lua',LUAS)
def test_stale_extraction_is_not_success_after_failure(tmp_path,lua):
    proc,records,source,output=run(tmp_path,lua,'ffmpeg','Linux','ordinary',exit_code=13,stale_output=True)
    assert len(records)==1
    assert 'RESULT false 13' in proc.stdout
    assert (output/'extracted.wav').read_bytes()==source.read_bytes()


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('route',['single-bg','multi-bg','single-fg','multi-fg'])
@pytest.mark.parametrize('workflow',[
    ('stems','normal','','htdemucs','cuda:0'),
    ('drumkit','dks_direct','drumsep','drumsep','cpu'),
    ('drumkit','dks_extract','drumsep','htdemucs','cuda:0'),
    ('dereverb','normal','','dereverb','mps'),
])
def test_workflow_model_and_device_arguments_are_preserved(tmp_path,lua,route,workflow):
    proc,records,source,output=run(tmp_path,lua,route,'Linux',"it's $100",workflow=workflow)
    assert len(records)==1
    argv=records[0]['argv']
    expected=['--model',workflow[3],'--device',workflow[4], '--workflow-mode',workflow[0],'--workflow-source',workflow[1]]
    if workflow[2]:expected+=['--requested-stage2-model',workflow[2]]
    assert argv==[str(source),str(output),*expected]
    assert (output/'done.txt').read_text().strip()=='DONE'


@pytest.mark.parametrize('lua',LUAS)
def test_progress_and_real_owned_worker_cancellation(tmp_path,lua,monkeypatch):
    gate=tmp_path/'gate';gate.touch()
    monkeypatch.setenv('S1B1_GATE',str(gate))
    source=None
    try:
        proc,records,source,output=run(tmp_path,lua,'single-bg','Linux',"it's $100",wait_done=False)
        deadline=time.monotonic()+3
        while (not (output/'pid.txt').exists() or not (tmp_path/'argv.jsonl').exists()) and time.monotonic()<deadline:time.sleep(.01)
        pid=int((output/'pid.txt').read_text().strip())
        while 'PROGRESS:37:' not in (output/'stdout.txt').read_text() and time.monotonic()<deadline:time.sleep(.01)
        # Use the real progress/cancel loop and the real PID-file termination helper.
        program='''OS='Linux';PATH_SEP='/'
WORKFLOW={}; HELPERS={}
function debugLog(s)print(s)end
function uiNow()return 1 end
function pacingFrameInterval()return .1 end
UI_PACING={progressPollInterval=.1}
gfx={mouse_cap=0,getchar=function()return 27 end,quit=function()end}
SW_LOG={preserveDiagnosticsForRun=function()end,writeCurrentProcessingState=function()end}
dofile(WF)
dofile(HELPER)
local state={outputDir=OUT,stdoutFile=OUT..'/stdout.txt',logFile=OUT..'/separation_log.txt',pidFile=OUT..'/pid.txt',percent=0,running=true,timingDone={}}
WORKFLOW.configure({progressState=state,drawProgressWindow=function()return false end,handleArtAdvance=function()end,
 captureWindowGeometry=function()end,saveSettings=function()end,showMessage=function()end,T=function()return nil end})
WORKFLOW.updateProgressFromFile()
assert(state.percent==37 and state.stage=='Recording fixture')
WORKFLOW.progressLoop()
assert(state.running==false and state.cancelRequested==false)
'''
        replacements={'WF':lua_string(WF),'HELPER':lua_string(ROOT/'scripts/reaper/_internal/STEMwerk_Helpers.lua'),'OUT':lua_string(output)}
        import re
        program=re.sub(r'\b(WF|HELPER|OUT)\b',lambda m:replacements[m[0]],program)
        # pytest exports COLUMNS=80; the unchanged helper's ps command honours it.
        # Model a desktop launch without that terminal-width override (see raw diagnosis).
        cancel_env=dict(os.environ);cancel_env.pop('COLUMNS',None)
        done=subprocess.run([lua,'-'],input=program,capture_output=True,text=True,cwd=tmp_path,env=cancel_env,timeout=10)
        (tmp_path/'cancel.log').write_text(done.stdout+done.stderr)
        assert done.returncode==0,done.stdout+done.stderr
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            statfile=Path('/proc')/str(pid)/'stat'
            if not statfile.exists() or statfile.read_text().split(') ')[1].startswith('Z'):break
            time.sleep(.01)
        else:pytest.fail('owned worker survived actual cancel: '+done.stdout+done.stderr)
        assert not (output/'vocals.wav').exists()
        assert len((tmp_path/'argv.jsonl').read_text().splitlines())==1
        assert not list(tmp_path.glob('M_F2_*'))
    finally:
        gate.unlink(missing_ok=True)


@pytest.mark.parametrize("lua", LUAS)
@pytest.mark.parametrize("exit_code", [0, 7])
def test_plus_queue_posix_launch_keeps_single_progress_state(tmp_path, lua, exit_code):
    extra = r"""
local actual = _sep.startSeparationProcessForJob
_sep.startSeparationProcessForJob = function(job, size)
    job.jobId = 'item_1'
    job.plusRunOptions = {
        workflowMode = 'vocals_hq', workflowSource = 'normal',
        model = 'BS-Roformer-Viperx-1297', device = 'cpu', deviceIdentity = 'cpu'
    }
    progressState.outputDir = 'single sentinel'
    progressState.startTime = 12
    progressState.cancelRequested = true
    actual(job, size)
    assert(progressState.outputDir == 'single sentinel')
    assert(progressState.startTime == 12 and progressState.cancelRequested)
    assert(job.doneFile == job.trackDir .. '/done.txt' and job.runContext == multiTrackQueue.runContext)
end
"""
    _, records, source, output = run(tmp_path, lua, "multi-bg", "Linux", "plus queue",
                                     extra=extra, exit_code=exit_code or None)
    assert len(records) == 1
    assert records[0]["argv"] == [
        str(source), str(output), "--model", "BS-Roformer-Viperx-1297", "--device", "cpu",
        "--workflow-mode", "vocals_hq", "--expected-workflow-adapter", "cpu", "--workflow-source", "normal",
    ]
    env = records[0]["env"]
    assert env["STEMWERK_JOB_ID"] == "item_1" and env["STEMWERK_RUN_ID"] == "run 'id' $100"
    assert env["STEMWERK_PROCESSING_MAY_DOWNLOAD"] == "no"
    assert int((output / "exit_code.txt").read_text()) == exit_code
    assert (output / "done.txt").read_text().strip() == ("DONE" if exit_code == 0 else "ERROR")
    assert (output / "stdout.txt").read_text() == "PROGRESS:37:Recording fixture\n"
