"""Report 62 call-path regressions, using its real-module/model probe contract."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import pytest
from .test_s1b2_setup_shell_security import run as run_helpers, lua_string

ROOT = Path(__file__).resolve().parents[1]
REL = 'scripts/reaper/_internal/STEMwerk_Setup_Internal.lua'
DRIVER = ROOT / 'tests/support/run_s1b2_r2_review.lua'
ENGINES = ['/usr/bin/lua5.4', '/usr/bin/luajit']

@pytest.fixture(scope='session')
def install(tmp_path_factory):
    dest = tmp_path_factory.mktemp('r2-install')
    shutil.copytree(ROOT / 'scripts/reaper', dest / 'reaper', ignore=shutil.ignore_patterns('vendor', '__pycache__'))
    return dest / 'reaper/_internal/STEMwerk_Setup_Internal.lua'


def probe(tmp_path, install, lua, platform, scenario, **extra):
    source = Path(os.environ.get('S1B2_R2_SOURCE', ROOT / REL))
    install.write_bytes(source.read_bytes())
    for name in ('home', 'cache', 'tmp', 'resource/Scripts'):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HOME=str(tmp_path / 'home'), XDG_CACHE_HOME=str(tmp_path / 'cache'), XDG_DATA_HOME='', TMPDIR=str(tmp_path / 'tmp'), PROBE_RESOURCE=str(tmp_path / 'resource'))
    for k in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy'):
        env[k] = 'http://127.0.0.1:1'
    env.update(NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost')
    env.pop('PYTHONDONTWRITEBYTECODE',None); env.pop('COLUMNS',None)
    env.update({k:str(v) for k,v in extra.items()})
    p = subprocess.run([lua,str(DRIVER),str(install),scenario,platform,str(tmp_path),str(ROOT/'tests/support/execprocess_model.py'),sys.executable],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=35)
    assert p.returncode == 0, p.stdout+p.stderr
    row = json.loads(next(line[13:] for line in p.stdout.splitlines() if line.startswith('PROBE_RESULT ')))
    assert row['load_ok'], row
    return row


def runtime(tmp_path, platform):
    base = tmp_path / ('home/Library/Application Support/STEMwerk' if platform == 'macos' else 'home/.local/share/STEMwerk')
    for child in ('models','state','logs','.venv','parent'):
        (base/child).mkdir(parents=True, exist_ok=True)
    (base/'models/m.onnx').write_text('synthetic model')
    (base/'.venv/payload').write_text('synthetic runtime')
    return base


def refuse(row, payload, root):
    assert row.get('runtime_ok',row.get('models_ok')) is False, row
    assert not row.get('moves') and not row.get('trash_rm_launched') and not row.get('direct_rm_launched'),row
    assert payload.read_text() == 'preserve'
    assert not list(root.rglob('.stemwerk-runtime-trash'))
    assert not list(root.rglob('model-trash'))


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
def test_original_b1_reviewer_reproduction(tmp_path, install, lua, platform):
    res=tmp_path/'REAPER cfg\\x'; target=res/'Scripts/STEMwerk'; (target/'STEMwerk-reaper').mkdir(parents=True)
    payload=target/'STEMwerk-reaper/payload.lua'; payload.write_text('preserve')
    (tmp_path/'alias').symlink_to(res/'Scripts',target_is_directory=True)
    row=probe(tmp_path,install,lua,platform,'reaper_resource_backslash',PROBE_RESOURCE=res,PROBE_OVERRIDE=tmp_path/'alias/STEMwerk')
    refuse(row,payload,res)
    assert 'forbidden_resource_path' in (tmp_path/'home/.stemwerk_setup_delete.log').read_text()


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
@pytest.mark.parametrize('boundary',['resource','scripts','home'])
@pytest.mark.parametrize('reply',['-999','0\n','0\nrelative\n','0\nrelative/path\n','0\n/one/../two\n','0\n/first\n/second\n'])
def test_required_protection_failure_stops_reachable_delete(tmp_path, install, lua, platform, boundary, reply):
    if boundary == 'resource':
        protected=tmp_path/'protected-resource'; target=protected/'Scripts/STEMwerk'; fail=protected
        extra={'PROBE_RESOURCE':protected}
    elif boundary == 'scripts':
        protected=tmp_path/'protected-scripts'; target=protected/'STEMwerk'; fail=protected
        extra={'PROBE_SCRIPTS':target}
    else:
        protected=tmp_path/'home'; target=tmp_path/'home/STEMwerk'; fail=protected
        extra={}
    target.mkdir(parents=True,exist_ok=True); payload=target/'payload'; payload.write_text('preserve')
    (tmp_path/'alias').symlink_to(target.parent,target_is_directory=True)
    row=probe(tmp_path,install,lua,platform,'protected',PROBE_OVERRIDE=tmp_path/'alias/STEMwerk',PROBE_FAIL_PATH=fail,PROBE_REPLY=reply,**extra)
    refuse(row,payload,protected)


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
@pytest.mark.parametrize('missing',['resource','scripts'])
def test_missing_required_protected_parent_refuses(tmp_path, install, lua, platform, missing):
    target=tmp_path/'outside/STEMwerk';target.mkdir(parents=True);payload=target/'payload';payload.write_text('preserve')
    extra={'PROBE_RESOURCE':tmp_path/'missing-resource'} if missing=='resource' else {'PROBE_SCRIPTS':tmp_path/'missing-parent/STEMwerk-reaper'}
    row=probe(tmp_path,install,lua,platform,'protected',PROBE_OVERRIDE=target,**extra)
    refuse(row,payload,tmp_path)


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
@pytest.mark.parametrize('action',['runtime','models'])
def test_ordinary_permitted_deletion_and_absent_optional_install(tmp_path, install, lua, platform, action):
    base=runtime(tmp_path,platform)
    row=probe(tmp_path,install,lua,platform,'permitted_'+action,PROBE_OVERRIDE=base,PROBE_BASE=base)
    assert row[action+'_ok'] is True and row.get('moves')==1 and row.get('trash_rm_launched'),row
    assert row.get('confirmations')==2,row


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
def test_failed_inspection_stops_models_flow(tmp_path, install, lua, platform):
    base=runtime(tmp_path,platform);(base/'models/m.onnx').write_text('preserve');(base/'models').chmod(0o300)
    try:
        row=probe(tmp_path,install,lua,platform,'inspection_failure_flow',PROBE_BASE=base)
        refuse(row,base/'models/m.onnx',base)
    finally:(base/'models').chmod(0o700)


@pytest.mark.parametrize('lua',ENGINES)
def test_startup_failure_never_saves_runtime_base(tmp_path, install, lua):
    (tmp_path/'home').mkdir();(tmp_path/'home/.local').write_text('preserve')
    row=probe(tmp_path,install,lua,'linux','startup_stop')
    assert row['setext_runtimeBase'] is False and not row.get('trash_rm_launched'),row
    assert (tmp_path/'home/.local').read_text()=='preserve'


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
def test_rebuild_call_path_refuses_parent_traversal(tmp_path, install, lua, platform):
    base=runtime(tmp_path,platform)
    row=probe(tmp_path,install,lua,platform,'traversal_flow',PROBE_OVERRIDE=base,PROBE_BLOCK_DIRECT_RM='1')
    assert row['payload_present'] and not row.get('direct_rm_launched') and not row.get('trash_rm_launched'),row
    assert 'invalid_path' in (base/'logs/bootstrap.log').read_text()


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
def test_runtime_resolution_cleans_write_probe_artifacts(tmp_path, install, lua, platform):
    base=runtime(tmp_path,platform)
    row=probe(tmp_path,install,lua,platform,'probe_cleanup')
    assert row['base']==str(base)
    assert not list(base.glob('.stemwerk_write_test*'))


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('scenario',['optional_cont','optional_card'])
def test_optional_directory_failure_keeps_continuation(tmp_path, install, lua, scenario):
    base=runtime(tmp_path,'linux');(base/'blocked').write_text('preserve')
    row=probe(tmp_path,install,lua,'linux',scenario,PROBE_BASE=base)
    assert row['install_ok'] is False and not row.get('trash_rm_launched'),row
    assert row['continued']==(scenario=='optional_cont'),row
    assert row['reopened']==(scenario=='optional_card'),row
    assert not (base/'state/optional_models.pid').exists()


@pytest.mark.parametrize('lua',ENGINES)
def test_windows_empty_localappdata_is_intentional_no_write(tmp_path, install, lua):
    row=probe(tmp_path,install,lua,'linux','win_no_localappdata',LOCALAPPDATA='',USERPROFILE=tmp_path/'home')
    assert row['directoryWritable']=='false' and not row.get('moves'),row
    assert not list((tmp_path/'home').iterdir())


@pytest.mark.parametrize('lua',ENGINES)
def test_existing_searchable_writable_runtime_is_not_replaced(tmp_path, install, lua):
    base=tmp_path/'xdg/STEMwerk';base.mkdir(parents=True);(base/'marker').write_text('preserve');base.chmod(0o300)
    try:
        row=probe(tmp_path,install,lua,'linux','unreadable_existing_dir',XDG_DATA_HOME=base.parent)
        assert row['base']==str(base),row
        assert not (tmp_path/'home/.local/share/STEMwerk').exists()
    finally:base.chmod(0o700)
    assert not list(base.glob('.stemwerk_write_test*'))


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
@pytest.mark.parametrize('literal',["both'\"quotes",'tab\tname','line\nend\n'])
def test_native_filesystem_capture_is_bounded_without_popen_fallback(tmp_path, install, lua, platform, literal):
    row=probe(tmp_path,install,lua,platform,'native_transport',PROBE_LITERAL=literal)
    assert row['literal_preserved'] and row['native_calls']==1,row

@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
def test_empty_protected_scripts_lookup_is_not_optional_absence(tmp_path, install, lua, platform):
    target=tmp_path/'outside/STEMwerk';target.mkdir(parents=True);payload=target/'payload';payload.write_text('preserve')
    row=probe(tmp_path,install,lua,platform,'protected',PROBE_OVERRIDE=target,PROBE_SCRIPTS='')
    refuse(row,payload,tmp_path)


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
@pytest.mark.parametrize('name',['resource\\x','resource cfg\\x','resource\\',"resource both'\"quotes",'resource tail '])
def test_legitimate_literal_resource_paths_allow_outside_deletion(tmp_path, install, lua, platform, name):
    base=runtime(tmp_path,platform);res=tmp_path/name;(res/'Scripts').mkdir(parents=True)
    row=probe(tmp_path,install,lua,platform,'permitted_runtime',PROBE_OVERRIDE=base,PROBE_RESOURCE=res)
    assert row['runtime_ok'] is True and row.get('moves')==1 and row.get('trash_rm_launched'),row


@pytest.mark.parametrize('lua',ENGINES)
@pytest.mark.parametrize('platform',['linux','macos'])
def test_scripts_leaf_symlink_protects_its_physical_installation(tmp_path, install, lua, platform):
    target=tmp_path/'outside/STEMwerk';target.mkdir(parents=True);payload=target/'payload';payload.write_text('preserve')
    (tmp_path/'resource/Scripts').mkdir(parents=True)
    (tmp_path/'resource/Scripts/STEMwerk-reaper').symlink_to(target,target_is_directory=True)
    row=probe(tmp_path,install,lua,platform,'protected',PROBE_OVERRIDE=target)
    refuse(row,payload,tmp_path)
