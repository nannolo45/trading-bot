"""The strategy lab: recipes, the locked holdout, budgets and the promotion gate (demo data)."""
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from tradebot import lab, library, recipe as rcp
from tradebot.config import load_config
from tradebot.engine import run
from tradebot.strategies import signal_for

DIP = {"params": {"rsi_len": 3, "trend_len": 150, "buy_below": 15},
       "indicators": {"rsi": {"fn": "rsi", "period": "rsi_len"}, "trend": {"fn": "sma", "period": "trend_len"}},
       "entry": {"all": ["close > trend", "rsi < buy_below"]}, "exit": {"any": ["rsi > 65"]}, "max_hold_days": 10}
WHY = dict(
    headline="Stay invested while the medium-term trend is up, step aside when it turns down.",
    idea="Hold a stock while its 20-day exponential average is above its 100-day one, and sit in cash otherwise. "
         "That keeps you in long rises and out of most long falls.",
    why_it_works="Prices trend because investors react slowly to news and then pile in; big funds also rebalance "
                 "gradually. Selling when the trend turns avoids the worst of crashes, at the cost of whipsaws.",
    inspiration="The classic moving-average crossover (ema_crossover/v001, sma_crossover/v001): we kept the idea "
                "and used faster averages.",
    what_we_tried="v001 used 20/100. We tried 10/50 (too many trades eaten by fees) and 50/200 (too slow to exit).",
    when_it_struggles="Sideways, choppy markets: it buys after rises and sells after dips, losing a little each time.",
)
TREND = {"params": {"fast": 20, "slow": 100},
         "indicators": {"f": {"fn": "ema", "period": "fast"}, "s": {"fn": "ema", "period": "slow"}},
         "when": "f > s"}


def prices(n=900, seed=3):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n)))
    idx = pd.bdate_range("2018-01-01", periods=n)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close}, index=idx)


# ------------------------------------------------------------------ recipes --
@pytest.mark.parametrize("expr", ["__import__('os')", "close.__class__", "open('x')", "'a' < close",
                                  "[c for c in close]", "lambda: 1", "close if 1 else 2", "x[0]"])
def test_unsafe_conditions_are_refused(expr):
    assert rcp.check({"entry": expr})


def test_unknown_names_and_bad_indicators_are_refused():
    assert rcp.check({"entry": "foo > 1"})
    assert rcp.check({"indicators": {"x": {"fn": "nope"}}, "entry": "x > 1"})
    assert rcp.check({"indicators": {"x": {"fn": "sma", "period": "missing"}}, "entry": "x > 1"})
    assert rcp.check({"when": "close > 1", "entry": "close > 1"})
    assert rcp.check(DIP) == []


@pytest.mark.parametrize("recipe", [DIP, TREND, {**TREND, "rebalance": "monthly"},
                                    {"indicators": {"m": {"fn": "macd_hist"}, "hi": {"fn": "highest", "period": 20, "of": "m"}},
                                     "entry": "crosses_above(m, 0) and rising(close, 3)", "exit": "m < 0",
                                     "stop_loss_pct": 5, "take_profit_pct": 10}])
def test_recipes_have_no_look_ahead(recipe):
    df = prices()
    full = rcp.signal(df, recipe)
    cut = 600
    changed = df.copy()
    changed.iloc[cut:] *= 1.7
    assert set(full.unique()) <= {0.0, 1.0} and full.sum() > 0
    assert full.iloc[:cut - 25].equals(rcp.signal(changed, recipe).iloc[:cut - 25]) or recipe.get("rebalance") == "monthly"
    assert full.iloc[:cut].equals(rcp.signal(df.iloc[:cut], recipe)) or recipe.get("rebalance") == "monthly"


def test_exits_stop_and_hold_limit():
    df = prices()
    always = {"entry": "close > 0", "exit": "close < 0", "max_hold_days": 5}
    sig = rcp.signal(df, always)
    runs = (sig != sig.shift()).cumsum()[sig == 1].value_counts()
    assert runs.max() <= 5
    stop = rcp.signal(df, {"entry": "close > 0", "stop_loss_pct": 3})
    assert (stop == 0).any()


def test_cross_asset_uses_other_instrument_without_look_ahead():
    me, other = prices(seed=1), prices(seed=2)
    rcp.set_market({"OTHER": other})
    r = {"indicators": {"o": {"fn": "close", "instrument": "OTHER"}, "os": {"fn": "sma", "period": 50, "instrument": "OTHER"}},
         "when": "o > os"}
    a = rcp.signal(me, r)
    rcp.set_market({"OTHER": other.iloc[:500]})
    b = rcp.signal(me.iloc[:500], r)
    assert a.iloc[:500].equals(b)
    rcp.set_market({})
    with pytest.raises(KeyError):
        rcp.signal(me, r)


def test_recipe_runs_through_signal_for():
    df = prices()
    assert signal_for("recipe", df, {"_recipe": TREND, "fast": 10}).sum() != signal_for("recipe", df, {"_recipe": TREND}).sum()


# ---------------------------------------------------------------------- lab --
@pytest.fixture
def labdir(tmp_path, monkeypatch):
    for f in ["config.yaml"]:
        shutil.copy(f, tmp_path / f)
    for d in ["strategies", "portfolios"]:
        shutil.copytree(d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__", "*.csv"))
    monkeypatch.chdir(tmp_path)
    cfg = load_config("config.yaml")
    cfg["backtest"]["end"] = "2026-06-30"
    cfg["lab"]["instruments"] = cfg["lab"]["instruments"][:2]  # faster
    cfg["lab"] = {**(cfg.get("lab") or {}), "allow_demo_crystallize": True}
    return cfg


def test_research_never_sees_the_holdout(labdir):
    cfg = labdir
    data = lab.Data(cfg, "demo")
    end = data.p["research_end"]
    assert all(df.index.max() <= end for df in data.research.values())
    assert data.p["last"] - end > pd.Timedelta(days=700)
    lab.save_draft("dip", recipe=DIP, agent="t")
    out = lab.backtest(cfg, ["lab:dip"], "t", data)
    eq = pd.read_csv(Path(out["report_folder"]) / "equity.csv", index_col=0, parse_dates=True)
    assert eq.index.max() <= end


def test_drafts_are_versioned_and_forks_keep_family(labdir):
    a = lab.save_draft("dip", recipe=DIP, agent="t")
    b = lab.save_draft("dip", parent="lab:dip", params={"buy_below": 10}, agent="t")
    c = lab.save_draft("dip2", parent="lab:dip/v001", params={"rsi_len": 2}, agent="t")
    assert (a["ref"], b["ref"], c["ref"]) == ("lab:dip/v001", "lab:dip/v002", "lab:dip2/v001")
    assert c["family"] == "dip"
    assert lab.load("lab:dip/v002")["params"]["buy_below"] == 10
    assert lab.load("lab:dip/v001")["params"]["buy_below"] == 15
    with pytest.raises(lab.LabError):
        lab.save_draft("bad", recipe={"entry": "__import__('os')"})
    f = lab.save_draft("mom", parent="momentum/v001", params={"lookback": 126}, agent="t")
    assert lab.load(f["ref"])["base"] == "momentum"


def test_budget_is_enforced(labdir):
    cfg = labdir
    cfg["lab"]["daily_backtest_budget"] = 3
    data = lab.Data(cfg, "demo")
    lab.save_draft("dip", recipe=DIP)
    lab.backtest(cfg, ["lab:dip"], "t", data, write_report=False)
    with pytest.raises(lab.LabError, match="budget"):
        lab.run_sweep(cfg, "lab:dip", "t", {"rsi_len": [2, 3, 4]}, data)
    assert lab.budget_left(cfg, "other") == 3


def test_demo_data_cannot_be_crystallized_by_default(labdir):
    cfg = labdir
    cfg["lab"]["allow_demo_crystallize"] = False
    lab.save_draft("trend", recipe=TREND)
    with pytest.raises(lab.LabError, match="Demo"):
        lab.crystallize(cfg, "lab:trend", "t", data=lab.Data(cfg, "demo"), explanation=WHY)


def test_failed_checks_leave_the_holdout_unspent(labdir):
    cfg = labdir
    cfg["lab"]["gate"] = {"min_round_trips": 100000}
    lab.save_draft("trend", recipe=TREND)
    out = lab.crystallize(cfg, "lab:trend", "t", data=lab.Data(cfg, "demo"), explanation=WHY)
    assert not out["crystallized"] and "not used" in out["holdout"]
    assert lab.holdout_log().empty


def test_crystallize_freezes_into_library_once(labdir):
    cfg = labdir
    cfg["lab"]["gate"] = dict(min_round_trips=1, walk_forward_positive_share=0, robustness_keep=-99,
                              deflated_sharpe_confidence=0, min_positive_instruments=0,
                              similar_return_pct=1000, drawdown_reduction=-100)
    data = lab.Data(cfg, "demo")
    lab.save_draft("trend", recipe=TREND, agent="t")
    lab.journal("t", "EMA trend idea", "lab:trend/v001")
    with pytest.raises(lab.LabError, match="Explain"):
        lab.crystallize(cfg, "lab:trend", "t", data=data, explanation={"headline": "it works"})
    assert lab.holdout_log().empty and lab.experiments().empty    # refused before spending anything
    out = lab.crystallize(cfg, "lab:trend", "t", notes="test", data=data, explanation=WHY)
    assert out["crystallized"], out
    spec = library.load(out["library_ref"])
    assert spec["base"] == "recipe" and spec["crystallized"]["family"] == "trend"
    assert (Path("strategies/trend/v001_report.md")).read_text().count("EMA trend idea") == 1
    r = run(data.cfg, data.full, data.fx_full, spec)       # the engine and paper bot can use it
    assert spec["crystallized"]["tested_on"] == ["SXR8.DE", "EXSA.DE"]
    assert len(r["trades"]) > 0
    doc = Path(out["brief"]).read_text()
    for part in ["## The idea", "## The rules", "## Results", "## Why it should work", "## Inspiration",
                 "## How it evolved", "## When it struggles", "Locked test: buy and hold", "ema_crossover/v001",
                 "`f` = 20-day exponential average (setting `fast`)", "Hold the stock while"]:
        assert part in doc, part
    with pytest.raises(lab.LabError, match="already had its look"):
        lab.crystallize(cfg, "lab:trend", "t", data=data, explanation=WHY)
    assert len(lab.holdout_log()) == 1
    cfg["lab"]["max_holdout_attempts"] = 1
    lab.save_draft("trend", parent="lab:trend", params={"fast": 30})
    with pytest.raises(lab.LabError, match="holdout attempts"):
        lab.crystallize(cfg, "lab:trend", "t", data=data, explanation=WHY)


def test_deflated_sharpe_gets_stricter_with_more_tries():
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0.0005, 0.01, 2000))
    one = lab.deflated_sharpe(r, [])["dsr"]
    many = lab.deflated_sharpe(r, list(rng.normal(0, 0.03, 500)))["dsr"]
    assert one > many


def test_snapshot_round_trip(labdir, tmp_path):
    Path("data_cache").mkdir()
    prices().to_csv("data_cache/SAP.DE_2015-01-01_latest.csv")
    z = lab.make_snapshot()
    assert lab.load_snapshot(z) == ["SAP.DE_2015-01-01_latest.csv"]
    assert lab.data_source("auto") == "snapshot"


def test_cli_and_mcp(labdir):
    import json
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, str(root / "lab.py"), "--data", "demo", "draft", "x",
                          "--recipe", json.dumps(TREND)], capture_output=True, text=True,
                         env={"PYTHONPATH": str(root), "PATH": ""})
    assert json.loads(out.stdout)["ref"] == "lab:x/v001", out.stderr
    pytest.importorskip("mcp.server.mcpserver")
    import asyncio
    sys.path.insert(0, str(root))
    import lab_mcp
    names = {t.name for t in asyncio.run(lab_mcp.server.list_tools())}
    assert {"draft_strategy", "backtest", "crystallize", "gate_check"} <= names
    assert not any("paper" in n and n != "paper_status" for n in names)


def test_brief_describes_entry_exit_rules():
    from tradebot import brief
    spec = dict(ref="lab:dip/v001", base="recipe", recipe={k: v for k, v in DIP.items() if k != "params"},
                params={**DIP["params"], "_recipe": DIP})
    text = "\n".join(brief.describe_rules(spec))
    assert "Buy when all" in text and "Sell when any" in text and "after 10 trading days" in text
    assert "3-day RSI (0 to 100, low = oversold) (setting `rsi_len`)" in text
    assert brief.check(brief.template())          # the template itself is not an explanation
    assert brief.check(WHY) == []


def test_lab_server_starts_and_stops(labdir, monkeypatch):
    import socket
    import sys
    import time
    pytest.importorskip("mcp.server.mcpserver")
    from tradebot import lab_server
    root = Path(__file__).resolve().parents[1]
    shutil.copy(root / "lab_mcp.py", "lab_mcp.py")
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.delenv("LAB_MCP_TOKEN", raising=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert not lab_server.status()["running"]
    tok = lab_server.token()
    assert len(tok) > 20 and lab_server.token() == tok
    st = lab_server.start(port, wait=20)
    try:
        assert st["running"] and st["listening"]
        import urllib.request, urllib.error
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=b"{}"), timeout=5)
        assert e.value.code == 401                      # no token, no access
        assert not Path("lab/mcp_seen.json").exists()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=b"{}", headers={
            "Authorization": f"Bearer {tok}", "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"})
        try:
            urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError:
            pass                                        # a bad MCP message, but the token was right
        assert Path("lab/mcp_seen.json").exists()     # the app can show "connected"
    finally:
        lab_server.stop()
    assert not lab_server.status()["running"]
    lab_server.set_autostart(True)
    assert lab_server.status()["autostart"]


def test_activity_feed_and_status(labdir):
    import asyncio
    import sys
    from tradebot import activity
    assert activity.status()["state"] == "never"
    pytest.importorskip("mcp.server.mcpserver")
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    import lab_mcp
    monkey_data = lab_mcp.DATA
    lab_mcp.DATA = "demo"
    try:
        asyncio.run(lab_mcp.server.call_tool("draft_strategy", {"name": "t1", "recipe": TREND, "agent": "claude"}))
        asyncio.run(lab_mcp.server.call_tool("backtest", {"refs": ["lab:t1"]}))
        asyncio.run(lab_mcp.server.call_tool("crystallize", {"ref": "lab:t1", "explanation": {"headline": "x"}}))
    finally:
        lab_mcp.DATA = monkey_data
    ev = activity.events()
    assert [e["tool"] for e in ev] == ["crystallize", "backtest", "draft_strategy"]
    assert all(e["agent"] == "claude" for e in ev)                  # name remembered between calls
    assert ev[2]["summary"] == "Saved lab:t1/v001" and ev[2]["state"] == "done"
    assert "after tax" in ev[1]["summary"] and "buy and hold" in ev[1]["summary"]
    assert ev[0]["state"] == "error" and "Explain" in ev[0]["summary"]
    st = activity.status()
    assert st["state"] == "working" and st["agents"] == ["claude"]
    eid = activity.start("sweep", "claude", "lab:t1")
    st = activity.status()
    assert st["running"] and st["running"][0]["ref"] == "lab:t1"
    activity.finish(eid, "sweep", "claude", "lab:t1", {"table": [1, 2], "robustness": {"best": {"x": 1}, "best_score": 3.0,
                                                                                    "share_positive": 0.5}}, 0)
    assert "2 settings tried" in activity.events()[0]["summary"]


def test_lab_list_is_separate_from_paper_list(labdir):
    cfg = labdir
    data = lab.Data(cfg, "demo")
    assert list(data.describe()["instruments"]) == ["SXR8.DE", "EXSA.DE"]
    assert [i["yahoo"] for i in cfg["instruments"]] == ["SXR8.DE", "SAP.DE", "AAPL", "MSFT"]   # paper list unchanged
    lab.save_draft("trend", recipe=TREND)
    lab.backtest(cfg, ["lab:trend"], "t", data, write_report=False)
    exp = lab.experiments()
    assert exp.iloc[-1]["universe"] == "EXSA.DE,SXR8.DE"
    # tries on another instrument set don't count
    assert lab._family_trials("trend", "demo", cfg, "AAPL,MSFT,SAP.DE,SXR8.DE") == []
    assert len(lab._family_trials("trend", "demo", cfg, "EXSA.DE,SXR8.DE")) == 1


def test_paper_refuses_strategy_tested_on_other_instruments(labdir):
    cfg = labdir
    spec = dict(ref="x/v001", crystallized=dict(tested_on=["SXR8.DE", "EXSA.DE"]))
    assert "tested on EXSA.DE, SXR8.DE" in library.instrument_mismatch(spec, cfg["instruments"])
    assert library.instrument_mismatch(spec, cfg["lab"]["instruments"]) is None
    assert library.instrument_mismatch(library.load("momentum"), cfg["instruments"]) is None
    from tradebot import ibkr
    cfg["ibkr"] = {**cfg["ibkr"], "enabled": True, "port": 4002}
    folder = Path("strategies/x"); folder.mkdir()
    (folder / "v001.yaml").write_text(yaml.safe_dump(dict(name="x", version=1, base="recipe", params={},
                                                          recipe=TREND, crystallized=spec["crystallized"])))
    cfg["ibkr"]["strategy"] = "x/v001"
    with pytest.raises(SystemExit, match="Not trading"):
        ibkr.run_paper(cfg)


def test_bond_and_gold_tax():
    from tradebot.tax import yearly_tax
    cfg = dict(rate=0.25, soli=0.055, church_tax=0.0, allowance_eur=0,
               partial_exemption={"equity_etf": 0.3})
    lots = pd.DataFrame([
        dict(kind="gold_etc", buy_date="2020-01-02", sell_date="2021-06-01", gain_eur=1000.0),   # > 1 year: free
        dict(kind="gold_etc", buy_date="2021-01-04", sell_date="2021-06-01", gain_eur=100.0),    # < 1 year: taxed
        dict(kind="bond_etf", buy_date="2021-01-04", sell_date="2021-06-01", gain_eur=200.0),    # no exemption
        dict(kind="equity_etf", buy_date="2021-01-04", sell_date="2021-06-01", gain_eur=100.0)])  # 70% taxed
    t = yearly_tax(lots, cfg)
    assert t.iloc[0]["taxable"] == pytest.approx(100 + 200 + 70)
