"""Independent real-process checks of the observed Linux ExecProcess stdin state."""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

MODEL = Path(os.environ.get('U1C_MODEL_FILE', Path(__file__).parent / 'support/execprocess_model.py'))
PROBE = '''import errno,json,os,sys
try:
    os.fstat(0)
    state = 'open'
except OSError as exc:
    assert exc.errno == errno.EBADF
    state = 'closed'
record = json.dumps([state, sys.argv[1:]])
os.write(1, (record + '\\n').encode())
os.write(2, b'STDERR_OK\\n')
'''


def quoted(arg):
    quote = "'" if "'" not in arg else '"'
    assert quote not in arg
    return quote + arg + quote


@pytest.mark.parametrize('platform,stdin,state', [
    ('linux', None, 'closed'), ('linux', 'devnull', 'open'),
    ('macos', None, 'open'),
])
@pytest.mark.parametrize('shell', [False, True], ids=['direct', 'shell-exec'])
def test_native_stdin_and_capture(platform, stdin, state, shell, tmp_path):
    probe = tmp_path / 'probe.py'
    probe.write_text(PROBE)
    args = [sys.executable, '-I', '-S', '-B', str(probe), 'a b', 'a"b', "a'b", '', '$HOME;*&\\']
    if shell:
        args = ['/bin/sh', '-c', 'exec "$@"', 'sh', *args]
    before = os.fstat(0)
    env = dict(os.environ, EXECPROC_PLATFORM=platform)
    env.pop('EXECPROC_STDIN', None)
    if stdin:
        env['EXECPROC_STDIN'] = stdin
    proc = subprocess.run([sys.executable, '-I', str(MODEL), '5000', ' '.join(map(quoted, args))],
                          capture_output=True, text=True, env=env, timeout=10)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[0] == '0', proc.stdout
    assert json.loads(lines[1]) == [state, args[-5:]], proc.stdout
    assert lines[2:] == ['STDERR_OK'], proc.stdout
    assert os.fstat(0) == before, 'the runner stdin must remain untouched'


def test_native_exec_failure_still_reports_launch_failure():
    proc = subprocess.run([sys.executable, '-I', str(MODEL), '1000', '/u1c-no-such-executable'],
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0
    assert proc.stdout.startswith('-1\n'), proc.stdout


@pytest.mark.parametrize('timeout', [-1, -2])
def test_nonwaiting_native_stdin(timeout, tmp_path):
    probe = tmp_path / 'background.py'
    evidence = tmp_path / 'state.json'
    probe.write_text(PROBE.replace("os.write(1, (record + '\\n').encode())\nos.write(2, b'STDERR_OK\\n')",
                                   "with open(sys.argv[1] + '.tmp', 'w') as out: out.write(record)\nos.rename(sys.argv[1] + '.tmp', sys.argv[1])"))
    args = [sys.executable, '-I', '-S', '-B', str(probe), str(evidence)]
    proc = subprocess.run([sys.executable, '-I', str(MODEL), str(timeout), ' '.join(map(quoted, args))],
                          capture_output=True, text=True, timeout=10)
    assert proc.stdout == '-1004\n'
    import time
    deadline = time.monotonic() + 3
    while not evidence.exists() and time.monotonic() < deadline:
        time.sleep(.01)
    assert json.loads(evidence.read_text()) == ['closed', [str(evidence)]]


@pytest.mark.parametrize('shell', [False, True])
def test_launcher_error_channel_does_not_leak_into_target(shell, tmp_path):
    probe = tmp_path / 'fds.py'
    probe.write_text('''import json,os
fds=[]
for fd in range(256):
    try:
        os.fstat(fd)
        fds.append(fd)
    except OSError: pass
os.write(1,json.dumps(fds).encode())
''')
    args = [sys.executable, '-I', '-S', '-B', str(probe)]
    if shell:
        args = ['/bin/sh', '-c', 'exec "$@"', 'sh', *args]
    proc = subprocess.run([sys.executable, '-I', str(MODEL), '5000', ' '.join(map(quoted,args))],
                          capture_output=True, text=True, timeout=10)
    assert proc.stdout == '0\n[1, 2]', proc.stdout
