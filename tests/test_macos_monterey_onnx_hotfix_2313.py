"""Focused contracts for the v2.3.1.3 Intel Monterey ONNX hotfix."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "scripts/reaper/STEMwerk_Bootstrap_macOS.sh"
NETWORK = os.environ.get("STEMWERK_NETWORK_TESTS") == "1"
needs_network = pytest.mark.skipif(not NETWORK, reason="set STEMWERK_NETWORK_TESTS=1")


def _bootstrap_text() -> str:
    return BOOTSTRAP.read_text(encoding="utf-8")


def _shell_function(name: str) -> str:
    script = _bootstrap_text()
    start = script.index(f"{name}() {{")
    end = script.index("\n}\n", start) + len("\n}\n")
    return script[start:end]


@pytest.mark.parametrize(
    ("architecture", "macos_major", "expected"),
    (
        ("x86_64", "12", "1.20.1"),
        ("x86_64", "11", ""),
        ("x86_64", "13", ""),
        ("x86_64", "15", ""),
        ("arm64", "12", ""),
        ("arm64", "13", ""),
        ("arm64", "14", ""),
    ),
)
def test_onnx_pin_platform_selection(
    architecture: str, macos_major: str, expected: str
) -> None:
    """Execute the production selector rather than duplicating its policy in Python."""
    function = _shell_function("select_macos_onnx_version")
    result = subprocess.run(
        [
            "/bin/sh",
            "-c",
            'PINNED_ONNX_VERSION_MONTEREY_INTEL="1.20.1"\n'
            + function
            + '\nselect_macos_onnx_version "$1" "$2"',
            "stemwerk-onnx-selector",
            architecture,
            macos_major,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == expected


def test_monterey_onnx_install_is_pinned_and_binary_only() -> None:
    script = _bootstrap_text()
    assert 'PINNED_ONNX_VERSION_MONTEREY_INTEL="1.20.1"' in script
    assert (
        'PINNED_ONNX_VERSION="$(select_macos_onnx_version '
        '"${MAC_ARCH}" "${MACOS_VERSION_MAJOR}")"'
    ) in script

    requirement = '"onnx==${PINNED_ONNX_VERSION}"'
    locations = [
        index for index in range(len(script)) if script.startswith(requirement, index)
    ]
    assert locations, "the selected ONNX pin must be installed explicitly"
    for index in locations:
        command_prefix = script[max(0, index - 300) : index]
        assert "--only-binary=onnx" in command_prefix

    preflight = script[
        script.index("preflight_install_plan() {") :
        script.index("preflight_managed_python_available() {")
    ]
    assert "onnx==${PINNED_ONNX_VERSION}" in preflight
    assert '_pf_onnx_binary_option="--only-binary=onnx"' in preflight

    # The pre-existing path remains intact for Apple Silicon and macOS 13+.
    assert (
        'install_with_optional_bundled_wheels "${VENV_PY}" '
        '-c "${MACOS_CONSTRAINTS_FILE}" "${PACKAGE}"'
    ) in script
    assert (
        'install_with_optional_bundled_wheels "${VENV_PY}" "${PACKAGE}"'
    ) in script


def test_runtime_policy_checks_onnx_only_when_the_platform_pin_is_active() -> None:
    script = _bootstrap_text()
    policy = script[
        script.index("probe_existing_runtime_policy() {") :
        script.index("verify_audio_separator_runtime_deps() {")
    ]
    assert 'expected_onnx = "${PINNED_ONNX_VERSION}"' in policy
    assert 'if expected_onnx:' in policy
    assert 'expected["onnx"] = expected_onnx' in policy
    assert 'imports["onnx"] = "onnx"' in policy

    assertion = script[
        script.index("assert_pinned_torch_stack() {") :
        script.index("log_final_dependency_versions() {")
    ]
    assert 'expected_onnx = "${PINNED_ONNX_VERSION}"' in assertion
    assert "if expected_onnx:" in assertion
    assert 'import_module_version("onnx")' in assertion
    assert 'add_failure("onnx", expected_onnx' in assertion


def test_repair_policy_probe_precedes_any_venv_removal() -> None:
    """A matching Repair runtime must take the non-mutating policy path."""
    script = _bootstrap_text()
    probe = script.index(
        '_runtime_policy_probe="$(probe_existing_runtime_policy '
        '"${RUNTIME_BASE}/.venv/bin/python" || true)"'
    )
    mutation = script.index('MUTATION_STARTED="true"', probe)
    repair_window = script[probe:mutation]
    assert r"match\|*)" in repair_window
    assert 'MACOS_RUNTIME_POLICY_REASON="runtime_policy_match"' in repair_window
    assert 'log "MACOS_RUNTIME_POLICY_MUTATION_STARTED=false"' in repair_window
    assert 'rm -rf "${RUNTIME_BASE}/.venv"' not in repair_window


@needs_network
def test_monterey_cp312_onnx_pin_downloads_a_binary_wheel(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "onnx==1.20.1",
            "--no-deps",
            "--only-binary=onnx",
            "--implementation",
            "cp",
            "--python-version",
            "3.12",
            "--abi",
            "cp312",
            "--platform",
            "macosx_12_0_x86_64",
            "--dest",
            str(tmp_path),
            "--quiet",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    artifacts = [path.name for path in tmp_path.iterdir()]
    assert artifacts == ["onnx-1.20.1-cp312-abi3-macosx_12_0_universal2.whl"]
