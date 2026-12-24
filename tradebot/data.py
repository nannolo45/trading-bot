"""Price history: Yahoo Finance via yfinance, cached as CSV, or synthetic demo data.

Daily candles by default; hourly ones when cfg["backtest"]["candles"] is "1h".

All frames have a DatetimeIndex and columns Open, High, Low, Close (adjusted for
splits and dividends). FX is EURUSD = US dollars per euro.
"""
from __future__ import annotations

import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from . import bars

CACHE_DIR = Path("data_cache")
FX_TICKER = "EURUSD=X"
TIMEZONE = "Europe/Berlin"       # hourly candles are stamped in German time
HOURLY_PERIOD = "730d"           # the most hourly history Yahoo gives: 730 trading days, almost 3 years
DEMO_HOURLY_DAYS = 1060          # calendar days of synthetic hourly prices, about the same span


def _download(ticker: str, start: str, end: str | None) -> pd.DataFrame:
    import yfinance as yf

    df = yf.download(ticker, start=start, end=end, auto_adjust=True,
                     progress=False, multi_level_index=False)
    if df is None or df.empty:
        raise RuntimeError(f"No data returned for {ticker}. Check the ticker or your connection.")
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df[["Open", "High", "Low", "Close"]].dropna()


def load_prices(ticker: str, start: str, end: str | None = None,
                refresh: bool = False) -> pd.DataFrame:
    CACHE_DIR.mkdir(exist_ok=True)
    path = CACHE_DIR / f"{ticker.replace('=', '_').replace('^', '_')}_{start}_{end or 'latest'}.csv"
    if path.exists() and not refresh:
        return pd.read_csv(path, index_col=0, parse_dates=True)
    df = _download(ticker, start, end)
    df.to_csv(path)
    return df


def _dividend_factors(ticker: str, start: str) -> pd.Series:
    """Adjusted / raw close per day. Yahoo adjusts hourly prices for splits but not dividends."""
    import yfinance as yf

    d = yf.download(ticker, start=start, auto_adjust=False, progress=False, multi_level_index=False)
    if d is None or d.empty:
        raise RuntimeError(f"No daily data returned for {ticker}, needed to adjust hourly prices for dividends.")
    d.index = pd.to_datetime(d.index).tz_localize(None).normalize()
    return (d["Adj Close"] / d["Close"]).dropna()


def adjust_hourly(df: pd.DataFrame, factors: pd.Series) -> pd.DataFrame:
    """Scale each day's candles by that day's dividend factor, as Yahoo does for daily prices."""
    f = factors.reindex(df.index.normalize(), method="ffill").bfill().fillna(1.0)
    return df.mul(f.to_numpy(), axis=0)


def _download_hourly(ticker: str) -> pd.DataFrame:
    import yfinance as yf

    df = yf.download(ticker, period=HOURLY_PERIOD, interval="1h", auto_adjust=True,
                     progress=False, multi_level_index=False)
    if df is None or df.empty:
        raise RuntimeError(f"No hourly data returned for {ticker}. Check the ticker or your connection.")
    df.index = pd.to_datetime(df.index).tz_convert(TIMEZONE).tz_localize(None).as_unit("ns")
    df = df[["Open", "High", "Low", "Close"]].dropna()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if ticker != FX_TICKER:
        df = adjust_hourly(df, _dividend_factors(ticker, str((df.index[0] - pd.Timedelta(days=7)).date())))
    now = pd.Timestamp.now(tz=TIMEZONE).tz_localize(None)
    return df[df.index + pd.Timedelta(hours=1) <= now]      # leave out the candle still forming


def merge_history(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Keep candles that Yahoo no longer serves in front of a fresh download.

    A dividend or split since the last download rescales all earlier prices, so the kept
    candles are rescaled by the ratio seen where the two overlap. Without an overlap that
    ratio is unknown, and only the fresh data is used."""
    both = old.index.intersection(new.index)
    if not len(both):
        return new
    ratio = float((new.loc[both[:20], "Close"] / old.loc[both[:20], "Close"]).median())
    return pd.concat([old[old.index < new.index[0]] * ratio, new])


def load_hourly(ticker: str, start: str, end: str | None = None, refresh: bool = False) -> pd.DataFrame:
    """Hourly candles between start and end, as far back as Yahoo (or the cache) goes."""
    CACHE_DIR.mkdir(exist_ok=True)
    path = CACHE_DIR / f"{ticker.replace('=', '_').replace('^', '_')}_1h.csv"
    old = pd.read_csv(path, index_col=0, parse_dates=True) if path.exists() else None
    if old is None or refresh:
        df = _download_hourly(ticker)
        if old is not None:
            df = merge_history(old, df)
        df.to_csv(path)
    else:
        df = old
    df = df.loc[pd.Timestamp(start):bars.window_end(end) if end else None]
    if df.empty:
        raise RuntimeError(f"No hourly prices for {ticker} in this period. Yahoo only has about the last "
                           "3 years: choose a later end date in Settings, or daily candles.")
    return df


def demo_hourly(ticker: str, start: str, end: str | None = None) -> pd.DataFrame:
    """Random-walk hourly candles in each market's opening hours. Not real data."""
    last = pd.Timestamp(end) if end else pd.Timestamp.today().normalize()
    first = max(pd.Timestamp(start), last - pd.Timedelta(days=DEMO_HOURLY_DAYS))
    if ticker == FX_TICKER:
        hours, vol, drift, level = np.arange(24.0), 0.005, 0.0, 1.10
    elif ticker.endswith(".DE"):
        hours, vol, drift, level = np.arange(9.0, 18.0), 0.015, 0.0004, 100.0
    else:
        hours, vol, drift, level = np.arange(15.5, 22.0), 0.015, 0.0004, 100.0
    days = pd.bdate_range(first, last)
    idx = pd.DatetimeIndex([d + pd.Timedelta(hours=h) for d in days for h in hours])
    rng = np.random.default_rng(zlib.crc32((ticker + "1h").encode()))
    k = len(hours)
    close = level * np.exp(np.cumsum(rng.normal(drift / k, vol / np.sqrt(k), len(idx))))
    open_ = close * np.exp(rng.normal(0, 0.003 / np.sqrt(k), len(idx)))
    return pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * 1.001,
                         "Low": np.minimum(open_, close) * 0.999, "Close": close}, index=idx)


def align_fx(fx: pd.Series, prices: dict) -> pd.Series:
    """The newest exchange rate already known when each hourly candle starts. FX candles start on
    the full hour and US stocks at half past, so the times never match by themselves."""
    known = fx.copy()
    known.index = known.index + pd.Timedelta(hours=1)        # a candle's close is known an hour later
    stamps = pd.DatetimeIndex(sorted(set().union(*[p.index for p in prices.values()])))
    return known.reindex(stamps, method="ffill").bfill()


def demo_prices(ticker: str, start: str, end: str | None = None) -> pd.DataFrame:
    """Random-walk prices so the pipeline can run without internet. Not real data."""
    seed = zlib.crc32(ticker.encode())
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, end or pd.Timestamp.today().normalize())
    if ticker == FX_TICKER:
        rets = rng.normal(0, 0.005, len(idx))
        close = 1.10 * np.exp(np.cumsum(rets))
    else:
        rets = rng.normal(0.0004, 0.015, len(idx))
        close = 100 * np.exp(np.cumsum(rets))
    open_ = close * np.exp(rng.normal(0, 0.003, len(idx)))
    return pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * 1.005,
                         "Low": np.minimum(open_, close) * 0.995, "Close": close}, index=idx)


def load_all(cfg: dict, demo: bool = False, refresh: bool = False) -> tuple[dict, pd.Series | None]:
    """Return ({yahoo ticker: OHLC frame}, EURUSD close series or None)."""
    bt = cfg["backtest"]
    hourly = bars.size(cfg) == bars.HOURLY
    if demo:
        make = demo_hourly if hourly else demo_prices
        loader = lambda t: make(t, bt["start"], bt["end"])  # noqa: E731
    else:
        load = load_hourly if hourly else load_prices
        loader = lambda t: load(t, bt["start"], bt["end"], refresh)  # noqa: E731
    prices = {inst["yahoo"]: loader(inst["yahoo"]) for inst in cfg["instruments"]}
    needs_fx = any(inst["venue"] == "US" for inst in cfg["instruments"])
    fx = loader(FX_TICKER)["Close"] if needs_fx else None
    if hourly and fx is not None:
        fx = align_fx(fx, prices)
    from .recipe import set_market  # recipes may refer to other instruments
    set_market(prices)
    return prices, fx
