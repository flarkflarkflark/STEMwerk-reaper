"""The one download function of the Windows bootstrap, against a local server.

The functions are taken from the bootstrap and run in PowerShell.
"""

from __future__ import annotations

import hashlib
import http.server
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = ROOT / "scripts/reaper/STEMwerk_Bootstrap_Windows.ps1"
SHELL = shutil.which("powershell") or shutil.which("pwsh")
pytestmark = pytest.mark.skipif(not SHELL, reason="PowerShell is needed")

BODY = b"x" * (2 * 1024 * 1024)

HARNESS = r"""
$ErrorActionPreference = "SilentlyContinue"
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{bootstrap}', [ref]$null, [ref]$null)
foreach ($name in "Test-SetupCancelRequested", "Write-DownloadStatus", "Wait-DownloadTask", "Invoke-StemwerkDownload",
        "GetFfmpegDownloadFailure", "Get-Sha256Hex", "DownloadFfmpegArchive") {{
    $f = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }}, $true)
    Invoke-Expression $f.Extent.Text
}}
function LogLine([string]$m) {{ $m }}
function LogProgress([string]$m) {{ $m }}
function TestFfmpegArchive([string]$path) {{ return $true }}
$env:STEMWERK_CANCEL_FILE = '{cancel}'
$env:STEMWERK_DOWNLOAD_STATUS = '{status}'
$timer = [Diagnostics.Stopwatch]::StartNew()
$output = @(DownloadFfmpegArchive '{url}' '{target}' '{sha256}')
$output
"OK=" + $output[-1]
"SECONDS=" + [int]$timer.Elapsed.TotalSeconds
"""


class _Server:
    def __init__(self, mode: str):
        self.mode, self.requests, self.release = mode, 0, threading.Event()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                owner.requests += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(BODY)))
                self.end_headers()
                if owner.mode == "complete":
                    self.wfile.write(BODY)
                    return
                self.wfile.write(BODY[: len(BODY) // 2])
                self.wfile.flush()
                if owner.mode == "stall":
                    owner.release.wait(60)
                self.close_connection = True

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.handle_error = lambda *args: None
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/ffmpeg.zip" % self.httpd.server_address[1]

    def close(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def _run(tmp_path: Path, server: _Server, during=None, sha256=""):
    folder = tmp_path / "with [brackets] é"
    folder.mkdir()
    target, cancel, status = folder / "ffmpeg.zip", folder / "cancel.flag", folder / "status.env"
    harness = tmp_path / "harness.ps1"
    harness.write_text(
        HARNESS.format(bootstrap=BOOTSTRAP, url=server.url, target=target, cancel=cancel, status=status,
                       sha256=sha256),
        encoding="utf-8-sig",
    )
    if during:
        threading.Thread(target=during, args=(status, cancel), daemon=True).start()
    result = subprocess.run(
        [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
        check=True, capture_output=True, text=True, errors="replace", timeout=120,
    )
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return folder, values, result.stdout


def test_a_download_arrives_whole_in_a_path_with_brackets_and_accents(tmp_path):
    server = _Server("complete")
    try:
        folder, values, _ = _run(tmp_path, server)
    finally:
        server.close()
    assert values["OK"] == "True"
    assert (folder / "ffmpeg.zip").read_bytes() == BODY
    assert sorted(p.name for p in folder.iterdir()) == ["ffmpeg.zip"]


def test_cancel_stops_a_download_at_once_and_leaves_nothing(tmp_path):
    seen = []

    def cancel_after_first_status(status: Path, cancel: Path):
        deadline = time.time() + 60
        while time.time() < deadline:
            if status.exists():
                seen.append(status.read_text(encoding="utf-8", errors="replace"))
                time.sleep(0.5)
                cancel.write_text("cancel", encoding="ascii")
                return
            time.sleep(0.05)

    server = _Server("stall")
    try:
        folder, values, output = _run(tmp_path, server, cancel_after_first_status)
    finally:
        server.close()
    assert seen and "FILE=ffmpeg.zip" in seen[0] and "TOTAL=%d" % len(BODY) in seen[0]
    assert values["OK"] == "False" and "FFMPEG_DOWNLOAD_STATUS=cancelled" in output
    assert server.requests == 1
    assert int(values["SECONDS"]) < 30
    assert sorted(p.name for p in folder.iterdir()) == ["cancel.flag"]


def test_a_short_download_is_retried_three_times_and_leaves_nothing(tmp_path):
    server = _Server("short")
    try:
        folder, values, _ = _run(tmp_path, server)
    finally:
        server.close()
    assert values["OK"] == "False"
    assert server.requests == 3
    assert list(folder.iterdir()) == []


def test_only_the_pinned_file_is_accepted(tmp_path):
    server = _Server("complete")
    try:
        folder, values, _ = _run(tmp_path, server, sha256=hashlib.sha256(BODY).hexdigest())
        assert values["OK"] == "True" and (folder / "ffmpeg.zip").read_bytes() == BODY
        other = tmp_path / "other"
        other.mkdir()
        folder, values, output = _run(other, server, sha256="0" * 64)
    finally:
        server.close()
    assert values["OK"] == "False" and "FFMPEG_DOWNLOAD_FAILURE_CLASS=checksum_mismatch" in output
    assert list(folder.iterdir()) == []


FALLBACK = r"""
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{bootstrap}', [ref]$null, [ref]$null)
$f = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "InstallFfmpegDirect" }}, $true)
Invoke-Expression $f.Extent.Text
function LogLine {{ }}
function LogProgress {{ }}
function LogStatusDetail {{ }}
function Join-NormalizedWindowsPath($a, $b) {{ '{missing}' }}
function Test-SetupCancelRequested {{ return ${cancelled} }}
function DownloadFfmpegArchive($Url, $Target, $Sha256) {{ [Console]::WriteLine("TRY " + $Url + " " + $Sha256); return $false }}
$bundledRuntimeMode = $false
$ffmpegArchiveUrl = "first"; $ffmpegArchiveSha256 = "pin"; $ffmpegFallbackUrl = "second"
InstallFfmpegDirect
"""


@pytest.mark.parametrize("cancelled,tried", [
    ("false", ["TRY first pin", "TRY second "]),
    # Cancel must not start another download.
    ("true", ["TRY first pin"]),
])
def test_the_second_address_is_tried_only_when_the_first_fails(tmp_path, cancelled, tried):
    harness = tmp_path / "fallback.ps1"
    harness.write_text(FALLBACK.format(bootstrap=BOOTSTRAP, missing=tmp_path / "none", cancelled=cancelled),
                       encoding="utf-8-sig")
    result = subprocess.run([SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                            check=True, capture_output=True, text=True, errors="replace", timeout=120)
    assert [line for line in result.stdout.splitlines() if line.startswith("TRY")] == tried
