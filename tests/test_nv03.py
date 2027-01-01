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
    if defect == 'adapter': props.name = 'NVIDIA A100 MIG 1g.5gb'
    if defect == 'capability': props.major, props.minor = 6, 1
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


SOURCE_KEYS = ('SOURCE_SHA256', 'SETUP_SOURCE_SHA256', 'POLICY_SOURCE_SHA256',
               'WHEEL_CACHE_SOURCE_SHA256', 'DEVICES_SOURCE_SHA256')


def receipt_fixture(**changes):
    return {**dict.fromkeys(SOURCE_KEYS, 'b' * 64), 'SCHEMA': '1', 'ATTEMPT_ID': 'a' * 32,
        'COMPONENT': 'normal_stems', 'MODE': 'component-apply', 'BACKEND': 'cuda',
        'STARTED_UTC': '2026-12-01T04:00:00Z', 'FINISHED_UTC': '2026-12-01T04:01:00Z',
        'STATUS': 'ok', 'STATUS_REASON': 'component_verified', 'EXIT_CODE': '0',
        'LOG_NAME': 'components.log', 'LOG_START_BYTES': '0', 'LOG_END_BYTES': '100', **changes}


def lua_table(value):
    if isinstance(value, dict):
        return '{' + ','.join('[' + json.dumps(k) + ']=' + lua_table(v) for k, v in value.items()) + '}'
    if isinstance(value, bool): return str(value).lower()
    return json.dumps(value)


def run_receipt_lua(tmp_path, receipt, *, linked=(), runtime_state=None, component=None,
                    session='', expected=None, fatal=False, tail='', collect=False, prepare=None,
                    sources=None):
    base = tmp_path / 'runtime'
    history = base / 'state/provisioning_attempts'
    history.mkdir(parents=True, exist_ok=True)
    log = base / 'logs/components.log'
    log.parent.mkdir(exist_ok=True)
    log.write_bytes(b'x' * 200)
    def write(path, data):
        path.write_text(''.join(f'{k}={v}\n' for k, v in data.items()))
    pointer = base / 'state' / (f'provisioning_latest_{component}.env' if component else 'provisioning_attempt.env')
    if receipt is not None:
        write(pointer, receipt)
        write(history / (receipt['ATTEMPT_ID'] + '.env'), receipt)
    for data in linked: write(history / (data['ATTEMPT_ID'] + '.env'), data)
    if prepare: prepare(base)
    source = (ROOT / 'scripts/reaper/STEMwerk_Save_Support_Bundle.lua').read_text()
    start = source.index('local function isValidIsoUtcTimestamp(')
    end = source.index('local function collectPersistedRunDiagnostics(' if collect else 'local function collectCurrentSessionEvidence(', start)
    functions = source[start:end]
    script = r'''
local OS = 'Linux'
local function trim(s) return (tostring(s or ''):gsub('^%s+', ''):gsub('%s+$', '')) end
local function normalizePath(s) return s end
local function joinPath(...) return table.concat({...}, '/') end
local function fileExists(p) local f=io.open(p,'rb'); if f then f:close(); return true end return false end
local function fileSizeBytes(p) local f=io.open(p,'rb'); if not f then return nil end local n=f:seek('end'); f:close(); return n end
local function execCommand(cmd,args)
    local function quote(s) return "'" .. s:gsub("'", "'\\''") .. "'" end
    local a={quote(cmd)}; for _,v in ipairs(args) do a[#a+1]=quote(v) end
    local f=io.popen(table.concat(a,' ') .. ' 2>/dev/null'); local out=f:read('*a'); local ok=f:close()
    return ok and 0 or 1,out
end
local function readEnvFile(p)
    local out={}; local f=io.open(p,'rb'); if not f then return out end
    for line in f:lines() do local k,v=line:match('^([^=]+)=(.*)$'); if k then out[k]=v end end f:close(); return out
end
local function readFile(p) local f=io.open(p,'rb'); if not f then return nil end local out=f:read('*a'); f:close(); return out end
local CURRENT_EVIDENCE_PHASES = {}
local function findCurrentEvidenceRoot(...) return '' end
local function ensureDir(...) end
local function copySupportTextFile(...) return true,'full' end
local function writeFile(...) return true end
local function enumerateFiles(...) return {} end
local function appendLine(lines, value) table.insert(lines, value) end
local function appendKey(lines, key, value) table.insert(lines, key .. '=' .. tostring(value)) end
local function classifyOnnxFallback(_, _, healthy) return {runtimeHealthy=healthy} end
'''
    # Actual file writers and truncation implementation, in a disposable bundle.
    bundle = tmp_path / 'bundle'
    bundle.mkdir(exist_ok=True)
    (bundle / 'provisioning_attempts').mkdir(exist_ok=True)
    script += '\nlocal PROVISIONING\nlocal INSTALL = {scriptsDir=' + json.dumps(str(ROOT / 'scripts/reaper')) + '}\n'
    script += "local function sanitizeTextContent(s) return s end\nlocal function stripTrailingSep(s) return s end\n"
    script += source[source.index('local function writeFile('):source.index('local function fileSizeBytes(')]
    script += source[source.index('local function copySupportTextFile('):source.index('local function appendLine(', source.index('local function copySupportTextFile('))]
    script += functions
    script += '\nlocal base=' + json.dumps(str(base))
    script += '\nlocal bundle=' + json.dumps(str(bundle)) + '\n'
    script += '\nlocal context={runtimeBase=base,sources=' + lua_table(sources or dict.fromkeys(SOURCE_KEYS, 'b' * 64)) + ',now="2026-12-01T23:59:59Z",safeFile=PROVISIONING.safeFile}\n'
    # Collection uses a single source-hashing context; replace only for synthetic receipts.
    script += 'PROVISIONING.context=function(_) return context end\n' if collect else ''
    script += 'local runtimeState=' + lua_table(runtime_state or {}) + '\n'
    script += 'local result=classifyProvisioningAttempt(base,' + json.dumps(session) + ',runtimeState,' + (json.dumps(component) if component else 'nil') + ',context)\n'
    if expected:
        script += f'assert(result.status == {json.dumps(expected)}, result.status)\nassert(result.currentFailure == {str(fatal).lower()})\n'
    script += tail
    p = subprocess.run(['lua', '-'], input=script, text=True, capture_output=True)
    assert p.returncode == 0, p.stderr + p.stdout
    return p.stdout


@pytest.mark.parametrize('changes,expected', [
    ({}, 'provisioned_not_inference_verified'),
    ({'COMPONENT': 'drum_separation'}, 'component_identity_mismatch'),
    ({'SOURCE_SHA256': 'bogus'}, 'historical_source_mismatch'),
    ({'SETUP_SOURCE_SHA256': ''}, 'historical_source_mismatch'),
    ({'CHILD_ATTEMPT_ID': 'c' * 32}, 'missing_or_invalid_referenced_attempt'),
    ({'CHILD_ATTEMPT_ID': '../../escape'}, 'invalid_attempt_reference'),
    ({'CHILD_ATTEMPT_ID': 'a' * 32}, 'cyclic_attempt_chain'),
    ({'LOG_START_BYTES': '-1'}, 'invalid_log_bounds'),
    ({'LOG_START_BYTES': '101'}, 'invalid_log_bounds'),
    ({'LOG_END_BYTES': '201'}, 'unavailable_log_bounds'),
    ({'LOG_END_BYTES': 'NaN'}, 'invalid_log_bounds'),
    ({'LOG_NAME': '../secret'}, 'invalid_log_bounds'),
    ({'STARTED_UTC': '2026-02-30T00:00:00Z'}, 'invalid_timestamp'),
    ({'FINISHED_UTC': '2027-01-01T00:00:00Z'}, 'invalid_terminal_timestamp'),
    ({'FINISHED_UTC': '2026-12-01T03:00:00Z'}, 'invalid_terminal_timestamp'),
    ({'EXIT_CODE': '1'}, 'conflicting_terminal_status'),
    ({'STATUS': 'failed', 'EXIT_CODE': '0'}, 'conflicting_terminal_status'),
    ({'BOOTSTRAP_STATUS': 'deps_failed'}, 'conflicting_bootstrap_status'),
    ({'STATUS_REASON': ''}, 'missing_terminal_reason'),
    ({'CHILD_ATTEMPT_IDS': 'c' * 32 + ','}, 'invalid_attempt_reference'),
])
def test_apply_receipt_provenance(tmp_path, changes, expected):
    run_receipt_lua(tmp_path, receipt_fixture(**changes), component='normal_stems', expected=expected)


def attempt_pair():
    parent = receipt_fixture(CHILD_ATTEMPT_ID='c' * 32, CHILD_ATTEMPT_IDS='c' * 32)
    child = receipt_fixture(ATTEMPT_ID='c' * 32, MODE='component-main', PARENT_ATTEMPT_ID='a' * 32,
        BOOTSTRAP_STATUS='ok', BOOTSTRAP_STATUS_REASON='')
    state = {'PROVISIONING_ATTEMPT_ID': child['ATTEMPT_ID'], 'STATUS': 'ok', 'STATUS_REASON': ''}
    return parent, child, state


@pytest.mark.parametrize('defect,expected', [
    (None, 'provisioned_not_inference_verified'),
    ('bootstrap_identity', 'historical_identity_mismatch'),
    ('missing_bootstrap', 'missing_bootstrap_identity'),
    ('bootstrap_status', 'conflicting_bootstrap_status'),
    ('parent_identity', 'invalid_parent_child_relationship'),
    ('child_component', 'referenced_identity_mismatch'),
    ('child_backend', 'invalid_parent_child_relationship'),
    ('child_start', 'invalid_child_timestamps'),
    ('child_end', 'invalid_child_log_bounds'),
    ('child_failed', 'conflicting_child_status'),
    ('missing_parent', 'missing_or_invalid_referenced_attempt'),
])
def test_apply_bootstrap_chain(tmp_path, defect, expected):
    parent, child, state = attempt_pair()
    if defect == 'bootstrap_identity': state['PROVISIONING_ATTEMPT_ID'] = 'd' * 32
    if defect == 'missing_bootstrap': state = {}
    if defect == 'bootstrap_status': state['STATUS'] = 'deps_failed'
    if defect == 'parent_identity': child['PARENT_ATTEMPT_ID'] = 'd' * 32
    if defect == 'child_component': child['COMPONENT'] = 'drum_separation'
    if defect == 'child_backend': child['BACKEND'] = 'cpu'
    if defect == 'child_start': child['STARTED_UTC'] = '2026-12-01T03:59:59Z'
    if defect == 'child_end': child['LOG_END_BYTES'] = '101'
    if defect == 'child_failed':
        child.update(STATUS='failed', EXIT_CODE='1', BOOTSTRAP_STATUS='deps_failed')
        state['STATUS'] = 'deps_failed'
    if defect == 'missing_parent':
        child['PARENT_ATTEMPT_ID'] = 'd' * 32
        run_receipt_lua(tmp_path, child, runtime_state=state, expected=expected)
        return
    run_receipt_lua(tmp_path, parent, linked=[child], runtime_state=state, expected=expected)


@pytest.mark.parametrize('target', ['state', 'history', 'receipt', 'log'])
def test_receipt_paths_reject_symlink_escape(tmp_path, target):
    def prepare(base):
        if target == 'state': path = base / 'state'
        elif target == 'history': path = base / 'state/provisioning_attempts'
        elif target == 'receipt': path = base / 'state/provisioning_attempts' / ('a' * 32 + '.env')
        else: path = base / 'logs/components.log'
        moved = tmp_path / 'protected'
        path.rename(moved)
        path.symlink_to(moved, target_is_directory=moved.is_dir())
    run_receipt_lua(tmp_path, receipt_fixture(), prepare=prepare,
        expected={'state': 'missing_or_unsafe_receipt', 'history': 'unlinked_receipt',
                  'receipt': 'unlinked_receipt', 'log': 'unavailable_log_bounds'}[target])


def test_producer_records_reciprocal_children_and_previous_attempts(tmp_path, monkeypatch):
    # Simulate the bootstrap subprocess only. Exercise the actual receipt writer.
    previous = setup.new_provisioning_attempt(tmp_path, 'component-apply', 'cuda', 'normal_stems')
    previous.update(STATUS='failed', EXIT_CODE=1, STATUS_REASON='old_failure',
        FINISHED_UTC=previous['STARTED_UTC'], LOG_END_BYTES=0)
    setup.write_provisioning_attempt(tmp_path, previous)
    parent = setup.new_provisioning_attempt(tmp_path, 'component-apply', 'cuda', 'normal_stems')
    assert parent['PREVIOUS_ATTEMPT_ID'] == previous['ATTEMPT_ID']
    setup.write_provisioning_attempt(tmp_path, parent)
    def process(base, cache, mode, backend, **kw):
        (base / 'state/bootstrap.env').write_text(
            f"PROVISIONING_ATTEMPT_ID={kw['attempt_id']}\nSTATUS=ok\n")
    monkeypatch.setattr(setup, '_bootstrap_process', process)
    setup.bootstrap(tmp_path, tmp_path / 'models', 'component-main', 'cuda')
    child = setup.read_attempt(tmp_path / 'state/provisioning_attempt.env')
    retained = setup.read_attempt(tmp_path / 'state/provisioning_attempts' / (parent['ATTEMPT_ID'] + '.env'))
    assert child['PARENT_ATTEMPT_ID'] == parent['ATTEMPT_ID']
    assert retained['CHILD_ATTEMPT_IDS'] == child['ATTEMPT_ID']
    assert child['BOOTSTRAP_STATUS'] == 'ok'
    import hashlib
    assert child['SETUP_SOURCE_SHA256'] == hashlib.sha256(Path(setup.__file__).read_bytes()).hexdigest()
    assert all(len(child[key]) == 64 for key in SOURCE_KEYS)


def test_producer_does_not_attach_stale_terminal_receipt_as_parent(tmp_path, monkeypatch):
    previous = setup.new_provisioning_attempt(tmp_path, 'component-apply', 'cpu', 'normal_stems')
    previous.update(STATUS='failed')
    setup.write_provisioning_attempt(tmp_path, previous)
    monkeypatch.setattr(setup, '_bootstrap_process', lambda *a, **k: None)
    setup.bootstrap(tmp_path, tmp_path / 'models', 'component-main', 'cpu')
    assert 'PARENT_ATTEMPT_ID' not in setup.read_attempt(tmp_path / 'state/provisioning_attempt.env')


def test_producer_keeps_all_drum_bootstrap_children(tmp_path, monkeypatch):
    parent = setup.new_provisioning_attempt(tmp_path, 'component-apply', 'rocm', 'drum_separation')
    setup.write_provisioning_attempt(tmp_path, parent)
    monkeypatch.setattr(setup, '_bootstrap_process', lambda *a, **k: None)
    setup.bootstrap(tmp_path, tmp_path / 'models', 'drumsep-rocm-runtime', 'rocm')
    first = setup.read_attempt(tmp_path / 'state/provisioning_attempt.env')
    # A second bootstrap belongs to the same parent while its first child is latest.
    setup.bootstrap(tmp_path, tmp_path / 'models', 'drumsep-runtime', 'cpu')
    second = setup.read_attempt(tmp_path / 'state/provisioning_attempt.env')
    retained = setup.read_attempt(tmp_path / 'state/provisioning_attempts' / (parent['ATTEMPT_ID'] + '.env'))
    assert retained['CHILD_ATTEMPT_IDS'].split(',') == [first['ATTEMPT_ID'], second['ATTEMPT_ID']]


def collect_history(tmp_path, receipt, *, linked=(), prepare=None, extra=''):
    tail = '''
local roots={{name='provisioning_attempt',verdict=result}}
local copied, summary={},{}
''' + extra + '''
PROVISIONING.collect(context,roots,bundle,copied,summary)
'''
    run_receipt_lua(tmp_path, receipt, linked=linked, prepare=prepare, tail=tail)
    bundle = tmp_path / 'bundle'
    return bundle, (bundle / 'provisioning_history.env').read_text()


def test_export_reconstructs_child_previous_and_superseded_attempts(tmp_path):
    parent, child, _ = attempt_pair()
    previous = receipt_fixture(ATTEMPT_ID='d' * 32, STATUS='failed', EXIT_CODE='1',
        FINISHED_UTC=parent['STARTED_UTC'])
    parent['PREVIOUS_ATTEMPT_ID'] = previous['ATTEMPT_ID']
    retired = receipt_fixture(ATTEMPT_ID='e' * 32, MODE='component-deselected', STATUS='superseded',
        SUPERSEDES_ATTEMPT_ID=parent['ATTEMPT_ID'], PREVIOUS_ATTEMPT_ID=parent['ATTEMPT_ID'],
        STARTED_UTC=parent['FINISHED_UTC'], FINISHED_UTC=parent['FINISHED_UTC'])
    bundle, manifest = collect_history(tmp_path, retired, linked=[parent, child, previous])
    assert 'receipt_chain_complete=yes' in manifest
    assert 'receipt_attempts_exported=4' in manifest
    assert 'inference_verified=no' in manifest
    for data in [retired, parent, child, previous]:
        exported = bundle / 'provisioning_attempts' / (data['ATTEMPT_ID'] + '.env')
        original = tmp_path / 'runtime/state/provisioning_attempts' / exported.name
        assert exported.read_bytes() == original.read_bytes()
    assert ':CHILD_ATTEMPT_ID:' + child['ATTEMPT_ID'] in manifest
    assert ':SUPERSEDES_ATTEMPT_ID:' + parent['ATTEMPT_ID'] in manifest
    assert 'historical_reference' in manifest


@pytest.mark.parametrize('reference', ['c' * 32, '../secret', 'a' * 32 + '/escape'])
def test_export_discloses_missing_and_invalid_references(tmp_path, reference):
    bundle, manifest = collect_history(tmp_path, receipt_fixture(CHILD_ATTEMPT_ID=reference))
    assert 'receipt_chain_complete=no' in manifest
    assert 'omission.' in manifest
    assert len(list((bundle / 'provisioning_attempts').glob('*.env'))) == 1


def test_export_deduplicates_roots_and_follows_multiple_children(tmp_path):
    parent, child, _ = attempt_pair()
    child.update(MODE='drumsep-rocm-runtime', COMPONENT='drum_separation', BACKEND='rocm')
    parent.update(COMPONENT='drum_separation', BACKEND='rocm')
    second = {**child, 'ATTEMPT_ID': 'd' * 32, 'MODE': 'drumsep-runtime', 'BACKEND': 'cpu'}
    parent.update(CHILD_ATTEMPT_IDS=child['ATTEMPT_ID'] + ',' + second['ATTEMPT_ID'], CHILD_ATTEMPT_ID=second['ATTEMPT_ID'])
    _, manifest = collect_history(tmp_path, parent, linked=[child, second],
        extra="roots[#roots+1]={name='provisioning_latest_drum_separation',verdict=result}")
    assert 'receipt_chain_complete=yes' in manifest
    assert 'receipt_attempts_exported=3' in manifest


@pytest.mark.parametrize('kind', ['attempts', 'depth', 'bytes', 'edges'])
def test_export_discloses_collection_limits(tmp_path, kind):
    records = [receipt_fixture(ATTEMPT_ID=f'{i:032x}') for i in range(1, 5)]
    for before, after in zip(records, records[1:]): before['PREVIOUS_ATTEMPT_ID'] = after['ATTEMPT_ID']
    extra = {'attempts': 'PROVISIONING.maxAttempts=2', 'depth': 'PROVISIONING.maxDepth=1',
        'edges': 'PROVISIONING.maxEdges=1', 'bytes': 'PROVISIONING.maxTotalBytes=100'}[kind]
    _, manifest = collect_history(tmp_path, records[0], linked=records[1:], extra=extra)
    assert 'receipt_chain_complete=no' in manifest
    assert 'omission.' in manifest


def test_export_preserves_conflicting_pointer_and_retained_receipt(tmp_path):
    def prepare(base):
        retained = base / 'state/provisioning_attempts' / ('a' * 32 + '.env')
        retained.write_text(retained.read_text().replace('STATUS=ok', 'STATUS=failed'))
    bundle, manifest = collect_history(tmp_path, receipt_fixture(), prepare=prepare)
    assert 'receipt_chain_complete=no' in manifest
    assert 'omission.pointer_conflict_or_missing_history' in manifest
    assert b'STATUS=ok' in (bundle / 'provisioning_attempt.env').read_bytes()
    assert b'STATUS=failed' in (bundle / 'provisioning_attempts' / ('a' * 32 + '.env')).read_bytes()


def test_export_reports_log_truncation_with_original_byte_bounds(tmp_path):
    def prepare(base): (base / 'logs/components.log').write_bytes(b'x' * (2 * 1024 * 1024))
    bundle, manifest = collect_history(tmp_path, receipt_fixture(), prepare=prepare)
    assert 'log.components.log.original_bytes=2097152' in manifest
    assert 'log.components.log.copy_mode=truncated' in manifest
    assert 'log_content_complete=no' in manifest
    assert 'receipt_chain_complete=yes' in manifest
    data = (bundle / 'provisioning_components.log').read_text()
    assert 'File truncated' in data and 'Original size: 2097152 bytes' in data


def test_export_refuses_symlinked_reference(tmp_path):
    parent, child, _ = attempt_pair()
    def prepare(base):
        path = base / 'state/provisioning_attempts' / (child['ATTEMPT_ID'] + '.env')
        moved = tmp_path / 'protected.env'; path.rename(moved); path.symlink_to(moved)
    bundle, manifest = collect_history(tmp_path, parent, linked=[child], prepare=prepare)
    assert 'receipt_chain_complete=no' in manifest
    assert not (bundle / 'provisioning_attempts' / (child['ATTEMPT_ID'] + '.env')).exists()


def test_component_verification_failure_after_successful_bootstrap_remains_fatal(tmp_path):
    parent, child, state = attempt_pair()
    parent.update(STATUS='failed', EXIT_CODE='1', STATUS_REASON='verification_failed')
    run_receipt_lua(tmp_path, parent, linked=[child], runtime_state=state, expected='failed', fatal=True)


@pytest.mark.parametrize('changes,expected', [
    ({'SOURCE_SHA256': 'wrong'}, 'historical_source_mismatch'),
    ({'EXIT_CODE': '1'}, 'conflicting_terminal_status'),
    ({'STATUS': 'running'}, 'incomplete_parent_attempt'),
])
def test_direct_child_verdict_requires_consistent_parent(tmp_path, changes, expected):
    parent, child, state = attempt_pair()
    parent.update(changes)
    run_receipt_lua(tmp_path, child, linked=[parent], runtime_state=state, expected=expected)


def test_real_source_hash_context_matches_producer(tmp_path):
    actual = setup.new_provisioning_attempt(tmp_path / 'producer', 'component-apply', 'cpu', 'normal_stems')
    sources = {key: actual[key] for key in SOURCE_KEYS}
    tail = '''
local actual=PROVISIONING.context(base)
for key,hash in pairs(context.sources) do assert(actual.sources[key] == hash,key) end
'''
    run_receipt_lua(tmp_path / 'check', receipt_fixture(), tail=tail, sources=sources)


def test_generated_apply_receipt_passes_full_classifier(tmp_path, monkeypatch):
    base, cache = tmp_path / 'producer', tmp_path / 'models'
    cache.mkdir()
    monkeypatch.setattr(setup, 'asset_status', lambda *_: 'ok')
    monkeypatch.setattr(setup, 'detected_amd', lambda: [])
    monkeypatch.setattr(setup, 'detected_cuda', lambda: [])
    monkeypatch.setattr(setup, 'verify_models', lambda *_: None)
    probes = {}
    monkeypatch.setattr(setup, 'runtime_probes', lambda *_: probes)
    def process(base, cache, mode, backend, **kw):
        (base / 'state/bootstrap.env').write_text(
            f"PROVISIONING_ATTEMPT_ID={kw['attempt_id']}\nSTATUS=ok\n")
        probes['main'] = {'cpu': True}
    monkeypatch.setattr(setup, '_bootstrap_process', process)
    plan = setup.make_plan(['normal_stems'], cache, 'Linux', 'x86_64')
    assert setup.apply_selection(base, cache, plan, 'Linux', 'x86_64', 'cpu', None, lambda _: None) == {}
    parent = setup.read_attempt(base / 'state/provisioning_attempt.env')
    assert parent['CHILD_ATTEMPT_ID'] in parent['CHILD_ATTEMPT_IDS']
    child = setup.read_attempt(base / 'state/provisioning_attempts' / (parent['CHILD_ATTEMPT_ID'] + '.env'))
    state = setup.read_attempt(base / 'state/bootstrap.env')
    run_receipt_lua(tmp_path / 'check', parent, linked=[child], runtime_state=state,
        sources={key: parent[key] for key in SOURCE_KEYS}, expected='provisioned_not_inference_verified')
