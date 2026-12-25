"""S1b.2: execute the production filesystem helpers against disposable real trees."""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import subprocess
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get('S1B2_SETUP_SOURCE', ROOT / 'scripts/reaper/_internal/STEMwerk_Setup_Internal.lua'))
MODEL = ROOT / 'tests/support/execprocess_model.py'
LUAS = list(dict.fromkeys(str(Path(p).resolve()) for n in ('lua', 'lua5.4', 'luajit') if (p := shutil.which(n))))


def lua_string(value):
    return '"' + ''.join('\\%03d' % b for b in value.encode()) + '"'


def helpers():
    text = SOURCE.read_text()
    def section(start, end):
        return text[text.index(start):text.index(end, text.index(start))]
    # Keep function bodies verbatim, including locally captured dependencies.
    return '\n'.join([
        section('local function normalizePlatformPath', 'local function launchMainStemwerkScript'),
        section('local function parseExecProcessResult', '-- Start a long-running worker'),
        section('local function execCapture', 'local function probeOutputHasUsefulDevices'),
        section('ensureDir = function', 'local function getHome'),
        section('local function removeDirRecursive', 'local function canonicalizeParentAndJoin'),
        section('function setupDeleteExecArg', '-- /bin/sh -c'),
        section('local function dirIsEmpty', 'local function appendDeleteAudit'),
    ])


def run(tmp_path, lua, body, platform='linux', dispatch='direct', native='none'):
    tmp_path.mkdir(exist_ok=True)
    for name in ('home', 'cache'):
        (tmp_path / name).mkdir(exist_ok=True)
    prelude = f'''
local OS = {lua_string('macOS' if platform == 'macos' else 'Linux')}
-- On a Windows host the folder check loads the shared System helper from here.
local RAW_SCRIPT_DIR = {lua_string(str(SOURCE.parent) + '/')}
local PATH_SEP = "/"
local function trim(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end
local function resolvePath(s) return s end
local function isAbsolutePath(s) return s:sub(1,1) == "/" end
local function quoteArg(s)
  s = tostring(s):gsub('"', '\\\\"')
  return s:find("%s") and ('"' .. s .. '"') or s
end
local function pathExists(p) return os.rename(p,p) ~= nil end
local function q(s) return "'" .. s:gsub("'", "'\\\\''") .. "'" end
reaper = {{}}
local dispatches = 0
if {lua_string(dispatch)} ~= "direct" then
 reaper.ExecProcess = function(cmd, timeout)
  dispatches = dispatches + 1
  if {lua_string(dispatch)} == "empty" then return "0\\n" end
  if {lua_string(dispatch)} == "removed" then return "0\\nremoved" end
  if {lua_string(dispatch)} == "error" then return "-999" end
  if {lua_string(dispatch)} == "throw" then error("ambiguous dispatch") end
  local h = assert(io.popen(q({lua_string(sys.executable)}) .. " -I " .. q({lua_string(str(MODEL))}) .. " " .. timeout .. " " .. q(cmd)))
  local out = h:read("*a"); h:close()
  if {lua_string(dispatch)} == "delete_then_error" then return "-999" end
  return out
 end
end
if {lua_string(native)} ~= "none" then
 reaper.RecursiveCreateDirectory = function(p, ignored)
  assert(ignored == 0)
  if {lua_string(native)} == "zero" then return 0 end
  if {lua_string(native)} == "lie" then return 1 end
  if {lua_string(native)} == "throw" then error("mkdir failed") end
  local ok = os.execute("mkdir -p -- " .. q(p))
  if {lua_string(native)} == "zero_created" then return 0 end
  if {lua_string(native)} == "true_created" then return true end
  if {lua_string(native)} == "negative_created" then return -1 end
  return (ok == true or ok == 0) and 1 or 0
 end
end
'''
    script = tmp_path / 'probe.lua'
    script.write_text(prelude + helpers() + '\n' + body)
    env = dict(os.environ, HOME=str(tmp_path / 'home'), XDG_CACHE_HOME=str(tmp_path / 'cache'), XDG_DATA_HOME='', EXECPROC_PLATFORM=platform)
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        env[name] = 'http://127.0.0.1:1'
    env.update(NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost')
    env.pop('PYTHONDONTWRITEBYTECODE', None)
    env.pop('COLUMNS', None)
    result = subprocess.run([lua, str(script)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


PATHS = ['plain', 'with spaces', "it's_dir", 'double"quote', 'both\'"quotes', 'cost$100',
         '$(touch MARKER)', '`touch MARKER`', ';touch MARKER;', 'semi;&|<>*?[]{}!',
         r'back\slash', 'Nederlands-é-音', '-leading', 'trailing/', 'tab\tname', 'line\nname']


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('dispatch,platform', [('direct','linux'), ('model','linux'), ('model','macos')])
@pytest.mark.parametrize('native', ['none', 'real'])
def test_hostile_and_legitimate_paths_are_literal(tmp_path, lua, dispatch, platform, native):
    # Deliberately relative: leading options must still be literal operands.
    body = ''
    for name in PATHS:
        p = lua_string(name)
        body += f'assert(ensureDir({p}), {lua_string(repr(name))}); assert(ensureDir({p}))\n'
        body += f'assert(ensureWritableDir({p}))\n'
    body += 'assert(not pathExists("MARKER"))\n'
    run(tmp_path, lua, body, platform, dispatch, native)
    for name in PATHS:
        assert (tmp_path / name).is_dir()
    assert not (tmp_path / 'MARKER').exists()


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('native', ['none', 'real', 'zero', 'lie', 'throw'])
def test_mkdir_requires_actual_directory_and_honest_native_status(tmp_path, lua, native):
    (tmp_path / 'file').write_text('preserve')
    body = '''
assert(not ensureDir("")); assert(not ensureDir(nil)); assert(not ensureDir("bad" .. string.char(0) .. "tail"))
assert(not ensureDir("file")); assert(not ensureDir("file/child"))
'''
    if native in ('zero', 'lie', 'throw'):
        body += 'assert(not ensureDir("missing")); assert(not ensureWritableDir("missing"))\n'
    else:
        body += 'assert(ensureDir("parents/child")); assert(ensureDir("parents/child/"))\n'
    run(tmp_path, lua, body, native=native)
    assert (tmp_path / 'file').read_text() == 'preserve'


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
@pytest.mark.parametrize('dispatch', ['direct', 'model'])
def test_filesystem_operations_check_real_results(tmp_path, lua, platform, dispatch):
    target = tmp_path / 'tree $(touch MARKER)'
    target.mkdir()
    (target / 'child').write_text('keep')
    empty = tmp_path / 'empty'
    empty.mkdir()
    link = tmp_path / 'link'
    link.symlink_to(target, target_is_directory=True)
    p, e, l = map(lambda p: lua_string(str(p)), (target, empty, link))
    body = f'''
assert(canonicalizeDir({p}) == {p})
assert(canonicalizeDir({l}) == {p})
assert(dirIsEmpty({e}) == true)
assert(dirIsEmpty({p}) == false)
assert(dirIsEmpty("missing") == nil)
assert(dirIsEmpty("") == nil)
assert(estimateDirSize({p}) ~= "unknown")
assert(not removeDirRecursive(""))
assert(not removeDirRecursive("bad" .. string.char(0)))
assert(removeDirRecursive({p}))
assert(not pathExists({p})); assert(not pathExists("MARKER"))
'''
    run(tmp_path, lua, body, platform, dispatch)
    assert not target.exists()
    assert not (tmp_path / 'MARKER').exists()


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('dispatch', ['empty', 'error', 'throw'])
def test_uncertain_dispatch_never_retries_or_claims_success(tmp_path, lua, dispatch):
    target = tmp_path / 'keep'
    target.mkdir()
    (target / 'payload').write_text('preserve')
    p = lua_string(str(target))
    run(tmp_path, lua, f'''
local before = dispatches
assert(not removeDirRecursive({p})); assert(dispatches == before + 1)
assert(not canonicalizeDir({p})); assert(dispatches == before + 2)
assert(dirIsEmpty({p}) == nil); assert(dispatches == before + 3)
assert(not ensureDir("missing"))
''', dispatch=dispatch)
    assert (target / 'payload').read_text() == 'preserve'


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('native', ['none', 'real'])
def test_real_permission_failures(tmp_path, lua, native):
    denied = tmp_path / 'denied'
    denied.mkdir(mode=0o500)
    try:
        run(tmp_path, lua, f'assert(not ensureDir({lua_string(str(denied / "child"))})); assert(not ensureWritableDir({lua_string(str(denied))}))', native=native)
        assert not (denied / 'child').exists()
    finally:
        denied.chmod(0o700)

@pytest.mark.parametrize('lua', LUAS)
def test_command_substitution_does_not_execute(tmp_path, lua):
    run(tmp_path, lua, 'assert(ensureDir("space $(touch MARKER)")); assert(not pathExists("MARKER"))')
    assert not (tmp_path / 'MARKER').exists()

@pytest.mark.parametrize('lua', LUAS)
def test_direct_capture_preserves_stdout_and_nonzero_status(tmp_path, lua):
    run(tmp_path, lua, '''
local rc, out = setupPosixFilesystemCapture('printf meaningful; exit 7', 'literal', 1000)
assert(rc == 7 and out == 'meaningful', tostring(rc) .. ':' .. out)
local rc2, out2 = setupPosixFilesystemCapture('exit 9', 'literal', 1000)
assert(rc2 == 9 and out2 == '')
''')

@pytest.mark.parametrize('lua', LUAS)
def test_symlink_creation_compatibility_and_removal_refusal(tmp_path, lua):
    real = tmp_path / 'real'; real.mkdir()
    link = tmp_path / 'link'; link.symlink_to(real, target_is_directory=True)
    body = f'''
assert(ensureDir({lua_string(str(link))}))
assert(not removeDirRecursive({lua_string(str(link))}))
assert(not removeDirRecursive({lua_string(str(link) + '/')}))
assert(not removeDirRecursive('/')); assert(not removeDirRecursive({{}}))
assert(not canonicalizeDir('bad' .. string.char(0)))
'''
    run(tmp_path, lua, body)
    assert real.is_dir() and link.is_symlink()

@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('dispatch', ['direct', 'model'])
def test_real_inspection_and_delete_permission_failures(tmp_path, lua, dispatch):
    denied = tmp_path / 'denied'; denied.mkdir()
    child = denied / 'child'; child.mkdir()
    (child / 'payload').write_text('preserve')
    denied.chmod(0o500)
    child.chmod(0)
    try:
        run(tmp_path, lua, f'''
assert(dirIsEmpty({lua_string(str(child))}) == nil)
assert(not removeDirRecursive({lua_string(str(child))}))
''', dispatch=dispatch)
    finally:
        denied.chmod(0o700); child.chmod(0o700)
    assert (child / 'payload').read_text() == 'preserve'


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('native', ['none', 'zero', 'lie', 'throw'])
def test_existing_directory_does_not_require_mkdir_success(tmp_path, lua, native):
    (tmp_path / 'existing').mkdir()
    run(tmp_path, lua, 'assert(ensureDir("existing"))', native=native)


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('platform', ['linux', 'macos'])
def test_full_module_candidate_failure_is_explicit(tmp_path, lua, platform):
    # A real file blocks every standard candidate in this isolated HOME.
    home = tmp_path / 'home'; home.mkdir()
    (home / ('.local' if platform == 'linux' else 'Library')).write_text('preserve')
    body = f'''
STEMWERK_SETUP_HEADLESS_TEST = true
STEMWERK_SETUP_TEST_HOOKS = {{}}
MAC_ARCH = 'arm64'
reaper.GetOS = function() return {lua_string('OSX64' if platform == 'macos' else 'Other')} end
reaper.GetExtState = function() return '' end
reaper.GetResourcePath = function() return {lua_string(str(tmp_path / 'resource'))} end
reaper.ShowMessageBox = function() return 0 end
reaper.get_action_context = function() return '', '' end
gfx = {{}}
dofile({lua_string(str(SOURCE))})
local rt = STEMWERK_SETUP_TEST_HOOKS.getRuntimePaths()
assert(rt.directoryWritable == false)
'''
    run(tmp_path, lua, body, platform)
    assert (home / ('.local' if platform == 'linux' else 'Library')).read_text() == 'preserve'

@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('native', ['zero_created', 'true_created', 'negative_created'])
def test_native_failure_is_not_success_even_if_directory_appears(tmp_path, lua, native):
    run(tmp_path, lua, 'assert(not ensureDir("created_but_failed"))', native=native)
    assert (tmp_path / 'created_but_failed').is_dir()

@pytest.mark.parametrize('lua', LUAS)
def test_canonical_output_still_rejects_crashes_and_ambiguous_identity(tmp_path, lua):
    run(tmp_path, lua, '''
for _, out in ipairs({'', 'terminate called after throwing', 'Traceback: failure', '/tmp/error/path', '/one\\n/two\\n', 'relative/path'}) do
 assert(not stemwerkSetupCanonicalOutputToPath(out), out)
end
assert(not canonicalizeDir('line\\nbreak'))
''')

@pytest.mark.parametrize('lua', LUAS)
def test_removal_acknowledgement_cannot_replace_absence_postcondition(tmp_path, lua):
    target = tmp_path / 'preserve'; target.mkdir()
    (target / 'payload').write_text('preserve')
    run(tmp_path, lua, f'assert(not removeDirRecursive({lua_string(str(target))}))', dispatch='removed')
    assert (target / 'payload').read_text() == 'preserve'


@pytest.mark.parametrize('lua', LUAS)
def test_ambiguous_delete_can_have_run_but_is_never_replayed(tmp_path, lua):
    target = tmp_path / 'disposable'; target.mkdir()
    (target / 'payload').write_text('only synthetic data')
    run(tmp_path, lua, f'''
assert(not removeDirRecursive({lua_string(str(target))}))
assert(dispatches == 1)
''', dispatch='delete_then_error')
    assert not target.exists()


def test_new_directory_failure_text_is_complete_and_canonical_copies_match():
    import re
    canonical = (ROOT / 'i18n/languages.lua').read_bytes()
    assert canonical == (ROOT / 'scripts/reaper/i18n/languages.lua').read_bytes()
    text = canonical.decode()
    values = re.findall(r'^\s*setup_directory_creation_failed = "(.*)",$', text, re.M)
    assert len(values) == 3 and len(set(values)) == 3
    assert all(value.count('<path>') == 1 for value in values)

@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('dispatch', ['direct', 'model'])
def test_canonicalization_does_not_execute_substitution(tmp_path, lua, dispatch):
    target = tmp_path / 'literal $(touch CANONICAL_MARKER)'; target.mkdir()
    p = lua_string(str(target))
    run(tmp_path, lua, f'assert(canonicalizeDir({p}) == {p}); assert(not pathExists("CANONICAL_MARKER"))', dispatch=dispatch)
    assert not (tmp_path / 'CANONICAL_MARKER').exists()

@pytest.mark.parametrize('lua', LUAS)
def test_directory_inspection_refuses_symlink_aliases(tmp_path, lua):
    real = tmp_path / 'actual'; real.mkdir()
    (real / 'payload').write_text('preserve')
    link = tmp_path / 'alias'; link.symlink_to(real, target_is_directory=True)
    run(tmp_path, lua, f'assert(dirIsEmpty({lua_string(str(link))}) == nil); assert(dirIsEmpty({lua_string(str(link) + "/")}) == nil)')
    assert (real / 'payload').read_text() == 'preserve'


@pytest.mark.parametrize('lua', LUAS)
@pytest.mark.parametrize('kind', ['file', 'nul', 'root'])
def test_full_module_refuses_invalid_saved_runtime_base(tmp_path, lua, kind):
    target = tmp_path / 'file'; target.write_text('preserve')
    override = '/' if kind == 'root' else str(target) + ('\x00suffix' if kind == 'nul' else '')
    body = f'''
STEMWERK_SETUP_HEADLESS_TEST = true
STEMWERK_SETUP_TEST_HOOKS = {{}}
reaper.GetOS = function() return 'Other' end
reaper.GetExtState = function(_, key)
 if key == 'runtimeBase' then return {lua_string(override)} end
 return ''
end
reaper.GetResourcePath = function() return {lua_string(str(tmp_path / 'resource'))} end
reaper.ShowMessageBox = function() return 0 end
reaper.get_action_context = function() return '', '' end
gfx = {{}}
dofile({lua_string(str(SOURCE))})
assert(STEMWERK_SETUP_TEST_HOOKS.getRuntimePaths().directoryWritable == false)
'''
    run(tmp_path, lua, body)
    assert target.read_text() == 'preserve'
