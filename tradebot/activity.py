"""What AI agents are doing in the lab, live: every tool call and connection, in plain words.

    lab/activity.jsonl   one line per event: a tool call starting or finishing
    lab/mcp_seen.json    the last request the AI connection received (time and address)

The app reads these to show whether an agent is connected and working, and a live feed.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path("lab")
LOG = ROOT / "activity.jsonl"
SEEN = ROOT / "mcp_seen.json"
MAX_BYTES = 5_000_000           # start a fresh log beyond this (the old one is kept as .1)

WORKING_SECONDS = 120           # a tool finished this recently: "working"
CONNECTED_SECONDS = 600         # any request this recently: "connected"

LABELS = {
    "lab_info": "Read the lab rules and data periods",
    "list_strategies": "Looked through the strategies",
    "show_strategy": "Opened a strategy",
    "draft_strategy": "Saved a draft",
    "backtest": "Backtest",
    "compare": "Compared strategies",
    "sweep": "Parameter sweep",
    "walk_forward": "Walk-forward test",
    "gate_check": "Gate check",
    "crystallize": "Crystallize",
    "lab_journal": "Wrote a note",
    "read_journal": "Read the journal",
    "paper_status": "Looked at the paper account",
}


def _write(event: dict) -> None:
    ROOT.mkdir(exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > MAX_BYTES:
        LOG.replace(LOG.with_suffix(".jsonl.1"))
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")


def seen(address: str = "") -> None:
    """Called by the AI connection on every request (at most every few seconds)."""
    now = time.time()
    try:
        last = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else {}
        if now - last.get("t", 0) < 3:
            return
        ROOT.mkdir(exist_ok=True)
        SEEN.write_text(json.dumps(dict(t=now, address=address)), encoding="utf-8")
    except (OSError, ValueError):
        pass


def start(tool: str, agent: str, ref: str | None = None, detail: str = "") -> str:
    eid = uuid.uuid4().hex[:10]
    _write(dict(id=eid, t=time.time(), state="running", tool=tool, agent=agent, ref=ref, detail=detail))
    return eid


def finish(eid: str, tool: str, agent: str, ref: str | None, result, started: float) -> None:
    ok = not (isinstance(result, dict) and result.get("error"))
    _write(dict(id=eid, t=time.time(), state="done" if ok else "error", tool=tool, agent=agent, ref=ref,
                secs=round(time.time() - started, 1), summary=summarize(tool, result)))


def _pct(x) -> str:
    return "?" if x is None else f"{x:.1f}%"


def summarize(tool: str, r) -> str:
    """One plain line about a tool's result."""
    if not isinstance(r, dict):
        return ""
    if r.get("error"):
        return "Refused: " + str(r["error"])[:300]
    try:
        if tool == "draft_strategy":
            return f"Saved {r.get('ref')}"
        if tool in ("backtest", "compare"):
            rows = r.get("results") or []
            bh = next((x for x in rows if x.get("ref") == "buy_and_hold"), {})
            parts = [f"{x['ref']}: {_pct(x.get('cagr_after_tax_pct'))}/yr after tax, "
                     f"drawdown {_pct(x.get('max_drawdown_pct'))}, {x.get('round_trips')} trades"
                     for x in rows if x.get("ref") != "buy_and_hold"][:4]
            return "; ".join(parts) + f" (buy and hold {_pct(bh.get('cagr_after_tax_pct'))}/yr)"
        if tool == "sweep":
            rob = r.get("robustness") or {}
            return (f"{len(r.get('table') or [])} settings tried; best {rob.get('best')} at "
                    f"{_pct(rob.get('best_score'))}/yr, {round(100 * (rob.get('share_positive') or 0))}% of settings positive")
        if tool == "walk_forward":
            s = r.get("summary") or {}
            return (f"Re-tuned {_pct(s.get('tuned_cagr_after_tax_pct'))}/yr vs buy and hold "
                    f"{_pct(s.get('buy_hold_cagr_after_tax_pct'))}/yr; "
                    f"{round(100 * (r.get('positive_window_share') or 0))}% of windows positive")
        if tool in ("gate_check", "crystallize"):
            checks = r.get("checks") or []
            failed = [c["check"] for c in checks if not c.get("passed")]
            head = f"{len(checks) - len(failed)} of {len(checks)} checks passed"
            if tool == "crystallize":
                if r.get("crystallized"):
                    return f"Crystallized as {r.get('library_ref')}. {head}"
                head = "Not crystallized. " + head
            return head + (f"; failed: {', '.join(failed)}" if failed else "")
        if tool == "lab_journal":
            return str(r.get("text", ""))[:300]
    except (KeyError, TypeError, ValueError):
        pass
    return ""


def events(limit: int = 60) -> list[dict]:
    """Latest tool calls, newest first, each with its final state (running, done or error)."""
    if not LOG.exists():
        return []
    with open(LOG, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 400_000))
        lines = f.read().decode("utf-8", errors="ignore").splitlines()
    calls: dict[str, dict] = {}
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        cur = calls.setdefault(e["id"], dict(e, started=e["t"]))
        cur.update({k: v for k, v in e.items() if v is not None and k != "t"})
        cur["t"] = e["t"]
    out = sorted(calls.values(), key=lambda e: e["started"], reverse=True)[:limit]
    for e in out:
        e["label"] = LABELS.get(e.get("tool"), e.get("tool"))
        if e["state"] == "running" and time.time() - e["started"] > 3600:
            e["state"] = "lost"   # the server stopped mid-call
    return out


def status() -> dict:
    """connected / working / idle / offline, for the badge."""
    now = time.time()
    last_seen = None
    try:
        if SEEN.exists():
            last_seen = json.loads(SEEN.read_text(encoding="utf-8")).get("t")
    except (OSError, ValueError):
        pass
    ev = events(20)
    running = [e for e in ev if e["state"] == "running"]
    last = ev[0] if ev else None
    last_t = max([x for x in [last_seen, last and last["t"]] if x] or [0])
    if running:
        state = "working"
    elif last and now - last["t"] < WORKING_SECONDS:
        state = "working"
    elif last_t and now - last_t < CONNECTED_SECONDS:
        state = "connected"
    else:
        state = "idle" if last_t else "never"
    agents = sorted({e.get("agent") for e in ev if e.get("agent") and now - e["t"] < CONNECTED_SECONDS})
    return dict(state=state, running=running, last=last, last_seen=last_t or None,
                ago=int(now - last_t) if last_t else None, agents=agents)


def ago(seconds: int | None) -> str:
    if seconds is None:
        return "never"
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    return datetime.fromtimestamp(time.time() - seconds).strftime("%d %b")
