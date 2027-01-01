"""S1b.3 reachable production call paths; all external programs are synthetic."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINES = [p for p in ('/usr/bin/lua5.4', '/usr/bin/lua5.5', '/usr/bin/luajit') if Path(p).exists()]
DRIVER = ROOT / 'tests/support/run_s1b3_optional_security.lua'
HOSTILE = ['with spaces', "it's_dir", 'double"quote', 'both\'"quotes', 'cost$100',
           '$(touch M_S1B3)', '`touch M_S1B3`', ';touch M_S1B3;', 'semi;&|<>*?[]{}!',
           r'back\slash', 'Nederlands-é-音', '-leading', 'tab\tname', 'line\nname', 'trailing\n']


def prepare(tmp_path, name='runtime'):
    install = tmp_path / 'install'
    shutil.copytree(ROOT / 'scripts/reaper', install, ignore=shutil.ignore_patterns('vendor', '__pycache__'))
    if os.environ.get('S1B3_SOURCE'):
        (install / '_internal/STEMwerk_Setup_Internal.lua').write_bytes(Path(os.environ['S1B3_SOURCE']).read_bytes())
    base = tmp_path / name
    for p in (base / 'state', base / 'logs', base / '.venv/bin', tmp_path / 'home',
              tmp_path / 'cache', tmp_path / 'bin', tmp_path / 'resource/Scripts'):
        p.mkdir(parents=True, exist_ok=True)
    record = tmp_path / 'argv.jsonl'
    helper = tmp_path / 'record.py'
    helper.write_text('''import json,os,sys
with open(os.environ['PROBE_RECORD'],'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')
if os.environ.get('PROBE_EMPTY') != '1': print('{"event":"result","status":"ok"}')
sys.exit(int(os.environ.get('PROBE_EXIT','0')))
''')
    wrapper = '#!/bin/sh\nexec ' + str(sys.executable) + ' -I ' + str(helper) + ' "$@"\n'
    for path in (base / '.venv/bin/python', tmp_path / 'bin/open', tmp_path / 'bin/xdg-open'):
        path.write_text(wrapper); path.chmod(0o700)
    bootstrap_body = '''#!/bin/sh
''' + str(sys.executable) + ' -I ' + str(helper) + ''' "$@"
while [ "$#" -gt 0 ]; do
 if [ "$1" = --state-file ]; then shift; state=$1; fi
 shift
done
printf 'STATUS=ok\\nOPTIONAL_MODEL_EXIT=0\\n' > "$state"
'''
    for name in ('STEMwerk_Bootstrap_macOS.sh', 'STEMwerk_Bootstrap_Linux.sh'):
        bootstrap = install / name
        bootstrap.write_text(bootstrap_body); bootstrap.chmod(0o700)
    return install, base, record


def probe(tmp_path, lua, scenario, *, name='runtime', platform='macos', **extra):
    install, base, record = prepare(tmp_path, name)
    if scenario == 'start_linux_setup':
        launcher = install / 'STEMwerk_Bootstrap_Linux_Launcher.sh'
        if extra.get('PROBE_WITH_LAUNCHER') == '1':
            launcher.write_text('#!/bin/sh\nexec ' + str(sys.executable) + ' -I ' + str(tmp_path / 'record.py') + ' "$@"\n')
            launcher.chmod(0o700)
        else:
            launcher.unlink(missing_ok=True)
    env = dict(os.environ, HOME=str(tmp_path / 'home'), XDG_CACHE_HOME=str(tmp_path / 'cache'),
               XDG_DATA_HOME='', PROBE_BASE=str(base), PROBE_RECORD=str(record),
               PROBE_STATE_DIR=str(base / 'state'), PROBE_LOG_DIR=str(base / 'logs'),
               EXECPROC_PLATFORM=platform, PATH=str(tmp_path / 'bin') + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin'))
    for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env[k] = 'http://127.0.0.1:1'
    env.update(NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost')
    env.pop('PYTHONDONTWRITEBYTECODE', None); env.pop('COLUMNS', None)
    env.update({k: str(v) for k, v in extra.items()})
    p = subprocess.run([lua, str(DRIVER), str(install / '_internal/STEMwerk_Setup_Internal.lua'),
                        scenario, platform, str(tmp_path), str(ROOT / 'tests/support/execprocess_model.py'), sys.executable],
                       cwd=tmp_path, env=env, text=True, capture_output=True, timeout=20)
    assert p.returncode == 0, p.stdout + p.stderr
    row = json.loads(next(line[13:] for line in p.stdout.splitlines() if line.startswith('PROBE_RESULT ')))
    # The opening and install programs are intentionally detached by production.
    deadline = time.monotonic() + 0.3
    while not record.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    rows = [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []
    assert not (tmp_path / 'M_S1B3').exists(), 'unintended shell evaluation'
    return row, rows, base, install


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('name', HOSTILE)
def test_readonly_transport_is_exact_and_single(tmp_path, lua, name):
    row, rows, _, install = probe(tmp_path, lua, 'readonly', name=name)
    assert row['accepted'], row
    assert rows == [['-I', '-B', str(install / '_internal/stemwerk_model_provision.py'), 'list']]
    assert row['execs'] == 1


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('reply', ['0\n', '-999', 'malformed', 'throw'])
def test_readonly_dispatch_failure_never_retries(tmp_path, lua, reply):
    row, rows, _, _ = probe(tmp_path, lua, 'readonly', PROBE_REPLY=reply)
    assert not row['accepted'], row
    assert row['execs'] == 1 and not rows, (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
def test_readonly_nonzero_json_is_failure(tmp_path, lua):
    row, rows, _, _ = probe(tmp_path, lua, 'readonly', PROBE_EXIT=4)
    assert not row['accepted'], row
    assert len(rows) == 1


@pytest.mark.parametrize('lua', ENGINES)
def test_readonly_success_without_stdout_does_not_retry(tmp_path, lua):
    row, rows, _, _ = probe(tmp_path, lua, 'readonly', PROBE_EMPTY=1)
    assert not row['accepted'] and len(rows) == 1 and row['execs'] == 1, (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('name', HOSTILE)
def test_install_deferred_transport_and_continuation(tmp_path, lua, name):
    row, rows, base, _ = probe(tmp_path, lua, 'install', name=name)
    assert row['started'] and row['before_execs'] == 0 and row['before_shells'] == 0, row
    assert rows == [['--runtime-base', str(base), '--state-file', str(base / 'state/optional_model_install.env'),
                     '--log-file', str(base / 'logs/optional_models.log'), '--mode', 'install-model',
                     '--model', 'dereverb', '--consent', 'dereverb']], (row, rows)
    assert row['continued'] == 1 and not row['active'], row


@pytest.mark.parametrize('lua', ENGINES)
def test_cancel_never_dispatches_and_continues_once(tmp_path, lua):
    row, rows, _, _ = probe(tmp_path, lua, 'cancel')
    assert not row['started'] and not rows and row['continued'] == 1, row


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
@pytest.mark.parametrize('name', HOSTILE)
def test_open_fallback_path_is_literal(tmp_path, lua, platform, name):
    path = tmp_path / name
    path.write_text('synthetic')
    row, rows, _, _ = probe(tmp_path, lua, 'open', platform=platform, PROBE_PATH=path)
    assert len(rows) == 1 and rows[0][-1] == str(path), (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('sws', ['true', 'false', 'throw'])
def test_native_open_never_falls_back_after_dispatch(tmp_path, lua, sws):
    path = tmp_path / 'path $(touch M_S1B3)'
    path.write_text('synthetic')
    row, rows, _, _ = probe(tmp_path, lua, 'open', PROBE_PATH=path, PROBE_SWS=sws)
    assert row['sws'] == 1 and row['sws_exact'] and not rows and row['execs'] == 0 and row['shells'] == 0, row


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('scenario', ['open', 'capabilities'])
def test_nul_paths_never_dispatch(tmp_path, lua, scenario):
    path = tmp_path / 'existing'
    path.write_text('synthetic')
    row, rows, _, _ = probe(tmp_path, lua, scenario, PROBE_PATH=path, PROBE_NUL=1, PROBE_SWS='true')
    assert row['sws'] == 0 and row['execs'] == 0 and row['shells'] == 0 and not rows, row


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('scenario', ['open', 'capabilities'])
@pytest.mark.parametrize('path_kind', ['missing', 'empty'])
def test_invalid_paths_never_dispatch(tmp_path, lua, scenario, path_kind):
    path = str(tmp_path / 'missing') if path_kind == 'missing' else ''
    row, rows, _, _ = probe(tmp_path, lua, scenario, PROBE_PATH=path, PROBE_SWS='true')
    assert row['sws'] == 0 and row['execs'] == 0 and row['shells'] == 0 and not rows, row


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('name', [' capabilities ', '$(touch M_S1B3)', 'both\'"quotes', 'trailing\n'])
def test_capabilities_reveal_preserves_literal_path(tmp_path, lua, name):
    path = tmp_path / name
    path.write_text('synthetic')
    row, rows, _, _ = probe(tmp_path, lua, 'capabilities', PROBE_PATH=path)
    assert row['returned'] and len(rows) == 1, (row, rows)
    assert rows[0] == ['-R', str(path)], rows


@pytest.mark.parametrize('lua', ENGINES)
def test_supported_url_is_one_literal_argument(tmp_path, lua):
    url = 'https://www.reaper.fm/userguide.php?x=$(touch%20M_S1B3)&lang=nl'
    row, rows, _, _ = probe(tmp_path, lua, 'open', PROBE_PATH=url)
    assert len(rows) == 1 and rows[0][-1] == url, (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
def test_api_absent_readonly_uses_one_safe_dispatch(tmp_path, lua):
    row, rows, _, _ = probe(tmp_path, lua, 'readonly', name='both\'"quotes $(touch M_S1B3)', PROBE_API_ABSENT=1)
    assert row['accepted'] and len(rows) == 1 and row['execs'] == 0, (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('reply', ['0\n', '-999', 'malformed', 'throw'])
def test_install_failed_dispatch_continues_once_without_retry(tmp_path, lua, reply):
    row, rows, _, _ = probe(tmp_path, lua, 'install', PROBE_REPLY=reply)
    assert row['started'] and not row['active'] and row['continued'] == 1, row
    assert row['execs'] == 1 and row['shells'] == 0 and not rows, (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
def test_om_start_nul_fails_closed_and_still_continues(tmp_path, lua):
    row, rows, _, _ = probe(tmp_path, lua, 'om_start_nul', PROBE_NUL_BASE=1)
    assert row['started'] is False and row['active'] is False, row
    assert row['continued'] == 1 and row['boxes'] == 1, row
    assert row['execs'] == 0 and row['shells'] == 0 and not rows, (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
@pytest.mark.parametrize('platform', ['macos', 'linux'])
@pytest.mark.parametrize('with_launcher', [False, True])
def test_start_linux_setup_dispatches_once_and_preserves_runtime_base(tmp_path, lua, platform, with_launcher):
    name = 'runtime ' + ('with launcher ' if with_launcher else '') + platform
    row, rows, base, _ = probe(tmp_path, lua, 'start_linux_setup', name=name, platform=platform,
                              PROBE_WITH_LAUNCHER=int(with_launcher))
    if platform == 'macos':
        assert row['after_start_execs'] == 0 and row['launch_pending_before_tick'] is True, row
        assert row['after_tick1_execs'] > 0 and row['launch_pending_after_tick1'] is False, row
    else:
        assert row['after_start_execs'] == 1 and row['launch_pending_before_tick'] is False, row
        assert row['after_tick1_execs'] == 1, row
    assert row['after_start_shells'] == 0, row
    assert len(rows) == 1 and rows[0][rows[0].index('--runtime-base') + 1] == str(base), (row, rows)


@pytest.mark.parametrize('lua', ENGINES)
def test_start_linux_setup_nul_writes_failed_guard_without_dispatch(tmp_path, lua):
    row, rows, base, _ = probe(tmp_path, lua, 'start_linux_setup', PROBE_NUL_BASE=1)
    guard = (base / 'state/bootstrap.guard').read_text()
    assert row['has_linux_setup'] is False and row['boxes'] == 1, row
    assert row['execs'] == 0 and row['shells'] == 0 and not rows, (row, rows)
    assert 'STATUS=failed' in guard and 'REASON=launch_encoding' in guard, guard
