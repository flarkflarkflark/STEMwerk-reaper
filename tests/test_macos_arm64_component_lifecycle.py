"""Darwin arm64 modular Component Setup lifecycle contract tests."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"))
import stemwerk_component_setup as setup

ALL_FOUR = "normal_stems,drum_separation,vocals_hq,vocal_dereverb"


class MacArm64Fixture:
    def __init__(self, base, monkeypatch, capsys, *, mps_available=True, runtime_ok=True):
        self.base = base
        self.cache = base / "models"
        self.source = base / "local"
        self.cache.mkdir(parents=True)
        self.source.mkdir(parents=True)
        (base / "state").mkdir(parents=True)
        (base / "logs").mkdir(parents=True)
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.probes = {
            "platform": "darwin-arm64",
            "mps_built": mps_available,
            "mps_available": mps_available,
            "imports_ok": runtime_ok,
            "core_ok": runtime_ok,
            "missing": [] if runtime_ok else ["torch"],
            "main": {"cpu": runtime_ok, "mps": runtime_ok and mps_available},
            "viperx": {"cpu": runtime_ok, "mps": runtime_ok and mps_available},
            "foxjoy": {"cpu": runtime_ok, "mps": runtime_ok and mps_available},
            "drum_sources": {"cpu": runtime_ok, "mps": runtime_ok and mps_available},
        }
        monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
        monkeypatch.setattr(setup.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(setup.platform, "machine", lambda: "arm64")
        monkeypatch.setattr(setup, "runtime_probes", lambda *a, **k: self.probes)
        monkeypatch.setattr(setup, "asset_status", self.asset_status)
        monkeypatch.setattr(setup.subprocess, "Popen", lambda *a, **k: pytest.fail("live subprocess"))
        monkeypatch.setattr(setup.provision, "install_model", lambda *a, **k: pytest.fail("unexpected download"))
        if runtime_ok:
            py = base / ".venv/bin/python"
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_bytes(b"fake-python")
        self.assets = {}
        plan = setup.resolve(ALL_FOUR.split(","), "Darwin", "arm64")
        for model in plan["models"]:
            spec = setup.MODELS[model]
            entries = []
            for item in spec["assets"]:
                name = item["file"]
                contents = f"fixture:{model}:{name}".encode()
                self.assets[name] = contents
                entries.append({**item, "size": len(contents), "sha256": hashlib.sha256(contents).hexdigest()})
                folder = self.source if model in ("vocals_hq", "dereverb") else self.cache
                (folder / name).write_bytes(contents)
            monkeypatch.setitem(setup.MODELS, model, {**spec, "assets": entries})
        setup.save_state(base, {
            "schema": 1,
            "selected": ["normal_stems", "drum_separation"],
            "backend_mode": "auto",
            "backend": "mps" if mps_available else "cpu",
            "owned": sorted(p.name for p in self.cache.iterdir()),
            "ambiguous": [],
            "drum_verification": {},
            "component_verification": {},
        })

    def asset_status(self, path, asset):
        if not path.is_file():
            return "missing"
        return "ok" if path.read_bytes() == self.assets[path.name] else "invalid"

    def run(self, action, *options, selected=ALL_FOUR, backend="auto"):
        self.monkeypatch.setattr(
            sys,
            "argv",
            [
                "setup", action, "--base", str(self.base),
                "--models", str(self.cache), "--selected", selected,
                "--backend", backend, *options,
            ],
        )
        code = setup.main()
        payload = [json.loads(row) for row in self.capsys.readouterr().out.splitlines()]
        return code, payload[-1]

    def plan(self, **kwargs):
        """A check for the folder that the apply will use, as every real caller does."""
        return self.run("plan", "--local-source", str(self.source), **kwargs)


def test_darwin_arm64_authorized_local_import_apply_and_empty_repeat(tmp_path, monkeypatch, capsys):
    fx = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys)
    code, plan = fx.plan()
    assert code == 0 and plan["ok"] is True
    assert plan["available"] == ["normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb"]
    assert plan["supported_backends"] == ["auto", "cpu", "mps"]
    assert plan["recommended_backend"] == "mps"
    assert plan["effective_backend"] == "mps"
    assert plan["operations"]["runtime"] == {}
    assert set(plan["operations"]["models"]) == {
        "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        "model_bs_roformer_ep_317_sdr_12.9755.yaml",
        "Reverb_HQ_By_FoxJoy.onnx",
    }
    assert all(row["source"] == "local" for row in plan["operations"]["models"].values())
    assert plan["plan_id"]

    code, applied = fx.run("apply", "--consent", "--plan-id", plan["plan_id"], "--local-source", str(fx.source))
    assert code == 0 and applied["ok"] is True and applied["errors"] == {}
    for name in plan["operations"]["models"]:
        assert (fx.cache / name).is_file()

    # Repeat plan must be empty.
    code, repeat = fx.plan()
    assert code == 0 and repeat["ok"] is True
    assert repeat["operations"] == {
        "runtime": {},
        "models": {},
        "remove_components": [],
        "remove_assets": [],
    }
    assert all(repeat["readiness"][cid]["mps"] == "ready" for cid in ALL_FOUR.split(","))


def test_darwin_arm64_missing_runtime_plans_macos_bootstrap_and_authorizes(tmp_path, monkeypatch, capsys):
    fx = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys, runtime_ok=False)
    calls = []

    def fake_bootstrap(base, backend, emit):
        calls.append((base, backend))
        fx.probes["imports_ok"] = True
        fx.probes["core_ok"] = True
        fx.probes["missing"] = []
        fx.probes["main"] = {"cpu": True, "mps": False}
        fx.probes["viperx"] = {"cpu": True, "mps": False}
        fx.probes["foxjoy"] = {"cpu": True, "mps": False}
        fx.probes["drum_sources"] = {"cpu": True, "mps": False}
        py = base / ".venv/bin/python"
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_bytes(b"fake-python")

    monkeypatch.setattr(setup, "bootstrap_macos", fake_bootstrap)
    code, plan = fx.plan(backend="cpu")
    assert code == 0 and plan["ok"] is True
    assert plan["operations"]["runtime"] == {
        "normal_stems": {"mode": "macos-bootstrap", "backend": "cpu", "action": "install"}
    }
    assert plan["plan_id"]
    code, applied = fx.run("apply", "--consent", "--plan-id", plan["plan_id"], "--local-source", str(fx.source), backend="cpu")
    assert code == 0 and applied["ok"] is True
    assert calls == [(fx.base, "cpu")]
    for name in plan["operations"]["models"]:
        assert (fx.cache / name).is_file()


def test_darwin_arm64_missing_runtime_fails_if_bootstrap_leaves_runtime_broken(tmp_path, monkeypatch, capsys):
    fx = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys, runtime_ok=False)
    monkeypatch.setattr(setup, "bootstrap_macos", lambda *a, **k: None)
    code, plan = fx.plan(backend="cpu")
    assert code == 0 and plan["operations"]["runtime"]["normal_stems"]["mode"] == "macos-bootstrap"
    code, applied = fx.run("apply", "--consent", "--plan-id", plan["plan_id"], "--local-source", str(fx.source), backend="cpu")
    assert code == 2 and applied["ok"] is False
    assert applied["errors"]["normal_stems"] == "runtime_unverified"
    assert not (fx.cache / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").exists()
    assert not (fx.cache / "Reverb_HQ_By_FoxJoy.onnx").exists()


def test_darwin_arm64_stale_plan_id_requires_replan(tmp_path, monkeypatch, capsys):
    fx = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys)
    code, result = fx.run("apply", "--consent", "--plan-id", "0" * 64, "--local-source", str(fx.source))
    assert code == 2 and result["ok"] is False and result["reason"] == "replan_required"
    assert result["replan"] == {"cause": "plan_changed"}


def test_darwin_arm64_verify_only_does_not_mutate_cache(tmp_path, monkeypatch, capsys):
    fx = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys)
    # When all components are already ready and no plan_id is passed, verify-only refuses cleanly.
    code, result = fx.run("apply", "--consent", "--verify-only", selected="normal_stems,drum_separation")
    assert code == 2 and result["ok"] is False and result["reason"] in {"replan_required", "verify_plan_changed"}
    assert not (fx.cache / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").exists()
    # When only DrumSep is unverified (runtime_unverified/backend_unverified), verify-only succeeds after probe passes.
    fx.probes["drum_sources"]["mps"] = False
    code, plan = fx.run("plan", selected="normal_stems,drum_separation")
    assert code == 0 and plan["verify_only"] is True
    assert not (fx.cache / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").exists()


def test_darwin_arm64_mps_unavailable_reports_cpu_only_and_rejects_mps(tmp_path, monkeypatch, capsys):
    fx = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys, mps_available=False)
    code, plan = fx.plan(backend="auto")
    assert code == 0 and plan["supported_backends"] == ["auto", "cpu"]
    assert plan["recommended_backend"] == "cpu"
    assert plan["effective_backend"] == "cpu"
    code, rejected = fx.run("apply", "--consent", "--plan-id", plan["plan_id"], "--local-source", str(fx.source), backend="mps")
    assert code == 2 and rejected["ok"] is False
    assert rejected["reason"] == "backend_unverified"


def test_darwin_arm64_activate_existing_ambiguous_components_persists_and_empty_repeat(tmp_path, monkeypatch, capsys):
    fx = MacArm64Fixture(tmp_path / "base", monkeypatch, capsys)
    # Place all optional models in cache to mirror existing verified files before selection confirmation.
    for name in ("model_bs_roformer_ep_317_sdr_12.9755.ckpt",
                 "model_bs_roformer_ep_317_sdr_12.9755.yaml",
                 "Reverb_HQ_By_FoxJoy.onnx"):
        (fx.cache / name).write_bytes((fx.source / name).read_bytes())
    setup.save_state(fx.base, {
        "schema": 1,
        "selected": ["normal_stems"],
        "ambiguous": ["drum_separation", "vocals_hq", "vocal_dereverb"],
        "owned": [],
        "drum_verification": {},
        "component_verification": {},
    })
    code, plan = fx.run("plan", backend="mps")
    assert code == 0 and plan["ok"] is True
    assert plan["operations"] == {"runtime": {}, "models": {}, "remove_components": [], "remove_assets": []}
    # Under processing-context env var, Apply must fail closed with blocked_processing_context.
    monkeypatch.setenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", "no")
    code, blocked = fx.run("apply", "--consent", "--plan-id", plan["plan_id"], backend="mps")
    assert code == 2 and blocked["ok"] is False and blocked["reason"] == "blocked_processing_context"
    monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
    # Normal Setup Apply activates all four existing verified components and persists state.
    code, applied = fx.run("apply", "--consent", "--plan-id", plan["plan_id"], backend="mps")
    assert code == 0 and applied["ok"] is True and applied["errors"] == {}
    saved = setup.load_state(fx.base, fx.cache, "Darwin", "arm64")
    assert saved["selected"] == ["drum_separation", "normal_stems", "vocal_dereverb", "vocals_hq"]
    assert saved["ambiguous"] == []
    assert saved["backend"] == "mps"
    code, repeat = fx.run("plan", backend="mps")
    assert code == 0 and repeat["operations"] == {"runtime": {}, "models": {}, "remove_components": [], "remove_assets": []}


def test_intel_macos_restrictions_preserved(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(setup.platform, "machine", lambda: "x86_64")
    assert [c["id"] for c in setup.REGISTRY["components"] if setup.supported(c, "Darwin", "x86_64")] == ["normal_stems"]
    assert setup.supported_backends_for_host("Darwin", [{"vendor": "apple", "mps_available": True}], machine="x86_64") == ["cpu"]
    with pytest.raises(ValueError, match="backend_unverified"):
        setup.resolve_backend("mps", "Darwin", [{"vendor": "apple", "mps_available": True}], machine="x86_64")
    with pytest.raises(ValueError, match="platform_provision_unavailable"):
        setup.apply_selection(tmp_path, tmp_path / "m", setup.resolve(["normal_stems"], "Darwin", "x86_64"),
                              "Darwin", "x86_64", "cpu", None, lambda ev: None)
