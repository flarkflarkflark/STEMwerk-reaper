"""Contract coverage for Component Setup with an inert provisioning boundary."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"))
import stemwerk_component_setup as setup

SELECTED = "normal_stems,drum_separation,vocals_hq"
ADAPTER = {"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "compute_capability": "8.6"}
DRUM_ID = "a" * 64
INSTALL_MODEL = setup.provision.install_model


class SetupFixture:
    def __init__(self, base, monkeypatch, capsys):
        self.base = base
        self.cache = base / "models"
        self.source = base / "local"
        self.bundle = base / "bundled"
        self.cache.mkdir()
        self.source.mkdir()
        self.bundle.mkdir()
        self.monkeypatch = monkeypatch
        self.capsys = capsys
        self.repairable_failure = False
        self.calls = []
        self.probes = {"main": {"cuda": True, "cpu": True}, "viperx": {"cuda": True},
                       "drum_sources": {"cpu": {"cpu": True}}}
        mock = monkeypatch.setattr
        monkeypatch.delenv("STEMWERK_PROCESSING_MAY_DOWNLOAD", raising=False)
        mock(setup.platform, "system", lambda: "Linux")
        mock(setup.platform, "machine", lambda: "x86_64")
        if not hasattr(setup, "drum_v2"):
            import stemwerk_drum_identity as drum_v2_mod
            mock(setup, "drum_v2", drum_v2_mod, raising=False)
        mock(setup, "detected_cuda", lambda: [ADAPTER])
        mock(setup, "detected_amd", lambda: [])
        mock(setup, "runtime_probes", lambda *_: self.probes)
        mock(setup, "drum_identity", lambda *args, **kwargs: DRUM_ID)
        mock(setup, "asset_status", self.asset_status)
        mock(setup, "bundled_models", lambda _: self.bundle)
        mock(setup, "_bootstrap_process", self.bootstrap)
        mock(setup.subprocess, "Popen", lambda *a, **k: pytest.fail("live subprocess"))
        mock(setup.provision, "install_model", lambda *a, **k: pytest.fail("model acquisition"))
        self.runtime(".venv")
        drum = self.runtime(".venv-drumsep")
        self.runtime("python")
        (base / "wheelcache").mkdir()
        (base / "wheelcache/sentinel").write_bytes(b"wheel fixture")
        (base / "state").mkdir()
        (base / "state/drumsep_runtime.env").write_text(
            f"STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\nDRUMSEP_PYTHON={drum}\n"
        )
        self.assets = {}
        plan = setup.resolve(SELECTED.split(","), "Linux", "x86_64")
        for model in plan["models"]:
            spec = setup.MODELS[model]
            entries = []
            for item in spec["assets"]:
                name = item["file"]
                contents = name.encode()
                self.assets[name] = contents
                entries.append({**item, "size": len(contents), "sha256": hashlib.sha256(contents).hexdigest()})
                folder = self.source if model == "vocals_hq" else self.cache
                (folder / name).write_bytes(contents)
            monkeypatch.setitem(setup.MODELS, model, {**spec, "assets": entries})
        setup.save_state(base, {
            "schema": 1, "selected": ["normal_stems", "drum_separation"], "backend_mode": "auto",
            "backend": "cuda", "owned": sorted(p.name for p in self.cache.iterdir()), "ambiguous": [],
            "drum_verification": {"cpu": {"status": "ok", "source": "cpu", "identity": DRUM_ID}},
            "component_verification": {"normal_stems": {"status": "ok", "backend": "cuda"},
                                       "drum_separation": {"status": "ok", "backend": "cpu"}},
        })

    def runtime(self, name):
        python = self.base / name / "bin/python"
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_bytes(name.encode())
        return python

    def asset_status(self, path, asset):
        if not path.is_file():
            return "missing"
        return "ok" if path.read_bytes() == self.assets[path.name] else "invalid"

    def bootstrap(self, base, cache, mode, backend, **kwargs):
        assert (base, cache) == (self.base, self.cache)
        assert backend == ("cuda" if mode == "component-main" else "cpu")
        self.calls.append(mode)
        if mode == "drumsep-verify-only":
            if self.repairable_failure:
                raise ValueError("pip_check_failed")
        elif mode == "component-main":
            self.runtime(".venv")
            self.probes["main"]["cuda"] = True
        elif mode == "drumsep-runtime":
            self.repairable_failure = False
            self.runtime(".venv-drumsep")
        else:
            pytest.fail(f"unexpected bootstrap: {mode}")

    def command(self, action, *options, selected=SELECTED, backend="auto"):
        self.monkeypatch.setattr(sys, "argv", ["setup", action, "--base", str(self.base),
                                             "--models", str(self.cache), "--selected", selected,
                                             "--backend", backend, *options])
        code = setup.main()
        payload = [json.loads(row) for row in self.capsys.readouterr().out.splitlines()]
        return code, payload[-1]

    def folder(self):
        """The check and the apply are given the same folder, as every real caller does."""
        return ["--local-source", str(self.source) + "/"]

    def plan(self, **kwargs):
        code, result = self.command("plan", *self.folder(), **kwargs)
        assert code == 0, result
        return result

    def apply(self, plan, **kwargs):
        return self.command("apply", "--consent", "--plan-id", plan["plan_id"], *self.folder(), **kwargs)

    def contents(self, *folders):
        return {str(path.relative_to(self.base)): path.read_bytes()
                for folder in folders for path in (self.base / folder).rglob("*") if path.is_file()}


@pytest.fixture
def fixture(tmp_path, monkeypatch, capsys):
    return SetupFixture(tmp_path, monkeypatch, capsys)


def test_model_only_plan_never_falls_through_to_drum_repair(fixture):
    approved = fixture.plan()
    assert approved["operations"]["runtime"] == {}
    before = fixture.contents(".venv", ".venv-drumsep", "python", "wheelcache", "models")
    fixture.repairable_failure = True
    code, result = fixture.apply(approved)
    assert code == 2 and result["reason"] == "replan_required"
    assert result["replan"] == {"cause": "runtime_repair", "component": "drum_separation",
                                "verification_reason": "pip_check_failed"}
    assert fixture.calls == ["drumsep-verify-only"]
    assert fixture.contents(".venv", ".venv-drumsep", "python", "wheelcache", "models") == before

    revised = fixture.plan()
    assert revised["operations"]["runtime"]["drum_separation"] == {
        "mode": "drumsep-runtime", "backend": "cpu", "action": "repair",
    }
    assert revised["storage_estimate"]["runtime_needed"]
    assert fixture.apply(approved)[1]["replan"] == {"cause": "plan_changed"}
    assert fixture.command("apply", "--plan-id", revised["plan_id"])[1]["reason"] == "declined_no_consent"
    assert fixture.calls == ["drumsep-verify-only"]
    assert fixture.apply(revised)[0] == 0
    assert fixture.calls == ["drumsep-verify-only", "drumsep-verify-only", "drumsep-runtime"]


def test_main_runtime_drift_requires_a_new_plan_under_the_lock(fixture, monkeypatch):
    approved = fixture.plan()
    fixture.probes["main"]["cuda"] = False

    def probes(*_):
        fd = os.open(fixture.base, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        return fixture.probes

    monkeypatch.setattr(setup, "runtime_probes", probes)
    before = fixture.contents(".venv", ".venv-drumsep", "python", "wheelcache", "models", "state")
    code, result = fixture.apply(approved)
    assert code == 2 and result["replan"] == {"cause": "plan_changed"}
    assert fixture.calls == []
    assert fixture.contents(".venv", ".venv-drumsep", "python", "wheelcache", "models", "state") == before


def test_main_runtime_call_site_rechecks_authorization(fixture, monkeypatch):
    approved = fixture.plan()
    verify = setup.verify_models

    def verify_with_drift(*args):
        verify(*args)
        if args[2] == "normal_stems":
            fixture.probes["main"]["cuda"] = False

    monkeypatch.setattr(setup, "verify_models", verify_with_drift)
    before = fixture.contents(".venv", ".venv-drumsep", "python", "wheelcache", "models")
    code, result = fixture.apply(approved)
    assert code == 2 and result["replan"] == {"cause": "runtime_repair", "component": "normal_stems"}
    assert fixture.calls == ["drumsep-verify-only"]
    assert fixture.contents(".venv", ".venv-drumsep", "python", "wheelcache", "models") == before


@pytest.mark.parametrize("operation", ["install", "repair"])
def test_explicit_main_runtime_authorization(fixture, operation):
    if operation == "install":
        (fixture.base / ".venv/bin/python").unlink()
    fixture.probes["main"]["cuda"] = False
    approved = fixture.plan(selected="normal_stems,drum_separation")
    assert approved["operations"]["runtime"] == {
        "normal_stems": {"mode": "component-main", "backend": "cuda", "action": operation},
    }
    assert approved["storage_estimate"]["runtime_needed"]
    assert fixture.command("apply", "--consent", selected="normal_stems,drum_separation")[1]["replan"] == {
        "cause": "missing_plan_authorization"
    }
    assert fixture.calls == []
    assert fixture.apply(approved, selected="normal_stems,drum_separation")[0] == 0
    assert fixture.calls == ["drumsep-verify-only", "component-main"]


@pytest.mark.parametrize("planned_with_folder", [True, False])
def test_apply_refuses_a_plan_made_for_another_model_folder(fixture, planned_with_folder):
    """Copying from a folder and downloading are different plans; approval does not carry over."""
    planned = fixture.folder() if planned_with_folder else []
    code, approved = fixture.command("plan", *planned)
    assert code == 0, approved
    before = fixture.contents("models", "local")
    code, result = fixture.command("apply", "--consent", "--plan-id", approved["plan_id"],
                                   *([] if planned_with_folder else fixture.folder()))
    assert code == 2 and result["replan"] == {"cause": "plan_changed"}
    assert fixture.calls == [] and fixture.contents("models", "local") == before


def test_healthy_model_import_and_no_change_verification(fixture):
    plan = fixture.plan()
    assert not plan["operations"]["runtime"]
    assert not plan["storage_estimate"]["runtime_needed"]
    assert plan["storage_estimate"]["model_download_bytes"] == 0
    before = fixture.contents("models", ".venv", ".venv-drumsep", "python", "wheelcache")
    assert fixture.apply(plan)[0] == 0
    after = fixture.contents("models", ".venv", ".venv-drumsep", "python", "wheelcache")
    assert {key: after[key] for key in before} == before
    assert after.keys() - before.keys() == {f"models/{path.name}" for path in fixture.source.iterdir()}
    plan = fixture.plan()
    assert not any(plan["operations"].values())
    assert fixture.apply(plan)[0] == 0
    assert fixture.calls == ["drumsep-verify-only", "drumsep-verify-only"]
    assert fixture.contents("models", ".venv", ".venv-drumsep", "python", "wheelcache") == after


def test_explicit_dedicated_drum_runtime_install(fixture):
    (fixture.base / ".venv-drumsep/bin/python").unlink()
    plan = fixture.plan(selected="normal_stems,drum_separation")
    assert plan["operations"]["runtime"]["drum_separation"] == {
        "mode": "drumsep-runtime", "backend": "cpu", "action": "install",
    }
    assert fixture.apply(plan, selected="normal_stems,drum_separation")[0] == 0
    assert fixture.calls == ["drumsep-runtime"]


def test_plan_id_binds_removal_backend_and_offline_policy(fixture, monkeypatch):
    unchanged = fixture.plan(selected="normal_stems,drum_separation")
    model_snapshot = fixture.contents("models")
    assert fixture.apply(unchanged, selected="normal_stems")[1]["replan"]["cause"] == "plan_changed"
    assert fixture.apply(unchanged, selected="normal_stems,drum_separation", backend="cpu")[1]["replan"]["cause"] == "plan_changed"
    with monkeypatch.context() as environment:
        environment.setenv("STEMWERK_OFFLINE", "1")
        online_plan = fixture.apply(unchanged, selected="normal_stems,drum_separation")
        assert online_plan[1]["replan"]["cause"] == "plan_changed"
    assert fixture.calls == [] and fixture.contents("models") == model_snapshot
    removal = fixture.plan(selected="normal_stems")
    assert removal["operations"]["remove_components"] == ["drum_separation"]
    assert len(removal["operations"]["remove_assets"]) == 2
    assert fixture.apply(removal, selected="normal_stems")[0] == 0
    assert fixture.calls == []


@pytest.mark.parametrize("disappears", [False, True])
def test_bundled_model_does_not_authorize_an_offline_download(fixture, monkeypatch, disappears):
    monkeypatch.setenv("STEMWERK_OFFLINE", "1")
    name = "htdemucs.yaml"
    (fixture.cache / name).unlink()
    candidate = fixture.bundle / name
    candidate.write_bytes(fixture.assets[name])
    plan = fixture.plan(selected="normal_stems")
    assert plan["operations"]["models"][name]["source"] == "bundled"
    assert plan["storage_estimate"]["model_download_bytes"] == 0
    if disappears:
        new_attempt = setup.new_provisioning_attempt

        def remove_bundle(*args):
            candidate.unlink()
            return new_attempt(*args)

        monkeypatch.setattr(setup, "new_provisioning_attempt", remove_bundle)
    code, output = fixture.apply(plan, selected="normal_stems")
    if disappears:
        assert code == 2 and output["replan"]["cause"] == "model_source_changed"
        assert not (fixture.cache / name).exists()
    else:
        assert code == 0 and (fixture.cache / name).read_bytes() == fixture.assets[name]
    assert fixture.calls == []


def test_explicit_download_plan_allows_only_the_planned_model(fixture, monkeypatch):
    monkeypatch.delenv("STEMWERK_OFFLINE", raising=False)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    name = "htdemucs.yaml"
    (fixture.cache / name).unlink()
    plan = fixture.plan(selected="normal_stems")
    assert plan["operations"]["models"][name]["source"] == "download"
    attempted = []

    def fixture_download(model, consent, **kwargs):
        attempted.append((model, consent))
        assert kwargs["approved_downloads"] == {name: "missing"}
        (fixture.cache / name).write_bytes(fixture.assets[name])
        return {"status": "installed"}

    monkeypatch.setattr(setup.provision, "install_model", fixture_download)
    assert fixture.apply(plan, selected="normal_stems")[0] == 0
    assert attempted == [("normal.fast", "normal.fast")]
    assert fixture.calls == []


def test_offline_plan_does_not_acquire_an_unbundled_model(fixture, monkeypatch):
    monkeypatch.setenv("STEMWERK_OFFLINE", "1")
    (fixture.cache / "htdemucs.yaml").unlink()
    plan = fixture.plan(selected="normal_stems")
    code, result = fixture.apply(plan, selected="normal_stems")
    assert code == 2 and result["errors"] == {"normal_stems": "model_download_offline"}
    assert fixture.calls == []


def test_download_boundary_rejects_late_expansion_before_opening_network(fixture, monkeypatch):
    monkeypatch.delenv("STEMWERK_OFFLINE", raising=False)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    (fixture.cache / "htdemucs.yaml").unlink()
    plan = fixture.plan(selected="normal_stems")
    model = setup.MODELS["normal.fast"]
    extra = next(asset["file"] for asset in model["assets"] if asset["file"] != "htdemucs.yaml")
    snapshot = fixture.contents("models")

    def late_inventory(catalog, spec, directory):
        return [
            {"file": asset["file"], "path": str(Path(directory) / asset["file"]),
             "state": "invalid" if asset["file"] == extra else "missing"}
            for asset in spec["assets"]
        ]

    monkeypatch.setattr(setup.provision, "install_model", INSTALL_MODEL)
    monkeypatch.setattr(setup.provision, "_model_problems", lambda *_: [])
    monkeypatch.setattr(setup.provision, "_url_problems", lambda *_: [])
    monkeypatch.setattr(setup.provision, "inspect_model", late_inventory)
    monkeypatch.setattr(setup.provision, "build_opener", lambda *_: pytest.fail("unapproved download"))
    code, result = fixture.apply(plan, selected="normal_stems")
    assert code == 2 and result.get("replan", {}).get("cause") == "models_changed", result
    assert fixture.contents("models") == snapshot


@pytest.mark.parametrize("language", ["en", "nl", "de"])
def test_gui_requires_a_second_confirmation_for_the_revised_plan(language):
    root = Path(__file__).resolve().parents[1]
    subprocess.run(["lua", str(root / "tests/support/run_modular_setup_headless.lua"),
                    str(root), language, "classic", "light", "", "apply_replan"], check=True)


# An earlier STEMwerk left a working Kit Split that this Setup never checked.
KIT = "normal_stems,drum_separation"


def forget_kit_split(fixture, **report):
    state = setup.load_state(fixture.base, fixture.cache, "Linux", "x86_64")
    setup.save_state(fixture.base, {**state, "selected": ["normal_stems"], "drum_verification": {},
                                    "component_verification": {"normal_stems": {"status": "ok", "backend": "cuda"}}})
    fixture.probes["drum_dependency_consistency"] = {"cpu": {"ok": True, **report}}


@pytest.mark.parametrize("report", [{}, {"legacy_julius_candidate": True}])
def test_an_unchecked_kit_split_is_checked_and_nothing_is_installed(fixture, report):
    forget_kit_split(fixture, **report)
    plan = fixture.plan(selected=KIT)
    assert plan["check_first"] == ["drum_separation"] and plan["verify_only"] is False
    before = fixture.contents(".venv", ".venv-drumsep", "models")
    code, result = fixture.apply(plan, selected=KIT)
    assert code == 0, result
    assert fixture.calls == ["drumsep-verify-only"]
    assert fixture.contents(".venv", ".venv-drumsep", "models") == before
    after = fixture.plan(selected=KIT)
    assert after["readiness"]["drum_separation"]["cpu"] == "ready" and after["check_first"] == []


def test_a_failed_check_is_repaired_in_the_same_run(fixture):
    forget_kit_split(fixture)
    plan = fixture.plan(selected=KIT)
    fixture.repairable_failure = True
    assert fixture.apply(plan, selected=KIT)[0] == 0
    assert fixture.calls == ["drumsep-verify-only", "drumsep-runtime"]


def test_a_known_defect_is_announced_as_a_repair(fixture):
    forget_kit_split(fixture, ok=False)
    plan = fixture.plan(selected=KIT)
    assert plan["operations"]["runtime"]["drum_separation"]["action"] == "repair"
    assert plan["check_first"] == []


@pytest.mark.parametrize("lang", ["en", "nl", "de"])
def test_the_screen_announces_the_check_and_not_a_repair(lang):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["lua", str(root / "tests/support/run_modular_setup_headless.lua"), str(root), lang,
                             "classic", "dark", "", "check_first"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
