"""DS-04 regression coverage for the third review's remaining findings (DS03-R01..R08)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

import pytest

from tests.ds03_support import ROOT, shell_function
from tests.test_ds02_remediation import _make_fake_pip_and_python_env, _make_wheel, _promote

INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
sys.path.insert(0, str(ROOT / "tools"))
import stemwerk_component_setup as setup  # noqa: E402
import stemwerk_wheel_cache as wc  # noqa: E402

ABI, PLAT = "cp312", "linux_x86_64"


# ---------------------------------------------------------------------------
# DS03-R02: terminal verification state survives a successful fallback
# ---------------------------------------------------------------------------

def _two_runtimes(base):
    for source in ("cpu", "rocm"):
        py = setup.drum_python(base, source)
        py.parent.mkdir(parents=True)
        py.touch()


@pytest.mark.parametrize("verify_only", [False, True])
@pytest.mark.parametrize("verdicts,expected", [
    ({"cpu": "model_integrity_failed", "rocm": None}, "model_integrity_failed"),
    ({"cpu": "model_load_failed", "rocm": None}, "model_load_failed"),
    ({"cpu": "pip_check_failed", "rocm": "model_integrity_failed"}, "model_integrity_failed"),
])
def test_successful_fallback_never_supersedes_terminal_verdict(tmp_path, verify_only, verdicts, expected):
    _two_runtimes(tmp_path)
    calls, receipts = [], {}

    def boot(base, cache, mode, backend, *, drum_source=None, verify_cpu=False):
        calls.append((mode, drum_source))
        if mode != "drumsep-verify-only":
            raise AssertionError("repair started after a terminal verdict")
        if verdicts[drum_source]:
            raise ValueError(verdicts[drum_source])
        return None

    with patch.object(setup, "bootstrap", side_effect=boot), patch.object(setup, "drum_identity", return_value="9" * 64):
        with pytest.raises(ValueError, match=expected):
            setup.ensure_drum_runtime(tmp_path, tmp_path / "models", "cpu", receipts, lambda e: None,
                                      verify_only=verify_only)
    assert calls == [("drumsep-verify-only", "cpu"), ("drumsep-verify-only", "rocm")]
    receipt = receipts["cpu"]
    assert receipt["status"] == "failed" and receipt["terminal"] is True and receipt["reason"] == expected
    assert set(receipt["sources"]) == {"cpu", "rocm"}
    assert receipt["sources"]["rocm"]["status"] == ("ok" if verdicts["rocm"] is None else "failed")


def test_first_healthy_source_verifies_and_records_its_own_receipt(tmp_path):
    _two_runtimes(tmp_path)
    calls, receipts = [], {}

    def boot(base, cache, mode, backend, *, drum_source=None, verify_cpu=False):
        calls.append(drum_source)

    with patch.object(setup, "bootstrap", side_effect=boot), patch.object(setup, "drum_identity", return_value="9" * 64):
        setup.ensure_drum_runtime(tmp_path, tmp_path / "models", "cpu", receipts, lambda e: None, verify_only=True)
    # DS-05: every existing source is verified; the preferred healthy source is recorded.
    assert calls == ["cpu", "rocm"] and receipts["cpu"]["status"] == "ok" and receipts["cpu"]["source"] == "cpu"
    assert receipts["cpu"]["sources"] == {"cpu": {"status": "ok"}, "rocm": {"status": "ok"}}


def test_repairable_primary_with_healthy_fallback_still_verifies(tmp_path):
    _two_runtimes(tmp_path)
    receipts = {}

    def boot(base, cache, mode, backend, *, drum_source=None, verify_cpu=False):
        if drum_source == "cpu":
            raise ValueError("pip_check_failed")

    with patch.object(setup, "bootstrap", side_effect=boot), patch.object(setup, "drum_identity", return_value="9" * 64):
        setup.ensure_drum_runtime(tmp_path, tmp_path / "models", "cpu", receipts, lambda e: None, verify_only=False)
    assert receipts["cpu"]["status"] == "ok" and receipts["cpu"]["source"] == "rocm"
    assert receipts["cpu"]["sources"]["cpu"] == {"status": "failed", "reason": "pip_check_failed"}


# ---------------------------------------------------------------------------
# DS03-R03: artifact conflicts are excluded at final selection (real pip)
# ---------------------------------------------------------------------------

def _manifest(root: Path, rows):
    (root / "payload-manifest.txt").write_text("".join(f"{rel}\t{size}\t{sha}\n" for rel, size, sha in rows))


def test_duplicate_manifest_rows_remove_an_already_staged_managed_copy(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    managed = _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    bundle = tmp_path / "bundle"
    other = _make_wheel(bundle / "drumsep-wheels", "audit-root", "1.0", extra_files={"audit_root/x.txt": "other"})
    _manifest(bundle, [
        (f"drumsep-wheels/{other.name}", other.stat().st_size, hashlib.sha256(other.read_bytes()).hexdigest()),
        (f"drumsep-wheels/{other.name}", other.stat().st_size, hashlib.sha256(managed.read_bytes()).hexdigest()),
    ])
    with pytest.raises(ValueError, match="wheelcache_artifact_conflict:audit_root-1.0-py3-none-any.whl"):
        wc.cache_and_install(str(py), cache, ["audit-root==1.0"], find_links=[other.parent], offline=True)
    assert not (tmp_path / "target_env/site/audit_root").exists()
    assert managed.exists(), "the managed cache entry is never mutated by a conflict"


def test_same_name_different_digest_across_sources_fails_the_transaction(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    bundle = tmp_path / "bundle"
    rival = _make_wheel(bundle / "drumsep-wheels", "audit-root", "1.0", extra_files={"audit_root/x.txt": "rival"})
    _manifest(bundle, [(f"drumsep-wheels/{rival.name}", rival.stat().st_size, hashlib.sha256(rival.read_bytes()).hexdigest())])
    with pytest.raises(ValueError, match="wheelcache_artifact_conflict"):
        wc.cache_and_install(str(py), cache, ["audit-root==1.0"], find_links=[rival.parent], offline=True)
    assert not (tmp_path / "target_env/site/audit_root").exists()


def test_managed_copy_conflicting_with_vendor_pin_is_not_installable(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    name = "audit_root-1.0-py3-none-any.whl"
    managed = _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    assert managed.name == name
    with patch.dict(wc._TRUSTED_VENDOR_WHEELS, {name: "0" * 64}):
        with pytest.raises(ValueError, match="wheelcache_artifact_conflict"):
            wc.cache_and_install(str(py), cache, ["audit-root==1.0"], offline=True)
    assert not (tmp_path / "target_env/site/audit_root").exists()


def test_unrelated_conflict_does_not_block_and_is_recorded(tmp_path):
    py = _make_fake_pip_and_python_env(tmp_path)
    cache = tmp_path / "wc"
    _promote(tmp_path, cache, "pypi", _make_wheel(tmp_path / "src", "audit-root", "1.0"))
    bundle = tmp_path / "bundle"
    rival = _make_wheel(bundle / "drumsep-wheels", "other-pkg", "1.0")
    _manifest(bundle, [(f"drumsep-wheels/{rival.name}", rival.stat().st_size, "1" * 64),
                       (f"drumsep-wheels/{rival.name}", rival.stat().st_size, "2" * 64)])
    result = wc.cache_and_install(str(py), cache, ["audit-root==1.0"], find_links=[rival.parent], offline=True)
    assert rival.name in result["conflicts"]
    assert [item["file"] for item in result["closure"]] == ["audit_root-1.0-py3-none-any.whl"]
    assert result["closure"][0]["source"] == "bucket:pypi"


def test_promotion_refuses_a_conflicted_filename(tmp_path):
    stage = tmp_path / "dl"
    whl = _make_wheel(stage, "audit-root", "1.0")
    bucket = tmp_path / "bucket"
    bucket.mkdir()
    with pytest.raises(ValueError, match="wheelcache_artifact_conflict"):
        wc.promote_downloaded_wheels(stage, bucket, ABI, PLAT, "pypi", conflicted={whl.name})
    assert list(bucket.iterdir()) == []


# ---------------------------------------------------------------------------
# DS03-R04: target-interpreter tag eligibility
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tag,expected", [
    ("cp313-abi3-linux_x86_64", False),
    ("cp312-abi3-linux_x86_64", True),
    ("cp38-abi3-manylinux_2_17_x86_64", True),
    ("cp312-cp312-manylinux_2_28_x86_64", True),
    ("cp313-cp313-manylinux_2_28_x86_64", False),
    ("cp312-cp311-linux_x86_64", False),
])
def test_approximate_tag_policy_respects_abi3_floor(tag, expected, monkeypatch):
    monkeypatch.setattr(wc, "_TARGET_TAGS", {})
    assert wc.wheel_matches_target(f"x-1.0-{tag}.whl", "cp312", "linux_x86_64") is expected


def test_exact_target_tags_decide_eligibility_when_known(monkeypatch):
    monkeypatch.setattr(wc, "_TARGET_TAGS", {})
    info = wc.python_target_info(sys.executable)
    plat = wc.normalize_platform(info["system"], info["machine"])
    wc.register_target_tags(info["abi"], plat, info["tags"])
    abi = info["abi"]
    minor = int(abi[3:])
    assert wc.wheel_matches_target(f"x-1.0-py3-none-any.whl", abi, plat)
    assert not wc.wheel_matches_target(f"x-1.0-cp3{minor + 1}-abi3-linux_x86_64.whl", abi, plat)
    assert not wc.wheel_matches_target(f"x-1.0-{abi}-{abi}-manylinux_2_999_x86_64.whl", abi, plat)
    assert not wc.wheel_matches_target(f"x-1.0-{abi}-{abi}-macosx_11_0_arm64.whl", abi, plat)


# ---------------------------------------------------------------------------
# DS03-R05: direct fallbacks refuse under the offline policy
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("offline,expect_pip", [("1", False), ("true", False), ("", True)])
def test_isolated_direct_pip_refuses_offline(tmp_path, offline, expect_pip):
    calls = tmp_path / "calls"
    py = tmp_path / "py"
    py.write_text(f"#!/bin/sh\necho \"$@\" >> {calls}\nexit 0\n")
    py.chmod(0o755)
    script = f"""set -u
LOG_FILE={str(tmp_path / 'log')!r}
STEMWERK_OFFLINE={offline!r}
log_step() {{ echo "$*" >> "$LOG_FILE"; }}
{shell_function('offline_policy_active')}
{shell_function('isolated_pip')}
isolated_pip {str(py)!r} install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1
echo "rc=$?"
"""
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout
    assert calls.exists() is expect_pip
    assert ("rc=0" in out) is expect_pip
    if not expect_pip:
        assert "offline_direct_pip_refused" in (tmp_path / "log").read_text()


# ---------------------------------------------------------------------------
# DS03-R06: origin-enforced, hash-pinned online acquisition
# ---------------------------------------------------------------------------

def _acquire_with_report(tmp_path, items, monkeypatch, arrive=None):
    vstage = tmp_path / "stage"
    vstage.mkdir(parents=True)
    dest = tmp_path / "dl"
    dest.mkdir()
    commands = []

    def fake(cmd, *, cwd, capture=False, guard=None):
        commands.append(cmd)
        if cmd[3] == "install":
            Path(cmd[cmd.index("--report") + 1]).write_text(json.dumps({"install": items}))
            return SimpleNamespace(returncode=0, stderr="", stdout="")
        for name, data in (arrive or {}).items():
            (dest / name).write_bytes(data)
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake)
    return commands, lambda: wc._acquire_online("py", vstage, dest, "https://pypi.org/simple", [], ["x"], no_deps=False)


def _item(url, sha="a" * 64, direct=False, name="x"):
    info = {"url": url}
    if sha:
        info["archive_info"] = {"hashes": {"sha256": sha}}
    return {"download_info": info, "is_direct": direct, "metadata": {"name": name, "version": "1.0"}}


@pytest.mark.parametrize("item,error", [
    (_item("https://evil.example/x-1.0-py3-none-any.whl"), "wheelcache_unauthorized_origin"),
    (_item("http://files.pythonhosted.org/x-1.0-py3-none-any.whl"), "wheelcache_unauthorized_origin"),
    (_item("https://evil.example/x-1.0-py3-none-any.whl", sha=None), "wheelcache_unauthorized_origin"),
    (_item("https://files.pythonhosted.org/x-1.0.tar.gz"), "wheelcache_unverified_source"),
    (_item("https://files.pythonhosted.org/x-1.0-py3-none-any.whl", direct=True), "wheelcache_direct_reference_rejected"),
    (_item("file:///elsewhere/x-1.0-py3-none-any.whl"), "wheelcache_unverified_source"),
])
def test_acquisition_refuses_before_any_download(tmp_path, monkeypatch, item, error):
    commands, acquire = _acquire_with_report(tmp_path, [item], monkeypatch)
    with pytest.raises(ValueError, match=error):
        acquire()
    assert [c[3] for c in commands] == ["install"]


def test_acquisition_downloads_exactly_the_validated_hashed_set(tmp_path, monkeypatch):
    data = b"wheel bytes"
    sha = hashlib.sha256(data).hexdigest()
    url = "https://files.pythonhosted.org/packages/x-1.0-py3-none-any.whl"
    commands, acquire = _acquire_with_report(tmp_path, [_item(url, sha)], monkeypatch,
                                             arrive={"x-1.0-py3-none-any.whl": data})
    records = acquire()
    # DS-05: requested source, effective hosts, published checksum and computed digest are separate fields.
    assert records == [{"name": "x", "version": "1.0", "url": url, "host": "files.pythonhosted.org",
                        "file": "x-1.0-py3-none-any.whl", "hash_source": "index", "published_sha256": sha,
                        "hash_authority": "pypi.org", "trust_on_first_use": False, "resolution_hosts": [],
                        "effective_hosts": [], "computed_sha256": sha, "sha256": sha}]
    download = commands[1]
    assert download[3] == "download" and "--require-hashes" in download and "--no-deps" in download
    commands, acquire = _acquire_with_report(tmp_path / "extra", [_item(url, sha)], monkeypatch,
                                             arrive={"x-1.0-py3-none-any.whl": data, "y-1.0-py3-none-any.whl": b"y"})
    with pytest.raises(ValueError, match="wheelcache_acquisition_mismatch"):
        acquire()


def test_unpublished_hash_is_fetched_only_from_the_validated_url_and_recorded(tmp_path, monkeypatch):
    data = b"setuptools bytes"
    url = "https://download.pytorch.org/whl/setuptools-81.0.0-py3-none-any.whl"
    item = _item(url, sha=None, name="setuptools")
    item["metadata"]["version"] = "81.0.0"
    commands, acquire = _acquire_with_report(tmp_path, [item], monkeypatch,
                                             arrive={"setuptools-81.0.0-py3-none-any.whl": data})
    commands.clear()
    monkeypatch.setattr(wc, "_allowed_artifact_hosts", lambda index: {"download.pytorch.org"})
    # DS-05: with no PyPI-published digest the artifact is explicitly trust-on-first-use.
    monkeypatch.setattr(wc, "_pypi_published_sha256", lambda guard, name, filename: None)
    records = acquire()
    assert records[0]["hash_source"] == "computed" and records[0]["sha256"] == hashlib.sha256(data).hexdigest()
    assert records[0]["trust_on_first_use"] is True and records[0]["published_sha256"] is None
    download = commands[-1]
    assert download[3] == "download" and "--no-index" in download and download[-1] == url
    assert "--require-hashes" not in download


def test_index_artifact_host_allowlists_are_explicit():
    assert wc._allowed_artifact_hosts("https://download.pytorch.org/whl/cpu") == {
        "download.pytorch.org", "download-r2.pytorch.org", "files.pythonhosted.org"}
    assert wc._allowed_artifact_hosts("https://mirror.example/simple") == {"mirror.example"}
    assert wc._allowed_artifact_hosts("https://pypi.org/simple") == {"pypi.org", "files.pythonhosted.org"}


def test_local_project_builds_only_from_the_verified_stage(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "pyproject.toml").write_text('[build-system]\nrequires = ["setuptools>=68", "wheel"]\n')
    assert wc._project_build_requirements(project) == ["setuptools>=68", "wheel"]
    seen = []
    monkeypatch.setattr(wc, "_run_pip", lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=1))
    with pytest.raises(ValueError):
        wc._build_local_project("py", project, tmp_path, tmp_path / "stage", offline=False,
                                index_url="https://pypi.org/simple")
    assert "--no-index" in seen[0] and "--index-url" not in seen[0]


# ---------------------------------------------------------------------------
# DS03-R01: builder closure satisfies every requirement specifier
# ---------------------------------------------------------------------------

def _builder_wheel(directory: Path, name: str, version: str, requires=()):
    dist = name.replace("-", "_")
    path = directory / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{dist}-{version}.dist-info/METADATA",
                    f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
                    + "".join(f"Requires-Dist: {r}\n" for r in requires))
    return path


def test_builder_adds_a_constrained_setuptools_beside_the_bootstrap_one(tmp_path, monkeypatch):
    pytest.importorskip("packaging")
    import build_linux_wheelhouse as builder
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version

    index = {"setuptools": ["84.2.1", "81.0.0"], "torch": ["2.12.0+cpu"], "filelock": ["4.3.2"]}
    deps = {"torch": ("setuptools<82", "filelock")}
    out = tmp_path / "house"
    out.mkdir()
    _builder_wheel(out, "setuptools", "84.2.1")
    downloads = []

    def fake_download(requirement, out_dir, spec):
        req = Requirement(requirement)
        name = req.name
        version = max((v for v in index[name] if SpecifierSet(str(req.specifier)).contains(Version(v))), key=Version)
        downloads.append(f"{name}=={version}")
        _builder_wheel(out_dir, name, version, deps.get(name, ()))

    monkeypatch.setattr(builder, "run_pip_download", fake_download)
    builder.build_closure(out, builder.SPECS[("drumsep", "cpu")],
                          [Requirement("setuptools"), Requirement("torch==2.12.0+cpu")], {"torch": "2.12.0+cpu"}, set())
    names = sorted(p.name for p in out.glob("setuptools-*.whl"))
    assert names == ["setuptools-81.0.0-py3-none-any.whl", "setuptools-84.2.1-py3-none-any.whl"]
    assert "setuptools==81.0.0" not in downloads[:1] and "torch==2.12.0+cpu" in downloads


def test_builder_drumsep_roots_and_pins_come_from_the_production_contract():
    import build_linux_wheelhouse as builder
    pins = builder.contract_pins(ROOT, "drumsep", "cpu")
    assert pins == {builder.canonicalize_name(line.split("==")[0]): line.split("==")[1]
                    for line in setup.drumsep_constraints_text("cpu").splitlines()}
    assert builder.contract_pins(ROOT, "main", "cpu") == {}


# ---------------------------------------------------------------------------
# Bundle identity: a DrumSep wheelhouse mismatch is fatal online too
# ---------------------------------------------------------------------------

def test_drumsep_wheelhouse_mismatch_is_fatal_even_online():
    drum = [{"wheelhouse": "drumsep-wheels", "backend": "cpu", "torch_slug": "cpu", "runtime": "drumsep"}]
    main = [{"wheelhouse": "wheels/main", "backend": "cuda", "torch_slug": "pypi.org-x", "runtime": "main"}]
    with pytest.raises(ValueError, match="wheelcache_bundle_bucket_mismatch:drumsep-wheels"):
        wc._check_bundle_identities(drum, "rocm6.4", None, offline=False)
    assert wc._check_bundle_identities(main, "cu128", None, offline=False)
    with pytest.raises(ValueError):
        wc._check_bundle_identities(main, "cu128", None, offline=True)
