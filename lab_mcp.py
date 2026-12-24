#!/usr/bin/env python3
"""The strategy lab as an MCP server, so Claude (or any MCP client) can use it as tools.

    python lab_mcp.py                       # stdio: for Claude Code / Claude Desktop on this machine
    python lab_mcp.py --http --port 8765    # HTTP at /mcp (the app's Lab page starts it this way)

Over HTTP every request needs the header "Authorization: Bearer <LAB_MCP_TOKEN>".
Keep the port inside your Tailscale network; don't forward it on the router.

The tools are the same as `lab.py` commands (see docs/LAB.md). Nothing here can reach
the paper account: crystallized strategies wait for you to switch them on in the app.
"""
from __future__ import annotations

import argparse
import hmac
import os

from mcp.server.mcpserver import MCPServer

import time

from tradebot import activity, blind, lab, library, recipe
from tradebot.config import load_config

CONFIG = os.environ.get("LAB_CONFIG", "config.yaml")
DATA = os.environ.get("LAB_DATA", "auto")

INSTRUCTIONS = """Strategy lab for a German private investor's stock trading bot (IBKR, daily bars).
You invent fully automated strategies as rule recipes, test them, and crystallize the ones that pass.
Workflow: lab_info (data, budget, recipe language) -> draft_strategy -> backtest -> sweep / walk_forward
-> tweak (new draft version, use parent) -> gate_check -> crystallize with a plain-words explanation
(idea, why it works, inspiration, what you tried, when it struggles) that becomes the owner's brief. Write lab_journal notes on what you
tried and why. Results are after IBKR costs and German tax, next to buy-and-hold. The last years of data
are locked for crystallize; every backtest counts against you in the deflated Sharpe check, so think
before brute-forcing sweeps. Only the owner puts a crystallized strategy on the paper account.
The owner wants original ideas, not only textbook strategies with new settings: read "Think outside the
box" in docs/LAB.md. Start from a market situation, combine or switch rules by situation, say in the
journal what would prove the idea wrong before you test it, and compare it with its plain parts."""

server = MCPServer("trading-bot-lab", instructions=INSTRUCTIONS)


def _cfg() -> dict:
    return load_config(CONFIG)


_last_agent = {"name": ""}


def _agent(agent: str | None) -> str:
    """The agent's name: as given, else the last name an agent used, else a default."""
    if agent:
        _last_agent["name"] = agent[:40]
    return (agent or _last_agent["name"] or os.environ.get("LAB_AGENT") or "AI agent")[:40]


def _safe(fn, *a, **k) -> dict:
    try:
        return fn(*a, **k)
    except lab.LabError as e:
        return dict(error=str(e))
    except (ValueError, KeyError) as e:
        return dict(error=f"{type(e).__name__}: {e}")


def _tracked(tool: str, agent: str | None, ref, fn, /, *a, **k) -> dict:
    """Run a tool and log it to lab/activity.jsonl, so the app shows it live."""
    who = _agent(agent)
    ref_text = ", ".join(ref) if isinstance(ref, list) else ref
    started = time.time()
    try:
        eid = activity.start(tool, who, ref_text)
    except OSError:
        eid = None
    result = _safe(fn, *a, **k)
    if eid:
        try:
            activity.finish(eid, tool, who, ref_text, result, started)
        except OSError:
            pass
    try:
        return blind.mask(result, _cfg())
    except (OSError, ValueError, KeyError):
        return result


def _un(x):
    """Agents in blind mode write ASSET_k; store the real tickers."""
    try:
        return blind.unmask(x, _cfg())
    except (OSError, ValueError, KeyError):
        return x


@server.tool()
def lab_info(agent: str | None = None) -> dict:
    """Data periods (research and locked holdout), instruments, your remaining daily budget,
    gate thresholds, and the full recipe language (indicators, functions, keys)."""
    def go():
        cfg = _cfg()
        d = lab.Data(cfg, DATA)
        from tradebot import brief
        return dict(**d.describe(), budget_left_today=lab.budget_left(cfg, _agent(agent)),
                    blind_mode=blind.note(cfg), settings=lab.settings(cfg), recipe_language=recipe.building_blocks(),
                    crystallize_explanation_fields=brief.template())
    return _tracked("lab_info", agent, None, go)


@server.tool()
def list_strategies() -> dict:
    """Lab drafts (with their latest research-period result) and library strategies."""
    return _tracked("list_strategies", None, None, lab.list_all)


@server.tool()
def show_strategy(ref: str) -> dict:
    """One draft ("lab:name" or "lab:name/v002") or library version ("momentum/v001")."""
    def go():
        s = lab.load(ref)
        s["params"] = library.plain_params(s["params"])
        return s
    return _tracked("show_strategy", None, ref, go)


@server.tool()
def draft_strategy(name: str, recipe: dict | None = None, base: str | None = None, params: dict | None = None,
                   parent: str | None = None, notes: str = "", sweep: dict | None = None,
                   instruments: list[str] | None = None, agent: str | None = None) -> dict:
    """Save a new draft version. Give a `recipe` (see lab_info), or a built-in `base` with `params`,
    or a `parent` to fork and change only what you pass. `sweep` = {param: [values]} used by the
    robustness checks. `instruments` = tickers to trade (default: all)."""
    return _tracked("draft_strategy", agent, f"lab:{name}", lab.save_draft, name, recipe=_un(recipe), base=base, params=params, parent=parent,
                    notes=_un(notes), sweep_grid=sweep, instruments=_un(instruments), agent=_agent(agent))


@server.tool()
def backtest(refs: list[str], agent: str | None = None) -> dict:
    """Backtest drafts or library versions on the research period, with buy-and-hold for comparison.
    Returns key numbers after costs and tax, the last trades, and the report folder."""
    return _tracked("backtest", agent, refs, lambda: lab.backtest(_cfg(), refs, _agent(agent), lab.Data(_cfg(), DATA)))


@server.tool()
def compare(refs: list[str], agent: str | None = None) -> dict:
    """Side-by-side numbers for several drafts and library versions, best first."""
    return _tracked("compare", agent, refs, lambda: lab.compare(_cfg(), refs, _agent(agent), lab.Data(_cfg(), DATA)))


@server.tool()
def sweep(ref: str, grid: dict | None = None, agent: str | None = None) -> dict:
    """Backtest every combination in `grid` ({param: [values]}, max 400) on the research period.
    Without a grid, varies up to two params by -40%..+40%. Includes a robustness summary."""
    return _tracked("sweep", agent, ref, lambda: lab.run_sweep(_cfg(), ref, _agent(agent), grid, lab.Data(_cfg(), DATA)))


@server.tool()
def walk_forward(ref: str, grid: dict | None = None, agent: str | None = None) -> dict:
    """Re-tune on rolling training windows and trade the next unseen window; reports how often
    the result was positive and beat buy-and-hold."""
    return _tracked("walk_forward", agent, ref, lambda: lab.run_walk_forward(_cfg(), ref, _agent(agent), grid, lab.Data(_cfg(), DATA)))


@server.tool()
def gate_check(ref: str, agent: str | None = None) -> dict:
    """Every promotion check except the locked holdout. Use it before crystallize."""
    return _tracked("gate_check", agent, ref, lambda: lab.gate_checks(_cfg(), ref, _agent(agent), lab.Data(_cfg(), DATA)))


@server.tool()
def crystallize(ref: str, explanation: dict, name: str | None = None, notes: str = "",
                agent: str | None = None) -> dict:
    """Full gate plus one look at the locked holdout. If everything passes, freezes the draft as
    strategies/<name>/vNNN.yaml with a report card and a strategy brief for the owner.
    `explanation` is required, with these fields (plain words, for a reader who doesn't code):
    headline, idea, why_it_works, inspiration (existing strategies/papers and what you took; name
    library refs like rsi_mean_reversion/v001), what_we_tried (versions and dead ends),
    when_it_struggles. Each recipe gets one holdout look; each family a few."""
    return _tracked("crystallize", agent, ref, lambda: lab.crystallize(_cfg(), ref, _agent(agent), name, _un(notes), lab.Data(_cfg(), DATA),
                                         _un(explanation)))


@server.tool()
def gatekeeper_replay(refs: list[str], agent: str | None = None) -> dict:
    """Replay strategies over the research years, one decision a week: what proceeding, holding new
    buys for a week, or going to cash would have earned over the next weeks. Saves the labelled
    situations (training data for the gatekeeper) and scores the rule and classic-model baselines."""
    from tradebot import gatekeeper
    return _tracked("gatekeeper_replay", agent, refs,
                    lambda: gatekeeper.run_replay(_cfg(), refs, lab.Data(_cfg(), DATA), _agent(agent)))


@server.tool()
def lab_journal(text: str, ref: str | None = None, agent: str | None = None) -> dict:
    """Write a note: the idea, what you tried, why you changed it. Shown in the app and in report cards."""
    return _tracked("lab_journal", agent, ref, lab.journal, _agent(agent), _un(text), ref)


@server.tool()
def read_journal(limit: int = 30) -> dict:
    """The latest lab journal entries from all agents."""
    return _tracked("read_journal", None, None, lambda: dict(entries=lab.read_journal(limit)))


@server.tool()
def paper_status() -> dict:
    """Read-only: which strategy the paper account trades and its latest tracking numbers."""
    def go():
        from pathlib import Path

        import pandas as pd
        cfg = _cfg()
        out = dict(enabled=bool(cfg.get("ibkr", {}).get("enabled")), strategy=cfg.get("ibkr", {}).get("strategy"))
        snaps = sorted(Path("paper").glob("*.csv"))
        for p in snaps[-3:]:
            df = pd.read_csv(p)
            out[p.name] = df.tail(5).astype(str).to_dict("records")
        return out
    return _tracked("paper_status", None, None, go)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--http", action="store_true")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    if not a.http:
        server.run("stdio")
        return
    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings
    token = os.environ.get("LAB_MCP_TOKEN", "")
    if len(token) < 16:
        raise SystemExit("Set LAB_MCP_TOKEN (at least 16 characters) in .env before serving over HTTP.")
    app = server.streamable_http_app(host=a.host, transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=False))

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            got = headers.get(b"authorization", b"").decode()
            if hmac.compare_digest(got, f"Bearer {token}"):
                activity.seen((scope.get("client") or ("", 0))[0])
            else:
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"Missing or wrong token"})
                return
        await app(scope, receive, send)

    uvicorn.run(guarded, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
