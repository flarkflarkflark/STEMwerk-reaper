"""NV-02 non-provisioning regressions: fake interpreters and tiny wheel fixtures."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from tests.test_nv_cuda_setup import ROOT, INTERNAL, shell_function
import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wheels


def test_downstream_initial_and_repair_keep_selected_cuda_links(tmp_path):
    selected = tmp_path / 'cu128'; selected.mkdir()
    cache = tmp_path / 'wheelcache'; cache.mkdir()
    calls = tmp_path / 'calls'
    fake = tmp_path / 'python'
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> ' + str(calls) + '\n')
    fake.chmod(0o755)
    # Exercise the actual wrapper twice, as used for install and dependency repair.
    helper = tmp_path / '_internal/stemwerk_wheel_cache.py'; helper.parent.mkdir(); helper.touch()
    code = '\n'.join(shell_function(n) for n in ('bundled_main_wheelhouse_dir',
        'stemwerk_wheelcache_dir', 'wheelcache_pip_available', 'pip_install_with_scope'))
    script = f'''set -eu
SCRIPT_DIR={str(tmp_path)!r}
BUNDLED_PAYLOAD_DIR={str(tmp_path / '_bundled')!r}
STEMWERK_ACTIVE_MAIN_TORCH_CACHE={str(selected)!r}
STEMWERK_WHEEL_CACHE_DIR={str(cache)!r}
BACKEND=cuda
COMPONENT_BACKEND=cuda
{code}
pip_install_with_scope main {str(fake)!r} -c constraints audio-separator==0.23.0
pip_install_with_scope main {str(fake)!r} -c constraints audio-separator==0.23.0
'''
    subprocess.run(['bash', '-c', script], check=True)
    for line in calls.read_text().splitlines():
        assert f'--find-links {selected}' in line and '--backend cuda' in line
        assert '--index-url' not in line and 'rocm' not in line and '/cpu' not in line
    boot = (ROOT / 'scripts/reaper/STEMwerk_Bootstrap_Linux.sh').read_text()
    cuda = boot[boot.index('prepare_main_torch_wheelcache "cuda"'):boot.index('if [ "${BACKEND}" = "rocm" ]; then', boot.index('prepare_main_torch_wheelcache "cuda"'))]
    assert 'if [ "${COMPONENT_BACKEND}" != "cuda" ]; then' in cuda


@pytest.mark.parametrize('operation', ['install', 'repair'])
def test_download_and_install_resolve_exact_cuda_local_version(tmp_path, monkeypatch, operation):
    from tests.test_stage_i3_modular_provisioning import _build_wheel
    cuda = tmp_path / 'cp312-linux_x86_64/cu128'; cuda.mkdir(parents=True)
    _build_wheel(cuda, 'torch', '2.10.0+cu128')
    constraints = tmp_path / 'constraints'; constraints.write_text('torch==2.10.0+cu128\n')
    monkeypatch.setattr(wheels, 'python_abi_info', lambda _: ('cp312', 'Linux', 'x86_64'))
    commands = []
    def run(cmd, **kwargs):
        commands.append(cmd)
        if 'download' in cmd:
            assert str(cuda) in cmd and str(constraints) in cmd
            assert '--index-url' not in cmd
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(wheels.subprocess, 'run', run)
    wheels.cache_and_install('fake-python', tmp_path, ['audio-separator==0.23.0'],
        backend='cuda', find_links=[cuda], constraints=str(constraints))
    assert any('download' in cmd for cmd in commands)
    for cmd in commands:
        assert str(cuda) in cmd and str(tmp_path / 'cp312-linux_x86_64/pypi') in cmd
        assert not any('/rocm' in arg or arg.endswith('/cpu') for arg in cmd)


def fake_cuda(monkeypatch, *, defect=None):
    import importlib
    import importlib.metadata
    from types import ModuleType
    versions = dict(setup.CUDA_PROFILE)
    if defect in ('torch', 'torchaudio', 'torchvision'):
        versions[defect] = '2.5.1+cpu'
    torch = ModuleType('torch')
    torch.__version__ = versions['torch']
    torch.version = SimpleNamespace(cuda=None if defect == 'cpu' else '12.8', hip=None)
    torch.cuda = SimpleNamespace(is_available=lambda: defect != 'missing_gpu', device_count=lambda: 1,
        get_device_name=lambda _: 'Other GPU' if defect == 'adapter' else 'NVIDIA GeForce RTX 3060 Laptop GPU',
        get_device_capability=lambda _: (8, 6))
    torch.cuda.init = lambda: None
    torch.cuda.get_arch_list = lambda: ['sm_86']
    torch.cuda.get_device_properties = lambda _: SimpleNamespace(
        name=torch.cuda.get_device_name(0), major=8, minor=6,
        uuid='GPU-12345678-1234-1234-1234-123456789abc', total_memory=6 * 1024**3)
    monkeypatch.setitem(sys.modules, 'torch', torch)
    def version(name):
        if name == 'audio-separator':
            raise importlib.metadata.PackageNotFoundError(name)
        return versions[name]
    monkeypatch.setattr(importlib.metadata, 'version', version)
    monkeypatch.setattr(importlib, 'import_module', lambda name: SimpleNamespace(__version__=versions.get(name)))
    monkeypatch.setattr(setup.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(setup.platform, 'release', lambda: 'arch')


@pytest.mark.parametrize('defect', [None, 'torch', 'torchaudio', 'torchvision', 'cpu', 'adapter', 'missing_gpu'])
def test_cuda_identity_is_independent_of_missing_components(monkeypatch, defect):
    fake_cuda(monkeypatch, defect=defect)
    assert setup.cuda_stack_available() == (defect is None)
    assert not setup.cuda_runtime_available()


def test_incomplete_valid_cuda_does_not_request_rebuild(tmp_path):
    # Real extracted shell function, fake torch/profile modules, no runtime changes.
    fake = tmp_path / 'stemwerk_component_setup.py'
    fake.write_text('def cuda_stack_available(**kwargs): return True\n')
    (tmp_path / 'torch.py').write_text('__version__="2.10.0+cu128"\nfrom types import SimpleNamespace\nversion=SimpleNamespace(hip=None)\n')
    script = f'''set -eu
BACKEND=cuda
SCRIPT_DIR={str(tmp_path)!r}
log_step() {{ printf '%s\\n' "$*"; }}
{shell_function('venv_torch_requires_rebuild')}
venv_torch_requires_rebuild {sys.executable!r}
'''
    # Function takes a python path; its helper path is supplied by SCRIPT_DIR/_internal.
    internal = tmp_path / '_internal'; internal.mkdir()
    (internal / fake.name).write_text(fake.read_text())
    p = subprocess.run(['bash', '-c', script], capture_output=True, text=True,
        env={**os.environ, 'PYTHONPATH': str(tmp_path), 'PYTHONDONTWRITEBYTECODE': '1'})
    assert p.returncode == 1 and 'compatible: 2.10.0+cu128' in p.stdout, p.stdout + p.stderr


def test_strict_readiness_still_requires_full_components():
    text = (ROOT / 'scripts/reaper/STEMwerk_Bootstrap_Linux.sh').read_text()
    assert text.count('errors.append("cuda_component_dependencies_incomplete")') == 2
    for name in ('STEMwerk_Setup_Internal.lua', 'STEMwerk_Runtime_Setup.lua'):
        assert 'from stemwerk_component_setup import cuda_stack_available' in (INTERNAL / name).read_text()
    # Compatibility handling remains scoped to existing Demucs worker paths.
    worker = (ROOT / 'scripts/reaper/audio_separator_process.py').read_text()
    assert 'if not _is_demucs_model(model_name):' in worker
    assert 'os.environ["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"' in worker


@pytest.mark.parametrize('flags', [['--only-binary=diffq'], ['--only-binary', 'diffq'],
    ['--no-binary=some-package', '--prefer-binary']])
def test_binary_flags_reach_download_and_install(tmp_path, monkeypatch, flags):
    monkeypatch.setattr(wheels, 'python_abi_info', lambda _: ('cp312', 'Linux', 'x86_64'))
    commands = []
    monkeypatch.setattr(wheels.subprocess, 'run', lambda cmd, **kw: commands.append(cmd) or SimpleNamespace(returncode=0))
    args = ['pip-install', '--python', 'fake', '--cache-dir', str(tmp_path), '--', *flags, 'audio-separator==0.23.0']
    assert wheels.main(args) == 0
    for cmd in commands:
        assert all(flag in cmd for flag in flags)
    assert {cmd[3] for cmd in commands} == {'download', 'install'}


@pytest.mark.parametrize('flag', ['--mystery', '--only-binary', '--index-url', '--find-links', '--constraint', '--only-binary='])
def test_unsupported_or_incomplete_option_fails_before_mutation(tmp_path, monkeypatch, flag):
    monkeypatch.setattr(wheels, 'cache_and_install', lambda *a, **k: pytest.fail('must not provision'))
    with pytest.raises(SystemExit) as exc:
        wheels.main(['pip-install', '--python', 'fake', '--cache-dir', str(tmp_path / 'unused'), '--', flag])
    assert exc.value.code == 2 and not (tmp_path / 'unused').exists()


def test_prepare_only_stdout_is_exact_path_cold_and_warm(tmp_path):
    from tests.test_stage_i3_modular_provisioning import _build_wheel, _install_fake_pip_python
    upstream, log = tmp_path / 'upstream', tmp_path / 'events'
    _build_wheel(upstream / 'pypi', 'einops', '0.8.2')
    fake = tmp_path / 'python'
    _install_fake_pip_python(fake, upstream, log)
    driver = fake.with_name('_fake_pip_driver.py')
    driver.write_text(driver.read_text().replace('if args[:3] == ["-m", "pip", "download"]:',
        'if args[:3] == ["-m", "pip", "download"]:\n    print("download diagnostic stdout")'))
    cache = tmp_path / 'cache'
    cmd = [sys.executable, '-B', str(INTERNAL / 'stemwerk_wheel_cache.py'), 'pip-install',
        '--python', str(fake), '--cache-dir', str(cache), '--prepare-only', '--', 'einops==0.8.2']
    for cold in (True, False):
        p = subprocess.run(cmd, text=True, capture_output=True, check=True)
        assert p.stdout == str(cache / 'cp312-linux_x86_64/pypi') + '\n'
        assert ('download diagnostic stdout' in p.stderr) == cold
    events = [json.loads(row) for row in log.read_text().splitlines()]
    assert [row['event'] for row in events] == ['download']


def test_verified_torch_is_not_uninstalled_or_reinstalled(tmp_path):
    calls = tmp_path / 'calls'
    fake = tmp_path / 'python'
    fake.write_text('#!/bin/sh\necho unexpected >> ' + str(calls) + '\nexit 99\n'); fake.chmod(0o755)
    script = f'''set -eu
VENV_PY={str(fake)!r}
{shell_function('install_linux_torch_stack')}
verify_current_torch_stack() {{ return 0; }}
log_step() {{ :; }}
pip_install_with_scope() {{ exit 98; }}
install_linux_torch_stack cuda
'''
    subprocess.run(['bash', '-c', script], check=True)
    assert not calls.exists()


@pytest.mark.parametrize('probe_rc', [0, 1, 2])
def test_package_pin_enforcement_is_noop_or_targeted_repair(tmp_path, probe_rc):
    fake = tmp_path / 'python'; fake.write_text(f'#!/bin/sh\ncat >/dev/null\nexit {probe_rc}\n'); fake.chmod(0o755)
    calls = tmp_path / 'calls'
    script = f'''set -eu
VENV_PY={str(fake)!r}
LOG_FILE=/dev/null
PINNED_NUMPY_VERSION=1.26.4
PINNED_LLVM_VERSION=0.50.0
PINNED_NUMBA_VERSION=0.68.1
CONSTRAINTS_FILE=exact-cuda-constraints
log_step() {{ :; }}
pip_install_with_scope() {{ printf '%s\\n' "$*" >> {str(calls)!r}; }}
{shell_function('enforce_runtime_python_pins')}
enforce_runtime_python_pins
'''
    subprocess.run(['bash', '-c', script], check=True)
    if probe_rc == 0:
        assert not calls.exists()
    else:
        cmd = calls.read_text()
        assert ('--force-reinstall' in cmd) == (probe_rc == 2)
        assert '-c exact-cuda-constraints' in cmd
        assert 'torch==' not in cmd


def test_deterministic_resolver_failure_is_not_retried(tmp_path):
    (tmp_path / 'logs').mkdir()
    calls = tmp_path / 'calls'
    boot = (ROOT / 'scripts/reaper/STEMwerk_Bootstrap_Linux.sh').read_text()
    start = boot.index('    log_stage "Checking/installing audio_separator"')
    end = boot.index('    if [ "${audio_install_rc}" -eq 0 ] && [ "${STATUS}" = "ok" ]; then', start)
    script = f'''set -eu
RUNTIME_BASE={str(tmp_path)!r}
LOG_FILE={str(tmp_path / 'bootstrap.log')!r}
VENV_PY=/bin/false
CONSTRAINTS_FILE=exact-cuda-constraints
COMPONENT_BACKEND=cuda
PACKAGE=audio-separator==0.23.0
BACKEND_REASON=
STATUS=ok
log_step() {{ printf '%s\\n' "$*" >> "$LOG_FILE"; }}
log_stage() {{ :; }}
is_managed_python_312_linux_x86_64() {{ return 0; }}
install_managed_diffq_wheel() {{ echo diffq >> {str(calls)!r}; }}
pip_install_with_scope() {{ echo audio >> {str(calls)!r}; echo 'ERROR: ResolutionImpossible'; return 1; }}
set_status() {{ STATUS="$1"; }}
{shell_function('audio_dependency_failure_is_deterministic')}
{boot[start:end]}
'''
    subprocess.run(['bash', '-c', script], check=True)
    assert calls.read_text().splitlines() == ['diffq', 'audio']
    assert 'ResolutionImpossible' in (tmp_path / 'logs/audio_separator_install.log').read_text()
    assert 'retry_skipped=deterministic_resolver_failure' in (tmp_path / 'bootstrap.log').read_text()


def read_env(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)


def test_provisioning_receipts_keep_history_and_terminal_identity(tmp_path, monkeypatch):
    ids = []
    def failure(base, cache, mode, backend, **kwargs):
        ids.append(kwargs['attempt_id'])
        active = read_env(base / 'state/provisioning_attempt.env')
        assert active['STATUS'] == 'running' and active['ATTEMPT_ID'] == ids[-1]
        (base / 'state/bootstrap.env').write_text(f'STATUS=deps_failed\nSTATUS_REASON=audio_separator_install_failed\nPROVISIONING_ATTEMPT_ID={ids[-1]}\n')
        raise ValueError('runtime_provision_failed')
    monkeypatch.setattr(setup, '_bootstrap_process', failure)
    with pytest.raises(ValueError, match='runtime_provision_failed'):
        setup.bootstrap(tmp_path, tmp_path / 'models', 'component-main', 'cuda')
    failed = read_env(tmp_path / 'state/provisioning_attempt.env')
    assert failed['STATUS'] == 'failed' and failed['FINISHED_UTC'] >= failed['STARTED_UTC']
    assert failed['BOOTSTRAP_STATUS_REASON'] == 'audio_separator_install_failed'
    old = tmp_path / 'state/provisioning_attempts' / (ids[0] + '.env')
    old_bytes = old.read_bytes()
    monkeypatch.setattr(setup, '_bootstrap_process', lambda *a, **k: None)
    setup.bootstrap(tmp_path, tmp_path / 'models', 'component-main', 'cuda')
    assert read_env(tmp_path / 'state/provisioning_attempt.env')['STATUS'] == 'ok'
    assert old.read_bytes() == old_bytes
    assert len(list(old.parent.glob('*.env'))) == 2


@pytest.mark.parametrize('status,session,bootstrap_id,retained,expected,fatal', [
    ('failed', '', '', True, 'failed', True),
    ('failed', '2026-12-02T00:00:00Z', '', True, 'historical', False),
    ('failed', '', 'other', True, 'historical_identity_mismatch', False),
    ('failed', '', '', False, 'unlinked_receipt', False),
    ('running', '', '', True, 'incomplete_attempt', False),
    ('ok', '', '', True, 'provisioned_not_inference_verified', False),
    ('unknown', '', '', True, 'unknown_terminal_status', False),
    ('superseded', '', '', True, 'historical_unselected', False),
    ('missing', '', '', False, 'not_collected', False),
    ('missing_timestamp', '', '', True, 'invalid_timestamp', False),
])
def test_support_current_and_historical_provisioning(status, session, bootstrap_id, retained, expected, fatal):
    source = (ROOT / 'scripts/reaper/STEMwerk_Save_Support_Bundle.lua').read_text()
    start = source.index('local function isValidIsoUtcTimestamp(')
    end = source.index('local function collectCurrentSessionEvidence(', start)
    functions = source[start:end]
    data = {'SCHEMA': '1', 'ATTEMPT_ID': 'a' * 32, 'MODE': 'component-main', 'STATUS': status,
        'STARTED_UTC': '2026-12-01T04:00:00Z', 'FINISHED_UTC': '2026-12-01T04:01:00Z', 'EXIT_CODE': '0' if status == 'ok' else '1'}
    if status == 'missing': data = {}
    if status == 'missing_timestamp': data.update(STATUS='failed', STARTED_UTC='')
    table = '{' + ','.join('[' + json.dumps(k) + ']=' + json.dumps(v) for k, v in data.items()) + '}'
    lua = f'''
local receipt = {table}
local function trim(s) return (tostring(s):gsub("^%s+", ""):gsub("%s+$", "")) end
local function joinPath(...) return table.concat({{...}}, "/") end
local function readEnvFile(_) return receipt end
local function readFile(_) return "same receipt" end
local function fileExists(_) return {str(retained).lower()} end
{functions}
local result = classifyProvisioningAttempt("base", {json.dumps(session)}, {{PROVISIONING_ATTEMPT_ID={json.dumps(bootstrap_id)}}})
assert(result.status == {json.dumps(expected)}, result.status)
assert(result.currentFailure == {str(fatal).lower()})
'''
    p = subprocess.run(['lua', '-'], input=lua, text=True, capture_output=True)
    assert p.returncode == 0, p.stderr


def test_support_major_minor_parsing_and_qualified_cuda_exemption():
    text = (ROOT / 'scripts/reaper/STEMwerk_Save_Support_Bundle.lua').read_text()
    start = text.index('    local probeTorchVersion =')
    end = text.index('    local diagnostics =', start)
    for qualified, rocm, expected in [('true', 'false', 'yes'), ('false', 'false', 'no'), ('false', 'true', 'yes')]:
        lua = f'''
local function trim(s) return tostring(s) end
local pythonProbe = {{data={{torch="2.10.0+cu128", torchaudio="2.10.0+cu128", cuda_stack_identity="{qualified}", rocm_gfx1201_compatible="{rocm}"}}}}
{text[start:end]}
assert(probeTorchSupported == "{expected}", probeTorchSupported)
'''
        p = subprocess.run(['lua', '-'], input=lua, text=True, capture_output=True)
        assert p.returncode == 0, p.stderr


@pytest.mark.parametrize('failed,worker_status,expected_count,expected_health', [
    (True, 'not_proven', 1, 'not_proven'),
    (True, 'ok', 1, 'not_proven'),
    (False, 'not_proven', 0, 'not_proven'),
])
def test_manifest_counts_provisioning_failure_without_inventing_inference(failed, worker_status, expected_count, expected_health):
    text = (ROOT / 'scripts/reaper/STEMwerk_Save_Support_Bundle.lua').read_text()
    start = text.index('local function isValidIsoUtcTimestamp(')
    end = text.index('local function collectPersistedRunDiagnostics(', start)
    functions = text[start:end]
    lua = f'''
local receipt = {{SCHEMA="1",ATTEMPT_ID=string.rep("a",32),MODE="component-main",STATUS="{'failed' if failed else 'ok'}",EXIT_CODE="{'1' if failed else '0'}",STARTED_UTC="2026-12-01T04:00:00Z",FINISHED_UTC="2026-12-01T04:01:00Z"}}
local CURRENT_EVIDENCE_PHASES = {{}}
local function trim(s) return (tostring(s):gsub("^%s+", ""):gsub("%s+$", "")) end
local function joinPath(...) return table.concat({{...}}, "/") end
local function readEnvFile(path) if path:find("drum_separation",1,true) then return {{}} end return receipt end
local function readFile(_) return "same receipt" end
local function fileExists(path) return not path:find("drum_separation",1,true) end
local function findCurrentEvidenceRoot(...) return "" end
local function ensureDir(...) end
local function copySupportTextFile(...) return true end
local function writeFile(...) return true end
local function appendLine(lines, value) table.insert(lines, value) end
local function appendKey(lines, key, value) table.insert(lines, key .. "=" .. tostring(value)) end
local function classifyOnnxFallback(_, _, healthy) return {{runtimeHealthy=healthy}} end
{functions}
local lines = collectCurrentSessionEvidence("base","logs","cache","bundle",{{}},{{}},{{status="{worker_status}",run="",reason="fixture"}})
local out = table.concat(lines,"\\n")
assert(out:find("current_provisioning_fatal_error_count={expected_count}",1,true),out)
assert(out:find("current_fatal_error_count={expected_count}",1,true),out)
assert(out:find("final_runtime_health={expected_health}",1,true),out)
'''
    p = subprocess.run(['lua', '-'], input=lua, text=True, capture_output=True)
    assert p.returncode == 0, p.stderr


def test_normal_only_selection_never_provisions_drum(tmp_path, monkeypatch):
    base, cache = tmp_path / 'base', tmp_path / 'models'
    cache.mkdir()
    monkeypatch.setattr(setup, 'asset_status', lambda *_: 'ok')
    monkeypatch.setattr(setup, 'detected_amd', lambda: [])
    monkeypatch.setattr(setup, 'detected_cuda', lambda: [{'name': 'NVIDIA GeForce RTX 3060 Laptop GPU', 'compute_capability': '8.6'}])
    calls = []
    probes = {}
    monkeypatch.setattr(setup, 'runtime_probes', lambda *_: probes)
    monkeypatch.setattr(setup, 'verify_models', lambda *_: None)
    def bootstrap(*args, **kwargs):
        calls.append(args[2:])
        probes['main'] = {'cuda': True, 'cpu': True}
    monkeypatch.setattr(setup, 'bootstrap', bootstrap)
    monkeypatch.setattr(setup, 'ensure_drum_runtime', lambda *a, **k: pytest.fail('unselected DrumSep'))
    plan = setup.make_plan(['normal_stems'], cache, 'Linux', 'x86_64')
    assert setup.apply_selection(base, cache, plan, 'Linux', 'x86_64', 'cuda', None, lambda _: None) == {}
    assert calls == [('component-main', 'cuda')]
    assert not list(base.glob('.venv-drumsep*')) and 'drumsep' not in plan['models']


def test_bundled_wheelhouse_does_not_hide_selected_cuda_bucket(tmp_path):
    selected = tmp_path / 'cu128'; selected.mkdir()
    bundled = tmp_path / '_bundled/wheels/main'; bundled.mkdir(parents=True)
    calls = tmp_path / 'calls'; fake = tmp_path / 'python'
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> ' + str(calls) + '\n'); fake.chmod(0o755)
    helper = tmp_path / '_internal/stemwerk_wheel_cache.py'; helper.parent.mkdir(); helper.touch()
    code = '\n'.join(shell_function(n) for n in ('bundled_main_wheelhouse_dir',
        'stemwerk_wheelcache_dir', 'wheelcache_pip_available', 'pip_install_with_scope'))
    script = f'''set -eu
SCRIPT_DIR={str(tmp_path)!r}
BUNDLED_PAYLOAD_DIR={str(tmp_path / '_bundled')!r}
STEMWERK_ACTIVE_MAIN_TORCH_CACHE={str(selected)!r}
STEMWERK_WHEEL_CACHE_DIR={str(tmp_path / 'cache')!r}
BACKEND=cuda
COMPONENT_BACKEND=cuda
{code}
pip_install_with_scope main {str(fake)!r} -c exact-cuda-constraints audio-separator==0.23.0
'''
    subprocess.run(['bash', '-c', script], check=True)
    args = calls.read_text()
    assert f'--find-links {selected}' in args and f'--find-links {bundled}' in args
    assert '--index-url' not in args


def test_model_only_component_failure_has_provisioning_provenance(tmp_path, monkeypatch):
    base, cache = tmp_path / 'base', tmp_path / 'models'; cache.mkdir()
    monkeypatch.setattr(setup, 'asset_status', lambda *_: 'missing')
    monkeypatch.setattr(setup, 'runtime_probes', lambda *_: {})
    monkeypatch.setattr(setup, 'detected_amd', lambda: [])
    monkeypatch.setattr(setup, 'detected_cuda', lambda: [])
    def fail(*args): raise ValueError('model_integrity_failed')
    monkeypatch.setattr(setup, 'verify_models', fail)
    monkeypatch.setattr(setup, 'bootstrap', lambda *a, **k: pytest.fail('must not bootstrap after model failure'))
    plan = setup.make_plan(['normal_stems'], cache, 'Linux', 'x86_64')
    assert setup.apply_selection(base, cache, plan, 'Linux', 'x86_64', 'cpu', None, lambda _: None) == {'normal_stems': 'model_integrity_failed'}
    receipt = read_env(base / 'state/provisioning_latest_normal_stems.env')
    assert receipt['STATUS'] == 'failed' and receipt['STATUS_REASON'] == 'model_integrity_failed'
    assert receipt['MODE'] == 'component-apply'


def test_verify_only_bootstrap_does_not_publish_provisioning_attempt(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, '_bootstrap_process', lambda *a, **k: 'ok')
    assert setup.bootstrap(tmp_path, tmp_path / 'models', 'drumsep-verify-only', 'cpu') == 'ok'
    assert not (tmp_path / 'state').exists()


@pytest.mark.parametrize('selected_bucket,expected', [('cu128', True), ('cpu', False), ('rocm7.0', False), (None, False)])
def test_real_local_resolver_requires_exact_selected_cuda_wheel(tmp_path, selected_bucket, expected):
    # pip download against synthetic wheels only: no index, installation, torch import or model load.
    import zipfile
    from tests.test_stage_i3_modular_provisioning import _build_wheel
    pypi = tmp_path / 'pypi'; pypi.mkdir()
    audio = _build_wheel(pypi, 'audio-separator', '0.23.0', 'py3', 'none', 'any')
    with zipfile.ZipFile(audio) as z:
        files = {name: z.read(name) for name in z.namelist()}
    metadata = next(name for name in files if name.endswith('/METADATA'))
    files[metadata] += b'Requires-Dist: torch\n'
    with zipfile.ZipFile(audio, 'w') as z:
        for name, value in files.items(): z.writestr(name, value)
    for bucket, ver in [('cu128', '2.10.0+cu128'), ('cpu', '2.10.0+cpu'), ('rocm7.0', '2.10.0+rocm7.0')]:
        _build_wheel(tmp_path / bucket, 'torch', ver, 'py3', 'none', 'any')
    _build_wheel(pypi, 'torch', '2.10.0', 'py3', 'none', 'any')
    constraints = tmp_path / 'constraints'; constraints.write_text('torch==2.10.0+cu128\n')
    args = [sys.executable, '-B', '-m', 'pip', 'download', '--no-index', '--no-cache-dir', '--only-binary=:all:',
            '--find-links', str(pypi), '-c', str(constraints), '--dest', str(tmp_path / 'result')]
    if selected_bucket: args += ['--find-links', str(tmp_path / selected_bucket)]
    p = subprocess.run([*args, 'audio-separator==0.23.0'], capture_output=True, text=True,
        env={**os.environ, 'PIP_CONFIG_FILE': os.devnull, 'PIP_DISABLE_PIP_VERSION_CHECK': '1'})
    assert (p.returncode == 0) == expected, p.stdout + p.stderr
    if expected:
        assert len(list((tmp_path / 'result').glob('torch-2.10.0+cu128-*.whl'))) == 1
    else:
        assert 'torch' in p.stdout + p.stderr


def test_strict_probe_reports_device_failure_without_false_version_error(tmp_path, monkeypatch, capsys):
    from types import ModuleType
    boot = (ROOT / 'scripts/reaper/STEMwerk_Bootstrap_Linux.sh').read_text()
    start = boot.index("  RUNTIME_VERIFY_PROBE=$(")
    start = boot.index("\n", start) + 1
    end = boot.index('\nPY\n', start)
    code = boot[start:end]
    names = ('numpy', 'numba', 'audio_separator', 'beartype', 'diffq', 'einops', 'julius', 'librosa',
        'llvmlite', 'ml_collections', 'onnx', 'onnx2torch', 'pydub', 'requests', 'resampy',
        'rotary_embedding_torch', 'samplerate', 'scipy', 'six', 'tqdm', 'yaml', 'onnxruntime', 'stemwerk_core', 'torchaudio')
    for name in names:
        m = ModuleType(name); m.__version__ = '1.26.4'; monkeypatch.setitem(sys.modules, name, m)
    torch = ModuleType('torch'); torch.__version__ = '2.10.0+cu128'
    torch.version = SimpleNamespace(hip=None, cuda='12.8')
    torch.cuda = SimpleNamespace(is_available=lambda: True, device_count=lambda: 1, get_device_name=lambda _: 'Unqualified GPU')
    monkeypatch.setitem(sys.modules, 'torch', torch)
    policy = ModuleType('stemwerk_component_setup')
    policy.cuda_stack_available = lambda *, require_device=True: not require_device
    policy.cuda_runtime_available = lambda *, require_device=True: not require_device
    monkeypatch.setitem(sys.modules, 'stemwerk_component_setup', policy)
    monkeypatch.setenv('STEMWERK_BACKEND', 'cuda'); monkeypatch.setenv('STEMWERK_SETUP_INTERNAL', str(tmp_path))
    with pytest.raises(SystemExit) as exc: exec(compile(code, '<strict-probe>', 'exec'), {})
    assert exc.value.code == 1
    output = capsys.readouterr().out
    assert 'cuda_runtime_device_unverified' in output
    assert 'torch_too_new_for_demucs' not in output and 'cuda_component_dependencies_incomplete' not in output


def test_unselected_component_failure_is_retained_as_history(tmp_path):
    failed = setup.new_provisioning_attempt(tmp_path, 'component-apply', 'cpu', 'drum_separation')
    failed.update(STATUS='failed', FINISHED_UTC=failed['STARTED_UTC'], EXIT_CODE=1)
    setup.write_provisioning_attempt(tmp_path, failed)
    history = tmp_path / 'state/provisioning_attempts' / (failed['ATTEMPT_ID'] + '.env')
    saved = history.read_bytes()
    main = setup.new_provisioning_attempt(tmp_path, 'component-apply', 'cuda', 'normal_stems')
    main.update(STATUS='ok', FINISHED_UTC=main['STARTED_UTC'], EXIT_CODE=0)
    setup.write_provisioning_attempt(tmp_path, main)
    setup.supersede_unselected_attempts(tmp_path, {'normal_stems'}, 'cuda')
    retired = read_env(tmp_path / 'state/provisioning_latest_drum_separation.env')
    assert retired['STATUS'] == 'superseded' and retired['SUPERSEDES_ATTEMPT_ID'] == failed['ATTEMPT_ID']
    assert history.read_bytes() == saved
    assert read_env(tmp_path / 'state/provisioning_attempt.env')['ATTEMPT_ID'] == main['ATTEMPT_ID']
