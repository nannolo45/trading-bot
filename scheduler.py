#!/usr/bin/env python3
"""Background jobs for paper trading (the `scheduler` service in docker-compose.yml).

Every weekday, German time:
- at ibkr.schedule_time (08:30): plan the day's orders. They are only sent if
  ibkr.auto_execute is true; otherwise a preview is logged.
- at ibkr.snapshot_time (22:30): save the paper account's value, positions and fills,
  compare them with the shadow backtest, send the daily summary and, if an access key was
  saved on the Share page, send the numbers to a private GitHub repository (tradebot/share.py).
- at gatekeeper.time (08:15), if gatekeeper.shadow is on (default): log the gatekeeper's
  situation card and its rule decision (tradebot/gatekeeper.py). Shadow mode: it changes
  nothing, and this job runs even while paper trading is off.
Alerts go to your phone if `alerts.enabled` is true (see tradebot/alerts.py).

It re-reads config.yaml every loop, so changes made in the app apply without a restart.
All safety checks in tradebot/ibkr.py still apply.
"""
import contextlib
import io
import time
import traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from tradebot import alerts, gatekeeper, paper_tracking, portfolio, share
from tradebot.config import load_config
from tradebot.data import load_all
from tradebot.ibkr import run_paper

TZ = ZoneInfo("Europe/Berlin")
LOG = Path("runs") / "paper_log.txt"


def log(kind: str, text: str) -> None:
    LOG.parent.mkdir(exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"\n=== {datetime.now(TZ):%Y-%m-%d %H:%M:%S} {kind} ===\n{text}")
    print(text, flush=True)


def morning(cfg: dict) -> None:
    execute = bool(cfg["ibkr"].get("auto_execute", False))
    buf = io.StringIO()
    result = None
    with contextlib.redirect_stdout(buf):
        try:
            result = run_paper(cfg, execute=execute)
        except SystemExit as e:
            print(f"Stopped: {e}")
            alerts.send(cfg, "errors", "Paper bot stopped", str(e))
        except Exception as e:
            print(f"Error: {e}\n{traceback.format_exc()}")
            alerts.send(cfg, "errors", "Paper bot error", f"{type(e).__name__}: {e}")
    log(f"scheduled {'EXECUTE' if execute else 'preview'}", buf.getvalue())
    if result:
        alerts.from_paper_run(cfg, result)


def evening(cfg: dict) -> None:
    report = None
    try:
        snap = paper_tracking.snapshot(cfg)
        prices, fx = load_all(portfolio.paper_config(cfg), refresh=True)
        report = paper_tracking.compare(cfg, prices, fx)
        text = f"Snapshot: €{snap['nlv_eur']:,.2f}, {snap['positions']} positions, {snap['new_fills']} fills"
        if report:
            text += "\n" + paper_tracking.summary_text(report)
            with contextlib.suppress(Exception):
                gatekeeper.remember_tracking(report)
            limit = alerts.settings(cfg)["tracking_gap_pct"]
            if abs(report["tracking_gap_pct"]) > limit:
                alerts.send(cfg, "tracking_gap", "Paper drifting from backtest",
                            f"Gap {report['tracking_gap_pct']:+.2f}% (limit {limit}%)")
        log("evening snapshot", text)
        alerts.send(cfg, "daily_summary", "Daily paper summary", text)
    except SystemExit as e:
        log("evening snapshot", f"Stopped: {e}")
        alerts.send(cfg, "errors", "Snapshot stopped", str(e))
    except Exception as e:
        log("evening snapshot", f"Error: {e}\n{traceback.format_exc()}")
        alerts.send(cfg, "errors", "Snapshot error", f"{type(e).__name__}: {e}")
    share_numbers(cfg, report)


def share_numbers(cfg: dict, report: dict | None) -> None:
    """Send the numbers to the private repository, also after a failed snapshot: the log says why."""
    if not share.has_key():
        return
    try:
        log("share", f"Sent to {share.send(cfg, report)}")
    except Exception as e:  # never let this stop the scheduler
        why = str(e) if isinstance(e, share.ShareError) else type(e).__name__
        log("share", f"Not sent: {why}")
        alerts.send(cfg, "errors", "Numbers not sent to GitHub", why)


def gatekeeper_shadow(cfg: dict) -> None:
    """Log today's situation card and the rule decision. Never touches orders."""
    try:
        entry = gatekeeper.shadow_day(cfg)
        d = entry["deciders"]["rules"]
        text = f"{entry['card']['date']}: rules say {d['action']}: {'; '.join(d['reasons'])}"
        m = entry["deciders"].get("model")
        if m:
            text += (f"\nmodel {m['model']} says {m['action']} ({m['confidence']:.0%}): {m['reason']}" if "action" in m
                     else f"\nmodel {m['model']}: {m['error']}")
        log("gatekeeper (shadow)", text)
    except Exception as e:
        log("gatekeeper (shadow)", f"Error: {type(e).__name__}: {e}")


def main() -> None:
    done = set()
    portfolio.install_presets()
    print("Scheduler started", flush=True)
    while True:
        now = datetime.now(TZ)
        try:
            cfg = load_config("config.yaml")
            icfg = cfg["ibkr"]
        except Exception as e:
            print(f"Cannot read config.yaml: {e}", flush=True)
            time.sleep(60)
            continue
        gk = gatekeeper.settings(cfg)
        if gk["shadow"] and now.weekday() < 5 and now.strftime("%H:%M") == str(gk["time"]) \
                and ("gatekeeper", now.date()) not in done:
            done.add(("gatekeeper", now.date()))
            gatekeeper_shadow(cfg)
        if icfg.get("enabled") and now.weekday() < 5:
            hm = now.strftime("%H:%M")
            for name, at, job in (("morning", str(icfg.get("schedule_time", "08:30")), morning),
                                  ("evening", str(icfg.get("snapshot_time", "22:30")), evening)):
                if hm == at and (name, now.date()) not in done:
                    done.add((name, now.date()))
                    job(cfg)
        time.sleep(20)


if __name__ == "__main__":
    main()
