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
