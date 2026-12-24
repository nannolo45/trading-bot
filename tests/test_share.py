"""Sending the paper numbers to a private GitHub repository, against a fake GitHub."""
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import scheduler
from tradebot import share
from tradebot.config import load_config

TOKEN = "github_pat_" + "a1B2" * 10


class _GitHub(BaseHTTPRequestHandler):
    private, refuse, calls = True, None, []

    def _do(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size)) if size else None
        _GitHub.calls.append((self.command, self.path, self.headers.get("Authorization"), body))
        code = _GitHub.refuse or 200
        self.send_response(code)
        self.end_headers()
        out = ({"private": _GitHub.private, "default_branch": "main"} if self.path.count("/") == 3
               else {"sha": "new", "object": {"sha": "head"}, "tree": {"sha": "base"}})
        self.wfile.write(json.dumps(out).encode())

    do_GET = do_POST = do_PATCH = _do

    def log_message(self, *a):
        pass


@pytest.fixture
def nas(tmp_path, monkeypatch):
    cfg = load_config("config.yaml")
    monkeypatch.chdir(tmp_path)
    srv = HTTPServer(("127.0.0.1", 0), _GitHub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("GITHUB_API_URL", f"http://127.0.0.1:{srv.server_port}")
    _GitHub.private, _GitHub.refuse, _GitHub.calls = True, None, []
    (tmp_path / "paper").mkdir()
    (tmp_path / "runs").mkdir()
    (tmp_path / "paper" / "equity.csv").write_text("date,nlv_eur\n2027-01-04,100000\n")
    (tmp_path / "runs" / "paper_log.txt").write_text("Account DU1234567: net liquidation 100,000.00 EUR\n")
    yield cfg
    srv.shutdown()


def sent_files():
    tree = next(b for m, p, _, b in _GitHub.calls if p.endswith("/git/trees"))
    return {f["path"]: f["content"] for f in tree["tree"]}


def test_sends_one_commit_without_account_number_or_key(nas):
    share.save_key(f" {TOKEN}\n")
    assert share.KEY.stat().st_mode & 0o777 == 0o600
    assert share.send(nas) == share.DEFAULT_REPO
    files = sent_files()
    assert "100000" in files["equity.csv"] and "Account [account]" in files["paper_log.txt"]
    assert json.loads(files["status.json"])["strategy"] == nas["ibkr"]["strategy"]
    everything = json.dumps([b for *_, b in _GitHub.calls])
    assert "DU1234567" not in everything and TOKEN not in everything
    assert _GitHub.calls[-1][0] == "PATCH" and _GitHub.calls[-1][3] == {"sha": "new"}


def test_never_sends_to_a_public_repository(nas):
    share.save_key(TOKEN)
    _GitHub.private = False
    with pytest.raises(share.ShareError, match="not private"):
        share.send(nas)
    assert [c[0] for c in _GitHub.calls] == ["GET"]


@pytest.mark.parametrize("code,words", [(401, "expired"), (403, "Read and write"), (404, "selected")])
def test_says_what_is_wrong_with_the_key(nas, code, words):
    share.save_key(TOKEN)
    _GitHub.refuse = code
    with pytest.raises(share.ShareError, match=words):
        share.send(nas)


def test_rejects_something_that_is_not_a_key(nas):
    with pytest.raises(share.ShareError):
        share.save_key("my password!")
    assert not share.has_key()


def test_evening_job_sends_even_when_the_snapshot_fails(nas, monkeypatch):
    def broken(cfg):
        raise ConnectionRefusedError("gateway down")
    monkeypatch.setattr(scheduler.paper_tracking, "snapshot", broken)
    scheduler.evening(nas)
    assert not _GitHub.calls                                   # no key: nothing leaves the NAS
    share.save_key(TOKEN)
    scheduler.evening(nas)
    assert "gateway down" in sent_files()["paper_log.txt"]
    _GitHub.refuse = 401
    scheduler.evening(nas)                                     # a dead key doesn't stop the scheduler
    log = share.LOG.read_text()
    assert "Not sent: GitHub doesn't accept" in log and TOKEN not in log


def test_share_page(nas, tmp_path, monkeypatch, request):
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    root = request.config.rootpath
    for f in ["app.py", "config.yaml"]:
        shutil.copy(root / f, tmp_path / f)
    for d in ["tradebot", "ui", "strategies", "portfolios", "docs", ".streamlit"]:
        shutil.copytree(root / d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__"))
    at = AppTest.from_file(str(tmp_path / "app.py"), default_timeout=120)
    at.query_params["page"] = "share"
    at.run()
    assert not at.exception, at.exception
    _GitHub.refuse = 404
    at.text_input[0].set_value(TOKEN)
    next(b for b in at.button if b.label.startswith("Save and send")).click().run()
    assert "can't see the repository" in at.error[0].value and not (tmp_path / "paper" / "github_key").exists()
    _GitHub.refuse = None
    at.text_input[0].set_value(TOKEN)
    next(b for b in at.button if b.label.startswith("Save and send")).click().run()
    assert not at.exception and not at.error
    assert at.success and (tmp_path / "paper" / "github_key").exists()
