"""S1b.3 execution-boundary contracts with actual shell and executable transport."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from tests.test_s1b2_setup_shell_security import lua_string

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'scripts/reaper/_internal/STEMwerk_Setup_Internal.lua'
LUAS = list(dict.fromkeys(str(Path(p).resolve()) for n in ('lua','lua5.4','lua5.5','luajit') if (p:=shutil.which(n))))
SHELLS = list(dict.fromkeys(str(Path(p).resolve()) for n in ('sh','bash','dash','busybox') if (p:=shutil.which(n))))
VALUES = ['plain', 'with spaces', "it's_dir", 'double"quote', 'both\'"quotes', 'cost$100',
          '$(touch MARKER)', '`touch MARKER`', ';touch MARKER;', 'semi;&|<>*?[]{}!',
          r'back\slash', 'Nederlands-é-音', '-leading', 'trailing/', '', 'tab\tname', 'line\nname\n', '\r\x01\x7f']


def build(tmp_path, lua, body):
    text=SOURCE.read_text()
    helper=text[text.index('function setupPosixArgvCommand('):text.index('-- Start a long-running worker')]
    parser=text[text.index('local function parseExecProcessResult'):text.index('local function exec(')]
    arg=text[text.index('function setupDeleteExecArg('):text.index('-- /bin/sh -c', text.index('function setupDeleteExecArg('))]
    script=tmp_path/'transport.lua'
    script.write_text('local OS="Linux"\n'+parser+arg+helper+'\n'+body)
    return subprocess.run([lua,str(script)],cwd=tmp_path,capture_output=True,text=True,timeout=15)


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('shell',SHELLS)
@pytest.mark.parametrize('backend',['shell','linux','macos'])
def test_byte_exact_argv_and_single_invocation(tmp_path,lua,shell,backend):
    helper=tmp_path/'record.py'; output=tmp_path/'argv.json'
    helper.write_text('import json,sys\nfrom pathlib import Path\np=Path(sys.argv[1]); assert not p.exists(); p.write_text(json.dumps(sys.argv[2:]))\n')
    values=[sys.executable,str(helper),str(output),*VALUES]
    body='io.write(assert(setupPosixArgvCommand(\'exec "$@"\', {'+','.join(map(lua_string,values))+'})))'
    result=build(tmp_path,lua,body)
    assert result.returncode==0,result.stderr
    command=result.stdout.replace('/bin/sh -c',shell+' -c',1)
    if backend=='shell':
        p=subprocess.run(['/bin/sh','-c',command],cwd=tmp_path,capture_output=True,text=True,timeout=15)
        assert p.returncode==0,p.stderr
    else:
        env=dict(os.environ,EXECPROC_PLATFORM=backend)
        p=subprocess.run([sys.executable,str(ROOT/'tests/support/execprocess_model.py'),'5000',command],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=15)
        assert p.stdout=='0\n',p.stdout+p.stderr
    assert json.loads(output.read_text())==VALUES
    assert not (tmp_path/'MARKER').exists()


@pytest.mark.parametrize('lua',LUAS)
def test_nul_and_invalid_vector_refuse_before_dispatch(tmp_path,lua):
    p=build(tmp_path,lua,'''assert(setupPosixArgvCommand('exec "$@"', {"/bin/echo", "bad"..string.char(0)}) == nil)
assert(setupPosixArgvCommand('exec "$@"', {42}) == nil)
assert(setupPosixArgvCommand('exec "$@"', {}) == nil)
''')
    assert p.returncode==0,p.stderr


@pytest.mark.parametrize('lua',LUAS)
@pytest.mark.parametrize('reply',['0\n','1\n','-999','garbage','0\nnot-an-ack','throw'])
def test_launch_acknowledgement_and_no_retry(tmp_path,lua,reply):
    p=build(tmp_path,lua,'local calls=0; reaper={ExecProcess=function() calls=calls+1; '+('error("ambiguous")' if reply=='throw' else 'return '+lua_string(reply))+' end}; assert(setupPosixLaunch("/bin/sh -c true",5000)==false); assert(calls==1)')
    assert p.returncode==0,p.stderr
