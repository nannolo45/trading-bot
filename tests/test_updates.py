"""Settings page "Update now" button talks to the updater (Watchtower HTTP API)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tests.test_app import _app, goto

pytest.importorskip("streamlit.testing.v1")


class _Fake(BaseHTTPRequestHandler):
    """Plays both the updater (POST /v1/update) and the image registry (token + tag list)."""
    calls = []
    update_status = 202
    tags = ["latest", "1.9", "1.12", "99.1", "99.10"]

    def _send(self, code, body=None):
        self.send_response(code)
        self.end_headers()
        if body is not None:
            self.wfile.write(json.dumps(body).encode())

    def do_POST(self):
        _Fake.calls.append((self.path, self.headers.get("Authorization")))
        self._send(_Fake.update_status)

    def do_GET(self):
        if self.path.startswith("/token"):
            self._send(200, {"token": "t"})
        else:
            self._send(200, {"tags": _Fake.tags})

    def log_message(self, *a):
        pass


@pytest.fixture
def fake(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setenv("UPDATER_URL", base)
    monkeypatch.setenv("REGISTRY_URL", base)
    monkeypatch.setenv("UPDATE_TOKEN", "secret")
    _Fake.calls, _Fake.update_status = [], 202
    yield
    srv.shutdown()


def test_update_now_starts_background_update(tmp_path, monkeypatch, fake):
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    assert not at.exception
    assert any("99.10" in m.value and "ready to install" in m.value for m in at.markdown)  # numeric sort
    next(b for b in at.button if b.label == "Update now").click().run()
    assert not at.exception
    assert _Fake.calls == [("/v1/update?async=true", "Bearer secret")]
    assert any("Update started" in m.value for m in at.info)


def test_update_already_running(tmp_path, monkeypatch, fake):
    _Fake.update_status = 429
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    next(b for b in at.button if b.label == "Update now").click().run()
    assert any("already running" in m.value for m in at.info)


def test_no_update_button_without_updater(tmp_path, monkeypatch):
    monkeypatch.delenv("UPDATER_URL", raising=False)
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    assert not at.exception
    assert not any(b.label == "Update now" for b in at.button)
