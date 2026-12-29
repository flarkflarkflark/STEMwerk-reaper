"""STEMwerk.ReaperPkg holds the same files as ReaPack, in the folder every installer uses."""
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "Scripts/STEMwerk-reaper/"


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    out = tmp_path_factory.mktemp("pkg") / "STEMwerk.ReaperPkg"
    subprocess.run([sys.executable, str(ROOT / "tools/build_reaper_package.py"), "--output", str(out), "--label", "RC1"], check=True)
    with zipfile.ZipFile(out) as archive:
        assert archive.testzip() is None
        return {name: archive.read(name) for name in archive.namelist()}


def test_manifest_and_information(package):
    manifest = package["reaper-package-info.txt"].decode()
    assert 'NAME "STEMwerk"' in manifest and 'VERSION "2.4.0.0 RC1"' in manifest
    # REAPER shows at most about 16 KB.
    assert len(package["STEMwerk-info.txt"]) < 16000
    supported = ("Scripts/", "os_mac/Scripts/", "os_linux/Scripts/")
    for name in package:
        assert name in ("reaper-package-info.txt", "STEMwerk-info.txt") or name.startswith(supported), name


def test_the_package_is_for_linux_and_macos(package):
    """Windows needs the Setup. REAPER warns there when no os_ folder matches, unless OS_NO_WARN is set."""
    assert "OS_NO_WARN" not in package["reaper-package-info.txt"].decode()
    systems = {name.split("/", 1)[0] for name in package if name.startswith("os_")}
    assert systems == {"os_mac", "os_linux"}
    information = package["STEMwerk-info.txt"].decode()
    assert information.index("ON WINDOWS: DO NOT USE THIS FILE") < information.index("NEXT STEP")


def test_every_file_of_the_reapack_index_is_inside(package):
    index = (ROOT / "index.xml").read_text(encoding="utf-8")
    listed = {name.replace("../", "", 1) for name in re.findall(r'<source file="([^"]+)"', index)}
    inside = {name.split(FOLDER, 1)[1] for name in package if FOLDER in name}
    assert listed <= inside
    for name in listed:
        if (ROOT / "scripts/reaper" / name).is_file():
            stored = package[FOLDER + name if FOLDER + name in package else "os_mac/" + FOLDER + name]
            assert stored == (ROOT / "scripts/reaper" / name).read_bytes(), name


def test_component_setup_is_inside(package):
    """RC2 had none of these; it worked only on a computer with an older STEMwerk."""
    for name in ("stemwerk_component_setup.py", "stemwerk_components.json", "stemwerk_core_models.json",
                 "stemwerk_wheel_cache.py", "stemwerk_model_provision.py", "STEMwerk_Setup_Components.lua"):
        assert FOLDER + "_internal/" + name in package, name


def test_only_real_actions_reach_the_action_list(package):
    manifest = package["reaper-package-info.txt"].decode()
    skipped = re.findall(r"^SCRIPT_NO_REG (.+)$", manifest, re.M)

    def registered(name):
        return not any(name.startswith(s[:-1]) if s.endswith("*") else name == s for s in skipped)

    actions = {name.split(FOLDER, 1)[1] for name in package
               if name.endswith((".lua", ".py", ".eel")) and registered(name.replace("os_mac/", ""))}
    toolbar = (ROOT / "scripts/reaper/STEMwerk_Setup_Toolbar.lua").read_text(encoding="utf-8")
    wanted = set(re.findall(r'"(STEMwerk[\w-]*\.lua)"', toolbar.split("local scriptFiles = {", 1)[1].split("}", 1)[0]))
    assert actions == wanted | {"STEMwerk_Setup_Toolbar.lua"}
