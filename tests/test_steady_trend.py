"""The steady-trend stock portfolio: ranks a whole stock list each month (portfolios/steady_trend_stocks)."""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from test_paper_hook import FakeIB, env  # noqa: F401 - env is a fixture
from tradebot import data, gatekeeper, ibkr, paper_tracking, portfolio, universes
from tradebot.config import load_config

REF = "portfolio:steady_trend_stocks/v001"
SMALL = 60                       # tests rank the first 60 stocks of the list


@pytest.fixture
def small(monkeypatch):
    rows = universes._rows("sp500_2026_12")[:SMALL]
    monkeypatch.setattr(universes, "_rows", lambda name: rows)


@pytest.fixture
def cfg(small):
    c = load_config("config.yaml")
    c["backtest"].update(start="2021-01-04", end="2026-11-20")
    return c


@pytest.fixture
def demo(cfg):
    spec = portfolio.load(REF)
    c = portfolio.config_for(cfg, spec)
    return c, spec, *data.load_all(c, demo=True)


def frames_of(c, prices):
    return [prices[i["yahoo"]] for i in c["instruments"]]


def test_the_stock_list():
    insts = universes.instruments("sp500_2026_12")
    assert len(insts) == 500 and len({i["name"] for i in insts}) == 500
    berkshire = next(i for i in insts if i["name"] == "Berkshire Hathaway")
    assert berkshire["yahoo"] == "BRK-B" and berkshire["ibkr"]["symbol"] == "BRK B"
    with pytest.raises(KeyError):
        universes.instruments("../config")


def test_steadier_beats_bigger():
    idx = pd.bdate_range("2025-01-01", periods=200)
    steady = np.linspace(100, 120, 200)
    wild = np.linspace(100, 160, 200) * np.where(np.arange(200) % 2, 1.05, 1.0)
    jump = np.where(np.arange(200) < 150, 10.0, 100.0)                   # a data error, not a gain
    gone = np.where(np.arange(200) < 190, steady, np.nan)                # no price for ten days
    s = portfolio.steady_scores(pd.DataFrame(dict(steady=steady, wild=wild, jump=jump, gone=gone), idx), 126).iloc[-1]
    assert s["steady"] == pytest.approx(1, abs=0.01) and 0 < s["wild"] < 0.2
    assert np.isnan(s["jump"]) and np.isnan(s["gone"])


def test_backtest_follows_the_rules(demo):
    c, spec, prices, fx = demo
    r = portfolio.run_book(c, prices, fx, spec)
    held = r["sleeves"] > 0
    assert held.sum(axis=1).max() == 10
    trades = r["trades"][r["trades"]["reason"] != "close_at_end"]
    assert trades[trades["side"] == "BUY"].groupby("date").size().max() == 3
    names = [i["name"] for i in c["instruments"]]
    sig = pd.concat(portfolio.signals(spec, frames_of(c, prices), prices["^GSPC"]), axis=1, keys=names).shift(1)
    for t in trades.itertuples():
        s = sig.loc[t.date, t.instrument]
        assert s >= 1 if t.side == "BUY" else s == 0                     # kept while among the best 30
    kept = held & (sig == portfolio.KEEP)
    assert kept.to_numpy().any()
    index = prices["^GSPC"]["Close"]
    down = (index <= index.rolling(200).mean())[portfolio.bars.month_ends(index.index)]
    after = [index.index[index.index.get_loc(d) + 1] for d in down.index[down] if d < index.index[-2]]
    assert after and not held.loc[after].to_numpy().any()                # all in cash the morning after


def test_no_look_ahead(demo):
    c, spec, prices, _ = demo
    cut = 900
    changed = {t: df.copy() for t, df in prices.items()}
    for k, df in enumerate(changed.values()):
        df.iloc[cut:] *= 1 + k / 10
    for a, b in zip(portfolio.signals(spec, frames_of(c, prices), prices["^GSPC"]),
                    portfolio.signals(spec, frames_of(c, changed), changed["^GSPC"])):
        assert a.iloc[:cut].equals(b.iloc[:cut])


def test_buy_and_hold_is_the_index_fund(cfg):
    got = portfolio.run_with_benchmark(cfg, [portfolio.load(REF)], demo=True)
    assert set(got[1]["trades"]["instrument"]) == {universes.FUND["name"]}
    mixed = portfolio.run_with_benchmark(cfg, [portfolio.load(REF), portfolio.load("core/v001")], demo=True)
    assert set(mixed[2]["trades"]["instrument"]) == {i["name"] for i in cfg["instruments"]}


def test_hourly_candles_are_refused(cfg):
    cfg["backtest"]["candles"] = "1h"
    with pytest.raises(RuntimeError, match="daily"):
        portfolio.run_with_benchmark(cfg, [portfolio.load(REF)], demo=True)


def test_many_prices_are_cached_and_a_few_may_be_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "CACHE_DIR", tmp_path)
    asked = []
    tickers = [f"T{i}" for i in range(20)]

    def fake(ts, start, end=None, gone=("T3",)):
        asked.append(list(ts))
        return {t: data.demo_prices(t, start, "2026-02-02") for t in ts if t not in gone}

    monkeypatch.setattr(data, "download_many", fake)
    assert len(data.load_many(tickers, "2026-01-01")) == 19
    assert len(data.load_many(tickers, "2026-01-01")) == 19 and asked[1] == ["T3"]
    monkeypatch.setattr(data, "download_many", lambda *a: {})
    with pytest.raises(RuntimeError, match="0 of 20"):
        data.load_many(tickers, "2026-02-01")


def paper(env, monkeypatch, held=None, market=1.0, unknown=()):  # noqa: F811
    """Run the bot. The later a stock is in the list, the steadier it rises, so the last ten are the best."""
    env["ibkr"].update(strategy=REF)
    symbols = [i["yahoo"] for i in universes.instruments("sp500_2026_12")]
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize() - pd.offsets.MonthBegin(1), periods=300)
    noise = np.where(np.arange(300) % 2, 1.0, -1.0)

    def prices(tickers, start, end=None):
        out = {}
        for t in tickers:
            up = market if t == "^GSPC" else 1.0
            px = 100 + 0.1 * up * np.arange(300) + (0 if t == "^GSPC" else noise * 0.05 * (SMALL - symbols.index(t)))
            out[t] = pd.DataFrame({k: px for k in ("Open", "High", "Low", "Close")}, idx)
        return out

    def qualify(self, *cs):
        for c in cs:
            if getattr(c, "symbol", "") not in unknown:
                c.conId = sum(ord(x) * 31 ** k for k, x in enumerate(getattr(c, "symbol", "fx")))

    monkeypatch.setattr(ibkr, "download_many", prices)
    monkeypatch.setattr(FakeIB, "qualifyContracts", qualify)
    con = lambda s: sum(ord(x) * 31 ** k for k, x in enumerate(s))  # noqa: E731
    FakeIB.positions_now = [NS(contract=NS(conId=con(s), symbol=s, currency="USD"), position=n, avgCost=100.0)
                            for s, n in (held or {}).items()]
    return ibkr.run_paper(env, execute=True), [i["ibkr"]["symbol"] for i in universes.instruments("sp500_2026_12")]


def test_paper_bot_buys_the_steadiest(small, env, monkeypatch):  # noqa: F811
    res, symbols = paper(env, monkeypatch)
    assert {(s, o.action) for s, o in FakeIB.sent} == {(s, "BUY") for s in symbols[-3:]}     # three a day
    assert all(8_000 < o["value_eur"] < 10_000 for o in res["orders"])


def test_paper_bot_keeps_the_best_30_and_sells_the_rest(small, env, monkeypatch):  # noqa: F811
    symbols = [i["ibkr"]["symbol"] for i in universes.instruments("sp500_2026_12")]
    res, _ = paper(env, monkeypatch, held={symbols[-20]: 80, symbols[0]: 80, "OTHER": 5})
    assert (symbols[0], "SELL") == (FakeIB.sent[0][0], FakeIB.sent[0][1].action)
    assert symbols[-20] not in [s for s, _ in FakeIB.sent] and res["not_managed"] == ["OTHER"]
    assert [o.action for _, o in FakeIB.sent] == ["SELL", "BUY", "BUY", "BUY"]


def test_paper_bot_goes_to_cash_when_the_market_falls(small, env, monkeypatch, capsys):  # noqa: F811
    res, symbols = paper(env, monkeypatch, market=-0.5)
    assert res["orders"] == [] and "stay in cash" in capsys.readouterr().out
    paper(env, monkeypatch, market=-0.5, held={symbols[-1]: 80})
    assert [(s, o.action) for s, o in FakeIB.sent] == [(symbols[-1], "SELL")]


def test_a_stock_ibkr_does_not_know_is_left_out(small, env, monkeypatch, capsys):  # noqa: F811
    best = universes.instruments("sp500_2026_12")[-1]["ibkr"]["symbol"]
    paper(env, monkeypatch, unknown=(best,))
    assert len(FakeIB.sent) == 3 and best not in [s for s, _ in FakeIB.sent]
    assert "Left out" in capsys.readouterr().out


def test_tracking_and_gatekeeper(cfg, tmp_path, monkeypatch):
    cfg["ibkr"]["strategy"] = REF
    c = portfolio.paper_config(cfg)
    prices, fx = data.load_all(c, demo=True)
    index = prices["^GSPC"]["Close"]
    calm = index.index[(index > index.rolling(200).mean()) & portfolio.bars.month_ends(index.index)][-6]
    card = gatekeeper.situation_card(c, prices, portfolio.load(REF), asof=calm)
    assert 10 <= len(card["instruments"]) <= 20 and card["book"]["in_market"] == 10
    assert "^GSPC" not in card["instruments"] and card["book"]["strategy_6m_pct"] is not None
    assert gatekeeper.rule_baseline(card)["action"]
    monkeypatch.setattr(paper_tracking, "PAPER", tmp_path)
    days = index.loc[calm:].index[:40]
    pd.DataFrame(dict(date=days, nlv_eur=10_000.0, cash_eur=0.0)).to_csv(tmp_path / "equity.csv", index=False)
    assert paper_tracking.compare(cfg, prices, fx)["missed"][0]["side"] == "BUY"
