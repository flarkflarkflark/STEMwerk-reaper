#!/usr/bin/env python3
"""STEMwerk optional model provisioning (P3a): download, verify, quarantine.

Stdlib-only. One implementation for every platform: the installers and Setup
only ask the consent question and launch this tool; they never download or
hash anything themselves. Metadata (URLs, exact size, SHA-256, UVR MD5) comes
from ``stemwerk_model_catalog.py`` and only models flagged ``optional`` there
can be installed.

This module is NEVER imported or launched by the processing path. Processing
must not download anything; as a second line of defence ``install`` refuses
whenever ``STEMWERK_PROCESSING_MAY_DOWNLOAD`` is ``no``/``0``/``false`` (every
processing launch exports ``no``). The tool never prompts: consent is given by
the caller's UI as ``--consent <logical_id>``.

Command line (``stemwerk_model_provision.py <mode> ...``)::

    list                                   optional models and their metadata
    status [--model ID]                    state of one/all optional models
    verify --model ID                      full verification, exit code = state
    install --model ID --consent ID        download + verify + install
            [--attempts N] [--timeout SECONDS]

The models directory is not an argument on purpose: it is resolved exactly as
Python processing resolves it (``AUDIO_SEPARATOR_MODEL_DIR``, else the OS
default; ``stemwerk_model_catalog.resolve_models_dir``), so "installed" and
"processed from" cannot differ.

Output: one JSON object per line on stdout (ASCII only); the LAST line is
always ``{"event": "result", "status": ..., "exit_code": ...}`` (the one
exception is ``-h``/``--help``, which prints argparse's plain-text help and
exits 0). ``progress`` events are throttled to 5% steps, so at most 21 per
download attempt. Human diagnostics go to stderr and never contain paths.

Exit codes (stable; the status string in the result line is the same
information)::

     0  installed                 install: new files downloaded and verified;
                                  verify: model present and valid
     1  error                     unexpected failure / incomplete catalog entry
                                  (including a non-https download URL, refused
                                  before anything is touched) / a redirect away
                                  from https (``insecure_redirect``, not retried)
     2  usage_error               bad command line
     3  unknown_model             unknown id, or model not flagged ``optional``
    10  already_installed         install: valid files already present, nothing
                                  downloaded, nothing changed
    11  not_installed             verify: file(s) missing
    12  invalid                   verify: present but fails verification
    20  declined_no_consent       install without ``--consent <that model id>``
    21  blocked_processing_context  STEMWERK_PROCESSING_MAY_DOWNLOAD is no/0/false
    30  network_error             connection/HTTP/timeout/truncated (with or
                                  without a Content-Length), retries used
    31  verification_failed       downloaded bytes failed size/SHA-256/UVR MD5
    32  quarantined               an invalid existing file was moved aside and the
                                  replacement did NOT complete (see ``cause``)
    33  insufficient_space        free space < 1.25 x bytes still to download
    34  io_error                  filesystem error (permissions, disk, rename)
   130  interrupted               Ctrl-C (the ``.part`` file is cleaned up)

A successful install that had to quarantine an invalid file first exits 0 and
lists the moved file under ``quarantined``. Callers treat every non-zero code
as non-fatal for the surrounding installation.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import http.client
import importlib.util
import json
import os
import re
import shutil
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Mapping, Optional

STATUS_EXIT: Dict[str, int] = {
    "installed": 0,
    "ok": 0,
    "error": 1,
    "usage_error": 2,
    "unknown_model": 3,
    "already_installed": 10,
    "not_installed": 11,
    "invalid": 12,
    "declined_no_consent": 20,
    "blocked_processing_context": 21,
    "network_error": 30,
    "verification_failed": 31,
    "quarantined": 32,
    "insufficient_space": 33,
    "io_error": 34,
    "interrupted": 130,
}

PROCESSING_ENV = "STEMWERK_PROCESSING_MAY_DOWNLOAD"
MODELS_DIR_ENV = "AUDIO_SEPARATOR_MODEL_DIR"
CHUNK_BYTES = 1024 * 1024
DEFAULT_ATTEMPTS = 3
DEFAULT_TIMEOUT = 15.0
DEFAULT_BACKOFF = (1.0, 3.0)
SPACE_FACTOR = 1.25
KNOWN_VERIFICATION = ("size", "sha256", "uvr_md5")
_USER_AGENT = "STEMwerk-model-provision/1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------
# Catalog access
# ---------------------------------------------------------------------------

def load_catalog() -> Any:
    """Load the sibling ``stemwerk_model_catalog.py`` by file path."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stemwerk_model_catalog.py")
    spec = importlib.util.spec_from_file_location("stemwerk_model_catalog_provision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------

def processing_downloads_disabled(env: Mapping[str, str]) -> bool:
    """Same rule as the processing core: 'no' / '0' / 'false' (any case)."""
    return str(env.get(PROCESSING_ENV, "")).strip().lower() in {"0", "false", "no"}


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _model_problems(catalog: Any, model: Dict) -> List[str]:
    """Reasons this catalog entry cannot be provisioned safely (empty = fine)."""
    problems: List[str] = []
    assets = model.get("assets") or []
    if not assets:
        problems.append("no_assets")
    names = [a.get("file") for a in assets]
    if model.get("primary_asset") not in names:
        problems.append("primary_asset_not_in_assets")
    for asset in assets:
        name = asset.get("file")
        if not name or os.path.basename(str(name)) != name or name in (".", ".."):
            problems.append("bad_asset_filename")
            continue
        if not isinstance(asset.get("size"), int) or asset["size"] <= 0:
            problems.append("%s.size" % name)
        if not _SHA256_RE.match(str(asset.get("sha256") or "")):
            problems.append("%s.sha256" % name)
        if not catalog.model_urls(asset):
            problems.append("%s.urls" % name)
    verification = model.get("verification")
    if not isinstance(verification, list) or not verification:
        problems.append("verification")
    else:
        for token in verification:
            if token not in KNOWN_VERIFICATION:
                problems.append("verification.%s" % token)
        if "uvr_md5" in verification:
            spec = catalog.MDX_LOCAL_MODEL_SPECS.get(model.get("logical_id"))
            if not spec or not spec.get("md5"):
                problems.append("uvr_md5")
    return problems


def _url_problems(catalog: Any, model: Dict, allow_http: bool) -> List[str]:
    """Download sources that may not be used. Checked by ``install`` before any
    file is touched, so a refusal that needs no download never follows a quarantine."""
    problems: List[str] = []
    allowed = ("https", "http") if allow_http else ("https",)
    for asset in model.get("assets") or []:
        for url in catalog.model_urls(asset):
            scheme = url.split(":", 1)[0].lower() if ":" in url else ""
            if scheme not in allowed:
                problems.append("%s.insecure_url" % asset.get("file"))
                break
    return problems


def _expected_md5(catalog: Any, model: Dict, asset: Dict) -> Optional[str]:
    if "uvr_md5" in (model.get("verification") or ()) and asset.get("file") == model.get("primary_asset"):
        return catalog.MDX_LOCAL_MODEL_SPECS[model["logical_id"]]["md5"]
    return None


def verify_file(catalog: Any, model: Dict, asset: Dict, path: str) -> Dict[str, Any]:
    """Check one file against every pin: exact size, SHA-256, UVR MD5.

    Returns ``{"state": "missing"|"ok"|"invalid", "failed": pin, "expected": .., "actual": ..}``.
    Always recomputes from the bytes on disk; never trusts a cached result.
    """
    if not os.path.lexists(path):
        return {"state": "missing"}
    if not os.path.isfile(path):
        return {"state": "invalid", "failed": "not_a_file"}
    try:
        size = os.path.getsize(path)
        if size != asset["size"]:
            return {"state": "invalid", "failed": "size", "expected": asset["size"], "actual": size}
        sha = _sha256_file(path)
        if sha != asset["sha256"]:
            return {"state": "invalid", "failed": "sha256", "expected": asset["sha256"], "actual": sha}
        md5 = _expected_md5(catalog, model, asset)
        if md5 is not None:
            actual = catalog.model_md5(path)
            if actual != md5:
                return {"state": "invalid", "failed": "uvr_md5", "expected": md5, "actual": actual}
    except OSError as exc:
        return {"state": "invalid", "failed": "unreadable", "detail": exc.__class__.__name__}
    return {"state": "ok"}


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------

class DownloadError(Exception):
    """A failed download attempt. ``kind`` is a result status.

    ``detail`` is the full text of the underlying error, for the log."""

    def __init__(self, kind: str, reason: str, retryable: bool = False, detail: str = ""):
        super().__init__("%s: %s" % (kind, reason))
        self.kind = kind
        self.reason = reason
        self.retryable = retryable
        self.detail = detail


def _free_bytes(path: str) -> Optional[int]:
    probe = os.path.abspath(path)
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def _utc_stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def bundled_roots() -> Optional[str]:
    """The list of root certificates that ships with the runtime, or None."""
    for name in ("certifi", "pip._vendor.certifi"):
        try:
            path = importlib.import_module(name).where()
        except Exception:
            continue
        if os.path.isfile(path):
            return path
    return None


def build_ssl_context() -> ssl.SSLContext:
    """Verifying TLS context that trusts the system store and the bundled roots.

    Python on Windows knows only the roots already present in the Windows store,
    and a fresh Windows adds them only when something else asked for them. The
    system store stays for company networks that add their own root."""
    context = ssl.create_default_context()
    bundle = bundled_roots()
    if bundle:
        try:
            context.load_verify_locations(cafile=bundle)
        except (OSError, ssl.SSLError):
            pass
    return context


def build_opener(allow_http: bool = False) -> urllib.request.OpenerDirector:
    """urllib opener that refuses redirects from https to anything but https."""

    class _Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not allow_http and not newurl.lower().startswith("https://"):
                # Deterministic policy refusal: not a network error, never retried.
                raise DownloadError("error", "insecure_redirect", False)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return urllib.request.build_opener(_Redirect, urllib.request.HTTPSHandler(context=build_ssl_context()))


def _download_once(
    url: str,
    part_path: str,
    size: int,
    *,
    opener: urllib.request.OpenerDirector,
    timeout: float,
    on_progress: Callable[[int], None],
) -> None:
    """Stream ``url`` into ``part_path`` (at most size+1 bytes), then fsync.

    Raises DownloadError only for transport/local-IO problems. It does NOT judge
    the bytes: size, SHA-256 and MD5 are enforced by verify_file() afterwards.
    """
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        retry = exc.code in (408, 429) or exc.code >= 500
        exc.close()
        raise DownloadError("network_error", "http_%d" % exc.code, retry, _error_text(exc))
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        reason = _net_reason(exc)
        # Asking again cannot change which certificates this computer trusts.
        raise DownloadError("network_error", reason, reason != "certificate_error", _error_text(exc))
    try:
        declared = response.headers.get("Content-Length")
        declared_len = int(declared) if declared and declared.isdigit() else None
        received = 0
        try:
            out = open(part_path, "wb")
        except OSError as exc:
            raise DownloadError("io_error", "cannot_open_part_%s" % exc.__class__.__name__)
        with out:
            while received <= size:
                try:
                    chunk = response.read(min(CHUNK_BYTES, size + 1 - received))
                except (OSError, http.client.HTTPException) as exc:
                    raise DownloadError("network_error", _net_reason(exc), True, _error_text(exc))
                if not chunk:
                    break
                try:
                    out.write(chunk)
                except OSError as exc:
                    raise DownloadError("io_error", "write_%s" % exc.__class__.__name__)
                received += len(chunk)
                on_progress(received)
            try:
                out.flush()
                os.fsync(out.fileno())
            except OSError as exc:
                raise DownloadError("io_error", "fsync_%s" % exc.__class__.__name__)
        if (declared_len is not None and received < declared_len and received <= size) or (
                declared_len is None and received < size):
            # Interrupted: the server promised more bytes than it delivered, or (no
            # Content-Length: close-delimited body) the stream ended before the pinned
            # size. Transient and retryable; a body that is complete or too long is
            # judged by verify_file().
            raise DownloadError("network_error", "incomplete_read", True)
    finally:
        try:
            response.close()
        except Exception:
            pass


def _error_text(exc: BaseException) -> str:
    inner = exc.reason if type(exc) is urllib.error.URLError else exc
    return "%s: %s" % (inner.__class__.__name__, inner)


def _net_reason(exc: BaseException) -> str:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "certificate_error"
    if isinstance(exc, urllib.error.URLError):
        inner = exc.reason
        if isinstance(inner, ssl.SSLCertVerificationError):
            return "certificate_error"
        if isinstance(inner, socket.timeout):
            return "timeout"
        return "url_error_%s" % inner.__class__.__name__
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(exc, http.client.IncompleteRead):
        return "incomplete_read"
    return "%s" % exc.__class__.__name__


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _quarantine(path: str) -> str:
    """Rename ``path`` to a non-clashing ``<name>.invalid-<UTC stamp>[-n]``."""
    base = "%s.invalid-%s" % (path, _utc_stamp())
    target = base
    counter = 0
    while os.path.lexists(target):
        counter += 1
        target = "%s-%d" % (base, counter)
    os.replace(path, target)
    return target


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def _result(base: Dict[str, Any], status: str, **extra: Any) -> Dict[str, Any]:
    out = dict(base)
    out["event"] = "result"
    out["status"] = status
    out["exit_code"] = STATUS_EXIT[status]
    out.update(extra)
    return out


def _resolve_dir(catalog: Any, env: Mapping[str, str], models_dir: Optional[str]) -> Dict[str, str]:
    if models_dir:
        return {"models_dir": models_dir, "models_dir_source": "argument"}
    source = "env" if env.get(MODELS_DIR_ENV) else "default"
    return {"models_dir": catalog.resolve_models_dir(env=env), "models_dir_source": source}


def _lookup(catalog: Any, model_id: str) -> Optional[Dict]:
    model = catalog.MODEL_CATALOG.get(str(model_id or "").strip())
    if model is None or model.get("optional") is not True:
        return None
    return model


def inspect_model(catalog: Any, model: Dict, models_dir: str) -> List[Dict[str, Any]]:
    rows = []
    for asset in model["assets"]:
        path = os.path.join(models_dir, asset["file"])
        row = {"file": asset["file"], "path": path, "size": asset["size"]}
        row.update(verify_file(catalog, model, asset, path))
        rows.append(row)
    return rows


def _model_state(rows: List[Dict[str, Any]]) -> str:
    if all(r["state"] == "ok" for r in rows):
        return "installed"
    if any(r["state"] == "invalid" for r in rows):
        return "invalid"
    return "not_installed"


def _public_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    keep = ("file", "path", "size", "state", "failed", "expected", "actual", "action")
    return [{k: r[k] for k in keep if k in r} for r in rows]


def check_model(model_id: str, *, mode: str, catalog: Any = None, env: Optional[Mapping[str, str]] = None,
                models_dir: Optional[str] = None) -> Dict[str, Any]:
    """``verify``: exit code reflects the state. Read-only: never changes any file."""
    env = os.environ if env is None else env
    catalog = catalog or load_catalog()
    base = {"mode": mode, "model": model_id}
    model = _lookup(catalog, model_id)
    if model is None:
        return _result(base, "unknown_model", reason="unknown_or_not_optional")
    problems = _model_problems(catalog, model)
    if problems:
        return _result(base, "error", reason="catalog_incomplete", problems=problems)
    where = _resolve_dir(catalog, env, models_dir)
    rows = inspect_model(catalog, model, where["models_dir"])
    state = _model_state(rows)
    return _result(base, state, files=_public_rows(rows), **where)


def install_model(
    model_id: str,
    consent: Optional[str],
    *,
    catalog: Any = None,
    env: Optional[Mapping[str, str]] = None,
    models_dir: Optional[str] = None,
    emit: Optional[Callable[[Dict], None]] = None,
    allow_http: bool = False,
    attempts: int = DEFAULT_ATTEMPTS,
    timeout: float = DEFAULT_TIMEOUT,
    backoff=DEFAULT_BACKOFF,
    sleep: Callable[[float], None] = time.sleep,
    opener: Optional[urllib.request.OpenerDirector] = None,
    approved_downloads: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Install one optional model. Never prompts, never raises for expected failures."""
    env = os.environ if env is None else env
    emit = emit or (lambda event: None)
    base = {"mode": "install", "model": model_id}

    # Guards first: nothing is resolved, created or contacted before they pass.
    if processing_downloads_disabled(env):
        return _result(base, "blocked_processing_context", reason="%s=no" % PROCESSING_ENV)
    if not consent:
        return _result(base, "declined_no_consent", reason="consent_missing")
    if str(consent).strip() != str(model_id).strip():
        return _result(base, "declined_no_consent", reason="consent_mismatch")

    catalog = catalog or load_catalog()
    model = _lookup(catalog, model_id)
    if model is None:
        return _result(base, "unknown_model", reason="unknown_or_not_optional")
    problems = _model_problems(catalog, model) + _url_problems(catalog, model, allow_http)
    if problems:
        return _result(base, "error", reason="catalog_incomplete", problems=problems)

    where = _resolve_dir(catalog, env, models_dir)
    directory = where["models_dir"]
    base.update(where)
    base["display_name"] = model.get("display_name")

    rows = inspect_model(catalog, model, directory)
    if _model_state(rows) == "installed":
        for row in rows:
            row["action"] = "kept"
        return _result(base, "already_installed", files=_public_rows(rows), quarantined=[])

    todo = [(asset, row) for asset, row in zip(model["assets"], rows) if row["state"] != "ok"]
    if approved_downloads is not None and any(
        approved_downloads.get(asset["file"]) != row["state"] for asset, row in todo
    ):
        return _result(base, "declined_no_consent", reason="models_changed", files=_public_rows(rows), quarantined=[])
    needed = sum(asset["size"] for asset, _ in todo)
    free = _free_bytes(directory)
    if free is not None and free < needed * SPACE_FACTOR:
        return _result(base, "insufficient_space", files=_public_rows(rows), quarantined=[],
                       needed_bytes=needed, free_bytes=free, required_factor=SPACE_FACTOR)

    emit({"event": "start", "mode": "install", "model": model_id, "display_name": model.get("display_name"),
          "models_dir": directory, "bytes_to_download": needed})

    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        return _result(base, "io_error", reason="mkdir_%s" % exc.__class__.__name__,
                       files=_public_rows(rows), quarantined=[])

    quarantined: List[Dict[str, str]] = []
    opener = opener or build_opener(allow_http)
    parts: List[str] = []
    committed: List[str] = []

    def finish_failure(status: str, **extra: Any) -> Dict[str, Any]:
        cause = status
        if quarantined:
            status = "quarantined"
        for row in rows:
            row.setdefault("action", "failed" if row["state"] != "ok" else "kept")
        return _result(base, status, cause=cause, files=_public_rows(rows), quarantined=quarantined, **extra)

    try:
        # 1. Move invalid existing files aside (never delete user data).
        for asset, row in todo:
            if row["state"] == "invalid":
                try:
                    target = _quarantine(row["path"])
                except OSError as exc:
                    return finish_failure("io_error", reason="quarantine_%s" % exc.__class__.__name__)
                quarantined.append({"file": asset["file"], "from": row["path"], "to": target})
                row["action"] = "quarantined"
                emit({"event": "quarantined", "file": asset["file"], "from": row["path"], "to": target})

        # 2. Download and fully verify every missing asset into <name>.part.
        for asset, row in todo:
            final = row["path"]
            part = final + ".part"
            parts.append(part)
            failure = _fetch_verified(catalog, model, asset, part, emit, opener, allow_http,
                                      attempts, timeout, backoff, sleep)
            if failure is not None:
                return finish_failure(failure.pop("status"), **failure)

        # 3. All verified: atomic rename of each part (all-or-nothing per model).
        try:
            for asset, row in todo:
                os.replace(row["path"] + ".part", row["path"])
                committed.append(row["path"])
                row["action"] = "downloaded"
        except OSError as exc:
            for path in committed:
                _remove_quietly(path)  # our own just-installed bytes, rolled back
            return finish_failure("io_error", reason="rename_%s" % exc.__class__.__name__)
        _fsync_dir(directory)
        return _result(base, "installed", files=_public_rows(rows), quarantined=quarantined)
    finally:
        for part in parts:
            if os.path.lexists(part):
                _remove_quietly(part)


def _fsync_dir(directory: str) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _fetch_verified(catalog, model, asset, part, emit, opener, allow_http, attempts, timeout, backoff, sleep):
    """Try each URL (``attempts`` tries for transport errors); return None on success
    or ``{"status": .., "reason": .., ...}`` describing the last failure."""
    last: Dict[str, Any] = {"status": "network_error", "reason": "no_url"}
    size = asset["size"]
    tries = max(1, int(attempts))
    for url in catalog.model_urls(asset):
        if not allow_http and not url.lower().startswith("https://"):
            last = {"status": "error", "reason": "insecure_url"}
            continue
        for attempt in range(1, tries + 1):
            emit({"event": "download", "file": asset["file"], "url": url, "attempt": attempt})
            step = [0, time.monotonic()]

            def on_progress(received: int, _asset=asset, _step=step) -> None:
                # Every 5%, and at least once a second while data arrives: the
                # caller shows megabytes and honours a stop request from here.
                pct = min(100, received * 100 // size)
                now = time.monotonic()
                if pct // 5 > _step[0] or now - _step[1] >= 1.0:
                    _step[0], _step[1] = pct // 5, now
                    emit({"event": "progress", "file": _asset["file"], "bytes": received, "total": size})

            try:
                _download_once(url, part, size, opener=opener, timeout=timeout, on_progress=on_progress)
            except DownloadError as exc:
                _remove_quietly(part)
                last = {"status": exc.kind, "reason": exc.reason}
                if exc.detail:
                    last["detail"] = exc.detail
                    print("download failed: %s: %s" % (asset["file"], exc.detail), file=sys.stderr)
                if exc.retryable and attempt < tries:
                    delay = backoff[min(attempt - 1, len(backoff) - 1)] if backoff else 0.0
                    emit({"event": "retry", "file": asset["file"], "attempt": attempt, "reason": exc.reason,
                          "delay": delay})
                    sleep(delay)
                    continue
                break  # next URL
            check = verify_file(catalog, model, asset, part)
            if check["state"] == "ok":
                return None
            _remove_quietly(part)
            last = {"status": "verification_failed", "reason": "%s_mismatch" % check.get("failed"),
                    "failed_pin": check.get("failed"), "expected": check.get("expected"),
                    "actual": check.get("actual"), "file": asset["file"]}
            break  # deterministic: do not retry the same URL, try the next
    return last


def status_models(model_id: Optional[str], *, catalog: Any = None, env: Optional[Mapping[str, str]] = None,
                  models_dir: Optional[str] = None, emit: Optional[Callable[[Dict], None]] = None) -> Dict[str, Any]:
    """Informational overview; one ``model`` event per model, exit 0."""
    env = os.environ if env is None else env
    catalog = catalog or load_catalog()
    emit = emit or (lambda event: None)
    base: Dict[str, Any] = {"mode": "status"}
    ids = [model_id] if model_id else [lid for lid, m in catalog.MODEL_CATALOG.items() if m.get("optional") is True]
    summary = []
    for lid in ids:
        res = check_model(lid, mode="status", catalog=catalog, env=env, models_dir=models_dir)
        if res["status"] in ("unknown_model", "error"):
            return _result(base, res["status"], model=lid, reason=res.get("reason"))
        entry = {"event": "model", "model": lid, "state": res["status"], "files": res["files"],
                 "models_dir": res["models_dir"], "models_dir_source": res["models_dir_source"]}
        emit(entry)
        summary.append({"model": lid, "state": res["status"]})
    return _result(base, "ok", models=summary, **_resolve_dir(catalog, env, models_dir))


def list_models(*, catalog: Any = None, emit: Optional[Callable[[Dict], None]] = None) -> Dict[str, Any]:
    catalog = catalog or load_catalog()
    emit = emit or (lambda event: None)
    models = []
    for lid, model in catalog.MODEL_CATALOG.items():
        if model.get("optional") is not True:
            continue
        info = {
            "event": "model_info", "model": lid, "display_name": model.get("display_name"),
            "credit": model.get("credit"), "default_selected": bool(model.get("default_selected", False)),
            "disk_bytes": sum(a["size"] for a in model["assets"]),
            "sources": sorted({_host(u) for a in model["assets"] for u in catalog.model_urls(a)}),
            "files": [a["file"] for a in model["assets"]],
        }
        emit(info)
        models.append(lid)
    return _result({"mode": "list"}, "ok", models=models)


def _host(url: str) -> str:
    match = re.match(r"^[a-z]+://([^/]+)", url, re.IGNORECASE)
    return match.group(1) if match else url


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # JSON on stdout, exit 2
        raise _UsageError(message)


class _UsageError(Exception):
    pass


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="stemwerk_model_provision.py", add_help=True,
                     description="Install and verify optional STEMwerk models.")
    sub = parser.add_subparsers(dest="mode", parser_class=_Parser)
    sub.add_parser("list", help="optional models and their metadata")
    p_status = sub.add_parser("status", help="state of one or all optional models")
    p_status.add_argument("--model")
    p_verify = sub.add_parser("verify", help="full verification; exit code encodes the state")
    p_verify.add_argument("--model", required=True)
    p_install = sub.add_parser("install", help="download, verify and install (needs --consent)")
    p_install.add_argument("--model", required=True)
    p_install.add_argument("--consent", nargs="?", const="", default=None,
                           help="must equal --model; given by the caller's UI, never prompted here")
    p_install.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS)
    p_install.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    return parser


def main(argv: Optional[List[str]] = None, *, env: Optional[Mapping[str, str]] = None, catalog: Any = None,
         out: Any = None, allow_http: bool = False, sleep: Callable[[float], None] = time.sleep) -> int:
    """CLI entry. ``catalog``/``allow_http``/``sleep`` exist for tests only and are
    not reachable from the command line."""
    out = out or sys.stdout
    env = os.environ if env is None else env

    def emit(event: Dict[str, Any]) -> None:
        out.write(json.dumps(event, sort_keys=True, ensure_ascii=True) + "\n")
        out.flush()

    try:
        args = _build_parser().parse_args(argv)
        if not args.mode:
            raise _UsageError("a mode is required: list, status, verify, install")
    except _UsageError as exc:
        emit(_result({"mode": None}, "usage_error", reason=str(exc)))
        return STATUS_EXIT["usage_error"]
    except SystemExit as exc:  # --help
        return int(exc.code or 0)

    try:
        if args.mode == "list":
            result = list_models(catalog=catalog, emit=emit)
        elif args.mode == "status":
            result = status_models(args.model, catalog=catalog, env=env, emit=emit)
        elif args.mode == "verify":
            result = check_model(args.model, mode="verify", catalog=catalog, env=env)
        else:
            result = install_model(args.model, args.consent, catalog=catalog, env=env, emit=emit,
                                   allow_http=allow_http, attempts=args.attempts, timeout=args.timeout,
                                   sleep=sleep)
    except KeyboardInterrupt:
        result = _result({"mode": args.mode, "model": getattr(args, "model", None)}, "interrupted")
    except Exception as exc:  # last resort: still machine-readable, still non-fatal for callers
        result = _result({"mode": args.mode, "model": getattr(args, "model", None)}, "error",
                         reason="unexpected_%s" % exc.__class__.__name__)
    emit(result)
    sys.stderr.write("stemwerk_model_provision: %s %s -> %s (exit %d)\n" % (
        result.get("mode"), result.get("model") or "", result["status"], result["exit_code"]))
    return int(result["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
