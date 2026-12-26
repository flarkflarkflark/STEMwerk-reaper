"""Downloads trust the system store and the bundled roots, and nothing else.

A first installation on a fresh Windows failed because the root of the download
host was not yet in the Windows store. These tests use a local HTTPS server with
its own certificate authority and an empty stand-in for the system store.
"""

from __future__ import annotations

import http.server
import importlib.util
import os
import shutil
import ssl
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROVISION = ROOT / "scripts/reaper/_internal/stemwerk_model_provision.py"


def _load():
    spec = importlib.util.spec_from_file_location("provision_tls_test", PROVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _openssl():
    for candidate in (shutil.which("openssl"), r"C:\Program Files\Git\usr\bin\openssl.exe"):
        if candidate and os.path.isfile(candidate):
            return candidate
    pytest.skip("openssl is needed to make test certificates")


def _authority(folder: Path, name: str):
    """A root and a server certificate for 127.0.0.1 signed by it."""
    openssl = _openssl()
    folder.mkdir(parents=True, exist_ok=True)

    def run(*args):
        subprocess.run([openssl, *args], cwd=folder, check=True, capture_output=True)

    (folder / "openssl.cnf").write_text(
        "[req]\ndistinguished_name=dn\n[dn]\n"
        "[ca]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
        "subjectKeyIdentifier=hash\n"
        "[leaf]\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\nauthorityKeyIdentifier=keyid\n",
        encoding="ascii",
    )
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", "openssl.cnf",
        "-extensions", "ca", "-subj", "/CN=%s root" % name, "-keyout", "ca.key", "-out", "ca.pem")
    run("req", "-newkey", "rsa:2048", "-nodes", "-config", "openssl.cnf",
        "-subj", "/CN=%s server" % name, "-keyout", "server.key", "-out", "server.csr")
    run("x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
        "-days", "2", "-extfile", "openssl.cnf", "-extensions", "leaf", "-out", "server.pem")
    return folder / "ca.pem", folder / "server.pem", folder / "server.key"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "5")
        self.end_headers()
        self.wfile.write(b"model")

    def log_message(self, *args):
        pass


@pytest.fixture
def server(tmp_path):
    ca, cert, key = _authority(tmp_path / "trusted", "trusted")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield "https://127.0.0.1:%d/model.onnx" % httpd.server_address[1], ca
    httpd.shutdown()
    httpd.server_close()


def _empty_store(monkeypatch, module, bundle):
    """The system store holds nothing; only the bundled list can say yes."""
    monkeypatch.setattr(module.ssl, "create_default_context", lambda *a, **k: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    monkeypatch.setattr(module, "bundled_roots", lambda: None if bundle is None else str(bundle))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


def _download(module, url, part):
    module._download_once(url, str(part), 5, opener=module.build_opener(), timeout=10.0, on_progress=lambda n: None)


def test_bundled_roots_are_accepted_when_the_system_store_is_empty(server, tmp_path, monkeypatch):
    url, ca = server
    module = _load()
    _empty_store(monkeypatch, module, ca)
    context = module.build_ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    _download(module, url, tmp_path / "model.part")
    assert (tmp_path / "model.part").read_bytes() == b"model"


@pytest.mark.parametrize("bundle", ["other", "none"])
def test_a_wrong_certificate_is_still_refused(server, tmp_path, monkeypatch, bundle):
    url, _ = server
    module = _load()
    other = _authority(tmp_path / "other", "other")[0] if bundle == "other" else None
    _empty_store(monkeypatch, module, other)
    with pytest.raises(module.DownloadError) as caught:
        _download(module, url, tmp_path / "model.part")
    assert (caught.value.kind, caught.value.reason, caught.value.retryable) == (
        "network_error", "certificate_error", False)
    assert "CERTIFICATE_VERIFY_FAILED" in caught.value.detail
    assert not (tmp_path / "model.part").exists()


def test_the_runtime_ships_a_list_of_roots():
    bundle = _load().bundled_roots()
    assert bundle and os.path.getsize(bundle) > 50_000
