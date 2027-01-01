"""F1: verified CUDA runtime lock and fail-closed provisioning.

The cu128 index now links every nvidia-*-cu12 wheel to a host outside the
approved origins. The CUDA torch stack is therefore acquired from a verified
lock (exact approved-origin URL and SHA-256 per file, no live resolution), and
provisioning stops after any refused origin, wrong backend artifact, lock
violation or failed CUDA torch install instead of resolving an unpinned torch.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from tests.test_nv_cuda_setup import shell_function

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh"
sys.path.insert(0, str(ROOT / "scripts/reaper/_internal"))
import stemwerk_wheel_cache as wc  # noqa: E402

APPROVED = {"download.pytorch.org", "download-r2.pytorch.org", "files.pythonhosted.org"}
PYTORCH_HOSTS = {"download.pytorch.org", "download-r2.pytorch.org"}
CU128 = "https://download.pytorch.org/whl/cu128"
# The PyTorch build of triton 3.6.0. PyPI serves a different file under the
# same name (sha256 74caf5e3...), which must never satisfy the lock.
TRITON_PYTORCH_SHA256 = "6f5928e6d44c34a97bbe164cceddc0ef2007121c89ebcfba5415cf452de7ee9f"


def _lock():
    return wc.load_runtime_lock("cu128", "cp312", "linux_x86_64")


# ---------------------------------------------------------------------------
# Lock content
# ---------------------------------------------------------------------------

def test_cu128_lock_is_the_complete_pinned_closure_from_approved_origins_only():
    lock = _lock()
    assert len(lock) == 32
    names = {e["name"] for e in lock.values()}
    assert {"torch", "torchvision", "torchaudio", "triton", "cuda-bindings"} <= names
    assert sum(n.startswith("nvidia-") and n.endswith("-cu12") for n in names) == 15
    versions = {e["name"]: e["version"] for e in lock.values()}
    assert versions["torch"] == "2.10.0+cu128"
    assert versions["torchvision"] == "0.25.0+cu128"
    assert versions["torchaudio"] == "2.10.0+cu128"
    for entry in lock.values():
        url = urlsplit(entry["url"])
        assert url.scheme == "https" and url.hostname in APPROVED, entry["file"]
        assert url.hostname != "pypi.nvidia.com"
        assert Path(url.path).name.replace("%2B", "+") == entry["file"]
        if entry["name"] in {"torch", "torchvision", "torchaudio", "triton"}:
            assert url.hostname in PYTORCH_HOSTS, entry["file"]
        else:
            assert url.hostname == "files.pythonhosted.org", entry["file"]
    triton = next(e for e in lock.values() if e["name"] == "triton")
    assert triton["sha256"] == TRITON_PYTORCH_SHA256


def test_cu128_lock_pins_the_profile_torch_stack():
    profile = json.loads((ROOT / "scripts/reaper/_internal/stemwerk_components.json").read_text())["cuda_profile"]
    versions = {e["name"]: e["version"] for e in _lock().values()}
    for name in ("torch", "torchvision", "torchaudio"):
        assert versions[name] == profile[name]
    assert profile["index_url"].rstrip("/").rsplit("/", 1)[1] == "cu128"


@pytest.mark.parametrize("slug,abi,plat,error", [
    ("cu130", "cp312", "linux_x86_64", "wheelcache_lock_unknown:cu130"),
    ("cu128", "cp313", "linux_x86_64", "wheelcache_lock_target_mismatch:"),
    ("cu128", "cp312", "linux_aarch64", "wheelcache_lock_target_mismatch:"),
])
def test_lock_refuses_unknown_profiles_and_unverified_targets(slug, abi, plat, error):
    with pytest.raises(ValueError, match=error):
        wc.load_runtime_lock(slug, abi, plat)


# ---------------------------------------------------------------------------
# Governed distributions
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("item", [
    # The F1 downstream resolution: unpinned torch and a CUDA 13 stack.
    {"name": "torch", "file": "torch-2.16.0-cp312-cp312-manylinux_2_28_x86_64.whl"},
    {"name": "cuda-bindings", "file": "cuda_bindings-13.5.1-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl"},
    {"name": "nvidia-cublas", "file": "nvidia_cublas-13.4.0.1-py3-none-manylinux_2_27_x86_64.whl"},
    # PyPI's triton under the locked filename: same name, other bytes.
    {"name": "triton", "file": "triton-3.6.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
     "published_sha256": "74caf5e34b66d9f3a429af689c1c7128daba1d8208df60e81106b115c00d6fca"},
    {"name": "torch", "file": "torch-2.10.0+cu128-cp312-cp312-manylinux_2_28_x86_64.whl", "sha256": "0" * 64},
    {"name": "torch-directml", "file": "torch_directml-0.2.5-cp312-cp312-win_amd64.whl"},
])
def test_governed_distribution_outside_the_lock_is_refused(item):
    with pytest.raises(ValueError, match="wheelcache_lock_violation:plan:"):
        wc.check_runtime_lock([item], _lock(), "plan")


def test_locked_files_and_ungoverned_distributions_pass():
    lock = _lock()
    torch = next(e for e in lock.values() if e["name"] == "torch")
    wc.check_runtime_lock([
        {"name": "torch", "file": torch["file"], "sha256": torch["sha256"]},
        # numpy and other generic dependencies stay under their own pins.
        {"name": "numpy", "file": "numpy-1.26.4-cp312-cp312-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"},
        {"name": "audio-separator", "file": "audio_separator-0.23.0-py3-none-any.whl"},
    ], lock, "closure")


# ---------------------------------------------------------------------------
# Acquisition
# ---------------------------------------------------------------------------

def _fake_report(path: Path, items: list[tuple[str, str, str]]) -> None:
    path.write_text(json.dumps({"install": [
        {"download_info": {"url": url}, "metadata": {"name": name, "version": version}}
        for name, version, url in items
    ]}), encoding="utf-8")


def test_unpinned_torch_in_the_resolver_plan_is_refused_before_any_download(tmp_path, monkeypatch):
    calls = []

    def fake_run_pip(command, *, cwd, capture=False, guard=None):
        calls.append(command)
        assert "--dry-run" in command, "nothing may be downloaded after a lock violation"
        _fake_report(Path(command[command.index("--report") + 1]), [
            ("audio-separator", "0.23.0", "https://files.pythonhosted.org/p/audio_separator-0.23.0-py3-none-any.whl"),
            ("torch", "2.16.0", "https://files.pythonhosted.org/p/torch-2.16.0-cp312-cp312-manylinux_2_28_x86_64.whl"),
        ])
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake_run_pip)
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(ValueError, match="wheelcache_lock_violation:plan:torch-2.16.0"):
        wc._acquire_online(sys.executable, tmp_path, dest, "https://pypi.org/simple", [], ["audio-separator==0.23.0"],
                           no_deps=False, runtime_lock=_lock())
    assert len(calls) == 1
    assert list(dest.iterdir()) == []


def test_locked_acquisition_downloads_exact_urls_without_resolution(tmp_path, monkeypatch):
    payload = b"locked wheel bytes"
    entry = {"name": "nvidia-nvtx-cu12", "version": "12.8.90",
             "file": "nvidia_nvtx_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
             "sha256": hashlib.sha256(payload).hexdigest(),
             "url": "https://files.pythonhosted.org/packages/xx/nvidia_nvtx_cu12-12.8.90-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
             "host": "files.pythonhosted.org"}
    calls = []

    def fake_run_pip(command, *, cwd, capture=False, guard=None):
        calls.append(command)
        assert "--dry-run" not in command and "--index-url" not in command
        assert "--no-index" in command and "--require-hashes" in command
        req = Path(command[command.index("-r") + 1]).read_text(encoding="utf-8")
        assert req == f"{entry['url']} --hash=sha256:{entry['sha256']}\n"
        dest = Path(command[command.index("--dest") + 1])
        (dest / entry["file"]).write_bytes(payload)
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake_run_pip)
    dest = tmp_path / "dest"
    dest.mkdir()
    records = wc._acquire_online(sys.executable, tmp_path, dest, CU128, [], [], no_deps=True, locked=[entry])
    assert len(calls) == 1
    assert [(r["file"], r["hash_source"], r["computed_sha256"]) for r in records] == [
        (entry["file"], "runtime_lock", entry["sha256"])]


def test_locked_acquisition_refuses_bytes_that_differ_from_the_lock(tmp_path, monkeypatch):
    entry = {"name": "filelock", "version": "4.2.4", "file": "filelock-4.2.4-py3-none-any.whl",
             "sha256": hashlib.sha256(b"expected").hexdigest(),
             "url": "https://files.pythonhosted.org/packages/xx/filelock-4.2.4-py3-none-any.whl",
             "host": "files.pythonhosted.org"}

    def fake_run_pip(command, *, cwd, capture=False, guard=None):
        (Path(command[command.index("--dest") + 1]) / entry["file"]).write_bytes(b"substituted")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake_run_pip)
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(ValueError, match="wheelcache_acquisition_mismatch"):
        wc._acquire_online(sys.executable, tmp_path, dest, CU128, [], [], no_deps=True, locked=[entry])


def test_locked_acquisition_never_contacts_an_unapproved_host(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_run_pip", lambda *a, **k: pytest.fail("pip must not run"))
    entry = {"name": "nvidia-cublas-cu12", "version": "12.8.4.1",
             "file": "nvidia_cublas_cu12-12.8.4.1-py3-none-manylinux_2_27_x86_64.whl", "sha256": "0" * 64,
             "url": "https://pypi.nvidia.com/nvidia-cublas-cu12/nvidia_cublas_cu12-12.8.4.1-py3-none-manylinux_2_27_x86_64.whl",
             "host": "pypi.nvidia.com"}
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(ValueError, match="wheelcache_unauthorized_origin:nvidia-cublas-cu12:pypi.nvidia.com"):
        wc._acquire_online(sys.executable, tmp_path, dest, CU128, [], [], no_deps=True, locked=[entry])


def test_profile_bucket_is_filled_from_the_lock_not_by_resolution(tmp_path, monkeypatch):
    target = wc.python_target_info(sys.executable)
    if (target["abi"], wc.normalize_platform(target["system"], target["machine"])) != ("cp312", "linux_x86_64"):
        pytest.skip("the cu128 lock is verified for cp312 linux_x86_64 only")
    seen = {}

    def fake_acquire_online(*args, **kwargs):
        seen.update(specs=args[5], locked=kwargs.get("locked"), runtime_lock=kwargs.get("runtime_lock"))
        raise ValueError("stop_after_acquisition_plan")

    monkeypatch.setattr(wc, "_acquire_online", fake_acquire_online)
    monkeypatch.setattr(wc, "is_offline_env", lambda: False)
    with pytest.raises(ValueError, match="stop_after_acquisition_plan"):
        wc.cache_and_install(sys.executable, tmp_path / "cache", ["torch==2.10.0+cu128"], index_url=CU128,
                             backend="cuda", prepare_only=True, runtime_lock="cu128")
    assert seen["specs"] == []
    assert sorted(e["file"] for e in seen["locked"]) == sorted(_lock())
    assert seen["runtime_lock"] == _lock()


def test_runtime_lock_refuses_another_torch_profile_bucket(tmp_path):
    target = wc.python_target_info(sys.executable)
    if (target["abi"], wc.normalize_platform(target["system"], target["machine"])) != ("cp312", "linux_x86_64"):
        pytest.skip("the cu128 lock is verified for cp312 linux_x86_64 only")
    with pytest.raises(ValueError, match="wheelcache_lock_target_mismatch:cu128:cu130"):
        wc.cache_and_install(sys.executable, tmp_path / "cache", ["torch==2.10.0"],
                             index_url="https://download.pytorch.org/whl/cu130", backend="cuda",
                             prepare_only=True, runtime_lock="cu128")


@pytest.mark.parametrize("error,status", [
    ("wheelcache_unauthorized_origin_attempt:resolution:pypi.nvidia.com", 4),
    ("wheelcache_unauthorized_origin:torch:https://example.invalid", 4),
    ("wheelcache_incompatible_backend_wheel:cuda_bindings-13.5.1-cp312-cp312-x.whl:pypi", 4),
    ("wheelcache_lock_violation:plan:torch-2.16.0-cp312-cp312-x.whl", 4),
    ("wheelcache_lock_target_mismatch:cu128:cp313-linux_x86_64", 4),
    ("wheelcache_download_failed:1", 1),
    ("wheelcache_offline_miss:torch", 2),
    ("wheelcache_artifact_conflict:x.whl", 3),
])
def test_policy_refusals_have_their_own_exit_status(monkeypatch, error, status):
    def refuse(*args, **kwargs):
        raise ValueError(error)

    monkeypatch.setattr(wc, "cache_and_install", refuse)
    monkeypatch.delenv("STEMWERK_WHEELCACHE_AUDIT_LOG", raising=False)
    assert wc.main(["pip-install", "--python", sys.executable, "--cache-dir", "/nonexistent",
                    "--runtime-lock", "cu128", "--", "torch==2.10.0+cu128"]) == status


# ---------------------------------------------------------------------------
# Bootstrap: lock selection and fail-closed provisioning
# ---------------------------------------------------------------------------

def _run_scope(tmp_path: Path, *, helper_rc: int, scope: str = "main", backend: str = "cuda",
               index: str = CU128, managed: bool = True, component_backend: str = ""):
    argv = tmp_path / "argv.txt"
    status = tmp_path / "status.txt"
    py = tmp_path / "python"
    py.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{argv}'\nexit {helper_rc}\n", encoding="utf-8")
    py.chmod(0o755)
    script = "\n".join([
        "log_step() { :; }",
        f"set_status() {{ printf '%s %s\\n' \"$1\" \"$2\" >> '{status}'; }}",
        "wheelcache_pip_available() { return 0; }",
        f"stemwerk_wheelcache_dir() {{ echo '{tmp_path}/cache'; }}",
        f"is_managed_python_312_linux_x86_64() {{ return {0 if managed else 1}; }}",
        "bundled_drumsep_wheelhouse_dir() { return 1; }",
        f"SCRIPT_DIR='{tmp_path}'",
        "BUNDLED_PAYLOAD_DIR=''",
        f"BACKEND='{backend}'",
        f"COMPONENT_BACKEND='{component_backend}'",
        f"SELECTED_TORCH_INDEX='{index}'",
        shell_function("pip_install_with_scope"),
        f"pip_install_with_scope {scope} '{py}' --index-url https://pypi.org/simple audio-separator==0.23.0",
        "echo \"continued rc=$?\"",
    ])
    proc = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    args = argv.read_text().splitlines() if argv.exists() else []
    return proc, args, status.read_text() if status.exists() else ""


def test_main_cuda_scope_is_governed_by_the_profile_lock(tmp_path):
    proc, args, _ = _run_scope(tmp_path, helper_rc=0)
    assert proc.returncode == 0 and "continued rc=0" in proc.stdout
    assert args[args.index("--runtime-lock") + 1] == "cu128"


def test_managed_cuda_drumsep_scope_uses_the_same_profile_lock(tmp_path):
    profile = tmp_path / "cache/cp312-linux_x86_64/cu128"
    profile.mkdir(parents=True)
    proc, args, _ = _run_scope(tmp_path, helper_rc=0, scope="drumsep", component_backend="cuda")
    assert proc.returncode == 0 and "continued rc=0" in proc.stdout
    assert args[args.index("--runtime-lock") + 1] == "cu128"
    assert args[args.index("--torch-bucket") + 1] == "cu128"
    assert args[args.index("--find-links") + 1] == str(profile)


def test_cuda_drumsep_on_an_unverified_python_refuses_before_pip(tmp_path):
    proc, args, _ = _run_scope(
        tmp_path, helper_rc=0, scope="drumsep", component_backend="cuda", managed=False,
    )
    assert "continued rc=4" in proc.stdout
    assert not args


@pytest.mark.parametrize("kwargs", [{"scope": "drumsep"}, {"backend": "cpu"}, {"backend": "rocm"},
                                    {"managed": False}, {"index": ""}])
def test_lock_is_not_applied_outside_the_main_managed_cuda_runtime(tmp_path, kwargs):
    _, args, _ = _run_scope(tmp_path, helper_rc=0, **kwargs)
    assert "--runtime-lock" not in args


def test_policy_refusal_stops_provisioning_without_fallback(tmp_path):
    proc, _, status = _run_scope(tmp_path, helper_rc=4)
    assert proc.returncode == 1
    assert "continued" not in proc.stdout
    assert status == "deps_failed wheelcache_policy_refusal\n"


@pytest.mark.parametrize("rc", [1, 2, 3])
def test_other_helper_failures_are_returned_to_the_caller_unchanged(tmp_path, rc):
    proc, _, status = _run_scope(tmp_path, helper_rc=rc)
    assert proc.returncode == 0 and f"continued rc={rc}" in proc.stdout
    assert status == ""


def test_cuda_torch_failure_ends_main_runtime_provisioning_for_every_return_code():
    text = BOOT.read_text(encoding="utf-8")
    block = text.split('      install_linux_torch_stack "cuda" || {', 1)[1].split("\n      }\n", 1)[0]
    assert 'set_status "deps_failed" "torch_cuda_install_failed"' in block
    assert block.rstrip().endswith("exit 1")
    assert "-ne 3" not in block


def test_downstream_installs_require_the_pinned_torch_stack():
    text = BOOT.read_text(encoding="utf-8")
    start = text.index('    if [ -n "${TORCH_VER}" ]; then')
    block = text[start:text.index('    enforce_runtime_python_pins', start)]
    refusal = block.split("    else\n", 1)[1]
    assert 'set_status "deps_failed" "torch_missing_before_downstream"' in refusal
    assert refusal.rstrip().endswith("exit 1\n    fi")
    # The refusal precedes every downstream acquisition.
    assert text.index("torch_missing_before_downstream") < text.index('log_stage "Installing STEMwerk-core"')
    assert text.index("torch_missing_before_downstream") < text.index("Installing audio-separator 0.23.0 with constraints")


def test_cuda_prepare_step_fills_the_profile_bucket_from_the_lock():
    fn = shell_function("prepare_main_torch_wheelcache")
    assert '_pm_lock="${_pm_idx##*/}"' in fn
    idx_call = fn.split('if [ -n "${_pm_idx}" ]; then', 1)[1].split("\n  elif", 1)[0]
    assert '${_pm_lock:+--runtime-lock "${_pm_lock}"}' in idx_call


# ---------------------------------------------------------------------------
# F1c: a lock-governed resolution never downloads a governed distribution
# ---------------------------------------------------------------------------
# R13 on bd4ab14e: the audio-separator step resolves against PyPI. pip prefers
# the index candidate over the identical-version file already in the verified
# stage, so the plan offered PyPI's triton-3.6.0 file: the locked file name,
# other bytes. Governed plan items are now satisfied only by the verified
# locked artifact in the stage; nothing governed is downloaded from the plan.

TRITON_FILE = "triton-3.6.0-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"
TRITON_PYPI_SHA256 = "74caf5e34b66d9f3a429af689c1c7128daba1d8208df60e81106b115c00d6fca"
TARGET = ("cp312", "linux_x86_64")


def _wheel(path: Path, *, dist: str = "triton", version: str = "3.6.0", meta_name: str | None = None,
           meta_version: str | None = None, salt: bytes = b"pytorch build", requires=()) -> str:
    """A minimal valid wheel; returns its sha256."""
    import zipfile
    tags = ("cp312-cp312-manylinux_2_27_x86_64", "cp312-cp312-manylinux_2_28_x86_64")
    di = f"{dist}-{version}.dist-info"
    meta = (f"Metadata-Version: 2.1\nName: {meta_name or dist}\nVersion: {meta_version or version}\n"
            + "".join(f"Requires-Dist: {r}\n" for r in requires))
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{dist}/__init__.py", salt)
        zf.writestr(f"{di}/METADATA", meta)
        zf.writestr(f"{di}/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: false\n" + "".join(f"Tag: {t}\n" for t in tags))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def target_tags(monkeypatch):
    monkeypatch.setattr(wc, "_TARGET_TAGS", {TARGET: frozenset(
        {"cp312-cp312-manylinux_2_27_x86_64", "cp312-cp312-manylinux_2_28_x86_64", "py3-none-any"})})


def _lock_with_triton(sha256: str) -> dict:
    lock = {k: dict(v) for k, v in _lock().items()}
    lock[TRITON_FILE]["sha256"] = sha256
    return lock


def _pypi_plan(command):
    # As pip reports it: PyPI publishes triton's own digest with the link.
    Path(command[command.index("--report") + 1]).write_text(json.dumps({"install": [
        {"download_info": {"url": "https://files.pythonhosted.org/p/audio_separator-0.23.0-py3-none-any.whl"},
         "metadata": {"name": "audio-separator", "version": "0.23.0"}},
        {"download_info": {"url": f"https://files.pythonhosted.org/p/{TRITON_FILE}",
                           "archive_info": {"hashes": {"sha256": TRITON_PYPI_SHA256}}},
         "metadata": {"name": "triton", "version": "3.6.0"}},
    ]}), encoding="utf-8")


def _acquire_audio_separator(tmp_path, monkeypatch, lock, *, target=TARGET):
    calls = []

    def fake_run_pip(command, *, cwd, capture=False, guard=None):
        calls.append(command)
        if "--dry-run" in command:
            _pypi_plan(command)
        else:
            req = Path(command[command.index("-r") + 1]).read_text(encoding="utf-8") if "-r" in command else ""
            assert TRITON_FILE not in " ".join(command) and "triton" not in req, \
                "a governed distribution was downloaded from the plan"
            (Path(command[command.index("--dest") + 1]) / "audio_separator-0.23.0-py3-none-any.whl").write_bytes(b"as")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake_run_pip)
    monkeypatch.setattr(wc, "_pypi_published_sha256", lambda guard, name, filename: hashlib.sha256(b"as").hexdigest())
    dest = tmp_path / "dest"
    dest.mkdir()
    audit = []
    records = wc._acquire_online(sys.executable, tmp_path / "stage", dest, "https://pypi.org/simple", [],
                                 ["audio-separator==0.23.0"], no_deps=False, audit=audit, runtime_lock=lock,
                                 target=target)
    return records, audit, calls, dest


def test_same_named_triton_with_other_bytes_is_never_downloaded_and_the_locked_artifact_is_used(
        tmp_path, monkeypatch, target_tags):
    stage = tmp_path / "stage"
    stage.mkdir()
    locked_sha = _wheel(stage / TRITON_FILE)
    records, audit, calls, dest = _acquire_audio_separator(tmp_path, monkeypatch, _lock_with_triton(locked_sha))
    assert [r["file"] for r in records] == ["audio_separator-0.23.0-py3-none-any.whl"]
    assert sorted(p.name for p in dest.iterdir()) == ["audio_separator-0.23.0-py3-none-any.whl"]
    used = audit[0]["lock_artifacts_used"]
    assert [(u["file"], u["sha256"], u["offered_sha256"], u["source"]) for u in used] == [
        (TRITON_FILE, locked_sha, TRITON_PYPI_SHA256, "stage:runtime_lock")]
    assert all(TRITON_FILE not in " ".join(c) for c in calls if "--dry-run" not in c)


def test_the_real_lock_refuses_pypi_triton_bytes_in_the_stage(tmp_path, monkeypatch, target_tags):
    # The same file name with PyPI's bytes is not the locked artifact: refused, never installed.
    stage = tmp_path / "stage"
    stage.mkdir()
    assert _wheel(stage / TRITON_FILE, salt=b"pypi build") != TRITON_PYTORCH_SHA256
    with pytest.raises(ValueError, match=f"wheelcache_lock_violation:stage:{TRITON_FILE}"):
        _acquire_audio_separator(tmp_path, monkeypatch, _lock())


def test_a_missing_locked_artifact_is_refused_not_downloaded(tmp_path, monkeypatch, target_tags):
    (tmp_path / "stage").mkdir()
    with pytest.raises(ValueError, match=f"wheelcache_lock_artifact_unavailable:{TRITON_FILE}"):
        _acquire_audio_separator(tmp_path, monkeypatch, _lock())


@pytest.mark.parametrize("wheel_kwargs", [
    {"meta_name": "not-triton"},          # file name and digest right, distribution wrong
    {"meta_version": "3.6.1"},            # file name and digest right, version wrong
])
def test_file_name_and_digest_alone_do_not_qualify_a_locked_artifact(tmp_path, monkeypatch, target_tags, wheel_kwargs):
    stage = tmp_path / "stage"
    stage.mkdir()
    sha = _wheel(stage / TRITON_FILE, **wheel_kwargs)
    with pytest.raises(ValueError, match=f"wheelcache_lock_violation:identity:{TRITON_FILE}"):
        _acquire_audio_separator(tmp_path, monkeypatch, _lock_with_triton(sha))


def test_a_locked_artifact_incompatible_with_the_target_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_TARGET_TAGS", {TARGET: frozenset({"cp312-cp312-manylinux_2_17_x86_64"})})
    stage = tmp_path / "stage"
    stage.mkdir()
    sha = _wheel(stage / TRITON_FILE)
    with pytest.raises(ValueError, match=f"wheelcache_lock_violation:(identity|target):{TRITON_FILE}"):
        _acquire_audio_separator(tmp_path, monkeypatch, _lock_with_triton(sha))


def test_a_locked_artifact_with_dependencies_outside_its_profile_is_refused(tmp_path, monkeypatch, target_tags):
    stage = tmp_path / "stage"
    stage.mkdir()
    sha = _wheel(stage / TRITON_FILE, requires=("torch-directml",))
    with pytest.raises(ValueError, match=f"wheelcache_lock_violation:target:{TRITON_FILE}"):
        _acquire_audio_separator(tmp_path, monkeypatch, _lock_with_triton(sha))


def test_a_governed_plan_item_with_another_version_under_the_locked_name_is_refused(tmp_path, monkeypatch, target_tags):
    stage = tmp_path / "stage"
    stage.mkdir()
    sha = _wheel(stage / TRITON_FILE)

    def fake_run_pip(command, *, cwd, capture=False, guard=None):
        assert "--dry-run" in command
        _fake_report(Path(command[command.index("--report") + 1]), [
            ("triton", "3.6.1", f"https://files.pythonhosted.org/p/{TRITON_FILE}")])
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake_run_pip)
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(ValueError, match=f"wheelcache_lock_violation:plan:{TRITON_FILE}"):
        wc._acquire_online(sys.executable, stage, dest, "https://pypi.org/simple", [], ["triton"], no_deps=False,
                           runtime_lock=_lock_with_triton(sha), target=TARGET)


def test_without_a_known_target_a_governed_plan_item_is_refused(tmp_path, monkeypatch, target_tags):
    stage = tmp_path / "stage"
    stage.mkdir()
    sha = _wheel(stage / TRITON_FILE)
    with pytest.raises(ValueError, match=f"wheelcache_lock_target_unknown:{TRITON_FILE}"):
        _acquire_audio_separator(tmp_path, monkeypatch, _lock_with_triton(sha), target=None)


def test_a_pypi_index_step_under_the_lock_passes_its_target_to_acquisition(tmp_path, monkeypatch):
    target = wc.python_target_info(sys.executable)
    if (target["abi"], wc.normalize_platform(target["system"], target["machine"])) != TARGET:
        pytest.skip("the cu128 lock is verified for cp312 linux_x86_64 only")
    seen = {}

    def fake_acquire_online(*args, **kwargs):
        seen.update(index=args[3], runtime_lock=kwargs.get("runtime_lock"), target=kwargs.get("target"),
                    locked=kwargs.get("locked"))
        raise ValueError("stop_after_acquisition_plan")

    monkeypatch.setattr(wc, "_acquire_online", fake_acquire_online)
    monkeypatch.setattr(wc, "is_offline_env", lambda: False)
    with pytest.raises(ValueError, match="stop_after_acquisition_plan"):
        wc.cache_and_install(sys.executable, tmp_path / "cache", ["audio-separator==0.23.0"], backend="cuda",
                             torch_bucket="cu128", prepare_only=True, runtime_lock="cu128")
    assert seen == {"index": "https://pypi.org/simple", "runtime_lock": _lock(), "target": TARGET, "locked": None}


# ---------------------------------------------------------------------------
# F1d: every resolution under the lock holds each governed distribution, the
# transitive ones included, to its locked version. The R13 attempt of 86d33b94
# was refused because cuda-bindings asks for cuda-pathfinder~=1.1 and PyPI's
# newest release (1.10.0) was planned instead of the locked 1.6.0.
# ---------------------------------------------------------------------------

def test_lock_constraints_hold_every_governed_distribution_to_its_locked_version():
    lines = wc.runtime_lock_constraints(_lock()).splitlines()
    governed = {(e["name"], e["version"]) for e in _lock().values() if wc._runtime_lock_governs(e["name"])}
    assert sorted(lines) == lines and {tuple(line.split("==")) for line in lines} == governed
    assert len(lines) == 21
    assert {"cuda-pathfinder==1.6.0", "cuda-bindings==12.9.4", "triton==3.6.0", "torch==2.10.0+cu128",
            "torchvision==0.25.0+cu128", "torchaudio==2.10.0+cu128"} <= set(lines)
    assert not any(line.split("==")[0] in {"numpy", "sympy", "filelock", "setuptools"} for line in lines)


def test_a_lock_with_two_versions_of_a_governed_name_is_invalid():
    lock = {k: dict(v) for k, v in _lock().items()}
    lock["cuda_pathfinder-1.10.0-py3-none-any.whl"] = {**lock["cuda_pathfinder-1.6.0-py3-none-any.whl"],
                                                       "version": "1.10.0",
                                                       "file": "cuda_pathfinder-1.10.0-py3-none-any.whl"}
    with pytest.raises(ValueError, match="wheelcache_lock_invalid:cuda-pathfinder"):
        wc.runtime_lock_constraints(lock)


def test_online_resolution_under_the_lock_is_constrained_to_the_locked_versions(tmp_path, monkeypatch, target_tags):
    stage = tmp_path / "stage"
    stage.mkdir()
    sha = _wheel(stage / TRITON_FILE)
    seen = []

    def fake_run_pip(command, *, cwd, capture=False, guard=None):
        if "--dry-run" in command:
            assert command.count("-c") == 1
            seen.append(Path(command[command.index("-c") + 1]).read_text(encoding="utf-8"))
            _pypi_plan(command)
        else:
            (Path(command[command.index("--dest") + 1]) / "audio_separator-0.23.0-py3-none-any.whl").write_bytes(b"as")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    lock = _lock_with_triton(sha)
    monkeypatch.setattr(wc, "_run_pip", fake_run_pip)
    monkeypatch.setattr(wc, "_pypi_published_sha256", lambda guard, name, filename: hashlib.sha256(b"as").hexdigest())
    dest = tmp_path / "dest"
    dest.mkdir()
    audit = []
    wc._acquire_online(sys.executable, stage, dest, "https://pypi.org/simple", [], ["audio-separator==0.23.0"],
                       no_deps=False, audit=audit, runtime_lock=lock, target=TARGET)
    assert seen == [wc.runtime_lock_constraints(lock)]
    assert audit[0]["lock_constraints"] == wc.runtime_lock_constraints(lock).splitlines()


def test_without_a_lock_the_resolution_carries_no_lock_constraints(tmp_path, monkeypatch):
    commands = []

    def fake_run_pip(command, *, cwd, capture=False, guard=None):
        commands.append(command)
        _fake_report(Path(command[command.index("--report") + 1]), [])
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(wc, "_run_pip", fake_run_pip)
    dest = tmp_path / "dest"
    dest.mkdir()
    audit = []
    assert wc._acquire_online(sys.executable, tmp_path, dest, "https://pypi.org/simple", [], ["six"],
                              no_deps=False, audit=audit) == []
    assert "-c" not in commands[0] and audit[0]["lock_constraints"] == []


def _plain_wheel(directory: Path, name: str, version: str, requires=(), salt=b"") -> tuple[str, str]:
    """A minimal pure-Python wheel; returns (file name, sha256)."""
    import zipfile
    dist = f"{name.replace('-', '_')}-{version}"
    path = directory / f"{dist}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{name.replace('-', '_')}/__init__.py", salt)
        zf.writestr(f"{dist}.dist-info/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
                    + "".join(f"Requires-Dist: {req}\n" for req in requires))
        zf.writestr(f"{dist}.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
    return path.name, hashlib.sha256(path.read_bytes()).hexdigest()


def _simple_index(root: Path, wheels: dict[str, list[tuple[Path, str]]]) -> str:
    """A PEP 503 file index: {canonical name: [(wheel path, sha256)]}; returns its URL."""
    for name, files in wheels.items():
        page = root / "simple" / name
        page.mkdir(parents=True)
        page.joinpath("index.html").write_text("".join(
            f'<a href="{path.as_uri()}#sha256={sha}">{path.name}</a>\n' for path, sha in files), encoding="utf-8")
    return (root / "simple").as_uri() + "/"


def _synthetic_lock(stage: Path, files: dict[str, str]) -> dict:
    return {f: {"name": wc._canonicalize_name(f.split("-")[0]), "version": f.split("-")[1], "file": f, "sha256": sha,
                "url": f"https://files.pythonhosted.org/p/{f}", "host": "files.pythonhosted.org", "slug": "cu128"}
            for f, sha in files.items()}


needs_pip = pytest.mark.skipif(
    subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode != 0, reason="needs pip")


@needs_pip
def test_a_governed_dependency_resolved_by_range_takes_the_locked_version_when_an_index_offers_a_newer_one(tmp_path):
    # Real pip, offline: the index offers cuda-pathfinder 1.10.0; the stage holds the locked cuda-bindings 12.9.4
    # (requires cuda-pathfinder~=1.1) and the locked cuda-pathfinder 1.6.0. (Same-named index bytes of a locked
    # version are the F1c case above: an https plan item replaced by the stage copy.)
    stage, offered = tmp_path / "stage", tmp_path / "offered"
    stage.mkdir()
    offered.mkdir()
    bindings = _plain_wheel(stage, "cuda-bindings", "12.9.4", ["cuda-pathfinder~=1.1"])
    pathfinder = _plain_wheel(stage, "cuda-pathfinder", "1.6.0")
    _plain_wheel(stage, "consumer", "1.0", ["cuda-bindings"])
    newer = _plain_wheel(offered, "cuda-pathfinder", "1.10.0")
    index = _simple_index(tmp_path / "index", {"cuda-pathfinder": [(offered / newer[0], newer[1])]})
    lock = _synthetic_lock(stage, dict([bindings, pathfinder]))

    # Without the lock constraints pip plans the index's newest cuda-pathfinder (what refused R13 of 86d33b94).
    report = tmp_path / "unconstrained.json"
    subprocess.run(wc._pip(sys.executable, "install", "--dry-run", "--ignore-installed", "--no-cache-dir",
                           "--only-binary=:all:", "--report", str(report), "--find-links", str(stage),
                           "--index-url", index, "consumer==1.0"), check=True, capture_output=True)
    plan = {i["metadata"]["name"]: i["metadata"]["version"] for i in json.loads(report.read_text())["install"]}
    assert plan["cuda-pathfinder"] == "1.10.0"

    # With the lock, the real acquisition plans only stage artifacts: nothing is downloaded.
    dest = tmp_path / "dest"
    dest.mkdir()
    audit = []
    assert wc._acquire_online(sys.executable, stage, dest, index, [], ["consumer==1.0"], no_deps=False,
                              audit=audit, runtime_lock=lock, target=TARGET) == []
    assert list(dest.iterdir()) == [] and audit[0]["lock_constraints"] == [
        "cuda-bindings==12.9.4", "cuda-pathfinder==1.6.0"]


@needs_pip
def test_a_locked_version_that_is_not_available_fails_closed_instead_of_taking_another(tmp_path):
    stage, offered = tmp_path / "stage", tmp_path / "offered"
    stage.mkdir()
    offered.mkdir()
    bindings = _plain_wheel(stage, "cuda-bindings", "12.9.4", ["cuda-pathfinder~=1.1"])
    _plain_wheel(stage, "consumer", "1.0", ["cuda-bindings"])
    newer = _plain_wheel(offered, "cuda-pathfinder", "1.10.0")
    index = _simple_index(tmp_path / "index", {"cuda-pathfinder": [(offered / newer[0], newer[1])]})
    lock = _synthetic_lock(stage, dict([bindings, ("cuda_pathfinder-1.6.0-py3-none-any.whl", "0" * 64)]))
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(ValueError, match="wheelcache_download_failed"):
        wc._acquire_online(sys.executable, stage, dest, index, [], ["consumer==1.0"], no_deps=False,
                           runtime_lock=lock, target=TARGET)
    assert list(dest.iterdir()) == []


@needs_pip
def test_offline_resolution_under_the_lock_is_held_to_the_locked_versions(tmp_path):
    # A cache that still holds another version of a governed distribution: offline, only the locked one counts.
    stage = tmp_path / "stage"
    stage.mkdir()
    files = {name: _plain_wheel(stage, *args) for name, args in {
        "consumer": ("consumer", "1.0", ["cuda-bindings"]),
        "bindings": ("cuda-bindings", "12.9.4", ["cuda-pathfinder~=1.1"]),
        "old": ("cuda-pathfinder", "1.6.0"),
        "new": ("cuda-pathfinder", "1.10.0")}.items()}
    local = {"conflicts": {}, "wheels": {
        f: {"pkg": wc._canonicalize_name(f.split("-")[0]), "version": f.split("-")[1], "path": stage / f, "sha256": sha,
            "from_cache": True} for f, sha in files.values()}}
    args = (sys.executable, ["consumer==1.0"], local, [], None)
    wc._preflight_offline_closure(*args, ignore_installed=True)
    wc._preflight_offline_closure(*args, ignore_installed=True,
                                  runtime_lock=_synthetic_lock(stage, dict([files["bindings"], files["old"]])))
    missing = dict([files["bindings"], ("cuda_pathfinder-1.7.0-py3-none-any.whl", "0" * 64)])
    with pytest.raises(ValueError, match="wheelcache_offline_miss"):
        wc._preflight_offline_closure(*args, ignore_installed=True, runtime_lock=_synthetic_lock(stage, missing))
