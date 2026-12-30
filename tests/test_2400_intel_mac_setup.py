"""Component Setup on an Intel Mac: the same screen as elsewhere, with Stem Split on the CPU only.

RC3 on a MacBook Pro 11,2 (30 December 2026) showed a note about Windows there, never checked
anything and handed over to the old Setup menu.
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts/reaper/_internal"
SETUP_LUA = INTERNAL / "STEMwerk_Setup_Internal.lua"
LUA = shutil.which("lua5.4") or shutil.which("lua")
needs_lua = pytest.mark.skipif(LUA is None or os.name != "posix", reason="needs Lua and a POSIX shell")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(INTERNAL))
import stemwerk_component_setup as setup  # noqa: E402
from test_macos_arm64_component_lifecycle import MacArm64Fixture  # noqa: E402

EMPTY = {"runtime": {}, "models": {}, "remove_components": [], "remove_assets": []}
REAL_PROBES = setup.runtime_probes


class IntelMac(MacArm64Fixture):
    def __init__(self, base, monkeypatch, capsys, *, runtime_ok=True):
        super().__init__(base, monkeypatch, capsys, mps_available=False, runtime_ok=runtime_ok)
        monkeypatch.setattr(setup.platform, "machine", lambda: "x86_64")
        self.probes = {"platform": "darwin-x86_64", "mps_available": False, "main": {"cpu": runtime_ok}}
        # An update from 2.3: a runtime and models, but no record of Component Setup.
        (base / "state/components.json").unlink()

    def run(self, action, *options, selected="normal_stems", backend="cpu"):
        return super().run(action, *options, selected=selected, backend=backend)


def test_an_updated_installation_is_ready_without_changes(tmp_path, monkeypatch, capsys):
    mac = IntelMac(tmp_path / "base", monkeypatch, capsys)
    code, view = mac.run("inspect", selected="", backend="auto")
    assert code == 0 and view["ok"] is True
    assert view["available"] == ["normal_stems"]
    assert view["supported_backends"] == ["cpu"] and view["effective_backend"] == "cpu"
    assert view["hardware"] == []
    assert view["readiness"]["normal_stems"]["cpu"] == "ready"
    assert view["operations"] == EMPTY and view["verify_only"] is False

    code, plan = mac.run("plan")
    code, applied = mac.run("apply", "--consent", "--plan-id", plan["plan_id"])
    assert code == 0 and applied["errors"] == {}
    state = setup.load_state(mac.base, mac.cache, "Darwin", "x86_64")
    assert state["selected"] == ["normal_stems"] and state["backend"] == "cpu"


def test_a_new_installation_uses_the_macos_script(tmp_path, monkeypatch, capsys):
    mac = IntelMac(tmp_path / "base", monkeypatch, capsys, runtime_ok=False)
    mac.probes = {}
    calls = []

    def fake_bootstrap(base, backend, emit):
        calls.append(backend)
        python = base / ".venv/bin/python"
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_bytes(b"fake-python")
        mac.probes = {"platform": "darwin-x86_64", "main": {"cpu": True}}

    monkeypatch.setattr(setup, "bootstrap_macos", fake_bootstrap)
    code, plan = mac.run("plan")
    assert code == 0
    assert plan["readiness"]["normal_stems"]["cpu"] == "not_installed"
    assert plan["operations"]["runtime"] == {
        "normal_stems": {"mode": "macos-bootstrap", "backend": "cpu", "action": "install"}}
    code, applied = mac.run("apply", "--consent", "--plan-id", plan["plan_id"])
    assert code == 0 and applied["errors"] == {} and calls == ["cpu"]
    code, again = mac.run("plan")
    assert again["operations"] == EMPTY and again["readiness"]["normal_stems"]["cpu"] == "ready"


@pytest.mark.parametrize("cid", ["drum_separation", "vocals_hq", "vocal_dereverb"])
def test_the_other_components_stay_refused(tmp_path, monkeypatch, capsys, cid):
    mac = IntelMac(tmp_path / "base", monkeypatch, capsys)
    code, result = mac.run("plan", selected="normal_stems," + cid)
    assert code == 2 and result["ok"] is False


def test_a_graphics_card_with_mps_changes_nothing(tmp_path, monkeypatch):
    both = {"cpu": True, "mps": True}
    found = {"platform": "darwin-arm64", "mps_built": True, "mps_available": True,
             "main": both, "viperx": both, "foxjoy": both, "drum_sources": both}
    monkeypatch.setattr(setup, "run_probe", lambda *a, **k: dict(found))
    monkeypatch.setattr(setup, "_ffmpeg_pair_ready", lambda base: True)
    probes = REAL_PROBES(tmp_path, "Darwin", "x86_64")
    assert probes["main"] == {"cpu": True} and probes["mps_available"] is False
    assert not {"viperx", "foxjoy", "drum_sources"} & set(probes)
    assert setup.detected_hardware("Darwin", "x86_64", probes) == []
    assert REAL_PROBES(tmp_path, "Darwin", "arm64") == found


@pytest.mark.parametrize("state, reason", [
    ("STATUS=missing_ffmpeg\nSTATUS_REASON=ffmpeg_not_found\n", "ffmpeg_missing"),
    ("STATUS=deps_failed\nSTATUS_REASON=macos_version_unsupported\n", "macos_version_unsupported"),
    ("STATUS=deps_failed\nSTATUS_REASON=audio_separator_install_failed\n", "runtime_provision_failed"),
])
def test_what_only_the_user_can_solve_is_named(tmp_path, monkeypatch, state, reason):
    def failed(*args, **kwargs):
        (tmp_path / "state/bootstrap.env").write_text(state, encoding="utf-8")
        return subprocess.CompletedProcess(args, 1, "", "")

    monkeypatch.setattr(setup.subprocess, "run", failed)
    with pytest.raises(ValueError, match="^" + reason + "$"):
        setup.bootstrap_macos(tmp_path, "cpu", lambda event: None)


HOST = """
STEMWERK_SETUP_HEADLESS_TEST = true
MAC_ARCH = "{arch}"
reaper = {{ GetOS = function() return "{os}" end, GetExtState = function() return "" end,
    SetExtState = function() end, HasExtState = function() return false end, DeleteExtState = function() end,
    ShowConsoleMsg = function() end, ShowMessageBox = function() return 0 end, defer = function() end,
    GetResourcePath = function() return "/tmp" end, get_action_context = function() return "", "" end }}
gfx = {{ init = function() end, mouse_wheel = 0, mouse_cap = 0, w = 1000, h = 700 }}
assert(loadfile("{setup}"))()
local real, opened = dofile, nil
dofile = function(path)
    if path:find("STEMwerk_Setup_Components.lua", 1, true) then
        return {{ open = function(ctx) opened = ctx end }}
    end
    return real(path)
end
local menu, install = 0, {{}}
startExistingRuntimeSetupMenu = function() menu = menu + 1 end
startLinuxSetup = function(_, _, mode) install[#install + 1] = mode end
local base = "{base}"
startModularComponentSetup({{ base = base, runtimeState = base .. "/state", runtimeLogs = base .. "/logs",
    venvPython = base .. "/.venv/bin/python" }}, "x.py")
print(tostring(opened.canApply), tostring(opened.platformNote))
local shown = {{}}
for _, id in ipairs({{"normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb"}}) do
    if opened.allowed({{ id = id, required = id == "normal_stems" }}) then shown[#shown + 1] = id end
end
print(table.concat(shown, ","))
opened.legacy()
print(menu, table.concat(install, ","))
print(opened.reason("ffmpeg_missing"))
"""


def host(tmp_path, *, arch, python, tools, system_os="OSX64"):
    """What the REAPER side hands to the screen. The commands of the Mac are stand-ins on PATH."""
    base = tmp_path / "Application Support" / "STEMwerk"
    (base / "state").mkdir(parents=True)
    (base / "python/bin").mkdir(parents=True)
    venv = base / ".venv/bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\n")
    if python:
        managed = base / "python/bin/python3"
        managed.write_text("#!/bin/sh\n")
        managed.chmod(0o755)
    commands = tmp_path / "bin"
    commands.mkdir()
    select = commands / "xcode-select"
    select.write_text(f"#!/bin/sh\nexit {0 if tools else 2}\n")
    select.chmod(0o755)
    script = tmp_path / "host.lua"
    script.write_text(HOST.format(arch=arch, os=system_os, setup=SETUP_LUA, base=base), encoding="utf-8")
    done = subprocess.run([LUA, str(script)], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PATH": f"{commands}:/usr/bin:/bin"})
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.splitlines()


@needs_lua
def test_the_screen_works_by_itself_and_the_old_menu_is_gone(tmp_path):
    lines = host(tmp_path, arch="x86_64", python=True, tools=False)
    assert lines[0].split() == ["true", "components_mac_first_install"]
    assert lines[1] == "normal_stems"
    # A runtime is present here; RC3 opened the old menu in that case.
    assert lines[2].split() == ["0", "repair"]
    assert "FFmpeg" in lines[3] and "brew install ffmpeg" in lines[3]


@needs_lua
@pytest.mark.skipif(not Path("/usr/bin/python3").exists(), reason="needs the system Python path")
@pytest.mark.parametrize("tools, ready", [(True, "true"), (False, "false")])
@pytest.mark.parametrize("arch", ["x86_64", "arm64"])
def test_a_mac_without_python_still_installs(tmp_path, arch, tools, ready):
    """Without Apple's tools /usr/bin/python3 only offers to download them, so the shell script starts instead."""
    lines = host(tmp_path, arch=arch, python=False, tools=tools)
    assert lines[0].split()[0] == ready
    if not tools:
        assert lines[1] == "normal_stems"  # the others can be added as soon as there is a Python
    assert lines[2].split() == ["0", "repair"]


@needs_lua
def test_apple_silicon_keeps_all_components(tmp_path):
    lines = host(tmp_path, arch="arm64", python=True, tools=False, system_os="macOS-arm64")
    assert lines[0].split()[0] == "true"
    assert lines[1] == "normal_stems,drum_separation,vocals_hq,vocal_dereverb"


def test_a_mac_never_reads_about_windows():
    text = (ROOT / "i18n/languages.lua").read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if "components_mac_first_install =" in line]
    assert len(lines) == 3 and not any("Windows" in line for line in lines)


@pytest.mark.parametrize("name", ["stemwerk_component_setup.py", "stemwerk_wheel_cache.py", "stemwerk_model_provision.py",
                                  "stemwerk_drum_identity.py"])
def test_setup_starts_on_the_python_of_apple(name):
    """/usr/bin/python3 is 3.9: a new Mac installation has no other Python when the screen opens.

    RC3 stopped there, also on Apple Silicon: "unsupported operand type(s) for |" in the wheel cache.
    """
    tree = ast.parse((INTERNAL / name).read_text(encoding="utf-8"), feature_version=(3, 9))
    if any(isinstance(node, ast.ImportFrom) and node.module == "__future__" for node in tree.body):
        return
    notes = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments = node.args
            notes += [item.annotation for item in arguments.posonlyargs + arguments.args + arguments.kwonlyargs]
            notes.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            notes.append(node.annotation)
    assert not any(isinstance(part, ast.BitOr) for note in notes if note for part in ast.walk(note))


@needs_lua
def test_the_bundled_package_starts_on_its_own_python(tmp_path):
    """Its Python lay unused while Setup asked for one: a new Apple Silicon Mac could not install."""
    source = SETUP_LUA.read_text(encoding="utf-8")
    launch = re.search(r"local componentLaunch = \[=\[(.*?)\]=\]", source).group(1)
    internal = tmp_path / "Scripts" / "STEMwerk-reaper" / "_internal"
    internal.mkdir(parents=True)
    tool = internal / "stemwerk_component_setup.py"
    tool.write_text("")
    bundled = internal.parent / "_bundled/macos/apple-silicon/python/bin/python3"
    bundled.parent.mkdir(parents=True)
    bundled.write_text('#!/bin/sh\necho bundled "$@"\n')
    bundled.chmod(0o755)
    base = tmp_path / "base"

    def started():
        job = subprocess.run(["/bin/sh", "-c", launch, "sh", str(tool), str(base), "inspect"], check=True,
                             env={**os.environ, "TMPDIR": str(tmp_path)}, capture_output=True, text=True, timeout=10)
        folder = Path(job.stdout.strip())
        for _ in range(200):
            if (folder / "done").is_file():
                break
            time.sleep(0.02)
        return (folder / "events").read_text(encoding="utf-8")

    assert started().startswith("bundled -I -B ")
    own = base / "python/bin/python3"
    own.parent.mkdir(parents=True)
    own.write_text("#!/bin/sh\necho own\n")
    own.chmod(0o755)
    assert started() == "own\n"


def test_setup_names_the_model_download(tmp_path):
    """The screen kept saying "Checking FFmpeg" during 454 MiB of models."""
    script = (ROOT / "scripts/reaper/STEMwerk_Bootstrap_macOS.sh").read_text(encoding="utf-8")
    start = script.index("ensure_core_model_cache() {")
    function = script[start:script.index("\n}\n", start) + 3]
    log = tmp_path / "log"
    body = f"""
LOG_FILE="{log}"; STEP_INDEX=4; STEP_TOTAL=4; FFMPEG=""
log() {{ :; }}
set_progress() {{ echo "$1/$2 $3"; }}
verify_core_model_cache() {{ printf '%s' "$CACHE"; }}
validate_ffmpeg_pair() {{ [ "$FFMPEG_OK" = yes ]; }}
{function}
ensure_core_model_cache /bin/false "{tmp_path}/models" >"{tmp_path}/out" 2>/dev/null; cat "{tmp_path}/out"
"""
    def run(cache, ffmpeg):
        done = subprocess.run(["bash", "-c", body], env={**os.environ, "CACHE": cache, "FFMPEG_OK": ffmpeg}, capture_output=True, text=True)
        return done.stdout.strip()

    assert run("fast=missing", "yes") == "4/4 Downloading models"
    assert run("\nfast=ok\nquality=ok\nsixstem=ok\n", "yes") == ""  # nothing to download
    assert run("fast=missing", "no") == ""  # stopped before the download


@pytest.mark.parametrize("state, selected, action", [
    ("not_installed", True, "install"), ("models_missing", True, "install_models"),
    ("ready", True, "nil"), ("not_installed", False, "nil"),
])
def test_the_confirmation_names_components_whose_models_were_there_already(state, selected, action):
    """With all four selected on a Mac that still had its models, only Stem Split was named."""
    model = ROOT / "scripts/reaper/_internal/STEMwerk_Setup_Model.lua"
    code = f"""local M = dofile("{model}")
local view = {{ state = {{ selected = {{"normal_stems"}}, ambiguous = {{"drum_separation"}} }},
  readiness = {{ drum_separation = {{ mps = "{state}", models_ready = true }} }} }}
local verdict = M.componentVerdict(view, "drum_separation", {str(selected).lower()}, "mps")
assert(verdict.class == "legacy")
print(verdict.action)"""
    done = subprocess.run(["lua", "-e", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == action
