"""The Lab page renders, shows a crystallized strategy, and can switch the paper bot to it."""
import shutil
from pathlib import Path

import pytest
import yaml

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest

from test_app import goto  # noqa: E402


def test_lab_page(tmp_path, monkeypatch):
    shutil.copy("app.py", tmp_path / "app.py")
    shutil.copy("config.yaml", tmp_path / "config.yaml")
    for d in ["tradebot", "ui", "strategies", "portfolios", "docs", ".streamlit"]:
        if Path(d).exists():
            shutil.copytree(d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__", "*.csv"))
    monkeypatch.chdir(tmp_path)
    folder = Path("strategies/trend_ai")
    folder.mkdir()
    (folder / "v001.yaml").write_text(yaml.safe_dump(dict(
        name="trend_ai", version=1, base="recipe", parent="lab:trend_ai/v001", notes="EMA trend",
        params={"fast": 20, "slow": 100},
        recipe={"indicators": {"f": {"fn": "ema", "period": "fast"}, "s": {"fn": "ema", "period": "slow"}}, "when": "f > s"},
        crystallized=dict(date="2026-12-08 12:00:00", agent="claude", family="trend_ai", data="snapshot",
                          checks={"enough trades": 63}))))
    (folder / "v001_report.md").write_text("# report card")
    (folder / "v001_brief.md").write_text("# trend_ai v001\n\n## The idea\n\nRide the trend.")
    import json, time
    cfg = yaml.safe_load(Path("config.yaml").read_text())
    cfg["lab"].pop("instruments")                      # an older config without the lab list
    Path("config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    Path("lab").mkdir()
    Path("lab/activity.jsonl").write_text(json.dumps(dict(id="a1", t=time.time(), state="running", tool="sweep",
                                                          agent="claude", ref="lab:dip")) + "\n")
    at = AppTest.from_file(str(tmp_path / "app.py"), default_timeout=120).run()
    import tradebot
    assert any(f"Version {tradebot.__version__}" in c.value for c in at.sidebar.caption)
    goto(at, "lab")
    assert not at.exception
    assert any("AI connection" in m.value for m in at.markdown)
    assert any("Agent working" in m.value and "Parameter sweep" in m.value for m in at.sidebar.markdown)
    assert any("Parameter sweep" in m.value and "lab:dip" in m.value for m in at.markdown)   # Live tab
    assert any(b.label == "Start" for b in at.button)
    assert not any("Ride the trend" in m.value for m in at.markdown)   # only the open tab is built
    card = dict(date="2026-12-17", strategy="sma_crossover/v001", instruments={},
                book=dict(planned_buys=0, planned_sells=0))
    Path("paper/gatekeeper").mkdir(parents=True)
    Path("paper/gatekeeper/decisions.jsonl").write_text(json.dumps(dict(
        logged="x", mode="shadow", card=card,
        deciders={"rules": {"action": "flag", "reasons": ["trails buy-and-hold"]}})) + "\n")
    at.session_state["lab_tab"] = "Gatekeeper"
    at.run()
    assert not at.exception
    assert any("model columns stay empty" in c.value for c in at.caption)
    assert any(c.language == "json" and "sma_crossover/v001" in c.value for c in at.code)   # copyable card
    assert any("AI model on your PC" in e.label for e in at.expander)                       # collapsible settings
    at.session_state["lab_tab"] = "Setup"
    at.run()
    next(b for b in at.button if b.label == "Use these six funds for the lab").click().run()
    at.session_state["lab_tab"] = "Candidates"
    at.run()
    assert any("trend_ai" in m.value for m in at.markdown)
    assert any("Ride the trend" in m.value for m in at.markdown)
    assert len(yaml.safe_load(Path("config.yaml").read_text())["lab"]["instruments"]) == 6
    next(b for b in at.button if b.label == "Put on the paper account").click().run()
    assert not at.exception
    assert yaml.safe_load(Path("config.yaml").read_text())["ibkr"]["strategy"] == "trend_ai/v001"
    goto(at, "strategies")
    assert not at.exception
    at.selectbox[0].set_value("trend_ai").run()          # a recipe on the Strategies page
    assert not at.exception
    assert any(n.label == "fast" for n in at.number_input)
    goto(at, "validate")
    at.selectbox(key="val_name").set_value("trend_ai").run()
    assert not at.exception
