"""Phone alerts through ntfy (recommended, self-hosted on the NAS) or Telegram.

config.yaml:
    alerts:
      enabled: false
      provider: ntfy                 # ntfy | telegram
      ntfy_url: http://ntfy:80       # the ntfy container (inside Docker); outside Docker: http://<nas>:8090
      topic: tradebot-change-me      # pick something hard to guess
      quiet_hours: "22:30-07:30"     # German time; only urgent alerts get through
      tracking_gap_pct: 3.0          # alert when paper and backtest differ by more than this
      events: {orders: true, errors: true, kill_switch: true, stops: true,
               tracking_gap: true, daily_summary: true}

Secrets come from the environment (.env), never from config.yaml:
    NTFY_TOKEN (optional, if your ntfy server needs a login),
    TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (for provider: telegram).

Uses only the standard library, so no extra packages are needed.
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, time
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
URGENT = {"errors", "kill_switch", "stops"}
DEFAULTS = {
    "enabled": False, "provider": "ntfy", "ntfy_url": "http://ntfy:80", "topic": "tradebot-change-me",
    "quiet_hours": "22:30-07:30", "tracking_gap_pct": 3.0,
    "events": {"orders": True, "errors": True, "kill_switch": True, "stops": True,
               "tracking_gap": True, "daily_summary": True},
}


def settings(cfg: dict) -> dict:
    a = {**DEFAULTS, **(cfg.get("alerts") or {})}
    a["events"] = {**DEFAULTS["events"], **((cfg.get("alerts") or {}).get("events") or {})}
    return a


def in_quiet_hours(spec: str, now: datetime | None = None) -> bool:
    if not spec:
        return False
    now = (now or datetime.now(TZ)).time()
    a, b = [time.fromisoformat(x.strip()) for x in spec.split("-")]
    return (a <= now or now < b) if a > b else (a <= now < b)


def send(cfg: dict, event: str, title: str, message: str, now: datetime | None = None,
         _post=None) -> bool:
    """Send one alert. Returns True if it was sent. Never raises: alerts must not break trading."""
    a = settings(cfg)
    if not a["enabled"] or not a["events"].get(event, False):
        return False
    if event not in URGENT and in_quiet_hours(a["quiet_hours"], now):
        return False
    post = _post or _http_post
    try:
        if a["provider"] == "telegram":
            token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
            if not token or not chat:
                return False
            post(f"https://api.telegram.org/bot{token}/sendMessage",
                 json.dumps({"chat_id": chat, "text": f"{title}\n{message}"}).encode(),
                 {"Content-Type": "application/json"})
        else:
            headers = {"Title": title.encode("utf-8").decode("latin-1", "ignore"),
                       "Priority": "high" if event in URGENT else "default",
                       "Tags": {"errors": "warning", "kill_switch": "rotating_light", "stops": "chart_with_downwards_trend",
                                "orders": "money_with_wings", "tracking_gap": "mag",
                                "daily_summary": "bar_chart"}.get(event, "robot")}
            if os.environ.get("NTFY_TOKEN"):
                headers["Authorization"] = f"Bearer {os.environ['NTFY_TOKEN']}"
            post(f"{a['ntfy_url'].rstrip('/')}/{a['topic']}", message.encode("utf-8"), headers)
        return True
    except Exception as e:  # log and carry on
        print(f"Alert not sent ({event}): {e}")
        return False


def _http_post(url: str, data: bytes, headers: dict) -> None:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()


def from_paper_run(cfg: dict, result: dict) -> None:
    """Turn the result of ibkr.run_paper into alerts."""
    if result.get("kill_switch"):
        send(cfg, "kill_switch", "Kill switch fired", f"{result['kill_switch']}. No new buys until you "
             "switch it back on in the app.")
    if result.get("stopped_out"):
        send(cfg, "stops", "Stopped out", "Sold by stop-loss: " + ", ".join(result["stopped_out"]))
    lines = [f"{o['side']} {o['shares']} {o['instrument']} (limit {o['limit']}, ~€{o['value_eur']:,.0f})"
             + (f" - {o['status']}" if o.get("status") else "") for o in result.get("orders", [])]
    lines += [f"SKIPPED {o['side']} {o['shares']} {o['instrument']}: {o['why']}" for o in result.get("skipped", [])]
    if lines:
        verb = "Orders sent" if result.get("execute") else "Orders previewed"
        send(cfg, "orders", f"{verb}: {len(result.get('orders', []))}", "\n".join(lines))
