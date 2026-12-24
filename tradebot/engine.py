"""A small, transparent backtester for daily or hourly candles.

Each instrument is a sleeve with its own euro cash. The sleeve is either fully
invested (whole shares) or in cash. Signals from candle t's close are traded at
the next candle's open (the next day, or the next hour) with slippage and IBKR fees. US trades convert EUR<->USD at the
EURUSD rate and pay the FX conversion fee. Every round trip is one tax lot in EUR,
using the exchange rate on the buy date and on the sell date, as German tax law does.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import bars
from .costs import affordable_shares, commission, fill_price, fx_fee_usd
from .strategies import signal_for


@dataclass
class SleeveResult:
    equity: pd.Series
    trades: list = field(default_factory=list)
    lots: list = field(default_factory=list)
    fees_eur: float = 0.0


def run_sleeve(inst: dict, df: pd.DataFrame, fx: pd.Series | None, strategy: str,
               params: dict | None, cash_eur: float, costs: dict,
               close_at_end: bool = True, start=None, end=None) -> SleeveResult:
    """Backtest one instrument. `start`/`end` limit trading to a date window; signals
    still use the history before `start` (they only look backwards), so indicators are
    warmed up on day one of the window."""
    venue = inst["venue"]
    is_usd = venue == "US"
    if end is not None:
        df = df.loc[:bars.window_end(end)]
    target = signal_for(strategy, df, params).shift(1).fillna(0.0)  # trade the next open
    if start is not None:
        df = df.loc[pd.Timestamp(start):]
        target = target.loc[df.index]
    rate_s = (fx.reindex(df.index).ffill().bfill() if is_usd else pd.Series(1.0, index=df.index))

    dates = df.index
    opens, closes = df["Open"].to_numpy(), df["Close"].to_numpy()
    want_arr, rate = target.to_numpy(), rate_s.to_numpy()
    equity = np.empty(len(dates))
    shares, lot = 0, None
    res = SleeveResult(equity=pd.Series(dtype=float))

    def sell(i, raw_price, reason):
        nonlocal shares, cash_eur, lot
        px = fill_price(raw_price, "SELL", costs)
        fee = commission(venue, shares, px, costs)
        fx_fee = fx_fee_usd(shares * px, costs) if is_usd else 0.0
        proceeds_eur = (shares * px - fee - fx_fee) / rate[i]
        cash_eur += proceeds_eur
        res.fees_eur += (fee + fx_fee) / rate[i]
        res.trades.append(dict(date=dates[i], instrument=inst["name"], side="SELL", shares=shares,
                               price=round(px, 4), currency="USD" if is_usd else "EUR",
                               fees=round(fee + fx_fee, 2), eurusd=round(rate[i], 5) if is_usd else None,
                               cash_flow_eur=round(proceeds_eur, 2), reason=reason))
        res.lots.append(dict(instrument=inst["name"], kind=inst["kind"], buy_date=lot["date"],
                             sell_date=dates[i], shares=shares, cost_eur=round(lot["cost_eur"], 2),
                             proceeds_eur=round(proceeds_eur, 2),
                             gain_eur=round(proceeds_eur - lot["cost_eur"], 2)))
        shares, lot = 0, None

    for i in range(len(dates)):
        want = want_arr[i]
        if want > 0 and shares == 0:
            px = fill_price(opens[i], "BUY", costs)
            n = affordable_shares(cash_eur * rate[i], px, venue, costs)
            if n > 0:
                fee = commission(venue, n, px, costs)
                fx_fee = fx_fee_usd(n * px, costs) if is_usd else 0.0
                cost_eur = (n * px + fee + fx_fee) / rate[i]
                cash_eur -= cost_eur
                shares = n
                lot = dict(date=dates[i], cost_eur=cost_eur)
                res.fees_eur += (fee + fx_fee) / rate[i]
                res.trades.append(dict(date=dates[i], instrument=inst["name"], side="BUY", shares=n,
                                       price=round(px, 4), currency="USD" if is_usd else "EUR",
                                       fees=round(fee + fx_fee, 2),
                                       eurusd=round(rate[i], 5) if is_usd else None,
                                       cash_flow_eur=round(-cost_eur, 2), reason="signal"))
        elif want == 0 and shares > 0:
            sell(i, opens[i], "signal")
        equity[i] = cash_eur + shares * closes[i] / rate[i]

    if close_at_end and shares > 0 and len(dates):
        sell(len(dates) - 1, closes[-1], "close_at_end")
        equity[-1] = cash_eur
    res.equity = pd.Series(equity, index=dates)
    return res


BENCHMARK = dict(ref="buy_and_hold", base="buy_and_hold", params={})


def run_portfolio(cfg: dict, prices: dict, fx: pd.Series | None, spec: dict,
                  start=None, end=None) -> dict:
    """`spec` is a strategy version from tradebot.library.load() (ref, base, params).
    `start`/`end` restrict trading to a date window (used for out-of-sample tests)."""
    insts = cfg["instruments"]
    slice_eur = cfg["backtest"]["initial_cash_eur"] / len(insts)
    sleeves = {inst["name"]: run_sleeve(inst, prices[inst["yahoo"]], fx, spec["base"], spec["params"],
                                        slice_eur, cfg["costs"], cfg["backtest"]["close_at_end"], start, end)
               for inst in insts}
    # Xetra and US calendars differ: align on all dates, carry values forward.
    eq = pd.concat({k: v.equity for k, v in sleeves.items()}, axis=1).sort_index()
    eq = eq.ffill().fillna(slice_eur)
    return dict(
        strategy=spec["ref"],
        equity=eq.sum(axis=1),
        sleeves=eq,
        trades=pd.DataFrame([t for s in sleeves.values() for t in s.trades]),
        lots=pd.DataFrame([l for s in sleeves.values() for l in s.lots]),
        fees_eur=sum(s.fees_eur for s in sleeves.values()),
    )


def run(cfg: dict, prices: dict, fx: pd.Series | None, spec: dict, start=None, end=None) -> dict:
    """Backtest a strategy version (sleeve mode) or a portfolio version (shared cash)."""
    if spec.get("kind") == "portfolio":
        from .portfolio import run_book
        return run_book(cfg, prices, fx, spec, start, end)
    return run_portfolio(cfg, prices, fx, spec, start, end)
