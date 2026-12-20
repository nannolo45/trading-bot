"""Smoke test of the web app with Streamlit's test runner, on demo data."""
import shutil
from pathlib import Path

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


def _app(tmp_path, monkeypatch, timeout=300):
    shutil.copy("app.py", tmp_path / "app.py")
    shutil.copy("config.yaml", tmp_path / "config.yaml")
    for d in ["tradebot", "ui", "strategies", "portfolios", "docs", ".streamlit"]:
        if Path(d).exists():  # portfolios/ arrives with the portfolio feature
            shutil.copytree(d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.chdir(tmp_path)
    return AppTest.from_file(str(tmp_path / "app.py"), default_timeout=timeout).run()


def goto(at, page):
    """Open a page from the sidebar menu (page = module name in ui/)."""
    return at.sidebar.radio(key="nav").set_value(page).run()


def test_app_runs_demo_backtest(tmp_path, monkeypatch):
    at = _app(tmp_path, monkeypatch, 120)
    assert not at.exception
    at.toggle[0].set_value(True).run()                       # demo data
    next(b for b in at.button if b.label == "Run backtest").click().run()
    assert not at.exception
    assert any((tmp_path / "runs").iterdir())
    assert at.dataframe                                        # results shown
    assert (tmp_path / "strategies" / "sma_crossover" / "results.csv").exists()
    goto(at, "guide")
    assert not at.exception
    assert any("Strategy guide" in m.value for m in at.markdown)   # Guide page
    goto(at, "paper")
    next(b for b in at.button if b.label == "Preview today's orders").click().run()
    assert any("trading is off" in c.value.lower() for c in at.code)


def test_tweak_and_save_new_version(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch, 120), "strategies")
    # Strategies page: the first selectbox is the strategy (alphabetical: bollinger_reversion)
    fast = next(n for n in at.number_input if n.label == "period")
    fast.set_value(25).run()
    next(t for t in at.text_input if t.label.startswith("What did you change")).input("wider window").run()
    next(t for t in at.toggle if t.key and t.key.endswith("_demo")).set_value(True).run()
    next(b for b in at.button if b.label.startswith("Try it now")).click().run()
    assert not at.exception
    assert at.metric                                           # try-run results shown
    next(b for b in at.button if b.label == "Save as new version").click().run()
    assert not at.exception
    v2 = tmp_path / "strategies" / "bollinger_reversion" / "v002.yaml"
    assert v2.exists() and "period: 25" in v2.read_text() and "wider window" in v2.read_text()




@pytest.mark.parametrize("check,button", [("Train/test split", "Run train/test"),
                                          ("Parameter sweep", "Run sweep"),
                                          ("Walk-forward", "Run walk-forward")])
def test_validate_tab(tmp_path, monkeypatch, check, button):
    at = goto(_app(tmp_path, monkeypatch), "validate")
    next(s for s in at.selectbox if s.key == "val_name").set_value("sma_crossover").run()
    next(t for t in at.toggle if t.key == "val_demo").set_value(True).run()
    next(r for r in at.radio if r.label == "Check").set_value(check).run()
    next(b for b in at.button if b.label == button).click().run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    log = tmp_path / "strategies" / "sma_crossover" / "validation.csv"
    assert log.exists()
    if check == "Parameter sweep":
        next(b for b in at.button if b.key == "sw_save").click().run()
        assert not at.exception
        assert (tmp_path / "strategies" / "sma_crossover" / "v002.yaml").exists()


def test_every_page_renders(tmp_path, monkeypatch):
    at = _app(tmp_path, monkeypatch, 120)
    for page in at.sidebar.radio(key="nav").options:
        goto(at, page)
        assert not at.exception, (page, at.exception)
        assert not at.error, (page, [e.value for e in at.error])


def test_compare_versions(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch, 120), "compare")
    next(s for s in at.selectbox if s.key == "cmp_name").set_value("sma_crossover").run()
    next(t for t in at.toggle if t.key == "cmp_demo").set_value(True).run()
    next(b for b in at.button if b.label == "Backtest all versions").click().run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert at.metric and at.dataframe
