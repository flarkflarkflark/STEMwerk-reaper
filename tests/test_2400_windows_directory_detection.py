"""Directory detection against the real host filesystem (W1).

The former `io.open(path .. "/.")` probe is inverted on Windows: it rejects
directories and accepts regular files. These cases run the shipped Lua helpers
against real files and folders.
"""
import getpass
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "support" / "run_directory_detection_headless.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua") or shutil.which("lua5.3")
WINDOWS = os.name == "nt"

pytestmark = pytest.mark.skipif(LUA is None, reason="Lua interpreter required")


def run_cases(tmp_path, cases, env=None):
    cases_file = tmp_path / "cases.tsv"
    encoding = "mbcs" if WINDOWS else "utf-8"
    cases_file.write_text("".join(f"{op}\t{path}\n" for op, path in cases), encoding=encoding)
    result = subprocess.run([LUA, str(HARNESS), str(cases_file)], capture_output=True, cwd=ROOT, timeout=120,
                            env={**os.environ, **(env or {})})
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return [line == "true" for line in result.stdout.decode().split()]


def assert_cases(tmp_path, expected, env=None):
    actual = run_cases(tmp_path, [(op, path) for op, path, _ in expected], env)
    assert [(op, path, got) for (op, path, _), got in zip(expected, actual)] == expected


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "a.txt").write_text("a")
    (tmp_path / "with space é").mkdir()
    (tmp_path / "regular.txt").write_text("data")
    (tmp_path / "zero").write_bytes(b"")
    return tmp_path


@pytest.mark.parametrize("operation", ["exists", "setup_exists"])
def test_existing_missing_and_regular_files(tree, operation):
    sep = os.sep
    assert_cases(tree, [
        (operation, str(tree / "empty"), True),
        (operation, str(tree / "full"), True),
        (operation, str(tree / "with space é"), True),
        (operation, str(tree / "full") + sep, True),
        (operation, str(tree / "full").replace(os.sep, "/"), True),
        (operation, str(tree / "missing"), False),
        (operation, str(tree / "missing" / "deeper"), False),
        (operation, str(tree / "regular.txt"), False),
        (operation, str(tree / "regular.txt") + sep, False),
        (operation, str(tree / "regular.txt" / "sub"), False),
        (operation, str(tree / "zero"), False),
        (operation, "", False),
    ])


@pytest.mark.parametrize("operation", ["make", "log_make"])
def test_creation_is_truthful(tree, operation):
    assert_cases(tree, [
        (operation, str(tree / "new with space" / "nested"), True),
        (operation, str(tree / "empty"), True),
        (operation, str(tree / "regular.txt"), False),
        (operation, str(tree / "regular.txt" / "below"), False),
    ])
    assert (tree / "new with space" / "nested").is_dir()
    assert (tree / "regular.txt").read_text() == "data"


def test_writable_probe_leaves_no_residue(tree):
    assert_cases(tree, [
        ("writable", str(tree / "empty"), True),
        ("writable", str(tree / "regular.txt"), False),
        ("writable", str(tree / "missing"), False),
    ])
    assert list((tree / "empty").iterdir()) == []


@pytest.mark.skipif(not WINDOWS, reason="Windows path forms")
def test_windows_roots_unc_and_junctions(tree):
    drive = tree.drive
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tree / "junction"), str(tree / "full")],
                   check=True, capture_output=True)
    cases = [
        ("exists", drive + "\\", True),
        ("exists", drive + "/", True),
        ("exists", str(tree / "junction"), True),
        ("exists", "Q:\\" if not Path("Q:\\").exists() else str(tree / "missing"), False),
    ]
    share = f"\\\\localhost\\{drive[0]}$"
    if os.path.isdir(share):
        unc = share + str(tree)[2:]
        cases += [
            ("exists", share, True),
            ("exists", unc + "\\full", True),
            ("exists", unc + "\\regular.txt", False),
            ("exists", unc + "\\missing", False),
        ]
    try:
        assert_cases(tree, cases)
    finally:
        os.rmdir(tree / "junction")


@pytest.mark.skipif(not WINDOWS, reason="NTFS ACLs")
def test_windows_acl_denied_directory_exists_but_is_not_writable(tree):
    denied = tree / "denied"
    denied.mkdir()
    user = getpass.getuser()
    subprocess.run(["icacls", str(denied), "/deny", f"{user}:(OI)(CI)(W)"], check=True, capture_output=True)
    try:
        assert_cases(tree, [
            ("exists", str(denied), True),
            ("writable", str(denied), False),
            ("make", str(denied / "child"), False),
        ])
    finally:
        subprocess.run(["icacls", str(denied), "/remove:d", user], check=True, capture_output=True)


@pytest.mark.skipif(not WINDOWS, reason="Windows rename semantics")
def test_stale_errno_inside_reaper_never_turns_files_into_directories(tree):
    locked = tree / "locked.txt"
    locked.write_text("x")
    user = getpass.getuser()
    subprocess.run(["icacls", str(locked), "/deny", f"{user}:(R)"], check=True, capture_output=True)
    try:
        assert_cases(tree, [
            ("exists", str(locked), False),
            ("exists", str(tree / "missing"), False),
            ("exists", str(tree / "regular.txt"), False),
            ("exists", str(tree / "empty"), True),
            ("exists", os.environ.get("SystemRoot", r"C:\Windows"), True),
            ("exists", tree.drive + "\\", True),
        ], env={"STEMWERK_TEST_REAPER_ERRNO": "1"})
    finally:
        subprocess.run(["icacls", str(locked), "/remove:d", user], check=True, capture_output=True)


def test_no_other_helper_uses_the_dot_probe():
    """"/." does not detect folders on a Windows host, so it may only appear behind a host check."""
    shared = ("STEMwerk_System.lua", "STEMwerk_Setup_Internal.lua")
    host_checked = ("STEMwerk_Save_Support_Bundle.lua", "STEMwerk_Devices.lua", "STEMwerk_Log.lua")
    offenders = []
    for path in (ROOT / "scripts" / "reaper").rglob("*.lua"):
        lines = path.read_text(encoding="utf-8").splitlines()
        hits = [i for i, line in enumerate(lines) if 'io.open(path .. "/.", "r")' in line]
        if not hits:
            continue
        guarded = all(any("package.config:sub(1, 1)" in line for line in lines[max(0, i - 10):i]) for i in hits)
        if len(hits) > 1 or not (path.name in shared or (path.name in host_checked and guarded)):
            offenders.append((path.name, len(hits)))
    assert offenders == []


@pytest.mark.skipif(not WINDOWS, reason="Windows rename behaviour")
def test_support_bundle_finds_a_folder_when_the_rename_probe_fails(tmp_path):
    source = (ROOT / "scripts/reaper/STEMwerk_Save_Support_Bundle.lua").read_text(encoding="utf-8")
    start = source.index("local function pathExists(path)")
    function = source[start:source.index("local function ensureDir(path)")]
    folder = tmp_path / "Temp"
    folder.mkdir()
    script = tmp_path / "probe.lua"
    script.write_text(
        f"local SCRIPT_DIR = [[{ROOT / 'scripts/reaper'}{os.sep}]]\n"
        # A rename that fails with something other than 'access denied', while
        # REAPER's own folder listing still sees the folder.
        "os.rename = function() return nil, 'failed', 0 end\n"
        "reaper = { EnumerateFiles = function() return nil end,\n"
        "  EnumerateSubdirectories = function(dir, index)\n"
        f"    if index == 0 and dir:gsub([[\\+$]], '') == [[{folder}]] then return 'logs' end\n"
        "  end }\n"
        + function
        + f"print(pathExists([[{folder}]]), pathExists([[{folder}{os.sep}]]), "
        f"pathExists([[{tmp_path / 'absent'}]]))\n",
        encoding="utf-8")
    done = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["true", "true", "false"]
