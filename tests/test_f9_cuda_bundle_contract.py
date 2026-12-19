"""F9 (Q36/R20): the NVIDIA bundle follows the same runtime contract and lock as the online installer.

Before this, tools/build_linux_wheelhouse.py built the main CUDA wheelhouse with
torch 2.5.1 from PyPI and declared the torch bucket "pypi.org-...", which the
NVIDIA installer (cu128 under the runtime lock) refuses offline.
"""
import hashlib
import io
import json
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("packaging")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "scripts/reaper/_internal")]
import build_linux_variant_payload as payload  # noqa: E402
import build_linux_wheelhouse as builder  # noqa: E402
import stemwerk_component_setup as setup  # noqa: E402
import stemwerk_wheel_cache as wc  # noqa: E402

VARIANT = "offline-bundled-cuda-allmodels"


def _lock():
    return wc.load_runtime_lock("cu128", "cp312", "linux_x86_64")


def test_cuda_wheelhouse_follows_the_runtime_contract_and_its_lock():
    profile = setup.CUDA_PROFILE
    spec = builder.wheelhouse_spec(ROOT, "main", "cuda")
    pins = dict(r.split("==") for r in spec.requirements)
    assert spec.index_url == profile["index_url"] == "https://download.pytorch.org/whl/cu128"
    assert {n: pins[n] for n in builder.TORCH_REQUIREMENTS} == {n: profile[n] for n in builder.TORCH_REQUIREMENTS}
    assert {n: pins[n] for n in setup.CUDA_PROFILE_NON_TORCH_PINS} == {
        n: profile[n] for n in setup.CUDA_PROFILE_NON_TORCH_PINS}
    governed = {tuple(line.split("==")) for line in wc.runtime_lock_constraints(_lock()).splitlines()}
    assert governed <= set(pins.items())
    assert ("cuda-pathfinder", "1.6.0") in governed and ("triton", "3.6.0") in governed
    assert not any(r.startswith("torch==2.5.1") for r in spec.requirements)


def test_bundle_declares_the_bucket_the_nvidia_installer_selects():
    assert payload.wheelhouse_torch_slug(ROOT, "main", "cuda") == "cu128"
    assert payload.wheelhouse_torch_slug(ROOT, "drumsep", payload.drumsep_backend_for("cuda")) == "cu128"
    drum = builder.contract_pins(ROOT, "drumsep", "cuda")
    assert drum["torch"] == "2.10.0+cu128"
    assert drum["audio-separator"] == "0.34.1"
    assert drum["onnxruntime"] == "1.26.0"


def test_setup_accepts_the_cuda_bundle_offline_and_refuses_another_bucket(tmp_path):
    (tmp_path / "wheels/main").mkdir(parents=True)
    (tmp_path / "drumsep-wheels").mkdir()
    payload.write_bundle_identity(tmp_path / "bundle-identity.json", ROOT, VARIANT, payload.VARIANT_SPECS[VARIANT])
    payload.write_manifest(tmp_path / "payload-manifest.txt", tmp_path)
    houses = json.loads((tmp_path / "bundle-identity.json").read_text())["wheelhouses"]
    assert houses["wheels/main"] == {"backend": "cuda", "runtime": "main", "torch_slug": "cu128"}
    identity = wc._external_trust_records(tmp_path / "wheels/main")[2]
    assert wc._check_bundle_identities([identity], "pypi", "cu128", offline=True) == []
    assert wc._check_bundle_identities([identity], "cu128", None, offline=True) == []
    with pytest.raises(ValueError, match="wheelcache_bundle_bucket_mismatch:wheels/main:cu128:cpu"):
        wc._check_bundle_identities([identity], "cpu", None, offline=True)


def test_contract_and_lock_drift_stops_the_build(tmp_path):
    internal = tmp_path / "scripts/reaper/_internal"
    internal.mkdir(parents=True)
    shutil.copy(ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh", tmp_path / "scripts/reaper/")
    registry = json.loads((ROOT / "scripts/reaper/_internal/stemwerk_components.json").read_text())
    registry["cuda_profile"]["torch"] = "2.11.0+cu128"
    (internal / "stemwerk_components.json").write_text(json.dumps(registry))
    with pytest.raises(SystemExit, match="does not carry the contract's torch==2.11.0"):
        builder.main_cuda_pins(tmp_path)


def _synthetic_lock(tmp_path, *files):
    lock = {}
    for name, version, data in files:
        f = f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
        lock[f] = {"name": name, "version": version, "file": f, "sha256": hashlib.sha256(data).hexdigest(),
                   "url": f"https://files.pythonhosted.org/p/{f}", "host": "files.pythonhosted.org"}
    return lock


def test_locked_files_are_taken_only_from_the_lock_with_their_digest(tmp_path, monkeypatch):
    lock = _synthetic_lock(tmp_path, ("cuda-pathfinder", "1.6.0", b"locked"))
    served = {"bytes": b"locked"}
    monkeypatch.setattr(builder.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(served["bytes"]))
    house = tmp_path / "house"
    house.mkdir()
    builder.fetch_locked_wheels(house, lock, {"files.pythonhosted.org"})
    assert (house / "cuda_pathfinder-1.6.0-py3-none-any.whl").read_bytes() == b"locked"
    # present with the locked digest: kept, nothing fetched
    monkeypatch.setattr(builder.urllib.request, "urlopen", lambda url, timeout: pytest.fail("fetched again"))
    builder.fetch_locked_wheels(house, lock, {"files.pythonhosted.org"})
    # same name, other bytes in the house: refused
    (house / "cuda_pathfinder-1.6.0-py3-none-any.whl").write_bytes(b"pypi build")
    with pytest.raises(SystemExit, match="is not the locked artifact"):
        builder.fetch_locked_wheels(house, lock, {"files.pythonhosted.org"})
    # other bytes from the URL, or an unapproved host: refused, nothing left behind
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(builder.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b"tampered"))
    with pytest.raises(SystemExit, match="does not have the locked SHA-256"):
        builder.fetch_locked_wheels(empty, lock, {"files.pythonhosted.org"})
    with pytest.raises(SystemExit, match="not on an approved host"):
        builder.fetch_locked_wheels(empty, lock, {"download.pytorch.org"})
    assert list(empty.iterdir()) == []


def test_a_house_with_a_protected_distribution_outside_the_lock_is_refused(tmp_path):
    lock = _synthetic_lock(tmp_path, ("cuda-pathfinder", "1.6.0", b"locked"))
    house = tmp_path / "house"
    house.mkdir()
    (house / "cuda_pathfinder-1.6.0-py3-none-any.whl").write_bytes(b"locked")
    (house / "six-1.17.0-py2.py3-none-any.whl").write_bytes(b"plain")
    builder.check_main_cuda_house(house, lock, wc._runtime_lock_governs)
    (house / "cuda_pathfinder-1.10.0-py3-none-any.whl").write_bytes(b"newer")
    with pytest.raises(SystemExit, match="outside the runtime lock"):
        builder.check_main_cuda_house(house, lock, wc._runtime_lock_governs)
    (house / "cuda_pathfinder-1.10.0-py3-none-any.whl").unlink()
    (house / "cuda_pathfinder-1.6.0-py3-none-any.whl").unlink()
    with pytest.raises(SystemExit, match="locked files missing"):
        builder.check_main_cuda_house(house, lock, wc._runtime_lock_governs)


@pytest.mark.skipif(sys.version_info[:2] != (3, 12), reason="the CUDA wheelhouse is built with CPython 3.12")
@pytest.mark.parametrize("planned,error", [("1.6.0", None), ("1.10.0", "not in the runtime lock")])
def test_a_governed_plan_item_is_never_downloaded_and_must_be_locked(tmp_path, monkeypatch, planned, error):
    lock = _synthetic_lock(tmp_path, ("cuda-pathfinder", "1.6.0", b"locked"))
    house = tmp_path / "house"
    house.mkdir()
    downloads = []

    def fake_run(cmd, check):
        if "--dry-run" in cmd:
            assert "-c" in cmd and "cuda-pathfinder==1.6.0\n" in Path(cmd[cmd.index("-c") + 1]).read_text()
            Path(cmd[cmd.index("--report") + 1]).write_text(json.dumps({"install": [
                {"metadata": {"name": "cuda-pathfinder", "version": planned},
                 "download_info": {"url": f"https://files.pythonhosted.org/p/cuda_pathfinder-{planned}-py3-none-any.whl"}},
                {"metadata": {"name": "six", "version": "1.17.0"},
                 "download_info": {"url": "https://files.pythonhosted.org/p/six-1.17.0-py2.py3-none-any.whl",
                                   "archive_info": {"hashes": {"sha256": hashlib.sha256(b"six").hexdigest()}}}},
            ]}))
        else:
            downloads.append(cmd[-1])
            (house / "six-1.17.0-py2.py3-none-any.whl").write_bytes(b"six")

    monkeypatch.setattr(builder.subprocess, "run", fake_run)
    pins = {"cuda-pathfinder": "1.6.0", "six": "1.17.0", "torch": "2.10.0+cu128", "torchvision": "0.25.0+cu128",
            "torchaudio": "2.10.0+cu128"}
    if error:
        with pytest.raises(SystemExit, match=error):
            builder.download_main_cuda(house, pins, lock, wc._runtime_lock_governs)
    else:
        builder.download_main_cuda(house, pins, lock, wc._runtime_lock_governs)
    assert all(not d.startswith("cuda-pathfinder") for d in downloads)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["house"]
