"""Backtest page: run strategy versions against buy & hold."""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from tradebot import bars, library
from ui.common import candle_choice, every_ref, go_button, load_any, page_header, run_backtest, show_run


def render(cfg: dict) -> None:
    page_header("Backtest", "Run strategy versions on past prices. Buy & hold is always added, "
                "so you can see whether trading beats doing nothing.")
    refs = every_ref()  # strategy versions, plus portfolio:<name>/vNNN once portfolios exist
    default = [library.resolve(r) for r in cfg.get("active_strategies", []) if r.split("/")[0] in library.names()]
    bt = cfg["backtest"]
    with st.container(border=True):
        chosen = st.multiselect("Strategy or portfolio versions", refs, default=[r for r in default if r in refs],
                                format_func=library.label)
        c1, c2 = st.columns([3, 2])
        label = c1.text_input("Run name (optional)", placeholder="e.g. faster averages")
        run_cfg = candle_choice(cfg, "bt_candles")
        hourly = bars.size(run_cfg) == bars.HOURLY
        c2.text_input("Period (change in Settings)", f"{'last 3 years or so' if hourly else bt['start']} to "
                      f"{bt['end'] or 'today'}", disabled=True)
        c1, c2, c3 = st.columns([1, 1, 1], vertical_alignment="center")
        demo = c1.toggle("Demo data (synthetic, no internet)", value=False, key="demo_main")
        refresh = c2.toggle("Re-download prices", value=False)
        run = c3.button("Run backtest", type="primary", width="stretch", disabled=not chosen)
    if run:
        folder = run_backtest([load_any(r) for r in chosen], run_cfg, label, demo, refresh)
        if folder:
            st.session_state["last_run"] = str(folder)
    last = st.session_state.get("last_run")
    if last and Path(last).exists():
        go_button(st, "Replay this run day by day", "replay", state={"rp_run": last})
        show_run(Path(last))
    else:
        st.info("Pick versions and press Run backtest. Results show here and are saved in the History tab. "
                "To watch a strategy trade one day at a time, use the Replay tab.")
