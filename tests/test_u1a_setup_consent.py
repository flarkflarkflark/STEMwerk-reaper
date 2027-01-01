"""U1a: In-window Setup consent dialogs, F4 lifecycle, and cleanup consent tests."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
HARNESS = ROOT / "tests" / "support" / "run_u1a_setup_consent_headless.lua"
EXECPROC = ROOT / "tests" / "support" / "execprocess_model.py"

_DEAD = "http://127.0.0.1:1"
DEAD_PROXY_ENV = {
    "HTTPS_PROXY": _DEAD,
    "https_proxy": _DEAD,
    "HTTP_PROXY": _DEAD,
    "http_proxy": _DEAD,
    "ALL_PROXY": _DEAD,
    "all_proxy": _DEAD,
    "NO_PROXY": "127.0.0.1,localhost",
    "no_proxy": "127.0.0.1,localhost",
}

LUAS = [pytest.param(path, id=name) for name in ("lua", "luajit") if (path := shutil.which(name))]
needs_lua = pytest.mark.skipif(not LUAS, reason="no Lua interpreter available")

EXPECTED_MARKERS = [
    "PASS u1a-01-opening-consent-keeps-gfx-window",
    "PASS u1a-02-underlying-menu-disabled-while-modal-active",
    "PASS u1a-03-default-focus-is-no-or-cancel",
    "PASS u1a-04-enter-with-default-focus-declines",
    "PASS u1a-05-explicit-focus-change-followed-by-enter-accepts",
    "PASS u1a-06-escape-declines",
    "PASS u1a-07-mouse-yes-and-no-single-outcome",
    "PASS u1a-08-held-mouse-and-held-key-cannot-retrigger",
    "PASS u1a-09-window-close-never-confirms",
    "PASS u1a-10-modal-dismissal-restores-menu-navigation",
    "PASS u1a-11-repeated-defers-cannot-dispatch-twice",
    "PASS u1a-12-long-localized-text-fits-layout-en-nl-de",
    "PASS u1a-13-f4-optional-model-accept-lifecycle",
    "PASS u1a-14-f4-decline-and-escape-leave-setup-usable",
    "PASS u1a-15-f4-launch-failure-leaves-setup-usable",
    "PASS u1a-16-f4-later-consent-works-after-dismissal",
    "PASS u1a-17-f4-repair-does-not-download-optional-models",
    "PASS u1a-18-cleanup-never-runs-without-explicit-consent",
    "PASS u1a-19-delete-models-and-runtime-retain-h3-safety",
    "PASS u1a-20-h3b-no-leftovers-preserves-baseline",
    "PASS u1a-21-h3b-no-persists-refused-set",
    "PASS u1a-22-h3b-yes-uses-guarded-launcher",
    "PASS u1a-23-h3b-changed-target-set-fails-closed",
    "PASS u1a-24-unsafe-target-and-rejected-override-effective",
    "PASS u1a-25-failed-cleanup-eligible-for-fresh-consent",
    "PASS u1a-26-active-cleanup-cannot-be-relaunched-by-ui",
    "PASS u1a-27-single-terminal-outcome-and-cross-platform-semantics",
    "PASS u1a-28-r1-held-key-and-repeat-safety",
    "PASS u1a-29-r2-single-menu-loop-ownership",
    "PASS u1a-30-r3-deferred-callback-exception-containment",
    "PASS u1a-31-v3-r1-generation-bound-menu-ownership",
    "PASS u1a-32-v3-r2-truthful-cleanup-outcomes",
    "PASS u1a-33-v3-r3-diagnostic-containment-and-lease-ownership",
    "ALL PASS run_u1a_setup_consent_headless",
]


@pytest.fixture(scope="module")
def provisioner_snapshot(tmp_path_factory):
    work = tmp_path_factory.mktemp("u1a-provisioner")
    tool = INTERNAL / "stemwerk_model_provision.py"

    def run_ro(mode: str, models_dir: Path) -> Path:
        out = work / f"{mode}.txt"
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(work),
            "AUDIO_SEPARATOR_MODEL_DIR": str(models_dir),
        }
        env.update(DEAD_PROXY_ENV)
        proc = subprocess.run([sys.executable, "-I", "-B", str(tool), mode], capture_output=True, text=True, timeout=60, env=env)
        assert proc.returncode == 0, proc.stderr
        out.write_text(proc.stdout, encoding="utf-8")
        return out

    missing = work / "missing"
    missing.mkdir()
    return {"list": run_ro("list", missing), "missing": run_ro("status", missing)}


@needs_lua
@pytest.mark.parametrize("lua", LUAS)
def test_u1a_setup_consent_headless(lua, tmp_path, provisioner_snapshot):
    work = tmp_path / "work"
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    cache = tmp_path / "cache"
    for d in (work, home, xdg, cache):
        d.mkdir()
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "XDG_DATA_HOME": str(xdg),
        "XDG_CACHE_HOME": str(cache),
        "U1A_REPO_ROOT": str(ROOT),
        "U1A_TMP": str(work),
        "U1A_EXECPROC": str(EXECPROC),
        "U1A_PYTHON": sys.executable,
        "U1A_LIST_OUT": str(provisioner_snapshot["list"]),
        "U1A_STATUS_MISSING": str(provisioner_snapshot["missing"]),
    }
    env.update(DEAD_PROXY_ENV)
    proc = subprocess.run([lua, str(HARNESS)], cwd=ROOT, capture_output=True, text=True, env=env, timeout=300)
    assert proc.returncode == 0, f"U1a headless suite failed:\n{proc.stdout}\n{proc.stderr}"
    for marker in EXPECTED_MARKERS:
        assert marker in proc.stdout, f"missing marker {marker}:\n{proc.stdout}"


def test_u1a_language_files_stay_byte_identical():
    root_lang = (ROOT / "i18n" / "languages.lua").read_bytes()
    reaper_lang = (ROOT / "scripts" / "reaper" / "i18n" / "languages.lua").read_bytes()
    assert root_lang == reaper_lang
