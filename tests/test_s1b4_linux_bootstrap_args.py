"""S1b.4 regression tests: Linux bootstrap torch-stack argument handling.

Covers finding F5 from reports/55-s1a-shell-argument-security-audit.md:
install_linux_torch_stack() in scripts/reaper/STEMwerk_Bootstrap_Linux.sh
must pass VENV_PY, the optional ROCm index URL and the pinned package
specifiers as literal arguments, without eval or string re-parsing.

The harness extracts the real functions from the committed script and runs
them under `sh` with synthetic stubs, benign marker files and an
argument-recording fake Python. No real pip, downloads or installations.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import textwrap
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
LINUX_BOOTSTRAP = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh"

PIN_TORCH = "1.2.3+s1b4"
PIN_VISION = "4.5.6+s1b4"
PIN_AUDIO = "7.8.9+s1b4"

UNINSTALL_ARGV = ["-m", "pip", "uninstall", "-y", "torch", "torchvision", "torchaudio"]
INSTALL_PREFIX = ["-m", "pip", "install", "--upgrade", "--force-reinstall", "--no-cache-dir"]
EXPECTED_SPECS = [f"torch=={PIN_TORCH}", f"torchvision=={PIN_VISION}", f"torchaudio=={PIN_AUDIO}"]
CPU_INDEX = "https://download.pytorch.org/whl/cpu"
ROCM_INDEX = "https://example.invalid/whl/rocm7.0"


def _bootstrap_text() -> str:
    override = os.environ.get("S1B4_SOURCE")
    if override:
        return Path(override).read_text(encoding="utf-8")
    return LINUX_BOOTSTRAP.read_text(encoding="utf-8")


def _torch_install_block(script: str) -> str:
    marker = "linux_torch_install_args() {"
    if marker not in script:
        marker = "bundled_main_has_required_torch_stack() {"
    start = script.index(marker)
    end = script.index("assert_pinned_torch_stack() {", start)
    return script[start:end]


def _write_recorder(python_path: Path) -> None:
    python_path.parent.mkdir(parents=True, exist_ok=True)
    python_path.write_text(
        textwrap.dedent(
            """\
            #!/bin/sh
            {
              printf 'argc=%s\\n' "$#"
              i=1
              for a in "$@"; do
                printf 'arg%s=%s\\n' "$i" "$a"
                i=$((i + 1))
              done
            } >> "${ARGV_RECORD_FILE}"
            printf 'invoked\\n' >> "${ARGV_COUNT_FILE}"
            printf 'RECORDER_STDOUT_MARKER\\n'
            exit "${RECORDER_RC:-0}"
            """
        ),
        encoding="utf-8",
    )
    python_path.chmod(python_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _run_torch_stack(
    tmp_path: Path,
    *,
    venv_py: Path | str,
    mode: str,
    index: str | None = None,
    recorder_rc: str | None = None,
    log_file: Path | None = None,
) -> SimpleNamespace:
    script = _bootstrap_text()
    functions = _torch_install_block(script)
    argv_record = tmp_path / "argv-record.txt"
    argv_count = tmp_path / "argv-count.txt"
    verify_count = tmp_path / "verify-count.txt"
    harness_log = tmp_path / "harness-log.txt"
    log_file = log_file or (tmp_path / "bootstrap.log")

    env = os.environ.copy()
    env.update(
        {
            "VENV_PY": str(venv_py),
            "LOG_FILE": str(log_file),
            "ARGV_RECORD_FILE": str(argv_record),
            "ARGV_COUNT_FILE": str(argv_count),
            "VERIFY_COUNT_FILE": str(verify_count),
            "HARNESS_LOG": str(harness_log),
            "PINNED_TORCH_VERSION": PIN_TORCH,
            "PINNED_TORCHVISION_VERSION": PIN_VISION,
            "PINNED_TORCHAUDIO_VERSION": PIN_AUDIO,
        }
    )
    if recorder_rc is not None:
        env["RECORDER_RC"] = recorder_rc

    harness = textwrap.dedent(
        f"""
        set -u
        log_step() {{ :; }}
        {functions}
        bundled_main_has_required_torch_stack() {{ return 1; }}
        enforce_runtime_python_pins() {{ return 0; }}
        verify_current_torch_stack() {{ printf 'called\\n' >> "${{VERIFY_COUNT_FILE}}"; return 0; }}
        if [ "{1 if index is not None else 0}" = "1" ]; then
          install_linux_torch_stack "{mode}" "${{S1B4_INDEX}}"
        else
          install_linux_torch_stack "{mode}"
        fi
        printf 'FUNC_RC=%s\\n' "$?"
        exit 0
        """
    )
    if index is not None:
        env["S1B4_INDEX"] = index

    process = subprocess.Popen(
        ["sh", "-c", harness],
        cwd=tmp_path,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout, stderr = process.communicate()
    match = re.search(r"^FUNC_RC=(\d+)$", stdout, re.MULTILINE)
    return SimpleNamespace(
        returncode=process.returncode,
        func_rc=int(match.group(1)) if match else None,
        stdout=stdout,
        stderr=stderr,
        argv_record=argv_record,
        argv_count=argv_count,
        verify_count=verify_count,
        log_file=log_file,
    )


def _read_records(path: Path) -> list[list[str]]:
    records: list[list[str]] = []
    current: list[str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("argc="):
            current = []
            records.append(current)
        elif re.match(r"^arg\d+=", line) and current is not None:
            current.append(line.split("=", 1)[1])
    return records


def _install_record(result: SimpleNamespace) -> list[str]:
    records = _read_records(result.argv_record)
    assert records, result.stderr + result.stdout
    assert records[0] == UNINSTALL_ARGV
    assert len(records) == 2
    return records[1]


def _invocation_count(result: SimpleNamespace) -> int:
    if not result.argv_count.exists():
        return 0
    return len(result.argv_count.read_text(encoding="utf-8").splitlines())


def test_cpu_fallback_passes_literal_argv_for_path_with_space_apostrophe_unicode(
    tmp_path: Path,
) -> None:
    venv_py = tmp_path / "dir with space's β☃" / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="cpu")

    assert result.func_rc == 0, result.stderr + result.stdout
    assert _install_record(result) == INSTALL_PREFIX + ["--index-url", CPU_INDEX] + EXPECTED_SPECS


def test_cpu_fallback_handles_dollar_sign_path_literally(tmp_path: Path) -> None:
    venv_py = tmp_path / "cost$100 dir" / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="cpu")

    assert result.func_rc == 0, result.stderr + result.stdout
    assert _install_record(result) == INSTALL_PREFIX + ["--index-url", CPU_INDEX] + EXPECTED_SPECS


def test_cpu_fallback_does_not_execute_command_substitution_in_venv_py(tmp_path: Path) -> None:
    marker = tmp_path / "M_S1B4_EVAL_CMDSUB"
    venv_py = f"{tmp_path}/evil$(touch {marker})/.venv/bin/python"
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="cpu")

    assert not marker.exists(), "eval re-parsed VENV_PY and executed command substitution"
    assert _invocation_count(result) == 0
    assert result.func_rc != 0


def test_cpu_fallback_handles_backticks_in_venv_py_literally(tmp_path: Path) -> None:
    marker = tmp_path / "M_S1B4_EVAL_BACKTICK"
    venv_py_dir = tmp_path / ("bt`touch " + str(marker) + "`")
    venv_py = venv_py_dir / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="cpu")

    assert not marker.exists(), "eval re-parsed VENV_PY and executed backtick substitution"
    assert result.func_rc == 0, result.stderr + result.stdout
    assert _install_record(result) == INSTALL_PREFIX + ["--index-url", CPU_INDEX] + EXPECTED_SPECS


def test_rocm_fallback_passes_index_url_as_single_literal_argument(tmp_path: Path) -> None:
    venv_py = tmp_path / "runtime" / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="rocm", index=ROCM_INDEX)

    assert result.func_rc == 0, result.stderr + result.stdout
    assert _install_record(result) == INSTALL_PREFIX + ["--index-url", ROCM_INDEX] + EXPECTED_SPECS


def test_rocm_fallback_does_not_execute_command_substitution_in_index_url(tmp_path: Path) -> None:
    venv_py = tmp_path / "runtime" / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    marker = tmp_path / "M_S1B4_EVAL_INDEX"
    result = _run_torch_stack(
        tmp_path,
        venv_py=venv_py,
        mode="rocm",
        index=f"https://example.invalid/$(touch {marker})",
    )

    assert not marker.exists(), "eval re-parsed the ROCm index URL and executed command substitution"


def test_cuda_fallback_omits_index_url(tmp_path: Path) -> None:
    venv_py = tmp_path / "runtime" / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="cuda")

    assert result.func_rc == 0, result.stderr + result.stdout
    assert _install_record(result) == INSTALL_PREFIX + EXPECTED_SPECS


def test_failed_install_returns_failure_once_without_verify(tmp_path: Path) -> None:
    venv_py = tmp_path / "runtime" / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="cpu", recorder_rc="3")

    assert result.func_rc == 1, result.stderr + result.stdout
    assert _invocation_count(result) == 2  # uninstall + exactly one install attempt
    assert not result.verify_count.exists()


def test_log_file_redirect_preserved_with_spaced_path(tmp_path: Path) -> None:
    venv_py = tmp_path / "runtime" / ".venv" / "bin" / "python"
    _write_recorder(venv_py)
    log_file = tmp_path / "log dir with spaces" / "bootstrap.log"
    log_file.parent.mkdir(parents=True)
    result = _run_torch_stack(tmp_path, venv_py=venv_py, mode="cpu", log_file=log_file)

    assert result.func_rc == 0, result.stderr + result.stdout
    assert "RECORDER_STDOUT_MARKER" in log_file.read_text(encoding="utf-8")


def test_bootstrap_contains_no_eval() -> None:
    script = _bootstrap_text()
    assert not re.search(r"(?m)^\s*eval\s", script), "eval still present in Linux bootstrap"


def test_torch_stack_args_are_not_built_via_string_splitting() -> None:
    script = _bootstrap_text()
    assert "linux_torch_install_args" not in script
    block = _torch_install_block(script)
    assert block.count('"$@"') == 6


def test_bootstrap_shell_syntax_valid() -> None:
    checked = []
    for shell, extra in (("sh", []), ("bash", ["--posix"]), ("dash", [])):
        if shutil.which(shell):
            proc = subprocess.run(
                [shell, *extra, "-n", str(LINUX_BOOTSTRAP)], capture_output=True, text=True
            )
            assert proc.returncode == 0, f"{shell} -n: {proc.stderr}"
            checked.append(shell)
    assert checked, "no shell available for syntax validation"
