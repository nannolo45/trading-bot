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


# ------------------------------------------------------- gatekeeper model --
from tradebot import gatekeeper_model  # noqa: E402

CFG_ON = {"gatekeeper": {"model": {"enabled": True, "url": "http://pc:11434", "name": "qwen3.5:9b"}}}


def _card():
    prices = {"SXR8.DE": _px(), "4GLD.DE": _px(seed=2)}
    return gatekeeper.situation_card({"instruments": [{"yahoo": "SXR8.DE", "name": "S&P fund"}]}, prices, SPEC)


def test_model_sees_a_blind_card_and_its_answer_is_checked():
    seen = {}

    def post(url, body, timeout, api_key=""):
        seen.update(url=url, body=body)
        return {"message": {"content": json.dumps({"action": "hold_buys", "confidence": 1.7, "reason": "fast fall"})}}
    ans = gatekeeper_model.ask(CFG_ON, _card(), post=post)
    assert ans["action"] == "hold_buys" and ans["confidence"] == 1.0 and ans["model"] == "qwen3.5:9b"
    assert seen["url"] == "http://pc:11434/api/chat" and seen["body"]["options"]["temperature"] == 0
    user = seen["body"]["messages"][1]["content"]
    for leak in ("SXR8", "4GLD", "S&P fund", "test", _card()["date"]):
        assert leak not in user
    assert "ASSET_1" in user and "ASSET_2" in user
    assert seen["body"]["format"]["properties"]["action"]["enum"] == gatekeeper.RULE_ACTIONS


@pytest.mark.parametrize("content", ['{"action": "sell_everything", "confidence": 1, "reason": "x"}', "not json"])
def test_invalid_model_answers_become_logged_errors(content):
    ans = gatekeeper_model.ask(CFG_ON, _card(), post=lambda *a: {"message": {"content": content}})
    assert "error" in ans and "action" not in ans


def test_unreachable_pc_is_an_error_not_a_crash(labdir):
    cfg = {**labdir, "gatekeeper": {"model": {"enabled": True, "url": "http://127.0.0.1:9", "timeout_s": 2}}}
    entry = gatekeeper.shadow_day(cfg, {"A.DE": _px(), "B.DE": _px(seed=2)}, SPEC)
    assert "error" in entry["deciders"]["model"] and entry["deciders"]["rules"]["action"]
    assert "can't reach" in gatekeeper_model.check(cfg)["message"].lower()


def test_check_says_when_the_model_is_not_downloaded():
    res = gatekeeper_model.check(CFG_ON, get=lambda url: {"models": [{"name": "qwen3.5:4b"}]})
    assert not res["ok"] and "isn't downloaded" in res["message"]
    assert gatekeeper_model.check(CFG_ON, get=lambda url: {"models": [{"name": "qwen3.5:9b"}]})["ok"]


def test_model_is_scored_on_later_weeks_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rows = gatekeeper.replay({}, {"A.DE": _px(900, crash_at=600), "B.DE": _px(900, seed=5)}, SPEC, step=5, horizon=20)
    asked = []

    def asker(card):
        asked.append(card["date"])
        return {"action": "flag", "confidence": 0.5, "reason": "r", "model": "m"}
    res = gatekeeper_model.evaluate({}, rows, n=10, train_share=0.6, asker=asker)
    cut = sorted(r["date"] for r in rows)[int(len(rows) * 0.6)]
    assert len(asked) == 10 and min(asked) >= cut
    p = res["avg_return_per_decision_pct"]
    assert p["model"] == p["always_proceed"]          # flag trades like proceed
    assert (tmp_path / res["saved"]).exists()


CFG_LM = {"gatekeeper": {"model": {"enabled": True, "url": "http://pc:1234", "name": "qwen/qwen3.5-9b",
                                   "api_key": "tok"}}}


def test_lm_studio_is_detected_and_asked_through_its_openai_api():
    assert gatekeeper_model.settings(CFG_LM)["provider"] == "lmstudio"
    assert gatekeeper_model.settings(CFG_ON)["provider"] == "ollama"
    seen = {}

    def post(url, body, timeout, api_key=""):
        seen.update(url=url, body=body, key=api_key)
        reply = '<think>hmm</think>{"action": "flag", "confidence": 0.4, "reason": "trails buy-and-hold"}'
        return {"choices": [{"message": {"content": reply}}]}
    ans = gatekeeper_model.ask(CFG_LM, _card(), post=post)
    assert ans["action"] == "flag" and seen["url"] == "http://pc:1234/v1/chat/completions" and seen["key"] == "tok"
    fmt = seen["body"]["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["schema"]["properties"]["action"]["enum"] == gatekeeper.RULE_ACTIONS


def test_lm_studio_check_lists_offered_models():
    ok = gatekeeper_model.check(CFG_LM, get=lambda url: {"data": [{"id": "qwen/qwen3.5-9b"}]})
    assert ok["ok"]
    missing = gatekeeper_model.check(CFG_LM, get=lambda url: {"data": [{"id": "qwen/qwen3.5-4b"}]})
    assert not missing["ok"] and "qwen/qwen3.5-4b" in missing["message"]
