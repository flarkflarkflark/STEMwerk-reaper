"""Real descriptor regressions for the embedded measurement/cleanup worker."""
from itertools import combinations
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

import pytest

from .test_u1c_execprocess_model import MODEL, quoted

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / 'scripts/reaper/_internal/STEMwerk_Setup_Internal.lua'
LAUNCHER = ROOT / 'tests/support/u1c_fd_launcher.py'
MASKS = [mask for n in range(4) for mask in combinations(range(3), n)]


def worker_source():
    source = Path(os.environ.get('U1C_WORKER_FILE', SETUP)).read_text()
    return re.search(r'function O.workerSource\(\)\s+return \[==\[\n(.*?)\]==\]', source, re.S)[1]


def wait_for(predicate, seconds=4):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.01)
    raise AssertionError('worker evidence deadline expired')


def fixture_tree(tmp_path):
    home = tmp_path / 'home'
    p1 = home / 'runtime/state/model-trash'
    p2 = home / '.stemwerk-runtime-trash'
    targets = [p1 / 'models-20261116-072000', p2 / 'runtime-20261116-072001']
    for i, target in enumerate(targets):
        target.mkdir(parents=True)
        (target / 'fixture.bin').write_bytes(b'x' * (4096 * (i+1)))
    return home, p1, p2, targets


def cleanup_command(target, audit, home, code):
    # Evaluate the actual Lua command builder, retaining its shell/ack contract.
    text = SETUP.read_text()
    builder = text[text.index('function setupDeleteExecArg('):text.index('-- Preserve the legacy acknowledgement/rc returns;')]
    lua = builder + '\nprint(assert(setupTrashDeleteCommand(arg[1],arg[2],"models",arg[3],arg[4],arg[5])))\n'
    proc = subprocess.run(['lua', '-', str(target), str(audit), str(home), sys.executable, code],
                          input=lua, capture_output=True, text=True, timeout=5)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.rstrip('\n')


def launch_worker(tmp_path, mode='measure', mask=(0,), shell=False, source=None, model=False):
    home, p1, p2, targets = fixture_tree(tmp_path)
    source = worker_source() if source is None else source
    code = 'exec(bytes.fromhex("' + source.encode().hex() + '")) # STEMWERK_SETUP_WORKER_V2'
    if mode == 'cleanup':
        command = cleanup_command(targets[0], tmp_path / 'audit.log', home, code)
        # Exact production wrapper is used for cleanup, irrespective of shell flag.
        import importlib.util
        spec = importlib.util.spec_from_file_location('fd_exec_model', MODEL)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        argv = module.tokenize(command)
    else:
        argv = [sys.executable, '-I', '-S', '-B', '-c', code, str(home), mode, str(p1), str(p2), *map(str, targets)]
        if shell:
            argv = ['/bin/sh', '-c', 'exec "$@"', 'sh', *argv]
    if model:
        assert mask in [(), (0,)]
        env = dict(os.environ, EXECPROC_PLATFORM='linux')
        env.pop('EXECPROC_STDIN', None)
        if not mask:
            env['EXECPROC_STDIN'] = 'devnull'
        command = ' '.join(map(quoted, argv)) if mode == 'measure' else command
        proc = subprocess.run([sys.executable, '-I', str(MODEL), '1000' if mode == 'measure' else '10000', command],
                              capture_output=True, text=True, env=env, timeout=15)
        assert proc.returncode == 0, proc.stderr
        rc, _, out = proc.stdout.partition('\n')
        result = int(rc), out
    else:
        proc = subprocess.run([sys.executable, '-I', '-S', '-B', str(LAUNCHER), ','.join(map(str, mask)), *argv],
                              capture_output=True, text=True, timeout=15)
        result = proc.returncode, proc.stdout
    return result, home, targets


@pytest.mark.parametrize('shell', [False, True], ids=['direct', 'shell-exec'])
@pytest.mark.parametrize('mask', [(), (0,)], ids=['open', 'closed-stdin'])
def test_measure_native_model(tmp_path, mask, shell):
    (rc, out), home, targets = launch_worker(tmp_path, mask=mask, shell=shell, model=True)
    assert rc == 0, (rc, out)
    directory = Path(out.strip())
    assert directory.parent == home and directory.name.startswith('.stemwerk-setup-measure.')
    result = wait_for(lambda: (directory / 'result').read_text() if (directory / 'result').exists() else None)
    expected = subprocess.check_output(['du', '-sk', '--', *map(str, targets)], text=True)
    assert 'SIZE\n0\n' + expected + 'END\n' in result
    assert result.startswith('U1B-MEASURE\n' + str(directory) + '\n')
    assert all(t.exists() for t in targets), 'measurement must not authorize deletion'


@pytest.mark.parametrize('mask', [(), (0,)], ids=['open', 'closed-stdin'])
def test_cleanup_native_model(tmp_path, mask):
    (rc, out), home, targets = launch_worker(tmp_path, mode='cleanup', mask=mask, model=True)
    assert rc == 0, (rc, out)
    lines = out.splitlines()
    assert lines[0] == 'U1B-JOB' and len(lines) == 2, out
    directory = Path(lines[1])
    assert directory.parent == home
    result = wait_for(lambda: (directory / 'result').read_text() if (directory / 'result').exists() else None)
    assert result.splitlines()[:4] == ['U1B-CLEANUP', str(directory), 'models', str(targets[0])]
    assert result.splitlines()[5:] == ['0', '1']
    assert not targets[0].exists() and targets[1].exists()


def observed_source(source, trace):
    # Observe actual descriptors without reserving fd 0 before worker initialization.
    preface = '''import json,os,stat
_u1c_trace = TRACE

def _u1c_record(phase):
    record = {'phase':phase, 'pid':os.getpid(), 'fds':{}}
    for name in ('homefd','readpipe','writepipe','dfd','lockfd'):
        fd = globals().get(name)
        if fd is not None:
            try:
                s = os.fstat(fd)
                record['fds'][name] = [fd,s.st_mode,s.st_dev,s.st_ino]
            except OSError as exc:
                record['fds'][name] = [fd,exc.errno]
    record['stdio'] = []
    for fd in (0,1,2):
        try:
            s = os.fstat(fd)
            record['stdio'].append([s.st_dev,s.st_ino])
        except OSError as exc: record['stdio'].append(exc.errno)
    with open(_u1c_trace, 'a') as out:
        out.write(json.dumps(record)+'\\n')
'''.replace('TRACE', repr(str(trace)))
    for anchor, phase in [
        ('homefd = os.open(home, os.O_RDONLY | DIRECTORY | NOFOLLOW)', 'home'),
        ('readpipe, writepipe = os.pipe()', 'pipe'),
        ('os.close(null)\nstarted = time.monotonic()', 'redirect'),
        ('    fcntl.flock(lockfd, fcntl.LOCK_EX)', 'lock'),
    ]:
        assert source.count(anchor) == 1
        indent = '    ' if phase == 'lock' else ''
        source = source.replace(anchor, anchor + '\n' + indent + '_u1c_record(' + repr(phase) + ')')
    return preface + source


@pytest.mark.parametrize('mode', ['measure', 'cleanup'])
@pytest.mark.parametrize('mask', MASKS, ids=lambda m: 'closed-' + ''.join(map(str, m)) if m else 'all-open')
def test_descriptor_matrix(tmp_path, mask, mode):
    trace = tmp_path / 'identity.jsonl'
    (rc, out), home, targets = launch_worker(tmp_path, mode=mode, mask=mask,
                                            source=observed_source(worker_source(), trace))
    # Missing stdout at Python startup also makes sys.stdout unavailable. The
    # operation can complete, but its acknowledgement cannot be observed there.
    if 1 not in mask:
        assert rc == 0, (rc, out)
        assert out.startswith('U1B-JOB\n' if mode == 'cleanup' else str(home) + '/')
    else:
        assert out == ''
    directory = wait_for(lambda: next(home.glob('.stemwerk-setup-' + mode + '.*'), None))
    result = wait_for(lambda: (directory / 'result').read_text() if (directory / 'result').exists() else None)
    rows = [json.loads(line) for line in trace.read_text().splitlines()]
    assert [r['phase'] for r in rows] == ['home', 'pipe', 'redirect', 'lock']
    home_ident = rows[0]['fds']['homefd']
    assert home_ident[0] > 2 and stat.S_ISDIR(home_ident[1])
    for row in rows:
        assert row['fds']['homefd'] == home_ident, row
        assert all(isinstance(s, list) for s in row['stdio']), row
        assert all(d[0] > 2 for d in row['fds'].values()), row
    # The existing valid stdout/stderr pipes survive until intentional redirection.
    for fd in set(range(3)) - set(mask):
        assert rows[0]['stdio'][fd] == rows[1]['stdio'][fd]
    for name in ['readpipe', 'writepipe']:
        assert stat.S_ISFIFO(rows[1]['fds'][name][1])
    assert rows[1]['fds']['writepipe'] == rows[2]['fds']['writepipe'] == rows[3]['fds']['writepipe']
    assert stat.S_ISDIR(rows[3]['fds']['dfd'][1])
    lock = rows[3]['fds']['lockfd']
    assert stat.S_ISREG(lock[1])
    s = (directory / 'lock').stat()
    assert lock[2:] == [s.st_dev, s.st_ino]
    if mode == 'measure':
        expected = subprocess.check_output(['du', '-sk', '--', *map(str, targets)], text=True)
        assert 'SIZE\n0\n' + expected + 'END\n' in result
        assert all(t.exists() for t in targets)
    else:
        assert result.splitlines()[5:] == ['0', '1']
        assert not targets[0].exists() and targets[1].exists()


FAILURES = ('fstat-permission', 'stdio-open', 'stdio-open-partial', 'stdio-inherit',
            'init-dup2', 'directory-open', 'pipe', 'fork', 'daemon-open', 'daemon-dup2')


def failing_source(source, failure, marker):
    # Fail actual stdlib calls at the worker boundary; no production test seam.
    prefix = '''import errno,fcntl,json,os,sys
_case = CASE
_marker = MARKER
_open, _fstat, _dup2, _inherit, _pipe, _fork = os.open, os.fstat, os.dup2, os.set_inheritable, os.pipe, os.fork
_devnull_opens = 0

def _fail():
    with open(_marker, 'w') as out: out.write(_case)
    raise OSError(errno.EACCES, 'injected descriptor failure')

def _test_open(path, flags, *args, **kwargs):
    global _devnull_opens
    if _case == 'directory-open' and path == sys.argv[1]: _fail()
    if path == os.devnull:
        _devnull_opens += 1
        if _case == 'stdio-open' and _devnull_opens == 1: _fail()
        if _case in ('stdio-open-partial', 'daemon-open') and _devnull_opens == 2: _fail()
        fd = _open(path, flags, *args, **kwargs)
        if _case == 'init-dup2' and _devnull_opens == 1:
            other = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10)
            os.close(fd)
            return other
        return fd
    return _open(path, flags, *args, **kwargs)

def _test_fstat(fd):
    if _case == 'fstat-permission' and fd == 0: _fail()
    return _fstat(fd)

def _test_dup2(src, dst, *args, **kwargs):
    if _case in ('init-dup2', 'daemon-dup2'): _fail()
    return _dup2(src, dst, *args, **kwargs)

def _test_inherit(fd, inheritable):
    if _case == 'stdio-inherit' and fd == 0: _fail()
    return _inherit(fd, inheritable)

def _test_pipe():
    if _case == 'pipe': _fail()
    return _pipe()

def _test_fork():
    if _case == 'fork': _fail()
    return _fork()

os.open, os.fstat, os.dup2 = _test_open, _test_fstat, _test_dup2
os.set_inheritable, os.pipe, os.fork = _test_inherit, _test_pipe, _test_fork
'''.replace('CASE', repr(failure)).replace('MARKER', repr(str(marker)))
    return prefix + source


@pytest.mark.parametrize('mode', ['measure', 'cleanup'])
@pytest.mark.parametrize('failure', FAILURES)
def test_initialization_failure_is_closed(tmp_path, mode, failure):
    marker = tmp_path / 'failure'
    mask = (0, 1) if failure == 'stdio-open-partial' else (0,)
    (rc, out), home, targets = launch_worker(
        tmp_path, mode=mode, mask=mask, source=failing_source(worker_source(), failure, marker))
    assert marker.read_text() == failure, 'failure injection must reach its intended call'
    assert rc != 0 and 'U1B-JOB' not in out, (rc, out)
    assert all(p.exists() and (p / 'fixture.bin').exists() for p in targets)
    assert not list(home.glob('.stemwerk-setup-*')), 'initialization must fail before allocating jobs'
    assert not (tmp_path / 'audit.log').exists(), 'no cleanup dispatch on initialization failure'


@pytest.mark.parametrize('mode', ['measure', 'cleanup'])
@pytest.mark.parametrize('mask', [(0,), (0, 1, 2)], ids=['stdin', 'all-stdio'])
def test_lock_inheritance_and_no_internal_exec_leaks(tmp_path, mode, mask, monkeypatch):
    import fcntl
    gate = tmp_path / 'gate'
    gate.touch()
    record = tmp_path / 'exec-fds.json'
    shim = tmp_path / 'shim'
    shim.mkdir()
    probe = tmp_path / 'probe.py'
    probe.write_text('''import json,os,sys,time
fd = int(os.environ['U1C_LOCK_FD'])
opened = {}
for candidate in range(256):
    try:
        s = os.fstat(candidate)
        opened[candidate] = [s.st_dev,s.st_ino]
    except OSError: pass
with open(os.environ['U1C_EXEC_RECORD']+'.tmp','w') as out:
    json.dump({'lock':fd,'opened':opened},out)
os.rename(os.environ['U1C_EXEC_RECORD']+'.tmp', os.environ['U1C_EXEC_RECORD'])
while os.path.exists(os.environ['U1C_EXEC_GATE']): time.sleep(.01)
os.execv(REAL_PROGRAM,[REAL_PROGRAM,*sys.argv[1:]])
'''.replace('REAL_PROGRAM', repr('/usr/bin/du' if mode == 'measure' else '/bin/rm')))
    script = shim / ('du' if mode == 'measure' else 'rm')
    script.write_text('#!/bin/sh\nexec ' + __import__('shlex').quote(sys.executable) + ' -I -S -B '
                      + __import__('shlex').quote(str(probe)) + ' "$@"\n')
    script.chmod(0o755)
    monkeypatch.setenv('PATH', str(shim) + ':' + os.environ['PATH'])
    monkeypatch.setenv('U1C_EXEC_RECORD', str(record))
    monkeypatch.setenv('U1C_EXEC_GATE', str(gate))
    source = worker_source().replace('    fcntl.flock(lockfd, fcntl.LOCK_EX)',
                                   '    fcntl.flock(lockfd, fcntl.LOCK_EX)\n    os.environ["U1C_LOCK_FD"] = str(lockfd)')
    try:
        (rc, out), home, targets = launch_worker(tmp_path, mode=mode, mask=mask, source=source)
        data = json.loads(wait_for(lambda: record.read_text() if record.exists() else None))
        assert set(map(int, data['opened'])) == {0, 1, 2, data['lock']}, data
        directory = next(home.glob('.stemwerk-setup-' + mode + '.*'))
        s = (directory / 'lock').stat()
        assert data['opened'][str(data['lock'])] == [s.st_dev, s.st_ino]
        with (directory / 'lock').open('rb') as lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert all(t.exists() for t in targets), 'gate must hold the actual operation'
    finally:
        gate.unlink(missing_ok=True)
    wait_for(lambda: (directory / 'result').exists())
    wait_for(lambda: not targets[0].exists() if mode == 'cleanup' else True)
    def unlocked():
        with (directory / 'lock').open('rb') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False
    wait_for(unlocked)
    assert targets[1].exists()


def test_initialization_dup2_path_uses_real_relocated_descriptor(tmp_path):
    source = failing_source(worker_source(), 'init-dup2-success', tmp_path / 'unused')
    source = source.replace("if _case == 'init-dup2' and _devnull_opens == 1:",
                            "if _case == 'init-dup2-success' and _devnull_opens == 1:")
    (rc, out), home, targets = launch_worker(tmp_path, source=source, mask=(0,))
    assert rc == 0, (rc, out)
    directory = Path(out.strip())
    assert directory.parent == home
    wait_for(lambda: (directory / 'result').exists())
    assert all(p.exists() for p in targets)


@pytest.mark.parametrize('mode', ['measure', 'cleanup'])
def test_real_descriptor_exhaustion_cannot_dispatch(tmp_path, mode):
    # Imports must complete before the process-local limit is lowered, so the
    # observed resource error belongs to stdio initialization rather than import.
    source = worker_source().replace('home, mode = sys.argv[1:3]',
        'import resource\n_soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)\n'
        'resource.setrlimit(resource.RLIMIT_NOFILE, (0, _hard))\nhome, mode = sys.argv[1:3]')
    (rc, out), home, targets = launch_worker(tmp_path, mode=mode, mask=(0,), source=source)
    assert rc != 0 and 'U1B-JOB' not in out
    assert all(p.exists() for p in targets)
    assert not list(home.glob('.stemwerk-setup-*'))
    assert not (tmp_path / 'audit.log').exists()
