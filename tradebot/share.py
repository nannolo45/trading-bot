"""Send the paper account's daily numbers to a private GitHub repository, so Claude's weekly
check can read real fills and not only a simulation.

Off until an access key is saved on the app's Share page. The key is a fine-grained GitHub token
that can only write to that one repository. It is kept in paper/github_key, readable by the bot
only, and is never written to config.yaml, the logs or the upload.

What is sent: account value, positions and fills (paper/*.csv), the end of the paper bot's log,
and a short status (version, strategy, switches, comparison with the backtest). Account numbers
are removed. It only sends to a repository that GitHub says is private.

config.yaml (optional):
    share: {repo: nannolo45/trading-bot-paper}
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import __version__

KEY = Path("paper") / "github_key"
LOG = Path("runs") / "paper_log.txt"
FILES = ("equity.csv", "positions.csv", "fills.csv")
DEFAULT_REPO = "nannolo45/trading-bot-paper"
LOG_CHARS = 30_000
TZ = ZoneInfo("Europe/Berlin")


class ShareError(Exception):
    """A problem to show as it is: its text never contains the key."""


def repo(cfg: dict) -> str:
    return (cfg.get("share") or {}).get("repo") or DEFAULT_REPO


def has_key() -> bool:
    return KEY.exists()


def save_key(key: str) -> None:
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{20,255}", key):
        raise ShareError("That doesn't look like a GitHub access key. It starts with github_pat_.")
    KEY.parent.mkdir(exist_ok=True)
    KEY.unlink(missing_ok=True)
    with os.fdopen(os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(key)


def forget_key() -> None:
    KEY.unlink(missing_ok=True)


def without_account(text: str) -> str:
    return re.sub(r"\bD?[UF]\d{3,}\b", "[account]", text)


def _status(cfg: dict, report: dict | None) -> dict:
    i = cfg["ibkr"]
    out = {"sent_at": datetime.now(TZ).isoformat(timespec="seconds"), "app_version": __version__,
           "paper_trading_on": bool(i.get("enabled")), "sends_orders": bool(i.get("auto_execute")),
           "strategy": i.get("strategy"), "capital_fraction": i.get("capital_fraction"),
           "order_limits": i.get("orders")}
    if report:
        out["vs_backtest"] = {k: report[k] for k in ("tracking_gap_pct", "days", "missed", "extra", "fees_actual",
                                                     "fees_modelled", "suggested_slippage_bps", "strategy")}
    return out


def bundle(cfg: dict, report: dict | None = None) -> dict[str, str]:
    """{file name in the repository: its text}"""
    files = {n: (KEY.parent / n).read_text(encoding="utf-8") for n in FILES if (KEY.parent / n).exists()}
    if LOG.exists():
        files["paper_log.txt"] = LOG.read_text(encoding="utf-8", errors="replace")[-LOG_CHARS:]
    files["status.json"] = json.dumps(_status(cfg, report), indent=1, default=str)
    return {n: without_account(t) for n, t in files.items()}


def _call(method: str, path: str, key: str, body: dict | None = None) -> dict:
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    req = urllib.request.Request(
        base + path, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "trading-bot"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        why = {401: "GitHub doesn't accept the access key. It may have expired: create a new one.",
               403: "The access key may not write to the repository. It needs Contents: Read and write.",
               404: "The access key can't see the repository. Check that it was selected for the key."}
        raise ShareError(why.get(e.code, f"GitHub answered with an error ({e.code}).")) from None
    except (OSError, ValueError) as e:
        raise ShareError(f"Could not reach GitHub ({type(e).__name__}).") from None


def send(cfg: dict, report: dict | None = None) -> str:
    """Upload everything as one commit. Returns the repository's name, raises ShareError."""
    if not has_key():
        raise ShareError("No access key saved yet.")
    key, name = KEY.read_text().strip(), repo(cfg)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
        raise ShareError("The repository in config.yaml should look like name/repository.")
    info = _call("GET", f"/repos/{name}", key)
    if info.get("private") is not True:
        raise ShareError(f"{name} is not private, so nothing was sent.")
    git, branch = f"/repos/{name}/git", info["default_branch"]
    head = _call("GET", f"{git}/ref/heads/{branch}", key)["object"]["sha"]
    tree = _call("GET", f"{git}/commits/{head}", key)["tree"]["sha"]
    new = _call("POST", f"{git}/trees", key, {"base_tree": tree, "tree": [
        {"path": n, "mode": "100644", "type": "blob", "content": t} for n, t in bundle(cfg, report).items()]})["sha"]
    commit = _call("POST", f"{git}/commits", key, {
        "message": f"Paper account {datetime.now(TZ):%Y-%m-%d %H:%M}", "tree": new, "parents": [head]})["sha"]
    _call("PATCH", f"{git}/refs/heads/{branch}", key, {"sha": commit})
    return name
