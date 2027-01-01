"""S1e pre-release N1/N2 canonicalization and protected-delete regressions."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

import pytest

from .test_s1b2_setup_shell_security import LUAS, lua_string, run as run_helpers

ROOT = Path(__file__).resolve().parents[1]
REL = 'scripts/reaper/_internal/STEMwerk_Setup_Internal.lua'
DRIVER = ROOT / 'tests/support/run_s1b2_r2_review.lua'
CRASH_WORDS = [
    pytest.param('error', 'ErRoR', id='error-mixed-case'),
    pytest.param('traceback', 'TrAcEbAcK', id='traceback-mixed-case'),
    pytest.param('terminate called', 'TeRmInAtE CaLlEd', id='terminate-called-mixed-case'),
]


@pytest.fixture(scope='session')
def install(tmp_path_factory):
    dest = tmp_path_factory.mktemp('s1e-install')
    shutil.copytree(ROOT / 'scripts/reaper', dest / 'reaper', ignore=shutil.ignore_patterns('vendor', '__pycache__'))
    return dest / 'reaper/_internal/STEMwerk_Setup_Internal.lua'


def probe(tmp_path, install, lua, platform, scenario, *, layout='default', **extra):
    source = Path(os.environ.get('S1B2_R2_SOURCE', ROOT / REL))
    install.write_bytes(source.read_bytes())
    for name in ('home', 'cache', 'tmp'):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    resource = Path(extra.get('PROBE_RESOURCE', tmp_path / 'resource'))
    if layout == 'default':
        (resource / 'Scripts').mkdir(parents=True, exist_ok=True)
    elif layout == 'absent-scripts':
        resource.mkdir(parents=True, exist_ok=True)
    elif layout == 'broken-scripts':
        resource.mkdir(parents=True, exist_ok=True)
        (resource / 'Scripts').symlink_to(tmp_path / 'missing-scripts-target', target_is_directory=True)
    elif layout != 'missing-resource':
        raise ValueError(layout)
    env = dict(os.environ, HOME=str(tmp_path / 'home'), XDG_CACHE_HOME=str(tmp_path / 'cache'),
               XDG_DATA_HOME='', TMPDIR=str(tmp_path / 'tmp'), PROBE_RESOURCE=str(resource))
    for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env[key] = 'http://127.0.0.1:1'
    env.update(NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost')
    env.pop('PYTHONDONTWRITEBYTECODE', None)
    env.pop('COLUMNS', None)
    env.update({key: str(value) for key, value in extra.items()})
    proc = subprocess.run(
        [lua, str(DRIVER), str(install), scenario, platform, str(tmp_path),
         str(ROOT / 'tests/support/execprocess_model.py'), sys.executable],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=35,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    row = json.loads(next(line[13:] for line in proc.stdout.splitlines() if line.startswith('PROBE_RESULT ')))
    assert row['load_ok'], row
    return row


def make_runtime(base):
    for child in ('models', 'state', 'logs', '.venv', 'parent'):
        (base / child).mkdir(parents=True, exist_ok=True)
    (base / 'models/m.onnx').write_text('synthetic model')
    (base / '.venv/payload').write_text('synthetic runtime')
    return base


def assert_refused(row, payload, root):
    assert row.get('runtime_ok', row.get('models_ok')) is False, row
    assert not row.get('moves') and not row.get('trash_rm_launched') and not row.get('direct_rm_launched'), row
    assert payload.read_text() == 'preserve'
    assert not list(root.rglob('.stemwerk-runtime-trash'))
    assert not list(root.rglob('model-trash'))


def delete_log(tmp_path):
    return (tmp_path / 'home/.stemwerk_setup_delete.log').read_text()


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
@pytest.mark.parametrize('word,spelling', CRASH_WORDS)
def test_existing_directory_with_crash_word_canonicalizes_cleanly(tmp_path, lua, platform, word, spelling):
    target = tmp_path / ('existing ' + spelling)
    target.mkdir()
    path = lua_string(str(target))
    run_helpers(tmp_path, lua, f'''
local canon, err = stemwerkSetupCanonicalOutputToPath({path} .. "\\n")
assert(canon == {path}, tostring(err))
assert(err == nil)
assert(canonicalizeDir({path}) == {path})
''', platform=platform)


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
def test_crash_text_missing_paths_and_missing_directory_helper_fail_closed(tmp_path, lua, platform):
    existing = tmp_path / 'existing ErRoR'
    existing.mkdir()
    file_path = tmp_path / 'error-file'
    file_path.write_text('not a directory')
    crash_text = ['terminate called after throwing', 'Traceback: failure']
    rejected_paths = [
        '/tmp/error/path', str(tmp_path / 'missing/error'), str(tmp_path / 'missing/traceback'),
        str(tmp_path / 'missing/terminate called'), str(file_path),
    ]
    crash_values = '{' + ','.join(lua_string(value) for value in crash_text) + '}'
    path_values = '{' + ','.join(lua_string(value) for value in rejected_paths) + '}'
    run_helpers(tmp_path, lua, f'''
for _, out in ipairs({crash_values}) do
  assert(stemwerkSetupCanonicalOutputToPath(out) == nil, out)
end
for _, out in ipairs({path_values}) do
  local canon, err = stemwerkSetupCanonicalOutputToPath(out)
  assert(canon == nil and err == "canonical_error_output", out .. ":" .. tostring(err))
end
setupDirectoryExists = nil
local canon, err = stemwerkSetupCanonicalOutputToPath({lua_string(str(existing))})
assert(canon == nil and err == "canonical_error_output", tostring(err))
''', platform=platform)


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
@pytest.mark.parametrize('boundary', ['resource', 'home', 'scripts', 'runtime'])
@pytest.mark.parametrize('word,spelling', CRASH_WORDS)
def test_crash_word_identities_allow_legitimate_runtime_deletion(tmp_path, install, lua, platform, boundary, word, spelling):
    resource = tmp_path / 'resource'
    home = tmp_path / 'home'
    (resource / 'Scripts').mkdir(parents=True)
    if boundary == 'resource':
        resource = tmp_path / ('REAPER ' + spelling)
        (resource / 'Scripts').mkdir(parents=True)
    elif boundary == 'home':
        home = tmp_path / ('HOME ' + spelling)
        home.mkdir()
    elif boundary == 'scripts':
        physical = tmp_path / ('Protected ' + spelling) / 'STEMwerk-reaper'
        physical.mkdir(parents=True)
        (resource / 'Scripts/STEMwerk-reaper').symlink_to(physical, target_is_directory=True)
    base = tmp_path / ('Runtime ' + spelling if boundary == 'runtime' else 'outside') / 'STEMwerk'
    make_runtime(base)
    row = probe(tmp_path, install, lua, platform, 'permitted_runtime', PROBE_OVERRIDE=base,
                PROBE_RESOURCE=resource, HOME=home)
    assert row['runtime_ok'] is True and row.get('moves') == 1 and row.get('trash_rm_launched'), row
    assert row.get('confirmations') == 2, row


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
@pytest.mark.parametrize('boundary,spelling', [
    ('resource', 'ErRoR'), ('home', 'TrAcEbAcK'), ('scripts', 'TeRmInAtE CaLlEd'),
])
def test_crash_word_protected_identities_still_refuse_deletion(tmp_path, install, lua, platform, boundary, spelling):
    resource = tmp_path / 'resource'
    home = tmp_path / 'home'
    extra = {}
    if boundary == 'resource':
        resource = tmp_path / ('REAPER ' + spelling + ' STEMwerk')
        resource.mkdir()
        (resource / 'Scripts').mkdir()
        target = resource
        payload = resource / 'payload'
        expected = 'forbidden_resource_path'
    elif boundary == 'home':
        home = tmp_path / ('HOME ' + spelling + ' STEMwerk')
        home.mkdir()
        (resource / 'Scripts').mkdir(parents=True)
        target = home
        payload = home / 'payload'
        extra['HOME'] = home
        expected = 'forbidden_home_path'
    else:
        physical = tmp_path / ('Protected ' + spelling) / 'STEMwerk'
        physical.mkdir(parents=True)
        (resource / 'Scripts').mkdir(parents=True)
        (resource / 'Scripts/STEMwerk-reaper').symlink_to(physical, target_is_directory=True)
        target = physical
        payload = physical / 'payload'
        expected = 'forbidden_scripts_path'
    payload.write_text('preserve')
    row = probe(tmp_path, install, lua, platform, 'protected', PROBE_OVERRIDE=target,
                PROBE_RESOURCE=resource, **extra)
    assert_refused(row, payload, tmp_path)
    log = (home / '.stemwerk_setup_delete.log').read_text()
    assert expected in log, log


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
def test_absent_scripts_directory_allows_unrelated_runtime_deletion(tmp_path, install, lua, platform):
    base = make_runtime(tmp_path / 'outside/STEMwerk')
    row = probe(tmp_path, install, lua, platform, 'permitted_runtime', layout='absent-scripts', PROBE_OVERRIDE=base)
    assert row['runtime_ok'] is True and row.get('moves') == 1 and row.get('trash_rm_launched'), row
    assert 'canonical_scripts_failed' not in delete_log(tmp_path)


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
def test_absent_scripts_fallback_still_protects_resource_and_scripts_install(tmp_path, install, lua, platform):
    resource = tmp_path / 'REAPER STEMwerk'
    resource.mkdir()
    resource_payload = resource / 'payload'
    resource_payload.write_text('preserve')
    row = probe(tmp_path, install, lua, platform, 'protected', layout='absent-scripts',
                PROBE_OVERRIDE=resource, PROBE_RESOURCE=resource)
    assert_refused(row, resource_payload, tmp_path)
    assert 'forbidden_resource_path' in delete_log(tmp_path)

    scripts_install = resource / 'Scripts/STEMwerk-reaper'
    physical = tmp_path / 'scripts payload STEMwerk'
    physical.mkdir()
    (resource / 'Scripts').mkdir()
    scripts_install.symlink_to(physical, target_is_directory=True)
    scripts_payload = physical / 'payload'
    scripts_payload.write_text('preserve')
    row = probe(tmp_path, install, lua, platform, 'protected', layout='absent-scripts',
                PROBE_OVERRIDE=physical, PROBE_RESOURCE=resource)
    assert_refused(row, scripts_payload, tmp_path)
    assert 'forbidden_scripts_path' in delete_log(tmp_path)


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
def test_broken_scripts_symlink_still_fails_closed(tmp_path, install, lua, platform):
    base = make_runtime(tmp_path / 'outside/STEMwerk')
    payload = base / 'payload'
    payload.write_text('preserve')
    row = probe(tmp_path, install, lua, platform, 'protected', layout='broken-scripts', PROBE_OVERRIDE=base)
    assert_refused(row, payload, tmp_path)
    assert 'canonical_scripts_failed' in delete_log(tmp_path)


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
@pytest.mark.parametrize('kind', ['empty-scripts', 'empty-resource', 'missing-resource'])
def test_empty_or_missing_resource_identities_still_fail_closed(tmp_path, install, lua, platform, kind):
    base = make_runtime(tmp_path / 'outside/STEMwerk')
    payload = base / 'payload'
    payload.write_text('preserve')
    layout = 'missing-resource' if kind == 'missing-resource' else 'default'
    extra = {'PROBE_SCRIPTS': ''} if kind == 'empty-scripts' else {}
    if kind == 'empty-resource':
        extra['PROBE_RESOURCE_EMPTY'] = '1'
    row = probe(tmp_path, install, lua, platform, 'protected', layout=layout, PROBE_OVERRIDE=base, **extra)
    assert_refused(row, payload, tmp_path)
    assert 'canonical_' in delete_log(tmp_path)
