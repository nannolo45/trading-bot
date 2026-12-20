"""Price history: Yahoo Finance via yfinance, cached as CSV, or synthetic demo data.

All frames have a DatetimeIndex and columns Open, High, Low, Close (adjusted for
splits and dividends). FX is EURUSD = US dollars per euro.
"""
from __future__ import annotations

import zlib
from pathlib import Path

import numpy as np
import pandas as pd

CACHE_DIR = Path("data_cache")
FX_TICKER = "EURUSD=X"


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
    loader = (lambda t: demo_prices(t, bt["start"], bt["end"])) if demo else \
             (lambda t: load_prices(t, bt["start"], bt["end"], refresh))
    prices = {inst["yahoo"]: loader(inst["yahoo"]) for inst in cfg["instruments"]}
    needs_fx = any(inst["venue"] == "US" for inst in cfg["instruments"])
    fx = loader(FX_TICKER)["Close"] if needs_fx else None
    from .recipe import set_market  # recipes may refer to other instruments
    set_market(prices)
    return prices, fx
