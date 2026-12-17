"""OD-13 -- support-bundle export privacy: personal home-path redaction.

Approved plan LI-03.4 scope row: "Receipt-export privacy review and redaction
(OD-13)". Decision register OD-13 (P2-5) requires home-path redaction in the
receipt/diagnostic export; the LI-02B sensitive scan found the maintainer
username in 180 path occurrences across 16 evidence files, which is why the
export layer must not carry user identities.

Reported leakage, reproduced red against the untouched tree:

  - `sanitizePathValue` trims and returns the value verbatim, so home-rooted
    diagnostic values reach the bundle text unchanged.
  - `sanitizeAbsolutePathToken` returns any token unchanged when it is not a
    media artifact, a STEMwerk temp path or a project file, so non-media home
    paths pass through untouched.
  - `sanitizeUserFolder` returns `basename(value)`, which for the home folder
    itself is the username.

Contract preserved by the fix: diagnostic structure stays useful -- the home
root becomes `[HOME_DIR]` and the nested remainder keeps the platform
separator, so relative paths remain readable. Existing media, temp and project
placeholders, quoted-token handling and the folder-sanitizer suffix are
unchanged.

MS3-R1 gap recorded by the closeout (`evidence/LI-03.4/ms3-closeout.md`),
reproduced red against the untouched tree:

  - `PROVISIONING.collect` writes the stored receipt bytes verbatim
    (`writeFile(..., raw)`), so the raw-byte export path never runs through the
    shared engine. The engine redacts home occurrences inside text content, but
    it is only applied to copied text files, never to receipt copies.
  - Writer-permissible receipt values can carry home paths: `STATUS_REASON` is
    `str(exc)` in `bootstrap()`, and `FAILURE_DETAIL` passes through
    `_sanitize_failure_detail`, which masks URL userinfo/query only. So the
    generated bundle copies carry the username while the manifest claims `(full)`.

Corrected contract: redaction is applied on the export side only. Original
receipts stay byte-for-byte as stored; each receipt value in the copy written
into the bundle goes through the same shared engine that already covers copied
text content, so quoted and unquoted occurrences, spaces, nested directories,
all three platform roots and mixed separators are handled the same way as the
rest of the bundle. Copy mode is derived from the bytes actually written:
`(redacted)` when the copy changed, `(full)` when it did not, and the manifest
byte totals and checksums describe the exported bytes. A redacted copy is never
claimed to be byte-identical to the original, and receipt keys and identity
fields are not touched.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SUPPORT_BUNDLE = ROOT / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup  # noqa: E402  real writer, used as the fixture source

LUA = shutil.which("lua5.4") or shutil.which("lua5.3") or shutil.which("lua") or shutil.which("luajit")
pytestmark_lua = pytest.mark.skipif(LUA is None, reason="no lua interpreter available on this host")

USER = "flark"
HOME_ROOTS = {
    "Linux": f"/home/{USER}",
    "macOS": f"/Users/{USER}",
    "Windows": f"C:\\Users\\{USER}",
}

# Definition order matters: every block must be defined before the harness body
# (or a later block) calls it.
DEPS = (
    "trim",
    "stripTrailingSep",
    "joinPath",
    "fileExists",
    "ensureDir",
    "readFile",
    "writeFile",
    "fileSizeBytes",
    "basename",
    "classifyMediaArtifact",
    "classifyHomeRoot",
    "sanitizeAbsolutePathToken",
    "sanitizePathValue",
    "sanitizeUserFolder",
    "redactIdentity",
    "sanitizeTextContent",
    "copySupportTextFile",
    "appendLine",
    "appendKey",
)

KEYWORD = re.compile(r"\b(function|if|for|while|end)\b")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
COMMENT = re.compile(r"--.*")


def _lua_block(source: str, header: str, indent: str = "") -> str:
    """Extract one function block by keyword nesting, ignoring keywords that
    appear inside Lua string literals or comments (`f:seek("end")` is not an
    `end`)."""
    start = source.index(indent + header)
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


def _lua_function(source: str, name: str) -> str:
    return _lua_block(source, f"local function {name}(")


def _source_slice(source: str, start: str, end: str) -> str:
    begin = source.index(start)
    return source[begin : source.index(end, begin) + len(end)]


def _literal(value: str) -> str:
    """Lua string literal, escaped so backslashes and quotes survive."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _preamble(source: str, os_name: str) -> str:
    path_sep = "\\" if os_name == "Windows" else "/"
    extensions = _source_slice(source, "local MEDIA_PATH_EXTENSIONS = {", "\n}")
    deps = "\n".join(_lua_function(source, name) for name in DEPS)
    return f'OS = "{os_name}"\nPATH_SEP = "{path_sep}"\nreaper = {{}}\n{extensions}\n{deps}\n'


def _run_lua(program: str, tmp_path: Path) -> str:
    script = tmp_path / "harness.lua"
    script.write_text(program, encoding="utf-8")
    result = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _fixture(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _read_lines(table_name: str, fixture: Path) -> str:
    return (
        f"local {table_name} = {{}}\n"
        f'for line in readFile({_literal(str(fixture))}, "rb"):gmatch("[^\\n]+") do\n'
        f'    {table_name}[#{table_name} + 1] = line\n'
        "end\n"
    )


# --- 1. Generated bundle content written by the real export path -------------


def test_generated_bundle_text_file_content_has_no_personal_home_path(tmp_path: Path):
    """`copySupportTextFile` -> `sanitizeTextContent` -> `sanitizeAbsolutePathToken`
    is the export path that turns evidence text into bundle content. A fixture
    containing home paths for all three platforms must produce a generated bundle
    file with no username, while keeping the nested structure that makes the
    diagnostic useful."""
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    bundle_dir = tmp_path / "bundle" / "current_session_evidence"
    bundle_dir.mkdir(parents=True)
    fixture = _fixture(
        tmp_path,
        "components.log",
        "\n".join(
            [
                f"{HOME_ROOTS['Linux']}/.stemwerk/runtime/state/bootstrap.env",
                f'"{HOME_ROOTS["macOS"]}/My Project/state/components-drum.env"',
                f"{HOME_ROOTS['Windows']}\\AppData\\Local\\STEMwerk\\runtime\\logs\\components.log",
                HOME_ROOTS["Linux"],
                f'"{HOME_ROOTS["macOS"]}/Music/My Tracks/notes.txt"',
                "/opt/stemwerk/runtime/state/bootstrap.env",
            ]
        )
        + "\n",
    )

    program = _preamble(source, "Linux") + (
        f"local ok, mode = copySupportTextFile({_literal(str(fixture))}, "
        f"{_literal(str(bundle_dir / 'components.log'))}, 1024 * 1024)\n"
        'print("copy_ok=" .. tostring(ok))\n'
        'print("copy_mode=" .. tostring(mode))\n'
    )
    output = _run_lua(program, tmp_path)
    assert "copy_ok=true" in output and "copy_mode=copied" in output

    generated = (bundle_dir / "components.log").read_text(encoding="utf-8")
    assert USER not in generated, f"username leaked into generated bundle content:\n{generated}"
    assert "[HOME_DIR]/.stemwerk/runtime/state/bootstrap.env" in generated
    assert '"[HOME_DIR]/My Project/state/components-drum.env"' in generated
    assert "[HOME_DIR]\\AppData\\Local\\STEMwerk\\runtime\\logs\\components.log" in generated
    assert "[HOME_DIR]" in generated.splitlines()[3]
    assert '"[HOME_DIR]/Music/My Tracks/notes.txt"' in generated
    # Not a home path: must stay as it is (no over-redaction).
    assert "/opt/stemwerk/runtime/state/bootstrap.env" in generated


# --- 2. Diagnostic values written through the export sanitizer ---------------


def test_generated_diagnostics_values_redact_home_paths_and_keep_structure(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    values = [
        (HOME_ROOTS["Linux"] + "/.stemwerk/runtime/venv/bin/python", "Python path"),
        (HOME_ROOTS["macOS"] + "/My Apps/native/ffmpeg", "FFmpeg path"),
        (HOME_ROOTS["Windows"] + "\\AppData\\Local\\STEMwerk\\runtime", "Runtime base"),
        (HOME_ROOTS["Linux"] + "/.stemwerk/models/htdemucs_ft_vt2k.yaml", "model_yaml"),
        ("", "Empty"),
        ("/opt/stemwerk/runtime", "Non home"),
    ]
    fixture = _fixture(tmp_path, "values.txt", "\n".join(value for value, _ in values) + "\n")

    # `([^\n]*)\n` keeps the empty value as its own entry; `[^^\n]+` style
    # iteration would silently skip the empty line and misalign the labels.
    program = _preamble(source, "Linux") + (
        f'local values = {{}}\n'
        f'for line in readFile({_literal(str(fixture))}, "rb"):gmatch("([^\\n]*)\\n") do\n'
        '    values[#values + 1] = line\n'
        'end\n'
        "local labels = {"
        + ", ".join(f'"{label}"' for _, label in values)
        + "}\n"
        "local lines = {}\n"
        "for i = 1, #values do\n"
        "    appendKey(lines, labels[i], sanitizePathValue(values[i]))\n"
        "end\n"
        'appendLine(lines, sanitizeUserFolder(values[1]))\n'
        'appendLine(lines, sanitizeUserFolder(values[5]))\n'
        'print(table.concat(lines, "\\n"))\n'
    )
    output = _run_lua(program, tmp_path)
    assert USER not in output, f"username leaked into generated diagnostics:\n{output}"
    assert "[HOME_DIR]/.stemwerk/runtime/venv/bin/python" in output
    assert "[HOME_DIR]/My Apps/native/ffmpeg" in output
    assert "[HOME_DIR]\\AppData\\Local\\STEMwerk\\runtime" in output
    assert "[HOME_DIR]/.stemwerk/models/htdemucs_ft_vt2k.yaml" in output
    # Existing behavior retained (appendKey pads the key column to 28 chars).
    assert f"{'Empty:':<28} missing" in output
    assert "/opt/stemwerk/runtime" in output
    assert "python (sanitized)" in output
    assert "not set" in output


def test_shared_engine_redacts_home_occurrences_inside_prose_values(tmp_path: Path):
    """The shared engine finds a home root anywhere inside content, not only when
    the whole value is one path token: quoted segments with spaces, nested
    directories, all three platform roots, mixed separators and multiple
    occurrences in one value. Values with no home path stay byte-for-byte.

    This is the behavior the receipt export must inherit; the export copies are
    asserted against the same values in section 3, so the two paths cannot drift."""
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    cases = [
        (HOME_ROOTS["Linux"] + "/.stemwerk/runtime/state/bootstrap.env",
         "[HOME_DIR]/.stemwerk/runtime/state/bootstrap.env"),
        ("[Errno 13] Permission denied: '" + HOME_ROOTS["Linux"] + "/.stemwerk/runtime/state/bootstrap.env'",
         "[Errno 13] Permission denied: '[HOME_DIR]/.stemwerk/runtime/state/bootstrap.env'"),
        ('model state write failed on "' + HOME_ROOTS["macOS"] + '/My Apps/My Tracks/notes.txt"',
         'model state write failed on "[HOME_DIR]/My Apps/My Tracks/notes.txt"'),
        ("attempt failed reading " + HOME_ROOTS["Windows"] + "\\AppData\\Local\\STEMwerk\\runtime\\logs\\components.log",
         "attempt failed reading [HOME_DIR]\\AppData\\Local\\STEMwerk\\runtime\\logs\\components.log"),
        # Two occurrences in one value; the earliest must be redacted first.
        ("missing " + HOME_ROOTS["macOS"] + "/My Project/state/components-drum.env and "
         + HOME_ROOTS["Linux"] + "/.stemwerk/runtime/state/bootstrap.env",
         "missing [HOME_DIR]/My Project/state/components-drum.env and [HOME_DIR]/.stemwerk/runtime/state/bootstrap.env"),
        # Mixed separators inside the same occurrence.
        ("read failure on " + HOME_ROOTS["Windows"].replace("\\", "/") + "/AppData/Local/STEMwerk/x.env",
         "read failure on [HOME_DIR]/AppData/Local/STEMwerk/x.env"),
        # Values with no home path stay verbatim.
        ("model state write failed on /opt/stemwerk/runtime/state/components-drum.env",
         "model state write failed on /opt/stemwerk/runtime/state/components-drum.env"),
        ("runtime_failed", "runtime_failed"),
    ]
    fixture = _fixture(tmp_path, "values.tsv", "\n".join(f"{raw}\t{expected}" for raw, expected in cases) + "\n")

    program = _preamble(source, "Linux") + _read_lines("cases", fixture) + (
        "local matches = 0\n"
        "for i = 1, #cases do\n"
        '    local raw, expected = cases[i]:match("^(.-)\\t(.*)$")\n'
        "    local got = sanitizeTextContent(raw)\n"
        '    if got == expected then matches = matches + 1\n'
        '    else print("MISMATCH " .. got .. " expected " .. expected) end\n'
        "end\n"
        f'print("matches=" .. matches .. " of " .. {len(cases)})\n'
    )
    output = _run_lua(program, tmp_path)
    assert f"matches={len(cases)} of {len(cases)}" in output, output


def test_home_folder_itself_is_not_exposed_by_the_folder_sanitizer(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    program = _preamble(source, "Linux") + (
        f"print(sanitizeUserFolder({_literal(HOME_ROOTS['Linux'])}))\n"
        f"print(sanitizeUserFolder({_literal(HOME_ROOTS['Linux'] + '/StemwerkStems')}))\n"
        f"print(sanitizeUserFolder({_literal(HOME_ROOTS['Windows'])}))\n"
        'print(sanitizeUserFolder(""))\n'
    )
    output = _run_lua(program, tmp_path)
    assert USER not in output, f"username exposed by sanitizeUserFolder:\n{output}"
    assert "[HOME_DIR] (sanitized)" in output
    # Non-home folder keeps the existing basename behavior.
    assert "StemwerkStems (sanitized)" in output
    assert "not set" in output


# --- 3. Receipt export: original bytes preserved, exported copies redacted -----

ATTEMPT_ID = "0f2c8a9b6d4e5f3a1b2c3d4e5f6a7b8c"

# Values the real writer can store for a failed attempt: `STATUS_REASON` is
# `str(exc)` in `bootstrap()` (stemwerk_component_setup.py L1833) and
# `FAILURE_DETAIL` passes through `_sanitize_failure_detail` (L278), which masks
# URL userinfo/query only, so prose paths survive. These are the values the
# export must redact, and they come from the real writer, not hand-written text.
# Together they cover quoted (single and double) and unquoted occurrences, spaces
# inside a segment, nested directories, all three platform roots, mixed separators
# and two occurrences inside one value.
LINUX_EMBEDDED = HOME_ROOTS["Linux"] + "/.stemwerk/runtime/state/bootstrap.env"
QUOTED_SPACES = '"' + HOME_ROOTS["macOS"] + "/My Apps/My Tracks/notes.txt" + '"'
WINDOWS_EMBEDDED = HOME_ROOTS["Windows"] + "\\AppData\\Local\\STEMwerk\\runtime\\logs\\components.log"
WRITER_VALUES = {
    "STATUS_REASON": str(PermissionError(13, "Permission denied", LINUX_EMBEDDED)),
    "FAILURE_DETAIL": setup._sanitize_failure_detail(
        f"model state write failed on {QUOTED_SPACES} then {WINDOWS_EMBEDDED}"
    ),
}
EXPECTED_VALUES = {
    "STATUS_REASON": "[Errno 13] Permission denied: '[HOME_DIR]/.stemwerk/runtime/state/bootstrap.env'",
    "FAILURE_DETAIL": (
        'model state write failed on "[HOME_DIR]/My Apps/My Tracks/notes.txt" then '
        "[HOME_DIR]\\AppData\\Local\\STEMwerk\\runtime\\logs\\components.log"
    ),
}
# Bootstrap values are path-free, so that copy stays byte-for-byte.
BOOTSTRAP_TEXT = "STATUS=failed\nSTATUS_REASON=runtime_failed\nPROVISIONING_ATTEMPT_ID=" + ATTEMPT_ID + "\n"


def _kv_pairs(text: str) -> list[tuple[str, str]]:
    return [tuple(line.split("=", 1)) for line in text.splitlines() if "=" in line]


def _export_run(tmp_path: Path) -> dict:
    """Run the real writer, then execute the extracted `PROVISIONING.collect` export
    path against that state, and return the generated bundle contents.

    The components.log text-copy branch is excluded (`safeFile` false for that path)
    so this run isolates the raw-byte receipt export paths; the sanitized text-copy
    engine is already covered by section 1. No live runtime is touched: fixtures only.
    """
    base = tmp_path / "runtime_base"
    state = base / "state"
    state.mkdir(parents=True)
    record = {
        "SCHEMA": 1,
        "ATTEMPT_ID": ATTEMPT_ID,
        "MODE": "drumsep-rocm-runtime",
        "COMPONENT": "drum_separation",
        "BACKEND": "rocm",
        "STATUS": "failed",
        "STATUS_REASON": WRITER_VALUES["STATUS_REASON"],
        "EXIT_CODE": "1",
        "STARTED_UTC": "2026-12-12T10:00:00Z",
        "FINISHED_UTC": "2026-12-12T10:01:00Z",
        "LOG_NAME": "components.log",
        "LOG_START_BYTES": 0,
        "LOG_END_BYTES": 128,
        "BOOTSTRAP_STATUS": "failed",
        "BOOTSTRAP_STATUS_REASON": "runtime_failed",
        "FAILURE_DETAIL": WRITER_VALUES["FAILURE_DETAIL"],
    }
    setup.write_provisioning_attempt(base, record)
    latest = state / "provisioning_attempt.env"
    history = state / "provisioning_attempts" / (ATTEMPT_ID + ".env")
    bootstrap = state / "bootstrap.env"
    bootstrap.write_text(BOOTSTRAP_TEXT, encoding="utf-8")
    originals = {
        "latest": latest.read_bytes(),
        "history": history.read_bytes(),
        "bootstrap": bootstrap.read_bytes(),
    }

    bundle = tmp_path / "bundle" / "current_session_evidence"
    bundle.mkdir(parents=True)
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    program = _preamble(source, "Linux") + (
        _source_slice(source, "PROVISIONING = {", "512 }")
        + "\n"
        + _lua_block(source, "function PROVISIONING.validId(id)")
        + "\n"
        + _lua_block(source, "function PROVISIONING.read(path, context)")
        + "\n"
        + _lua_block(source, "function PROVISIONING.references(receipt)")
        + "\n"
        + _lua_block(source, "function PROVISIONING.collect(context, roots, destinationRoot, copiedFiles, summary)")
        + "\n"
        + "local context = { sources = {}, now = '2026-12-13T00:00:00Z', runtimeBase = "
        + _literal(str(base))
        + ",\n    safeFile = function(p) return p ~= "
        + _literal(str(base / "logs" / "components.log"))
        + " end }\n"
        + "local roots = { { name = 'latest', verdict = { status = 'failed', source = "
        + _literal(str(latest))
        + " } } }\n"
        + "local copiedFiles, summary = {}, {}\n"
        + "PROVISIONING.collect(context, roots, "
        + _literal(str(bundle))
        + ", copiedFiles, summary)\n"
        + 'print("copied_files=" .. table.concat(copiedFiles, " | "))\n'
        + 'local exportedReceipt, exportedProblem = PROVISIONING.read('
        + _literal(str(bundle / "latest.env"))
        + ", context)\n"
        + 'print("exported_identity=" .. tostring(exportedReceipt and PROVISIONING.validId(exportedReceipt.ATTEMPT_ID) or exportedProblem))\n'
    )
    output = _run_lua(program, tmp_path)
    return {
        "output": output,
        "originals": originals,
        "paths": {"latest": latest, "history": history, "bootstrap": bootstrap},
        "bundle": bundle,
    }


def _generated_files(bundle: Path) -> dict[str, Path]:
    return {
        "latest.env": bundle / "latest.env",
        "provisioning_attempts/" + ATTEMPT_ID + ".env": bundle / "provisioning_attempts" / (ATTEMPT_ID + ".env"),
        "provisioning_bootstrap.env": bundle / "provisioning_bootstrap.env",
        "provisioning_history.env": bundle / "provisioning_history.env",
    }


def test_executed_export_path_writes_no_personal_home_path_into_generated_bundle(tmp_path: Path):
    """Behavioral reproduction of the closeout gap, which reported `BUNDLE_LEAK
    latest.env` and `BUNDLE_LEAK provisioning_attempts/<id>.env` from the executed
    raw-byte export path. The generated bundle files are inspected after the run."""
    run = _export_run(tmp_path)
    generated = _generated_files(run["bundle"])
    assert all(path.exists() for path in generated.values()), f"missing generated bundle files: {sorted(generated)}"
    leaked = [
        name
        for name, path in sorted(generated.items())
        if USER in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert not leaked, f"BUNDLE_LEAK {leaked}\n{run['output']}"
    assert USER not in run["output"]

    # Each value is the shared engine's output for the value, asserted field by field,
    # so the test does not assume the export output equals any stored byte sequence.
    for name in ("latest.env", "provisioning_attempts/" + ATTEMPT_ID + ".env"):
        exported = (run["bundle"] / name).read_text(encoding="utf-8")
        for field, expected in EXPECTED_VALUES.items():
            assert f"{field}={expected}" in exported, f"{name} {field}: {exported}"
    # A value that was path-free is not rewritten: bootstrap diagnostics stay usable.
    assert (run["bundle"] / "provisioning_bootstrap.env").read_text(encoding="utf-8") == BOOTSTRAP_TEXT


def test_original_receipts_are_preserved_byte_for_byte_by_the_export(tmp_path: Path):
    """Preservation is a separate assertion from privacy: the export does not modify
    the writer's stored bytes, so byte-hash verification of the original receipt stays
    valid and the redaction is export-side only."""
    run = _export_run(tmp_path)
    for name, path in sorted(run["paths"].items()):
        before = run["originals"][name]
        after = path.read_bytes()
        assert after == before, f"original {name} was modified by the export"
        assert hashlib.sha256(after).hexdigest() == hashlib.sha256(before).hexdigest()
    # The writer stores the paths it is given; privacy comes from the export, not
    # from suppressing what the original receipt contains.
    assert USER in run["originals"]["latest"].decode()
    assert USER in run["originals"]["history"].decode()


def test_changed_export_copies_are_marked_redacted_and_totals_use_exported_bytes(tmp_path: Path):
    """A redacted copy must not be claimed `(full)`. Copy mode comes from what was
    actually written, and the manifest byte totals describe the actual exported bytes."""
    run = _export_run(tmp_path)
    bundle = run["bundle"]
    annotations = run["output"]
    for expected in (
        "current_session_evidence/latest.env (redacted)",
        f"current_session_evidence/provisioning_attempts/{ATTEMPT_ID}.env (redacted)",
    ):
        assert expected in annotations, f"copy not marked redacted: {annotations}"
    # A copy whose values were path-free stays byte-for-byte and is still `(full)`.
    assert "current_session_evidence/provisioning_bootstrap.env (full)" in annotations

    manifest = _generated_files(bundle)["provisioning_history.env"].read_text(encoding="utf-8")
    assert "root.latest.copy_mode=redacted" in manifest
    assert f"attempt.{ATTEMPT_ID}.copy_mode=redacted" in manifest
    assert "bootstrap.copy_mode=full" in manifest
    assert "export_copies_redacted=2" in manifest and "export_copies_verbatim=1" in manifest
    # The disclosure that a redacted copy is not the original must be in the manifest,
    # not only in the file list.
    assert "export_copies_redacted_not_verbatim=yes" in manifest

    # Byte totals are the bytes actually exported, not the stored originals.
    exported_bytes = (bundle / "provisioning_attempts" / (ATTEMPT_ID + ".env")).read_bytes()
    assert f"receipt_bytes_exported={len(exported_bytes)}" in manifest
    assert len(exported_bytes) != len(run["originals"]["history"])

    # The checksum is computed from the actual exported bytes and asserted to differ
    # from the original checksum, so a redacted copy is never called byte-identical.
    export_hash = hashlib.sha256(exported_bytes).hexdigest()
    expected_content = "".join(
        f"{key}={EXPECTED_VALUES.get(key, value)}\n"
        for key, value in _kv_pairs(run["originals"]["history"].decode())
    )
    assert export_hash == hashlib.sha256(expected_content.encode()).hexdigest()
    assert export_hash != hashlib.sha256(run["originals"]["history"]).hexdigest()
    assert export_hash != hashlib.sha256(run["originals"]["latest"]).hexdigest()
    # The unchanged copy still matches its own original checksum.
    bootstrap_hash = hashlib.sha256(_generated_files(bundle)["provisioning_bootstrap.env"].read_bytes()).hexdigest()
    assert bootstrap_hash == hashlib.sha256(run["originals"]["bootstrap"]).hexdigest()


def test_receipt_keys_and_identity_fields_survive_export_redaction(tmp_path: Path):
    """Keys, identity fields and useful diagnostics are preserved: only the home
    occurrence inside a value changes, and identity verification still uses the
    original stored bytes."""
    run = _export_run(tmp_path)
    original_pairs = _kv_pairs(run["originals"]["latest"].decode())
    exported_pairs = _kv_pairs((run["bundle"] / "latest.env").read_text(encoding="utf-8"))
    assert [key for key, _ in exported_pairs] == [key for key, _ in original_pairs]
    exported_values = dict(exported_pairs)
    for key, original_value in original_pairs:
        assert exported_values[key] == EXPECTED_VALUES.get(key, original_value), key
    assert "exported_identity=true" in run["output"]

    manifest = _generated_files(run["bundle"])["provisioning_history.env"].read_text(encoding="utf-8")
    assert f"root.latest.attempt_id={ATTEMPT_ID}" in manifest
    # Pointer consistency compares the original bytes, so export redaction cannot
    # break it; no copy was dropped because of the redaction.
    assert "omission.pointer_conflict_or_missing_history" not in manifest
    assert "omission.write_failed" not in manifest
    assert "receipt_chain_complete=yes" in manifest


def test_exported_copies_are_not_claimed_byte_identical_to_original_receipts(tmp_path: Path):
    """The superseded MS3 claim. Byte-identity holds for the original stored receipt
    only; the executed export path produces a redacted copy for values that carried a
    home path, and the test asserts the difference instead of equality."""
    run = _export_run(tmp_path)
    export_copy = (run["bundle"] / "latest.env").read_bytes()
    assert export_copy != run["originals"]["latest"]
    assert USER not in export_copy.decode()
    assert "(redacted)" in run["output"]


def test_raw_receipt_export_applies_the_shared_engine_to_values():
    """An engine only protects the bundle when every export path calls it. Each raw
    receipt copy in `PROVISIONING.collect` must pass its values through the shared
    engine instead of writing the stored bytes straight through, and the copy mode must
    come from the bytes actually written."""
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    block = _lua_block(
        source,
        "function PROVISIONING.collect(context, roots, destinationRoot, copiedFiles, summary)",
    )
    assert "sanitizeTextContent(value)" in block, "receipt values must go through the shared engine"
    assert re.search(r"writeFile\([^)]*, raw\)", block) is None, "a raw receipt copy still writes stored bytes directly"
    assert '"redacted"' in block and '"full"' in block, "copy mode must come from what changed"


# --- 4. Existing placeholder behavior, ordering and the MS1 cap intact --------


def test_existing_placeholder_behavior_and_source_ordering_are_unchanged(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    cases = [
        (HOME_ROOTS["Linux"] + "/StemwerkStems/vocals.wav", "[MEDIA_FILE]"),
        # Quoted token with spaces: the media-extension gsub runs first and its
        # class excludes whitespace, so only the post-space suffix classifies;
        # the home segment now redacts through the quoted-token gsub. Pre-fix
        # this line carried the username verbatim.
        ('"' + HOME_ROOTS["macOS"] + '/Music/My Tracks/drums.flac"', '"[HOME_DIR]/Music/My Tracks[MEDIA_FILE]"'),
        (HOME_ROOTS["Windows"] + "\\Downloads\\song.mp3", "[MEDIA_FILE]"),
        ("/tmp/STEMwerk_temp_run_01/state/x.env", "[STEMWERK_TEMP_DIR]/state/x.env"),
        (HOME_ROOTS["Linux"] + "/project/mix.rpp", "[PROJECT_FILE]"),
        (HOME_ROOTS["Linux"] + "/.stemwerk/runtime/state/bootstrap.env", "[HOME_DIR]/.stemwerk/runtime/state/bootstrap.env"),
        ("C:\\other\\path\\file.log", "C:\\other\\path\\file.log"),
        ("/opt/stemwerk/runtime/env", "/opt/stemwerk/runtime/env"),
    ]
    fixture = _fixture(tmp_path, "tokens.tsv", "\n".join(f"{raw}\t{expected}" for raw, expected in cases) + "\n")

    program = _preamble(source, "Linux") + _read_lines("cases", fixture) + (
        "local matches = 0\n"
        "for i = 1, #cases do\n"
        '    local raw, expected = cases[i]:match("^(.-)\\t(.*)$")\n'
        "    local got = sanitizeTextContent(raw)\n"
        '    if got == expected then matches = matches + 1\n'
        '    else print("MISMATCH " .. got .. " expected " .. expected) end\n'
        "end\n"
        f"print(\"matches=\" .. matches .. \" of \" .. {len(cases)})\n"
    )
    output = _run_lua(program, tmp_path)
    assert f"matches={len(cases)} of {len(cases)}" in output

    fn = _lua_function(source, "sanitizeAbsolutePathToken")
    artifact_line = fn.index("local artifactKind = classifyMediaArtifact(lower)")
    home_line = fn.index("[HOME_DIR]")
    assert artifact_line < home_line, "home redaction must not preempt the existing artifact classification order"
    assert "local maxRuns = math.min(16, #runNames)" in source, "MS1 export cap must stay in place"
    assert 'math.min(8, #runDirs)' in source and 'math.min(8, #tempRuns)' in source


def test_export_sanitizers_call_the_shared_token_helper_for_diagnostic_values():
    """The privacy contract is enforced through one shared token helper so that
    diagnostic values and copied text content cannot drift apart."""
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    value_fn = _lua_function(source, "sanitizePathValue")
    folder_fn = _lua_function(source, "sanitizeUserFolder")
    assert "return sanitizeAbsolutePathToken(value)" in value_fn
    assert "sanitizeAbsolutePathToken(value)" in folder_fn
    assert "(sanitized)" in folder_fn
