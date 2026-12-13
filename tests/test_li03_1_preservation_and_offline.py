import hashlib
import json
from pathlib import Path
import socket
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup
import stemwerk_wheel_cache as wheel_cache

from tests.test_ds03_contracts import make_wheel


def _tree_receipt(root):
    return [
        (
            path.relative_to(root).as_posix(),
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_size,
            path.stat().st_mtime_ns,
            path.stat().st_ctime_ns,
        )
        for path in sorted(root.rglob("*"))
        if path.is_file()
    ]


def test_unowned_model_file_is_byte_preserved_and_outside_readiness(tmp_path, monkeypatch):
    cache = tmp_path / "models"
    cache.mkdir()
    unowned = cache / "download_checks.json"
    original = b'{"unowned": true}\n'
    unowned.write_bytes(original)
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")

    plan = setup.make_plan([], cache, "Linux", "x86_64")
    rows = setup.readiness(plan, {"main": {"cpu": True}})
    setup.retire_assets(cache, setup.removable(plan, setup.resolve([], "Linux", "x86_64"), set()))

    assert unowned.read_bytes() == original
    assert unowned.name not in plan["assets"]
    assert rows["normal_stems"]["cpu"] == "ready"
    assert unowned.name not in setup.removable(plan, plan, set())


def test_offline_exact_wheel_cache_hit_succeeds_without_mutation(tmp_path):
    cache = tmp_path / "wheelcache"
    stage = tmp_path / "input"
    wheel = make_wheel(stage, "julius", "0.2.8")
    bucket = wheel_cache.bucket_dir(cache, "cp312", "linux_x86_64", "cpu")
    bucket.mkdir(parents=True)
    wheel_cache.promote_downloaded_wheels(stage, bucket, "cp312", "linux_x86_64", "cpu")
    before = _tree_receipt(tmp_path)

    result = wheel_cache.require_offline_exact_wheels(
        ["julius==0.2.8"],
        cache_root=cache,
        py_abi="cp312",
        platform="linux_x86_64",
        backend="cpu",
    )

    assert result["ok"] is True
    assert result["matched_bytes"] == (bucket / wheel.name).stat().st_size
    assert _tree_receipt(tmp_path) == before


def test_offline_missing_exact_wheel_refuses_before_socket_stage_or_state_change(tmp_path, monkeypatch):
    cache = tmp_path / "wheelcache"
    state = tmp_path / "state/components.json"
    state.parent.mkdir()
    state.write_text(json.dumps({"drum_verification": {"cpu": {"identity": "a" * 64}}}), encoding="utf-8")
    before = _tree_receipt(tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError("network or staging attempted")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(setup.tempfile, "TemporaryDirectory", forbidden)

    with pytest.raises(ValueError, match="^wheelcache_offline_miss:julius==0.2.8$"):
        wheel_cache.require_offline_exact_wheels(
            ["julius==0.2.8"],
            cache_root=cache,
            py_abi="cp312",
            platform="linux_x86_64",
            backend="cpu",
        )

    assert _tree_receipt(tmp_path) == before
    assert not (tmp_path / ".venv-drumsep.next").exists()


def test_offline_legacy_wheel_does_not_satisfy_new_exact_target(tmp_path):
    cache = tmp_path / "wheelcache"
    stage = tmp_path / "input"
    make_wheel(stage, "julius", "0.2.7")
    bucket = wheel_cache.bucket_dir(cache, "cp312", "linux_x86_64", "cpu")
    bucket.mkdir(parents=True)
    wheel_cache.promote_downloaded_wheels(stage, bucket, "cp312", "linux_x86_64", "cpu")
    before = _tree_receipt(tmp_path)

    with pytest.raises(ValueError, match="wheelcache_offline_miss:julius==0.2.8"):
        wheel_cache.require_offline_exact_wheels(
            ["julius==0.2.8"],
            cache_root=cache,
            py_abi="cp312",
            platform="linux_x86_64",
            backend="cpu",
        )

    assert _tree_receipt(tmp_path) == before
