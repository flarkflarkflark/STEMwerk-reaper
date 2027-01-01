"""Component Setup and the Support Bundle with only the files of the macOS package (29 Dec 2026).

RC2 on an M1: Setup stopped before the first component, because the receipt hashed the Linux
bootstrap script, which the package does not hold. Tests that run in the repository missed it.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
LUA = shutil.which("lua5.4") or shutil.which("lua")

CONFTEST = """
import sys
from pathlib import Path
import urllib.request  # before the switch: on a real Mac it needs a system module
real, sys.platform = sys.platform, "darwin"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/reaper/_internal"))
import stemwerk_component_setup
sys.platform = real
"""


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    repo = tmp_path_factory.mktemp("package") / "repo"
    for line in (ROOT / "installer/macos/payload-manifest.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        source, target = line.split("\t")
        if not (ROOT / source).is_file():
            continue  # made by the build
        place = repo / "scripts/reaper" / target
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / source, place)
    (repo / "tests").mkdir()
    (repo / "tests/conftest.py").write_text(CONFTEST, encoding="utf-8")
    shutil.copyfile(ROOT / "tests/test_macos_arm64_component_lifecycle.py", repo / "tests/test_lifecycle.py")
    return repo


def test_component_setup_works_with_only_the_package(package):
    assert not (package / "scripts/reaper/STEMwerk_Bootstrap_Linux.sh").exists()
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_lifecycle.py"],
                          cwd=package, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout[-3000:]


def test_an_unexpected_stop_is_written_to_the_log(tmp_path):
    sys.path.insert(0, str(REAPER / "_internal"))
    import stemwerk_component_setup as setup
    (tmp_path / "logs").mkdir()
    log = tmp_path / "logs/components.log"
    log.touch()
    setup.log_unexpected_stop(tmp_path, "apply", FileNotFoundError(2, "No such file", "x.sh"))
    assert "Setup stopped: FileNotFoundError" in log.read_text(encoding="utf-8") and "x.sh" in log.read_text(encoding="utf-8")


@pytest.mark.skipif(LUA is None or os.name != "posix", reason="needs Lua and a POSIX shell")
def test_support_bundle_accepts_the_setup_log_on_macos(tmp_path):
    source = (REAPER / "STEMwerk_Save_Support_Bundle.lua").read_text(encoding="utf-8").replace("\r\n", "\n")

    def between(start, end):
        first = source.index(start)
        return source[first:source.index(end, first)]

    base = tmp_path.resolve() / "Application Support" / "O'Neil"
    base.mkdir(parents=True)
    (base / "components.log").write_text("x")
    (base / "link.log").symlink_to(base / "components.log")
    (tmp_path / "linked").symlink_to(base)
    script = 'OS, PATH_SEP, SCRIPT_DIR, INSTALL = "macOS", "/", "", {}\n' \
        + 'function fileExists(p) local f = io.open(p, "rb") if f then f:close() return true end return false end\n' \
        + between("local function trim(value)", "local function fileExists(path)") \
        + between("local function quoteArg(arg)", "local function openPath(path)") \
        + between("PROVISIONING = {", "function PROVISIONING.read(") \
        + "for _, p in ipairs(arg) do print(PROVISIONING.safeFile(p)) end\n"
    place = tmp_path / "check.lua"
    place.write_text(script, encoding="utf-8")
    paths = [base / "components.log", base / "link.log", tmp_path / "linked/components.log", base / "missing.log"]
    done = subprocess.run([LUA, str(place), *map(str, paths)], capture_output=True, text=True, timeout=60)
    assert done.stdout.split() == ["true", "false", "false", "false"], done.stderr
    assert 'OS == "macOS" and "STEMwerk_Bootstrap_macOS.sh"' in source
