"""Hourly candles: loading, no look-ahead, and statistics that compare with daily runs."""
import copy

import numpy as np
import pandas as pd
import pytest

from tradebot import bars, data, library, portfolio, recipe, risk, strategies
from tradebot.config import load_config
from tradebot.engine import BENCHMARK, run
from tradebot.report import metrics
from tradebot.validation import evaluate, walk_forward

MOMENTUM = dict(ref="m", base="momentum", params=dict(lookback=45, skip=0, rebalance="hourly"))


@pytest.fixture(scope="module")
def setup():
    cfg = load_config("config.yaml")
    cfg["backtest"].update(end="2026-12-08", candles=bars.HOURLY)
    prices, fx = data.load_all(cfg, demo=True)
    return cfg, prices, fx


def test_config_stays_daily():
    assert bars.size(load_config("config.yaml")) == bars.DAILY     # the paper bot reads this file


def test_signal_trades_at_the_next_candles_open(setup):
    cfg, prices, fx = setup
    r = run(cfg, prices, fx, MOMENTUM)
    sap = next(i for i in cfg["instruments"] if i["yahoo"] == "SAP.DE")
    df = prices["SAP.DE"]
    sig = strategies.signal_for("momentum", df, MOMENTUM["params"])
    trades = r["trades"][(r["trades"]["instrument"] == sap["name"]) & (r["trades"]["reason"] == "signal")]
    assert len(trades) > 10
    slip = cfg["costs"]["slippage_bps"] / 10_000
    for _, t in trades.iterrows():
        i = df.index.get_loc(t["date"])
        assert sig.iloc[i - 1] == (1.0 if t["side"] == "BUY" else 0.0)
        assert t["price"] == pytest.approx(df["Open"].iloc[i] * (1 + slip * (1 if t["side"] == "BUY" else -1)), abs=1e-3)


@pytest.mark.parametrize("ref", ["momentum/v001", "sma_crossover/v001", "portfolio:core/v002"])
def test_future_prices_do_not_change_past_trades(setup, ref):
    cfg, prices, fx = setup
    spec = portfolio.load_any(ref)
    cut = pd.Timestamp("2025-10-31 23:00")
    changed = {k: df.mul(np.where(df.index <= cut, 1.0, 1.5), axis=0) for k, df in prices.items()}
    a, b = (run(cfg, p, fx, spec)["trades"] for p in (prices, changed))
    a, b = (t[t["date"] <= cut].reset_index(drop=True) for t in (a, b))
    assert len(a)
    pd.testing.assert_frame_equal(a, b)


def test_fx_uses_only_rates_already_known():
    stamps = pd.DatetimeIndex(["2026-03-02 09:00", "2026-03-02 15:30"])
    fx = pd.Series([1.0, 1.1, 1.2, 1.3], index=pd.DatetimeIndex(
        ["2026-03-02 08:00", "2026-03-02 09:00", "2026-03-02 14:00", "2026-03-02 15:00"]))
    out = data.align_fx(fx, {"X": pd.DataFrame(index=stamps)})
    assert list(out) == [1.0, 1.2]         # the 15:00 candle only closes at 16:00


def test_an_end_date_includes_the_whole_day(setup):
    cfg, prices, fx = setup
    eq = run(cfg, prices, fx, BENCHMARK, "2026-03-02", "2026-03-03")["equity"]
    assert eq.index[0] == pd.Timestamp("2026-03-02 09:00") and eq.index[-1] == pd.Timestamp("2026-03-03 21:30")


def test_risk_figures_use_daily_returns(setup):
    cfg, prices, fx = setup
    eq = run(cfg, prices, fx, BENCHMARK)["equity"]
    daily = eq.groupby(eq.index.normalize()).last()
    assert metrics(eq, 10_000)["volatility_pct"] == metrics(daily, 10_000)["volatility_pct"]
    assert evaluate(cfg, prices, fx, BENCHMARK)["sharpe"] == pytest.approx(metrics(daily, 10_000)["sharpe"], abs=0.01)
    assert bars.per_year(prices["SAP.DE"].index) == 9 * 252 and bars.per_year(prices["AAPL"].index) == 7 * 252
    assert bars.per_year(daily.index) == 252


def test_momentum_rebalance_daily_changes_once_a_day(setup):
    df = setup[1]["SAP.DE"]
    sig = strategies.momentum(df, 45, 0, "daily")
    moved = sig.index[sig.diff().fillna(0) != 0]
    assert len(moved) and set(moved.hour) == {17}
    day = df.resample("B").last()
    pd.testing.assert_series_equal(strategies.momentum(day, 20, 0, "daily"), strategies.momentum(day, 20, 0, "hourly"))


def test_trading_day_of_month_counts_days():
    idx = pd.DatetimeIndex(["2026-03-02 09:00", "2026-03-02 10:00", "2026-03-03 09:00", "2026-04-01 09:00"])
    df = pd.DataFrame({"Close": 1.0}, index=idx)
    assert list(recipe.INDICATORS["trading_day_of_month"][0](df, df["Close"])) == [1, 1, 2, 1]


def test_kill_switch_daily_loss_adds_up_over_the_hours():
    idx = pd.DatetimeIndex([f"2026-03-0{d} {h}:00" for d in (2, 3, 4) for h in (10, 11, 12)])
    frame = pd.DataFrame(100.0, index=idx, columns=["Open", "High", "Low", "Close"])
    m = risk.RiskManager({"risk": {"kill_switch_daily_loss_pct": 5, "rearm_days": 1}}, idx, [frame])
    equity = np.array([100, 100, 100, 98, 96, 94, 94, 94, 94.0])    # -6% on 3 March, never 5% in one hour
    halted = [m.start_of_day(t, idx, equity, np.ones(1), np.zeros(1), np.full((9, 1), 100.0), [True])[1]
              for t in range(9)]
    assert halted == [False] * 6 + [True] * 3


def test_walk_forward_in_months(setup):
    cfg, prices, fx = setup
    table, summary = walk_forward(cfg, prices, fx, MOMENTUM, {"lookback": [45, 90]}, "sharpe", 1, 0.5)
    assert summary["windows"] == 4 and table["test"].is_unique


def _frame(index, close):
    return pd.DataFrame({c: np.asarray(close, float) for c in ["Open", "High", "Low", "Close"]}, index=index)


def test_dividends_are_adjusted_day_by_day():
    idx = pd.DatetimeIndex(["2026-03-02 09:00", "2026-03-02 10:00", "2026-03-03 09:00"])
    out = data.adjust_hourly(_frame(idx, [100, 100, 98]), pd.Series([0.98, 1.0], index=idx.normalize().unique()))
    assert list(out["Close"]) == [98, 98, 98]


def test_refresh_keeps_and_rescales_older_candles():
    idx = pd.date_range("2026-03-02 09:00", periods=6, freq="h")
    old, new = _frame(idx[:4], [100, 102, 104, 106]), _frame(idx[2:], [52, 53, 54, 55])     # a 2:1 split since
    assert list(data.merge_history(old, new)["Close"]) == [50, 51, 52, 53, 54, 55]
    assert data.merge_history(old.iloc[:1], new).equals(new)       # a gap: the ratio is unknown


def test_download_converts_to_german_time_and_drops_the_open_candle(tmp_path, monkeypatch):
    yf = pytest.importorskip("yfinance")
    now = pd.Timestamp.now(tz="America/New_York")
    idx = pd.DatetimeIndex([pd.Timestamp("2026-03-02 09:30", tz="America/New_York"), now - pd.Timedelta(minutes=10)])
    monkeypatch.setattr(yf, "download", lambda t, **kw: _frame(idx, [100, 101]) if kw.get("interval") == "1h" else
                        pd.DataFrame({"Close": [100.0], "Adj Close": [100.0]}, index=pd.DatetimeIndex(["2026-03-02"])))
    monkeypatch.setattr(data, "CACHE_DIR", tmp_path / "cache")
    df = data.load_hourly("AAPL", "2026-01-01")
    assert list(df.index) == [pd.Timestamp("2026-03-02 15:30")]
    assert data.load_hourly("AAPL", "2026-01-01").equals(df)       # from the cache
    with pytest.raises(RuntimeError, match="3 years"):
        data.load_hourly("AAPL", "2015-01-01", "2016-01-01")


def test_replay_steps_by_day_or_candle():
    pytest.importorskip("streamlit")
    from ui.replay import ONE_CANDLE, target
    days = pd.bdate_range("2026-03-02", periods=10)
    assert [target(days, 0, "1 day"), target(days, 0, "1 week"), target(days, 7, "1 week", -1),
            target(days, 9, "1 month"), target(days, 2, "1 month", -1)] == [1, 5, 2, 9, 0]
    hours = pd.DatetimeIndex([d + pd.Timedelta(hours=h) for d in days for h in (9, 10, 11)])
    assert target(hours, 0, ONE_CANDLE) == 1
    assert target(hours, 1, "1 day") == 5 and target(hours, 5, "1 day", -1) == 2
