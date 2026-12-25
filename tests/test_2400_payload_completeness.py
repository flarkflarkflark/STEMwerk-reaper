"""Every script a packaged script needs at run time must be in that package.

The needed files are read from the sources themselves (file names in string
literals and Python imports), not from a hand-kept list, so a new module that
is wired into the code but not into a package fails here.
"""
import importlib.util
import re
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts/reaper"
SCRIPT_SUFFIXES = (".lua", ".py", ".ps1", ".sh", ".json", ".txt")

# Files that shared code names but that a platform never opens. Each entry is a
# statement about the code; test_platform_exceptions_stay_true guards them.
LINUX_ONLY = {
    "STEMwerk_Bootstrap_Linux.sh",
    "STEMwerk_Bootstrap_Linux_Launcher.sh",
    "_internal/STEMwerk_Linux_Setup_Guide.txt",
    "_internal/stemwerk_drum_identity.py",
}
NOT_NEEDED = {
    "windows": LINUX_ONLY | {"STEMwerk_Bootstrap_macOS.sh", "_internal/STEMwerk_Managed_Python.sh"},
    "macos": LINUX_ONLY | {"STEMwerk_Bootstrap_Windows.ps1"},
    "linux": {"STEMwerk_Bootstrap_Windows.ps1", "STEMwerk_Bootstrap_macOS.sh"},
    "reapack": set(),
}

# Without these a package cannot do anything at all.
ENTRY_POINTS = {
    "STEMwerk.lua",
    "STEMwerk-SETUP.lua",
    "audio_separator_process.py",
}
PLATFORM_ENTRY_POINTS = {
    "windows": {"STEMwerk_Bootstrap_Windows.ps1"},
    "macos": {"STEMwerk_Bootstrap_macOS.sh"},
    "linux": {"STEMwerk_Bootstrap_Linux.sh"},
    "reapack": {"STEMwerk_Bootstrap_Windows.ps1", "STEMwerk_Bootstrap_macOS.sh",
                "STEMwerk_Bootstrap_Linux.sh"},
}


def repository_scripts():
    """Installed relative path -> repository file, for every runtime script."""
    found = {}
    for base, prefix in ((SCRIPTS, ""), (ROOT / "i18n", "i18n/")):
        for path in sorted(base.rglob("*")):
            relative = path.relative_to(base).as_posix()
            if not path.is_file() or path.suffix not in SCRIPT_SUFFIXES:
                continue
            if "__pycache__" in relative or relative.startswith("vendor/wheels/"):
                continue
            # The test suite itself rewrites this scratch file.
            if relative == "python_override_test.txt" or ".egg-info" in relative:
                continue
            # The root i18n directory is the one that is packaged.
            found[prefix + relative] = path
    return found


def windows_package():
    text = (ROOT / "installer/windows/STEMwerk_Windows_Payload.iss").read_text(encoding="utf-8")
    text += (ROOT / "installer/windows/STEMwerk.iss").read_text(encoding="utf-8")
    shipped = set()
    for source, destination in re.findall(r'^Source:\s*"([^"]+)";\s*DestDir:\s*"\{app\}([^"]*)"', text, re.M):
        name = source.replace("\\", "/").rsplit("/", 1)[-1]
        folder = destination.strip("\\").replace("\\", "/")
        shipped.add(f"{folder}/{name}" if folder else name)
    return shipped


def macos_package():
    manifest = (ROOT / "installer/macos/payload-manifest.txt").read_text(encoding="utf-8")
    return {line.split("\t")[1] for line in manifest.splitlines()
            if line and not line.startswith("#")}


def linux_package():
    """What stage_payload.sh copies: the script tree and i18n, minus its excludes."""
    staging = (ROOT / "installer/linux/stage_payload.sh").read_text(encoding="utf-8")
    assert '"$root_dir/scripts/reaper/"' in staging and '"$root_dir/i18n"' in staging
    excludes = re.findall(r"--exclude='([^']+)'", staging)

    def excluded(relative):
        parts = PurePosixPath(relative)
        for pattern in excludes:
            if pattern.endswith("/"):
                folder = pattern.strip("/")
                if relative.startswith(folder + "/") or f"/{folder}/" in f"/{relative}":
                    return True
            elif parts.match(pattern):
                return True
        return False

    return {relative for relative in repository_scripts() if not excluded(relative)}


def reapack_package():
    """The checked-in index plus the modules the release index generator adds."""
    shipped = set()
    for source in ET.parse(ROOT / "index.xml").getroot().iter("source"):
        path = unquote(urlsplit(source.text.strip()).path).split("/", 4)[4]
        if path.startswith("scripts/reaper/"):
            shipped.add(path[len("scripts/reaper/"):])
        else:
            shipped.add(path)
    spec = importlib.util.spec_from_file_location(
        "_payload_builder", ROOT / "tools/build_modular_setup_resources.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return shipped | {f"_internal/{name}" for name in builder.DEVELOPMENT_PAYLOAD}


PACKAGES = {
    "windows": windows_package,
    "macos": macos_package,
    "linux": linux_package,
    "reapack": reapack_package,
}


def referenced_scripts(relative, text, scripts):
    """Repository scripts that this file names or imports."""
    by_name = {}
    for candidate in scripts:
        by_name.setdefault(candidate.rsplit("/", 1)[-1], set()).add(candidate)

    names = set()
    if relative.endswith(".lua"):
        literals = re.findall(r'"([^"\n]*)"|\'([^\'\n]*)\'', re.sub(r"(?m)^\s*--.*$", "", text))
    else:
        literals = re.findall(r'"([^"\n]*)"|\'([^\'\n]*)\'', re.sub(r"(?m)^\s*#.*$", "", text))
    for pair in literals:
        literal = pair[0] or pair[1]
        names.update(re.findall(r"[A-Za-z0-9_\-]+\.(?:lua|py|ps1|sh|json|txt)\b", literal))

    found = set()
    for name in names:
        found |= by_name.get(name, set())

    if relative.endswith(".py"):
        for module in re.findall(r"(?m)^\s*(?:from|import)\s+\.?([A-Za-z_]\w*)", text):
            found |= by_name.get(f"{module}.py", set())
            if module == "stemwerk_core":
                found |= {s for s in scripts if "/src/stemwerk_core/" in f"/{s}"}
    return found - {relative}


def missing_references(platform, shipped, scripts=None):
    """{missing file: [packaged files that need it]} for one platform."""
    scripts = scripts or repository_scripts()
    missing = {}
    for relative in sorted(shipped & set(scripts)):
        if not relative.endswith((".lua", ".py", ".ps1", ".sh")):
            continue
        text = scripts[relative].read_text(encoding="utf-8-sig", errors="replace")
        for needed in referenced_scripts(relative, text, scripts):
            if needed not in shipped and needed not in NOT_NEEDED[platform]:
                missing.setdefault(needed, []).append(relative)
    return missing


@pytest.mark.parametrize("platform", sorted(PACKAGES))
def test_every_script_needed_at_run_time_is_packaged(platform):
    missing = missing_references(platform, PACKAGES[platform]())
    assert not missing, "\n".join(
        f"{platform} package lacks {name}, needed by {', '.join(users)}"
        for name, users in sorted(missing.items()))


@pytest.mark.parametrize("platform", sorted(PACKAGES))
def test_entry_points_are_packaged(platform):
    assert (ENTRY_POINTS | PLATFORM_ENTRY_POINTS[platform]) <= PACKAGES[platform]()


@pytest.mark.parametrize("module", [
    "_internal/stemwerk_drumsep_launcher.py",
    "_internal/stemwerk_drumsep_process.py",
    "_internal/stemwerk_component_setup.py",
])
def test_the_check_notices_a_removed_module(module):
    shipped = windows_package()
    assert module in missing_references("windows", shipped - {module})


def test_platform_exceptions_stay_true():
    setup = (SCRIPTS / "_internal/stemwerk_component_setup.py").read_text(encoding="utf-8")
    assert re.search(r'(?m)^if sys\.platform\.startswith\("linux"\):\n    import stemwerk_drum_identity', setup)
    assert len(re.findall(r"import stemwerk_drum_identity", setup)) == 1
    everything = set(repository_scripts())
    for names in NOT_NEEDED.values():
        assert names <= everything


def test_missing_drum_helper_is_named(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("_payload_worker", SCRIPTS / "audio_separator_process.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    helper = tmp_path / "stemwerk_drumsep_process.py"
    helper.write_text("")
    launcher = tmp_path / "stemwerk_drumsep_launcher.py"
    monkeypatch.setattr(worker, "_drumsep_helper_path", lambda: helper)
    monkeypatch.setattr(worker, "_drumsep_launcher_path", lambda: launcher)
    monkeypatch.setattr(worker, "build_drumsep_subprocess_env", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(worker, "_emit_drumsep_subprocess_env_diagnostics", lambda *a: None)
    ok, _, reason, detail = worker._run_direct_dks_drumsep_helper(
        tmp_path / "input.wav", tmp_path, tmp_path, tmp_path / "python", "model", "model")
    assert (ok, reason) == (False, "drumsep_helper_failed")
    assert detail == f"helper script missing: {launcher}"
