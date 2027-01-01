import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
LAUNCHER = INTERNAL / "stemwerk_drumsep_launcher.py"


def _load_worker():
    spec = importlib.util.spec_from_file_location(
        "audio_separator_process_optimization_test",
        ROOT / "scripts/reaper/audio_separator_process.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_drumsep_environment_strips_inherited_pythonoptimize(tmp_path):
    worker = _load_worker()
    runtime_venv = tmp_path / "venv"
    runtime_python = runtime_venv / "bin/python"
    runtime_python.parent.mkdir(parents=True)
    runtime_python.touch()

    env, diagnostics = worker.build_drumsep_subprocess_env(
        {"PYTHONOPTIMIZE": "2", "PATH": "/usr/bin"},
        runtime_python,
        runtime_venv,
        "cpu",
    )

    assert "PYTHONOPTIMIZE" not in env
    assert diagnostics["drumsep_python_optimize"] == "inherited_removed"


def _dummy_helper(tmp_path):
    helper = tmp_path / "helper.py"
    helper.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "Path(sys.argv[1]).write_text(json.dumps({\n"
        "    'argv': sys.argv,\n"
        "    'python_optimize': sys.flags.optimize,\n"
        "}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    return helper


def test_guarded_launcher_preserves_helper_argv_and_reports_optimize_zero(tmp_path):
    helper = _dummy_helper(tmp_path)
    observed = tmp_path / "observed.json"
    extra = ["--input", "audio file.wav", "--flag"]

    result = subprocess.run(
        [sys.executable, str(LAUNCHER), str(helper), str(observed), *extra],
        capture_output=True,
        text=True,
        env={key: value for key, value in os.environ.items() if key != "PYTHONOPTIMIZE"},
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(observed.read_text(encoding="utf-8"))
    assert payload["argv"] == [str(helper), str(observed), *extra]
    assert payload["python_optimize"] == 0
    assert "python_optimize=0" in result.stderr


def test_guarded_launcher_refuses_optimized_interpreter_before_helper_import(tmp_path):
    helper = _dummy_helper(tmp_path)
    observed = tmp_path / "observed.json"
    result_json = tmp_path / "result.json"

    result = subprocess.run(
        [
            sys.executable,
            "-O",
            str(LAUNCHER),
            str(helper),
            str(observed),
            "--result-json",
            str(result_json),
        ],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert not observed.exists()
    assert json.loads(result_json.read_text(encoding="utf-8")) == {
        "ok": False,
        "error_reason": "drumsep_python_optimized",
        "error_stage": "stage2_runtime",
        "message": "DrumSep requires an unoptimized Python runtime. Run Setup/Repair.",
        "python_optimize": 1,
    }
    assert "python_optimize=1" in result.stderr


def test_worker_dispatches_guarded_launcher_with_unchanged_helper_arguments(tmp_path, monkeypatch):
    from tests.test_drumsep_helper_watchdog import _prepare_helper_environment, _write_success_result

    worker = _load_worker()
    input_path, output_root, model_cache_dir, drumsep_python = _prepare_helper_environment(
        tmp_path, monkeypatch, worker
    )
    _write_success_result(output_root)
    captured = {}

    class FakeProcess:

        pid = 4242  # logged as drumsep_helper_pid
        returncode = 0

        def poll(self):
            return 0

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return FakeProcess()

    monkeypatch.setattr(worker.subprocess, "Popen", fake_popen)

    ok, _stems, reason, _detail = worker._run_direct_dks_drumsep_helper(
        input_path,
        output_root,
        model_cache_dir,
        drumsep_python,
        "requested.ckpt",
        "resolved.ckpt",
        route="wrapper",
        device="cpu",
        requested_device="cpu",
        backend_runtime="rocm",
    )

    assert ok is True and reason == ""
    cmd = captured["cmd"]
    assert cmd[:3] == [str(drumsep_python), str(worker._drumsep_launcher_path()), str(worker._drumsep_helper_path())]
    assert cmd[3:] == [
        "--input", str(input_path),
        "--output-dir", str(output_root),
        "--model-dir", str(model_cache_dir),
        "--model", "resolved.ckpt",
        "--result-json", str(output_root / "drumsep_result.json"),
        "--log-file", str(output_root / "drumsep_helper.log"),
        "--route", "wrapper",
        "--device", "cpu",
        "--requested-device", "cpu",
        "--backend-runtime", "rocm",
    ]
