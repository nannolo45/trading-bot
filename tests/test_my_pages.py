"""Smoke tests for the portfolio, risk, alerts, paper tracking and tax pages."""
import shutil

import pandas as pd
import pytest
import yaml

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


def _app(tmp_path, monkeypatch):
    shutil.copy("app.py", tmp_path / "app.py")
    shutil.copy("config.yaml", tmp_path / "config.yaml")
    for d in ["tradebot", "ui", "strategies", "portfolios", "docs", ".streamlit"]:
        shutil.copytree(d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.chdir(tmp_path)
    return AppTest.from_file(str(tmp_path / "app.py"), default_timeout=300).run()


def goto(at, page):
    """Open a page (module name in ui/): its section in the sidebar, then its tab."""
    from ui import nav
    section = nav.section_of(page)
    at.sidebar.radio(key="section").set_value(section).run()
    if len(nav.sections()[section][2]) > 1:
        at.radio(key=f"sub_{section}").set_value(page).run()
    return at


def ok(at):
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]


def test_portfolio_page_backtest_and_save(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch), "portfolio")
    ok(at)
    next(t for t in at.toggle if t.key == "pf_demo").set_value(True).run()
    next(b for b in at.button if b.key == "pf_run").click().run()
    ok(at)
    assert list((tmp_path / "runs").glob("*/exposure_*.csv"))
    slider = next(s for s in at.slider if s.label == "Most invested (%)")
    slider.set_value(70).run()
    next(b for b in at.button if b.label == "Save as new version").click().run()
    ok(at)
    assert (tmp_path / "portfolios" / "core" / "v003.yaml").exists()
    next(b for b in at.button if b.label == "Use for paper trading").click().run()
    assert "portfolio:core" in (tmp_path / "config.yaml").read_text()


def test_risk_page_compare(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch), "risk")
    ok(at)
    next(t for t in at.toggle if t.key == "rk_demo").set_value(True).run()
    next(b for b in at.button if b.key == "rk_run").click().run()
    ok(at)
    assert at.dataframe


def test_alerts_page_saves(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch), "alerts")
    ok(at)
    next(t for t in at.toggle if t.label == "Send alerts").set_value(True).run()
    next(b for b in at.button if b.label == "Save alert settings").click().run()
    assert "enabled: true" in (tmp_path / "config.yaml").read_text().split("alerts:")[1][:200]


def test_paper_tracking_page_without_data(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch), "paper_tracking")
    ok(at)
    assert any("No snapshots yet" in i.value for i in at.info)


def test_tax_page_from_backtest(tmp_path, monkeypatch):
    at = _app(tmp_path, monkeypatch)
    run = tmp_path / "runs" / "2026-01-01_000000_x"
    run.mkdir(parents=True)
    pd.DataFrame([dict(instrument="SAP", kind="stock", buy_date="2024-01-02", sell_date="2025-03-03", shares=5,
                       cost_eur=1000, proceeds_eur=1200, gain_eur=200)]).to_csv(run / "tax_lots_sma.csv", index=False)
    pd.DataFrame({"x": [1]}).to_csv(run / "summary.csv")
    at = goto(at, "tax_export")
    next(r for r in at.radio if r.label == "From").set_value("A backtest run").run()
    at.number_input[0].set_value(2025).run()
    ok(at)
    assert any("Zeile 20" in str(d.value) for d in at.dataframe)


def test_steady_trend_portfolio_page(tmp_path, monkeypatch):
    from tradebot import universes
    rows = universes._rows("sp500_2026_12")[:40]
    monkeypatch.setattr(universes, "_rows", lambda name: rows)
    at = goto(_app(tmp_path, monkeypatch), "portfolio")
    at.selectbox(key="pf_name").set_value("steady_trend_stocks").run()
    ok(at)
    assert any("already knows who became big" in w.value for w in at.warning)
    next(n for n in at.number_input if n.label == "Stocks to hold").set_value(5).run()
    next(t for t in at.toggle if (t.key or "").endswith("_market")).set_value(False).run()
    next(t for t in at.toggle if t.key == "pf_demo").set_value(True).run()
    next(b for b in at.button if b.key == "pf_run").click().run()
    ok(at)
    next(b for b in at.button if b.label == "Save as new version").click().run()
    ok(at)
    saved = yaml.safe_load((tmp_path / "portfolios" / "steady_trend_stocks" / "v002.yaml").read_text())
    assert saved["rotation"]["hold"] == 5 and saved["rotation"]["keep"] == 15 and not saved["rotation"]["market"]
    assert saved["limits"]["max_positions"] == 5 and saved["universe"] == "sp500_2026_12" and not saved["instruments"]


def test_switch_portfolio_page(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch), "portfolio")
    at.selectbox(key="pf_name").set_value("stocks_bonds_gold").run()
    ok(at)
    next(n for n in at.number_input if n.label.startswith("Compare the last")).set_value(60).run()
    next(t for t in at.toggle if t.key == "pf_demo").set_value(True).run()
    next(b for b in at.button if b.key == "pf_run").click().run()
    ok(at)
    next(b for b in at.button if b.label == "Save as new version").click().run()
    ok(at)
    assert (tmp_path / "portfolios" / "stocks_bonds_gold" / "v002.yaml").exists()
    next(b for b in at.button if b.label == "Use for paper trading").click().run()
    ok(at)
    goto(at, "risk")
    at.selectbox(key="rk_name").set_value("stocks_bonds_gold").run()
    next(t for t in at.toggle if t.key == "rk_demo").set_value(True).run()
    next(b for b in at.button if b.key == "rk_run").click().run()
    ok(at)
    goto(at, "paper")
    ok(at)
