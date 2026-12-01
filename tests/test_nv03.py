"""NV-03 source-only regressions; no managed runtime or physical GPU use."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tests.test_nv02 import fake_cuda
from tests.test_nv_cuda_setup import ROOT, INTERNAL
import stemwerk_component_setup as setup


@pytest.mark.parametrize('defect', [None, 'missing_uuid', 'invalid_uuid', 'zero_uuid',
    'duplicate_uuid', 'zero_memory', 'negative_memory', 'empty_arches', 'wrong_major',
    'newer_minor', 'ptx_only', 'adapter', 'capability', 'hip', 'cuda', 'init_failure'])
def test_canonical_cuda_qualification_without_downstream_dependencies(monkeypatch, defect):
    fake_cuda(monkeypatch)
    torch = sys.modules['torch']
    props = torch.cuda.get_device_properties(0)
    arches = ['sm_86']
    if defect == 'missing_uuid': del props.uuid
    if defect == 'invalid_uuid': props.uuid = 'not-a-uuid'
    if defect == 'zero_uuid': props.uuid = 'GPU-00000000-0000-0000-0000-000000000000'
    if defect == 'zero_memory': props.total_memory = 0
    if defect == 'negative_memory': props.total_memory = -1
    if defect == 'empty_arches': arches = []
    if defect == 'wrong_major': arches = ['sm_75']
    if defect == 'newer_minor': arches = ['sm_89']
    if defect == 'ptx_only': arches = ['compute_86']
    if defect == 'adapter': props.name = 'Other GPU'
    if defect == 'capability': props.minor = 9
    if defect == 'hip': torch.version.hip = '7.0'
    if defect == 'cuda': torch.version.cuda = '12.6'
    if defect == 'init_failure':
        def fail(): raise RuntimeError('driver unavailable')
        torch.cuda.init = fail
    torch.cuda.device_count = lambda: 2 if defect == 'duplicate_uuid' else 1
    torch.cuda.get_device_properties = lambda _: copy.copy(props)
    torch.cuda.get_arch_list = lambda: arches
    assert setup.cuda_stack_available() == (defect is None)
    assert setup.cuda_stack_available(require_device=False) == (defect not in {'hip', 'cuda'})
    assert not setup.cuda_runtime_available()


def test_canonical_discovery_qualifies_visible_adapter_not_only_ordinal_zero(monkeypatch):
    fake_cuda(monkeypatch)
    torch = sys.modules['torch']
    good = torch.cuda.get_device_properties(0)
    bad = SimpleNamespace(**{**vars(good), 'uuid': '', 'name': 'Other GPU'})
    torch.cuda.device_count = lambda: 2
    torch.cuda.get_device_properties = lambda i: [bad, good][i]
    torch.cuda.get_arch_list = lambda: ['sm_80']  # Same major, older minor is compatible.
    assert setup.cuda_stack_available()
