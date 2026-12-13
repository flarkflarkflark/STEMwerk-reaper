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
unchanged. Receipt bytes are exported verbatim, so receipt identities and
byte-hash verification stay intact.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SUPPORT_BUNDLE = ROOT / "scripts" / "reaper" / "STEMwerk_Save_Support_Bundle.lua"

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
    "basename",
    "classifyMediaArtifact",
    "classifyHomeRoot",
    "sanitizeAbsolutePathToken",
    "sanitizePathValue",
    "sanitizeUserFolder",
    "sanitizeTextContent",
    "readFile",
    "ensureDir",
    "writeFile",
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


# --- 3. Receipt export stays verbatim and identities stay verifiable ----------


def test_receipt_bytes_are_exported_verbatim_and_identity_stays_verifiable(tmp_path: Path):
    source = SUPPORT_BUNDLE.read_text(encoding="utf-8")
    receipt_text = (
        "ATTEMPT_ID=0f2c8a9b6d4e5f3a1b2c3d4e5f6a7b8c\n"
        "SCHEMA=1\n"
        "COMPONENT=normal_stems\n"
        "BACKEND=cpu\n"
        "MODE=component-main\n"
        "STATUS=ok\n"
        "STATUS_REASON=verified\n"
        "EXIT_CODE=0\n"
        "STARTED_UTC=2026-12-13T10:00:00Z\n"
        "FINISHED_UTC=2026-12-13T10:01:00Z\n"
        "LOG_NAME=components.log\n"
        "LOG_START_BYTES=0\n"
        "LOG_END_BYTES=128\n"
        "BOOTSTRAP_STATUS=ok\n"
    )
    attempt_id = "0f2c8a9b6d4e5f3a1b2c3d4e5f6a7b8c"
    source_dir = tmp_path / "state" / "provisioning_attempts"
    source_dir.mkdir(parents=True)
    receipt_path = source_dir / f"{attempt_id}.env"
    receipt_path.write_text(receipt_text, encoding="utf-8")
    bundle_dir = tmp_path / "bundle" / "current_session_evidence" / "provisioning_attempts"
    bundle_dir.mkdir(parents=True)

    program = (
        'OS = "Linux"\nPATH_SEP = "/"\nreaper = {}\n'
        + _lua_function(source, "trim")
        + "\n"
        + _source_slice(source, "PROVISIONING = {", "512 }")
        + "\n"
        + _lua_block(source, "function PROVISIONING.validId(id)")
        + "\n"
        + _lua_block(source, "function PROVISIONING.read(path, context)")
        + "\n"
        + _lua_function(source, "writeFile")
        + "\n"
        + "local context = { safeFile = function(p) return true end }\n"
        + f"local receipt, problem, raw = PROVISIONING.read({_literal(str(receipt_path))}, context)\n"
        + 'print("valid_identity=" .. tostring(PROVISIONING.validId(receipt and receipt.ATTEMPT_ID or "")))\n'
        + 'print("fields=" .. tostring(receipt and (receipt.COMPONENT .. "/" .. receipt.STATUS) or problem))\n'
        + f"local written = writeFile({_literal(str(bundle_dir / f'{attempt_id}.env'))}, raw)\n"
        + 'print("written=" .. tostring(written))\n'
        + f"local out = io.open({_literal(str(bundle_dir / f'{attempt_id}.env'))}, \"rb\")\n"
        + 'local data = out:read("*a")\n'
        + "out:close()\n"
        + 'print("byte_identity=" .. tostring(data == raw))\n'
    )
    output = _run_lua(program, tmp_path)
    assert "valid_identity=true" in output
    assert "fields=normal_stems/ok" in output
    assert "written=true" in output
    assert "byte_identity=true" in output
    assert (bundle_dir / f"{attempt_id}.env").read_bytes() == receipt_text.encode("utf-8")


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
