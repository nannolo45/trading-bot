"""Runs the IBKR paper bot against a fake connection, so no TWS is needed."""
import shutil
import sys
import types
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from tradebot.config import load_config
from tradebot import ibkr

pytest.importorskip("ib_async")


class FakeIB:
    sent, cancelled = [], []
    positions_now = []
    trend = 1.0          # price change per day in the fake history

    def __init__(self, account="DU123"):
        self.account = account

    def connect(self, *a, **k): pass
    def disconnect(self): pass
    def sleep(self, s): pass
    def managedAccounts(self): return [self.account]

    def accountSummary(self, acct):
        return [NS(tag="NetLiquidation", value="100000", currency="EUR"),
                NS(tag="TotalCashValue", value="100000", currency="EUR")]

    def positions(self, acct): return FakeIB.positions_now

    def qualifyContracts(self, *cs):
        for c in cs:
            c.conId = sum(map(ord, getattr(c, "symbol", "fx")))

    def reqHistoricalData(self, contract, **k):
        if getattr(contract, "secType", "") == "CASH":
            return [NS(close=1.10)]
        idx = pd.bdate_range(end=pd.Timestamp.today(), periods=300)
        return [NS(date=d, open=100 + FakeIB.trend * i, high=101 + FakeIB.trend * i,
                   low=99 + FakeIB.trend * i, close=100 + FakeIB.trend * i) for i, d in enumerate(idx)]

    def openTrades(self):
        return [NS(order=NS(orderRef=ibkr.STOP_REF, orderId=1))]

    def cancelOrder(self, order): FakeIB.cancelled.append(order)

    def placeOrder(self, contract, order):
        FakeIB.sent.append((contract.symbol, order))
        return NS(orderStatus=NS(status="Submitted"))


def fake_module(account):
    from ib_async import Forex, LimitOrder, Stock, StopOrder
    return types.SimpleNamespace(IB=lambda: FakeIB(account), LimitOrder=LimitOrder, StopOrder=StopOrder,
                                 Stock=Stock, Forex=Forex)


@pytest.fixture
def env(tmp_path, monkeypatch):
    for d in ["strategies", "portfolios"]:
        shutil.copytree(d, tmp_path / d)
    cfg = load_config("config.yaml")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "ib_async", fake_module("DU123"))
    FakeIB.sent, FakeIB.cancelled, FakeIB.positions_now, FakeIB.trend = [], [], [], 1.0
    cfg["ibkr"]["enabled"] = True
    cfg["ibkr"]["orders"] = {"max_order_eur": 50_000}
    return cfg


def test_dry_run_sends_nothing(env, capsys):
    ibkr.run_paper(env, execute=False)
    assert FakeIB.sent == []
    assert "Dry run" in capsys.readouterr().out


def test_strategy_mode_buys_rising_stocks_with_limit_orders(env):
    res = ibkr.run_paper(env, execute=True)
    assert len(FakeIB.sent) == 4
    for _, o in FakeIB.sent:
        assert o.action == "BUY" and o.orderType == "LMT" and o.orderRef == ibkr.ORDER_REF
    assert len(res["orders"]) == 4


def test_max_order_value_skips_big_orders(env):
    env["ibkr"]["orders"] = {"max_order_eur": 1000}
    res = ibkr.run_paper(env, execute=True)
    assert FakeIB.sent == [] and len(res["skipped"]) == 4


def test_portfolio_mode_respects_cash_limit(env):
    env["ibkr"]["strategy"] = "portfolio:core/v001"
    res = ibkr.run_paper(env, execute=True)
    total = sum(o["value_eur"] for o in res["orders"])
    assert 0 < total <= 90_000 * 1.01                       # 90% invested at most
    assert all(o["value_eur"] <= 35_000 * 1.01 for o in res["orders"])


def test_portfolio_stops_are_placed_for_held_shares(env):
    env["ibkr"]["strategy"] = "portfolio:core/v002"     # 15% trailing stop
    FakeIB.positions_now = [NS(contract=NS(conId=sum(map(ord, "SAP"))), position=50, avgCost=300.0)]
    res = ibkr.run_paper(env, execute=True)
    stops = [o for _, o in FakeIB.sent if o.orderType == "STP"]
    assert len(stops) == 1 and stops[0].orderRef == ibkr.STOP_REF and stops[0].tif == "GTC"
    assert stops[0].totalQuantity <= 50
    assert FakeIB.cancelled, "old bot stops are replaced"
    assert res["stops"][0]["stop"] == pytest.approx(399 * 0.85, rel=0.01)


def test_kill_switch_blocks_buys_and_persists(env):
    env["ibkr"]["strategy"] = "portfolio:core/v002"     # kill switch at 15% below peak
    ibkr.save_state({**ibkr.load_state(), "peak_eur": 150_000, "last_nlv_eur": 100_000})
    res = ibkr.run_paper(env, execute=True)
    assert res["kill_switch"] and not [o for _, o in FakeIB.sent if o.action == "BUY"]
    assert ibkr.load_state()["killed"]
    ibkr.rearm_kill_switch()
    assert not ibkr.load_state()["killed"]


def test_stopped_out_position_is_not_rebought(env):
    env["ibkr"]["strategy"] = "portfolio:core/v002"
    ibkr.save_state({**ibkr.load_state(), "last": {"SAP": {"held": 50, "target": 50, "stop": True}}})
    res = ibkr.run_paper(env, execute=True)
    assert res.get("stopped_out") == ["SAP"]
    assert "SAP" not in [s for s, o in FakeIB.sent if o.action == "BUY"]


def test_refuses_live_account(env, monkeypatch):
    monkeypatch.setitem(sys.modules, "ib_async", fake_module("U999"))
    with pytest.raises(SystemExit):
        ibkr.run_paper(env, execute=True)


def test_refuses_docker_live_port(env, monkeypatch):
    monkeypatch.setenv("IBKR_PORT", "4003")
    with pytest.raises(SystemExit, match="LIVE"):
        ibkr.run_paper(env, execute=False)


def test_strategy_copy_uses_base_function():
    from tradebot.strategies import signal_for
    idx = pd.bdate_range("2020-01-01", periods=300)
    df = pd.DataFrame({"Close": range(300)}, index=idx, dtype=float)
    a = signal_for("sma_crossover", df, {"fast": 10, "slow": 50})
    b = signal_for("sma_fast", df, {"use": "sma_crossover", "fast": 10, "slow": 50})
    assert a.equals(b)
