import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from camera_office.ledger import Ledger
from camera_office.video import jpeg_bytes


@pytest.fixture(scope="session")
def app():
    instance = QApplication.instance() or QApplication([])
    instance.setStyle("Fusion")
    return instance


@pytest.fixture
def db(tmp_path):
    store = Ledger(tmp_path)
    yield store
    store.db.close()


@pytest.fixture
def jpg(app):
    image = QImage(360, 240, QImage.Format_RGB32)
    image.fill(0xff007b70)
    return jpeg_bytes(image)


@pytest.fixture
def simulator(jpg):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def handle_device(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            digest = self.headers.get("Authorization", "").startswith("Digest ")
            self.server.calls.append((self.command, self.path, body, digest))
            auth = self.server.require_auth and not digest
            if auth:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Digest realm="camera", nonce="1234", qop="auth"')
                data = b""
            elif "/ptz.cgi" in self.path:
                self.send_response(200)
                data = b"Error" if self.server.fail in self.path else b"OK\r\n"
            elif "/PTZCtrl/" in self.path:
                self.send_response(200)
                data = b'<ResponseStatus xmlns="urn:test"><statusCode>1</statusCode></ResponseStatus>'
            elif "/picture" in self.path or "/snapshot.cgi" in self.path:
                self.send_response(200)
                data = self.server.image
            else:
                self.send_response(404)
                data = b""
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_PUT = handle_device

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv:
        srv.calls = []
        srv.require_auth = False
        srv.image = jpg
        srv.fail = "never"
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield srv
        finally:
            srv.shutdown()
            thread.join()


@pytest.fixture(scope="session")
def tls(tmp_path_factory):
    from office_gateway import make_cert
    import shutil
    from pathlib import Path
    folder = tmp_path_factory.mktemp("tls")
    openssl = shutil.which("openssl") or str(Path(os.environ["ProgramFiles"])/"Git/usr/bin/openssl.exe")
    make_cert(folder, "127.0.0.1", openssl)
    return folder


@pytest.fixture
def relay(tls):
    from camera_office.relay import Pairing, target
    from office_gateway import CameraServer, device_key
    from dataclasses import replace
    import secrets
    running = []

    def start(cam, source="127.0.0.1", site="a"*32):
        pair = Pairing(site, "127.0.0.1", 0, (tls/"server.pem").read_text(), secrets.token_urlsafe(32))
        server = CameraServer(pair, ["127.0.0.1"], source, {device_key(target(cam)): cam}, tls)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        running.append((server, thread))
        return replace(pair, port=server.server_port)
    yield start
    for server, thread in running:
        server.shutdown()
        server.server_close()
        thread.join()
