"""Strategy functions: turn a price frame into a target exposure per candle.

Lookbacks count candles: days on daily candles, hours on hourly ones.

1 = fully invested, 0 = cash. The signal on candle t uses only data up to its
close; the engine trades it at the next candle's open, so there is no look-ahead.

Each function is a *base*. The versions you save in the app (strategies/<name>/vNNN.yaml)
pick a base and its parameters. To add a new base:
  1. write a function here with the same shape,
  2. register it in STRATEGIES and describe its parameters in PARAMS,
  3. add a strategies/<name>/v001.yaml and a section in docs/STRATEGIES.md.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


# --------------------------------------------------------------- helpers --
def _hold(entry: pd.Series, exit_: pd.Series) -> pd.Series:
    """Position that turns on at an entry signal and stays on until an exit signal."""
    pos = np.zeros(len(entry))
    on = False
    for i, (e, x) in enumerate(zip(entry.to_numpy(), exit_.to_numpy())):
        if on and x:
            on = False
        elif not on and e:
            on = True
        pos[i] = 1.0 if on else 0.0
    return pd.Series(pos, index=entry.index)


def _rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


def _trend_ok(close: pd.Series, trend: int) -> pd.Series:
    """True when price is above its `trend`-day average (or always, if trend is 0)."""
    if not trend:
        return pd.Series(True, index=close.index)
    ma = close.rolling(int(trend)).mean()
    return (close > ma) & ma.notna()


def _month_end_only(daily: pd.Series) -> pd.Series:
    month_end = daily.groupby(daily.index.to_period("M")).tail(1).index
    return daily.where(daily.index.isin(month_end)).ffill().fillna(0.0)


def _day_end_only(signal: pd.Series) -> pd.Series:
    """On hourly candles, only change at each day's last candle. Daily candles stay as they are."""
    day = pd.Series(signal.index.normalize(), index=signal.index)
    return signal.where(day != day.shift(-1)).ffill().fillna(0.0)


# ------------------------------------------------------- trend following --
def sma_crossover(df, fast=50, slow=200):
    close = df["Close"]
    fast_ma, slow_ma = close.rolling(int(fast)).mean(), close.rolling(int(slow)).mean()
    return ((fast_ma > slow_ma) & slow_ma.notna()).astype(float)


def ema_crossover(df, fast=20, slow=100):
    close = df["Close"]
    fast_ma = close.ewm(span=int(fast), adjust=False).mean()
    slow_ma = close.ewm(span=int(slow), adjust=False).mean()
    sig = (fast_ma > slow_ma).astype(float)
    sig.iloc[: int(slow)] = 0.0          # let the averages warm up
    return sig


def macd_trend(df, fast=12, slow=26, signal=9, require_positive=1):
    close = df["Close"]
    macd = close.ewm(span=int(fast), adjust=False).mean() - close.ewm(span=int(slow), adjust=False).mean()
    sig_line = macd.ewm(span=int(signal), adjust=False).mean()
    on = macd > sig_line
    if require_positive:
        on &= macd > 0
    out = on.astype(float)
    out.iloc[: int(slow) + int(signal)] = 0.0
    return out


def donchian_breakout(df, entry=55, exit=20):
    high = df["High"].rolling(int(entry)).max().shift(1)
    low = df["Low"].rolling(int(exit)).min().shift(1)
    close = df["Close"]
    return _hold((close > high).fillna(False), (close < low).fillna(False))


# --------------------------------------------------------------- momentum --
def momentum(df, lookback=252, skip=0, rebalance="monthly"):
    close = df["Close"]
    trailing = close.shift(int(skip)) / close.shift(int(lookback)) - 1
    signal = (trailing > 0).astype(float)
    if rebalance == "monthly":
        return _month_end_only(signal)
    return _day_end_only(signal) if rebalance == "daily" else signal


# --------------------------------------------------------- mean reversion --
def rsi_mean_reversion(df, period=2, lower=10, upper=70, trend=200):
    close = df["Close"]
    rsi = _rsi(close, int(period))
    entry = (rsi < lower) & _trend_ok(close, trend)
    return _hold(entry, rsi > upper)


def bollinger_reversion(df, period=20, num_std=2.0, trend=200):
    close = df["Close"]
    mid = close.rolling(int(period)).mean()
    lower_band = mid - num_std * close.rolling(int(period)).std()
    entry = (close < lower_band) & _trend_ok(close, trend)
    return _hold(entry.fillna(False), (close > mid).fillna(False))


# ------------------------------------------------------------------ recipes --
def recipe(df, _recipe=None, **params):
    """A rule recipe (tradebot/recipe.py), written by you or by the AI lab. The recipe
    itself rides along in the params as `_recipe`; library.load puts it there."""
    if not _recipe:
        raise ValueError("A recipe strategy needs its recipe (strategies/<name>/vNNN.yaml: recipe:)")
    from .recipe import signal
    return signal(df, _recipe, params)


# -------------------------------------------------------------- benchmark --
def buy_and_hold(df):
    return pd.Series(1.0, index=df.index)


STRATEGIES = {
    "sma_crossover": sma_crossover,
    "ema_crossover": ema_crossover,
    "macd_trend": macd_trend,
    "donchian_breakout": donchian_breakout,
    "momentum": momentum,
    "rsi_mean_reversion": rsi_mean_reversion,
    "bollinger_reversion": bollinger_reversion,
    "recipe": recipe,
    "buy_and_hold": buy_and_hold,
}

# Parameter descriptions for the app: (min, max, step, help). Strings list their choices.
# "Days" means candles: on hourly candles, the same number counts hours.
PARAMS = {
    "sma_crossover": {
        "fast": (2, 2000, 1, "Days in the fast moving average"),
        "slow": (5, 3000, 1, "Days in the slow moving average"),
    },
    "ema_crossover": {
        "fast": (2, 2000, 1, "Span of the fast exponential average"),
        "slow": (5, 3000, 1, "Span of the slow exponential average"),
    },
    "macd_trend": {
        "fast": (2, 100, 1, "Fast EMA span"),
        "slow": (5, 200, 1, "Slow EMA span"),
        "signal": (2, 50, 1, "Signal line span"),
        "require_positive": (0, 1, 1, "1 = also require MACD above zero (fewer, stronger trends)"),
    },
    "donchian_breakout": {
        "entry": (5, 3000, 1, "Buy when the close beats the highest high of this many days"),
        "exit": (2, 2000, 1, "Sell when the close drops below the lowest low of this many days"),
    },
    "momentum": {
        "lookback": (5, 5000, 1, "Days of past return to measure"),
        "skip": (0, 600, 1, "Ignore the most recent days (21 = classic 12-1 momentum)"),
        "rebalance": (["monthly", "daily", "hourly"], None, None,
                      "How often the position can change (hourly needs hourly candles; on daily ones it means daily)"),
    },
    "rsi_mean_reversion": {
        "period": (2, 30, 1, "RSI period"),
        "lower": (1, 50, 1, "Buy when RSI falls below this"),
        "upper": (40, 99, 1, "Sell when RSI rises above this"),
        "trend": (0, 3000, 1, "Only buy above this many days' average (0 = off)"),
    },
    "bollinger_reversion": {
        "period": (5, 100, 1, "Days for the average and the bands"),
        "num_std": (0.5, 4.0, 0.1, "Band width in standard deviations"),
        "trend": (0, 3000, 1, "Only buy above this many days' average (0 = off)"),
    },
}


def param_specs(base: str, current: dict | None = None) -> dict:
    """PARAMS for a base. A recipe's params come from the recipe itself, with wide bounds."""
    if base != "recipe":
        return PARAMS.get(base, {})
    out = {}
    for k, v in (current or {}).items():
        if str(k).startswith("_") or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        hi = max(abs(v) * 10, 500)
        lo = -hi if v < 0 else 0
        out[k] = (lo, hi, 1, "Recipe param") if isinstance(v, int) else (float(lo), float(hi), 0.1, "Recipe param")
    return out


def signal_for(base: str, df: pd.DataFrame, params: dict | None) -> pd.Series:
    """`params` may also hold `use: <base>` (older configs); it overrides `base`."""
    params = dict(params or {})
    base = params.pop("use", base)
    return STRATEGIES[base](df, **params).astype(float)


# Combinations that make no sense are skipped in parameter sweeps.
_CONSTRAINTS = {
    "sma_crossover": lambda p: p["fast"] < p["slow"],
    "ema_crossover": lambda p: p["fast"] < p["slow"],
    "macd_trend": lambda p: p["fast"] < p["slow"],
    "rsi_mean_reversion": lambda p: p["lower"] < p["upper"],
    "momentum": lambda p: p["skip"] < p["lookback"],
}


def valid(base: str, params: dict) -> bool:
    check = _CONSTRAINTS.get(base)
    return True if check is None else bool(check(params))
