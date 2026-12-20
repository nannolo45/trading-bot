"""Settings page "Update now" button talks to the updater (Watchtower HTTP API)."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tests.test_app import _app, goto

pytest.importorskip("streamlit.testing.v1")


class _Updater(BaseHTTPRequestHandler):
    calls = []

    def do_POST(self):
        _Updater.calls.append((self.path, self.headers.get("Authorization")))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


def test_update_now_calls_updater(tmp_path, monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _Updater)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("UPDATER_URL", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("UPDATE_TOKEN", "secret")
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    next(b for b in at.button if b.label == "Update now").click().run()
    srv.shutdown()
    assert not at.exception
    assert _Updater.calls == [("/v1/update", "Bearer secret")]
    assert any("latest version" in s.value for s in at.success)


def test_no_update_button_without_updater(tmp_path, monkeypatch):
    monkeypatch.delenv("UPDATER_URL", raising=False)
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    assert not at.exception
    assert not any(b.label == "Update now" for b in at.button)
