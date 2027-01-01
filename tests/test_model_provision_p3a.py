"""P3a: shared model-provisioning core (stemwerk_model_provision.py).

No real network: every download test runs against a local HTTP server on
127.0.0.1 and a *test catalog*; the real catalog is only used for its pins and
for the guards that must fire before any I/O.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import os
import random
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "scripts" / "reaper" / "_internal"
PROV_PATH = INTERNAL / "stemwerk_model_provision.py"
CAT_PATH = INTERNAL / "stemwerk_model_catalog.py"
WORKER = ROOT / "scripts" / "reaper" / "audio_separator_process.py"
CORE_SEPARATOR = (ROOT / "scripts" / "reaper" / "vendor" / "stemwerk-core" / "src"
                  / "stemwerk_core" / "separator.py")

MD5_TAIL = 10000 * 1024

# Every subprocess test runs with the proxies pointed at a closed loopback port (urllib honours them),
# so that even a regressed or mutated build cannot reach the internet.
_DEAD = "http://127.0.0.1:1"
DEAD_PROXY_ENV = {"HTTPS_PROXY": _DEAD, "https_proxy": _DEAD, "HTTP_PROXY": _DEAD, "http_proxy": _DEAD,
                  "ALL_PROXY": _DEAD, "all_proxy": _DEAD, "NO_PROXY": "", "no_proxy": ""}


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cat = _load("stemwerk_model_catalog_p3a", CAT_PATH)
prov = _load("stemwerk_model_provision_p3a", PROV_PATH)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ref_uvr_md5(data: bytes) -> str:
    """Independent reference: MD5 over the final 10,000 KiB (whole file if smaller)."""
    return hashlib.md5(data[-MD5_TAIL:]).hexdigest()


GOOD = random.Random(7).randbytes(300_000)
NAME = "Test_Model.onnx"


# ---------------------------------------------------------------------------
# Local HTTP server
# ---------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # silence
        pass

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client deliberately went away (timeout / stopped reading): not a test failure

    def do_GET(self):  # noqa: N802
        server = self.server
        server.hits[self.path] = server.hits.get(self.path, 0) + 1
        route = server.routes.get(self.path)
        if route is None:
            route = {"status": 404}
        if isinstance(route, list):  # one entry per successive hit, last repeats
            route = route[min(server.hits[self.path] - 1, len(route) - 1)]
        if route.get("delay"):
            time.sleep(route["delay"])
        status = route.get("status", 200)
        if route.get("location"):
            self.send_response(302)
            self.send_header("Location", route["location"])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = route.get("body", b"")
        send = route.get("send", len(body))
        framing = route.get("framing")  # None: Content-Length | "close": no length | "chunked"
        if framing in ("close", "chunked"):
            self.send_response(status)
            if framing == "close":
                self.send_header("Connection", "close")
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            data = body[:send]
            if framing == "chunked":
                if data:
                    self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
                if send >= len(body):
                    self.wfile.write(b"0\r\n\r\n")
            else:
                self.wfile.write(data)
            self.wfile.flush()
            self.close_connection = True  # a short body ends by the connection closing
            return
        self.send_response(status)
        self.send_header("Content-Length", str(route.get("cl", len(body))))
        self.end_headers()
        if route.get("probe"):
            half = send // 2
            self.wfile.write(body[:half])
            self.wfile.flush()
            time.sleep(0.25)
            route["probe"]()
            self.wfile.write(body[half:send])
        else:
            self.wfile.write(body[:send])
        self.wfile.flush()
        if send < route.get("cl", len(body)):
            if route.get("reset"):
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            self.close_connection = True


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.daemon_threads = True
    httpd.routes = {}
    httpd.hits = {}
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    httpd.base = "http://127.0.0.1:%d" % httpd.server_address[1]
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def asset(name, data, url, **over):
    entry = {"file": name, "url": url, "urls": [url], "size": len(data), "sha256": sha(data)}
    entry.update(over)
    return entry


def make_catalog(assets, *, md5=None, verification=("size", "sha256", "uvr_md5"), primary=None):
    model = {
        "logical_id": "testmodel", "display_name": "Test Model", "optional": True,
        "default_selected": False, "verification": list(verification), "credit": "test",
        "primary_asset": primary or assets[0]["file"], "assets": assets,
    }
    return SimpleNamespace(
        MODEL_CATALOG={"testmodel": model},
        MDX_LOCAL_MODEL_SPECS={"testmodel": {"md5": md5}} if md5 else {},
        model_md5=cat.model_md5, resolve_models_dir=cat.resolve_models_dir, model_urls=cat.model_urls,
    )


class Env:
    """One test installation: models dir, server, catalog and an install() helper."""

    def __init__(self, tmp_path, server):
        self.dir = tmp_path / "models"
        self.server = server
        self.sleeps = []
        self.events = []
        self.env = {"AUDIO_SEPARATOR_MODEL_DIR": str(self.dir)}

    def url(self, path):
        return self.server.base + path

    def install(self, catalog, consent="testmodel", **kw):
        kw.setdefault("attempts", 3)
        kw.setdefault("timeout", 5.0)
        return prov.install_model("testmodel", consent, catalog=catalog, env=self.env, allow_http=True,
                                  sleep=self.sleeps.append, emit=self.events.append, **kw)

    def files(self):
        return sorted(os.listdir(self.dir)) if self.dir.exists() else []


@pytest.fixture
def env(tmp_path, server):
    return Env(tmp_path, server)


def simple(env, data=GOOD, *, served=None, route=None, **pins):
    """Catalog for one asset whose bytes are `data`, served from /m. `pins` override the asset pins."""
    env.server.routes["/m"] = route if route is not None else {"body": served if served is not None else data}
    md5 = pins.pop("md5", ref_uvr_md5(data))
    return make_catalog([asset(NAME, data, env.url("/m"), **pins)], md5=md5)


# ---------------------------------------------------------------------------
# 1. Real catalog metadata (the pins the maintainer fixed)
# ---------------------------------------------------------------------------

def test_real_dereverb_pins_and_provisioning_metadata():
    model = cat.get_model("dereverb")
    asset_ = model["assets"][0]
    assert asset_["size"] == 66780123
    assert asset_["sha256"] == "233bb5c6aaa365e568659a0a81211746fa881f8f47f82d9e864fce1f7692db80"
    assert cat.MDX_LOCAL_MODEL_SPECS["dereverb"]["md5"] == "cd5b2989ad863f116c855db1dfe24e39"
    assert model["optional"] is True and model["default_selected"] is False
    assert model["verification"] == ["size", "sha256", "uvr_md5"]
    assert model["credit"] == "Ultimate Vocal Remover project; FoxJoy"
    # single pinned URL, exposed as a list for future mirrors; url stays the primary
    assert asset_["urls"] == [asset_["url"]]
    assert cat.model_urls(asset_) == [asset_["url"]]


def test_catalog_completeness_and_vocals_hq_opt_in_metadata():
    # The single completeness check is over the shared registry: the registry source plus the
    # additive catalog. The catalog-owned descriptors must still report complete here.
    report = cat.catalog_completeness()
    source = json.loads((INTERNAL / "stemwerk_core_models.json").read_text(encoding="utf-8"))
    assert set(report) == set(source) | set(cat.MODEL_CATALOG)
    for logical_id in ("vocals_hq", "dereverb"):
        assert report[logical_id] == []
    assert cat.optional_model_ids() == ("dereverb", "vocals_hq")
    model = cat.get_model("vocals_hq")
    assert model["default_selected"] is False
    assert model["verification"] == ["size", "sha256"]
    assert "ViperX" in model["credit"]
    for asset in model["assets"]:
        assert asset["urls"] == cat.model_urls(asset) == [asset["url"]]
    assert cat.model_disk_bytes("vocals_hq") == 639333486
    assert cat.model_disk_bytes("dereverb") == 66780123


def test_vocals_hq_is_downloaded_only_with_consent(env):
    model = cat.get_model("vocals_hq")
    fixtures = (b"mock weights", b"audio: {}")
    pinned_assets = []
    for actual, payload in zip(model["assets"], fixtures):
        name = actual["file"]
        env.server.routes[f"/{name}"] = {"body": payload}
        pinned_assets.append(asset(name, payload, env.url(f"/{name}")))
    catalog = make_catalog(pinned_assets, verification=model["verification"])
    catalog.MODEL_CATALOG = {"vocals_hq": dict(model, assets=pinned_assets)}

    rc, _ = _run_main(env, ["install", "--model", "vocals_hq"], catalog)
    assert rc == 20 and not env.server.hits
    rc, events = _run_main(env, ["install", "--model", "vocals_hq", "--consent", "vocals_hq"], catalog)
    assert rc == 0 and events[-1]["status"] == "installed", events[-1]
    for actual, payload in zip(model["assets"], fixtures):
        assert (env.dir / actual["file"]).read_bytes() == payload
    assert not list(env.dir.glob("*.part"))


def test_catalog_completeness_flags_a_broken_optional_entry(monkeypatch):
    broken = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cat.DEREVERB_MODEL.items()}
    broken["assets"] = [dict(cat.DEREVERB_MODEL["assets"][0], urls=["https://example.invalid/other"])]
    broken.pop("credit")
    broken["verification"] = ["size", "sha256", "uvr_md5"]
    monkeypatch.setitem(cat.MODEL_CATALOG, "dereverb", broken)
    monkeypatch.delitem(cat.MDX_LOCAL_MODEL_SPECS, "dereverb")
    missing = cat.catalog_completeness()["dereverb"]
    assert "credit" in missing and "uvr_md5" in missing and any(m.endswith(".urls[0]") for m in missing)


def test_uvr_md5_is_over_the_final_10000_kib_and_the_existing_implementation_is_reused(tmp_path):
    data = random.Random(11).randbytes(12_000_000)
    path = tmp_path / "big.bin"
    path.write_bytes(data)
    assert len(data) > MD5_TAIL
    tail = hashlib.md5(data[-MD5_TAIL:]).hexdigest()
    assert cat.model_md5(str(path)) == tail != hashlib.md5(data).hexdigest()
    # head bytes are irrelevant, the tail is everything
    path.write_bytes(b"x" * 1000 + data[1000:])
    assert cat.model_md5(str(path)) == tail
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    assert cat.model_md5(str(path)) != tail
    # the provisioner has no MD5 implementation of its own: it calls the catalog's
    tree = ast.parse(PROV_PATH.read_text(encoding="utf-8"))
    md5_calls = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "md5"]
    assert md5_calls == []
    assert "catalog.model_md5" in PROV_PATH.read_text(encoding="utf-8")


def test_provisioner_checks_the_tail_md5_end_to_end(env):
    data = random.Random(12).randbytes(11_000_000)  # > 10,240,000: tail != whole
    catalog = simple(env, data)
    assert catalog.MDX_LOCAL_MODEL_SPECS["testmodel"]["md5"] != hashlib.md5(data).hexdigest()
    result = env.install(catalog)
    assert result["status"] == "installed"
    assert (env.dir / NAME).read_bytes() == data


# ---------------------------------------------------------------------------
# 2. Install: success, idempotence, atomicity
# ---------------------------------------------------------------------------

def test_install_downloads_verifies_and_is_idempotent(env):
    catalog = simple(env)
    first = env.install(catalog)
    assert (first["status"], first["exit_code"]) == ("installed", 0)
    assert (env.dir / NAME).read_bytes() == GOOD
    assert env.files() == [NAME], "no .part or other leftovers"
    assert env.server.hits["/m"] == 1
    mtime = (env.dir / NAME).stat().st_mtime_ns
    second = env.install(catalog)
    assert (second["status"], second["exit_code"]) == ("already_installed", 10)
    assert env.server.hits["/m"] == 1, "a good file must not be downloaded again"
    assert (env.dir / NAME).stat().st_mtime_ns == mtime
    assert second["quarantined"] == []


def test_valid_file_placed_by_hand_is_adopted_without_any_download(env):
    env.dir.mkdir()
    (env.dir / NAME).write_bytes(GOOD)
    result = env.install(simple(env))
    assert result["status"] == "already_installed"
    assert env.server.hits.get("/m", 0) == 0


def test_part_file_is_written_first_and_final_name_never_holds_partial_data(env):
    seen = {}

    def probe():
        seen["listing"] = env.files()

    catalog = simple(env, route={"body": GOOD, "probe": probe})
    assert env.install(catalog)["status"] == "installed"
    assert seen["listing"] == [NAME + ".part"], "mid-download only <name>.part exists; final name absent"


def test_fsync_precedes_the_atomic_rename(env, monkeypatch):
    order = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (order.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (order.append(("replace", os.path.basename(a), os.path.basename(b))),
                                                     real_replace(a, b))[1])
    assert env.install(simple(env))["status"] == "installed"
    rename = order.index(("replace", NAME + ".part", NAME))
    assert "fsync" in order[:rename]


@pytest.mark.parametrize("garbage", ["stale part", ""])
def test_stale_part_from_a_crashed_run_is_replaced(env, garbage):
    env.dir.mkdir()
    (env.dir / (NAME + ".part")).write_text(garbage)
    assert env.install(simple(env))["status"] == "installed"
    assert env.files() == [NAME]


# ---------------------------------------------------------------------------
# 3. Verification pins: each one individually, others true
# ---------------------------------------------------------------------------

def _only_pin_wrong(env, which):
    """Served bytes satisfy the other two pins exactly; only `which` is wrong."""
    data = GOOD
    pins = {}
    md5 = ref_uvr_md5(data)
    if which == "size":
        pins["size"] = len(data) + 5
    elif which == "sha256":
        pins["sha256"] = sha(b"something else")
    elif which == "uvr_md5":
        md5 = ref_uvr_md5(b"something else")
    return simple(env, data, md5=md5, **pins)


@pytest.mark.parametrize("which", ["size", "sha256", "uvr_md5"])
def test_each_single_pin_mismatch_rejects_the_download(env, which):
    catalog = _only_pin_wrong(env, which)
    result = env.install(catalog)
    assert result["status"] == "verification_failed" and result["exit_code"] == 31
    assert result["failed_pin"] == which
    assert result["reason"] == which + "_mismatch"
    assert env.files() == [], "nothing installed, no .part left"
    assert env.server.hits["/m"] == 1, "deterministic failure is not retried"


def test_download_longer_than_the_pinned_size_is_rejected(env):
    catalog = simple(env, GOOD, served=GOOD + b"0123456789", md5=ref_uvr_md5(GOOD))
    result = env.install(catalog)
    assert (result["status"], result["failed_pin"]) == ("verification_failed", "size")
    assert env.files() == []


def test_download_shorter_than_the_pinned_size_but_self_consistent_is_rejected(env):
    catalog = simple(env, GOOD, served=GOOD[:-100], md5=ref_uvr_md5(GOOD))
    result = env.install(catalog)
    assert (result["status"], result["failed_pin"]) == ("verification_failed", "size")
    assert env.files() == []


def test_primary_asset_verification_without_md5_spec_fails_closed(env):
    catalog = make_catalog([asset(NAME, GOOD, env.url("/m"))], md5=None)  # lists uvr_md5 but no spec
    env.server.routes["/m"] = {"body": GOOD}
    result = env.install(catalog)
    assert (result["status"], result["reason"]) == ("error", "catalog_incomplete")
    assert env.server.hits.get("/m", 0) == 0 and not env.dir.exists()


def test_models_without_uvr_md5_in_verification_skip_it(env):
    env.server.routes["/m"] = {"body": GOOD}
    catalog = make_catalog([asset(NAME, GOOD, env.url("/m"))], md5=None, verification=("size", "sha256"))
    assert env.install(catalog)["status"] == "installed"


# ---------------------------------------------------------------------------
# 4. Transport failures
# ---------------------------------------------------------------------------

def test_truncated_download_is_a_network_error_retried_and_cleaned_up(env):
    catalog = simple(env, route={"body": GOOD, "send": len(GOOD) // 2})
    result = env.install(catalog)
    assert (result["status"], result["exit_code"], result["reason"]) == ("network_error", 30, "incomplete_read")
    assert env.server.hits["/m"] == 3
    assert env.sleeps == [1.0, 3.0], "bounded back-off between attempts"
    assert env.files() == []


@pytest.mark.parametrize("framing", ["close", "chunked"])
def test_truncated_body_without_content_length_is_a_retried_network_error(env, framing):
    """Contract: truncation is exit 30 whatever the server framing, never exit 31."""
    catalog = simple(env, route={"body": GOOD, "send": len(GOOD) // 2, "framing": framing})
    result = env.install(catalog)
    assert (result["status"], result["exit_code"], result["reason"]) == ("network_error", 30, "incomplete_read")
    assert env.server.hits["/m"] == 3
    assert env.sleeps == [1.0, 3.0]
    assert env.files() == []


@pytest.mark.parametrize("framing", ["close", "chunked"])
def test_complete_body_without_content_length_installs(env, framing):
    result = env.install(simple(env, route={"body": GOOD, "framing": framing}))
    assert result["status"] == "installed" and env.server.hits["/m"] == 1
    assert (env.dir / NAME).read_bytes() == GOOD


@pytest.mark.parametrize("framing", ["close", "chunked"])
def test_overlong_body_without_content_length_is_still_a_verification_failure(env, framing):
    result = env.install(simple(env, route={"body": GOOD + b"extra", "framing": framing}, md5=ref_uvr_md5(GOOD)))
    assert (result["status"], result["exit_code"], result["failed_pin"]) == ("verification_failed", 31, "size")
    assert env.server.hits["/m"] == 1


def test_truncation_without_content_length_recovers_on_a_later_attempt(env):
    catalog = simple(env, route=[{"body": GOOD, "send": 1000, "framing": "close"}, {"body": GOOD, "framing": "close"}])
    assert env.install(catalog)["status"] == "installed"
    assert env.server.hits["/m"] == 2 and env.files() == [NAME]


def test_connection_reset_mid_stream_is_a_network_error(env):
    catalog = simple(env, route={"body": GOOD, "send": len(GOOD) // 2, "reset": True})
    result = env.install(catalog, attempts=2)
    assert result["status"] == "network_error"
    assert env.server.hits["/m"] == 2
    assert env.files() == []


def test_a_retry_can_recover_from_a_truncated_first_attempt(env):
    catalog = simple(env, route=[{"body": GOOD, "send": 1000}, {"body": GOOD}])
    result = env.install(catalog)
    assert result["status"] == "installed"
    assert env.server.hits["/m"] == 2
    assert [e["event"] for e in env.events if e["event"] == "retry"] == ["retry"]
    assert env.files() == [NAME]


def test_http_404_is_a_network_error_without_retry(env):
    result = env.install(simple(env, route={"status": 404}))
    assert (result["status"], result["reason"]) == ("network_error", "http_404")
    assert env.server.hits["/m"] == 1 and env.sleeps == []
    assert env.files() == []


def test_http_500_is_retried_up_to_the_attempt_limit(env):
    result = env.install(simple(env, route={"status": 500}))
    assert (result["status"], result["reason"]) == ("network_error", "http_500")
    assert env.server.hits["/m"] == 3
    assert env.files() == []


def test_connection_refused_is_a_network_error(env, tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead = probe.getsockname()[1]  # closed again: nothing listens there
    catalog = make_catalog([asset(NAME, GOOD, "http://127.0.0.1:%d/m" % dead)], md5=ref_uvr_md5(GOOD))
    result = env.install(catalog)
    assert (result["status"], result["exit_code"]) == ("network_error", 30)
    assert not any(e for e in env.files())


class _ConnectTimeoutOpener:
    """Raises what urllib raises when the TCP connect itself times out: URLError(socket.timeout)."""

    def __init__(self):
        self.calls = 0

    def open(self, request, timeout=None):
        self.calls += 1
        raise urllib.error.URLError(socket.timeout("timed out"))


def test_connect_timeout_is_a_retried_network_error_with_reason_timeout(env):
    opener = _ConnectTimeoutOpener()
    result = env.install(simple(env), opener=opener)
    assert (result["status"], result["exit_code"], result["reason"]) == ("network_error", 30, "timeout")
    assert opener.calls == 3 and env.sleeps == [1.0, 3.0]
    assert env.server.hits.get("/m", 0) == 0 and env.files() == []


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="relies on Linux loopback SYN-queue behaviour")
def test_a_real_connect_that_never_completes_times_out_quickly(env):
    """Saturate a listener's accept queue so the next connect hangs, then install against it."""
    listener = socket.socket()
    fillers = []
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen(0)
        port = listener.getsockname()[1]
        for _ in range(4):  # fill the accept queue; the last connects may already stall
            filler = socket.socket()
            filler.setblocking(False)
            try:
                filler.connect_ex(("127.0.0.1", port))
            except OSError:
                pass
            fillers.append(filler)
        probe = socket.socket()
        probe.settimeout(0.3)
        try:
            probe.connect(("127.0.0.1", port))
            pytest.skip("this kernel does not stall connects on a full accept queue")
        except socket.timeout:
            pass
        finally:
            probe.close()
        catalog = make_catalog([asset(NAME, GOOD, "http://127.0.0.1:%d/m" % port)], md5=ref_uvr_md5(GOOD))
        started = time.monotonic()
        result = env.install(catalog, attempts=1, timeout=0.4)
        assert time.monotonic() - started < 10
        assert (result["status"], result["exit_code"], result["reason"]) == ("network_error", 30, "timeout")
        assert env.files() == []
    finally:
        for filler in fillers:
            filler.close()
        listener.close()


NETWORK = os.environ.get("STEMWERK_NETWORK_TESTS") == "1"
needs_network = pytest.mark.skipif(not NETWORK, reason="set STEMWERK_NETWORK_TESTS=1 (contacts the real pinned URL)")


@needs_network
def test_network_real_pinned_url_still_reports_the_pinned_size():
    """Opt-in, HEAD only (no body is downloaded): the real catalog URL must still resolve to the pinned size.
    Modelled on tests/test_drumsep_asset_integrity.py; follows redirects through the provisioner's own opener."""
    import urllib.request
    asset_ = cat.get_model("dereverb")["assets"][0]
    request = urllib.request.Request(cat.model_urls(asset_)[0], method="HEAD", headers={"User-Agent": "STEMwerk-model-provision/1"})
    with prov.build_opener(allow_http=False).open(request, timeout=60) as response:
        assert response.status == 200
        assert int(response.headers["Content-Length"]) == asset_["size"] == 66780123


def test_read_timeout_is_a_network_error(env):
    catalog = simple(env, route={"body": GOOD, "delay": 1.5})
    result = env.install(catalog, attempts=1, timeout=0.3)
    assert (result["status"], result["reason"]) == ("network_error", "timeout")
    assert env.files() == []


def test_redirects_are_followed(env):
    env.server.routes["/real"] = {"body": GOOD}
    catalog = simple(env, route={"location": env.url("/real")})
    assert env.install(catalog)["status"] == "installed"
    assert env.server.hits["/real"] == 1


def test_plain_http_is_refused_unless_explicitly_allowed(env):
    catalog = simple(env)
    result = prov.install_model("testmodel", "testmodel", catalog=catalog, env=env.env)  # allow_http default False
    assert (result["status"], result["exit_code"], result["reason"]) == ("error", 1, "catalog_incomplete")
    assert result["problems"] == [NAME + ".insecure_url"]
    assert env.server.hits.get("/m", 0) == 0


def _file_scheme_catalog(env, url):
    return make_catalog([asset(NAME, GOOD, url)], md5=ref_uvr_md5(GOOD))


@pytest.mark.parametrize("state", ["missing", "invalid", "directory"])
def test_a_non_https_catalog_url_is_refused_before_anything_on_disk_changes(env, state):
    """A refusal that needs no download must not follow a filesystem mutation (no quarantine)."""
    if state != "missing":
        env.dir.mkdir()
        if state == "invalid":
            (env.dir / NAME).write_bytes(b"damaged user file")
        else:
            (env.dir / NAME).mkdir()
    before = env.files()
    catalog = simple(env)  # plain-http URL on the local server
    result = prov.install_model("testmodel", "testmodel", catalog=catalog, env=env.env,  # allow_http default False
                                sleep=env.sleeps.append, emit=env.events.append)
    assert (result["status"], result["exit_code"], result["reason"]) == ("error", 1, "catalog_incomplete")
    assert "quarantined" not in result and "cause" not in result
    assert env.files() == before, "nothing was created, renamed or removed"
    if state == "invalid":
        assert (env.dir / NAME).read_bytes() == b"damaged user file"
    assert env.server.hits.get("/m", 0) == 0 and not env.events
    if state == "missing":
        assert not env.dir.exists(), "the models directory was not even created"


@pytest.mark.parametrize("url", ["ftp://example.invalid/m", "file:///etc/hostname", "example.invalid/m", ""])
def test_unusable_url_schemes_are_refused_even_when_http_is_allowed(env, url):
    result = env.install(_file_scheme_catalog(env, url))
    assert (result["status"], result["reason"]) == ("error", "catalog_incomplete")
    assert env.files() == []


def test_one_non_https_mirror_makes_the_whole_entry_fail_closed(env):
    env.server.routes["/good"] = {"body": GOOD}
    entry = asset(NAME, GOOD, "https://example.invalid/good", urls=["https://example.invalid/good", env.url("/good")])
    result = prov.install_model("testmodel", "testmodel", catalog=make_catalog([entry], md5=ref_uvr_md5(GOOD)),
                                env=env.env)
    assert (result["status"], result["reason"]) == ("error", "catalog_incomplete")
    assert env.server.hits == {}


def test_https_urls_pass_the_url_preflight_without_allow_http(env):
    catalog = make_catalog([asset(NAME, GOOD, "HTTPS://example.invalid/m")], md5=ref_uvr_md5(GOOD))
    model = catalog.MODEL_CATALOG["testmodel"]
    assert prov._url_problems(catalog, model, False) == []
    assert prov._url_problems(make_catalog([asset(NAME, GOOD, env.url("/m"))]), model, True) == []


def test_read_only_modes_do_not_care_about_download_urls(env):
    """verify/status look at files on disk only; an http URL must not make them fail."""
    catalog = simple(env)
    assert prov.check_model("testmodel", mode="verify", catalog=catalog, env=env.env)["status"] == "not_installed"


def test_redirect_to_non_https_is_refused_by_default():
    handler = prov.build_opener(allow_http=False).handlers
    redirect = next(h for h in handler if h.__class__.__name__ == "_Redirect")
    import urllib.request
    req = urllib.request.Request("https://example.invalid/a")
    with pytest.raises(prov.DownloadError) as caught:
        redirect.redirect_request(req, None, 302, "Found", {}, "http://example.invalid/b")
    assert (caught.value.kind, caught.value.reason, caught.value.retryable) == ("error", "insecure_redirect", False)


def test_redirect_refusal_end_to_end_has_its_own_reason_and_is_not_retried(env):
    """The opener (as install builds it) refuses the redirect; allow_http only lets the local test URL through."""
    env.server.routes["/real"] = {"body": GOOD}
    catalog = simple(env, route={"location": env.url("/real")})
    result = env.install(catalog, opener=prov.build_opener(allow_http=False))
    assert (result["status"], result["exit_code"], result["reason"]) == ("error", 1, "insecure_redirect")
    assert env.server.hits == {"/m": 1}, "the refused target is never fetched, the refusal is never retried"
    assert env.sleeps == [] and not [e for e in env.events if e["event"] == "retry"]
    assert env.files() == []


def test_mirrors_are_tried_in_order_after_a_failed_source(env):
    env.server.routes["/bad"] = {"status": 404}
    env.server.routes["/good"] = {"body": GOOD}
    entry = asset(NAME, GOOD, env.url("/bad"), urls=[env.url("/bad"), env.url("/good")])
    result = env.install(make_catalog([entry], md5=ref_uvr_md5(GOOD)))
    assert result["status"] == "installed"
    assert env.server.hits == {"/bad": 1, "/good": 1}


# ---------------------------------------------------------------------------
# 5. Consent and processing-context guards (must fire before any I/O)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("consent", [None, "", "dereverb ", "vocals_hq", "yes", "true", "1"])
def test_install_refuses_without_the_exact_consent(env, consent):
    catalog = simple(env)
    result = env.install(catalog, consent=consent)
    assert (result["status"], result["exit_code"]) == ("declined_no_consent", 20)
    assert result["reason"] == ("consent_missing" if not consent else "consent_mismatch")
    assert env.server.hits.get("/m", 0) == 0, "no connection without consent"
    assert not env.dir.exists(), "nothing created without consent"


@pytest.mark.parametrize("value", ["no", "NO", " no ", "0", "false", "False"])
def test_install_is_blocked_in_a_processing_context(env, value):
    catalog = simple(env)
    env.env["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = value
    result = env.install(catalog)  # valid consent, still blocked
    assert (result["status"], result["exit_code"]) == ("blocked_processing_context", 21)
    assert env.server.hits.get("/m", 0) == 0 and not env.dir.exists()


@pytest.mark.parametrize("value", ["yes", "1", "true", "", "anything"])
def test_install_is_allowed_when_the_processing_variable_is_not_a_block_value(env, value):
    env.env["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = value
    assert env.install(simple(env))["status"] == "installed"


def test_processing_block_takes_precedence_over_missing_consent(env):
    env.env["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
    assert env.install(simple(env), consent=None)["status"] == "blocked_processing_context"


def test_read_only_modes_work_in_a_processing_context(env):
    env.dir.mkdir()
    (env.dir / NAME).write_bytes(GOOD)
    env.env["STEMWERK_PROCESSING_MAY_DOWNLOAD"] = "no"
    result = prov.check_model("testmodel", mode="verify", catalog=simple(env), env=env.env)
    assert (result["status"], result["exit_code"]) == ("installed", 0)


def test_non_optional_and_unknown_models_cannot_be_installed(env):
    catalog = simple(env)
    catalog.MODEL_CATALOG["testmodel"]["optional"] = False
    for model in ("testmodel", "nope"):
        result = prov.install_model(model, model, catalog=catalog, env=env.env)
        assert (result["status"], result["exit_code"]) == ("unknown_model", 3)
    assert not env.dir.exists() and not env.server.hits


# ---------------------------------------------------------------------------
# 6. Existing files: adopt, quarantine, never delete
# ---------------------------------------------------------------------------

QUARANTINE_RE = re.compile(r"^%s\.invalid-\d{8}T\d{6}Z(-\d+)?$" % re.escape(NAME))


def test_invalid_existing_file_is_quarantined_then_replaced(env):
    env.dir.mkdir()
    bad = random.Random(3).randbytes(len(GOOD))  # right size, wrong content
    (env.dir / NAME).write_bytes(bad)
    result = env.install(simple(env))
    assert (result["status"], result["exit_code"]) == ("installed", 0)
    assert len(result["quarantined"]) == 1
    moved = Path(result["quarantined"][0]["to"])
    assert QUARANTINE_RE.match(moved.name) and moved.read_bytes() == bad, "preserved byte for byte"
    assert (env.dir / NAME).read_bytes() == GOOD
    assert sorted(env.files()) == sorted([NAME, moved.name])
    assert any(e["event"] == "quarantined" for e in env.events)


def test_failed_replacement_after_quarantine_reports_quarantined_and_keeps_the_old_bytes(env):
    env.dir.mkdir()
    bad = b"damaged"
    (env.dir / NAME).write_bytes(bad)
    result = env.install(simple(env, route={"status": 404}))
    assert (result["status"], result["exit_code"], result["cause"]) == ("quarantined", 32, "network_error")
    assert not (env.dir / NAME).exists(), "nothing under the final name"
    (moved,) = [f for f in env.files() if f != NAME]
    assert QUARANTINE_RE.match(moved) and (env.dir / moved).read_bytes() == bad
    assert result["quarantined"][0]["to"] == str(env.dir / moved)


def test_quarantine_names_never_clash(env, monkeypatch):
    monkeypatch.setattr(prov, "_utc_stamp", lambda: "20260101T000000Z")
    env.dir.mkdir()
    for i in range(3):
        (env.dir / NAME).write_bytes(b"bad %d" % i)
        env.server.routes["/m"] = {"status": 404}
        assert env.install(simple(env, route={"status": 404}))["status"] == "quarantined"
    moved = sorted(f for f in env.files())
    assert moved == [NAME + ".invalid-20260101T000000Z", NAME + ".invalid-20260101T000000Z-1",
                     NAME + ".invalid-20260101T000000Z-2"]
    assert sorted((env.dir / f).read_bytes() for f in moved) == [b"bad 0", b"bad 1", b"bad 2"]


def test_a_directory_in_the_place_of_the_model_is_quarantined_not_deleted(env):
    env.dir.mkdir()
    (env.dir / NAME).mkdir()
    (env.dir / NAME / "keep.txt").write_text("precious")
    result = env.install(simple(env))
    assert result["status"] == "installed"
    moved = Path(result["quarantined"][0]["to"])
    assert (moved / "keep.txt").read_text() == "precious"


def test_verify_reports_invalid_without_touching_the_file(env):
    env.dir.mkdir()
    (env.dir / NAME).write_bytes(b"damaged")
    result = prov.check_model("testmodel", mode="verify", catalog=simple(env), env=env.env)
    assert (result["status"], result["exit_code"]) == ("invalid", 12)
    assert result["files"][0]["failed"] == "size"
    assert env.files() == [NAME] and (env.dir / NAME).read_bytes() == b"damaged"
    assert env.server.hits.get("/m", 0) == 0


def test_verify_missing_and_ok(env):
    catalog = simple(env)
    assert prov.check_model("testmodel", mode="verify", catalog=catalog, env=env.env)["exit_code"] == 11
    env.dir.mkdir()
    (env.dir / NAME).write_bytes(GOOD)
    assert prov.check_model("testmodel", mode="verify", catalog=catalog, env=env.env)["exit_code"] == 0


def test_the_module_has_no_delete_of_user_files():
    """Structural, not textual: the only call that deletes anything is os.remove inside _remove_quietly
    (our own .part temp / our own just-installed bytes); nothing else may delete, ever."""
    tree = ast.parse(PROV_PATH.read_text(encoding="utf-8"))
    deleters = {"remove", "unlink", "rmdir", "removedirs", "rmtree"}
    helper = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_remove_quietly")
    inside = {id(n) for n in ast.walk(helper)}
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr in deleters]
    assert [c for c in calls if id(c) not in inside] == [], "deletion outside _remove_quietly"
    assert len(calls) == 1 and calls[0].func.attr == "remove"


def test_module_docstring_lists_every_exit_code():
    documented = {int(m.group(1)): m.group(2) for m in re.finditer(r"^\s+(\d+)\s+(\w+)\s", prov.__doc__, re.M)}
    assert documented == {code: name for name, code in prov.STATUS_EXIT.items() if name != "ok"}


# ---------------------------------------------------------------------------
# 7. Multi-asset models are all-or-nothing; disk gate; paths
# ---------------------------------------------------------------------------

def _two_asset(env, second_data=b"yaml-bytes" * 50, *, second_pin=None):
    env.server.routes["/a"] = {"body": GOOD}
    env.server.routes["/b"] = {"body": second_data}
    pins = {} if second_pin is None else second_pin
    return make_catalog([
        asset("a.ckpt", GOOD, env.url("/a")),
        asset("b.yaml", second_data, env.url("/b"), **pins),
    ], md5=None, verification=("size", "sha256"))


def test_two_assets_install_together(env):
    assert env.install(_two_asset(env))["status"] == "installed"
    assert env.files() == ["a.ckpt", "b.yaml"]


def test_second_asset_failure_rolls_back_the_whole_model(env):
    result = env.install(_two_asset(env, second_pin={"sha256": sha(b"other")}))
    assert (result["status"], result["failed_pin"]) == ("verification_failed", "sha256")
    assert env.files() == [], "the first, valid asset must not be left installed"


def test_only_the_missing_asset_is_fetched_when_the_other_is_valid(env):
    catalog = _two_asset(env)
    env.dir.mkdir()
    (env.dir / "a.ckpt").write_bytes(GOOD)
    assert env.install(catalog)["status"] == "installed"
    assert env.server.hits.get("/a", 0) == 0 and env.server.hits["/b"] == 1


def test_rename_failure_rolls_back_files_this_run_installed(env, monkeypatch):
    catalog = _two_asset(env)
    real_replace = os.replace

    def flaky(src, dst):
        if os.path.basename(dst) == "b.yaml":
            raise PermissionError("denied")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    result = env.install(catalog)
    assert (result["status"], result["exit_code"]) == ("io_error", 34)
    assert env.files() == []


def test_disk_gate_refuses_before_any_byte_is_fetched(env, monkeypatch):
    needed = len(GOOD)
    monkeypatch.setattr(prov, "_free_bytes", lambda path: int(needed * 1.25) - 1)
    result = env.install(simple(env))
    assert (result["status"], result["exit_code"]) == ("insufficient_space", 33)
    assert env.server.hits.get("/m", 0) == 0 and not env.dir.exists()


def test_disk_gate_passes_at_exactly_one_and_a_quarter(env, monkeypatch):
    monkeypatch.setattr(prov, "_free_bytes", lambda path: int(len(GOOD) * 1.25))
    assert env.install(simple(env))["status"] == "installed"


def test_unwritable_models_dir_is_an_io_error(env, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory")
    env.env["AUDIO_SEPARATOR_MODEL_DIR"] = str(blocker / "models")
    result = env.install(simple(env))
    assert (result["status"], result["exit_code"]) == ("io_error", 34)


def test_non_ascii_models_dir_works_and_stdout_stays_ascii(env, tmp_path):
    env.env["AUDIO_SEPARATOR_MODEL_DIR"] = str(tmp_path / "Mañana models")
    out = io.StringIO()
    rc = prov.main(["install", "--model", "testmodel", "--consent", "testmodel"], env=env.env,
                   catalog=simple(env), out=out, allow_http=True, sleep=lambda s: None)
    assert rc == 0
    text = out.getvalue()
    assert text.isascii() and "\\u00f1" in text
    assert (tmp_path / "Mañana models" / NAME).read_bytes() == GOOD


# ---------------------------------------------------------------------------
# 8. CLI surface and machine-readable output
# ---------------------------------------------------------------------------

def test_exit_code_contract_is_pinned():
    assert prov.STATUS_EXIT == {
        "installed": 0, "ok": 0, "error": 1, "usage_error": 2, "unknown_model": 3,
        "already_installed": 10, "not_installed": 11, "invalid": 12,
        "declined_no_consent": 20, "blocked_processing_context": 21,
        "network_error": 30, "verification_failed": 31, "quarantined": 32,
        "insufficient_space": 33, "io_error": 34, "interrupted": 130,
    }
    required = ["installed", "already_installed", "declined_no_consent", "blocked_processing_context",
                "network_error", "verification_failed", "quarantined"]
    assert len({prov.STATUS_EXIT[s] for s in required}) == len(required)


def _run_main(env, argv, catalog):
    out = io.StringIO()
    rc = prov.main(argv, env=env.env, catalog=catalog, out=out, allow_http=True, sleep=lambda s: None)
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    return rc, lines


def test_cli_install_emits_json_lines_ending_with_the_result_and_exit_code_matches(env):
    rc, lines = _run_main(env, ["install", "--model", "testmodel", "--consent", "testmodel"], simple(env))
    assert rc == 0
    assert lines[-1]["event"] == "result" and lines[-1]["exit_code"] == 0 and lines[-1]["status"] == "installed"
    assert [l["event"] for l in lines][0] == "start"
    assert {"download", "progress"} <= {l["event"] for l in lines}
    progress = [l for l in lines if l["event"] == "progress"]
    assert progress[-1]["bytes"] == progress[-1]["total"] == len(GOOD) and len(progress) <= 21
    rc2, lines2 = _run_main(env, ["install", "--model", "testmodel", "--consent", "testmodel"], simple(env))
    assert (rc2, lines2[-1]["status"]) == (10, "already_installed")


def test_cli_bare_consent_flag_is_a_declined_install_not_a_crash(env):
    rc, lines = _run_main(env, ["install", "--model", "testmodel", "--consent"], simple(env))
    assert (rc, lines[-1]["status"]) == (20, "declined_no_consent")


def test_cli_usage_errors_are_json_with_exit_2(env):
    for argv in ([], ["install"], ["verify"], ["frobnicate"]):
        rc, lines = _run_main(env, argv, simple(env))
        assert rc == 2 and lines[-1]["status"] == "usage_error"


def test_cli_status_overview_and_list(env):
    catalog = simple(env)
    rc, lines = _run_main(env, ["status"], catalog)
    assert rc == 0 and lines[0]["event"] == "model" and lines[0]["state"] == "not_installed"
    assert lines[-1]["models"] == [{"model": "testmodel", "state": "not_installed"}]
    rc, lines = _run_main(env, ["list"], catalog)
    assert rc == 0 and lines[0]["model"] == "testmodel" and lines[0]["disk_bytes"] == len(GOOD)
    assert lines[0]["default_selected"] is False


def test_real_cli_in_a_subprocess_guards_fire_before_any_network(tmp_path):
    models = tmp_path / "m"
    # Safety net: should a guard ever regress, the real catalog's https URL must not leave this machine.
    # urllib honours these proxy variables, and nothing listens on 127.0.0.1:1.
    base_env = dict(DEAD_PROXY_ENV, AUDIO_SEPARATOR_MODEL_DIR=str(models), PATH=os.environ.get("PATH", ""))

    def run(*argv, extra=None):
        proc = subprocess.run([sys.executable, "-I", str(PROV_PATH), *argv], capture_output=True, text=True,
                              env=dict(base_env, **(extra or {})), timeout=60)
        last = json.loads(proc.stdout.strip().splitlines()[-1])
        return proc.returncode, last

    assert run("install", "--model", "dereverb")[0] == 20
    assert run("install", "--model", "dereverb", "--consent", "dereverb",
               extra={"STEMWERK_PROCESSING_MAY_DOWNLOAD": "no"})[0] == 21
    assert run("install", "--model", "dereverb", "--consent", "other")[0] == 20
    rc, last = run("verify", "--model", "dereverb")
    assert (rc, last["status"], last["models_dir"], last["models_dir_source"]) == (11, "not_installed", str(models), "env")
    assert run("install", "--model", "vocals_hq")[0] == 20
    assert run("install", "--model", "vocals_hq", "--consent", "dereverb")[0] == 20
    assert run("install", "--model", "vocals_hq", "--consent", "vocals_hq",
               extra={"STEMWERK_PROCESSING_MAY_DOWNLOAD": "no"})[0] == 21
    assert run("verify", "--model", "vocals_hq")[0] == 11
    assert run("nonsense")[0] == 2
    assert not models.exists(), "none of the refusals created anything"


# ---------------------------------------------------------------------------
# 9. The processing path never reaches the provisioner
# ---------------------------------------------------------------------------

PROCESSING_PATH = (
    [WORKER]
    + sorted((ROOT / "scripts" / "reaper" / "vendor").rglob("*.py"))
    + sorted(p for p in INTERNAL.glob("*.py") if p.name not in {"stemwerk_model_provision.py", "stemwerk_component_setup.py"})
    + [ROOT / "scripts" / "reaper" / "STEMwerk.lua",
       INTERNAL / "STEMwerk_Workflow.lua",
       INTERNAL / "STEMwerk_Dereverb_Workflow.lua",
       INTERNAL / "STEMwerk_Dereverb_Import.lua",
       INTERNAL / "STEMwerk_DrumKit_Workflow.lua"]
)


@pytest.mark.parametrize("path", PROCESSING_PATH, ids=lambda p: str(p.relative_to(ROOT)))
def test_processing_path_never_references_the_provisioner(path):
    assert path.is_file()
    if path != WORKER:
        assert "stemwerk_model_provision" not in path.read_text(encoding="utf-8", errors="replace")
    else:
        assert not re.search(r"\bprovision\.(?:install_model|main|_fetch_verified)\(", path.read_text(encoding="utf-8"))


def test_worker_only_ever_loads_the_catalog_as_an_internal_module():
    source = WORKER.read_text(encoding="utf-8")
    loads = re.findall(r'_load_internal_module\(\s*"[^"]+",\s*"([^"]+)"', source)
    assert loads
    if "stemwerk_model_provision.py" in loads:
        # Plus preflight shares only the existing read-only verification.
        imported = re.findall(r"\bprovision\.(\w+)\(", source)
        assert imported == ["verify_file"]


def _imports_added_by_the_provisioner(tmp_path, *, preload=False, extra_import=""):
    """Third-party top-level modules imported BY the provisioner, as a diff of sys.modules.

    The interpreter's own state is not the module's business: site-packages .pth files execute
    even under -I and may preload anything (sphinxcontrib, ...). So snapshot first, then diff.
    `preload` simulates such a .pth; `extra_import` is code appended after the load (a mutation)."""
    site_dir = tmp_path / "fake-site"
    site_dir.mkdir(exist_ok=True)
    (site_dir / "polluter_from_pth.py").write_text("VALUE = 1\n")
    (site_dir / "polluter.pth").write_text("import polluter_from_pth\n")
    code = (
        "import importlib.util, site, sys\n"
        + ("site.addsitedir(%r)\n" % str(site_dir) if preload else "")
        + "before = set(sys.modules)\n"
        "spec = importlib.util.spec_from_file_location('p', %r)\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); m.load_catalog()\n"
        % str(PROV_PATH)
        + extra_import + "\n"
        "added = {k.split('.')[0] for k in set(sys.modules) - before}\n"
        "print(','.join(sorted(n for n in added - set(sys.stdlib_module_names) if not n.startswith('_'))))\n"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60,
                          env=dict(os.environ, **DEAD_PROXY_ENV))
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def test_provisioner_imports_only_the_standard_library_and_the_catalog(tmp_path):
    added = _imports_added_by_the_provisioner(tmp_path)
    assert added == ""


def test_the_import_check_ignores_whatever_a_pth_file_preloaded(tmp_path):
    """The check measures the module, not the host: a .pth-preloaded package must not fail it ..."""
    added = _imports_added_by_the_provisioner(tmp_path, preload=True)
    assert added == ""


def test_the_import_check_still_catches_a_third_party_import_by_the_module(tmp_path):
    """... and a non-stdlib import that happens after the snapshot must still be reported."""
    (tmp_path / "fake-site").mkdir()
    (tmp_path / "fake-site" / "thirdparty_probe.py").write_text("X = 1\n")
    added = _imports_added_by_the_provisioner(
        tmp_path, extra_import="sys.path.insert(0, %r); import thirdparty_probe" % str(tmp_path / "fake-site"))
    assert added == "thirdparty_probe"


# ---------------------------------------------------------------------------
# 10. Model directory resolution parity with processing
# ---------------------------------------------------------------------------

def _extract(path: Path, name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = {"os": os, "sys": sys, "Path": Path}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


worker_dir = _extract(WORKER, "_default_model_cache_dir")
core_dir = _extract(CORE_SEPARATOR, "_default_model_cache_dir")

_VARS = ("AUDIO_SEPARATOR_MODEL_DIR", "XDG_DATA_HOME", "LOCALAPPDATA", "HOME")


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    for var in _VARS:
        monkeypatch.delenv(var, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(str(home))))
    return home


@pytest.mark.skipif(os.name == "nt", reason="native POSIX matrix; Windows rows are pinned separately")
@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("override", [None, "", "/ovr/models", "relative/dir", "/ovr/with space/\u00f1/"])
@pytest.mark.parametrize("xdg", [None, "", "/xdg/data"])
def test_resolve_models_dir_matches_worker_and_core(monkeypatch, clean_env, platform, override, xdg):
    monkeypatch.setattr(sys, "platform", platform)
    if override is not None:
        monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", override)
    if xdg is not None:
        monkeypatch.setenv("XDG_DATA_HOME", xdg)
    expected = str(worker_dir())
    assert cat.resolve_models_dir() == expected
    assert cat.resolve_models_dir(env=dict(os.environ), platform=platform, home=str(clean_env)) == expected
    # The core returns the override verbatim (no Path normalisation, no "~" expansion); the worker
    # normalises and exports it before the core runs, so they are path-equivalent where it matters.
    assert Path(str(core_dir())) == Path(expected), "vendored core agrees with the worker"


@pytest.mark.skipif(os.name == "nt", reason="POSIX expanduser")
def test_tilde_override_is_expanded_like_the_worker(monkeypatch, clean_env):
    monkeypatch.setenv("AUDIO_SEPARATOR_MODEL_DIR", "~/my models")
    expected = str(worker_dir())
    assert expected == str(clean_env / "my models")
    assert cat.resolve_models_dir() == expected
    assert cat.resolve_models_dir(env={"AUDIO_SEPARATOR_MODEL_DIR": "~/my models"}, platform="linux",
                                  home=str(clean_env)) == expected


def test_precedence_override_then_os_default():
    home = "/home/u"
    assert cat.resolve_models_dir({"AUDIO_SEPARATOR_MODEL_DIR": "/o", "XDG_DATA_HOME": "/x"}, "linux", home) == "/o"
    assert cat.resolve_models_dir({"XDG_DATA_HOME": "/x"}, "linux", home) == "/x/STEMwerk/models"
    assert cat.resolve_models_dir({}, "linux", home) == "/home/u/.local/share/STEMwerk/models"
    assert cat.resolve_models_dir({"XDG_DATA_HOME": "/x"}, "darwin", "/Users/u") == \
        "/Users/u/Library/Application Support/STEMwerk/models"


def test_windows_rows():
    assert cat.resolve_models_dir({"LOCALAPPDATA": "C:\\Users\\u\\AppData\\Local"}, "win32", "C:\\Users\\u") == \
        "C:\\Users\\u\\AppData\\Local\\STEMwerk\\models"
    assert cat.resolve_models_dir({}, "win32", "C:\\Users\\u") == "C:\\Users\\u\\AppData\\Local\\STEMwerk\\models"
    assert cat.resolve_models_dir({"AUDIO_SEPARATOR_MODEL_DIR": "D:\\models", "LOCALAPPDATA": "C:\\x"}, "win32",
                                  "C:\\Users\\u") == "D:\\models"


@pytest.mark.parametrize("path", [WORKER, CORE_SEPARATOR], ids=["worker", "core"])
def test_windows_branch_of_worker_and_core_is_unchanged(path):
    source = path.read_text(encoding="utf-8")
    start = source.index("def _default_model_cache_dir")
    body = source[start:start + 1400]
    for needle in ('os.environ.get("AUDIO_SEPARATOR_MODEL_DIR")', 'os.name == "nt"', 'os.environ.get("LOCALAPPDATA")',
                   '"STEMwerk" / "models"', '"AppData" / "Local"', 'sys.platform == "darwin"',
                   '"Library" / "Application Support"', 'os.environ.get("XDG_DATA_HOME")',
                   '".local" / "share"'):
        assert needle in body, needle


@pytest.mark.parametrize("relative,needles", [
    ("scripts/reaper/STEMwerk_Bootstrap_Linux.sh", ['${XDG_DATA_HOME}"', "/STEMwerk/models", ".local/share/STEMwerk/models"]),
    ("scripts/reaper/STEMwerk_Bootstrap_macOS.sh", ["/Library/Application Support/STEMwerk/models"]),
    ("scripts/reaper/STEMwerk_Bootstrap_Windows.ps1", ['Join-Path $RuntimeBase "models"']),
    ("scripts/reaper/STEMwerk.lua", ["\\\\STEMwerk\\\\models", "/Library/Application Support/STEMwerk/models",
                                      "/.local/share/STEMwerk/models"]),
    ("scripts/reaper/_internal/STEMwerk_Setup_Internal.lua", ["\\\\STEMwerk\\\\models",
                                                               "/Library/Application Support/STEMwerk/models",
                                                               "/.local/share/STEMwerk/models"]),
])
def test_default_directory_text_pins_of_the_other_copies(relative, needles):
    text = (ROOT / relative).read_text(encoding="utf-8")
    for needle in needles:
        assert needle in text, (relative, needle)


def test_provisioner_installs_where_processing_looks(env):
    """Same env in, same directory out, for the provisioner and the worker function."""
    result = env.install(simple(env))
    assert result["models_dir"] == str(env.dir) and result["models_dir_source"] == "env"
    saved = os.environ.get("AUDIO_SEPARATOR_MODEL_DIR")
    os.environ["AUDIO_SEPARATOR_MODEL_DIR"] = env.env["AUDIO_SEPARATOR_MODEL_DIR"]
    try:
        assert str(worker_dir()) == result["models_dir"]
    finally:
        if saved is None:
            del os.environ["AUDIO_SEPARATOR_MODEL_DIR"]
        else:
            os.environ["AUDIO_SEPARATOR_MODEL_DIR"] = saved


def test_default_directory_when_no_override_is_reported_as_default(tmp_path, server):
    environment = Env(tmp_path, server)
    environment.env = {"XDG_DATA_HOME": str(tmp_path / "xdg")}
    result = prov.check_model("testmodel", mode="verify", catalog=simple(environment),
                              env=environment.env, models_dir=None)
    expected = cat.resolve_models_dir(env=environment.env) if sys.platform not in ("darwin", "win32") \
        else result["models_dir"]
    assert result["models_dir"] == expected and result["models_dir_source"] == "default"
