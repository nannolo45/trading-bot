import shutil
from datetime import datetime
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from tradebot import alerts, paper_tracking, portfolio
from tradebot.config import load_config
from tradebot.data import load_all
from tradebot.engine import run

TZ = ZoneInfo("Europe/Berlin")


@pytest.fixture
def env(tmp_path, monkeypatch):
    for d in ["strategies", "portfolios"]:
        shutil.copytree(d, tmp_path / d)
    cfg = load_config("config.yaml")
    monkeypatch.chdir(tmp_path)
    cfg["ibkr"]["strategy"] = "portfolio:core/v001"
    return cfg


def test_compare_finds_slippage_and_matching_trades(env):
    cfg = env
    prices, fx = load_all(cfg, demo=True)
    start = pd.Timestamp("2026-01-02")
    spec = portfolio.load_any(cfg["ibkr"]["strategy"])
    shadow_cfg = {**cfg, "backtest": {**cfg["backtest"], "initial_cash_eur": 100_000, "close_at_end": False}}
    bt = run(shadow_cfg, prices, fx, spec, start=start + pd.Timedelta(days=1))
    # pretend the paper account did exactly the backtest, filling 10 bps worse
    eq = pd.concat([pd.Series([100_000.0], index=[start]), bt["equity"] * 0.999])
    (paper_tracking.PAPER).mkdir()
    pd.DataFrame({"date": eq.index.strftime("%Y-%m-%d"), "nlv_eur": eq.values, "cash_eur": 0}).to_csv(
        paper_tracking.PAPER / "equity.csv", index=False)
    t = bt["trades"]
    assert len(t) > 0
    by = {i["name"]: i for i in cfg["instruments"]}
    fills = []
    for k, r in t.iterrows():
        open_px = prices[by[r["instrument"]]["yahoo"]].loc[pd.Timestamp(r["date"]), "Open"]
        fills.append(dict(exec_id=k, time=pd.Timestamp(r["date"]) + pd.Timedelta(hours=9), instrument=r["instrument"],
                          side=r["side"], shares=r["shares"],
                          price=open_px * (1.001 if r["side"] == "BUY" else 0.999),
                          commission=3.0, commission_ccy="EUR", stop=False))
    pd.DataFrame(fills).to_csv(paper_tracking.PAPER / "fills.csv", index=False)
    rep = paper_tracking.compare(cfg, prices, fx)
    assert rep["missed"] == [] and rep["extra"] == []
    assert abs(rep["tracking_gap_pct"]) < 0.5
    assert rep["fills"]["slippage_bps"].median() == pytest.approx(10, abs=0.5)
    if len(fills) >= 5:
        assert rep["suggested_slippage_bps"] == pytest.approx(10, abs=0.5)
    assert "gap" in paper_tracking.summary_text(rep)


def test_snapshot_writes_files(env):
    fake = NS(
        managedAccounts=lambda: ["DU1"],
        accountSummary=lambda a: [NS(tag="NetLiquidation", value="101000", currency="EUR"),
                                  NS(tag="TotalCashValue", value="5000", currency="EUR")],
        positions=lambda a: [NS(contract=NS(symbol="SAP"), position=10, avgCost=200.0)],
        fills=lambda: [NS(contract=NS(symbol="SAP"),
                          execution=NS(execId="x1", time=datetime(2026, 12, 4, 9, 0), side="BOT", shares=10,
                                       price=201.0, orderRef="tradebot"),
                          commissionReport=NS(commission=3.0, currency="EUR"))])
    s = paper_tracking.snapshot(env, ib=fake)
    assert s["nlv_eur"] == 101000 and s["new_fills"] == 1
    paper_tracking.snapshot(env, ib=fake)                     # same day again: no duplicates
    assert len(pd.read_csv("paper/fills.csv")) == 1 and len(pd.read_csv("paper/equity.csv")) == 1
    assert pd.read_csv("paper/positions.csv")["instrument"].iloc[0] == "SAP"


def test_snapshot_refuses_live_account(env):
    fake = NS(managedAccounts=lambda: ["U1"])
    with pytest.raises(SystemExit):
        paper_tracking.snapshot(env, ib=fake)


def test_alerts_rules():
    sent = []
    post = lambda url, data, headers: sent.append((url, data, headers))
    cfg = {"alerts": {"enabled": True, "topic": "t1", "ntfy_url": "http://ntfy:80"}}
    noon = datetime(2026, 12, 4, 12, 0, tzinfo=TZ)
    night = datetime(2026, 12, 4, 23, 30, tzinfo=TZ)
    assert alerts.send(cfg, "orders", "Orders", "BUY 1 SAP", now=noon, _post=post)
    assert sent[-1][0] == "http://ntfy:80/t1" and sent[-1][2]["Priority"] == "default"
    assert not alerts.send(cfg, "orders", "Orders", "x", now=night, _post=post)        # quiet hours
    assert alerts.send(cfg, "kill_switch", "Kill", "x", now=night, _post=post)        # urgent gets through
    assert sent[-1][2]["Priority"] == "high"
    assert not alerts.send({"alerts": {"enabled": False}}, "errors", "x", "y", _post=post)
    def boom(*a): raise OSError("no network")
    assert not alerts.send(cfg, "errors", "x", "y", now=noon, _post=boom)             # never raises


def test_alerts_from_paper_run(monkeypatch):
    got = []
    monkeypatch.setattr(alerts, "send", lambda cfg, ev, title, msg, **k: got.append((ev, title, msg)))
    alerts.from_paper_run({}, {"execute": True, "kill_switch": "drawdown -16%", "stopped_out": ["SAP"],
                               "orders": [dict(side="BUY", shares=3, instrument="Apple", limit=200, value_eur=550)],
                               "skipped": []})
    assert [g[0] for g in got] == ["kill_switch", "stops", "orders"]
