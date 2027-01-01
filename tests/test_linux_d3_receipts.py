"""Filesystem changes, backend binding and migration transactions specific to D3."""
import fcntl
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"))
import stemwerk_component_setup as setup

d3 = setup.drum_v2


@pytest.mark.parametrize("source,backend", [("cpu", "cpu"), ("cuda", "cuda"), ("cuda", "cpu"),
                                             ("rocm", "rocm"), ("rocm", "cpu")])
def test_stamp_and_backend_binding(tmp_path, monkeypatch, source, backend):
    python = setup.drum_python(tmp_path, source)
    python.parent.mkdir(parents=True)
    python.write_bytes(b"interpreter")
    volume = ["ext4", "stable"]
    monkeypatch.setattr(d3, "object_id", lambda fd: list(volume))
    mode = "primary" if source == backend else "auxiliary_cpu"

    def identity():
        return d3.bind_receipt(setup.drum_identity(tmp_path, tmp_path, source, stable=True), source, backend, mode)

    first = identity()
    assert first == identity()
    volume.append("substituted")
    assert first != identity()
    volume.pop()
    duplicate = python.with_suffix(".new")
    duplicate.write_bytes(python.read_bytes())
    os.replace(duplicate, python)
    assert first != identity()
    with pytest.raises(ValueError):
        d3.bind_receipt(None, source, backend, mode)
    assert d3.bind_receipt(first, source, backend, mode) != d3.bind_receipt(first, source, "other", mode)


@pytest.fixture
def cpu_state(tmp_path, monkeypatch):
    (tmp_path / "state").mkdir()
    python = setup.drum_python(tmp_path, "cpu")
    python.parent.mkdir(parents=True)
    python.touch()
    setup.drum_marker_path(tmp_path, "cpu").write_text("STATUS=ok\nDRUMSEP_MODEL_STATUS=ok\n")
    receipt = {"status": "ok", "source": "cpu", "identity": setup.drum_identity(tmp_path, tmp_path, "cpu")}
    state = {"schema": 1, "selected": ["drum_separation"], "drum_verification": {"cpu": receipt},
             "drum_runtime": "cuda"}
    setup.save_state(tmp_path, state)
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(d3, "object_id", lambda fd: ["uuid", "test"])
    return tmp_path, tmp_path / "state" / setup.STATE_NAME


def test_atomic_migration_repeats_read_only(cpu_state):
    base, file = cpu_state
    assert setup.migrate_drum_receipts(base, base, None) == 1
    original = file.read_bytes()
    assert setup.migrate_drum_receipts(base, base, None) == 0
    assert file.read_bytes() == original
    state = json.loads(original)
    assert state["drum_runtime"] == "cuda"
    assert setup.verified_drum_source(base, base, state, "cpu") == ("cpu", None)
    state["drum_verification"]["cpu"]["verified_backend"] = "rocm"
    assert setup.verified_drum_source(base, base, state, "cpu")[0] is None


def test_unsupported_fs_falls_back_only_for_new_receipts_and_never_downgrades_v2(tmp_path, monkeypatch):
    (tmp_path / "state").mkdir()
    python = setup.drum_python(tmp_path, "rocm")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"py")
    setup.drum_marker_path(tmp_path, "rocm").write_text("STATUS=ok\nDRUMSEP_ROCM_MODEL_STATUS=ok\n")
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(setup, "bootstrap", lambda *a, **kw: "ok")

    def unsupported(fd):
        raise d3.UnsupportedFilesystemError("filesystem_identity_unavailable")

    monkeypatch.setattr(d3, "object_id", unsupported)
    # New receipt on unsupported Linux FS (e.g. XFS/F2FS/tmpfs) falls back to legacy v1.
    receipts = {}
    setup.ensure_drum_runtime(tmp_path, tmp_path, "rocm", receipts, lambda e: None, verify_only=True)
    assert "identity_version" not in receipts["rocm"]
    assert setup.verified_drum_source(tmp_path, tmp_path, {"drum_verification": receipts}, "rocm") == ("rocm", None)
    # Migration leaves legacy v1 receipt untouched on unsupported FS.
    setup.save_state(tmp_path, {"schema": 1, "selected": ["drum_separation"], "drum_verification": receipts})
    state_file = tmp_path / "state" / setup.STATE_NAME
    before = state_file.read_bytes()
    assert setup.migrate_drum_receipts(tmp_path, tmp_path, None) == 0
    assert state_file.read_bytes() == before
    # Existing v2 receipt is NEVER silently downgraded to v1.
    v2_receipts = {"rocm": {"status": "ok", "source": "rocm", "identity_version": 2,
                            "verified_backend": "rocm", "verification_mode": "primary",
                            "identity": "a" * 64}}
    assert setup.verified_drum_source(tmp_path, tmp_path, {"drum_verification": v2_receipts}, "rocm") == (
        None, "runtime_identity_unavailable")
    with pytest.raises(ValueError, match="runtime_identity_unavailable"):
        setup.ensure_drum_runtime(tmp_path, tmp_path, "rocm", v2_receipts, lambda e: None, verify_only=True)


def test_unreadable_fs_identity_never_falls_back(tmp_path, monkeypatch):
    python = setup.drum_python(tmp_path, "rocm")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"py")
    monkeypatch.setattr(setup, "bootstrap", lambda *a, **kw: "ok")

    def unreadable(fd):
        raise ValueError("filesystem_identity_unavailable")

    monkeypatch.setattr(d3, "object_id", unreadable)
    with pytest.raises(ValueError, match="filesystem_identity_unavailable"):
        setup.ensure_drum_runtime(tmp_path, tmp_path, "rocm", {}, lambda e: None, verify_only=True)


def test_migration_allows_legacy_julius_027_variation(cpu_state):
    base, file = cpu_state
    site = setup.drum_python(base, "cpu").parent.parent / "lib/python3.12/site-packages"
    dist = site / "julius-0.2.7.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text("Name: julius\nVersion: 0.2.7\n")
    (dist / "RECORD").write_text("julius/__init__.py,,\n")
    legacy = {"status": "ok", "source": "cpu", "identity": setup.drum_identity(base, base, "cpu"),
              "dependency_contract": "drumsep-mdxc-legacy-julius-0.2.7"}
    setup.save_state(base, {"schema": 1, "selected": ["drum_separation"], "drum_verification": {"cpu": legacy}})
    assert setup.migrate_drum_receipts(base, base, None) == 1
    migrated = json.loads(file.read_text())["drum_verification"]["cpu"]
    assert migrated["identity_version"] == 2
    assert migrated["dependency_contract"] == "drumsep-mdxc-legacy-julius-0.2.7"


@pytest.mark.parametrize("fault", ["corrupt", "locked", "stale", "unavailable", "interrupted"])
def test_failed_migration_preserves_receipts(cpu_state, monkeypatch, fault):
    base, file = cpu_state
    original = file.read_bytes()

    def reject(*args):
        raise ValueError("simulated failure")

    if fault == "corrupt":
        monkeypatch.setattr(setup, "asset_status", lambda *_: "corrupt")
    if fault == "stale":
        setup.drum_python(base, "cpu").write_text("different")
    if fault == "unavailable":
        monkeypatch.setattr(d3, "object_id", reject)
    if fault == "interrupted":
        monkeypatch.setattr(setup.os, "replace", reject)
    fd = os.open(base, os.O_DIRECTORY)
    try:
        if fault == "locked":
            fcntl.flock(fd, fcntl.LOCK_EX)
        with pytest.raises(ValueError):
            setup.migrate_drum_receipts(base, base, None)
        assert file.read_bytes() == original
    finally:
        os.close(fd)


def test_ephemeral_uuid_is_rejected():
    # memfd is tmpfs. Even a valid-looking filesystem UUID there is ephemeral.
    fd = os.memfd_create("receipt-test")
    try:
        with pytest.raises(d3.UnsupportedFilesystemError, match="filesystem_identity_unavailable"):
            d3.object_id(fd)
    finally:
        os.close(fd)


def test_device_renumbering_preserves_only_stable_stamp(tmp_path, monkeypatch):
    python = setup.drum_python(tmp_path, "cpu")
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(d3, "object_id", lambda fd: ["uuid", "test"])
    real_stat, real_fstat = Path.stat, os.fstat

    def with_device(st, dev):
        return SimpleNamespace(**{key: dev if key == "st_dev" else getattr(st, key)
                                  for key in dir(st) if key.startswith("st_")})

    first = setup.drum_identity(tmp_path, tmp_path, "cpu", stable=True)
    old = setup.drum_identity(tmp_path, tmp_path, "cpu")
    monkeypatch.setattr(Path, "stat", lambda p, **kw: with_device(real_stat(p, **kw), 66312))
    monkeypatch.setattr(os, "fstat", lambda fd: with_device(real_fstat(fd), 66312))
    assert setup.drum_identity(tmp_path, tmp_path, "cpu", stable=True) == first
    assert setup.drum_identity(tmp_path, tmp_path, "cpu") != old
