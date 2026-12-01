from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
INTERNAL = REAPER / "_internal"


def test_canonical_version_reads_package_then_main_header(tmp_path):
    lua = shutil.which("lua")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    scripts = tmp_path / "scripts/reaper"
    scripts.mkdir(parents=True)
    (scripts / "STEMwerk.lua").write_text("-- @version 4.5.6\n")
    version = tmp_path / "VERSION"
    version.write_text(" 7.8.9 \n")
    probe = tmp_path / "version.lua"
    probe.write_text(
        'local paths = dofile(arg[1])\n'
        'assert(paths.resolveVersion(arg[2]) == "7.8.9")\n'
        'assert(os.remove(arg[3]))\n'
        'assert(paths.resolveVersion(arg[2]) == "4.5.6")\n'
        'assert(paths.versionedTitle("STEMwerk", "") == "STEMwerk")\n'
        'assert(paths.versionedTitle("Setup", "4.5.6") == "Setup (v4.5.6)")\n'
    )
    subprocess.run([lua, str(probe), str(INTERNAL / "STEMwerk_Path_Helper.lua"),
                    str(scripts) + "/", str(version)], check=True)


def test_gui_and_diagnostics_share_canonical_version():
    main = (REAPER / "STEMwerk.lua").read_text()
    setup = (INTERNAL / "STEMwerk_Setup_Internal.lua").read_text()
    components = (INTERNAL / "STEMwerk_Setup_Components.lua").read_text()
    support = (REAPER / "STEMwerk_Save_Support_Bundle.lua").read_text()
    assert "local APP_VERSION = PATH_STATE.helper.resolveVersion(script_path)" in main
    assert "PATH_HELPER.resolveVersion(RAW_SCRIPT_DIR)" in setup
    assert "version = SETUP_VERSION" in setup
    assert "ctx.version" in components
    assert "2.3.2-dev" not in components
    assert "PATH_HELPER.resolveVersion(SCRIPT_DIR)" in support


def test_setup_unknown_status_only_shows_checking_during_a_job():
    components = (INTERNAL / "STEMwerk_Setup_Components.lua").read_text()
    assert 'elseif job then\n                subStatus = tr("components_status_checking")' in components
