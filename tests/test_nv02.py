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
