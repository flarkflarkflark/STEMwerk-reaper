"""LI-03.2 provisioning with synthetic wheels and a child-process socket guard."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import venv
import zipfile

import pytest

from tests.test_ds01_drumsep_wheelcache import ABI, PLAT, make_wheel
import stemwerk_wheel_cache as wheels


@pytest.fixture
def local_sources(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    cache = tmp_path / "cache"

    def add(name, source, version="1.0", slug="pypi", tag="py3-none-any"):
        if source == "bundle":
            wheel = make_wheel(bundle, name, version, tag)
            with (bundle / "payload-manifest.txt").open("a", encoding="utf-8") as manifest:
                manifest.write(f"{wheel.name}\t{wheel.stat().st_size}\t{wheels._sha256_file(wheel)}\n")
        else:
            bucket = wheels.bucket_dir(cache, ABI, PLAT, slug)
            bucket.mkdir(parents=True, exist_ok=True)
            wheel = make_wheel(bucket, name, version, tag)
            wheels.meta_path_for(wheel).write_text(json.dumps({
                "filename": wheel.name, "size": wheel.stat().st_size,
                "sha256": wheels._sha256_file(wheel), "py_abi": ABI,
                "platform": PLAT, "index_slug": slug, "verified_at": 1,
            }), encoding="utf-8")
        return wheel

    def deny(*args, **kwargs):
        pytest.fail("unexpected network socket")

    monkeypatch.setattr(socket, "socket", deny)
    return bundle, cache, add


@pytest.fixture
def guarded_python(tmp_path):
    target = tmp_path / "venv"
    venv.EnvBuilder(with_pip=True).create(target)
    python = target / "bin/python"
    site = next(target.glob("lib/python*/site-packages"))
    socket_log = tmp_path / "socket-attempts"
    (site / "li03_socket_guard.pth").write_text(
        "import sys; sys.addaudithook(lambda event, args: "
        f"(open({str(socket_log)!r}, 'a').write(event + '\\n'), "
        "(_ for _ in ()).throw(RuntimeError('network forbidden'))) "
        "if event in ('socket.connect', 'socket.getaddrinfo') else None)\n"
    )
    return python, socket_log


@pytest.mark.parametrize("sources", [("bundle", "bundle"), ("cache", "cache"), ("bundle", "cache")])
def test_local_pins_install_without_sockets_or_bundle_cache_copies(monkeypatch, local_sources,
                                                                 guarded_python, sources):
    bundle, cache, add = local_sources
    for name, source in zip(("p1alpha", "p1beta"), sources):
        path = add(name, source)
        # pip needs RECORD for an actual installation. Re-seal the fixture after adding it.
        with zipfile.ZipFile(path, "a") as wheel:
            wheel.writestr(f"{name}-1.0.dist-info/RECORD", "")
        if source == "cache":
            meta = wheels.meta_path_for(path)
            meta.write_text(json.dumps({**json.loads(meta.read_bytes()), "size": path.stat().st_size,
                                       "sha256": wheels._sha256_file(path)}))
    (bundle / "payload-manifest.txt").write_text("".join(
        f"{path.name}\t{path.stat().st_size}\t{wheels._sha256_file(path)}\n" for path in bundle.glob("*.whl")
    ))
    python, socket_log = guarded_python
    before = sorted(path.relative_to(cache) for path in cache.rglob("*.whl"))
    commands = []
    run = wheels._run_pip
    install = wheels.install_with_usage_report

    def record(command, **kwargs):
        commands.append(command)
        return run(command, **kwargs)

    def record_install(command, *args):
        commands.append(command)
        return install(command, *args)

    monkeypatch.setattr(wheels, "_run_pip", record)
    monkeypatch.setattr(wheels, "install_with_usage_report", record_install)
    result = wheels.cache_and_install(str(python), cache, ["p1alpha==1.0", "p1beta==1.0"],
                                      find_links=[bundle], no_deps=True)
    assert result["cache_hit"] and not result["downloaded"]
    assert {row["name"]: row["from_cache"] for row in result["closure"]} == {
        name: source == "cache" for name, source in zip(("p1alpha", "p1beta"), sources)
    }
    assert len(commands) == 2 and all("--no-index" in command for command in commands)
    assert sorted(path.relative_to(cache) for path in cache.rglob("*.whl")) == before
    assert not socket_log.exists()


def test_offline_miss_does_not_create_cache_or_stage(local_sources, monkeypatch):
    bundle, cache, add = local_sources
    add("p1alpha", "bundle")

    def unexpected(*args, **kwargs):
        pytest.fail("offline miss reached pip or staging")

    monkeypatch.setattr(wheels, "_run_pip", unexpected)
    monkeypatch.setattr(wheels, "_copy_and_verify_wheel_into_stage", unexpected)
    with pytest.raises(ValueError, match="wheelcache_offline_miss:p1beta==1.0"):
        wheels.cache_and_install(sys.executable, cache, ["p1alpha==1.0", "p1beta==1.0"],
                                 find_links=[bundle], no_deps=True, offline=True)
    assert not cache.exists()


def test_offline_transitive_miss_does_not_stage_wheels(local_sources, monkeypatch, guarded_python):
    bundle, cache, add = local_sources
    root = add("p1alpha", "bundle")
    with zipfile.ZipFile(root) as source:
        entries = {name: source.read(name) for name in source.namelist()}
    with zipfile.ZipFile(root, "w") as archive:
        for name, data in entries.items():
            if name.endswith("/METADATA"):
                data += b"Requires-Dist: p1missing==1.0\n"
            archive.writestr(name, data)
    (bundle / "payload-manifest.txt").write_text(
        f"{root.name}\t{root.stat().st_size}\t{wheels._sha256_file(root)}\n"
    )

    def unexpected(*args, **kwargs):
        pytest.fail("offline closure miss reached wheel staging")

    monkeypatch.setattr(wheels, "_copy_and_verify_wheel_into_stage", unexpected)
    python, socket_log = guarded_python
    with pytest.raises(ValueError, match="wheelcache_offline_miss"):
        wheels.cache_and_install(str(python), cache, ["p1alpha==1.0"], find_links=[bundle],
                                 prepare_only=True, offline=True)
    assert not cache.exists()
    assert not socket_log.exists()


@pytest.mark.parametrize("no_deps", [True, False])
def test_online_requests_only_missing_pins(local_sources, monkeypatch, no_deps):
    bundle, cache, add = local_sources
    add("p1alpha", "bundle")
    add("p1beta", "cache")

    def acquire(python, stage, dest, index, flags, specs, **kwargs):
        assert specs == ["p1gamma==1.0"]
        assert index == "https://pypi.org/simple"
        local = kwargs.get("local_specs", ())
        if no_deps:
            assert local == ()
        else:
            assert local == tuple(
                f"{name} @ {(stage / (name + '-1.0-py3-none-any.whl')).as_uri()}"
                for name in ("p1alpha", "p1beta")
            )
        make_wheel(dest, "p1gamma", "1.0")
        return []

    monkeypatch.setattr(wheels, "_acquire_online", acquire)
    result = wheels.cache_and_install(sys.executable, cache, ["p1alpha==1.0", "p1beta", "p1gamma==1.0"],
                                      find_links=[bundle], no_deps=no_deps, prepare_only=True)
    assert result["downloaded"] == ["p1gamma-1.0-py3-none-any.whl"]


@pytest.mark.parametrize("damage", ["digest", "missing", "unlisted"])
def test_corrupt_bundle_refuses_even_with_valid_cache_and_online_policy(local_sources, damage):
    bundle, cache, add = local_sources
    path = add("p1alpha", "bundle")
    add("p1alpha", "cache")
    if damage == "digest":
        path.write_bytes(b"X" * path.stat().st_size)
    elif damage == "missing":
        path.unlink()
    else:
        (bundle / "payload-manifest.txt").write_text("")
    with pytest.raises(ValueError, match="wheelcache_bundle_integrity:p1alpha"):
        wheels.cache_and_install(sys.executable, cache, ["p1alpha==1.0"], find_links=[bundle],
                                 no_deps=True, prepare_only=True)


def test_amd_cache_compatibility_and_bucket_isolation(tmp_path, local_sources):
    _, cache, add = local_sources
    tag = "cp312-cp312-manylinux_2_28_x86_64"
    rocm = add("torch", "cache", "2.10.0+rocm7.0", "rocm7.0", tag)
    cuda = add("torch", "cache", "2.10.0+cu128", "cu128", tag)
    cpu = add("torch", "cache", "2.12.0+cpu", "cpu", tag)
    wrong = add("torch", "cache", "2.10.0+cu128", "rocm7.0", tag)
    shared_wrong = add("torch", "cache", "2.10.0+rocm7.0", "pypi", tag)
    triton = add("pytorch_triton_rocm", "cache", "3.6.0", "rocm7.0", tag)

    def contents():
        return {p.relative_to(cache): p.read_bytes() for p in cache.rglob("*") if p.is_file()}

    before = contents()
    report = wheels.inspect_wheelcache_compatibility(cache, "Linux", "x86_64")["buckets"]
    assert {row["name"] for row in report["rocm7.0"]["reusable"]} == {rocm.name, triton.name}
    assert [row["name"] for row in report["cu128"]["reusable"]] == [cuda.name]
    assert [row["name"] for row in report["cpu"]["reusable"]] == [cpu.name]
    assert report["rocm7.0"]["ignored"] == [
        {"name": wrong.name, "reason": "incompatible_backend", "bytes": wrong.stat().st_size},
    ]
    assert report["pypi"]["ignored"][0]["name"] == shared_wrong.name
    assert report["pypi"]["reusable"] == []

    for slug, pin in (("cu128", "2.10.0+rocm7.0"), ("rocm7.0", "2.12.0+cpu"), ("cpu", "2.10.0+cu128")):
        with pytest.raises(ValueError, match="wheelcache_offline_miss"):
            wheels.cache_and_install(sys.executable, cache, [f"torch=={pin}"], no_deps=True,
                                     offline=True, index_url=f"https://download.pytorch.org/whl/{slug}")
    assert contents() == before

    setup = Path(wheels.__file__).with_name("stemwerk_component_setup.py")
    run = subprocess.run([sys.executable, "-I", "-B", str(setup), "inspect", "--wheelcache-compatibility",
                          "--base", str(tmp_path), "--models", str(tmp_path / "models")],
                         capture_output=True, text=True, check=True,
                         env={**os.environ, "STEMWERK_WHEEL_CACHE_DIR": str(cache)})
    assert json.loads(run.stdout)["wheelcache"]["compatibility"]["buckets"] == report
    assert contents() == before
