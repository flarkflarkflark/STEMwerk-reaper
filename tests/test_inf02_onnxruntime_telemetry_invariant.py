"""INF-02: processing and worker entry points must never emit unsolicited ONNX Runtime
telemetry, initiate DNS lookups, or contact mobile.events.data.microsoft.com.

Includes both fast Python-level policy/ordering checks and native seccomp+ptrace
process-level tests (no model inference) that detect C++ OneCollector telemetry.
"""
from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
CORE_SRC = ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
PROCESS_SCRIPT = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
DRUMSEP_SCRIPT = ROOT / "scripts" / "reaper" / "_internal" / "stemwerk_drumsep_process.py"
MONITOR_ENV = "STEMWERK_NET_PTRACE_MONITOR"


def _clean_subprocess_env(extra: dict[str, str] | None = None, *, remove_ort: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    if remove_ort:
        env.pop("ORT_DISABLE_TELEMETRY", None)
    if extra:
        env.update(extra)
    return env


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _resolve_monitor_binary(tmp_path: Path) -> Path | None:
    explicit = os.environ.get(MONITOR_ENV, "").strip()
    if explicit and Path(explicit).is_file() and os.access(explicit, os.X_OK):
        return Path(explicit)
    if sys.platform != "linux" or platform.machine() != "x86_64":
        return None
    candidate = Path("/mnt/crypt/arch-data/stemwerk-232-qual/nvidia-inf02-20261201/tools/net_ptrace_monitor")
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    src = Path("/mnt/crypt/arch-data/stemwerk-232-qual/nvidia-inf01-revalidation-20261201/tools/net_ptrace_monitor.c")
    gcc = shutil.which("gcc")
    if src.is_file() and gcc:
        out = tmp_path / "net_ptrace_monitor"
        subprocess.run([gcc, "-O2", "-Wall", "-Wextra", "-o", str(out), str(src)], check=True)
        return out
    return None


# --- Fast in-process & subprocess policy tests ---------------------------------------------------


@pytest.mark.parametrize("initial_ort", [None, "", "0", "false", "no"])
def test_core_import_enforces_ort_disable_telemetry_without_importing_ort(initial_ort):
    code = """
import json, os, sys
sys.path.insert(0, %r)
import stemwerk_core.separator as sep
print(json.dumps({
    "ort_env": os.environ.get("ORT_DISABLE_TELEMETRY"),
    "ort_loaded": "onnxruntime" in sys.modules,
    "asep_loaded": "audio_separator" in sys.modules,
    "has_helper": callable(getattr(sep, "disable_onnxruntime_telemetry", None)),
}))
""" % (str(CORE_SRC),)
    env = _clean_subprocess_env(remove_ort=(initial_ort is None))
    if initial_ort is not None:
        env["ORT_DISABLE_TELEMETRY"] = initial_ort
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    payload = json.loads(res.stdout.strip())
    assert payload == {
        "ort_env": "1",
        "ort_loaded": False,
        "asep_loaded": False,
        "has_helper": True,
    }


def test_core_disable_helper_sets_env_before_directml_and_roformer_and_separator(monkeypatch):
    if str(CORE_SRC) not in sys.path:
        sys.path.insert(0, str(CORE_SRC))
    import stemwerk_core.separator as sep

    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    s = sep.StemSeparator(model="htdemucs", device="cpu")
    assert s.model == "htdemucs"
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"

    observed_envs = []

    fake_ort = types.SimpleNamespace(
        get_available_providers=lambda: (
            observed_envs.append(os.environ.get("ORT_DISABLE_TELEMETRY")),
            ["CPUExecutionProvider"],
        )[1],
        disable_telemetry_events=lambda: observed_envs.append("disable_telemetry_events_called"),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    assert sep._has_onnxruntime_directml_provider() is False
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"
    assert observed_envs == ["disable_telemetry_events_called", "1"]


@pytest.mark.parametrize("initial_ort", [None, "", "0", "false"])
@pytest.mark.parametrize("cli_args", [
    ["--list-devices-machine"],
    ["--plus-preflight", "vocals_hq"],
])
def test_worker_cli_enforces_ort_disable_telemetry_before_dispatch(tmp_path, initial_ort, cli_args):
    code = """
import json, os, sys
from pathlib import Path
sys.argv = [%r, *%r]
import importlib.util
spec = importlib.util.spec_from_file_location("worker_inf02", %r)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
seen = {}
orig_list = mod.list_devices_machine
def spy_list(skip_devices):
    seen["ort_env"] = os.environ.get("ORT_DISABLE_TELEMETRY")
    seen["ort_loaded_before"] = "onnxruntime" in sys.modules
    return 0
def spy_preflight(args):
    seen["ort_env"] = os.environ.get("ORT_DISABLE_TELEMETRY")
    seen["ort_loaded_before"] = "onnxruntime" in sys.modules
    return 0
mod.list_devices_machine = spy_list
mod._run_plus_preflight = spy_preflight
rc = mod.main()
print(json.dumps({"rc": rc, "seen": seen}))
""" % (str(PROCESS_SCRIPT), cli_args, str(PROCESS_SCRIPT))
    env = _clean_subprocess_env(
        {"AUDIO_SEPARATOR_MODEL_DIR": str(tmp_path / "models")},
        remove_ort=(initial_ort is None),
    )
    if initial_ort is not None:
        env["ORT_DISABLE_TELEMETRY"] = initial_ort
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    payload = json.loads(res.stdout.strip())
    assert payload["rc"] == 0
    assert payload["seen"]["ort_env"] == "1"
    assert payload["seen"]["ort_loaded_before"] is False


@pytest.mark.parametrize("route_fn", ["_run_vocals_hq_route", "_run_vocal_dereverb_route", "_run_plus_preflight"])
def test_worker_early_routes_enforce_ort_policy_directly(monkeypatch, tmp_path, route_fn):
    mod = _load_module("audio_separator_process_inf02_routes", PROCESS_SCRIPT)
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    args = types.SimpleNamespace(
        output_dir=str(tmp_path / "out"),
        input=str(tmp_path / "missing.wav"),
        device="cpu",
        skip_devices="",
        expected_workflow_adapter="",
        plus_preflight="vocals_hq",
    )
    getattr(mod, route_fn)(args)
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"


def test_worker_subprocess_env_helpers_enforce_ort_disable_telemetry(monkeypatch, tmp_path):
    mod = _load_module("audio_separator_process_inf02_env", PROCESS_SCRIPT)
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    cleaned = mod._clean_env()
    assert cleaned["ORT_DISABLE_TELEMETRY"] == "1"

    rt = tmp_path / "venv"
    (rt / "bin").mkdir(parents=True)
    (rt / "Scripts").mkdir(parents=True)
    py = rt / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    py.write_text("", encoding="utf-8")
    for backend in ("cpu", "cuda", "rocm", "directml"):
        env, _diag = mod.build_drumsep_subprocess_env({"ORT_DISABLE_TELEMETRY": "0"}, py, rt, backend)
        assert env["ORT_DISABLE_TELEMETRY"] == "1"


def test_worker_probe_scripts_set_ort_disable_telemetry_before_imports():
    text = PROCESS_SCRIPT.read_text(encoding="utf-8")
    verify_block = text[text.index("def _verify_drumsep_runtime("):text.index("def _clean_env(")]
    assert 'os.environ["ORT_DISABLE_TELEMETRY"] = "1"' in verify_block
    assert verify_block.index('os.environ["ORT_DISABLE_TELEMETRY"] = "1"') < verify_block.index("required = [")

    probe_block = text[text.index("def _probe_cuda_helper_isolation("):text.index("def _emit_drumsep_subprocess_env_diagnostics(")]
    assert 'os.environ["ORT_DISABLE_TELEMETRY"] = "1"' in probe_block
    assert probe_block.index('os.environ["ORT_DISABLE_TELEMETRY"] = "1"') < probe_block.index(
        "from audio_separator.separator import Separator"
    )


def test_drumsep_helper_receives_ort_policy_via_worker_subprocess_env(monkeypatch, tmp_path):
    mod = _load_module("audio_separator_process_inf02_dks_env", PROCESS_SCRIPT)
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    mod._disable_onnxruntime_telemetry()
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"

    rt = tmp_path / "drumsep_venv"
    (rt / "bin").mkdir(parents=True)
    (rt / "Scripts").mkdir(parents=True)
    py = rt / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    py.write_text("", encoding="utf-8")

    # Simulate _select_drumsep_runtime / _run_direct_dks_drumsep_helper env construction
    base = mod._clean_env()
    assert base["ORT_DISABLE_TELEMETRY"] == "1"
    helper_env, _diag = mod.build_drumsep_subprocess_env(base, py, rt, "cuda")
    assert helper_env["ORT_DISABLE_TELEMETRY"] == "1"

    # Also verify stemwerk_drumsep_process.py executes cleanly with that helper_env and fails closed on missing model
    res = subprocess.run(
        [
            sys.executable,
            str(DRUMSEP_SCRIPT),
            "--input", str(tmp_path / "in.wav"),
            "--output-dir", str(tmp_path / "out"),
            "--model-dir", str(tmp_path / "models"),
            "--model", "MDX23C-DrumSep-aufr33-jarredou.ckpt",
            "--result-json", str(tmp_path / "result.json"),
        ],
        env=helper_env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 1


@pytest.mark.parametrize("cache_mode", ["cold", "warm"])
@pytest.mark.parametrize("initial_ort", [None, "0"])
def test_real_core_separator_init_cold_and_warm_cache_leaves_no_ort_state(tmp_path, cache_mode, initial_ort):
    home = tmp_path / "home"
    numba_dir = tmp_path / "numba"
    models = tmp_path / "models"
    home.mkdir()
    numba_dir.mkdir()
    models.mkdir()
    if cache_mode == "warm":
        (numba_dir / "warm.nbi").write_bytes(b"warm")
    code = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, %r)
from stemwerk_core.separator import StemSeparator
os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
sep = StemSeparator(model="htdemucs", device="cpu")
inst, created, dev, dml = sep._get_separator("htdemucs", "cpu", False)
print(json.dumps({
    "ort_env": os.environ.get("ORT_DISABLE_TELEMETRY"),
    "created": created,
    "torch_device": str(inst.torch_device),
    "download_checks_exists": (Path(%r) / "download_checks.json").exists(),
    "ort_cache_files": [str(p) for p in Path(%r).rglob("*") if p.is_file()],
}))
""" % (str(CORE_SRC), str(models), str(home))
    env = _clean_subprocess_env(
        {
            "HOME": str(home),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "NUMBA_CACHE_DIR": str(numba_dir),
            "AUDIO_SEPARATOR_MODEL_DIR": str(models),
            "CUDA_VISIBLE_DEVICES": "",
        },
        remove_ort=(initial_ort is None),
    )
    if initial_ort is not None:
        env["ORT_DISABLE_TELEMETRY"] = initial_ort
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    payload = json.loads(res.stdout.strip().splitlines()[-1])
    assert payload["ort_env"] == "1"
    assert payload["created"] is True
    assert payload["download_checks_exists"] is False
    assert payload["ort_cache_files"] == []


def test_legitimate_onnxruntime_inference_session_preserved():
    onnx = pytest.importorskip("onnx")
    ort = pytest.importorskip("onnxruntime")
    import numpy as np
    from onnx import TensorProto, helper

    if str(CORE_SRC) not in sys.path:
        sys.path.insert(0, str(CORE_SRC))
    from stemwerk_core.separator import disable_onnxruntime_telemetry

    disable_onnxruntime_telemetry()
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"
    assert "CPUExecutionProvider" in ort.get_available_providers()

    x_info = helper.make_tensor_value_info("X", TensorProto.FLOAT, [1, 2])
    y_info = helper.make_tensor_value_info("Y", TensorProto.FLOAT, [1, 2])
    graph = helper.make_graph([helper.make_node("Identity", ["X"], ["Y"])], "id", [x_info], [y_info])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
    sess = ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])
    out = sess.run(None, {"X": np.array([[1.5, -2.5]], dtype=np.float32)})
    assert out[0].tolist() == [[1.5, -2.5]]


# --- Native seccomp+ptrace process-level acceptance tests (no model inference) --------------------


def _run_monitored(monitor: Path, trace_path: Path, cmd: list[str], env: dict[str, str]):
    proc = subprocess.run(
        [str(monitor), str(trace_path), "--", *cmd],
        env=env,
        capture_output=True,
        text=True,
    )
    events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    outbound = [e for e in events if e.get("outbound")]
    return proc, events, outbound


def test_native_monitor_controls_and_local_socket_distinction(tmp_path):
    monitor = _resolve_monitor_binary(tmp_path)
    if monitor is None:
        pytest.skip("seccomp+ptrace monitor unavailable on this platform")

    env = _clean_subprocess_env({"HOME": str(tmp_path / "home")})
    (tmp_path / "home").mkdir()

    # 1. DNS positive control -> caught and aborted pre-syscall (exit 99).
    proc, events, outbound = _run_monitored(
        monitor,
        tmp_path / "dns.jsonl",
        [sys.executable, "-c", "import socket; socket.getaddrinfo('raw.githubusercontent.com', 443)"],
        env,
    )
    assert proc.returncode == 99
    assert outbound, f"DNS attempt must be flagged outbound: {events}"

    # 2. Descendant HTTP connect control -> caught with 0 server hits.
    class Handler(socketserver.BaseRequestHandler):
        hits = 0

        def handle(self):
            Handler.hits += 1

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as srv:
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        proc, _events, outbound = _run_monitored(
            monitor,
            tmp_path / "http.jsonl",
            ["/bin/sh", "-c", f"{sys.executable} -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:{port}/x')\"; true"],
            env,
        )
        srv.shutdown()
    assert proc.returncode == 99
    assert outbound
    assert Handler.hits == 0

    # 3. Harmless local IPv6 capability probe (socket(AF_INET6) + bind(::1:0)) is logged but not outbound.
    proc, events, outbound = _run_monitored(
        monitor,
        tmp_path / "local_probe.jsonl",
        [sys.executable, "-c", "from urllib3.util import connection; print(connection.HAS_IPV6)"],
        env,
    )
    assert proc.returncode == 0
    assert outbound == []
    assert any(e.get("syscall") == "socket" and "AF_INET6" in e.get("detail", "") for e in events)


def test_native_unguarded_onnxruntime_triggers_telemetry_positive_control(tmp_path):
    monitor = _resolve_monitor_binary(tmp_path)
    if monitor is None:
        pytest.skip("seccomp+ptrace monitor unavailable on this platform")
    pytest.importorskip("onnxruntime")

    home = tmp_path / "home"
    home.mkdir()
    env = _clean_subprocess_env({"HOME": str(home), "XDG_CACHE_HOME": str(home / ".cache")}, remove_ort=True)
    proc, events, outbound = _run_monitored(
        monitor,
        tmp_path / "ort_unguarded.jsonl",
        [sys.executable, "-c", "import time, onnxruntime as ort; ort.get_available_providers(); time.sleep(12)"],
        env,
    )
    assert proc.returncode == 99, f"Expected unguarded onnxruntime telemetry abort; got {proc.returncode}, events={events}"
    assert outbound


@pytest.mark.parametrize("cache_mode", ["cold", "warm"])
def test_native_inf02_processing_init_and_optional_helpers_emit_zero_telemetry(tmp_path, cache_mode):
    monitor = _resolve_monitor_binary(tmp_path)
    if monitor is None:
        pytest.skip("seccomp+ptrace monitor unavailable on this platform")
    pytest.importorskip("onnxruntime")
    pytest.importorskip("audio_separator")
    pytest.importorskip("onnx")

    home = tmp_path / f"home_{cache_mode}"
    numba_dir = tmp_path / f"numba_{cache_mode}"
    models = tmp_path / f"models_{cache_mode}"
    for d in (home, numba_dir, models):
        d.mkdir()
    if cache_mode == "warm":
        (numba_dir / "warm.nbi").write_bytes(b"warm")

    env = _clean_subprocess_env({
        "HOME": str(home),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "NUMBA_CACHE_DIR": str(numba_dir),
        "AUDIO_SEPARATOR_MODEL_DIR": str(models),
        "ORT_DISABLE_TELEMETRY": "0",  # Contradictory launcher setting!
        "CUDA_VISIBLE_DEVICES": "",
    })

    # Exercise Normal Stems Separator initialization and synthetic ORT session,
    # holding >11s so ONNX Runtime's ~9s telemetry timer would fire if not suppressed.
    code = """
import os, sys, time
import numpy as np
import onnx
from onnx import TensorProto, helper
sys.path.insert(0, %r)
from stemwerk_core.separator import StemSeparator
os.environ["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
sep = StemSeparator(model="htdemucs", device="cpu")
inst, _, _, _ = sep._get_separator("htdemucs", "cpu", False)

import onnxruntime as ort
x_info = helper.make_tensor_value_info("X", TensorProto.FLOAT, [1, 2])
y_info = helper.make_tensor_value_info("Y", TensorProto.FLOAT, [1, 2])
graph = helper.make_graph([helper.make_node("Identity", ["X"], ["Y"])], "id", [x_info], [y_info])
model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
sess = ort.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])
assert sess.run(None, {"X": np.array([[1.5, -2.5]], dtype=np.float32)})[0].tolist() == [[1.5, -2.5]]

time.sleep(11.5)
""" % (str(CORE_SRC),)

    proc, events, outbound = _run_monitored(
        monitor,
        tmp_path / f"inf02_{cache_mode}.jsonl",
        [sys.executable, "-c", code],
        env,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nevents={events}"
    assert outbound == []
    assert not (models / "download_checks.json").exists()
    assert not list((home / ".cache" / "Microsoft").glob("**/*")) if (home / ".cache" / "Microsoft").exists() else True


def test_native_worker_main_and_drumsep_main_emit_zero_telemetry(tmp_path):
    monitor = _resolve_monitor_binary(tmp_path)
    if monitor is None:
        pytest.skip("seccomp+ptrace monitor unavailable on this platform")
    pytest.importorskip("onnxruntime")
    pytest.importorskip("audio_separator")

    home = tmp_path / "home_worker"
    models = tmp_path / "models_worker"
    home.mkdir()
    models.mkdir()
    env = _clean_subprocess_env({
        "HOME": str(home),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "AUDIO_SEPARATOR_MODEL_DIR": str(models),
        "ORT_DISABLE_TELEMETRY": "0",
        "CUDA_VISIBLE_DEVICES": "",
    })

    # Exercise audio_separator_process.main() (--check path imports Separator -> onnxruntime)
    # and verify worker's build_drumsep_subprocess_env() passes ORT_DISABLE_TELEMETRY=1 to a
    # DrumSep helper child importing onnxruntime/audio_separator, holding >11.5s.
    code = """
import importlib.util, os, subprocess, sys, time
sys.argv = [%r, "--check"]
spec = importlib.util.spec_from_file_location("worker_main_inf02", %r)
wmod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wmod)
assert wmod.main() == 0
assert os.environ.get("ORT_DISABLE_TELEMETRY") == "1"

child_env, _ = wmod.build_drumsep_subprocess_env(wmod._clean_env(), sys.executable, os.path.dirname(os.path.dirname(sys.executable)), "cpu")
assert child_env.get("ORT_DISABLE_TELEMETRY") == "1"
subprocess.run(
    [sys.executable, "-c", "import time; from audio_separator.separator import Separator; time.sleep(11.5)"],
    env=child_env,
    check=True,
)
""" % (str(PROCESS_SCRIPT), str(PROCESS_SCRIPT))

    proc, events, outbound = _run_monitored(
        monitor,
        tmp_path / "worker_drumsep_main.jsonl",
        [sys.executable, "-c", code],
        env,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nevents={events}"
    assert outbound == []
    assert not (models / "download_checks.json").exists()
