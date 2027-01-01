"""The Support Bundle must read a healthy installation as healthy and must not leak media paths."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
INTERNAL = REAPER / "_internal"
BUNDLE = REAPER / "STEMwerk_Save_Support_Bundle.lua"
sys.path.insert(0, str(INTERNAL))

import stemwerk_component_setup as setup  # noqa: E402

LUA = shutil.which("lua")
POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(not LUA, reason="lua is not installed")

SOURCE_FILES = (
    "STEMwerk_Bootstrap_Linux.sh",
    "STEMwerk_Bootstrap_Windows.ps1",
    "STEMwerk_Bootstrap_macOS.sh",
    "_internal/stemwerk_component_setup.py",
    "_internal/stemwerk_components.json",
    "_internal/stemwerk_wheel_cache.py",
    "vendor/stemwerk-core/src/stemwerk_core/devices.py",
)


def lua_string(value):
    return json.dumps(str(value), ensure_ascii=False)


def function_source(name):
    """One top-level Lua function of the Support Bundle, by name."""
    source = BUNDLE.read_text(encoding="utf-8")
    start = source.index(f"local function {name}(")
    return source[start:source.index("\nend\n", start) + 5]


def run_lua(tmp_path, script):
    path = tmp_path / "case.lua"
    path.write_text(script, encoding="utf-8")
    result = subprocess.run([LUA, str(path)], capture_output=True, timeout=300)
    assert result.returncode == 0, (result.stdout + result.stderr).decode("utf-8", "replace")
    return result.stdout.decode("utf-8", "replace")


def shell_stubs(tmp_path, os_name):
    """OS access of the extracted code: a real PowerShell on Windows, known hashes elsewhere."""
    hashes = {name: hashlib.sha256((REAPER / name).read_bytes()).hexdigest() for name in SOURCE_FILES}
    table = ",".join(f"[{lua_string(name)}]={lua_string(value)}" for name, value in hashes.items())
    script = f"local OS={lua_string(os_name)}\n"
    script += "local PATH_SEP = OS == 'Windows' and '\\\\' or '/'\n"
    script += "".join(function_source(name) for name in ("trim", "normalizePath", "joinPath"))
    script += f"local HASHES={{{table}}}\n"
    script += """
local function fileExists(p) local f=io.open(p,'rb'); if f then f:close(); return true end return false end
local function fileSizeBytes(p) local f=io.open(p,'rb'); if not f then return nil end local n=f:seek('end'); f:close(); return n end
local function execCommand(cmd, args)
    local path = tostring(args[#args]):gsub('\\\\', '/')
    for name, hash in pairs(HASHES) do
        if path:sub(-#name) == name then return 0, hash .. '  ' .. path end
    end
    return 1, ''
end
"""
    ps1 = tmp_path / "stub.ps1"
    script += f"""
local function execPowerShell(body)
    local f = assert(io.open({lua_string(ps1.as_posix())}, 'wb'))
    -- A hidden console starts with the system's OEM code page, not with that of this terminal.
    f:write('\\239\\187\\191[Console]::OutputEncoding = [Text.Encoding]::GetEncoding(437)\\n' .. body)
    f:close()
    local pipe = io.popen('powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' ..
        {lua_string(ps1.as_posix())} .. '"', 'r')
    local out = pipe:read('*a')
    local ok = pipe:close()
    return ok and 0 or 1, out
end
"""
    return script


def classifier(tmp_path, os_name):
    source = BUNDLE.read_text(encoding="utf-8")
    start = source.index("local function isValidIsoUtcTimestamp(")
    end = source.index("local function collectCurrentSessionEvidence(", start)
    script = shell_stubs(tmp_path, os_name)
    script += "local PROVISIONING\nlocal INSTALL={scriptsDir=" + lua_string(REAPER.as_posix()) + "}\n"
    return script + source[start:end]


def read_env(path):
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)


def install(tmp_path, monkeypatch, system, machine, backend, components):
    """Run the real Apply transaction; only the bootstrap process and hardware are stand-ins."""
    base, cache = tmp_path / "producer", tmp_path / "models"
    cache.mkdir()
    windows = system == "Windows"
    monkeypatch.setattr(setup, "is_windows", lambda name=None: windows if name is None else name == "Windows")
    monkeypatch.setattr(setup, "asset_status", lambda *_: "ok")
    monkeypatch.setattr(setup, "verify_models", lambda *_: None)
    monkeypatch.setattr(setup, "detected_amd", lambda: [])
    monkeypatch.setattr(setup, "detected_cuda", lambda: [{"name": "NVIDIA", "qualified": True,
                                                          "cuda_qualified": True, "kind": "cuda"}]
                        if backend == "cuda" else [])
    monkeypatch.setattr(setup.device_policy(), "dxgi_dedicated_memory",
                        lambda: [("AMD Radeon RX 9070", 16 * 1024 ** 3)])
    monkeypatch.setattr(setup, "detected_windows",
                        lambda: [setup.windows_adapter_record("AMD Radeon RX 9070")])
    monkeypatch.setattr(setup, "detected_apple_mps",
                        lambda *a: [{"name": "Apple M1", "kind": "mps", "mps_qualified": True, "qualified": True}])
    # Other platforms' rules for hardware detection stay out of this test.
    monkeypatch.setattr(setup, "is_apple_mps_qualified_adapter", lambda row: row.get("kind") == "mps")
    monkeypatch.setattr(setup, "is_cuda_qualified_adapter", lambda row: row.get("kind") == "cuda")

    probes = {"platform": {"Windows": "windows", "Darwin": "darwin-arm64", "Linux": "linux"}[system]}
    ready = {"cpu": True, backend: True}
    if system == "Darwin":
        probes.update(main=ready, viperx=ready, foxjoy=ready, drum_sources=ready)
        setup.venv_python(base / ".venv").parent.mkdir(parents=True)
        setup.venv_python(base / ".venv").write_bytes(b"")
    monkeypatch.setattr(setup, "runtime_probes", lambda *a, **k: probes)
    monkeypatch.setattr(setup.platform, "system", lambda: system)

    def bootstrap_process(base, cache, mode, target, *, drum_source=None, verify_cpu=False, attempt_id=""):
        (base / "state").mkdir(parents=True, exist_ok=True)
        if mode == "component-main":
            python = setup.venv_python(base / ".venv")
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_bytes(b"")
            probes.update(main=ready, viperx=ready, foxjoy=ready)
            (base / "state/bootstrap.env").write_text(
                f"PROVISIONING_ATTEMPT_ID={attempt_id}\nSTATUS=ok\n", encoding="utf-8")
        elif mode in setup.DRUM_INSTALL_MODES.values():
            python = setup.drum_python(base, target)
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_bytes(b"")
            (python.parent.parent / "pyvenv.cfg").write_text("home = x\n", encoding="ascii")
            probes.setdefault("drum_sources", {})[target] = ready
            prefix = "DRUMSEP_DIRECTML_" if target == "directml" else "DRUMSEP_"
            setup.drum_marker_path(base, target).write_text(
                f"STATUS=ok\n{prefix}MODEL_STATUS=ok\n", encoding="utf-8")
        return "ok" if verify_cpu else None

    monkeypatch.setattr(setup, "_bootstrap_process", bootstrap_process)
    plan = setup.make_plan(components, cache, system, machine)
    # The CUDA DrumSep runtime is optional; asking for it covers its own provisioning mode.
    assert setup.apply_selection(base, cache, plan, system, machine, backend, None, lambda _: None,
                                 drum_runtime="cuda" if backend == "cuda" else "saved") == {}
    return base


CASES = [
    pytest.param("Windows", "AMD64", "directml", ["normal_stems", "drum_separation", "vocals_hq"], "Windows",
                 marks=pytest.mark.skipif(sys.platform != "win32" or not POWERSHELL, reason="Windows paths"),
                 id="windows-directml"),
    pytest.param("Darwin", "arm64", "mps", ["normal_stems", "drum_separation"], "macOS", id="macos-mps"),
    pytest.param("Linux", "x86_64", "cuda", ["normal_stems", "drum_separation"], "Linux", id="linux-cuda"),
]


@pytest.mark.parametrize("system,machine,backend,components,lua_os", CASES)
def test_receipts_of_a_healthy_installation_are_not_reported_as_broken(
        tmp_path, monkeypatch, system, machine, backend, components, lua_os):
    base = install(tmp_path, monkeypatch, system, machine, backend, components)
    state = read_env(base / "state/bootstrap.env") if (base / "state/bootstrap.env").exists() else {}
    script = classifier(tmp_path, lua_os)
    script += "local base=" + lua_string(base) + "\n"
    script += "local state={" + ",".join(f"[{lua_string(k)}]={lua_string(v)}" for k, v in state.items()) + "}\n"
    script += "local context=PROVISIONING.context(base)\n"
    if lua_os != "Windows":
        script += "context.safeFile=function() return true end\n"
    for component in components:
        script += (f"io.write({lua_string(component)}, '=', classifyProvisioningAttempt(base,'',state,"
                   f"{lua_string(component)},context).status, '\\n')\n")
    verdicts = dict(line.split("=", 1) for line in run_lua(tmp_path, script).split())
    assert verdicts == dict.fromkeys(components, "provisioned_not_inference_verified")


@pytest.mark.skipif(sys.platform != "win32" or not POWERSHELL, reason="Windows paths")
def test_receipt_paths_under_a_non_ascii_user_name_are_accepted(tmp_path):
    folder = tmp_path / "Jörg [x]"
    folder.mkdir()
    receipt = folder / "attempt.env"
    receipt.write_text("SCHEMA=1\n", encoding="ascii")
    source = BUNDLE.read_text(encoding="utf-8")
    start = source.index("function PROVISIONING.safeFile(")
    script = shell_stubs(tmp_path, "Windows") + "local PROVISIONING={}\n"
    script += source[start:source.index("\nend\n", start) + 5]
    script += f"io.write(tostring(PROVISIONING.safeFile({lua_string(receipt)})))\n"
    assert run_lua(tmp_path, script) == "true"


def sanitize(tmp_path, text):
    source = BUNDLE.read_text(encoding="utf-8")
    block = source[source.index("local MEDIA_PATH_EXTENSIONS"):source.index("local function humanBytes(")]
    script = function_source("trim") + function_source("basename") + block
    script += "io.write(sanitizeTextContent(io.open(%s,'rb'):read('*a')))\n" % lua_string((tmp_path / "in.txt").as_posix())
    (tmp_path / "in.txt").write_bytes(text.encode("utf-8"))
    # lua.exe writes its text stream with Windows line ends.
    return run_lua(tmp_path, script).replace("\r\n", "\n")


# The project folder carries everything that used to slip through: spaces, an apostrophe and brackets.
SONG = "My Song's (final) [v2]"
PATHS = {
    "windows": "D:\\Client Work\\" + SONG + "\\Media\\Lead take 1.wav",
    "windows-slash": "D:/Client Work/" + SONG + "/Media/Lead take 1.wav",
    "unc": "\\\\nas\\Client Work\\" + SONG + "\\Lead take.flac",
    "linux": "/mnt/Client Work/" + SONG + "/Lead take.wav",
    "linux-home": "/home/jane/Client Work/" + SONG + "/Lead take.MP3",
    "macos": "/Volumes/Client Work/" + SONG + "/Lead take.aif",
}
LINES = {
    "quoted": '[2026-12-25 10:00:00] CMD: LAUNCH: run -u "{}" --model htdemucs',
    "unquoted": "[2026-12-25 10:00:00] CMD: stem_import_failed {} permission denied",
    "key-value": "source_file={}",
    "end-of-line": "could not open {}",
    "peaks": "peak file {}.reapeaks is stale",
    "ffmpeg-log": "see {}.ffmpeg.log",
}


@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("path", PATHS)
def test_the_whole_media_path_is_hidden(tmp_path, path, line):
    result = sanitize(tmp_path, LINES[line].format(PATHS[path]) + "\nnext line\n")
    for private in ("Client", "Song", "final", "v2", "Lead", "take", "nas", "jane", "Media\\", "Media/"):
        assert private not in result, result
    assert "[MEDIA_FILE]" in result or "[TEMP_AUDIO_FILE]" in result, result
    assert result.endswith("\nnext line\n")
    before, after = LINES[line].split("{}")
    assert result.startswith(before), result
    assert after.split(".")[0] in result or not after.startswith(" "), result


@pytest.mark.parametrize("path", [
    "D:\\Client Work\\" + SONG + "\\" + SONG + ".rpp",
    "/home/jane/Client Work/" + SONG + "/" + SONG + ".RPP",
    "\\\\nas\\Client Work\\" + SONG + ".rpp-bak",
])
def test_the_whole_project_file_path_is_hidden(tmp_path, path):
    result = sanitize(tmp_path, f"saved {path} now\n")
    assert result == "saved [PROJECT_FILE] now\n", result


def test_python_repr_paths_are_hidden(tmp_path):
    result = sanitize(tmp_path, "FileNotFoundError: 'D:\\\\Client Work\\\\Song\\\\a b.mp3'\n")
    assert result == "FileNotFoundError: '[MEDIA_FILE]'\n", result


def test_neighbouring_paths_of_a_command_line_stay_readable(tmp_path):
    command = ("CMD: LAUNCH: /opt/stem env/bin/python -u /opt/STEMwerk/scripts/audio_separator_process.py "
               "/tmp/STEMwerk_abc/input.wav /tmp/STEMwerk_abc/track_1 --model htdemucs --device cpu\n")
    result = sanitize(tmp_path, command)
    assert "/opt/STEMwerk/scripts/audio_separator_process.py [TEMP_AUDIO_FILE]" in result, result
    assert "[STEMWERK_TEMP_DIR]/track_1 --model htdemucs --device cpu" in result, result


def test_text_that_is_not_a_path_is_left_alone(tmp_path):
    text = "Writing 44.1 kHz stems to drums.wav and bass.wav\nstereo/mono mix.wav\nRC: 0\n"
    assert sanitize(tmp_path, text) == text
