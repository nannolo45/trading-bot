import numpy as np
import pandas as pd
import pytest

from tradebot import library
from tradebot.strategies import PARAMS, STRATEGIES, signal_for


def prices(n=600, seed=1):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n)))
    idx = pd.bdate_range("2018-01-01", periods=n)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close}, index=idx)


@pytest.mark.parametrize("ref", library.all_refs())
def test_preloaded_versions_load_and_give_0_or_1(ref):
    spec = library.load(ref)
    if spec["base"] == "recipe":  # crystallized by the lab; its params come from the recipe
        assert "_recipe" in spec["params"]
    else:
        assert set(spec["params"]) == set(PARAMS[spec["base"]])
    sig = signal_for(spec["base"], prices(), spec["params"])
    assert set(sig.unique()) <= {0.0, 1.0}
    assert sig.sum() > 0, "strategy never invests on random-walk data"


@pytest.mark.parametrize("base", [b for b in STRATEGIES if b not in ("buy_and_hold", "recipe")])
def test_no_look_ahead(base):
    """Changing future prices must not change past signals."""
    df = prices()
    params = library.load(base)["params"]
    full = signal_for(base, df, params)
    cut = 400
    future_changed = df.copy()
    future_changed.iloc[cut:] *= 1.5
    again = signal_for(base, future_changed, params)
    pd.testing.assert_series_equal(full.iloc[:cut], again.iloc[:cut])


def test_versions_are_appended_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "ROOT", tmp_path / "strategies")
    r1 = library.save_version("my_trend", "sma_crossover", {"fast": 20, "slow": 100}, "first")
    r2 = library.save_version("my_trend", "sma_crossover", {"fast": 30, "slow": 100}, "slower", parent=r1)
    assert (r1, r2) == ("my_trend/v001", "my_trend/v002")
    assert library.load("my_trend")["params"]["fast"] == 30          # latest
    assert library.load("my_trend/v001")["params"]["fast"] == 20
    assert library.load(r2)["parent"] == r1
    library.record_result(r2, "run1", {"cagr_pct": 5.0})
    library.record_result(r2, "run2", {"cagr_pct": 6.0})
    assert list(library.results("my_trend")["run"]) == ["run1", "run2"]
    with pytest.raises(ValueError):
        library.save_version("Bad Name!", "sma_crossover", {})
