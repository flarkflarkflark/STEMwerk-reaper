from pathlib import Path
import subprocess
import sys

import pytest


INTERNAL = Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup


def _report(**overrides):
    report = {
        "installed_versions": {"beartype": "0.18.5", "torch": "2.5.1+cpu"},
        "missing_imports": ["beartype"],
        "missing_packages": ["rotary-embedding-torch"],
        "conflicting_packages": [],
        "version_mismatches": ["onnx2torch"],
    }
    report.update(overrides)
    return report


def test_main_repair_targets_are_exact_and_preserve_torch_and_managed_diffq():
    report = _report(
        installed_versions={"beartype": "0.18.5", "torch": setup.CUDA_PROFILE["torch"]},
        missing_imports=["beartype", "diffq", "torch"],
        missing_packages=["diffq", "rotary-embedding-torch"],
    )

    targets = setup.repair_targets_for_main_dependencies(report)

    assert targets["force_reinstall_no_deps"] == ["beartype==0.18.5"]
    assert targets["install_packages"] == [
        "diffq",
        "onnx2torch==1.5.15",
        "rotary-embedding-torch==0.6.5",
    ]
    assert all(not target.startswith("torch==") for values in targets.values() for target in values)


def test_drumsep_repair_uses_complete_profile_constraints():
    report = _report(
        installed_versions={"beartype": "0.18.5"},
        missing_packages=[],
        version_mismatches=[],
    )

    cpu = setup.repair_targets_for_drumsep_dependencies(report, source="cpu")
    rocm = setup.repair_targets_for_drumsep_dependencies(
        report,
        source="rocm",
        rocm_profile="rocm7.0",
    )

    assert cpu["force_reinstall_no_deps"] == ["beartype==0.18.5"]
    assert rocm["force_reinstall_no_deps"] == cpu["force_reinstall_no_deps"]


def test_missing_or_conflicting_trusted_pins_fail_closed():
    with pytest.raises(ValueError, match="repair_pin_missing:beartype"):
        setup.repair_targets_for_main_dependencies(_report(), pins={"onnx2torch": "1.5.15"})

    with pytest.raises(ValueError, match="repair_pin_conflict:beartype"):
        setup.repair_targets_for_main_dependencies(
            _report(missing_packages=[], version_mismatches=[]),
            pins=["beartype==0.18.5", "Beartype==0.19.0"],
        )


def test_legacy_julius_candidate_is_not_selected_for_repair():
    report = _report(
        installed_versions={"julius": "0.2.7"},
        missing_imports=[],
        missing_packages=[],
        version_mismatches=["julius"],
        legacy_julius_candidate=True,
    )

    targets = setup.repair_targets_for_drumsep_dependencies(report)

    assert targets == {"force_reinstall_no_deps": [], "install_packages": []}


@pytest.mark.parametrize("with_constraints", [False, True])
def test_bootstrap_repair_argv_uses_exact_specs_with_or_without_constraints(tmp_path, with_constraints):
    boot = (INTERNAL.parent / "STEMwerk_Bootstrap_Linux.sh").read_text(encoding="utf-8")
    start = boot.index("          while IFS='|' read -r _repair_kind _repair_pkg; do")
    end = boot.index("\nEOF", boot.index("done <<EOF", start)) + 4
    loop = boot[start:end]
    calls = tmp_path / "pip-argv"
    constraints = str(tmp_path / "constraints.txt") if with_constraints else ""
    script = f"""set -u
VENV_PY=/unused/python
CONSTRAINTS_FILE={str(constraints)!r}
audio_install_log={str(tmp_path / 'audio-install.log')!r}
managed_diffq_required=0
_target_rc=0
_targeted_repair_plan='reinstall|beartype==0.18.5'
pip_install_with_scope() {{ _scope="$1"; _py="$2"; shift 2; printf '%s\\n' "$*" >> {str(calls)!r}; }}
{loop}
"""
    subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True)

    argv = calls.read_text(encoding="utf-8").strip()
    assert "--force-reinstall --no-deps beartype==0.18.5" in argv
    assert ("-c " in argv) is with_constraints


def test_bootstrap_managed_diffq_route_does_not_use_generic_pip(tmp_path):
    boot = (INTERNAL.parent / "STEMwerk_Bootstrap_Linux.sh").read_text(encoding="utf-8")
    start = boot.index("          while IFS='|' read -r _repair_kind _repair_pkg; do")
    end = boot.index("\nEOF", boot.index("done <<EOF", start)) + 4
    loop = boot[start:end]
    calls = tmp_path / "calls"
    script = f"""set -u
VENV_PY=/unused/python
CONSTRAINTS_FILE=
managed_diffq_required=1
_target_rc=0
_targeted_repair_plan='install|diffq'
pip_install_with_scope() {{ printf 'generic-pip\\n' >> {str(calls)!r}; }}
install_managed_diffq_wheel() {{ printf 'managed-diffq\\n' >> {str(calls)!r}; }}
{loop}
"""
    subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True)

    assert calls.read_text(encoding="utf-8") == "managed-diffq\n"
