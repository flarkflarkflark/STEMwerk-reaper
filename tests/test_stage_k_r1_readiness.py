"""K-R1 backend receipt and strictly offline planning regressions."""

from pathlib import Path
import sys

import pytest

INTERNAL = Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup


@pytest.fixture
def shared_runtime(tmp_path):
    python = setup.drum_python(tmp_path, "rocm")
    python.parent.mkdir(parents=True)
    python.touch()
    (tmp_path / "state").mkdir()
    setup.drum_marker_path(tmp_path, "rocm").write_text(
        f"STATUS=ok\nDRUMSEP_ROCM_MODEL_STATUS=ok\nDRUMSEP_ROCM_PYTHON={python}\n"
    )
    identity = setup.drum_identity(tmp_path, tmp_path, "rocm")
    state = {"selected": ["normal_stems", "drum_separation"], "drum_verification": {
        backend: {"status": "ok", "source": "rocm", "identity": identity}
        for backend in ("cpu", "rocm")
    }}
    return tmp_path, state


def test_current_legacy_receipts_bind_both_backends_to_one_interpreter(shared_runtime):
    base, state = shared_runtime
    assert not setup.drum_python(base, "cpu").exists()
    assert [setup.verified_drum_source(base, base, state, b) for b in ("cpu", "rocm")] == [
        ("rocm", None), ("rocm", None)
    ]


@pytest.mark.parametrize("defect, reason", [
    ("missing_receipt", "receipt_missing"),
    ("changed_identity", "runtime_changed"),
    ("unqualified_cpu", "verify_failed"),
    ("missing_runtime", "drum_runtime_missing"),
    ("wrong_runtime", "runtime_changed"),
])
def test_inapplicable_receipts_fail_closed(shared_runtime, defect, reason):
    base, state = shared_runtime
    backend = "cpu"
    receipt = state["drum_verification"][backend]
    if defect == "missing_receipt":
        del state["drum_verification"][backend]
    elif defect == "changed_identity":
        receipt["identity"] = "0" * 64
    elif defect == "unqualified_cpu":
        receipt.update(status="failed", reason="verify_failed")
    elif defect == "wrong_runtime":
        backend = "rocm"
        setup.drum_marker_path(base, "rocm").write_text(
            "STATUS=ok\nDRUMSEP_ROCM_MODEL_STATUS=ok\nDRUMSEP_ROCM_PYTHON=/other/bin/python\n"
        )
    else:
        setup.drum_python(base, "rocm").unlink()
    assert setup.verified_drum_source(base, base, state, backend) == (None, reason)


def test_verify_only_plan_accounts_for_actual_operation(shared_runtime, monkeypatch):
    base, state = shared_runtime
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    plan = setup.make_plan(state["selected"], base, "Linux", "x86_64")
    readiness = {"normal_stems": {"rocm": "ready"},
                 "drum_separation": {"rocm": "backend_unverified"}}
    assert setup.can_verify_drum_only(plan, state, readiness, "rocm")
    estimate = setup.compute_storage_estimate(
        base, plan, readiness, {"cached_bytes": 0, "torch_cached_bytes": 0}, "rocm", verify_only=True
    )
    assert estimate["runtime_download_bytes"] == 0
    assert estimate["runtime_needed"] is False
    assert estimate["model_storage_delta_bytes"] == 0
    assert estimate["verification_scratch_bytes"] is None
    plan["model_bytes"] = 1
    assert not setup.can_verify_drum_only(plan, state, readiness, "rocm")


def test_stage_g_compatibility_requires_exact_runtime_and_reviewed_sources(shared_runtime):
    base, state = shared_runtime
    legacy = setup.drum_identity(base, base, "rocm", stage_g=True)
    assert legacy and legacy != state["drum_verification"]["cpu"]["identity"]
    for receipt in state["drum_verification"].values():
        receipt["identity"] = legacy
    assert setup.verified_drum_source(base, base, state, "cpu") == ("rocm", None)
    assert setup.verified_drum_source(base, base, state, "rocm") == ("rocm", None)
    (setup.drum_python(base, "rocm").parent.parent / "pyvenv.cfg").write_text("changed=1")
    assert setup.verified_drum_source(base, base, state, "cpu") == (None, "runtime_changed")


def test_verify_only_execution_cannot_acquire_and_revalidates_plan(shared_runtime, monkeypatch):
    base, state = shared_runtime
    state.update(schema=1, owned=[], backend="rocm", backend_mode="auto")
    state["drum_verification"].clear()
    setup.save_state(base, state)
    main = base / ".venv/bin/python"
    main.parent.mkdir(parents=True)
    main.touch()
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(setup, "detected_amd", lambda: [{"device": "0x7550", "arch": "gfx1201", "simd_count": 112}])
    monkeypatch.setattr(setup, "runtime_probes", lambda *_: {
        "main": {"rocm": True, "cpu": True},
        "drum_sources": {"rocm": {"cpu": True, "rocm": True}},
    })
    calls = []

    def bootstrap(base, cache, mode, backend, **kwargs):
        calls.append((mode, backend, kwargs))
        return "ok"

    monkeypatch.setattr(setup, "bootstrap", bootstrap)
    monkeypatch.setattr(setup, "verify_models", lambda *_: pytest.fail("Acquisition path entered"))
    plan = setup.make_plan(state["selected"], base, "Linux", "x86_64")
    args = (base, base, plan, "Linux", "x86_64", "auto", None, lambda _: None)
    assert not setup.apply_selection(*args, verify_only=True, plan_only=True)
    assert calls == [("drumsep-verify-only", "rocm", {"drum_source": "rocm", "verify_cpu": True})]
    with pytest.raises(ValueError, match="verify_plan_changed"):
        setup.apply_selection(*args, verify_only=True, plan_only=True)
    assert len(calls) == 1
    assert not setup.drum_python(base, "cpu").exists()
