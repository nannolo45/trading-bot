"""Paper trading for Interactive Brokers via ib_async.

Safety rails (all always on):
- Does nothing unless `ibkr.enabled: true` in config.yaml.
- Refuses the live-trading ports (7496 TWS, 4001 Gateway, and 7498/4003 used by the
  ib-gateway Docker image).
- Refuses any account whose id does not start with "DU" (IBKR paper accounts do).
- Without --execute it only prints the orders it would send.
- Order checks: a maximum value per order, a maximum number of orders per run, and
  every order is a limit order no more than `max_price_deviation_pct` away from the
  last close, so a big overnight gap can't fill at a silly price.

It trades either a strategy version (each instrument gets an equal slice, as in the
simple backtest) or a portfolio version ("portfolio:core/v002"), which uses the same
sizing, cash limit and risk rules as the portfolio backtest:
- stop-losses are placed at IBKR as real GTC stop orders, so they work during the
  day even if the NAS is off,
- the kill switch state is kept in paper/risk_state.json and must be switched back
  on in the app.

Intended use: run once per trading day before the markets open (for example 08:30
German time). That matches the backtest, which trades at the next open on
yesterday's closing signal. Orders sent while the market is closed wait for the open.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import library, portfolio, risk
from .data import FX_TICKER, download_many, enough, load_prices
from .strategies import signal_for

LIVE_PORTS = {7496, 4001, 7498, 4003}
STATE_FILE = Path("paper") / "risk_state.json"
STOP_REF = "tradebot-stop"
ORDER_REF = "tradebot"
ORDER_DEFAULTS = {"max_order_eur": 10_000.0, "max_orders_per_run": 10, "max_price_deviation_pct": 5.0}


# ------------------------------------------------------------------ state --
def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"peak_eur": None, "last_nlv_eur": None, "killed": False, "killed_reason": "",
            "blocked": [], "high_since_entry": {}}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")


def rearm_kill_switch() -> None:
    """Called from the app: switch the kill switch back on and reset the peak."""
    state = load_state()
    state.update(killed=False, killed_reason="", peak_eur=state.get("last_nlv_eur"))
    save_state(state)


# ----------------------------------------------------------------- market --
def _contract(ib, inst: dict):
    """The IBKR contract for an instrument. On Xetra, IBKR lists shares under the exchange code
    IBIS and funds under IBIS2, so the other code is tried when the first isn't known."""
    from ib_async import Stock

    first = inst["ibkr"]["exchange"]
    for exchange in [first, *({"IBIS": ["IBIS2"], "IBIS2": ["IBIS"]}.get(first, []))]:
        c = Stock(**{**inst["ibkr"], "exchange": exchange})
        ib.qualifyContracts(c)
        if c.conId:
            return c
    raise SystemExit(f"Not trading: IBKR doesn't know {inst['name']} ({inst['ibkr']['symbol']}, {first}). "
                     "Check its symbol.")


def _history(ib, contract, inst: dict, dividends: bool = False) -> pd.DataFrame:
    """Two years of daily candles. `dividends` adds dividends back, as Yahoo's prices do: needed
    to compare a fund that pays them out with one that doesn't."""
    bars = ib.reqHistoricalData(contract, endDateTime="", durationStr="2 Y",
                                barSizeSetting="1 day", whatToShow="ADJUSTED_LAST" if dividends else "TRADES", useRTH=True)
    if bars:
        return pd.DataFrame([dict(Open=b.open, High=b.high, Low=b.low, Close=b.close) for b in bars],
                            index=pd.to_datetime([b.date for b in bars]))
    # No IBKR market data subscription yet: fall back to Yahoo daily bars.
    print(f"  no IBKR history for {inst['name']}, using Yahoo data instead")
    start = (pd.Timestamp.today() - pd.DateOffset(years=2)).strftime("%Y-%m-%d")
    return load_prices(inst["yahoo"], start, None, refresh=True)


def _eurusd(ib) -> float:
    from ib_async import Forex

    pair = Forex("EURUSD")
    ib.qualifyContracts(pair)
    bars = ib.reqHistoricalData(pair, endDateTime="", durationStr="5 D", barSizeSetting="1 day",
                                whatToShow="MIDPOINT", useRTH=True)
    if bars:
        return bars[-1].close
    start = (pd.Timestamp.today() - pd.DateOffset(days=10)).strftime("%Y-%m-%d")
    return float(load_prices(FX_TICKER, start, None, refresh=True)["Close"].iloc[-1])


# ------------------------------------------------------------------- plan --
def _strategy_orders(cfg, spec, frames, held, eurusd, nlv, fraction) -> list[dict]:
    insts = cfg["instruments"]
    sleeve_eur = nlv * fraction / len(insts)
    out = []
    for inst, df in zip(insts, frames):
        want = signal_for(spec["base"], df, spec["params"]).iloc[-1]
        last = float(df["Close"].iloc[-1])
        budget = sleeve_eur * (eurusd if inst["venue"] == "US" else 1.0)
        target = math.floor(budget / last) if want > 0 else 0
        out.append(dict(inst=inst, want=want, last=last, held=held.get(inst["name"], 0), target=target))
    return out


def _shortlist(ib, account: str, spec: dict, insts: list[dict]) -> tuple[list, list, list, list]:
    """For a portfolio that ranks a whole stock list: rank it on Yahoo's daily prices (IBKR limits
    how much history can be asked for), then go on with only the stocks to buy and the ones held.
    Returns (instruments, contracts, prices, signals)."""
    start = (pd.Timestamp.today() - pd.DateOffset(years=2)).strftime("%Y-%m-%d")
    tickers = [i["yahoo"] for i in insts]
    prices = enough(download_many(tickers, start), tickers)
    index = portfolio.market_ticker(spec)
    market = download_many([index], start).get(index) if index else None
    insts = [i for i in insts if i["yahoo"] in prices]
    frames = [prices[i["yahoo"]] for i in insts]
    sigs = portfolio.signals(spec, frames, market)
    held = {p.contract.symbol for p in ib.positions(account)
            if p.position and getattr(p.contract, "currency", "USD") == "USD"}
    out = []
    for inst, df, sig in zip(insts, frames, sigs):
        mine = inst["ibkr"]["symbol"] in held
        if not mine and sig.iloc[-1] < 1:
            continue
        try:
            out.append((inst, _contract(ib, inst), df, sig))
        except SystemExit as e:
            if mine:
                raise
            print(f"  Left out: {e}")
    print(f"  ranked {len(insts)} stocks: {sum(s.iloc[-1] >= 1 for s in sigs)} to hold"
          + ("" if any(s.iloc[-1] > 0 for s in sigs) else " (the market rule says stay in cash)"))
    return tuple(list(x) for x in zip(*out)) if out else ([], [], [], [])


def _portfolio_orders(cfg, spec, frames, sigs, held, eurusd, cash_eur, state, kill_reason) -> list[dict]:
    insts = cfg["instruments"]
    n = len(insts)
    want, score, vol = np.zeros(n), np.zeros(n), np.zeros(n)
    for i, df in enumerate(frames):
        x = portfolio.instrument_inputs(spec, df, sigs[i])
        # inputs are shifted by one day for the backtest; for tomorrow's open use today's values
        want[i] = sigs[i].iloc[-1]
        lb = int(spec["ranking"]["lookback"])
        score[i] = want[i] if spec.get("universe") else \
            df["Close"].iloc[-1] / df["Close"].iloc[-1 - lb] - 1 if len(df) > lb else np.nan
        vol[i] = x["vol"].shift(-1).iloc[-2] if len(x) > 1 else np.nan
    shares = np.array([held.get(i["name"], 0) for i in insts])
    last = np.array([float(df["Close"].iloc[-1]) for df in frames])
    rate = np.array([eurusd if i["venue"] == "US" else 1.0 for i in insts])
    blocked = True if kill_reason else {k for k, inst in enumerate(insts) if inst["name"] in state["blocked"]}
    orders = portfolio.plan_orders(spec, cfg["costs"], [i["venue"] for i in insts], want, score, vol,
                                   shares, last, rate, np.ones(n, dtype=bool), cash_eur, blocked_buys=blocked)
    return [dict(inst=inst, want=want[k], last=last[k], held=int(shares[k]),
                 target=int(shares[k] + orders.get(k, 0))) for k, inst in enumerate(insts)]


# -------------------------------------------------------------------- run --
def run_paper(cfg: dict, execute: bool = False) -> dict:
    """Plan (and with execute=True send) today's orders. Returns a summary for logs and alerts."""
    icfg = dict(cfg["ibkr"])
    # In Docker the gateway runs in its own container: docker-compose sets these.
    icfg["host"] = os.environ.get("IBKR_HOST", icfg["host"])
    icfg["port"] = int(os.environ.get("IBKR_PORT", icfg["port"]))
    if not icfg.get("enabled"):
        raise SystemExit("IBKR trading is off. Set ibkr.enabled: true in config.yaml once your "
                         "paper account and TWS/IB Gateway are set up (see README).")
    if int(icfg["port"]) in LIVE_PORTS:
        raise SystemExit(f"Port {icfg['port']} is a LIVE trading port. This tool only trades paper accounts.")
    limits = {**ORDER_DEFAULTS, **(icfg.get("orders") or {})}
    spec = portfolio.load_any(icfg["strategy"])
    cfg = portfolio.config_for(cfg, spec)          # a portfolio may bring its own instruments
    mismatch = library.instrument_mismatch(spec, cfg["instruments"])
    if mismatch:
        raise SystemExit("Not trading: " + mismatch)

    from ib_async import IB, LimitOrder, StopOrder

    ib = IB()
    ib.connect(icfg["host"], int(icfg["port"]), clientId=int(icfg["client_id"]), readonly=not execute)
    result = {"time": datetime.now().isoformat(timespec="seconds"), "execute": execute,
              "orders": [], "skipped": [], "stops": [], "kill_switch": None}
    try:
        accounts = ib.managedAccounts()
        if not accounts or not all(a.startswith("DU") for a in accounts):
            raise SystemExit(f"Connected accounts {accounts} do not look like paper accounts (DU...). Stopping.")
        account = accounts[0]
        summary = {v.tag: v for v in ib.accountSummary(account)}
        nlv = float(summary["NetLiquidation"].value)
        cash_eur = float(summary["TotalCashValue"].value) if "TotalCashValue" in summary else nlv
        base_ccy = summary["NetLiquidation"].currency
        if base_ccy != "EUR":
            print(f"Note: account base currency is {base_ccy}; sizing assumes EUR.")
        eurusd = _eurusd(ib)
        insts = cfg["instruments"]
        ranked = bool(spec.get("universe"))
        if ranked:
            insts, contracts, frames, sigs = _shortlist(ib, account, spec, insts)
            cfg = {**cfg, "instruments": insts}
        else:
            contracts = [_contract(ib, inst) for inst in insts]
        positions = {p.contract.conId: p for p in ib.positions(account)}
        held = {inst["name"]: int(positions[c.conId].position) if c.conId in positions else 0
                for inst, c in zip(insts, contracts)}
        avg_cost = {inst["name"]: float(positions[c.conId].avgCost) if c.conId in positions else 0.0
                    for inst, c in zip(insts, contracts)}
        others = [p.contract.symbol for p in positions.values()
                  if p.position and p.contract.conId not in {c.conId for c in contracts}]
        if others:
            result["not_managed"] = others
            print(f"  Also in the account, but not part of {icfg['strategy']}: {', '.join(others)}. "
                  "The bot leaves them alone; sell them yourself to free the money.")
        if not ranked:
            frames = [_history(ib, c, inst, dividends=bool(spec.get("rotation"))) for inst, c in zip(insts, contracts)]
        from .recipe import set_market  # recipes may refer to other instruments
        set_market({inst["yahoo"]: df for inst, df in zip(insts, frames)})

        is_pf = spec.get("kind") == "portfolio"
        if is_pf and not ranked:
            sigs = portfolio.signals(spec, frames)
        state = load_state()
        r = risk.settings(spec) if is_pf else risk.RISK_DEFAULTS

        # A position that had a stop order, wasn't meant to be sold, and is now gone was
        # stopped out: don't buy it back until its signal turns off and on again.
        for name, last in state.get("last", {}).items():
            stopped = last.get("stop") and last.get("held", 0) > 0 and last.get("target", 0) > 0 \
                and held.get(name, 0) == 0
            if stopped and name not in state["blocked"] and r["reentry"] == "signal_reset":
                state["blocked"].append(name)
                result.setdefault("stopped_out", []).append(name)
        if is_pf:
            still_on = {inst["name"] for inst, sig in zip(insts, sigs) if sig.iloc[-1] > 0}
            known = still_on if ranked else still_on | (set(state["blocked"]) - {i["name"] for i in insts})
            state["blocked"] = [name for name in state["blocked"] if name in known]

        # kill switch
        kill_reason = state.get("killed_reason") if state.get("killed") else None
        if is_pf and not kill_reason:
            peak = max(state.get("peak_eur") or nlv, nlv)
            why = risk.kill_switch_check(r, nlv, state.get("last_nlv_eur"), peak)
            state["peak_eur"] = peak
            if why:
                kill_reason = why
                state.update(killed=True, killed_reason=why)
                result["kill_switch"] = why
        state["last_nlv_eur"] = nlv

        print(f"Account {account}: net liquidation {nlv:,.2f} {base_ccy}, cash {cash_eur:,.2f}, "
              f"EURUSD {eurusd:.4f}, trading {spec['ref']}")
        if kill_reason:
            print(f"  KILL SWITCH is on ({kill_reason}): no new buys"
                  + (", selling everything" if r["kill_switch_action"] == "flatten" else "")
                  + ". Switch it back on in the app.")

        if is_pf:
            plan = _portfolio_orders(cfg, spec, frames, sigs, held, eurusd, cash_eur, state, kill_reason)
            if kill_reason and r["kill_switch_action"] == "flatten":
                for p in plan:
                    p["target"] = 0
        else:
            plan = _strategy_orders(cfg, spec, frames, held, eurusd, nlv, float(icfg.get("capital_fraction", 1.0)))

        sent = 0
        # sells first, so their money is on its way before the buys
        for p, contract in sorted(zip(plan, contracts), key=lambda x: x[0]["target"] >= x[0]["held"]):
            inst, delta = p["inst"], p["target"] - p["held"]
            print(f"  {inst['name']:<40} signal={'IN ' if p['want'] > 0 else 'OUT'} "
                  f"held={p['held']:>6} target={p['target']:>6} order={delta:+d}")
            if delta == 0:
                continue
            rate = eurusd if inst["venue"] == "US" else 1.0
            value_eur = abs(delta) * p["last"] / rate
            dev = limits["max_price_deviation_pct"] / 100
            limit_px = round(p["last"] * (1 + dev if delta > 0 else 1 - dev), 2)
            order_info = dict(instrument=inst["name"], side="BUY" if delta > 0 else "SELL", shares=abs(delta),
                              limit=limit_px, value_eur=round(value_eur, 2))
            if value_eur > limits["max_order_eur"]:
                result["skipped"].append({**order_info, "why": f"over max_order_eur {limits['max_order_eur']:,.0f}"})
                print(f"    SKIPPED: order value {value_eur:,.0f} EUR is over the limit")
                continue
            if sent >= limits["max_orders_per_run"]:
                result["skipped"].append({**order_info, "why": "max_orders_per_run reached"})
                print("    SKIPPED: too many orders in one run")
                continue
            sent += 1
            result["orders"].append(order_info)
            if execute:
                order = LimitOrder(order_info["side"], abs(delta), limit_px)
                order.tif, order.orderRef = "DAY", ORDER_REF
                trade = ib.placeOrder(contract, order)
                ib.sleep(1)
                order_info["status"] = trade.orderStatus.status
                print(f"    sent (limit {limit_px}): {trade.orderStatus.status}")

        # stop-loss orders at IBKR, refreshed every run
        if is_pf and any(r[k] for k in ("stop_loss_pct", "trailing_stop_pct", "atr_stop_mult")):
            highs = state.setdefault("high_since_entry", {})
            for k, (p, df) in enumerate(zip(plan, frames)):
                name = p["inst"]["name"]
                # Only shares already held get a stop (a stop for shares still being bought
                # could open a short if the buy doesn't fill). New buys get theirs next run.
                keep = min(p["target"], p["held"])
                if keep <= 0:
                    highs.pop(name, None)
                    continue
                highs[name] = max(float(highs.get(name, 0.0)), float(df["Close"].iloc[-1]))
                level = risk.stop_level(r, avg_cost[name] or p["last"], highs[name],
                                        float(risk.atr(df).iloc[-1]))
                if level <= 0:
                    continue
                result["stops"].append(dict(instrument=name, shares=keep, stop=round(level, 2), _k=k))
                print(f"    stop for {keep} {name} at {level:.2f}")
            if execute:
                for t in ib.openTrades():
                    if getattr(t.order, "orderRef", "") == STOP_REF:
                        ib.cancelOrder(t.order)
                for st_ in result["stops"]:
                    o = StopOrder("SELL", st_["shares"], st_["stop"])
                    o.tif, o.orderRef = "GTC", STOP_REF
                    ib.placeOrder(contracts[st_["_k"]], o)
        for st_ in result["stops"]:
            st_.pop("_k", None)

        stop_names = {x["instrument"] for x in result["stops"]}
        state["last"] = {p["inst"]["name"]: dict(held=int(p["held"]), target=int(p["target"]),
                                                 stop=p["inst"]["name"] in stop_names) for p in plan}
        if execute or not STATE_FILE.exists():
            save_state(state)
        if not execute:
            print("Dry run: no orders sent. Add --execute to send them to the paper account.")
        return result
    finally:
        ib.disconnect()
