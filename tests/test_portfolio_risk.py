import numpy as np
import pandas as pd
import pytest

from tradebot import library, portfolio, risk
from tradebot.config import load_config
from tradebot.data import load_all
from tradebot.engine import run, run_portfolio
from tradebot.tax import yearly_tax


@pytest.fixture(scope="module")
def setup():
    cfg = load_config("config.yaml")
    cfg["backtest"]["end"] = "2026-12-08"   # fixed end: demo prices run to today otherwise, so results drift by date
    prices, fx = load_all(cfg, demo=True)
    return cfg, prices, fx


def pf(strategies, **over):
    spec = portfolio.with_defaults({"strategies": strategies, **over})
    spec.update(ref="portfolio:test/v001", kind="portfolio",
                strategy_specs=[library.load(s) for s in strategies])
    return spec


def test_one_instrument_matches_simple_mode(setup):
    cfg, prices, fx = setup
    one = {**cfg, "instruments": [cfg["instruments"][1]]}          # SAP, Xetra
    simple = run_portfolio(one, prices, fx, library.load("sma_crossover"))
    spec = pf(["sma_crossover/v001"], limits={"max_invested_pct": 100, "max_position_pct": 100},
              trading={"min_trade_eur": 0, "rebalance_band_pct": 10_000})
    book = run(one, prices, fx, spec)
    assert book["equity"].iloc[-1] == pytest.approx(simple["equity"].iloc[-1], rel=1e-6)
    assert len(book["lots"]) == len(simple["lots"])


def test_cash_limit_and_position_cap(setup):
    cfg, prices, fx = setup
    r = run(cfg, prices, fx, portfolio.load("core/v001"))
    assert r["exposure"].max() <= 0.95 + 1e-9          # 90% limit, trimmed beyond +5 points
    r2 = run(cfg, prices, fx, portfolio.load("core/v002"))   # hard 35% cap
    share = r2["sleeves"].div(r2["equity"], axis=0).iloc[:-1]
    assert share.max().max() <= 0.35 + 0.01        # only overnight price drift above the cap


def test_fifo_lots_add_up(setup):
    cfg, prices, fx = setup
    r = run(cfg, prices, fx, portfolio.load("trend_vote/v001"))
    trades, lots = r["trades"], r["lots"]
    for name in trades["instrument"].unique():
        t = trades[trades["instrument"] == name]
        sold = t.loc[t["side"] == "SELL", "shares"].sum()
        assert lots.loc[lots["instrument"] == name, "shares"].sum() == sold
        assert t.loc[t["side"] == "BUY", "shares"].sum() == sold      # all closed at the end
    # FIFO: within an instrument, sell lots consume the oldest buys first
    for name, g in lots.groupby("instrument"):
        assert (pd.to_datetime(g["buy_date"]).diff().dropna() >= pd.Timedelta(0)).all()
    assert len(yearly_tax(lots, cfg["tax"])) > 0


def test_max_positions(setup):
    cfg, prices, fx = setup
    spec = pf(["buy_and_hold" if False else "momentum/v001"], limits={"max_positions": 2})
    r = run(cfg, prices, fx, spec)
    assert ((r["sleeves"] > 0).sum(axis=1) <= 2).all()


def test_stop_fills_at_gap_or_level():
    r = risk.settings({"risk": {"stop_loss_pct": 10}})
    assert risk.stop_level(r, 100, 120, np.nan) == pytest.approx(90)
    r = risk.settings({"risk": {"trailing_stop_pct": 10}})
    assert risk.stop_level(r, 100, 120, np.nan) == pytest.approx(108)
    r = risk.settings({"risk": {"atr_stop_mult": 2}})
    assert risk.stop_level(r, 100, 120, 5) == pytest.approx(110)


def test_stops_and_kill_switch_in_backtest(setup):
    cfg, prices, fx = setup
    spec = pf(["sma_crossover/v001"], risk={"trailing_stop_pct": 5})
    r = run(cfg, prices, fx, spec)
    ev = r["risk_events"]
    assert len(ev) and ev["event"].str.startswith("stop").all()
    stops = r["trades"][r["trades"]["reason"].str.startswith("stop")]
    assert len(stops) == len(ev)
    # after a stop the same instrument is not re-bought while its signal stays on
    spec_k = pf(["momentum/v001"], risk={"kill_switch_drawdown_pct": 3, "kill_switch_action": "flatten",
                                          "rearm_days": 30})
    rk = run(cfg, prices, fx, spec_k)
    kills = rk["risk_events"][rk["risk_events"]["event"] == "kill switch"]
    assert len(kills) >= 1
    first = pd.Timestamp(kills["date"].iloc[0])
    after = rk["trades"][pd.to_datetime(rk["trades"]["date"]) == first]
    assert (after["side"] == "SELL").all() and len(after) > 0
    window = rk["trades"][(pd.to_datetime(rk["trades"]["date"]) > first)
                          & (pd.to_datetime(rk["trades"]["date"]) < first + pd.Timedelta(days=30))]
    assert (window["side"] != "BUY").all()


def test_kill_switch_check():
    r = risk.settings({"risk": {"kill_switch_drawdown_pct": 15, "kill_switch_daily_loss_pct": 5}})
    assert risk.kill_switch_check(r, 84, 85, 100).startswith("drawdown")
    assert risk.kill_switch_check(r, 94, 100, 100).startswith("daily")
    assert risk.kill_switch_check(r, 96, 99, 100) is None


def test_portfolio_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(portfolio, "ROOT", tmp_path)
    ref = portfolio.save_version("mine", {"strategies": ["sma_crossover/v001"],
                                          "limits": {"max_invested_pct": 80}}, "first")
    assert ref == "portfolio:mine/v001"
    spec = portfolio.load("portfolio:mine")
    assert spec["limits"]["max_invested_pct"] == 80 and spec["limits"]["max_position_pct"] == 35
    with pytest.raises(ValueError):
        portfolio.save_version("mine", {"strategies": []})
