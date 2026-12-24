"""Helpers for candles of different sizes, so daily and hourly backtests share one engine.

A daily candle is stamped with its date (midnight). An hourly candle is stamped with the
German time it starts at. On daily candles every helper here gives exactly the numbers the
daily-only code gave.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DAILY, HOURLY = "1d", "1h"
NAMES = {DAILY: "Daily", HOURLY: "Hourly"}
TRADING_DAYS = 252
TIMEZONE = "Europe/Berlin"       # hourly candles are stamped in German time


def size(cfg: dict) -> str:
    """Candle size of a backtest. It is chosen per run and never stored in config.yaml,
    because the paper bot only trades daily candles."""
    return cfg["backtest"].get("candles") or DAILY


def data_tag(cfg: dict, demo: bool = False) -> str:
    """How a run's data is labelled in results.csv and validation.csv."""
    return ("demo" if demo else "yahoo") + (" hourly" if size(cfg) == HOURLY else "")


def is_intraday(index: pd.DatetimeIndex) -> bool:
    return bool((index != index.normalize()).any())


def per_year(index: pd.DatetimeIndex) -> float:
    """Candles in a trading year: 252 for daily, about 2268 (Xetra) or 1764 (US) for hourly."""
    if not len(index) or not is_intraday(index):
        return float(TRADING_DAYS)
    return TRADING_DAYS * float(pd.Series(1, index=index.normalize()).groupby(level=0).sum().median())


def day_numbers(index: pd.DatetimeIndex) -> np.ndarray:
    """0, 0, ..., 1, 1, ...: which trading day each candle belongs to."""
    return pd.factorize(index.normalize())[0]


def daily_last(data):
    """The last value of each day (Series or DataFrame). Risk figures use this, so an hourly
    backtest's volatility and Sharpe ratio compare directly with a daily one's."""
    if not is_intraday(data.index):
        return data
    return data.groupby(data.index.normalize()).last()


def window_end(end) -> pd.Timestamp:
    """An end given as a date includes that whole day, not only its midnight."""
    end = pd.Timestamp(end)
    return end + pd.Timedelta(days=1) - pd.Timedelta(seconds=1) if end == end.normalize() else end


def month_ends(dates: pd.DatetimeIndex) -> np.ndarray:
    """True on each month's last candle. The newest candle only counts once the month is over:
    until then nobody knows it was the last one."""
    now = pd.Timestamp.now(tz=TIMEZONE).tz_localize(None)
    month = dates.to_period("M")
    return np.asarray(month != month[1:].append(pd.PeriodIndex([now.to_period("M")])))
