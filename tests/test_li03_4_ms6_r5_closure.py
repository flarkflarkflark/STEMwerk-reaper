"""LI-03.4 MS6-R5 -- closure of Finding 6 (model-ownership lookup), defects 6-A to 6-E.

The ownership lookup used to generate a Python file in a private scratch folder, run it and clean
both up. Every remaining defect lived in that lifecycle, so the lookup is now one `python -c`
argument: it creates no file or folder, opens none for writing, and has nothing to clean up.

  6-A  Windows + stock Lua 5.4: the real quoteArg/buildCommand/execCommand path has to carry the
       program. Only reaper.ExecProcess is emulated here, by parsing the finished command line with
       the MSVCRT argument rules, so the layer that used to reject the program is never stubbed.
  6-B  Nothing at or near a temp path is removed, whatever is there.
  6-C  No helper file exists that could be truncated; truncated *output* is rejected, also on
       LuaJIT, whose io.popen close() does not report the exit status.
  6-D  A clean run reports no residual state, on both runtimes.
  6-E  No pre-existing FIFO, device or link can be opened, and the lookup itself is bounded on every
       platform, including macOS, where the exec route applies no timeout.

Windows and macOS behaviour is simulated on this host; the Linux cases execute for real.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SUPPORT_BUNDLE = ROOT / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
ENTRYPOINT = "runWithBusyWindow(...)\n"
INVENTORY = "model_dir_inventory.txt"
LEGACY_DIR = "_stemwerk_model_ownership"
LEGACY_HELPER = "model_ownership_probe.py"

LUAS = [pytest.param(path, id=name) for name in ("lua5.4", "luajit") if (path := shutil.which(name))]
if not LUAS:
    LUAS = [pytest.param(None, id="no-lua", marks=pytest.mark.skip(reason="Lua interpreter unavailable"))]
both_runtimes = pytest.mark.parametrize("lua", LUAS)

# Legal in POSIX names, and each one is special to a shell, to cmd.exe or to a quoting layer.
HOSTILE = "sp ace é ' & %TEMP% ^ $(touch PWNED) `touch PWNED`; ünï"


def _lua(value) -> str:
    return json.dumps(str(value), ensure_ascii=False)


# Parses a command line the way a Windows C runtime does, records the argv, and runs it.
EXEC_PROCESS_EMULATOR = r'''
import json, os, subprocess, sys

line = open(sys.argv[1], encoding="utf-8", newline="").read()
argv, i = [], 0
while i < len(line):
    while i < len(line) and line[i] in " \t":
        i += 1
    if i >= len(line):
        break
    cur, quoted = "", False
    while i < len(line) and (quoted or line[i] not in " \t"):
        slashes = 0
        while i < len(line) and line[i] == "\\":
            slashes += 1
            i += 1
        if i < len(line) and line[i] == '"':
            cur += "\\" * (slashes // 2)
            if slashes % 2:
                cur += '"'
            else:
                quoted = not quoted
            i += 1
        else:
            cur += "\\" * slashes
            if slashes == 0:
                cur += line[i]
                i += 1
    argv.append(cur)
with open(sys.argv[2], "a", encoding="utf-8") as log:
    log.write(json.dumps({"line": line, "argv": argv}) + "\n")
if argv[0] == "powershell.exe":
    # The entry-metadata probe only; any other PowerShell program is reported as a failure.
    if "Get-Item" not in argv[-1]:
        sys.stdout.write("1\n")
        sys.exit()
    path = argv[-1].split("-LiteralPath '", 1)[1].split("' -Force", 1)[0].replace("''", "'")
    if not os.path.lexists(path):
        sys.stdout.write("1\n")
        sys.exit()
    st = os.lstat(path)
    kind = "link" if os.path.islink(path) else "dir" if os.path.isdir(path) else "file"
    sys.stdout.write("0\n%s\n%d\n%d\n" % (kind, st.st_mtime, st.st_size))
elif argv[0] == "cmd":
    verb = {"mkdir": "mkdir", "rd": "rmdir"}[argv[2]]
    sys.stdout.write("%d\n" % subprocess.run([verb, argv[3]], stderr=subprocess.DEVNULL).returncode)
else:
    done = subprocess.run(argv, capture_output=True)
    sys.stdout.write("%d\n%s" % (done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")))
'''

# Records every filesystem-changing primitive the product code uses, then lets it run.
# Scoped, because the bundle's own top-level locals already sit close to Lua's limit of 200.
PROLOGUE = r'''
do
local rawOpen, rawPopen, rawRemove, rawTmpname = io.open, io.popen, os.remove, os.tmpname
MUTATIONS, COMMANDS = {}, {}
io.open = function(path, mode)
    if tostring(mode or "r"):find("[wa+x]") then MUTATIONS[#MUTATIONS + 1] = "open:" .. tostring(path) end
    return rawOpen(path, mode)
end
io.popen = function(cmd, mode)
    COMMANDS[#COMMANDS + 1] = cmd
    if mode == "w" then MUTATIONS[#MUTATIONS + 1] = "popen-write" end
    return rawPopen(cmd, mode)
end
os.remove = function(path) MUTATIONS[#MUTATIONS + 1] = "remove:" .. tostring(path); return rawRemove(path) end
local function names(path, want)
    local out, pipe = {}, rawPopen("find '" .. path:gsub("'", "'\\''") .. "' -mindepth 1 -maxdepth 1 "
        .. (want == "d" and "-type d" or "! -type d") .. " -printf '%f\\n' 2>/dev/null | LC_ALL=C sort", "r")
    for line in pipe:lines() do out[#out + 1] = line end
    pipe:close()
    return out
end
reaper = {
    GetOS = function() return REAPER_OS end,
    GetResourcePath = function() return RESOURCE end,
    GetExtState = function() return "" end,
    HasExtState = function() return false end,
    EnumerateFiles = function(path, idx) return names(path, "f")[idx + 1] end,
    EnumerateSubdirectories = function(path, idx) return names(path, "d")[idx + 1] end,
    RecursiveCreateDirectory = function(path)
        MUTATIONS[#MUTATIONS + 1] = "mkdir:" .. tostring(path)
        rawPopen("mkdir -p '" .. path:gsub("'", "'\\''") .. "'", "r"):close()
        return 1
    end,
}
if EMULATOR then
    reaper.ExecProcess = function(cmd)
        local tmp = rawTmpname()
        local f = rawOpen(tmp, "wb"); f:write(cmd); f:close()
        local pipe = rawPopen(EMULATOR .. " " .. tmp .. " '" .. EXEC_LOG .. "'", "r")
        local out = pipe:read("*a"); pipe:close(); rawRemove(tmp)
        return out
    end
end
end
'''


class Result:
    def __init__(self, proc, bundle: Path, log: Path, elapsed: float):
        self.stdout, self.elapsed = proc.stdout, elapsed
        path = bundle / INVENTORY
        self.inventory = path.read_text(encoding="utf-8") if path.exists() else ""
        self.diagnostics = proc.stdout.split("DIAG=", 1)[1]
        self.mutations = [l[4:] for l in proc.stdout.splitlines() if l.startswith("MUT=")]
        self.commands = [l[4:] for l in proc.stdout.splitlines() if l.startswith("CMD=")]
        self.process_calls = [json.loads(l) for l in log.read_text("utf-8").splitlines()] if log.exists() else []
        self.source = next((l for l in self.inventory.splitlines() if l.startswith("ownership source:")), "")

    def assert_nothing_mutated_outside_the_report(self):
        assert [m for m in self.mutations if not m.endswith("/" + INVENTORY)] == [], self.mutations
        assert all(m.startswith("open:") for m in self.mutations), self.mutations

    def assert_classified(self, unowned: str):
        assert f"model_registry ({len(_registry_names())} declared asset names)" in self.source, self.inventory
        assert f"[MODEL_DIR]/{unowned} | unowned" in self.inventory, self.inventory
        for text in (self.inventory, self.diagnostics):
            assert "helper cleanup" not in text.lower() and "scratch dir" not in text.lower(), text

    def assert_unavailable(self):
        assert self.source.startswith("ownership source: unavailable ("), self.inventory
        assert "unowned entries: not classified without the ownership source" in self.inventory
        assert " | report | " not in self.inventory, self.inventory


def _registry_names() -> list[str]:
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from stemwerk_model_catalog import model_registry\n"
            "for e in model_registry().values():\n"
            "    for a in e.get('assets', []): print(a['file'])")
    out = subprocess.run([sys.executable, "-B", "-c", code, str(INTERNAL)], capture_output=True, text=True, check=True)
    return out.stdout.split("\n")[:-1]


def _collect(lua, base: Path, *, os_name="Linux", python=None, internal=None, temp=None, tail="",
             env=None, cwd=None, models=None, emulate=False) -> Result:
    bundle, log = base / "bundle", base / "exec.log"
    bundle.mkdir(exist_ok=True)
    models = models or base / "models"
    src = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    assert src.endswith(ENTRYPOINT)
    header = f"REAPER_OS, RESOURCE = {_lua({'Windows': 'Win64', 'macOS': 'macOS-arm64'}.get(os_name, 'Other'))}, {_lua(base)}\n"
    if emulate:
        emulator = base / "exec_process.py"
        emulator.write_text(EXEC_PROCESS_EMULATOR, encoding="utf-8")
        header += f"EXEC_LOG = {_lua(log)}\nEMULATOR = {_lua(sys.executable + ' ' + str(emulator))}\n"
    script = base / "probe.lua"
    script.write_text(
        header + PROLOGUE + src.removesuffix(ENTRYPOINT) + "\ndo\n"
        # Files live on this host, so only the separator differs from a real Windows run.
        + ('PATH_SEP = "/"\n' if os_name == "Windows" else "") + tail
        # Only what the section itself does counts, not what loading the bundle did.
        + f"\nMUTATIONS, COMMANDS = {{}}, {{}}\nlocal diagnostics = {{}}\nappendModelDirInventorySection(diagnostics, {_lua(bundle)}, "
        f"{{ CORE_MODEL_CACHE_DIR = {_lua(models)} }}, {_lua(python or sys.executable)}, {_lua(internal or INTERNAL)})\n"
        'for _, m in ipairs(MUTATIONS) do print("MUT=" .. m) end\n'
        'for _, c in ipairs(COMMANDS) do print("CMD=" .. c) end\n'
        'print("DIAG=" .. table.concat(diagnostics, "\\n"))\nend\n', encoding="utf-8")
    run_env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "", **(env or {})}
    if temp is not None:
        run_env.update(TMPDIR=str(temp), TEMP=str(temp), TMP=str(temp))
    started = time.monotonic()
    proc = subprocess.run([lua, str(script)], capture_output=True, text=True, env=run_env, cwd=cwd or base, timeout=60)
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stderr + proc.stdout
    return Result(proc, bundle, log, elapsed)


def _models(base: Path) -> Path:
    models = base / "models"
    models.mkdir()
    (models / "stray.bin").write_bytes(b"UNOWNED CONTENT")
    (models / _registry_names()[0]).write_bytes(b"OWNED CONTENT")
    return models


def _empty_temp(base: Path) -> Path:
    temp = base / "temp"
    temp.mkdir(exist_ok=True)
    return temp


def _hostile_install(base: Path) -> tuple[Path, Path]:
    """An install folder and an interpreter whose paths need correct quoting at every layer."""
    home = base / HOSTILE
    internal = home / "_internal"
    internal.mkdir(parents=True)
    for name in ("stemwerk_model_catalog.py", "stemwerk_core_models.json"):
        shutil.copy(INTERNAL / name, internal / name)
    python = home / "py thon"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    return internal, python


def _snapshot(root: Path) -> dict[str, tuple]:
    """Type, mode, target and bytes of everything below root, without opening special files."""
    seen = {}
    for path in [root, *sorted(root.rglob("*"))]:
        st = os.lstat(path)
        data = os.readlink(path) if path.is_symlink() else path.read_bytes() if stat.S_ISREG(st.st_mode) else None
        seen[str(path)] = (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), st.st_ino, st.st_mtime_ns, data)
    return seen


# --- 6-A: the real Windows command route -----------------------------------------------------------


@both_runtimes
def test_r5_6a_windows_route_resolves_ownership_through_the_real_quoting_layer(tmp_path, lua):
    _models(tmp_path)
    internal, python = _hostile_install(tmp_path)
    before = _snapshot(internal)
    temp = tmp_path / "temp"
    temp.mkdir()
    result = _collect(lua, tmp_path, os_name="Windows", python=python, internal=internal, temp=temp, emulate=True)

    result.assert_classified("stray.bin")
    result.assert_nothing_mutated_outside_the_report()
    launches = [c for c in result.process_calls if c["argv"][0] == str(python)]
    assert len(launches) == 1, result.process_calls
    argv = launches[0]["argv"]
    assert argv[1] == "-c" and argv[3:] == [str(internal)], argv
    assert not any(ch in argv[2] for ch in '\r\n"\\%'), f"not safe on a Windows command line: {argv[2]}"
    assert len(launches[0]["line"]) < 8191, "must stay below the shortest Windows command-line limit"
    # Everything else on this route is the read-only entry probe: nothing is created or removed.
    others = [c["argv"] for c in result.process_calls if c not in launches]
    assert others and all(a[0] == "powershell.exe" and "Get-Item" in a[-1] for a in others), others
    assert _snapshot(internal) == before and list(temp.iterdir()) == []
    assert list(tmp_path.rglob("PWNED")) == []


@both_runtimes
def test_r5_6a_windows_command_line_round_trips_real_windows_paths(tmp_path, lua):
    """Windows-style paths, including a trailing backslash, must reach the interpreter unchanged."""
    _models(tmp_path)
    python = "C:\\Program Files\\Pythön 3\\python.exe"
    internal = "C:\\Users\\Jos é & Co\\App%Data%\\REAPER\\Scripts\\_internal\\"
    tail = (
        "local emulated = reaper.ExecProcess\n"
        f"reaper.ExecProcess = function(cmd, ms) if cmd:find('python.exe', 1, true) then\n"
        "    print('TIMEOUT_MS=' .. tostring(ms)); emulated(cmd, ms); return nil end\n"
        "    return emulated(cmd, ms) end\n"
    )
    # The interpreter does not exist here, so this also covers a launch that returns nothing.
    result = _collect(lua, tmp_path, os_name="Windows", python=python, internal=internal, tail=tail, emulate=True)
    launches = [c["argv"] for c in result.process_calls if c["argv"][0] == python]
    assert len(launches) == 1, result.process_calls
    assert launches[0][1] == "-c" and launches[0][3:] == [internal], launches
    assert "TIMEOUT_MS=15000" in result.stdout, "the launch must stay bounded"
    result.assert_unavailable()
    result.assert_nothing_mutated_outside_the_report()


# --- 6-B, 6-D, 6-E: no temp object is created, opened, replaced or removed -------------------------


def _hostile_temp(kind: str, base: Path) -> Path:
    temp, foreign = base / "temp", base / "foreign"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("FOREIGN", encoding="utf-8")
    if kind == "missing":
        return temp
    if kind == "temp_is_file":
        temp.write_text("UNRELATED", encoding="utf-8")
    elif kind == "temp_is_fifo":
        os.mkfifo(temp)
    elif kind == "temp_is_dangling_symlink":
        temp.symlink_to(base / "must-not-be-created")
    elif kind == "temp_is_symlink_to_foreign_dir":
        temp.symlink_to(foreign)
    else:
        temp.mkdir()
        legacy = temp / LEGACY_DIR
        if kind == "unwritable":
            temp.chmod(0o500)
        elif kind == "legacy_path_is_file":
            legacy.write_text("UNRELATED", encoding="utf-8")
        elif kind == "legacy_path_is_symlink":
            legacy.symlink_to(foreign)
        elif kind == "legacy_path_is_fifo":
            os.mkfifo(legacy)
        else:
            legacy.mkdir()
            (legacy / "unexpected.txt").write_text("UNRELATED", encoding="utf-8")
            helper = legacy / LEGACY_HELPER
            {"helper_is_file": lambda: helper.write_text("raise SystemExit('EXECUTED')", encoding="utf-8"),
             "helper_is_dir": helper.mkdir,
             "helper_is_symlink": lambda: helper.symlink_to(foreign / "keep.txt"),
             "helper_is_dangling_symlink": lambda: helper.symlink_to(base / "must-not-be-created"),
             "helper_is_device_symlink": lambda: helper.symlink_to("/dev/full"),
             "helper_is_fifo": lambda: os.mkfifo(helper)}[kind]()
    return temp


TEMP_KINDS = (
    "missing", "unwritable", "temp_is_file", "temp_is_fifo", "temp_is_dangling_symlink",
    "temp_is_symlink_to_foreign_dir", "legacy_path_is_file", "legacy_path_is_symlink", "legacy_path_is_fifo",
    "helper_is_file", "helper_is_dir", "helper_is_symlink", "helper_is_dangling_symlink",
    "helper_is_device_symlink", "helper_is_fifo",
)


@both_runtimes
@pytest.mark.parametrize("kind", TEMP_KINDS)
def test_r5_6bde_temp_state_neither_affects_nor_is_affected_by_the_lookup(tmp_path, lua, kind):
    models = _models(tmp_path)
    temp = _hostile_temp(kind, tmp_path)
    roots = [p for p in (temp, tmp_path / "foreign", models) if os.path.lexists(p)]
    before = [_snapshot(p) for p in roots]
    try:
        result = _collect(lua, tmp_path, temp=temp)
        assert [_snapshot(p) for p in roots] == before, "unrelated state changed"
    finally:
        if kind == "unwritable":
            temp.chmod(0o700)
    result.assert_classified("stray.bin")
    result.assert_nothing_mutated_outside_the_report()
    assert result.elapsed < 10, f"lookup was held up for {result.elapsed:.1f}s"
    assert os.path.lexists(temp) == (kind != "missing")
    assert not (tmp_path / "must-not-be-created").exists()


# The live replacement races of the earlier reviews, on the product's own exec route: as soon as a
# temp folder is created (mkdir), or as soon as a program file in it has run (python), an unrelated
# object takes the place of the folder or of the program file. PLANT sees them as $1 and $2.
RACE_HOOK = r'''
local realExec, planted = execCommand, false
execCommand = function(exe, args, ms)
    local rc, out = realExec(exe, args, ms)
    for _, value in ipairs(args or {}) do
        local path = tostring(value)
        local isFile = path:match("%.py$") ~= nil
        if not planted and path:sub(1, #TEMP + 1) == TEMP .. "/" and isFile == (WHEN == "python") then
            planted = true
            local folder = isFile and path:match("^(.*)/[^/]+$") or path
            os.execute("set -- " .. quoteArg(folder) .. " " .. quoteArg(folder .. "/" .. HELPER) .. "; " .. PLANT)
        end
    end
    return rc, out
end
'''

PLANTS = {
    "folder_to_file": 'mv "$1" "$1.moved"; echo UNRELATED > "$1"',
    "folder_to_symlink": 'mv "$1" "$1.moved"; ln -s "$FOREIGN" "$1"',
    "folder_to_fifo": 'mv "$1" "$1.moved"; mkfifo "$1"',
    "helper_to_file": 'rm -f "$2"; echo UNRELATED > "$2"',
    "helper_to_symlink": 'rm -f "$2"; ln -s "$FOREIGN/keep.txt" "$2"',
    "helper_to_device": 'rm -f "$2"; ln -s /dev/full "$2"',
    "helper_to_fifo": 'rm -f "$2"; mkfifo "$2"',
}


@both_runtimes
@pytest.mark.parametrize("when", ["mkdir", "python"])
@pytest.mark.parametrize("plant", PLANTS)
def test_r5_6be_there_is_no_temp_path_left_to_race(tmp_path, lua, when, plant):
    _models(tmp_path)
    temp, foreign = tmp_path / "temp", tmp_path / "foreign"
    temp.mkdir()
    foreign.mkdir()
    (foreign / "keep.txt").write_text("FOREIGN", encoding="utf-8")
    result = _collect(lua, tmp_path, temp=temp, env={"FOREIGN": str(foreign)}, tail=(
        f"TEMP, WHEN, HELPER, PLANT = {_lua(temp)}, {_lua(when)}, {_lua(LEGACY_HELPER)}, {_lua(PLANTS[plant])}\n" + RACE_HOOK))
    assert list(temp.iterdir()) == [], "a temp path was used, so it can be raced"
    assert (foreign / "keep.txt").read_text(encoding="utf-8") == "FOREIGN"
    assert result.elapsed < 10
    result.assert_classified("stray.bin")
    result.assert_nothing_mutated_outside_the_report()


@both_runtimes
def test_r5_posix_route_runs_one_read_only_program_with_hostile_paths(tmp_path, lua):
    _models(tmp_path)
    internal, python = _hostile_install(tmp_path)
    before = _snapshot(internal)
    result = _collect(lua, tmp_path, python=python, internal=internal, temp=_empty_temp(tmp_path))
    result.assert_classified("stray.bin")
    result.assert_nothing_mutated_outside_the_report()
    assert _snapshot(internal) == before, "the install folder changed, e.g. by bytecode"
    assert list(tmp_path.rglob("PWNED")) == []
    lookups = [c for c in result.commands if " '-c' 'import sys" in c]
    assert len(lookups) == 1 and lookups[0].startswith("timeout 15s "), result.commands
    assert all(c in lookups or c.startswith("timeout 5s 'stat' ") for c in result.commands), result.commands


@both_runtimes
def test_r5_working_directory_cannot_supply_the_imported_modules(tmp_path, lua):
    """`python -c` puts the working directory on sys.path; the program has to take it off again."""
    _models(tmp_path)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    for name in ("json", "hashlib", "faulthandler", "stemwerk_model_catalog"):
        (cwd / f"{name}.py").write_text("raise SystemExit('HIJACKED')\n", encoding="utf-8")
    result = _collect(lua, tmp_path, cwd=cwd, temp=_empty_temp(tmp_path))
    result.assert_classified("stray.bin")
    assert sorted(p.name for p in cwd.iterdir()) == [
        "faulthandler.py", "hashlib.py", "json.py", "stemwerk_model_catalog.py"]


# --- 6-C and subprocess failure: incomplete results are never used ---------------------------------


FAILURES = {
    "missing_interpreter": None,
    "not_executable": "",
    "exits_without_output": "exit 3",
    "stderr_only": "echo boom >&2; exit 3",
    "no_source_header": "printf 'stray.bin\\nend=model_registry\\n'",
    "header_only": "echo source=model_registry",
    "no_names": "printf 'source=model_registry\\nend=model_registry\\n'",
    "truncated_output": "printf 'source=model_registry\\nhtdemucs.yaml\\nhtde'",
    "truncated_then_failed": "printf 'source=model_registry\\nhtdemucs.yaml\\n'; exit 3",
    "truncated_then_killed": "printf 'source=model_registry\\nhtdemucs.yaml\\n'; kill -9 $$",
}


@both_runtimes
@pytest.mark.parametrize("failure", FAILURES)
def test_r5_6c_failed_or_incomplete_lookup_is_unavailable_never_partial(tmp_path, lua, failure):
    models = _models(tmp_path)
    before = _snapshot(models)
    python = tmp_path / "fake python"
    if FAILURES[failure] is not None:
        python.write_text("#!/bin/sh\n" + FAILURES[failure] + "\n", encoding="utf-8")
        python.chmod(0o600 if failure == "not_executable" else 0o700)
    result = _collect(lua, tmp_path, python=python, temp=_empty_temp(tmp_path))
    result.assert_unavailable()
    result.assert_nothing_mutated_outside_the_report()
    assert _snapshot(models) == before


def test_r5_6c_failing_exit_status_is_reported_even_after_complete_output(tmp_path):
    """Lua 5.4 and REAPER expose the exit status, so a failed run is named as such there."""
    lua = shutil.which("lua5.4")
    if not lua:
        pytest.skip("Lua 5.4 unavailable")
    _models(tmp_path)
    python = tmp_path / "python"
    python.write_text("#!/bin/sh\nprintf 'source=model_registry\\nhtdemucs.yaml\\nend=model_registry\\n'\nexit 3\n")
    python.chmod(0o700)
    result = _collect(lua, tmp_path, python=python, temp=_empty_temp(tmp_path))
    result.assert_unavailable()
    assert "helper exited with code 3" in result.source, result.source


@both_runtimes
def test_r5_registry_failure_is_unavailable_and_exports_no_local_detail(tmp_path, lua):
    _models(tmp_path)
    internal = tmp_path / "private_install" / "_internal"
    internal.mkdir(parents=True)
    shutil.copy(INTERNAL / "stemwerk_model_catalog.py", internal)
    (internal / "stemwerk_core_models.json").write_text("{}", encoding="utf-8")
    result = _collect(lua, tmp_path, internal=internal, temp=_empty_temp(tmp_path))
    result.assert_unavailable()
    for text in (result.inventory, result.diagnostics):
        assert "Traceback" not in text and "private_install" not in text, text


# --- 6-E: the lookup is bounded on every route -----------------------------------------------------


@pytest.mark.parametrize("os_name", ["macOS", "Linux"])
def test_r5_6e_blocked_lookup_ends_by_itself_and_is_reported(tmp_path, os_name):
    """A registry read that blocks forever. Linux ends it through `timeout`; the macOS route has no
    timeout, so the program's own deadline has to end it."""
    lua = shutil.which("lua5.4") or shutil.which("luajit")
    if not lua:
        pytest.skip("Lua interpreter unavailable")
    _models(tmp_path)
    internal = tmp_path / "_internal"
    internal.mkdir()
    shutil.copy(INTERNAL / "stemwerk_model_catalog.py", internal)
    os.mkfifo(internal / "stemwerk_core_models.json")
    # BSD stat cannot run here; the model folder only has to read as a folder.
    tail = 'getModelDirEntryStat = function() return { ok = true, kind = "dir", epoch = 1 } end\n' if os_name == "macOS" else ""
    result = _collect(lua, tmp_path, os_name=os_name, internal=internal, tail=tail, temp=_empty_temp(tmp_path))
    assert 10 < result.elapsed < 45, result.elapsed
    result.assert_unavailable()
    result.assert_nothing_mutated_outside_the_report()
