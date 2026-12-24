"""Risk controls for portfolio versions: stop-losses, position caps and a kill switch.

Settings live under `risk:` in a portfolio version (all off when 0 / missing):

    risk:
      stop_loss_pct: 0           # sell if the price falls this % below the average entry price
      trailing_stop_pct: 0       # sell if it falls this % below the highest close since entry
      atr_stop_mult: 0           # sell if it falls N x ATR(14) below the highest close since entry
      reentry: signal_reset      # after a stop: wait until the signal turns off and on again
      hard_position_cap: false   # trim any position above limits.max_position_pct at once
      kill_switch_drawdown_pct: 0   # account this % below its peak -> kill switch
      kill_switch_daily_loss_pct: 0 # account lost this % in one day -> kill switch
      kill_switch_action: stop_buys # stop_buys | flatten (sell everything)
      rearm_days: 20             # backtest only: switch back on after N trading days
                                 # (live: you switch it back on in the app)

How stops are simulated on daily bars, cautiously: the stop level is fixed from
information up to yesterday. If today's open is already below it, the position is
sold at the open (a gap); otherwise, if today's low touches it, it is sold at the
stop price. On hourly candles the same check runs every hour, ATR(14) covers 14
hours, and the kill switch's daily loss and re-arm days still count trading days. Slippage and fees are added as for any trade.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import bars

RISK_DEFAULTS = {
    "stop_loss_pct": 0.0,
    "trailing_stop_pct": 0.0,
    "atr_stop_mult": 0.0,
    "reentry": "signal_reset",
    "hard_position_cap": False,
    "kill_switch_drawdown_pct": 0.0,
    "kill_switch_daily_loss_pct": 0.0,
    "kill_switch_action": "stop_buys",
    "rearm_days": 20,
}


def settings(spec: dict) -> dict:
    return {**RISK_DEFAULTS, **(spec.get("risk") or {})}


def active(spec: dict) -> bool:
    r = settings(spec)
    return any(r[k] for k in ("stop_loss_pct", "trailing_stop_pct", "atr_stop_mult",
                              "kill_switch_drawdown_pct", "kill_switch_daily_loss_pct", "hard_position_cap"))


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.rolling(period).mean()


def stop_level(r: dict, entry_px: float, high_since_entry: float, atr_now: float) -> float:
    """Highest of the active stop levels (in the instrument's currency), or 0 if none."""
    levels = [0.0]
    if r["stop_loss_pct"]:
        levels.append(entry_px * (1 - r["stop_loss_pct"] / 100))
    if r["trailing_stop_pct"]:
        levels.append(high_since_entry * (1 - r["trailing_stop_pct"] / 100))
    if r["atr_stop_mult"] and np.isfinite(atr_now):
        levels.append(high_since_entry - r["atr_stop_mult"] * atr_now)
    return max(levels)


def kill_switch_check(r: dict, equity_prev: float, equity_prev2: float | None, peak: float) -> str | None:
    """Reason string if the kill switch should fire, else None."""
    if r["kill_switch_drawdown_pct"] and peak > 0 and equity_prev <= peak * (1 - r["kill_switch_drawdown_pct"] / 100):
        return f"drawdown {100 * (equity_prev / peak - 1):.1f}% from peak"
    if r["kill_switch_daily_loss_pct"] and equity_prev2 and \
            equity_prev <= equity_prev2 * (1 - r["kill_switch_daily_loss_pct"] / 100):
        return f"daily loss {100 * (equity_prev / equity_prev2 - 1):.1f}%"
    return None


class RiskManager:
    """Used by portfolio.run_book once per candle, before the strategy's own orders."""

    def __init__(self, spec: dict, dates, frames: list[pd.DataFrame]):
        self.r = settings(spec)
        self.on = active(spec)
        n = len(frames)
        self.highs = np.column_stack([f["High"].reindex(dates).to_numpy() for f in frames])
        self.lows = np.column_stack([f["Low"].reindex(dates).to_numpy() for f in frames])
        self.atr = np.column_stack([atr(f).shift(1).reindex(dates).ffill().to_numpy() for f in frames])
        self.entry_px = np.zeros(n)          # average entry price, instrument currency
        self.high_since = np.zeros(n)        # highest close since entry
        self.blocked = set()                 # instruments waiting for their signal to reset
        self.killed_at = None                # trading day when the kill switch fired
        self.day = bars.day_numbers(dates)   # trading day of each candle
        self.day_start = np.searchsorted(self.day, self.day)   # first candle of that day
        self.peak = None
        self.events = []

    # bookkeeping ------------------------------------------------------------
    def on_buy(self, i, qty_before, qty, px):
        total = qty_before + qty
        self.entry_px[i] = (self.entry_px[i] * qty_before + px * qty) / total if total else 0.0
        if qty_before == 0:
            self.high_since[i] = px

    def on_close(self, t, closes, shares):
        held = shares > 0
        self.high_since[held] = np.maximum(self.high_since[held], np.nan_to_num(closes[t][held]))

    # daily checks -------------------------------------------------------------
    def start_of_day(self, t, dates, equity, want_t, shares, opens, tradable) -> tuple[list, bool, bool]:
        """Returns (stop sells [(i, price, reason)], block_all_buys, flatten_all)."""
        if not self.on:
            return [], False, False
        r = self.r
        # signal reset after a stop
        for i in list(self.blocked):
            if want_t[i] == 0:
                self.blocked.discard(i)
        # kill switch
        flatten = False
        if t >= 1:
            eq_prev = equity[t - 1]
            before = self.day_start[t - 1] - 1      # last candle of the day before the previous candle's
            eq_prev2 = equity[before] if before >= 0 else None
            self.peak = eq_prev if self.peak is None else max(self.peak, eq_prev)
            if self.killed_at is not None and self.day[t] - self.killed_at >= int(r["rearm_days"]):
                self.events.append(dict(date=dates[t], instrument="", event="kill switch re-armed", detail=""))
                self.killed_at, self.peak = None, eq_prev
            if self.killed_at is None:
                why = kill_switch_check(r, eq_prev, eq_prev2, self.peak)
                if why:
                    self.killed_at = self.day[t]
                    flatten = r["kill_switch_action"] == "flatten"
                    self.events.append(dict(date=dates[t], instrument="", event="kill switch", detail=why))
        # stops
        sells = []
        for i in np.nonzero(shares > 0)[0]:
            if not tradable[i]:
                continue
            level = stop_level(r, self.entry_px[i], self.high_since[i], self.atr[t, i])
            if level <= 0:
                continue
            if opens[t, i] <= level:
                sells.append((i, opens[t, i], "stop (gap)"))
            elif self.lows[t, i] <= level:
                sells.append((i, level, "stop"))
        for i, _, reason in sells:
            self.events.append(dict(date=dates[t], instrument=int(i), event=reason, detail=""))
            if r["reentry"] == "signal_reset":
                self.blocked.add(int(i))
        return sells, self.killed_at is not None, flatten
