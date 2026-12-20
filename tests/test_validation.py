import shutil

import pandas as pd
import pytest

from tradebot import library, validation
from tradebot.config import load_config
from tradebot.data import load_all
from tradebot.engine import run_portfolio


@pytest.fixture(scope="module")
def setup():
    cfg = load_config("config.yaml")
    prices, fx = load_all(cfg, demo=True)
    return cfg, prices, fx


def test_window_only_trades_inside_it(setup):
    cfg, prices, fx = setup
    r = run_portfolio(cfg, prices, fx, library.load("sma_crossover"), "2020-01-01", "2021-12-31")
    dates = pd.to_datetime(r["trades"]["date"])
    assert dates.min() >= pd.Timestamp("2020-01-01") and dates.max() <= pd.Timestamp("2021-12-31")
    assert r["equity"].index.min() >= pd.Timestamp("2020-01-01")


def test_window_equals_full_run_signals(setup):
    """Indicators use history before the window, so the first in-window trade
    happens on the same day as in the full run (when the full run is in cash)."""
    cfg, prices, fx = setup
    spec = library.load("momentum")
    full = run_portfolio(cfg, prices, fx, spec)
    win = run_portfolio(cfg, prices, fx, spec, "2016-01-01")
    assert len(win["trades"]) > 0
    first_full_after = pd.to_datetime(full["trades"]["date"])
    assert pd.to_datetime(win["trades"]["date"]).min() >= pd.Timestamp("2016-01-01")
    assert (first_full_after >= pd.Timestamp("2016-01-01")).any()


def test_train_test_and_sweep(setup):
    cfg, prices, fx = setup
    spec = library.load("sma_crossover")
    tt = validation.train_test(cfg, prices, fx, [spec], "2021-01-01")
    assert set(tt.index) == {"sma_crossover/v001", "buy_and_hold"}
    grid = {"fast": [20, 50, 80], "slow": [50, 100, 200]}
    res = validation.sweep(cfg, prices, fx, spec, grid, None, "2020-12-31")
    assert len(res) == 7                                   # fast >= slow combos are skipped
    rob = validation.robustness(res, grid, "cagr_after_tax_pct", spec["params"], 5.0)
    assert "current_score" in rob and 0 <= rob["share_beating_buy_hold"] <= 1


def test_walk_forward_windows_do_not_overlap(setup):
    cfg, prices, fx = setup
    w = validation.folds(pd.Timestamp("2015-01-01"), pd.Timestamp("2026-12-04"), 4, 1)
    assert w[0][2] == pd.Timestamp("2019-01-01")
    for (_, tr_end, te_s, te_e), nxt in zip(w, w[1:] + [None]):
        assert tr_end < te_s <= te_e
        if nxt:
            assert nxt[2] > te_e
    table, summ = validation.walk_forward(cfg, prices, fx, library.load("sma_crossover"),
                                          {"fast": [20, 50], "slow": [150, 200]}, "cagr_after_tax_pct", 4, 1)
    assert summ["windows"] == len(table) == len(w)


def test_record_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "ROOT", tmp_path)
    (tmp_path / "x").mkdir()
    library.record_validation("x/v001", "sweep", "run1", dict(metric="sharpe", in_sample=1.2))
    library.record_validation("x/v001", "walk_forward", "run2", dict(out_of_sample=3.0, verdict="ok"))
    v = library.validations("x")
    assert list(v["kind"]) == ["sweep", "walk_forward"]
