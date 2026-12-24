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
    """Open a page (module name in ui/): its section in the sidebar, then its tab."""
    from ui import nav
    section = nav.section_of(page)
    at.sidebar.radio(key="section").set_value(section).run()
    if len(nav.sections()[section][2]) > 1:
        at.radio(key=f"sub_{section}").set_value(page).run()
    return at


def test_app_runs_demo_backtest(tmp_path, monkeypatch):
    at = _app(tmp_path, monkeypatch, 120)
    assert not at.exception
    assert at.sidebar.radio(key="section").value == "strategies"     # opens on the strategy library
    goto(at, "backtest")
    next(t for t in at.toggle if t.key == "demo_main").set_value(True).run()   # demo data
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
    from ui import nav
    old = {"backtest", "strategies", "compare", "validate", "lab", "portfolio", "paper", "paper_tracking", "risk",
           "alerts", "tax_export", "history", "guide", "settings"}
    assert old | {"holdings", "replay"} <= set(nav.all_pages())   # nothing removed, Overview and Replay added
    for page in nav.all_pages():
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


def test_replay_day_by_day(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch, 120), "replay")
    assert not at.exception
    next(r for r in at.radio if r.key == "rp_prices").set_value("Simulated market (demo data)").run()
    next(b for b in at.button if b.key == "rp_prepare").click().run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert any("day 1 of" in m.value for m in at.markdown)
    at.selectbox(key="rp_speed").set_value("1 month").run()
    next(b for b in at.button if b.key == "rp_next").click().run()
    assert any("day 22 of" in m.value for m in at.markdown)
    assert at.metric and not at.exception


def test_bookmark_opens_page(tmp_path, monkeypatch):
    shutil.copy("app.py", tmp_path / "app.py")
    shutil.copy("config.yaml", tmp_path / "config.yaml")
    for d in ["tradebot", "ui", "strategies", "portfolios", "docs", ".streamlit"]:
        shutil.copytree(d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(str(tmp_path / "app.py"), default_timeout=120)
    at.query_params["page"] = "alerts"
    at.run()
    assert at.sidebar.radio(key="section").value == "bots"
    assert at.radio(key="sub_bots").value == "alerts"


def test_holdings_overview(tmp_path, monkeypatch):
    at = goto(_app(tmp_path, monkeypatch, 120), "holdings")
    assert not at.exception
    assert any("No snapshot" in i.value for i in at.info)
    paper = tmp_path / "paper"
    paper.mkdir()
    (paper / "equity.csv").write_text("date,nlv_eur,cash_eur\n2026-12-17,10000,4000\n2026-12-18,10150,4000\n")
    (paper / "positions.csv").write_text("date,instrument,shares,avg_cost\n2026-12-18,SAP,20,300\n")
    (paper / "fills.csv").write_text("exec_id,time,instrument,side,shares,price,commission,commission_ccy,stop\n"
                                     "1,2026-12-17 09:01:00,SAP,BUY,20,300,3,EUR,False\n")
    at.run()
    assert not at.exception, at.exception
    assert any("10,150" in m.value for m in at.metric)
    assert len(at.dataframe) == 2
    next(b for b in at.button if b.label == "Paper bot settings").click().run()
    assert at.sidebar.radio(key="section").value == "bots"


@pytest.mark.parametrize("page", ["backtest", "replay", "portfolio", "validate"])
def test_hourly_candles(tmp_path, monkeypatch, page):
    before = Path("config.yaml").read_text()
    at = goto(_app(tmp_path, monkeypatch, 120), page)
    candles, demo, button = {"backtest": ("bt_candles", "demo_main", "Run backtest"),
                             "replay": ("rp_candles", None, "Prepare replay"),
                             "portfolio": ("pf_candles", "pf_demo", "Run backtest"),
                             "validate": ("val_candles", "val_demo", "Run walk-forward")}[page]
    at.radio(key=candles).set_value("1h").run()
    if demo:
        at.toggle(key=demo).set_value(True).run()
    else:
        at.radio(key="rp_prices").set_value("Simulated market (demo data)").run()
    if page == "validate":
        next(s for s in at.selectbox if s.key == "val_name").set_value("sma_crossover").run()
        next(r for r in at.radio if r.label == "Check").set_value("Walk-forward").run()
    next(b for b in at.button if b.label == button).click().run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert (tmp_path / "config.yaml").read_text() == before       # paper trading stays on daily candles
    if page == "validate":
        assert "demo hourly" in (tmp_path / "strategies" / "sma_crossover" / "validation.csv").read_text()
    else:
        assert list((tmp_path / "runs").glob("*_hourly_DEMO"))
    if page == "replay":
        at.selectbox(key="rp_speed").set_value("1 candle").run()
        next(b for b in at.button if b.key == "rp_next").click().run()
        assert any("candle 2 of" in m.value for m in at.markdown)
        at.selectbox(key="rp_speed").set_value("1 week").run()
        next(b for b in at.button if b.key == "rp_next").click().run()
        assert not at.exception and at.metric
