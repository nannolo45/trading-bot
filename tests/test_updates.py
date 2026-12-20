"""Updates: the "Update now" button, its progress bar and what the registry says (fakes for both)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tradebot import updates

ARM = {"architecture": "arm64", "os": "linux"}
AMD = {"architecture": "amd64", "os": "linux"}


def image(*layers):
    return {"layers": [{"digest": d, "size": s} for d, s in layers]}


class _Fake(BaseHTTPRequestHandler):
    """Plays both the updater (POST /v1/update) and the image registry (token, tags, manifests)."""
    calls = []
    update_status = 202
    tags = ["latest", "1.9", "1.12", "99.1", "99.10"]
    manifests = {}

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
            return self._send(200, {"token": "t"})
        if self.path.endswith("/tags/list"):
            return self._send(200, {"tags": _Fake.tags})
        ref = self.path.rsplit("/", 1)[1]
        if ref in _Fake.manifests:
            return self._send(200, _Fake.manifests[ref])
        self._send(404)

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
    monkeypatch.delenv("APP_BUILD", raising=False)
    monkeypatch.setattr(updates, "_arch", lambda: "arm64")
    _Fake.calls, _Fake.update_status = [], 202
    _Fake.manifests = {
        "latest": {"manifests": [{"digest": "idx-amd", "platform": AMD}, {"digest": "idx-arm", "platform": ARM}]},
        "idx-arm": image(("base", 30_000_000), ("pip", 200_000_000), ("code-new", 3_000_000)),
        "idx-amd": image(("x", 1)),
    }
    yield
    srv.shutdown()


def test_download_counts_only_missing_layers(fake):
    import tradebot
    _Fake.manifests[tradebot.__version__] = image(("base", 30_000_000), ("pip", 200_000_000), ("code-old", 2_000_000))
    assert updates.download_mb(tradebot.__version__) == pytest.approx(3.0)
    assert updates.latest_published() == "99.10"          # numeric, not text, order


def test_download_unknown_without_running_image(fake):
    assert updates.download_mb("0.1") is None


def test_progress_stages():
    s = {"started": 1000.0, "from": "1.13", "build": "abc", "target": "1.14", "mb": 50.0}
    stages = [updates.progress(s, "1.13", "abc", now=1000 + t) for t in (0, 20, 30, 200)]
    assert [round(f, 2) for f, _, _ in stages] == sorted(round(f, 2) for f, _, _ in stages)
    assert "Checking" in stages[0][1] and "Downloading version 1.14 (about 50 MB)" in stages[1][1]
    assert "Restarting" in stages[3][1] and stages[3][0] <= 0.95
    assert updates.progress(s, "1.14", "def", now=1100)[2] == "done"
    assert updates.progress(s, "1.13", "abc", now=1000 + updates.GIVE_UP_S + 1)[2] == "failed"
    same_version = {**s, "target": None}
    assert updates.progress(same_version, "1.13", "def", now=1100)[2] == "done"   # new build, same number


# --- the Settings page ---------------------------------------------------------------

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
from tests.test_app import _app, goto  # noqa: E402


def test_update_now_shows_progress_then_done(tmp_path, monkeypatch, fake):
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    assert not at.exception
    assert any("99.10" in m.value and "ready to install" in m.value for m in at.markdown)
    next(b for b in at.button if b.label == "Update now").click().run()
    assert not at.exception
    assert _Fake.calls == [("/v1/update?async=true", "Bearer secret")]
    state = json.loads((tmp_path / "runs" / "update_state.json").read_text())
    assert state["target"] == "99.10" and state["mb"] is None       # running image unknown to the fake
    assert at.get("progress") and not any(b.label == "Update now" for b in at.button)
    # The updater restarts the app on the new version.
    state["from"] = "0.1"
    (tmp_path / "runs" / "update_state.json").write_text(json.dumps(state))
    at.run()
    assert any("Updated to version" in m.value for m in at.success)
    assert not (tmp_path / "runs" / "update_state.json").exists()


def test_already_latest_skips_updater(tmp_path, monkeypatch, fake):
    import tradebot
    _Fake.manifests[tradebot.__version__] = _Fake.manifests["idx-arm"]
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    next(b for b in at.button if b.label == "Update now").click().run()
    assert _Fake.calls == []
    assert any("latest version" in m.value for m in at.success)


def test_updater_down(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("UPDATER_URL", "http://127.0.0.1:9")
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    next(b for b in at.button if b.label == "Update now").click().run()
    assert any("isn't running" in m.value for m in at.error)
    assert not (tmp_path / "runs" / "update_state.json").exists()


def test_no_update_button_without_updater(tmp_path, monkeypatch):
    monkeypatch.delenv("UPDATER_URL", raising=False)
    at = goto(_app(tmp_path, monkeypatch, 120), "settings")
    assert not at.exception
    assert not any(b.label == "Update now" for b in at.button)
