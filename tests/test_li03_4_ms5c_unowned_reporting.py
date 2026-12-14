"""LI-03.4 MS5C -- unowned model-directory files reported as their own category.

Approved plan LI-03.4 scope row: "Model inventory, catalog completeness, unowned files as a
separate category". Decision register OD-7 (P2) states the unowned half of that row: a model
directory file that no registry identity owns must be reported as a separate category and must
stay outside readiness and removal decisions. MS5A and MS5B landed the inventory and the
catalog-completeness halves (ms5a-readset-inventory.md, ms5b-review-gate.md); the unowned half is
the remaining OD-7 clause.

Red state on the untouched tip (6f46aa03cbaa09a79fdc2c89c9824bfda31cdb0d):

  - The support bundle never looks at the model directory. SUPPORT_SKIP_DIR_NAMES["models"] skips
    it in the temp inventory, and the only model-dir statements are the two literal DrumSep
    filenames in buildDrumsepRuntimeDiagnostics, so a file no identity owns is reported nowhere.
  - There is no ownership decision to report, so an unowned TXT, JSON, ONNX or BIN file is
    indistinguishable from a declared asset in the bundle output: the declared-asset outcomes
    (missing, invalid, unpinned) that L3 verify_model_asset checks are the only model-file
    language the bundle has.

Contract the tests pin. Assertions read the content the real product functions generate, not
source text alone:

  - Ownership comes from the unified registry as the tooling assembles it --
    stemwerk_model_catalog.model_registry() = stemwerk_core_models.json plus MODEL_CATALOG -- so
    no model filename is duplicated in the Lua and no second independent registry exists. The
    registry cannot be resolved in Lua (MODEL_CATALOG declares .ckpt/.yaml/.onnx names the Lua
    extension rules would misclassify), so ownership is resolved by a generated read-only Python
    helper through the canonical import. A static _internal/*.py helper was rejected: every such
    file is allowlisted one by one in the macOS payload manifest, the Windows payload installer
    and the package index, so a new one would be absent in a real install. The helper is
    therefore generated into a private scratch folder outside the exported bundle, bytecode
    writing is disabled, and it is removed on success, failure and timeout.
  - The category reports sanitized relative paths plus entry metadata only, keeps the MS1 export
    caps with truncation disclosure, keeps OD-13 home-path redaction, supports the Linux, Windows
    and macOS path conventions, describes links and Windows reparse points without following them,
    records top-level subdirectories without traversing them, exports no file contents, and never
    changes a readiness or removal decision.
  - When the helper or the registry is unavailable the category reports the inventory unavailable
    instead of misclassifying every file as unowned.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SUPPORT_BUNDLE = ROOT / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"

sys.path.insert(0, str(INTERNAL))
import stemwerk_model_catalog as cat  # noqa: E402  canonical ownership source

LUA = (shutil.which("lua5.4") or shutil.which("lua5.3") or shutil.which("lua")
       or shutil.which("luajit"))
requires_lua = pytest.mark.skipif(LUA is None, reason="no Lua interpreter available on this host")

INVENTORY_FILE = "model_dir_inventory.txt"
SCRATCH_NAME = "_stemwerk_model_ownership"
HELPER_NAME = "model_ownership_probe.py"
SECTION_HEADER = "Model Dir Inventory (Unowned Files)"
MARKER = "MS5C-CONTENT-MARKER"

# The category cap MS1 applies to an inventory section; pinned through behaviour, not a literal.
ENTRY_CAP = 64

KEYWORD = re.compile(r"\b(function|if|for|while|end)\b")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
COMMENT = re.compile(r"--.*")

# Definition order matters: every helper must be declared before a later block references it.
DEPS = (
    "trim",
    "joinPath",
    "basename",
    "ensureDir",
    "readFile",
    "writeFile",
    "quoteArg",
    "buildCommand",
    "execCapturePipe",
    "parseExecProcessResult",
    "execCapture",
    "buildShellCommand",
    "execCommand",
    "execPowerShell",
    "classifyMediaArtifact",
    "classifyHomeRoot",
    "startsWith",
    "sanitizeAbsolutePathToken",
    "sanitizePathValue",
    "humanBytes",
    "getHome",
    "getModelCacheDir",
    "resolveModelDir",
    "getTempBase",
    "enumerateFiles",
    "enumerateSubdirs",
    "appendLine",
    "appendKey",
    "getModelDirEntryStat",
    "appendModelDirInventorySection",
)

MS5C_FUNCS = ("resolveModelDir", "getModelDirEntryStat", "appendModelDirInventorySection")


def _lua_block(source: str, header: str) -> str:
    start = source.index(header)
    depth = 0
    opened = False
    pos = start
    while pos < len(source):
        newline = source.find("\n", pos)
        end_of_line = len(source) if newline == -1 else newline
        line = source[pos:end_of_line]
        code = COMMENT.sub("", STRING.sub("", line))
        for match in KEYWORD.finditer(code):
            word = match.group(1)
            if word in ("function", "if", "for", "while"):
                depth += 1
                opened = True
            elif word == "end":
                depth -= 1
                if opened and depth == 0:
                    return source[start:end_of_line]
        pos = end_of_line + 1
    raise AssertionError(f"unbalanced block: {header}")


def _require(source: str, name: str) -> str:
    """Red-state guard: the MS5C contract is not implemented on the untouched tip."""
    header = f"local function {name}("
    if header not in source:
        pytest.fail(f"MS5C contract unimplemented: {name} is not in the support-bundle script")
    return _lua_block(source, header)


def _source_slice(source: str, start: str, end: str) -> str:
    begin = source.index(start)
    return source[begin : source.index(end, begin) + len(end)]


def _literal(value: str) -> str:
    """Lua string literal, escaped so separators, quotes and newlines survive on one line."""
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    text = text.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    return '"' + text + '"'


def _preamble(source: str, os_name: str) -> str:
    path_sep = "\\" if os_name == "Windows" else "/"
    extensions = _source_slice(source, "local MEDIA_PATH_EXTENSIONS = {", "\n}")
    deps = "\n".join(_require(source, name) for name in DEPS)
    return f'OS = {_literal(os_name)}\nPATH_SEP = {_literal(path_sep)}\nreaper = {{}}\n{extensions}\n{deps}\n'


def _code(block: str) -> str:
    """Block text with string literals removed, so data text cannot be mistaken for code."""
    return STRING.sub("", COMMENT.sub("", block))


# --- harness ---------------------------------------------------------------------
# The mock records what the real functions do. Commands that are not canned run for real, so the
# generated helper and the Linux entry probe execute on the established exec route; only the
# platform probes that cannot run on this host are canned. Enumeration is served from the real
# filesystem through Reaper's own index-argument contract, so what the product sees is what is
# actually on disk.

def _mock(canned: list[tuple[str, str]], exec_canned: str | None) -> str:
    canned_items = ", ".join(f"{{ {_literal(needle)}, {_literal(value)} }}" for needle, value in canned)
    return f"""
local realPopen = io.popen
local canned = {{{canned_items}}}
local execCanned = {_literal(exec_canned) if exec_canned is not None else "nil"}
local recorded = {{}}
local helperPaths = {{}}
local helperContents = {{}}

local function fakeHandle(output)
    return setmetatable({{}}, {{__index = function(_, key)
        if key == "read" then return function() return output end end
        if key == "close" then return function() return true, nil, 0 end end
        return nil
    end}})
end

local function nthQuoted(cmd, idx)
    local seen = 0
    for token in cmd:gmatch("'([^']+)'") do
        seen = seen + 1
        if seen == idx then return token end
    end
    return nil
end

local function noteHelper(cmd)
    if not cmd:find({_literal(HELPER_NAME)}, 1, true) then return end
    local helperPath = nthQuoted(cmd, 2)
    helperPaths[#helperPaths + 1] = helperPath
    helperContents[#helperContents + 1] = readFile(helperPath, "rb") or "(unreadable during the run)"
end

io.popen = function(cmd, mode)
    recorded[#recorded + 1] = cmd
    noteHelper(cmd)
    for _, entry in ipairs(canned) do
        if cmd:find(entry[1], 1, true) then return fakeHandle(entry[2]) end
    end
    return realPopen(cmd, mode)
end

local enumerateCache = {{}}
local function entryNames(path, idx, wantDirs)
    if idx == 0 then
        local handle = realPopen("find " .. quoteArg(path) .. " -mindepth 1 -maxdepth 1 "
            .. (wantDirs and "-type d" or "! -type d"), "r")
        if not handle then return nil end
        local names = {{}}
        for line in (handle:read("*a") or ""):gmatch("[^\\r\\n]+") do
            names[#names + 1] = basename(line)
        end
        handle:close()
        table.sort(names)
        enumerateCache[path] = names
    end
    return (enumerateCache[path] or {{}})[idx + 1]
end

reaper = {{
    ExecProcess = function(cmd, ms)
        recorded[#recorded + 1] = cmd
        noteHelper(cmd)
        if execCanned then return execCanned end
        return "0\\n"
    end,
    EnumerateFiles = function(path, idx) return entryNames(path, idx, false) end,
    EnumerateSubdirectories = function(path, idx) return entryNames(path, idx, true) end,
    RecursiveCreateDirectory = function(path)
        os.execute("mkdir -p " .. quoteArg(path) .. " >/dev/null 2>&1")
        return 1
    end,
}}

local function recordExec()
    local commands = {{}}
    for _, cmd in ipairs(recorded) do
        if not cmd:match("^find ") then commands[#commands + 1] = cmd end
    end
    return commands
end
"""


def _report() -> str:
    return f"""
print("<<<FILE>>>")
print(readFile(joinPath(bundleDir, {_literal(INVENTORY_FILE)}), "rb") or "(missing)")
print("<<<DIAG>>>")
print(table.concat(diagnostics, "\\n"))
print("<<<EXEC>>>")
for _, cmd in ipairs(recordExec()) do print(cmd) end
print("<<<HELPER>>>")
for i = 1, #helperPaths do
    print(helperPaths[i] .. "\\t" .. (helperContents[i] or ""))
end
"""


def _parse(out: str) -> dict[str, str]:
    markers = ("<<<FILE>>>", "<<<DIAG>>>", "<<<EXEC>>>", "<<<HELPER>>>")
    for marker in markers:
        assert marker in out, f"harness did not report {marker}:\n{out}"
    rest = out.split("<<<FILE>>>", 1)[1]
    return {
        "out": out,
        "file": rest.split("<<<DIAG>>>", 1)[0].strip(),
        "diag": rest.split("<<<DIAG>>>", 1)[1].split("<<<EXEC>>>", 1)[0].strip(),
        "exec": rest.split("<<<EXEC>>>", 1)[1].split("<<<HELPER>>>", 1)[0].strip(),
        "helper": rest.split("<<<HELPER>>>", 1)[1].strip(),
    }


def _run(source: str, tmp_path: Path, body: str, *, os_name: str = "Linux",
        canned: list[tuple[str, str]] | None = None, exec_canned: str | None = None,
        env: dict | None = None) -> dict[str, str]:
    program = _preamble(source, os_name) + _mock(canned or [], exec_canned) + body + _report()
    script = tmp_path / "harness.lua"
    script.write_text(program, encoding="utf-8")
    run_env = dict(os.environ)
    run_env.update(env or {})
    result = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=120, env=run_env)
    assert result.returncode == 0, result.stdout + result.stderr
    return _parse(result.stdout)


def _call(source: str, tmp_path: Path, ready_state: str, *, os_name: str = "Linux",
         python_path: str | None = None, internal_dir: str | None = None,
         canned: list[tuple[str, str]] | None = None, exec_canned: str | None = None,
         env: dict | None = None) -> dict[str, str]:
    """Run the real section function against fixtures on the real exec route."""
    bundle = tmp_path / "bundle"
    bundle.mkdir(parents=True, exist_ok=True)
    body = (
        f"local bundleDir = {_literal(str(bundle))}\n"
        "local diagnostics = {}\n"
        f"local readyState = {{{ready_state}}}\n"
        "appendModelDirInventorySection(diagnostics, bundleDir, readyState, "
        f"{_literal(python_path if python_path is not None else sys.executable)}, "
        f"{_literal(internal_dir if internal_dir is not None else str(INTERNAL))})\n"
    )
    return _run(source, tmp_path, body, os_name=os_name, canned=canned,
                exec_canned=exec_canned, env=env)


def _run_plain(source: str, tmp_path: Path, program: str, env: dict | None = None) -> str:
    script = tmp_path / "probe.lua"
    script.write_text(program, encoding="utf-8")
    run_env = dict(os.environ)
    run_env.update(env or {})
    result = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=60, env=run_env)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


# --- the generated report as the tests read it -----------------------------------

def _entry_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if " | report | " in line]


def _fields(line: str) -> list[str]:
    return line.split(" | ")


def _entry_for(text: str, display_path: str) -> list[str] | None:
    for line in _entry_lines(text):
        fields = _fields(line)
        if len(fields) >= 5 and fields[4] == display_path:
            return fields
    return None


def _value_at(text: str, prefix: str) -> str | None:
    for line in text.splitlines():
        if line.startswith(prefix):
            return line[len(prefix):].strip()
    return None


def _diag_value(report: dict[str, str], key: str) -> str | None:
    """Diagnostics keys are column padded by appendKey, so the value is read from the line."""
    for line in report["diag"].splitlines():
        if line.startswith(f"{key}:"):
            return line[len(key) + 1:].strip()
    return None


def _exec_commands(report: dict[str, str], needle: str | None = None) -> list[str]:
    commands = [line for line in report["exec"].splitlines() if line]
    return commands if needle is None else [cmd for cmd in commands if needle in cmd]


def _human_bytes(value: int) -> str:
    """Mirrors humanBytes: whole bytes, one decimal for the larger units."""
    units = ["B", "KB", "MB", "GB"]
    idx = 0
    size = float(value)
    while size >= 1024 and idx < len(units) - 1:
        size /= 1024
        idx += 1
    return f"{int(size)} {units[idx]}" if idx == 0 else f"{size:.1f} {units[idx]}"


def _mtime(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")


def _registry_names() -> list[str]:
    names = set()
    for model in cat.model_registry().values():
        for asset in model.get("assets", []):
            name = str(asset.get("file") or "").strip()
            if name:
                names.add(name)
    return sorted(names)


def _model_dir(tmp_path: Path) -> Path:
    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    return model_dir


def _fixture(model_dir: Path, name: str, text: str) -> Path:
    path = model_dir / name
    path.write_text(text, encoding="utf-8")
    return path


def _bundle_files(tmp_path: Path) -> list[str]:
    return sorted(p.name for p in (tmp_path / "bundle").rglob("*") if p.is_file())


def _helper_record(report: dict[str, str]) -> tuple[str, str]:
    """Each helper record is the path the product used, then the content the harness read during the run."""
    seen = report["helper"]
    assert seen, f"the generated helper did not run through the exec route: {report['exec']}"
    path, _, text = seen.partition("\t")
    return path, text


UNOWNED = ("note.txt", "checks.json", "stray_model.onnx", "random.bin")


# --- 1. the category exists and is separate from the declared-asset outcomes -----

@requires_lua
def test_unowned_model_files_are_reported_as_their_own_category(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    names = _registry_names()
    assert names, "the canonical registry must declare asset names for this contract"
    for name in names:
        _fixture(model_dir, name, "")
    for name in UNOWNED:
        _fixture(model_dir, name, f"{MARKER} {name}")

    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")
    text = report["file"]

    category = _value_at(text, "category:")
    assert category is not None, f"the category is not stated in the generated bundle: {text}"
    assert "unowned" in category
    for outcome in ("missing", "invalid", "unpinned"):
        assert outcome in category, f"declared-asset outcome {outcome} must be named as outside this category"
    assert "verify_model_asset" in category, "the category must name the L3 verification it does not replace"
    assert "readiness" in category and "removal" in category, (
        f"the category must state it stays outside readiness and removal decisions: {category}"
    )
    assert "contents" in category and "never copied" in category, (
        f"the category must state entry contents are not exported: {category}"
    )

    for name in UNOWNED:
        assert _entry_for(text, f"[MODEL_DIR]/{name}") is not None, (
            f"unowned {name} was not reported as its own entry: {text}"
        )
    for name in names:
        assert _entry_for(text, f"[MODEL_DIR]/{name}") is None, (
            f"{name} is owned by the canonical registry and must not appear in the unowned category"
        )
    for line in _entry_lines(text):
        assert _fields(line)[3] == "report", f"entry action must be report only, got: {line}"
    assert not re.search(r"model_asset_missing|catalog_incomplete", text), (
        "the unowned category must not emit readiness reason codes"
    )

    assert SECTION_HEADER in report["diag"], f"diagnostics section missing from the generated report: {report['diag']}"
    for key in ("Model dir inventory file", "Model dir", "Model dir state",
                "Ownership source", "Unowned entries reported"):
        assert _diag_value(report, key) is not None, f"diagnostics key {key} missing: {report['diag']}"
    assert INVENTORY_FILE in report["diag"], "the section must name the file it generates"
    assert MARKER not in text and MARKER not in report["diag"], (
        "the category reported file contents rather than paths and metadata"
    )
    assert _bundle_files(tmp_path) == [INVENTORY_FILE], (
        f"only the category file may be written into the bundle: {_bundle_files(tmp_path)}"
    )
    for name in UNOWNED:
        assert (model_dir / name).is_file(), f"unowned {name} was not preserved"


# --- 2. entry metadata is the entry's own and no content is exported -------------

@requires_lua
def test_entry_metadata_is_the_entries_own_and_no_content_is_exported(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    fixture = _fixture(model_dir, "note.txt", "x" * 33)
    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")

    fields = _entry_for(report["file"], "[MODEL_DIR]/note.txt")
    assert fields is not None, report["file"]
    assert len(fields) == 6, f"expected mtime | size | kind | action | path | reason, got: {fields}"
    mtime, size_label, kind, action, display_path, reason = fields
    stat = fixture.stat()
    assert display_path == "[MODEL_DIR]/note.txt", (
        f"entry path must be relative to the model dir, never an absolute path: {display_path}"
    )
    assert kind == "file"
    assert action == "report"
    assert reason == "unowned"
    assert size_label == _human_bytes(stat.st_size), f"size metadata must be the entry's own: {size_label}"
    assert mtime == _mtime(stat.st_mtime), f"mtime metadata must be the entry's own: {mtime}"
    assert _bundle_files(tmp_path) == [INVENTORY_FILE]
    assert MARKER not in report["file"]


# --- 3. links and reparse points are described, not followed ---------------------

@requires_lua
def test_symlink_entries_are_described_and_not_followed(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "target.dat"
    target.write_text(f"{MARKER}-TARGET " + "y" * 512, encoding="utf-8")
    link = model_dir / "link.txt"
    link.symlink_to(target)
    dangling = model_dir / "dangling.link"
    dangling.symlink_to(outside / "missing.dat")

    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")
    text = report["file"]

    link_fields = _entry_for(text, "[MODEL_DIR]/link.txt")
    assert link_fields is not None, f"symlink inside the model dir was not reported: {text}"
    assert link_fields[2] == "link", f"symlink must be reported as a link, not as a file: {link_fields}"
    assert "entry-not-followed" in link_fields[5], f"entry must state it was not followed: {link_fields}"
    link_stat = os.lstat(link)
    assert link_fields[1] == _human_bytes(link_stat.st_size), (
        f"metadata must describe the entry itself, not the target: {link_fields[1]}"
    )
    assert link_fields[0] == _mtime(link_stat.st_mtime), f"link mtime must be the link's own: {link_fields[0]}"

    # A dangling link cannot be opened, so a kind taken from a followed path would misread it;
    # the entry still has to be described.
    dangling_fields = _entry_for(text, "[MODEL_DIR]/dangling.link")
    assert dangling_fields is not None, f"dangling symlink entry not described: {text}"
    assert dangling_fields[2] == "link", f"dangling link reported as: {dangling_fields}"
    assert "entry-not-followed" in dangling_fields[5]

    assert MARKER not in text, "the symlink target content was exported into the bundle"
    assert "outside" not in text and "target.dat" not in text, (
        f"a path outside the model dir was reported: {text}"
    )
    assert _bundle_files(tmp_path) == [INVENTORY_FILE]
    assert link.is_symlink() and os.lstat(link).st_size == link_stat.st_size, "entry was changed"
    assert dangling.is_symlink() and target.is_file(), "nothing may change on disk"


@requires_lua
def test_windows_and_macos_entry_probes_use_their_own_platform_routes(tmp_path: Path):
    """The link decision is the same on every platform. Only the Linux probe can execute on this
    host, so the Windows probe is asserted through the established reaper.ExecProcess route and the
    macOS probe through the established io.popen route."""
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    bundle = tmp_path / "bundle"
    bundle.mkdir(parents=True, exist_ok=True)

    windows_out = _run(source, tmp_path, (
        "local bundleDir = " + _literal(str(bundle)) + "\nlocal diagnostics = {}\n"
        "local entry = getModelDirEntryStat("
        + _literal("C:\\Users\\example\\AppData\\Local\\STEMwerk\\models\\note.txt") + ")\n"
        'assert(entry.kind == "link", "Windows reparse point must read as a link, got " .. tostring(entry.kind))\n'
        'local commands = recordExec()\n'
        'assert(#commands == 1, "expected one probe on the established exec route, got " .. #commands)\n'
        'local cmd = commands[1]\n'
        'assert(cmd:find("powershell", 1, true), "wrong Windows route: " .. cmd)\n'
        'assert(cmd:find("Get-Item", 1, true) and cmd:find("-LiteralPath", 1, true), "wrong Windows probe: " .. cmd)\n'
        'assert(cmd:find("-Force", 1, true), "reparse detection must not resolve the target: " .. cmd)\n'
        'assert(cmd:find("1024", 1, true), "reparse-point attribute test missing: " .. cmd)\n'
        'print("windows ok")\n'
    ), os_name="Windows", exec_canned="0\nlink\n1700000000\n21\n")
    assert "windows ok" in windows_out["out"], windows_out["out"]

    macos_out = _run(source, tmp_path, (
        "local bundleDir = " + _literal(str(bundle)) + "\nlocal diagnostics = {}\n"
        "local entry = getModelDirEntryStat("
        + _literal("/Users/example/Library/Application Support/STEMwerk/models/note.txt") + ")\n"
        'assert(entry.kind == "link", "macOS symlink must read as a link, got " .. tostring(entry.kind))\n'
        'assert(entry.sizeLabel == "21 B", "BSD stat must describe the entry itself: " .. tostring(entry.sizeLabel))\n'
        'local cmd = recordExec()[1]\n'
        'assert(cmd:find("stat", 1, true) and cmd:find("-f", 1, true), "wrong macOS route: " .. cmd)\n'
        'assert(cmd:find("%HT", 1, true), "BSD stat type field missing: " .. cmd)\n'
        'print("macos ok")\n'
    ), os_name="macOS", canned=[("%HT", "Symbolic Link\n1700000000\n21\n")])
    assert "macos ok" in macos_out["out"], macos_out["out"]

    # The Linux probe is the route that can run for real on this host, and it must describe the
    # entry itself rather than the target it points at.
    link_entry = tmp_path / "linkme.txt"
    link_entry.symlink_to("ninechars")
    expected_size = _human_bytes(os.lstat(link_entry).st_size)
    linux_out = _run(source, tmp_path, (
        "local bundleDir = " + _literal(str(bundle)) + "\nlocal diagnostics = {}\n"
        "local entry = getModelDirEntryStat(" + _literal(str(link_entry)) + ")\n"
        'assert(entry.kind == "link", "Linux symlink must read as a link, got " .. tostring(entry.kind))\n'
        'assert(entry.sizeLabel == ' + _literal(expected_size) + ', "Linux stat must describe the link itself, got " .. tostring(entry.sizeLabel))\n'
        'local cmd = recordExec()[1]\n'
        'assert(cmd:find("stat", 1, true) and cmd:find("-c", 1, true), "wrong Linux route: " .. cmd)\n'
        'assert(cmd:find("%F", 1, true) and cmd:find("%Y", 1, true) and cmd:find("%s", 1, true), "wrong Linux probe: " .. cmd)\n'
        'print("linux ok")\n'
    ))
    assert "linux ok" in linux_out["out"], linux_out["out"]

    # A failed probe reports the entry unresolved instead of guessing a kind by following it.
    failed = _run(source, tmp_path, (
        "local bundleDir = " + _literal(str(bundle)) + "\nlocal diagnostics = {}\n"
        "local entry = getModelDirEntryStat("
        + _literal("C:\\Users\\example\\AppData\\Local\\STEMwerk\\models\\link.bin") + ")\n"
        'assert(entry.kind == "unresolved", "failed probe must not guess a kind, got " .. tostring(entry.kind))\n'
        'assert(entry.reason:find("stat exit 1", 1, true), entry.reason)\n'
        'print("unresolved ok")\n'
    ), os_name="Windows", exec_canned="1\n")
    assert "unresolved ok" in failed["out"], failed["out"]


@requires_lua
def test_model_directory_itself_is_not_traversed_when_it_is_a_link(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    real_dir = tmp_path / "real-models"
    real_dir.mkdir()
    (real_dir / "note.txt").write_text(f"{MARKER}-INSIDE", encoding="utf-8")
    model_dir = tmp_path / "models"
    model_dir.symlink_to(real_dir)

    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")
    assert not _entry_lines(report["file"]), f"a symlinked model dir must not be traversed: {report['file']}"
    assert MARKER not in report["file"], "contents behind the symlinked model dir were exported"
    state = _value_at(report["file"], "model dir state:")
    assert state is not None and "not followed" in state, f"model dir must be reported as a link: {report['file']}"
    assert (_diag_value(report, "Model dir state") or "").find("not followed") >= 0, report["diag"]
    assert model_dir.is_symlink() and (real_dir / "note.txt").is_file(), "nothing may change on disk"


# --- 4. top-level subdirectories are recorded, not traversed --------------------

@requires_lua
def test_top_level_subdirectories_are_recorded_without_traversal(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    nested = model_dir / "nested"
    nested.mkdir()
    (nested / "inner.txt").write_text(f"{MARKER}-INNER", encoding="utf-8")
    _fixture(model_dir, "note.txt", "top level entry")

    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")
    fields = _entry_for(report["file"], "[MODEL_DIR]/nested")
    assert fields is not None, f"top-level subdirectory not recorded: {report['file']}"
    assert fields[2] == "dir", f"subdirectory kind: {fields}"
    assert "subdir-not-traversed" in fields[5], f"entry must state it was not traversed: {fields}"
    assert "inner.txt" not in report["file"], "the subdirectory was traversed"
    assert MARKER not in report["file"]
    assert _bundle_files(tmp_path) == [INVENTORY_FILE]
    assert (nested / "inner.txt").is_file(), "nested content was touched"


# --- 5. ownership comes from the canonical registry through the generated helper --

@requires_lua
def test_generated_helper_names_equal_the_canonical_registry_and_stays_read_only(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    _fixture(model_dir, "note.txt", "unowned content")
    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")

    _, helper_text = _helper_record(report)
    for required in ("sys.dont_write_bytecode = True", "sys.path.insert(0, sys.argv[1])",
                     "from stemwerk_model_catalog import model_registry"):
        assert required in helper_text, (
            f"helper must resolve ownership through the canonical import, missing {required}: {helper_text}"
        )
    for forbidden in ("open(", "socket", "urllib", "subprocess", "requests", "shutil", "platform",
                      "os.remove", "os.mkdir", "os.write", "os.system", "eval(", "exec("):
        assert forbidden not in helper_text, f"helper must stay read-only and stdlib-only: {forbidden}"
    assert "_internal" not in helper_text, "helper must take the internal folder as an argument, not hardcode it"
    assert "model_registry()" in helper_text, "helper must read the unified registry, not a copy of it"

    names = _registry_names()
    blocks = "\n".join(_require(source, name) for name in MS5C_FUNCS)
    for name in names:
        assert name not in helper_text, f"helper duplicates registry filename {name}"
        assert name not in _code(blocks), f"the product Lua must not duplicate registry filename {name}"

    source_line = _value_at(report["file"], "ownership source:")
    assert source_line is not None, report["file"]
    assert f"model_registry ({len(names)} declared asset names)" in source_line, source_line

    # The helper's own output is the registry's set, resolved by the canonical import.
    out = subprocess.run([sys.executable, "-B", "-c", (
        "import sys\nsys.path.insert(0, %r)\n"
        "from stemwerk_model_catalog import model_registry\n"
        "for entry in model_registry().values():\n"
        "    for asset in entry.get('assets', []):\n"
        "        if asset.get('file'): print(asset.get('file'))" % str(INTERNAL)
    )], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert sorted(line.strip() for line in out.stdout.splitlines() if line.strip()) == names


@requires_lua
def test_helper_runs_once_outside_the_bundle_in_a_private_scratch_folder_and_is_cleaned_up(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    _fixture(model_dir, "note.txt", "unowned content")
    scratch = tmp_path / "scratch"

    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}",
                   env={"TMPDIR": str(scratch)})
    commands = _exec_commands(report, HELPER_NAME)
    assert len(commands) == 1, f"expected exactly one ownership lookup, got: {commands}"
    cmd = commands[0]
    assert cmd.startswith("timeout 15s "), f"established route applies the timeout: {cmd}"

    tokens = re.findall(r"'([^']*)'", cmd)
    assert tokens[0] == sys.executable, f"python path must be the detected python, got {tokens[0]}"
    helper_path = tokens[1]
    assert helper_path.endswith(HELPER_NAME), f"generated helper name: {helper_path}"
    assert tokens[2] == str(INTERNAL), f"internal dir must come from the established scripts route: {tokens[2]}"
    assert str(scratch) in helper_path, f"helper must live in a private scratch folder: {helper_path}"
    assert SCRATCH_NAME in helper_path, f"scratch folder must stay out of the temp inventory: {helper_path}"
    assert "bundle" not in helper_path, f"helper must be outside the exported bundle: {helper_path}"

    # The temp inventory lists only STEMwerk-prefixed folders, so the scratch folder is never there.
    gate = _run_plain(source, tmp_path, _preamble(source, "Linux") + (
        f'assert(not startsWith({_literal(SCRATCH_NAME)}, "stemwerk"), "scratch folder would be listed by the temp inventory")\n'
        'print("gate ok")\n'
    ))
    assert "gate ok" in gate, gate

    seen_path, seen_text = _helper_record(report)
    assert seen_path == helper_path, f"helper seen at {seen_path}, expected {helper_path}"
    assert "model_registry" in seen_text, "helper content during the run: " + seen_text

    assert not Path(helper_path).exists(), "generated helper left behind"
    assert not Path(helper_path).parent.exists(), f"scratch folder left behind: {list(scratch.rglob('*'))}"
    assert _bundle_files(tmp_path) == [INVENTORY_FILE], f"helper reached the bundle: {_bundle_files(tmp_path)}"
    assert not list(scratch.rglob("*.pyc")), "bytecode reached the bundle"


@requires_lua
def test_helper_cleanup_and_unavailable_reporting_on_failure_and_timeout(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    names = _registry_names()
    for name in names:
        _fixture(model_dir, name, "")
    _fixture(model_dir, "note.txt", "unowned content")

    # Failure: a stand-in executable that reports nothing on stdout and exits nonzero, so the real
    # route reports its exit code. Entries must not be classified without an ownership source.
    failure = tmp_path / "failure.sh"
    failure.write_text("#!/bin/sh\necho 'probe failed' >&2\nexit 3\n", encoding="utf-8")
    failure.chmod(0o755)
    scratch = tmp_path / "scratch"
    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}",
                   python_path=str(failure), env={"TMPDIR": str(scratch)})
    assert not _entry_lines(report["file"]), (
        f"entries must not be classified without an ownership source: {report['file']}"
    )
    source_line = _value_at(report["file"], "ownership source:")
    assert source_line is not None and "unavailable" in source_line, report["file"]
    assert "helper exited with code 3" in source_line, source_line
    assert _value_at(report["file"], "unowned entries:") is not None, report["file"]
    assert "not classified" in report["file"], report["file"]
    assert "unavailable (helper exited with code 3)" in (_diag_value(report, "Ownership source") or ""), report["diag"]
    assert _helper_record(report)[1], "helper must exist during the call"
    assert not (scratch / SCRATCH_NAME).exists(), "helper was not cleaned up after a failed helper run"

    # Timeout: the real route fires at 15s (rc 124) and the helper is still removed.
    timeout_fixture = tmp_path / "timeout.sh"
    timeout_fixture.write_text("#!/bin/sh\necho 'slow' >&2\nsleep 20\nexit 0\n", encoding="utf-8")
    timeout_fixture.chmod(0o755)
    scratch2 = tmp_path / "scratch2"
    report2 = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}",
                    python_path=str(timeout_fixture), env={"TMPDIR": str(scratch2)})
    commands2 = _exec_commands(report2, HELPER_NAME)
    assert len(commands2) == 1 and commands2[0].startswith("timeout 15s "), report2["exec"]
    source_line2 = _value_at(report2["file"], "ownership source:")
    assert source_line2 is not None and "helper timed out" in source_line2, source_line2
    assert not _entry_lines(report2["file"]), "timed-out ownership must not classify entries"
    assert not (scratch2 / SCRATCH_NAME).exists(), "helper was not cleaned up after a timeout"

    # No python path detected: no command is built at all, so an empty path cannot reach the route.
    scratch3 = tmp_path / "scratch3"
    report3 = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}",
                    python_path="", env={"TMPDIR": str(scratch3)})
    assert not _exec_commands(report3, HELPER_NAME), (
        f"empty python path must not reach buildCommand: {report3['exec']}"
    )
    source_line3 = _value_at(report3["file"], "ownership source:")
    assert source_line3 is not None and "no Python path detected" in source_line3, source_line3
    assert not _entry_lines(report3["file"]), "missing ownership source must not classify entries"

    # Registry cannot be imported from the folder it was given: unavailable, not misclassified.
    scratch4 = tmp_path / "scratch4"
    report4 = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}",
                    internal_dir=str(tmp_path / "no-registry-here"), env={"TMPDIR": str(scratch4)})
    source_line4 = _value_at(report4["file"], "ownership source:")
    assert source_line4 is not None and "unavailable" in source_line4, source_line4
    assert "helper" in source_line4, source_line4
    assert not _entry_lines(report4["file"]), "unresolved registry must not classify entries"
    assert not (scratch4 / SCRATCH_NAME).exists(), "helper was not cleaned up after a failed helper run"

    # Output that does not report the registry source cannot classify anything: note.txt is
    # unowned in the fixture, so a parser that skipped the contract line would report it.
    scratch5 = tmp_path / "scratch5"
    report5 = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}",
                    canned=[(HELPER_NAME, "0\nnot-the-registry-source\nnote.txt\n")],
                    env={"TMPDIR": str(scratch5)})
    source_line5 = _value_at(report5["file"], "ownership source:")
    assert source_line5 is not None and "unavailable" in source_line5, source_line5
    assert "did not report the registry source" in source_line5, source_line5
    assert not _entry_lines(report5["file"]), "non-conforming helper output must not classify entries"
    assert not (scratch5 / SCRATCH_NAME).exists(), "helper was not cleaned up after non-conforming output"


# --- 6. the MS1 export cap and its truncation disclosure -------------------------

@requires_lua
def test_entry_cap_and_truncation_disclosure(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    for i in range(ENTRY_CAP + 6):
        _fixture(model_dir, f"file_{i:03d}.txt", "x")

    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")
    lines = _entry_lines(report["file"])
    assert len(lines) == ENTRY_CAP, f"expected {ENTRY_CAP} entries, got {len(lines)}"
    disclosure = _value_at(report["file"], "limit:")
    assert disclosure is not None, f"cap reached without truncation disclosure: {report['file']}"
    assert str(ENTRY_CAP) in disclosure and "reached" in disclosure, disclosure
    listed = {_fields(line)[4] for line in lines}
    for i in range(ENTRY_CAP):
        assert f"[MODEL_DIR]/file_{i:03d}.txt" in listed, f"entry {i} missing from the capped set"
    assert f"[MODEL_DIR]/file_{ENTRY_CAP:03d}.txt" not in listed, "entries beyond the cap were reported"
    summary = _value_at(report["file"], "summary |")
    assert summary is not None and f"entries={ENTRY_CAP}/{ENTRY_CAP}" in summary, summary
    assert f"unowned={ENTRY_CAP}" in summary, summary
    assert (_diag_value(report, "Unowned entries reported") or "") == f"{ENTRY_CAP}/{ENTRY_CAP}", report["diag"]
    for line in lines:
        assert _fields(line)[3] == "report"
    assert _bundle_files(tmp_path) == [INVENTORY_FILE]


# --- 7. shared model-dir route and OD-13 home redaction --------------------------

@requires_lua
def test_model_dir_resolution_is_shared_and_keeps_od13_home_redaction(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")

    linux_out = _run_plain(source, tmp_path, _preamble(source, "Linux") + f"""
local state = {{ CORE_MODEL_CACHE_DIR = "/set/by/ready_to_go.env" }}
assert(resolveModelDir(state) == "/set/by/ready_to_go.env", resolveModelDir(state))
assert(resolveModelDir({{}}) == getModelCacheDir(), resolveModelDir({{}}))
local key = sanitizePathValue("/home/example/.local/share/STEMwerk/models")
assert(key:match("^%[HOME_DIR%]") == "[HOME_DIR]", key)
assert(not key:find("example", 1, true), key)
local entryKey = sanitizePathValue("/home/example/.local/share/STEMwerk/models/note.txt")
assert(not entryKey:find("example", 1, true), entryKey)
print("linux ok")
print(sanitizePathValue(resolveModelDir({{}})))
""", env={"XDG_DATA_HOME": str(tmp_path / "xdg")})
    assert "linux ok" in linux_out, linux_out
    reported = linux_out.splitlines()[-1]
    assert reported.startswith("[HOME_DIR]") and "example" not in reported, reported

    windows_out = _run_plain(source, tmp_path, _preamble(source, "Windows") + """
local resolved = getModelCacheDir()
assert(resolved == "C:\\\\Users\\\\example\\\\AppData\\\\Local\\\\STEMwerk\\\\models", resolved)
local key = sanitizePathValue(resolved)
assert(key:match("^%[HOME_DIR%]") == "[HOME_DIR]", key)
assert(not key:find("example", 1, true), key)
print("windows ok")
print(sanitizePathValue(joinPath("nested", "note.txt")))
""", env={"USERPROFILE": "C:\\Users\\example"})
    assert "windows ok" in windows_out, windows_out

    macos_out = _run_plain(source, tmp_path, _preamble(source, "macOS") + """
local resolved = getModelCacheDir()
assert(resolved == "/Users/example/Library/Application Support/STEMwerk/models", resolved)
local key = sanitizePathValue(resolved)
assert(key:match("^%[HOME_DIR%]") == "[HOME_DIR]", key)
assert(not key:find("example", 1, true), key)
print("macos ok")
print(key)
""", env={"HOME": "/Users/example"})
    assert "macos ok" in macos_out, macos_out
    last = macos_out.splitlines()[-1]
    assert last.startswith("[HOME_DIR]") and "example" not in last, last

    # The report keeps the platform separator it uses for nested entry paths.
    windows_reported = windows_out.splitlines()[-1]
    assert windows_reported.endswith("nested\\note.txt"), f"Windows report convention: {windows_reported}"

    diagnostics_block = _lua_block(source, "local function buildDrumsepRuntimeDiagnostics(")
    assert "resolveModelDir(readyState)" in diagnostics_block, (
        "the runtime diagnostics and the unowned category must share one resolution route"
    )


@requires_lua
def test_generated_category_keeps_the_od13_home_root_redacted(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    fake_home = tmp_path / "od13home"
    (fake_home / "STEMwerk" / "models").mkdir(parents=True)
    _fixture(fake_home / "STEMwerk" / "models", "note.txt", "x")
    report = _call(source, tmp_path, "CORE_MODEL_CACHE_DIR = ''", env={"XDG_DATA_HOME": str(fake_home)})

    model_dir_line = _value_at(report["file"], "model dir:")
    assert model_dir_line is not None, report["file"]
    assert model_dir_line.startswith("[HOME_DIR]"), (
        f"OD-13 home redaction must apply to the new category: {model_dir_line}"
    )
    assert (_diag_value(report, "Model dir") or "").startswith("[HOME_DIR]"), report["diag"]
    assert "[MODEL_DIR]/note.txt" in report["file"], "entry paths must be relative to the model dir"
    assert str(fake_home) not in report["file"] and str(fake_home) not in report["diag"], (
        "an absolute home path was exported into the bundle"
    )
    for line in report["file"].splitlines():
        fields = _fields(line)
        if len(fields) >= 5 and " | report | " in line:
            assert not fields[4].startswith("/"), f"entry path must not carry an absolute path: {fields[4]}"


# --- 8. preservation: report only, never a decision ------------------------------

@requires_lua
def test_unowned_files_are_never_deleted_and_never_influence_a_decision(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    model_dir = _model_dir(tmp_path)
    kept_json = _fixture(model_dir, "checks.json", "unowned json")
    kept_txt = _fixture(model_dir, "note.txt", "unowned text")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "target.dat"
    target.write_text("target content", encoding="utf-8")
    link = model_dir / "link.txt"
    link.symlink_to(target)
    nested = model_dir / "nested"
    nested.mkdir()
    inner = nested / "inner.txt"
    inner.write_text("inner", encoding="utf-8")

    report = _call(source, tmp_path, f"CORE_MODEL_CACHE_DIR = {_literal(str(model_dir))}")
    assert kept_json.is_file() and kept_txt.is_file(), "unowned files were deleted"
    assert link.is_symlink() and os.readlink(link) == str(target), "symlink was resolved or removed"
    assert inner.is_file() and target.is_file(), "nothing outside the reported entries may change"

    lines = _entry_lines(report["file"])
    assert lines, report["file"]
    decision_words = ("delete", "remove", "repair", "download", "ready_to_go", "exclude",
                      "provision", "verify", "missing", "invalid", "unpinned")
    for line in lines:
        fields = _fields(line)
        assert fields[3] == "report", f"decision language in an entry: {line}"
        for word in decision_words:
            assert word not in fields[5], f"readiness/removal language in an entry reason: {line}"

    blocks = "\n".join(_require(source, name) for name in MS5C_FUNCS)
    code = _code(blocks)
    for forbidden in ("os.rename", "os.execute", "rm -rf", "rm -r", "rmdir", "removeDirRecursive",
                      "unlink", "copySupportTextFile", "classifyFileForBundle", "loadfile", "dofile",
                      "require("):
        assert forbidden not in code, f"the unowned category must not use {forbidden}"
    # The only removing primitive is the generated-helper cleanup, on its own paths.
    removes = sorted(re.findall(r"os\.remove\(([^)]*)\)", code))
    assert removes == sorted(["helperPath", "helperPath", "scratchDir", "scratchDir"]), (
        f"removing primitive must target only the generated helper: {removes}"
    )
    assert "stemwerk_model_provision" not in blocks, "report-only category may not reach the provisioner"
    assert "import " not in code, "Lua must not read or evaluate Python source"


# --- 9. assembly wiring -----------------------------------------------------------

def test_category_is_written_by_the_bundle_assembly_with_the_detected_python():
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    if "appendModelDirInventorySection(" not in source:
        pytest.fail("MS5C contract unimplemented: the bundle assembly never calls the unowned category")
    assembly = _source_slice(source, "local function performBundleCollection()", "\nend\n")
    begin = assembly.index("appendModelDirInventorySection(")
    call = assembly[begin:assembly.index("\n    )", begin)]
    assert "detectedPythonPath" in call, (
        f"the category must use the already detected python, never a provisioned runtime: {call}"
    )
    assert 'readEnvFile(joinPath(runtimePaths.runtimeState, "ready_to_go.env"))' in assembly, (
        "the category must resolve the model dir from the persisted ready state through the shared route"
    )
    assert 'joinPath(INSTALL.scriptsDir or SCRIPT_DIR, "_internal")' in assembly, (
        "the registry import must come from the established internal scripts route"
    )
    assert 'phaseStart("collect_model_dir_inventory")' in assembly, "the category must report its own phase"
    assert 'phaseDone("collect_model_dir_inventory"' in assembly, "the category phase must close"
    assert assembly.index("appendModelDirInventorySection(") < assembly.index(
        'writeFile(joinPath(bundleDir, "diagnostics.txt")'
    ), "the section must be part of the generated diagnostics"
    assert "venvPython" not in assembly, "no runtime may be provisioned to generate a bundle"
    assert "provision" not in assembly.lower(), "the category may not reach the provisioner"
    write = _require(source, "appendModelDirInventorySection")
    assert 'writeFile(joinPath(bundleDir, "model_dir_inventory.txt")' in write, (
        "the category must write its own file in the bundle"
    )
    assert "copiedFiles" not in write, (
        "the category generates a report file, it is not a copied bundle file"
    )


def test_readme_describes_the_new_category():
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    readme = _source_slice(source, "    local readme = {", "\n    }")
    assert "model_dir_inventory.txt" in readme, "the bundle README must list the new category file"
    assert "unowned" in readme.lower(), "the README must describe what the category reports"
    assert "never copied" in readme, "the README must state contents are not copied"


def test_existing_invariants_are_not_broken():
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    blocks = "\n".join(_require(source, name) for name in MS5C_FUNCS)
    code = _code(blocks)

    # The category reports entries only: the model dir must not become an exported folder.
    skip = _source_slice(source, "local SUPPORT_SKIP_DIR_NAMES = {", "\n}")
    assert '["models"] = true' in skip, "the model dir must stay out of the copied temp inventory"

    # Ownership is read through the canonical import, so no packaged _internal/*.py may appear.
    assert "stemwerk_model_catalog" in blocks, "ownership must come from the canonical registry import"
    assert "model_ownership_probe.py" in blocks, "the helper must be generated, not packaged"
    assert not (INTERNAL / "stemwerk_model_ownership.py").exists(), (
        "the helper must not be a packaged _internal/*.py file"
    )
    for manifest in ("installer/macos/payload-manifest.txt",
                     "installer/windows/STEMwerk_Windows_Payload.iss", "index.xml"):
        path = ROOT / manifest
        assert "model_ownership" not in path.read_text(encoding="utf-8"), (
            f"MS5C must not need a packaging entry: {manifest}"
        )

    # Lua's limit is 200 locals per chunk, and the support bundle sits exactly at it: `local
    # function` takes a slot and a multi-name declaration takes one per name. That is why the
    # MS5C entry and ownership helpers are declared inside the section rather than at top level.
    count = 0
    for line in source.splitlines():
        if not line.startswith("local "):
            continue
        head = line.split("=")[0]
        if head.startswith("local function "):
            count += 1
        else:
            count += len([name for name in head[len("local ") :].split(",") if name.strip()])
    assert count <= 200, f"support bundle declares {count} top-level locals; Lua's per-chunk limit is 200"
    top_level_functions = [line.split("(")[0][len("local function "):]
                            for line in source.splitlines() if line.startswith("local function ")]
    assert "resolveModelDir" in top_level_functions, (
        "the shared model-dir route must stay a top-level local function"
    )
    assert "\n    local function displayModelDirPath(" in blocks, (
        "the entry-path helper must stay inside the section, not take a top-level slot"
    )
    assert "\n    local function collectModelOwnershipNames(" in blocks, (
        "the ownership helper must stay inside the section, not take a top-level slot"
    )
