"""The monthly switch (portfolios/stocks_bonds_gold) and how portfolios bring their own instruments."""
import shutil
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from test_paper_hook import FakeIB, env  # noqa: F401 - env is a fixture
from tradebot import bars, gatekeeper, ibkr, paper_tracking, portfolio
from tradebot.config import load_config
from tradebot.data import load_all

REF = "portfolio:stocks_bonds_gold/v001"
THREE = ["SXR8.DE", "EUNH.DE", "4GLD.DE"]


@pytest.fixture
def cfg():
    c = load_config("config.yaml")
    c["backtest"].update(start="2022-01-03", end="2026-11-20")
    return c


@pytest.fixture
def demo(cfg):
    spec = portfolio.load(REF)
    c = portfolio.config_for(cfg, spec)
    prices, fx = load_all(c, demo=True)
    return c, spec, prices, fx


def test_holds_the_strongest_and_switches_only_at_month_starts(demo):
    c, spec, prices, fx = demo
    r = portfolio.run_book(c, prices, fx, spec)
    assert ((r["sleeves"] > 0).sum(axis=1) <= 1).all()                  # one fund at a time
    assert r["exposure"].iloc[200:-1].min() > 0.9
    close = pd.DataFrame({t: prices[t]["Close"] for t in THREE})
    names = [i["name"] for i in spec["instruments"]]
    trades = r["trades"][r["trades"]["reason"] != "close_at_end"]
    assert trades["side"].eq("SELL").sum() >= 5
    for d, g in trades.groupby("date"):
        before = close[close.index < d]
        assert before.index[-1].month != d.month                        # first trading day of a month
        best = (before.iloc[-1] / before.iloc[-127] - 1).to_numpy().argmax()
        assert g[g["side"] == "BUY"]["instrument"].tolist() == [names[best]]


def test_no_look_ahead(demo):
    _, spec, prices, _ = demo
    frames = list(prices.values())
    changed = [f.copy() for f in frames]
    cut = 900
    for k, f in enumerate(changed):
        f.iloc[cut:] *= 1 + k
    for a, b in zip(portfolio.signals(spec, frames), portfolio.signals(spec, changed)):
        assert a.iloc[:cut].equals(b.iloc[:cut])


def test_does_not_choose_again_before_the_month_is_over(monkeypatch):
    idx = pd.bdate_range("2026-01-01", "2026-11-18")
    up = pd.Series(np.linspace(100, 150, len(idx)), idx)
    jump = pd.Series(100.0, idx)
    jump.iloc[-5:] = 300                                                 # strongest only since mid-November
    frames = [pd.DataFrame({"Close": s}) for s in (up, jump)]
    real = pd.Timestamp
    for today, want in (("2026-11-19", [1, 0]), ("2026-12-01", [0, 1])):
        monkeypatch.setattr(bars.pd, "Timestamp", NS(now=lambda tz=None, t=today: real(t, tz=tz)))
        assert [s.iloc[-1] for s in portfolio.strongest_signal(frames, 126)] == want


def test_monthly_strategies_wait_for_the_month_end(monkeypatch):
    from tradebot.strategies import signal_for
    idx = pd.bdate_range("2026-01-01", "2026-11-18")
    df = pd.DataFrame(100.0, idx, ["Open", "High", "Low", "Close"])
    df.iloc[-5:] = 120.0                                                 # turned positive in mid-November
    recipe = dict(indicators={"up": dict(fn="roc", period=60)}, when={"all": ["up > 0"]}, rebalance="monthly")
    real = pd.Timestamp
    for today, want in (("2026-11-19", 0), ("2026-12-01", 1)):
        monkeypatch.setattr(bars.pd, "Timestamp", NS(now=lambda tz=None, t=today: real(t, tz=tz)))
        assert signal_for("momentum", df, dict(lookback=60)).iloc[-1] == want
        assert signal_for("recipe", df, dict(_recipe=recipe)).iloc[-1] == want


def test_buy_and_hold_covers_the_same_instruments(cfg):
    spec, other = portfolio.load(REF), portfolio.load("core/v001")
    names = {i["name"] for i in spec["instruments"]}
    alone = portfolio.run_with_benchmark(cfg, [spec], demo=True)
    assert set(alone[1]["trades"]["instrument"]) == names
    mixed = portfolio.run_with_benchmark(cfg, [spec, other], demo=True)
    assert set(mixed[0]["trades"]["instrument"]) <= names
    assert set(mixed[2]["trades"]["instrument"]) == {i["name"] for i in cfg["instruments"]}


def test_versions_keep_the_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(portfolio, "ROOT", tmp_path)
    shutil.copytree("portfolios/stocks_bonds_gold", tmp_path / "stocks_bonds_gold")
    old = portfolio.load(REF)
    ref = portfolio.save_version("stocks_bonds_gold", {**{k: old[k] for k in portfolio.DEFAULTS},
                                                       "rotation": {"lookback": 60}}, parent=REF)
    new = portfolio.load(ref)
    assert new["rotation"] == {"lookback": 60} and new["instruments"] == old["instruments"]


def test_presets_reach_a_mounted_folder(tmp_path, monkeypatch):
    for d in ("strategies", "portfolios"):
        shutil.copytree(d, tmp_path / "presets" / d)
        (tmp_path / d).mkdir()
    mine = tmp_path / "portfolios" / "core"
    mine.mkdir()
    (mine / "v001.yaml").write_text("mine")
    monkeypatch.chdir(tmp_path)
    assert "portfolios/stocks_bonds_gold" in portfolio.install_presets()
    assert portfolio.load(REF)["rotation"]
    assert [p.name for p in mine.iterdir()] == ["v001.yaml"] and (mine / "v001.yaml").read_text() == "mine"
    assert portfolio.install_presets() == []


def paper(env, monkeypatch, best, held=None, known=("IBIS2",)):  # noqa: F811
    """Run the paper bot with `best` rising and the other funds flat. Returns (result, requests)."""
    env["ibkr"].update(strategy=REF, orders={"max_order_eur": 200_000})
    asked = []

    def history(self, contract, **k):
        asked.append((getattr(contract, "symbol", ""), k["whatToShow"]))
        if getattr(contract, "secType", "") == "CASH":
            return [NS(close=1.10)]
        idx = pd.bdate_range(end=pd.Timestamp.today().normalize() - pd.offsets.MonthBegin(1), periods=300)
        px = 100 + np.arange(300) * (1.0 if contract.symbol == best else 0.0)
        return [NS(date=d, open=p, high=p, low=p, close=p) for d, p in zip(idx, px)]

    def qualify(self, *cs):
        for c in cs:
            if getattr(c, "secType", "") == "CASH" or c.exchange in known:
                c.conId = sum(map(ord, getattr(c, "symbol", "fx")))

    monkeypatch.setattr(FakeIB, "reqHistoricalData", history)
    monkeypatch.setattr(FakeIB, "qualifyContracts", qualify)
    FakeIB.positions_now = [NS(contract=NS(conId=sum(map(ord, s)), symbol=s), position=n, avgCost=100.0)
                            for s, n in (held or {}).items()]
    return ibkr.run_paper(env, execute=True), asked


def test_paper_bot_buys_the_strongest_fund(env, monkeypatch):  # noqa: F811
    res, asked = paper(env, monkeypatch, "4GLD")
    assert [(s, o.action) for s, o in FakeIB.sent] == [("4GLD", "BUY")]
    assert 90_000 < res["orders"][0]["value_eur"] < 100_000
    assert ("EUNH", "ADJUSTED_LAST") in asked                            # its payouts count


def test_paper_bot_sells_before_it_buys_and_leaves_other_shares(env, monkeypatch, capsys):  # noqa: F811
    res, _ = paper(env, monkeypatch, "SXR8", held={"4GLD": 100, "SAP": 5})
    assert [(s, o.action) for s, o in FakeIB.sent] == [("4GLD", "SELL"), ("SXR8", "BUY")]
    assert res["not_managed"] == ["SAP"] and "SAP" in capsys.readouterr().out


def test_xetra_funds_are_found_under_either_exchange_code(env, monkeypatch):  # noqa: F811
    paper(env, monkeypatch, "4GLD", known=("IBIS",))
    assert FakeIB.sent[0][0] == "4GLD"
    with pytest.raises(SystemExit, match="doesn't know"):
        paper(env, monkeypatch, "4GLD", known=())


def test_tracking_and_gatekeeper_use_the_switch_funds(cfg, tmp_path, monkeypatch):
    cfg["ibkr"]["strategy"] = REF
    c = portfolio.paper_config(cfg)
    prices, fx = load_all(c, demo=True)
    card = gatekeeper.situation_card(c, prices, portfolio.load(REF))
    assert set(card["instruments"]) == set(THREE) and card["book"]["in_market"] == 1
    monkeypatch.setattr(paper_tracking, "PAPER", tmp_path)
    days = prices["SXR8.DE"].index[-40:]
    pd.DataFrame(dict(date=days, nlv_eur=10_000.0, cash_eur=0.0)).to_csv(tmp_path / "equity.csv", index=False)
    rep = paper_tracking.compare(cfg, prices, fx)                         # given the plain settings
    assert rep["strategy"] == REF and rep["missed"][0]["side"] == "BUY"
