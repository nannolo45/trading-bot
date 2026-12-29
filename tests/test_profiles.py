"""The "How it behaves" card: every preloaded strategy and portfolio has a complete one."""
import pytest

from tradebot import library, portfolio
from tradebot.config import read_yaml
from ui import profile

PRELOADED = ["bollinger_reversion", "donchian_breakout", "ema_crossover", "macd_trend", "momentum",
             "rsi_mean_reversion", "sma_crossover"]
BOOKS = ["core", "steady_trend_stocks", "stocks_bonds_gold", "trend_vote"]


@pytest.mark.parametrize("spec", [library.load(f"{n}/v001") for n in PRELOADED] +
                         [portfolio.load(f"{n}/v001") for n in BOOKS], ids=lambda s: s["ref"])
def test_profile_is_complete_and_fits_the_preloaded_version(spec):
    p, fund = profile.find(spec), read_yaml(profile.FILE)["fund"]
    assert p and all(p[k] for k in profile.QUESTIONS)
    assert not profile.is_other_version(spec, p)
    for part in ("crashes", "invented"):
        assert list(p[part]) == list(fund[part])
        assert profile.table(p, fund, part).notna().all().all()
    assert p["worst_year"] < p["typical_year"] < p["best_year"] and p["worst_drop"] < 0


def test_tweaked_and_unknown_versions():
    spec = library.load("momentum/v001")
    tweaked = {**spec, "params": {**spec["params"], "lookback": 100}}
    assert profile.is_other_version(tweaked, profile.find(tweaked))
    assert profile.is_other_version(portfolio.load("core/v002"), profile.find(portfolio.load("core/v002")))
    assert profile.find({"ref": "x/v001", "base": "recipe"}) is None
    assert profile.find({"ref": "portfolio:mine/v001", "kind": "portfolio"}) is None


@pytest.mark.parametrize("page,name", [("strategies", "sma_crossover"), ("portfolio", "steady_trend_stocks")])
def test_card_shows_on_the_pages(tmp_path, monkeypatch, page, name):
    pytest.importorskip("streamlit.testing.v1")
    from test_app import _app, goto
    at = goto(_app(tmp_path, monkeypatch, 120), page)
    next(s for s in at.selectbox if s.label in ("Strategy", "Portfolio")).set_value(name).run()
    assert not at.exception
    assert any("How long to stick with it" in m.value for m in at.markdown) and len(at.table) == 2
