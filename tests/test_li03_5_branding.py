from collections import Counter
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from tests.i18n.test_languages import extract_language_block


ROOT = Path(__file__).resolve().parents[1]
REAPER = ROOT / "scripts/reaper"
LANGUAGES = ROOT / "i18n/languages.lua"
ASSIGNMENT = re.compile(r'^\s*(\w+)\s*=\s*"((?:[^"\\]|\\.)*)"', re.MULTILINE)
FORMAT_SPECIFIER = re.compile(r"%(?:%|[-+ #0]*\d*(?:\.\d+)?[acdiouxXfFeEgGqspA])")


def test_language_copies_are_byte_identical():
    assert LANGUAGES.read_bytes() == (REAPER / "i18n/languages.lua").read_bytes()


def test_language_keys_formats_and_known_duplicates():
    declarations = {
        lang: ASSIGNMENT.findall(extract_language_block(LANGUAGES, lang))
        for lang in ("en", "nl", "de")
    }
    known_duplicates = {
        "en": Counter({"stems": 1}),
        "nl": Counter({"stems": 1, "progress_stage_loading_model": 1, "progress_stage_loading_ai_model": 1}),
        "de": Counter({"stems": 1}),
    }
    reference = dict(declarations["en"])
    for lang, entries in declarations.items():
        counts = Counter(key for key, _ in entries)
        assert Counter({key: count - 1 for key, count in counts.items() if count > 1}) == known_duplicates[lang]
        assert counts.keys() == reference.keys()
        for key, value in entries:
            assert FORMAT_SPECIFIER.findall(value) == FORMAT_SPECIFIER.findall(reference[key]), (lang, key)
    for lang, word in (("nl", "Fase"), ("de", "Stufe")):
        labels = dict(declarations[lang])
        assert labels["progress_stage_label_1_of_2"] == f"{word} 1/2"
        assert labels["progress_stage_label_2_of_2"] == f"{word} 2/2"
        obsolete = r"\bStap " if lang == "nl" else r"\bSchritt "
        assert all(not re.search(obsolete, value) for key, value in labels.items() if key.startswith("progress_stage_"))


def test_cuda_drawing_and_readiness_labels_use_the_dictionary():
    components = (REAPER / "_internal/STEMwerk_Setup_Components.lua").read_text(encoding="utf-8")
    assert "NVIDIA CUDA" not in components
    for key in ("label", "tooltip", "device_tooltip"):
        assert f'tr("components_backend_cuda_{key}")' in components
    for lang in ("en", "nl", "de"):
        labels = dict(ASSIGNMENT.findall(extract_language_block(LANGUAGES, lang)))
        assert labels["components_backend_cuda_label"] == "NVIDIA CUDA"
        assert FORMAT_SPECIFIER.findall(labels["components_backend_cuda_device_tooltip"]) == ["%s", "%s"]
        for key in ("components_legacy_julius_ready", "drumsep_python_optimized",
                    "about_build", "about_build_development", "about_revision"):
            assert labels[key].strip()


def git(repo, *args):
    identity = ["-c", "user.name=Fixture", "-c", "user.email=fixture@invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def generate_build_info(repo, *options, channel=""):
    output = repo.parent / "BUILD_INFO"
    output.unlink(missing_ok=True)
    result = subprocess.run(
        [sys.executable, "-B", repo / "tools/generate_build_info.py", "--output", output, *options],
        cwd=repo.parent, capture_output=True, text=True, env={**os.environ, "STEMWERK_BUILD_CHANNEL": channel},
    )
    if not output.exists():
        return result, None
    content = output.read_text(encoding="utf-8")
    return result, dict(line.split("=", 1) for line in content.splitlines() if not line.startswith("#"))


@pytest.mark.skipif(not shutil.which("git"), reason="git is unavailable")
def test_build_info_names_exactly_the_packaged_commit(tmp_path):
    repo = tmp_path / "repo"
    source = repo / "scripts/reaper/STEMwerk.lua"
    for path in (repo / "tools", source.parent):
        path.mkdir(parents=True)
    shutil.copyfile(ROOT / "tools/generate_build_info.py", repo / "tools/generate_build_info.py")
    shutil.copyfile(ROOT / "VERSION", repo / "VERSION")
    source.write_text("-- packaged\n", encoding="utf-8")
    unnamed = {"display_version": "2.4.0.1", "channel": "development"}

    def assert_unnamed():
        result, fields = generate_build_info(repo)
        assert (result.returncode, fields) == (0, unnamed)
        assert "BUILD_INFO names no revision" in result.stderr
        result, fields = generate_build_info(repo, "--require-commit")
        assert result.returncode != 0 and fields is None
        result, fields = generate_build_info(repo, channel="release")
        assert result.returncode != 0 and fields is None

    # A source archive, also when it is unpacked inside another checkout.
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "outer")
    assert_unnamed()

    git(repo, "init", "-q")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "first")
    (repo / "evidence").mkdir()
    (repo / "evidence/notes.md").write_text("not packaged\n", encoding="utf-8")
    result, fields = generate_build_info(repo, "--require-commit")
    assert result.returncode == 0, result.stderr
    assert fields == {
        **unnamed,
        "source_revision": git(repo, "rev-parse", "HEAD"),
        "candidate_tree": git(repo, "rev-parse", "HEAD^{tree}"),
        "amd_parent": "407853cfad001c8024f2266038183d2572c09043",
        "nvidia_parent": "2c255975452dbb4ad1a9fd26bcc92642b2326bf9",
    }

    result, released = generate_build_info(repo, channel="release")
    assert result.returncode == 0, result.stderr
    assert released == {**fields, "channel": "release"}

    source.write_text("-- edited\n", encoding="utf-8")
    assert_unnamed()
    git(repo, "add", ".")
    assert_unnamed()
    git(repo, "commit", "-q", "-m", "second")
    result, second = generate_build_info(repo)
    assert second["source_revision"] == git(repo, "rev-parse", "HEAD") != fields["source_revision"]
    (source.parent / "untracked.lua").write_text("-- would be packaged\n", encoding="utf-8")
    assert_unnamed()


def test_every_package_build_generates_its_build_info():
    assert not (ROOT / "BUILD_INFO").exists(), "BUILD_INFO is generated into each package and is never committed"
    generator = "generate_build_info.py"
    installer = ROOT / "installer"
    compilers = [path.relative_to(installer).as_posix() for path in (installer / "windows").iterdir()
                 if path.suffix in {".sh", ".ps1"} and "ISCC.exe" in path.read_text(encoding="utf-8")]
    assert len(compilers) == 6
    for script in ("linux/stage_payload.sh", "macos/build_pkg.sh", *compilers):
        assert generator in (installer / script).read_text(encoding="utf-8"), script
    workflow = (ROOT / ".github/workflows/release-installers.yml").read_text(encoding="utf-8")
    channel = "STEMWERK_BUILD_CHANNEL: ${{ github.event.inputs.rc_label == '' && 'release' || 'development' }}"
    assert channel in workflow[:workflow.index("\njobs:")]  # for the jobs of all three systems
    windows_job = workflow[workflow.index("  windows-exe:"):workflow.index("  macos-pkg:")]
    assert windows_job.index(f"{generator} --require-commit") < windows_job.index("& $iscc")
    for script in ("STEMwerk.iss", "STEMwerk_Offline_Patch.iss"):
        text = (installer / "windows" / script).read_text(encoding="utf-8")
        assert 'Source: "payload\\BUILD_INFO"; DestDir: "{app}"' in text


@pytest.mark.parametrize("interpreter", ("lua5.4", "luajit"))
def test_build_info_and_version_from_install_root(tmp_path, interpreter):
    lua = shutil.which(interpreter)
    if lua is None:
        pytest.skip(f"{interpreter} is unavailable")
    shutil.copyfile(ROOT / "VERSION", tmp_path / "VERSION")
    (tmp_path / "BUILD_INFO").write_text(
        "# provenance\ndisplay_version=2.4.0.1\nchannel=development\n"
        + "".join(f"{key}={'a' * 40}\n" for key in ("source_revision", "candidate_tree", "amd_parent", "nvidia_parent")),
        encoding="utf-8",
    )
    (tmp_path / "STEMwerk.lua").write_text("-- @version 2.3.2\n", encoding="utf-8")
    probe = tmp_path / "probe.lua"
    probe.write_text(
        """local paths = dofile(arg[1])
local root = arg[2]
local info = paths.readBuildInfo(root .. "/_internal")
assert(info.channel == "development")
assert(info.display_version == "2.4.0.1")
assert(#info.source_revision == 40 and #info.candidate_tree == 40)
assert(#info.amd_parent == 40 and #info.nvidia_parent == 40)
assert(paths.resolveVersion(root) == "2.4.0.1")
assert(os.remove(root .. "/BUILD_INFO"))
assert(next(paths.readBuildInfo(root)) == nil)
assert(paths.resolveVersion(root) == "2.4.0.1")
assert(os.remove(root .. "/VERSION"))
assert(paths.resolveVersion(root) == "2.3.2")
""",
        encoding="utf-8",
    )
    subprocess.run([lua, probe, REAPER / "_internal/STEMwerk_Path_Helper.lua", tmp_path], check=True)
