"""Blind mode, the embargo gap, look-alike families and the gatekeeper (demo data)."""
import json
import shutil

import numpy as np
import pandas as pd
import pytest

from tradebot import blind, gatekeeper, lab
from tradebot.config import load_config

TREND = {"params": {"slow": 100},
         "indicators": {"s": {"fn": "sma", "period": "slow"}},
         "when": "close > s"}


@pytest.fixture
def labdir(tmp_path, monkeypatch):
    shutil.copy("config.yaml", tmp_path / "config.yaml")
    for d in ["strategies", "portfolios"]:
        shutil.copytree(d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__", "*.csv"))
    monkeypatch.chdir(tmp_path)
    cfg = load_config("config.yaml")
    cfg["backtest"]["end"] = "2026-06-30"
    cfg["lab"]["instruments"] = cfg["lab"]["instruments"][:2]
    return cfg


# ------------------------------------------------------------------ blind --
def test_mask_hides_names_and_unmask_restores_tickers(labdir):
    cfg = labdir
    first, second = cfg["lab"]["instruments"][:2]
    out = {"instruments": {first["yahoo"]: f"{first['name']} (equity_etf)"},
           "trades": [{"instrument": second["name"]}], "note": f"{first['ibkr']['symbol']} rose"}
    masked = blind.mask(out, cfg)
    text = json.dumps(masked)
    for real in (first["yahoo"], first["name"], second["name"], first["ibkr"]["symbol"]):
        assert real not in text
    assert "ASSET_1" in text and "ASSET_2" in text
    recipe = {"indicators": {"m": {"fn": "sma", "period": 200, "instrument": "ASSET_2"}}}
    assert blind.unmask(recipe, cfg)["indicators"]["m"]["instrument"] == second["yahoo"]
    assert blind.unmask("ASSET_9 stays", cfg) == "ASSET_9 stays"


def test_blind_mode_can_be_switched_off(labdir):
    cfg = {**labdir, "lab": {**labdir["lab"], "blind_agents": False}}
    name = cfg["lab"]["instruments"][0]["name"]
    assert blind.mask({"x": name}, cfg) == {"x": name}


# ---------------------------------------------------------------- embargo --
def test_embargo_leaves_a_gap_before_the_holdout(labdir):
    data = lab.Data(labdir, "demo")
    gap = data.p["holdout_start"] - data.p["research_end"]
    assert gap > pd.Timedelta(days=170)
    assert all(df.index.max() <= data.p["research_end"] for df in data.research.values())
    assert "embargo" in data.describe()


# ------------------------------------------------------------ look-alikes --
def test_renamed_idea_counts_as_a_look_alike(labdir):
    cfg = labdir
    data = lab.Data(cfg, "demo")
    lab.save_draft("original", recipe=TREND, agent="t")
    lab.backtest(cfg, ["lab:original"], "t", data, write_report=False)
    lab.save_draft("renamed", recipe={**TREND, "params": {"slow": 95}}, agent="t")
    lab.save_draft("different", recipe={**TREND, "when": "close < s"}, agent="t")
    fams = [a["family"] for a in lab.look_alikes(cfg, lab.load("lab:renamed"), data)]
    assert fams == ["original"]
    assert lab.look_alikes(cfg, lab.load("lab:different"), data) == []


# ------------------------------------------------------------- gatekeeper --
def _px(n=700, seed=1, crash_at=None):
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0004, 0.01, n)
    if crash_at:
        r[crash_at:crash_at + 30] = rng.normal(-0.01, 0.04, 30)
    c = 100 * np.exp(np.cumsum(r))
    idx = pd.bdate_range("2019-01-01", periods=n)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c}, index=idx)


SPEC = {"ref": "test", "base": "recipe", "params": {"_recipe": TREND, "slow": 100}}


def test_card_uses_only_data_up_to_its_day():
    prices = {"A.DE": _px(), "B.DE": _px(seed=2)}
    day = prices["A.DE"].index[400]
    card = gatekeeper.situation_card({}, prices, SPEC, day)
    changed = {t: df.copy() for t, df in prices.items()}
    for df in changed.values():
        df.iloc[401:] *= 3                       # the future changes, the card must not
    assert gatekeeper.situation_card({}, changed, SPEC, day) == card
    assert card["date"] == str(day.date()) and set(card["instruments"]) == {"A.DE", "B.DE"}


def test_rules_hold_buys_in_a_stressed_market_and_only_get_more_cautious():
    card = {"instruments": {"A": dict(planned="buy", vol_percentile_1y=99, drawdown_1y_pct=-25)},
            "book": dict(strategy_6m_pct=1, buy_hold_6m_pct=2, strategy_1y_pct=3, buy_hold_1y_pct=4)}
    assert gatekeeper.rule_baseline(card)["action"] == "hold_buys"
    card["instruments"]["A"].update(vol_percentile_1y=10)
    assert gatekeeper.rule_baseline(card)["action"] == "proceed"
    card["book"].update(strategy_6m_pct=-12, buy_hold_6m_pct=2)
    assert gatekeeper.rule_baseline(card)["action"] == "flag"
    for a in ("hold_buys", "proceed", "flag"):
        assert a in gatekeeper.RULE_ACTIONS


def test_hold_buys_blocks_only_new_buys():
    pos, r = np.array([1, 1, 1, 1]), np.array([0.01, 0.01, 0.01, 0.01])
    held_out = gatekeeper._action_return(pos, r, 0.0, "hold_buys", 2, 0.0)
    held_in = gatekeeper._action_return(pos, r, 1.0, "hold_buys", 2, 0.0)
    assert held_out == pytest.approx(1.01 ** 2 - 1)      # bought only after the hold
    assert held_in == pytest.approx(1.01 ** 4 - 1)       # already held: unaffected
    assert gatekeeper._action_return(pos, r, 1.0, "to_cash", 2, 0.001) == pytest.approx(-0.001)


def test_replay_labels_and_scores_without_touching_orders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    prices = {"A.DE": _px(900, crash_at=600), "B.DE": _px(900, seed=5)}
    rows = gatekeeper.replay({}, prices, SPEC, step=5, horizon=20)
    assert len(rows) > 50
    for row in rows:
        assert set(row["outcomes"]) == set(gatekeeper.ACTIONS)
        assert row["label"] in gatekeeper.ACTIONS
        if row["label"] != "proceed":
            assert row["outcomes"][row["label"]] - row["outcomes"]["proceed"] >= 0.5
    s = gatekeeper.score(rows)
    p = s["avg_return_per_decision_pct"]
    assert p["hindsight_best"] >= max(p["always_proceed"], p["rules"], p["classic_model"])
    assert not (tmp_path / "paper").exists()


def test_shadow_day_logs_card_and_rule_decision(labdir, monkeypatch):
    cfg = labdir
    prices = {"A.DE": _px(), "B.DE": _px(seed=2)}
    entry = gatekeeper.shadow_day(cfg, prices, SPEC)
    assert entry["mode"] == "shadow" and entry["deciders"]["rules"]["action"] in gatekeeper.RULE_ACTIONS
    assert gatekeeper.recent(5)[0]["card"]["date"] == entry["card"]["date"]
