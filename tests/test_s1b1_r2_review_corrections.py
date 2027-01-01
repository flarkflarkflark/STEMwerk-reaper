"""S1b.1 R2: R57-1 (single-item launcher failure visibility) and R57-2 (Windows FFmpeg gate).

Production Lua runs under real interpreters and the real /bin/sh with disposable media only.
The Windows rows use a Windows-tagged Lua harness with a stubbed ``exec_capture``; they establish
source-level parity with the committed baseline expression, not native Windows behaviour.
"""
from pathlib import Path
import hashlib
import json
import os
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import wave

import pytest

ROOT = Path(os.environ.get('S1B1_REPO_ROOT', Path(__file__).resolve().parents[1]))
MAIN = ROOT / 'scripts/reaper/STEMwerk.lua'
WF = ROOT / 'scripts/reaper/_internal/STEMwerk_Workflow.lua'
SYSTEM = ROOT / 'scripts/reaper/_internal/STEMwerk_System.lua'


def _interpreters():
    seen, found = set(), []
    for name in ('lua', 'lua5.4', 'luajit'):
        path = shutil.which(name)
        if path and os.path.realpath(path) not in seen:
            seen.add(os.path.realpath(path))
            found.append(pytest.param(path, id=name))
    return found


LUAS = _interpreters()


def lua_string(text):
    eq = '======'
    while ']' + eq + ']' in str(text):
        eq += '='
    return '[' + eq + '[' + str(text) + ']' + eq + ']'


def section(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_wav(path):
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(2); f.setsampwidth(2); f.setframerate(44100)
        f.writeframes(b'\0' * 44100)


WORKER = '''import json, os, pathlib, shutil, sys
with pathlib.Path(os.environ['R2_RECORD']).open('a') as out:
    out.write(json.dumps(sys.argv[1:]) + '\\n')
print('PROGRESS:37:Recording fixture', flush=True)
shutil.copyfile(sys.argv[1], pathlib.Path(sys.argv[2]) / 'vocals.wav')
'''

# ---------------------------------------------------------------------------------------------
# Single-item / multi-item launcher harness (production Workflow.lua, real /bin/sh)
# ---------------------------------------------------------------------------------------------
LAUNCH_HARNESS = r'''
local P = {
  route = __ROUTE__, system_lua = __SYSTEM__, workflow_lua = __WORKFLOW__,
  py = __PY__, sep = __SEP__, src = __SRC__, execlog = __EXECLOG__,
  runs = __RUNS__, inject = __INJECT__, launcher0 = __LAUNCHER0__,
}
local function hex(s) return (tostring(s):gsub('.', function(c) return string.format('%02x', c:byte()) end)) end
local function say(...) io.stdout:write(table.concat({...}, '\t'), '\n'); io.stdout:flush() end
OS = 'Linux'
PATH_SEP = '/'
function debugLog() end
SW_LOG = {
  getLogPath = function() return P.execlog end,
  logExecResult = function() end,
  writeExitCode = function(path, code)
    local f = io.open(path, 'w'); if f then f:write(tostring(code)); f:close() end
  end,
  readExitCode = function(p) local f = io.open(p or '', 'r'); if not f then return nil end
    local v = f:read('*l') or ''; f:close(); return tonumber(v) end,
  readFileSnippet = function(p, n) local f = io.open(p or '', 'r'); if not f then return nil end
    local v = f:read(n or 1000); f:close(); return v end,
  persistRunDiagnostics = function() end,
  preserveDiagnosticsForRun = function() end,
  writeCurrentProcessingState = function() end,
}
local SYS = dofile(P.system_lua)
SYSTEM = SYS
local quoteArg = SYS.quoteArg
local suppressStderr = function() return ' 2>/dev/null' end
PYTHON_PATH = P.py
SEPARATOR_SCRIPT = P.sep
FFMPEG_PATH = P.py
SETTINGS = { device = 'cpu', model = 'htdemucs' }
STEMS = { { selected = true, file = 'vocals.wav', name = 'Vocals' } }
RUNTIME_DEVICES = {}
function getExtStateValue() return '' end
function checkNumpyCompat() return true end
function canRunFfmpeg() return true end
function normalizeRequestedDeviceForRuntime(v) return v end
function effectiveRunDevice() return SETTINGS.device end
function effectiveRunModel() return SETTINGS.model end
function isDrumKitWorkflowActive() return false end
function appendBenchmarkGpuCapDiagnostics() end
function writeTimingEvent() end
function fileExists(p) local f = io.open(p, 'rb'); if f then f:close(); return true end; return false end
function isAbsolutePath(p) return tostring(p):sub(1, 1) == '/' end
function canRunPython() return true end
function fileSizeBytes(p) local f = io.open(p, 'rb'); if not f then return nil end; local n = f:seek('end'); f:close(); return n end
function resolveGfx1031RocmOverrideEnv() return nil, 'not_linux', '' end
function trSafeValue(_, s) return s end
function T() return nil end
function getTrustedWindowsRuntimeState() return nil end
function applyTrustedWindowsRuntimeState() end
SW_TIMING = { beginJob = function() end, mark = function() end }
local RUNCTX = { run_id = 'r2-run', run_dir_name = 'r2', started_utc = '2026-11-16T00:00:00Z', project = { ref = 'project' } }
multiTrackQueue = { sequentialMode = false, runContext = RUNCTX }
progressState = { runContext = RUNCTX }
DKS_WORKFLOW = { WORKFLOW_DRUMKIT = 'drumkit', SOURCE_DIRECT = 'dks_direct',
  isDrumKitSource = function(v) return v == 'dks_direct' or v == 'dks_extract' end }
PROJECT_CONTEXT = {
  validateOriginProjectContext = function() return true, 'ok' end,
  withProjectInstance = function(_, _, fn) return true, fn() end,
}
function processStemsResult(stems) say('IMPORT', hex(stems.vocals or '')); return true end
_sep = {}
local queue = {}
reaper = { defer = function(f) say('DEFER'); queue[#queue + 1] = f end }
function ensureProcessingWindowOpen() say('WINDOW_OPEN') end
function closeProcessingWindow() end
isProcessingActive = false
function uiNow() return os.time() end
function pacingFrameInterval() return 0.1 end
UI_PACING = { progressPollInterval = 0.1 }
WINDOW_PROCESSING = 'proc'
gfx = { mouse_cap = 0, getchar = function() return 0 end, quit = function() say('GFXQUIT') end }
dofile(P.workflow_lua)
WORKFLOW.configure({
  progressState = progressState, refreshPythonPathFromExtState = function() end, T = function() return nil end,
  isAbsolutePath = isAbsolutePath, canRunPython = canRunPython, quoteArg = SYS.quoteArg,
  shellQuoteSingle = SYS.shellQuoteSingle, suppressStderr = suppressStderr, effectiveRunDevice = effectiveRunDevice,
  loadSettings = function() end, updateTheme = function() end,
  captureWindowGeometry = function() end, GUI = { snapshotMainGeometry = function() end },
  drawProgressWindow = function() return false end, handleArtAdvance = function() end, saveSettings = function() end,
  cleanupTempWorkDir = function() end,
  showMessage = function(title, body) say('SHOWMESSAGE', hex(title), hex(body)) end,
})
-- Observe every dispatch at the shell boundary without changing it.
local realExecute = os.execute
os.execute = function(cmd)
  say('EXEC', hex(cmd))
  return realExecute(cmd)
end
local realOpen = io.open
if true then
  -- Failure injection at the Lua file boundary for the first launcher only.
  local done0 = P.launcher0:gsub("run_bg.sh$", "done.txt")
  if P.inject == 'done-write' or P.inject == 'done-close' then
    local realFailPosixLaunch = WORKFLOW.failPosixLaunch
    WORKFLOW.failPosixLaunch = function(...)
      local ok, published = realFailPosixLaunch(...)
      say('FAILPOSIX', tostring(ok), tostring(published))
      return ok, published
    end
  end
  io.open = function(path, mode)
    local f, e = realOpen(path, mode)
    if f and path == P.launcher0 and mode == 'w' then
      local writes = 0
      return {
        write = function(_, ...)
          writes = writes + 1
          if P.inject == 'write' and writes == 3 then say('WRITEFAIL'); return nil, 'injected write failure' end
          local ok, err = f:write(...)
          if not ok then say('WRITEFAIL') end
          return ok, err
        end,
        close = function()
          local ok, err = f:close()
          if not ok then say('CLOSEFAIL') end
          if P.inject == 'close' or P.inject == 'done-write' or P.inject == 'done-close' then
            say('CLOSEFAIL'); return nil, 'injected close failure'
          end
          return ok, err
        end,
      }
    end
    if f and path == done0 and mode == 'w' and (P.inject == 'done-write' or P.inject == 'done-close') then
      return {
        write = function()
          if P.inject == 'done-write' then return nil, 'injected done write failure' end
          return true
        end,
        close = function()
          local ok, err = f:close()
          if P.inject == 'done-close' then return nil, 'injected done close failure' end
          return ok, err
        end,
      }
    end
    return f, e
  end
end
%(multi_fn)s
local function pump(limit)
  local n = 0
  while #queue > 0 and n < limit do
    n = n + 1
    local f = table.remove(queue, 1)
    f()
    realExecute('sleep 0.02')
  end
  return n
end
local function runOnce(index, outdir)
  say('PHASE', tostring(index))
  isProcessingActive = true
  local first, second
  if P.route == 'multi' then
    first, second = _sep.startSeparationProcessForJob({ inputFile = P.src, trackDir = outdir, index = 1 })
    say('RESULT', tostring(index), tostring(first), tostring(second), 'active=' .. tostring(isProcessingActive), 'pumped=0', 'queue=0')
    return
  end
  if P.route == 'single-start' then
    first = WORKFLOW.startSeparationProcess(P.src, outdir, SETTINGS.model, nil)
    say('RESULT', tostring(index), tostring(first), 'nil', 'active=' .. tostring(isProcessingActive), 'pumped=0', 'queue=' .. #queue)
    return
  end
  first = WORKFLOW.runSeparationWithProgress(P.src, outdir, SETTINGS.model, nil)
  local pumped = pump(400)
  say('RESULT', tostring(index), tostring(first), 'nil', 'active=' .. tostring(isProcessingActive),
      'pumped=' .. pumped, 'queue=' .. #queue)
end
local okRun, errRun = pcall(function()
  for index, outdir in ipairs(P.runs) do runOnce(index, outdir) end
end)
if not okRun then say('LUAERROR', hex(tostring(errRun))) end
'''


def run_launch(tmp_path, lua, route, outdirs, *, inject=None, fsize=None, env_extra=None, timeout=60):
    """Drive the production launcher route once per output directory; return parsed facts."""
    source = tmp_path / 'source.wav'; write_wav(source)
    worker = tmp_path / 'audio_separator_process.py'; worker.write_text(WORKER)
    python = tmp_path / 'python'
    if not python.exists():
        python.symlink_to(sys.executable)
    record = tmp_path / 'worker-record.jsonl'
    precious = tmp_path / 'unrelated.bin'; precious.write_bytes(b'untouched')
    main = MAIN.read_text()
    multi = section(main, '_sep.startSeparationProcessForJob = function(', '-- Normalize worker progress')
    values = {
        '__ROUTE__': lua_string(route), '__SYSTEM__': lua_string(SYSTEM), '__WORKFLOW__': lua_string(WF),
        '__PY__': lua_string(python), '__SEP__': lua_string(worker), '__SRC__': lua_string(source),
        '__EXECLOG__': lua_string(tmp_path / 'exec.log'),
        '__RUNS__': '{' + ','.join(lua_string(o) for o in outdirs) + '}',
        '__INJECT__': lua_string(inject) if inject else 'nil',
        '__LAUNCHER0__': lua_string(Path(outdirs[0]) / 'run_bg.sh'),
    }
    text = LAUNCH_HARNESS
    for key, value in values.items():
        text = text.replace(key, value)
    text = text.replace('%(multi_fn)s', multi)
    script = tmp_path / 'harness.lua'; script.write_text(text)
    env = {k: v for k, v in os.environ.items() if not k.startswith(('HSA_', 'STEMWERK_'))}
    env['R2_RECORD'] = str(record)
    env.update(env_extra or {})

    def limit():
        if fsize:
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))

    before = {'source': sha(source), 'precious': sha(precious)}
    proc = subprocess.run([lua, str(script)], capture_output=True, text=True, cwd=tmp_path, env=env,
                          timeout=timeout, preexec_fn=limit if fsize else None)
    phases, events = {}, []
    phase = None
    for line in proc.stdout.splitlines():
        fields = line.split('\t')
        tag = fields[0]
        if tag == 'PHASE':
            phase = int(fields[1]); phases[phase] = {'events': [], 'messages': [], 'imports': 0, 'execs': [], 'fail_posix': []}
        elif tag == 'RESULT':
            phases[int(fields[1])]['result'] = {'ret': fields[2], 'ret2': fields[3], 'active': fields[4],
                                                 'pumped': int(fields[5].split('=')[1]), 'queue': int(fields[6].split('=')[1])}
        elif tag == 'LUAERROR':
            events.append(('LUAERROR', bytes.fromhex(fields[1]).decode('utf-8', 'replace')))
        elif phase is not None:
            cur = phases[phase]
            cur['events'].append(tag)
            if tag == 'SHOWMESSAGE':
                cur['messages'].append((bytes.fromhex(fields[1]).decode(), bytes.fromhex(fields[2]).decode()))
            elif tag == 'FAILPOSIX':
                cur['fail_posix'].append((fields[1], fields[2]))
            elif tag == 'IMPORT':
                cur['imports'] += 1
            elif tag == 'EXEC':
                cur['execs'].append(bytes.fromhex(fields[1]).decode('utf-8', 'replace'))
    worker_runs = [json.loads(l) for l in record.read_text().splitlines()] if record.exists() else []
    return {
        'proc': proc, 'phases': phases, 'lua_errors': [e for e in events if e[0] == 'LUAERROR'],
        'worker_runs': worker_runs, 'source': source, 'precious': precious,
        'source_intact': sha(source) == before['source'], 'precious_intact': sha(precious) == before['precious'],
    }


def outdir(tmp_path, name):
    path = tmp_path / name; path.mkdir()
    return path


def assert_clean_failure(facts, first_dir):
    """Common R57-1 contract for the single-item UI route: failed, visible, not dispatched."""
    assert not facts['lua_errors'], facts['lua_errors']
    assert facts['proc'].returncode == 0, facts['proc'].stderr
    one = facts['phases'][1]
    assert one['execs'] == [], 'a launcher or fallback command was dispatched: %r' % one['execs']
    assert facts['worker_runs'] == [], 'the worker ran: %r' % facts['worker_runs']
    assert facts['source_intact'] and facts['precious_intact']
    return one


FAILURE_MODES = [
    pytest.param(dict(inject='write'), id='write-failure-injected'),
    pytest.param(dict(inject='close'), id='close-failure-injected'),
    pytest.param(dict(fsize=1536), id='short-write-at-close-rlimit-fsize'),
    pytest.param(dict(fsize=2000, long_names=True), id='short-write-mid-write-rlimit-fsize'),
    pytest.param(dict(devfull=True), id='dev-full'),
]


def prepare_failure(tmp_path, mode):
    if mode.get('long_names'):
        first = tmp_path / ('a' * 200) / ('b' * 200) / 'out'; first.mkdir(parents=True)
    else:
        first = outdir(tmp_path, 'out-failed')
    if mode.get('devfull'):
        (first / 'run_bg.sh').symlink_to('/dev/full')
    return first, {k: v for k, v in mode.items() if k in ('inject', 'fsize')}


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('mode', FAILURE_MODES)
def test_single_item_launcher_failure_is_visible_consumed_and_never_dispatched(tmp_path, lua, mode):
    first, kwargs = prepare_failure(tmp_path, mode)
    facts = run_launch(tmp_path, lua, 'single-ui', [first], **kwargs)
    one = assert_clean_failure(facts, first)
    if mode.get('long_names') and mode.get('fsize'):
        assert 'WRITEFAIL' in one['events'], 'expected a real failing write() before close'
    if mode.get('fsize') == 1536:
        assert 'WRITEFAIL' not in one['events'] and 'CLOSEFAIL' in one['events'], 'expected the short write to surface at close'
    assert not mode.get('fsize') or (first / 'run_bg.sh').stat().st_size <= mode['fsize'], 'launcher must be a real partial file'
    # R57-1: the progress loop must run, consume the terminal status and report it.
    assert 'WINDOW_OPEN' in one['events'] and 'GFXQUIT' in one['events']
    assert one['result']['queue'] == 0 and one['result']['active'] == 'active=false'
    assert [title for title, _ in one['messages']] == ['Separation Failed']
    assert 'Exit code: -1' in one['messages'][0][1]
    assert one['imports'] == 0
    assert (first / 'done.txt').read_text().strip() == 'ERROR'
    assert (first / 'exit_code.txt').read_text().strip() == '-1'
    assert not (first / 'pid.txt').exists() and not (first / 'vocals.wav').exists()


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('mode', FAILURE_MODES)
def test_single_item_start_hands_a_published_failure_to_the_progress_loop(tmp_path, lua, mode):
    """``false`` from startSeparationProcess means "already reported"; a published status must not use it."""
    first, kwargs = prepare_failure(tmp_path, mode)
    facts = run_launch(tmp_path, lua, 'single-start', [first], **kwargs)
    one = assert_clean_failure(facts, first)
    assert one['result']['ret'] == 'nil', 'returned %r although the failure was only written to done.txt' % one['result']['ret']
    assert one['messages'] == [] and (first / 'done.txt').read_text().strip() == 'ERROR'


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('mode', [
    pytest.param(dict(inject='write'), id='write-failure-injected'),
    pytest.param(dict(inject='close'), id='close-failure-injected'),
    pytest.param(dict(devfull=True), id='dev-full'),
])
def test_single_item_can_start_a_valid_operation_after_a_launcher_failure(tmp_path, lua, mode):
    first, kwargs = prepare_failure(tmp_path, mode)
    second = outdir(tmp_path, 'second')
    facts = run_launch(tmp_path, lua, 'single-ui', [first, second], **kwargs)
    assert not facts['lua_errors'], facts['lua_errors']
    one, two = facts['phases'][1], facts['phases'][2]
    assert one['execs'] == [] and [t for t, _ in one['messages']] == ['Separation Failed']
    assert one['result']['active'] == 'active=false'
    # Second operation: exactly one dispatch, exactly one worker run, a genuine import, no stale state.
    assert len(two['execs']) == 1 and two['execs'][0].startswith('/bin/sh ')
    assert len(facts['worker_runs']) == 1 and facts['worker_runs'][0][1] == str(second)
    assert two['messages'] == [] and two['imports'] == 1
    assert (second / 'done.txt').read_text().strip() == 'DONE'
    assert (second / 'vocals.wav').exists() and not (first / 'vocals.wav').exists()
    assert two['result']['active'] == 'active=false' and two['result']['queue'] == 0
    assert facts['source_intact']


@pytest.mark.parametrize('lua', LUAS)
def test_control_valid_single_item_run_dispatches_once_and_imports(tmp_path, lua):
    first = outdir(tmp_path, 'out')
    facts = run_launch(tmp_path, lua, 'single-ui', [first])
    one = facts['phases'][1]
    assert not facts['lua_errors'] and len(one['execs']) == 1 and len(facts['worker_runs']) == 1
    assert one['messages'] == [] and one['imports'] == 1
    assert (first / 'done.txt').read_text().strip() == 'DONE'
    assert (first / 'vocals.wav').exists() and facts['source_intact']


# --- directly related: the failure status cannot be published ---------------------------------
@pytest.mark.skipif(os.geteuid() == 0, reason='permission bits do not bind root')
@pytest.mark.parametrize('lua', LUAS)
def test_unpublishable_status_is_reported_immediately_without_waiting(tmp_path, lua):
    """Read-only output directory + launcher symlink onto /dev/full: close fails, done.txt cannot be created."""
    first = outdir(tmp_path, 'ro')
    (first / 'run_bg.sh').symlink_to('/dev/full')
    second = outdir(tmp_path, 'second')
    first.chmod(0o555)
    try:
        facts = run_launch(tmp_path, lua, 'single-ui', [first, second])
    finally:
        first.chmod(0o755)
    assert not facts['lua_errors'], facts['lua_errors']
    one, two = facts['phases'][1], facts['phases'][2]
    assert one['execs'] == [] and not (first / 'done.txt').exists()
    assert one['events'].count('DEFER') == 0, 'a progress loop that can never see a terminal status must not be scheduled'
    assert 'WINDOW_OPEN' not in one['events']
    assert [t for t, _ in one['messages']] == ['Separation Failed'] and 'Reason:' in one['messages'][0][1]
    assert 'No space left' in one['messages'][0][1]
    assert one['imports'] == 0 and one['result']['active'] == 'active=false'
    # The next valid operation still works and imports only its own output.
    assert len(two['execs']) == 1 and len(facts['worker_runs']) == 1 and two['imports'] == 1
    assert (second / 'done.txt').read_text().strip() == 'DONE' and facts['source_intact']


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('inject', ['done-write', 'done-close'])
def test_empty_done_file_after_open_is_not_published_and_is_reported_immediately(tmp_path, lua, inject):
    first = outdir(tmp_path, 'empty-done')
    facts = run_launch(tmp_path, lua, 'single-ui', [first], inject=inject)
    one = assert_clean_failure(facts, first)
    assert one['fail_posix'] == [('false', 'false')]
    assert (first / 'done.txt').exists() and (first / 'done.txt').read_bytes() == b''
    assert (first / 'exit_code.txt').read_text().strip() == '-1'
    assert one['result']['active'] == 'active=false'
    assert [title for title, _ in one['messages']] == ['Separation Failed']
    assert 'Reason:' in one['messages'][0][1]
    assert one['events'].count('DEFER') == 0 and 'WINDOW_OPEN' not in one['events']
    assert one['imports'] == 0


@pytest.mark.skipif(os.geteuid() == 0, reason='permission bits do not bind root')
@pytest.mark.parametrize('lua', LUAS)
def test_stale_success_marker_is_never_mistaken_for_a_published_failure(tmp_path, lua):
    """A stale read-only done.txt=DONE survives; it must not be consumed as this run's result."""
    first = outdir(tmp_path, 'stale')
    (first / 'done.txt').write_text('DONE\n'); (first / 'done.txt').chmod(0o444)
    (first / 'vocals.wav').write_bytes(b'stale stem from an earlier run')
    facts = run_launch(tmp_path, lua, 'single-ui', [first], fsize=1536)
    one = assert_clean_failure(facts, first)
    assert one['events'].count('DEFER') == 0
    assert [t for t, _ in one['messages']] == ['Separation Failed']
    assert one['imports'] == 0, 'stale output from an earlier run was imported'
    assert (first / 'done.txt').read_text() == 'DONE\n'
    assert one['result']['active'] == 'active=false'


@pytest.mark.skipif(os.geteuid() == 0, reason='permission bits do not bind root')
@pytest.mark.parametrize('lua', LUAS)
def test_start_reports_false_only_when_no_failure_status_could_be_published(tmp_path, lua):
    first = outdir(tmp_path, 'ro')
    (first / 'run_bg.sh').symlink_to('/dev/full')
    first.chmod(0o555)
    try:
        facts = run_launch(tmp_path, lua, 'single-start', [first])
    finally:
        first.chmod(0o755)
    one = assert_clean_failure(facts, first)
    assert one['result']['ret'] == 'false'
    assert [t for t, _ in one['messages']] == ['Separation Failed'] and not (first / 'done.txt').exists()


# --- multi-item route: existing behaviour is preserved ------------------------------------------
@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('mode', [
    pytest.param(dict(inject='write'), id='write-failure-injected'),
    pytest.param(dict(inject='close'), id='close-failure-injected'),
    pytest.param(dict(fsize=1536), id='short-write-rlimit-fsize'),
    pytest.param(dict(devfull=True), id='dev-full'),
])
def test_multi_item_route_still_fails_closed_and_returns_false(tmp_path, lua, mode):
    first, kwargs = prepare_failure(tmp_path, mode)
    facts = run_launch(tmp_path, lua, 'multi', [first], **kwargs)
    one = assert_clean_failure(facts, first)
    assert one['result']['ret'] == 'false'
    assert one['messages'] == [] and one['events'].count('DEFER') == 0
    assert (first / 'done.txt').read_text().strip() == 'ERROR'
    assert (first / 'exit_code.txt').read_text().strip() == '-1'


# ---------------------------------------------------------------------------------------------
# R57-2: runFfmpegExtract success gate
# ---------------------------------------------------------------------------------------------
FFMPEG_HARNESS = r'''
local P = { platform = __PLATFORM__, src = __SRC__, out = __OUT__, ffmpeg = __FFMPEG__,
            win_rc = __WIN_RC__, system_lua = __SYSTEM__, workflow_lua = __WORKFLOW__ }
local function hex(s) return (tostring(s):gsub('.', function(c) return string.format('%02x', c:byte()) end)) end
OS = P.platform
PATH_SEP = '/'
function debugLog() end
SW_LOG = { getLogPath = function() return '/dev/null' end, logExecResult = function() end, writeExitCode = function() end }
local SYS = dofile(P.system_lua)
SYSTEM = SYS
local quoteArg = SYS.quoteArg
FFMPEG_PATH = P.ffmpeg
function fileSizeBytes(p) local f = io.open(p, 'rb'); if not f then return nil end; local n = f:seek('end'); f:close(); return n end
local winCalls, execCalls = 0, 0
local exec_capture = function() winCalls = winCalls + 1; return P.win_rc, 'stub output' end
local realExecute = os.execute
os.execute = function(cmd) execCalls = execCalls + 1; return realExecute(cmd) end
WORKFLOW = {}
dofile(P.workflow_lua)
%(extract_fn)s
local ok, log, rc = runFfmpegExtract(P.src, 0, 0.25, P.out)
io.stdout:write(table.concat({ type(ok), tostring(ok), tostring(rc), type(rc), tostring(log), winCalls, execCalls }, '\t'), '\n')
'''

STUB = '''#!/bin/sh
for last; do :; done
if [ "$R2_STUB_WRITE" -gt 0 ] 2>/dev/null; then head -c "$R2_STUB_WRITE" /dev/zero > "$last"; fi
if [ -n "$R2_STUB_SIGNAL" ]; then kill -"$R2_STUB_SIGNAL" $$; fi
exit "${R2_STUB_EXIT:-0}"
'''


def run_ffmpeg(tmp_path, lua, platform, *, win_rc='nil', stale=None, stub_write=0, stub_exit=0, stub_signal=None):
    source = tmp_path / "it's $100 (1).wav"; write_wav(source)
    out = tmp_path / "out 'x' $(true).wav"
    stub = tmp_path / 'ffmpeg-stub'; stub.write_text(STUB); stub.chmod(0o755)
    if stale is not None:
        out.write_bytes(b'\0' * stale)
    main = MAIN.read_text()
    extract = section(main, 'local function runFfmpegExtract(', '-- Fallback extractor:')
    text = FFMPEG_HARNESS
    for key, value in {'__PLATFORM__': lua_string(platform), '__SRC__': lua_string(source), '__OUT__': lua_string(out),
                       '__FFMPEG__': lua_string(stub), '__WIN_RC__': win_rc, '__SYSTEM__': lua_string(SYSTEM),
                       '__WORKFLOW__': lua_string(WF)}.items():
        text = text.replace(key, value)
    script = tmp_path / 'ffmpeg-harness.lua'; script.write_text(text.replace('%(extract_fn)s', extract))
    env = dict(os.environ, R2_STUB_WRITE=str(stub_write), R2_STUB_EXIT=str(stub_exit))
    if stub_signal:
        env['R2_STUB_SIGNAL'] = str(stub_signal)
    proc = subprocess.run([lua, str(script)], capture_output=True, text=True, cwd=tmp_path, env=env, timeout=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    kind, ok, rc, rctype, log, win_calls, exec_calls = proc.stdout.strip().split('\t')
    return dict(kind=kind, ok=ok, rc=rc, rctype=rctype, win_calls=int(win_calls), exec_calls=int(exec_calls), out=out)


# Windows-tagged, stubbed ``exec_capture``: the committed baseline gate was ``sz and sz > 1024``.
WINDOWS_ROWS = [
    # id, rc literal, existing output size, expected (type, ok text, rc text)
    ('rc0-existing', '0', 4096, ('boolean', 'true', '0')),
    ('rc0-string', '"0"', 4096, ('boolean', 'true', '0')),
    ('rc1-existing', '1', 4096, ('boolean', 'true', '1')),
    ('rc255-existing', '255', 4096, ('boolean', 'true', '255')),
    ('rc-negative-existing', '-1', 4096, ('boolean', 'true', '-1')),
    ('rc-nil-existing', 'nil', 4096, ('boolean', 'true', 'nil')),
    ('rc-unparsable-existing', '"garbage"', 4096, ('boolean', 'true', 'nil')),
    ('rc0-size-1025', '0', 1025, ('boolean', 'true', '0')),
    ('rc1-size-1025', '1', 1025, ('boolean', 'true', '1')),
    ('rc0-size-1024', '0', 1024, ('boolean', 'false', '0')),
    ('rc1-size-1024', '1', 1024, ('boolean', 'false', '1')),
    ('rc0-empty', '0', 0, ('boolean', 'false', '0')),
    ('rc1-empty', '1', 0, ('boolean', 'false', '1')),
    ('rc-nil-empty', 'nil', 0, ('boolean', 'false', 'nil')),
    ('rc0-missing', '0', None, ('nil', 'nil', '0')),
    ('rc1-missing', '1', None, ('nil', 'nil', '1')),
    ('rc-nil-missing', 'nil', None, ('nil', 'nil', 'nil')),
]


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('row', WINDOWS_ROWS, ids=[r[0] for r in WINDOWS_ROWS])
def test_windows_tagged_gate_keeps_the_committed_baseline_success_condition(tmp_path, lua, row):
    _, rc_literal, size, (kind, ok, rc) = row
    got = run_ffmpeg(tmp_path, lua, 'Windows', win_rc=rc_literal, stale=size)
    assert (got['kind'], got['ok'], got['rc']) == (kind, ok, rc)
    assert got['win_calls'] == 1 and got['exec_calls'] == 0, 'the Windows branch must keep using exec_capture only'


POSIX_ROWS = [
    # id, stub exit, bytes the stub writes, stale size before, signal, expected (type, ok, rc)
    ('success', 0, 4096, None, None, ('boolean', 'true', '0')),
    ('success-overwrites-stale', 0, 4096, 2048, None, ('boolean', 'true', '0')),
    ('success-without-output', 0, 0, None, None, ('nil', 'nil', '0')),
    ('success-empty-output', 0, 0, 0, None, ('boolean', 'false', '0')),
    ('success-insufficient-output', 0, 1024, None, None, ('boolean', 'false', '0')),
    ('failure-fresh-partial-output', 1, 4096, None, None, ('boolean', 'false', '1')),
    ('failure-with-stale-output', 1, 0, 4096, None, ('boolean', 'false', '1')),
    ('failure-13-with-stale-output', 13, 0, 4096, None, ('boolean', 'false', '13')),
    ('failure-255-with-stale-output', 255, 0, 4096, None, ('boolean', 'false', '255')),
    ('failure-without-output', 1, 0, None, None, ('boolean', 'false', '1')),
    ('signal-with-stale-output', 0, 0, 4096, 9, ('boolean', 'false', '137')),
]


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['Linux', 'macOS'])
@pytest.mark.parametrize('row', POSIX_ROWS, ids=[r[0] for r in POSIX_ROWS])
def test_posix_success_requires_a_zero_exit_status_and_usable_output(tmp_path, lua, platform, row):
    _, stub_exit, written, stale, sig, (kind, ok, rc) = row
    got = run_ffmpeg(tmp_path, lua, platform, stale=stale, stub_write=written, stub_exit=stub_exit, stub_signal=sig)
    assert (got['kind'], got['ok'], got['rc']) == (kind, ok, rc)
    assert got['exec_calls'] == 1 and got['win_calls'] == 0
