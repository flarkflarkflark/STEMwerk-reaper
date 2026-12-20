"""DS-05 regression coverage for the fourth review's findings (DS04-R01..R04)."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.ds03_support import ROOT, shell_function
from tests.test_ds02_remediation import _make_fake_pip_and_python_env, _make_wheel, _promote

INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup  # noqa: E402
import stemwerk_wheel_cache as wc  # noqa: E402

TERMINAL = "model_integrity_failed"


# ---------------------------------------------------------------------------
# DS04-R01: one authoritative component decision over every verification
# ---------------------------------------------------------------------------

def _apply(tmp_path, backend, venvs, verdicts, *, verify_only, cpu_aux=None, repair_ok=True):
    """Run production Apply with controlled verifier verdicts; return persisted outcomes.

    ``verdicts`` maps (verify backend, source) to a reason or "ok"; ``cpu_aux``
    is the auxiliary CPU verdict a ROCm source returns when asked to verify CPU.
    """
    base = tmp_path / "runtime"
    cache = base / "models"
    cache.mkdir(parents=True)
    (base / "state").mkdir()
    for source in venvs:
        python = setup.drum_python(base, source)
        python.parent.mkdir(parents=True)
        python.touch()
        prefix = "DRUMSEP_" if source == "cpu" else "DRUMSEP_ROCM_"
        setup.drum_marker_path(base, source).write_text(
            f"STATUS=ok\n{prefix}MODEL_STATUS=ok\n{prefix}PYTHON={python}\n")
    main = base / ".venv/bin/python"
    main.parent.mkdir(parents=True)
    main.write_text("Normal Stems sentinel")
    setup.save_state(base, {"schema": 1, "selected": ["normal_stems", "drum_separation"],
                            "owned": [], "ambiguous": []})
    events, calls = [], []

    def bootstrap(_base, _cache, mode, target, *, drum_source=None, verify_cpu=False, **kwargs):
        calls.append([mode, target, drum_source, verify_cpu])
        if mode in {"drumsep-runtime", "drumsep-rocm-runtime"}:
            if not repair_ok:
                raise ValueError("runtime_provision_failed")
            return None
        if mode != "drumsep-verify-only":
            raise AssertionError(f"unexpected mutation: {mode}")
        reason = verdicts.get((target, drum_source), "ok")
        if reason != "ok":
            raise ValueError(reason)
        return (cpu_aux or "ok") if verify_cpu else None

    replacements = {
        "detected_cuda": [],
        "detected_amd": [{"name": "simulated AMD adapter"}] if backend == "rocm" else [],
        "is_rocm_qualified_adapter": backend == "rocm",
        "asset_status": "ok",
        "drum_identity": "9" * 64,
        "runtime_probes": {"main": {"cpu": True, "rocm": True},
                           "drum_sources": {"cpu": {"cpu": True}, "rocm": {"cpu": True, "rocm": True}}},
    }
    with ExitStack() as stack:
        for name, result in replacements.items():
            stack.enter_context(patch.object(setup, name, return_value=result))
        stack.enter_context(patch.object(setup, "bootstrap", side_effect=bootstrap))
        plan = setup.make_plan(["normal_stems", "drum_separation"], cache, "Linux", "x86_64")
        errors = setup.apply_selection(base, cache, plan, "Linux", "x86_64", backend, None,
                                       events.append, verify_only=verify_only)
    state = json.loads((base / "state/components.json").read_text())
    attempt = setup.read_attempt(base / "state/provisioning_latest_drum_separation.env")
    return SimpleNamespace(
        errors=errors, calls=calls, events=events,
        component=state["component_verification"]["drum_separation"],
        receipts=state.get("drum_verification", {}),
        attempt={k: attempt[k] for k in ("STATUS", "STATUS_REASON", "EXIT_CODE")},
        ready=[e["component"] for e in events if e["event"] == "component_ready"],
        mutations=[c for c in calls if c[0] != "drumsep-verify-only"],
        normal_stems_preserved=main.read_text() == "Normal Stems sentinel",
    )


def _assert_failed(out, reason):
    assert out.errors == {"drum_separation": reason}
    assert out.component["status"] == "failed" and out.component["reason"] == reason
    assert out.attempt == {"STATUS": "failed", "STATUS_REASON": reason, "EXIT_CODE": "1"}
    assert "drum_separation" not in out.ready
    assert all(r.get("status") != "ok" for r in out.receipts.values()), out.receipts
    assert any(r.get("terminal") and r.get("reason") == reason for r in out.receipts.values())
    assert out.mutations == [], "a terminal verdict never authorizes repair"
    assert out.normal_stems_preserved


def _assert_ready(out, backend):
    assert out.errors == {}
    assert out.component["status"] == "ok" and out.component["backend"] == backend
    assert out.attempt == {"STATUS": "ok", "STATUS_REASON": "component_verified", "EXIT_CODE": "0"}
    assert out.ready == ["normal_stems", "drum_separation"]
    assert out.receipts[backend]["status"] == "ok"
    assert out.normal_stems_preserved


@pytest.mark.parametrize("verify_only", [False, True])
@pytest.mark.parametrize("backend,venvs,verdicts,cpu_aux", [
    ("cpu", ("cpu", "rocm"), {("cpu", "cpu"): TERMINAL}, None),
    ("cpu", ("cpu", "rocm"), {("cpu", "rocm"): TERMINAL}, None),
    ("cpu", ("cpu", "rocm"), {("cpu", "cpu"): "pip_check_failed", ("cpu", "rocm"): TERMINAL}, None),
    ("rocm", ("cpu", "rocm"), {("cpu", "cpu"): TERMINAL}, None),
    ("rocm", ("rocm",), {}, TERMINAL),
    ("rocm", ("rocm",), {}, "model_load_failed"),
], ids=["cpu-terminal-then-rocm-ok", "cpu-ok-then-rocm-terminal", "repairable-then-terminal",
        "rocm-ok-aux-cpu-venv-terminal", "rocm-ok-aux-cpu-via-rocm-terminal", "rocm-ok-aux-load-failed"])
def test_any_terminal_verification_fails_the_whole_component(tmp_path, verify_only, backend, venvs, verdicts, cpu_aux):
    out = _apply(tmp_path, backend, venvs, verdicts, verify_only=verify_only, cpu_aux=cpu_aux)
    expected = cpu_aux if cpu_aux else next(v for v in verdicts.values() if v in setup._UNRECOVERABLE_DRUM_VERIFY_REASONS)
    _assert_failed(out, expected)


@pytest.mark.parametrize("verify_only", [False, True])
def test_every_existing_source_is_verified_and_recorded(tmp_path, verify_only):
    out = _apply(tmp_path, "cpu", ("cpu", "rocm"), {}, verify_only=verify_only)
    _assert_ready(out, "cpu")
    assert [c[2] for c in out.calls] == ["cpu", "rocm"]
    assert out.receipts["cpu"]["source"] == "cpu"
    assert out.receipts["cpu"]["sources"] == {"cpu": {"status": "ok"}, "rocm": {"status": "ok"}}


@pytest.mark.parametrize("verify_only", [False, True])
def test_primary_nvidia_linux_cpu_only_runtime_stays_accepted(tmp_path, verify_only):
    out = _apply(tmp_path, "cpu", ("cpu",), {}, verify_only=verify_only)
    _assert_ready(out, "cpu")
    assert out.calls == [["drumsep-verify-only", "cpu", "cpu", False]] and out.mutations == []


@pytest.mark.parametrize("verify_only", [False, True])
def test_repairable_secondary_verdict_does_not_block_a_healthy_primary(tmp_path, verify_only):
    out = _apply(tmp_path, "cpu", ("cpu", "rocm"), {("cpu", "rocm"): "pip_check_failed"}, verify_only=verify_only)
    _assert_ready(out, "cpu")
    assert out.receipts["cpu"]["sources"]["rocm"] == {"status": "failed", "reason": "pip_check_failed"}
    assert out.mutations == []


@pytest.mark.parametrize("verify_only", [False, True])
@pytest.mark.parametrize("venvs,verdicts,cpu_aux", [
    # With a CPU venv, the auxiliary CPU check fails only when no source can serve CPU.
    (("cpu", "rocm"), {("cpu", "cpu"): "verify_failed", ("cpu", "rocm"): "verify_failed"}, None),
    (("rocm",), {}, "verify_failed"),
])
def test_repairable_auxiliary_cpu_verdict_is_reported_not_fatal(tmp_path, verify_only, venvs, verdicts, cpu_aux):
    out = _apply(tmp_path, "rocm", venvs, verdicts, verify_only=verify_only, cpu_aux=cpu_aux)
    _assert_ready(out, "rocm")
    assert out.receipts["cpu"]["status"] == "failed" and not out.receipts["cpu"].get("terminal")
    assert {"event": "backend_unverified", "component": "drum_separation", "backend": "cpu",
            "reason": "verify_failed"} in out.events
    assert out.mutations == []


def test_repairable_failure_is_repaired_in_apply_and_refused_in_verify_only(tmp_path):
    verdicts = {("cpu", "cpu"): "pip_check_failed"}
    applied = _apply(tmp_path / "apply", "cpu", ("cpu",), verdicts, verify_only=False)
    assert [c[0] for c in applied.mutations] == ["drumsep-runtime"]
    _assert_ready(applied, "cpu")
    checked = _apply(tmp_path / "verify", "cpu", ("cpu",), verdicts, verify_only=True)
    assert checked.mutations == [] and checked.errors == {"drum_separation": "pip_check_failed"}
    assert checked.attempt["STATUS"] == "failed"


@pytest.mark.parametrize("aux,ready", [(TERMINAL, False), ("ok", True)])
def test_rocm_repair_records_the_true_auxiliary_cpu_verdict(tmp_path, aux, ready):
    # After a ROCm repair the CPU verifier's verdict, not its return value, decides the CPU receipt.
    verdicts = {("rocm", "rocm"): "pip_check_failed"}
    if aux != "ok":
        verdicts[("cpu", "rocm")] = aux
    base = tmp_path / "runtime"
    calls = []
    real_verdicts = dict(verdicts)

    def flip(*args, **kwargs):
        calls.append(args)
        real_verdicts.pop(("rocm", "rocm"), None)

    receipts = {}
    setup.drum_python(base, "rocm").parent.mkdir(parents=True)
    setup.drum_python(base, "rocm").touch()

    def boot(_b, _c, mode, target, *, drum_source=None, verify_cpu=False):
        if mode == "drumsep-rocm-runtime":
            return flip(mode)
        reason = real_verdicts.get((target, drum_source), "ok")
        if reason != "ok":
            raise ValueError(reason)
        return "ok" if verify_cpu else None

    with patch.object(setup, "bootstrap", side_effect=boot), patch.object(setup, "drum_identity", return_value="9" * 64):
        if ready:
            setup.ensure_drum_runtime(base, base / "models", "rocm", receipts, lambda e: None, verify_only=False)
        else:
            with pytest.raises(ValueError, match=aux):
                setup.ensure_drum_runtime(base, base / "models", "rocm", receipts, lambda e: None, verify_only=False)
    assert calls, "the repairable ROCm verdict was repaired"
    if ready:
        assert receipts["cpu"] == {
            "status": "ok",
            "source": "rocm",
            "identity_version": 2,
            "identity": setup.drum_v2.bind_receipt("9" * 64, "rocm", "cpu", "auxiliary_cpu"),
            "reason": None,
            "dependency_contract": "drumsep-mdxc",
            "verified_backend": "cpu",
            "verification_mode": "auxiliary_cpu",
        }
    else:
        assert receipts["cpu"]["status"] == "failed" and receipts["cpu"]["terminal"] is True


# ---------------------------------------------------------------------------
# DS04-R02: the conflict set binds every intake route at final selection
# ---------------------------------------------------------------------------

def _manifest(root: Path, rows):
    (root / "payload-manifest.txt").write_text("".join(f"{rel}\t{size}\t{sha}\n" for rel, size, sha in rows))


def _row(rel, whl):
    return (rel, whl.stat().st_size, hashlib.sha256(whl.read_bytes()).hexdigest())


def test_explicit_wheel_cannot_reintroduce_a_purged_conflicted_name(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    managed = _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    bundle = tmp_path / "bundle"
    rival = _make_wheel(bundle / "drumsep-wheels", "audit-root", "1.0", extra_files={"audit_root/x.txt": "rival"})
    _manifest(bundle, [_row(f"drumsep-wheels/{rival.name}", rival)])
    with pytest.raises(ValueError, match=f"wheelcache_artifact_conflict:{rival.name}"):
        wc.cache_and_install(str(py), cache, [str(rival)], find_links=[rival.parent], offline=True)
    assert not (tmp_path / "target_env/site/audit_root").exists()
    assert managed.exists()


def test_explicit_wheel_with_a_second_digest_for_a_staged_name_is_a_conflict(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    explicit = tmp_path / "explicit"
    rival = _make_wheel(explicit / "wheels", "audit-root", "1.0", extra_files={"audit_root/x.txt": "rival"})
    _manifest(explicit, [_row(f"wheels/{rival.name}", rival)])
    with pytest.raises(ValueError, match="wheelcache_artifact_conflict"):
        wc.cache_and_install(str(py), cache, [str(rival)], offline=True)
    assert not (tmp_path / "target_env/site/audit_root").exists()


def test_trusted_explicit_wheel_without_conflict_still_installs(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    explicit = tmp_path / "explicit"
    whl = _make_wheel(explicit / "wheels", "audit-root", "1.0")
    _manifest(explicit, [_row(f"wheels/{whl.name}", whl)])
    result = wc.cache_and_install(str(py), tmp_path / "wc", [str(whl)], offline=True)
    assert [(i["file"], i["sha256"]) for i in result["closure"]] == [(whl.name, _row("", whl)[2])]
    assert result["conflicts"] == {}
    assert (tmp_path / "target_env/site/audit_root").is_dir()


def _local_project(tmp_path, monkeypatch, built_extra=None, identical_to=None):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "pyproject.toml").write_text('[build-system]\nrequires = ["setuptools"]\n')

    def build(python_exe, proj, out_dir, vstage, **kwargs):
        if identical_to is not None:
            # Zip entries carry the build time, so identity is made exact, not timing-dependent.
            out = out_dir / identical_to.name
            out.write_bytes(identical_to.read_bytes())
            return out
        return _make_wheel(out_dir, "audit-root", "1.0", extra_files=built_extra)

    monkeypatch.setattr(wc, "_build_local_project", build)
    return project


def test_local_build_with_a_second_digest_for_a_staged_name_is_a_conflict(tmp_path, monkeypatch):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    managed = _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    project = _local_project(tmp_path, monkeypatch, {"audit_root/local.txt": "local"})
    with pytest.raises(ValueError, match=f"wheelcache_artifact_conflict:{managed.name}"):
        wc.cache_and_install(str(py), cache, [str(project)], offline=True)
    assert not (tmp_path / "target_env/site/audit_root").exists()


def test_local_build_of_a_conflicted_name_is_refused(tmp_path, monkeypatch):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    bundle = tmp_path / "bundle"
    rival = _make_wheel(bundle / "drumsep-wheels", "audit-root", "1.0", extra_files={"audit_root/x.txt": "rival"})
    _manifest(bundle, [_row(f"drumsep-wheels/{rival.name}", rival)])
    project = _local_project(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="wheelcache_artifact_conflict"):
        wc.cache_and_install(str(py), cache, [str(project)], find_links=[rival.parent], offline=True)
    assert not (tmp_path / "target_env/site/audit_root").exists()


def test_identical_local_build_and_staged_copy_install_once(tmp_path, monkeypatch):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    managed = _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    project = _local_project(tmp_path, monkeypatch, identical_to=managed)
    result = wc.cache_and_install(str(py), cache, [str(project)], offline=True)
    assert [i["source"] for i in result["closure"]] == ["bucket:pypi"]
    assert (tmp_path / "target_env/site/audit_root").is_dir()


def test_final_closure_validator_rejects_any_conflicted_selection(tmp_path):
    stage = tmp_path / "stage"
    whl = _make_wheel(stage, "audit-root", "1.0")
    report = {"install": [{"download_info": {"url": whl.resolve().as_uri()}, "is_direct": False,
                           "metadata": {"name": "audit-root", "version": "1.0"}}]}
    staged = {whl.name: {"pkg": "audit-root", "version": "1.0", "sha256": "0" * 64, "metadata": {}}}
    with pytest.raises(ValueError, match=f"wheelcache_artifact_conflict:{whl.name}"):
        wc._validate_closure(report, stage, staged, expected_abi="cp312", expected_platform="linux_x86_64",
                             target_env={}, conflicts={whl.name: "bucket:pypi!=local:/p"})


def test_stage_reuse_requires_the_same_digest(tmp_path):
    src = _make_wheel(tmp_path / "src", "audit-root", "1.0")
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / src.name).write_bytes(b"other bytes")
    ok, path, reason = wc._copy_and_verify_wheel_into_stage(
        src, stage, expected_abi="cp312", expected_platform="linux_x86_64", expected_slug="pypi",
        expected_sha256=hashlib.sha256(src.read_bytes()).hexdigest())
    assert (ok, path, reason) == (False, None, "staged_digest_conflict")


# ---------------------------------------------------------------------------
# DS04-R03: one offline policy; feasibility before any change to a runtime
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("env,active", [
    ({"STEMWERK_OFFLINE": "1"}, True), ({"STEMWERK_OFFLINE": " true "}, True),
    ({"STEMWERK_OFFLINE": "YES"}, True), ({"STEMWERK_OFFLINE": "On\n"}, True),
    ({"HF_HUB_OFFLINE": "1"}, True), ({"HF_HUB_OFFLINE": " on"}, True),
    ({"STEMWERK_OFFLINE": "0"}, False), ({"STEMWERK_OFFLINE": ""}, False),
    ({"STEMWERK_OFFLINE": "false"}, False), ({"STEMWERK_OFFLINE": "o n"}, False), ({}, False),
])
def test_shell_and_helper_share_one_offline_policy(env, active, monkeypatch):
    script = f"{shell_function('offline_policy_active')}\noffline_policy_active && echo ACTIVE || echo INACTIVE\n"
    clean = {k: v for k, v in os.environ.items() if k not in {"STEMWERK_OFFLINE", "HF_HUB_OFFLINE"}}
    out = subprocess.run(["bash", "-c", script], env={**clean, **env}, capture_output=True, text=True).stdout
    assert out.strip() == ("ACTIVE" if active else "INACTIVE")
    for key in ("STEMWERK_OFFLINE", "HF_HUB_OFFLINE"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert wc.is_offline_env() is active


def _torch_stack_run(tmp_path, *, offline, bundled, preflight_rc=0, component="", mode="cpu"):
    """Drive the production install_linux_torch_stack with recording pip routes."""
    log = tmp_path / "events"
    py = tmp_path / "venv-python"
    py.write_text(f"#!/bin/sh\necho \"python $*\" >> {log}\nexit 0\n")
    py.chmod(0o755)
    script = f"""set -u
LOG_FILE={str(tmp_path / 'log')!r}
EVENTS={str(log)!r}
VENV_PY={str(py)!r}
STATUS=ok
STATUS_REASON=""
COMPONENT_BACKEND={component!r}
SELECTED_TORCH_INDEX=https://download.pytorch.org/whl/cu128
PINNED_TORCH_VERSION=2.5.1
PINNED_TORCHVISION_VERSION=0.20.1
PINNED_TORCHAUDIO_VERSION=2.5.1
PINNED_NUMPY_VERSION=1.26.4
PINNED_LLVM_VERSION=0.42.0
PINNED_NUMBA_VERSION=0.59.1
STEMWERK_OFFLINE={("1" if offline else "")!r}
log() {{ :; }}
log_step() {{ echo "$*" >> "$LOG_FILE"; }}
write_state() {{ :; }}
verify_current_torch_stack() {{ [ "$3" = "after_install" ]; }}
enforce_runtime_python_pins() {{ return 0; }}
bundled_main_has_required_torch_stack() {{ {"return 0" if bundled else "return 1"}; }}
pip_install_with_scope() {{
  if [ "${{STEMWERK_WHEELCACHE_PREFLIGHT:-}}" = "1" ]; then echo "preflight $*" >> "$EVENTS"; return {preflight_rc}; fi
  echo "managed $*" >> "$EVENTS"; return 0
}}
{shell_function('set_status')}
{shell_function('runtime_python_pin_specs')}
{shell_function('offline_policy_active')}
{shell_function('isolated_pip')}
{shell_function('install_linux_torch_stack')}
install_linux_torch_stack {mode} https://download.pytorch.org/whl/rocm6.4
echo "rc=$? status=$STATUS reason=$STATUS_REASON"
"""
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout
    events = log.read_text().splitlines() if log.exists() else []
    return out.strip(), [e.split()[0] + (" " + e.split()[3] if e.startswith("python") else "") for e in events]


@pytest.mark.parametrize("mode,component", [("cpu", ""), ("rocm", ""), ("cuda", "")])
def test_offline_direct_route_is_refused_before_the_stack_is_touched(tmp_path, mode, component):
    out, events = _torch_stack_run(tmp_path, offline=True, bundled=False, mode=mode, component=component)
    assert out == "rc=1 status=deps_failed reason=offline_torch_replacement_unavailable"
    assert events == [], "no uninstall and no pip invocation of any kind"


@pytest.mark.parametrize("mode,component,bundled", [("cpu", "", True), ("cuda", "cuda", False)])
def test_offline_unavailable_replacement_is_refused_before_uninstall(tmp_path, mode, component, bundled):
    out, events = _torch_stack_run(tmp_path, offline=True, bundled=bundled, preflight_rc=2, mode=mode, component=component)
    assert out == "rc=1 status=deps_failed reason=offline_torch_replacement_unavailable"
    assert events == ["preflight"]
    assert "existing torch stack left unchanged" in (tmp_path / "log").read_text()


@pytest.mark.parametrize("mode,component,bundled", [("cpu", "", True), ("cuda", "cuda", False)])
def test_offline_feasible_replacement_repairs_in_order(tmp_path, mode, component, bundled):
    out, events = _torch_stack_run(tmp_path, offline=True, bundled=bundled, mode=mode, component=component)
    assert out == "rc=0 status=ok reason="
    assert events == ["preflight", "python uninstall", "managed"]
    # The preflight covers the complete replacement set: torch stack plus re-enforced runtime pins.
    preflight = (tmp_path / "events").read_text().splitlines()[0].split()
    assert {"torch==2.5.1", "numpy==1.26.4", "llvmlite==0.42.0", "numba==0.59.1", "librosa==0.11.0"} <= set(preflight)


@pytest.mark.parametrize("bundled,expected", [(True, ["python uninstall", "managed"]),
                                              (False, ["python uninstall", "python install"])])
def test_online_routes_are_unchanged(tmp_path, bundled, expected):
    out, events = _torch_stack_run(tmp_path, offline=False, bundled=bundled)
    assert out == "rc=0 status=ok reason="
    assert events == expected


def test_preflight_runs_the_helper_prepare_only_and_never_a_direct_install(tmp_path):
    helper_log = tmp_path / "helper"
    py = tmp_path / "py"
    py.write_text(f"#!/bin/sh\necho \"$*\" >> {helper_log}\nexit 0\n")
    py.chmod(0o755)
    internal = tmp_path / "scripts/_internal"
    internal.mkdir(parents=True)
    (internal / "stemwerk_wheel_cache.py").touch()
    body = "\n".join(shell_function(f) for f in (
        "log_step", "offline_policy_active", "isolated_pip", "stemwerk_wheelcache_dir",
        "wheelcache_pip_available", "bundled_drumsep_wheelhouse_dir", "pip_install_with_scope"))
    def run(script_dir):
        script = f"""set -u
LOG_FILE={str(tmp_path / 'log')!r}
SCRIPT_DIR={str(script_dir)!r}
RUNTIME_BASE={str(tmp_path / 'rt')!r}
BUNDLED_PAYLOAD_DIR={str(tmp_path / 'none')!r}
log() {{ :; }}
{body}
STEMWERK_WHEELCACHE_PREFLIGHT=1 pip_install_with_scope main {str(py)!r} --index-url https://x/simple torch==2.5.1
echo "rc=$?"
"""
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout.strip()
    assert run(tmp_path / "scripts") == "rc=0"
    call = helper_log.read_text()
    assert "pip-install" in call and call.index("--prepare-only") < call.index(" -- ")
    helper_log.unlink()
    assert run(tmp_path / "no-helper") == "rc=1"
    assert not helper_log.exists(), "a direct route is never run as a preflight"


def test_offline_policy_never_deletes_the_main_runtime_for_a_rebuild():
    boot = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").read_text()
    for trigger in ('if [ "${MODE}" = "rebuild-venv" ] && [ -d "${RUNTIME_BASE}/.venv" ]; then',
                    'venv_torch_requires_rebuild "${RUNTIME_BASE}/.venv/bin/python"; then'):
        block = boot.split(trigger, 1)[1].split("\n  fi\n", 1)[0].split("\nfi\n", 1)[0]
        guard, _, online = block.partition("else")
        assert "offline_policy_active" in guard and "rm -rf" not in guard and "offline_venv_rebuild_deferred" in guard
        assert 'rm -rf "${RUNTIME_BASE}/.venv"' in online


def test_managed_python_download_honors_the_shared_offline_policy(tmp_path):
    managed = (INTERNAL / "STEMwerk_Managed_Python.sh").read_text()
    assert "command -v offline_policy_active >/dev/null 2>&1 && offline_policy_active" in managed


# ---------------------------------------------------------------------------
# DS04-R04: effective origins are enforced at the connection, not the report
# ---------------------------------------------------------------------------

def _echo_server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                conn.sendall(b"origin-bytes")

    threading.Thread(target=serve, daemon=True).start()
    return srv


def _connect_via(guard, target):
    sock = socket.create_connection(("127.0.0.1", int(guard.url.rsplit(":", 1)[1])), timeout=10)
    sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    data = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
        if b"origin-bytes" in data or b"403" in data:
            break
    sock.close()
    return data


def test_origin_guard_tunnels_only_approved_https_hosts(monkeypatch):
    srv = _echo_server()
    monkeypatch.setattr(wc._OriginGuard, "_connect",
                        lambda self, host: socket.create_connection(srv.getsockname(), timeout=10))
    for key in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    with wc._OriginGuard(frozenset({"files.pythonhosted.org"})) as guard:
        guard.phase = "download"
        assert b"200 Connection established" in _connect_via(guard, "files.pythonhosted.org:443")
        assert b"origin-bytes" in _connect_via(guard, "FILES.PYTHONHOSTED.ORG:443")
        assert b"403" in _connect_via(guard, "redirect.example:443")
        assert b"403" in _connect_via(guard, "files.pythonhosted.org:80")
        assert guard.hosts("download") == ["files.pythonhosted.org"]
        assert guard.hosts("download", admitted=False) == ["files.pythonhosted.org", "redirect.example"]
    srv.close()


def test_origin_guard_chains_a_configured_upstream_proxy(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://user:p%40ss@proxy.example:3128")
    upstream = wc._OriginGuard._upstream_proxy()
    assert upstream[:2] == ("proxy.example", 3128)
    assert upstream[2] == __import__("base64").b64encode(b"user:p@ss").decode()
    monkeypatch.setenv("HTTPS_PROXY", "socks5://proxy.example:1080")
    with pytest.raises(ValueError, match="wheelcache_proxy_unsupported"):
        wc._OriginGuard._upstream_proxy()


def test_every_online_pip_command_goes_through_the_guard(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setenv("NO_PROXY", "pypi.org")
    monkeypatch.setattr(wc.subprocess, "run", lambda cmd, **kw: seen.append((cmd, kw["env"])) or SimpleNamespace(returncode=0))
    with wc._OriginGuard(frozenset({"pypi.org"})) as guard:
        wc._run_pip(wc._pip("py", "download", "x==1"), cwd=tmp_path, guard=guard)
    cmd, env = seen[0]
    assert cmd[:7] == ["py", "-m", "pip", "download", "--isolated", "--disable-pip-version-check",
                       f"--proxy={guard.url}"]
    assert not {k for k in env if k.upper() in wc._PROXY_ENV}


def _acquire(tmp_path, monkeypatch, items, arrive, *, pypi=None, refused_phase=None, index="https://download.pytorch.org/whl/cpu"):
    vstage = tmp_path / "stage"
    vstage.mkdir(parents=True)
    dest = tmp_path / "dl"
    dest.mkdir()
    commands = []

    def fake(cmd, *, cwd, capture=False, guard=None):
        assert guard is not None, "no online pip command runs outside the origin guard"
        commands.append((guard.phase, cmd))
        guard.events.append({"phase": guard.phase, "host": "download.pytorch.org", "port": "443", "admitted": True})
        if guard.phase == refused_phase:
            guard.events.append({"phase": guard.phase, "host": "redirect.example", "port": "443", "admitted": False})
        if cmd[3] == "install":
            Path(cmd[cmd.index("--report") + 1]).write_text(json.dumps({"install": items}))
        else:
            for name, data in arrive.items():
                if guard.phase == "download:index" or guard.phase == f"download:{name}":
                    (dest / name).write_bytes(data)
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake)
    monkeypatch.setattr(wc, "_pypi_published_sha256", lambda guard, name, filename: (pypi or {}).get(filename))
    audit = []
    run = lambda: wc._acquire_online("py", vstage, dest, index, [], ["x"], no_deps=False, audit=audit)
    return commands, audit, run


def _report_item(url, name, version, sha=None):
    info = {"url": url}
    if sha:
        info["archive_info"] = {"hashes": {"sha256": sha}}
    return {"download_info": info, "is_direct": False, "metadata": {"name": name, "version": version}}


def test_unhashed_pytorch_artifact_is_verified_against_the_pypi_published_digest(tmp_path, monkeypatch):
    data = b"setuptools bytes"
    digest = hashlib.sha256(data).hexdigest()
    fname = "setuptools-78.1.0-py3-none-any.whl"
    item = _report_item(f"https://download.pytorch.org/whl/{fname}", "setuptools", "78.1.0")
    commands, audit, run = _acquire(tmp_path, monkeypatch, [item], {fname: data}, pypi={fname: digest})
    [record] = run()
    assert record["hash_source"] == "pypi" and record["hash_authority"] == "pypi.org"
    assert record["published_sha256"] == record["computed_sha256"] == record["sha256"] == digest
    assert record["trust_on_first_use"] is False
    assert record["url"] == f"https://download.pytorch.org/whl/{fname}" and record["host"] == "download.pytorch.org"
    assert record["effective_hosts"] == ["download.pytorch.org"]
    phase, cmd = commands[-1]
    assert phase == f"download:{fname}" and "--require-hashes" in cmd and "--no-index" in cmd
    assert set(audit[0]["phases"]) == {"resolution", "corroboration", f"download:{fname}"}


def test_pypi_digest_disagreement_rejects_the_artifact(tmp_path, monkeypatch):
    fname = "markupsafe-3.0.3-cp312-cp312-manylinux_2_17_x86_64.whl"
    item = _report_item(f"https://download.pytorch.org/whl/{fname}", "markupsafe", "3.0.3")
    _, _, run = _acquire(tmp_path, monkeypatch, [item], {fname: b"rehosted bytes"}, pypi={fname: "f" * 64})
    with pytest.raises(ValueError, match="wheelcache_acquisition_mismatch"):
        run()


def test_index_hashed_artifact_keeps_its_index_authority(tmp_path, monkeypatch):
    data = b"torch bytes"
    digest = hashlib.sha256(data).hexdigest()
    fname = "torch-2.12.0+cpu-cp312-cp312-manylinux_2_28_x86_64.whl"
    item = _report_item(f"https://download-r2.pytorch.org/whl/cpu/{fname}", "torch", "2.12.0+cpu", digest)
    _, audit, run = _acquire(tmp_path, monkeypatch, [item], {fname: data})
    [record] = run()
    assert (record["hash_source"], record["hash_authority"], record["published_sha256"]) == (
        "index", "download.pytorch.org", digest)
    assert record["computed_sha256"] == digest and record["effective_hosts"] == ["download.pytorch.org"]


@pytest.mark.parametrize("phase", ["resolution", "download:index"])
def test_any_refused_connection_attempt_fails_the_acquisition(tmp_path, monkeypatch, phase):
    data = b"x"
    item = _report_item("https://download-r2.pytorch.org/whl/x-1.0-py3-none-any.whl", "x", "1.0",
                        hashlib.sha256(data).hexdigest())
    _, audit, run = _acquire(tmp_path, monkeypatch, [item], {"x-1.0-py3-none-any.whl": data}, refused_phase=phase)
    with pytest.raises(ValueError, match=f"wheelcache_unauthorized_origin_attempt:{phase}:redirect.example"):
        run()
    assert audit[0]["phases"][phase]["refused"] == ["redirect.example"]
