"""Compare the IBKR paper account with what the backtest says should have happened.

Every trading evening (after the US close) the scheduler calls `snapshot()`, which
saves into paper/:
    equity.csv     date, net liquidation, cash (EUR)
    positions.csv  date, instrument, shares, average cost, market value
    fills.csv      every execution with price, commission and whether it was a stop

`compare()` then re-runs the pinned strategy/portfolio version from the first
snapshot day with the same starting money (the "shadow backtest") and reports:
    - both equity curves and the tracking gap (paper vs shadow, in %),
    - trades the backtest made that the account didn't (missed) and the reverse (extra),
    - slippage per fill against the day's open the backtest assumed,
    - actual against modelled fees,
    - a suggested slippage_bps for config.yaml once there are enough fills.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import portfolio
from .costs import commission, fx_fee_usd
from .engine import run

PAPER = Path("paper")


def _append(path: Path, rows: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    if path.exists():
        old = pd.read_csv(path)
        rows = pd.concat([old, rows], ignore_index=True)
    rows = rows.drop_duplicates(subset=key, keep="last")
    path.parent.mkdir(exist_ok=True)
    rows.to_csv(path, index=False)
    return rows


def snapshot(cfg: dict, ib=None) -> dict:
    """Save today's account value, positions and new fills. `ib` may be an open connection."""
    cfg = portfolio.paper_config(cfg)
    icfg = cfg["ibkr"]
    own = ib is None
    if own:
        from ib_async import IB
        from .ibkr import LIVE_PORTS
        port = int(os.environ.get("IBKR_PORT", icfg["port"]))
        if port in LIVE_PORTS:
            raise SystemExit("Live port: paper tracking only reads paper accounts.")
        ib = IB()
        ib.connect(os.environ.get("IBKR_HOST", icfg["host"]), port, clientId=int(icfg["client_id"]) + 1,
                   readonly=True)
    try:
        accounts = ib.managedAccounts()
        if not accounts or not all(a.startswith("DU") for a in accounts):
            raise SystemExit(f"Accounts {accounts} are not paper accounts.")
        acct = accounts[0]
        summary = {v.tag: v for v in ib.accountSummary(acct)}
        today = datetime.now().strftime("%Y-%m-%d")
        nlv = float(summary["NetLiquidation"].value)
        cash = float(summary["TotalCashValue"].value) if "TotalCashValue" in summary else np.nan
        _append(PAPER / "equity.csv", pd.DataFrame([dict(date=today, nlv_eur=nlv, cash_eur=cash)]), ["date"])

        by_symbol = {i["ibkr"]["symbol"]: i["name"] for i in cfg["instruments"]}
        pos = pd.DataFrame([dict(date=today, instrument=by_symbol.get(p.contract.symbol, p.contract.symbol),
                                 shares=p.position, avg_cost=p.avgCost) for p in ib.positions(acct)])
        if len(pos):
            _append(PAPER / "positions.csv", pos, ["date", "instrument"])

        fills = []
        for f in ib.fills():
            e, c = f.execution, f.commissionReport
            fills.append(dict(
                exec_id=e.execId, time=pd.Timestamp(e.time).tz_localize(None) if pd.Timestamp(e.time).tzinfo is None
                else pd.Timestamp(e.time).tz_convert("Europe/Berlin").tz_localize(None),
                instrument=by_symbol.get(f.contract.symbol, f.contract.symbol),
                side="BUY" if e.side in ("BOT", "BUY") else "SELL", shares=float(e.shares), price=float(e.price),
                commission=float(getattr(c, "commission", 0) or 0), commission_ccy=getattr(c, "currency", ""),
                stop=getattr(e, "orderRef", "") == "tradebot-stop" or getattr(f, "orderRef", "") == "tradebot-stop"))
        if fills:
            _append(PAPER / "fills.csv", pd.DataFrame(fills), ["exec_id"])
        return dict(date=today, nlv_eur=nlv, positions=len(pos), new_fills=len(fills))
    finally:
        if own:
            ib.disconnect()


def compare(cfg: dict, prices: dict, fx) -> dict | None:
    """Shadow backtest since the first snapshot, and the differences. None without data.
    `prices` must cover portfolio.paper_config(cfg)["instruments"]."""
    cfg = portfolio.paper_config(cfg)
    eq_path = PAPER / "equity.csv"
    if not eq_path.exists():
        return None
    paper_eq = pd.read_csv(eq_path, parse_dates=["date"]).set_index("date")["nlv_eur"].sort_index()
    if len(paper_eq) < 2:
        return None
    start = paper_eq.index[0]
    spec = portfolio.load_any(cfg["ibkr"]["strategy"])
    shadow_cfg = {**cfg, "backtest": {**cfg["backtest"], "initial_cash_eur": float(paper_eq.iloc[0]),
                                      "close_at_end": False}}
    bt = run(shadow_cfg, prices, fx, spec, start=start + pd.Timedelta(days=1))
    shadow = bt["equity"]
    both = pd.DataFrame({"paper": paper_eq, "backtest": shadow}).sort_index().ffill().dropna()
    both.loc[start] = [paper_eq.iloc[0], paper_eq.iloc[0]]
    both = both.sort_index()
    gap = (both["paper"].iloc[-1] / both["backtest"].iloc[-1] - 1) * 100

    fills = pd.read_csv(PAPER / "fills.csv", parse_dates=["time"]) if (PAPER / "fills.csv").exists() \
        else pd.DataFrame(columns=["time", "instrument", "side", "shares", "price", "commission", "stop"])
    fills["day"] = pd.to_datetime(fills["time"]).dt.normalize()
    bt_trades = bt["trades"].copy()
    if len(bt_trades):
        bt_trades["day"] = pd.to_datetime(bt_trades["date"]).dt.normalize()
    key_f = set(zip(fills["day"], fills["instrument"], fills["side"]))
    key_b = set(zip(bt_trades["day"], bt_trades["instrument"], bt_trades["side"])) if len(bt_trades) else set()
    missed = sorted(key_b - key_f)
    extra = sorted(k for k in key_f - key_b)

    # slippage: fill against that day's open (what the backtest assumed), positive = worse
    inst = {i["name"]: i for i in cfg["instruments"]}
    rows = []
    for _, f in fills.iterrows():
        i = inst.get(f["instrument"])
        if i is None:
            continue
        df = prices.get(i["yahoo"])
        if df is None or f["day"] not in df.index:
            continue
        open_px = df.loc[f["day"], "Open"]
        sign = 1 if f["side"] == "BUY" else -1
        model_fee = commission(i["venue"], f["shares"], f["price"], cfg["costs"])
        if i["venue"] == "US":
            model_fee += fx_fee_usd(f["shares"] * f["price"], cfg["costs"])
        rows.append(dict(day=f["day"].date(), instrument=f["instrument"], side=f["side"], shares=f["shares"],
                         fill=f["price"], open=round(open_px, 4),
                         slippage_bps=round(sign * (f["price"] / open_px - 1) * 10_000, 1),
                         fee=f["commission"], modelled_fee=round(model_fee, 2), stop=bool(f.get("stop", False))))
    slip = pd.DataFrame(rows)
    normal = slip[~slip["stop"]] if len(slip) else slip
    suggested = float(max(0.0, normal["slippage_bps"].median())) if len(normal) >= 5 else None
    return dict(
        curves=both, tracking_gap_pct=round(gap, 2), days=len(both),
        missed=[dict(day=str(d.date()), instrument=n, side=s) for d, n, s in missed],
        extra=[dict(day=str(d.date()), instrument=n, side=s) for d, n, s in extra],
        fills=slip,
        fees_actual=round(float(slip["fee"].sum()), 2) if len(slip) else 0.0,
        fees_modelled=round(float(slip["modelled_fee"].sum()), 2) if len(slip) else 0.0,
        suggested_slippage_bps=round(suggested, 1) if suggested is not None else None,
        strategy=spec["ref"],
    )


def summary_text(report: dict) -> str:
    c = report["curves"]
    lines = [f"Paper €{c['paper'].iloc[-1]:,.0f} vs backtest €{c['backtest'].iloc[-1]:,.0f} "
             f"(gap {report['tracking_gap_pct']:+.2f}%) over {report['days']} days"]
    if report["missed"]:
        lines.append(f"Missed trades: {len(report['missed'])}")
    if report["extra"]:
        lines.append(f"Extra trades: {len(report['extra'])}")
    if len(report["fills"]):
        lines.append(f"Median slippage {report['fills']['slippage_bps'].median():.1f} bps; fees "
                     f"€{report['fees_actual']:.2f} actual vs €{report['fees_modelled']:.2f} modelled")
    return "\n".join(lines)
