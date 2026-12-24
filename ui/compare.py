"""Compare versions page: every version of one strategy side by side, on the same data."""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from tradebot import library
from ui.common import candle_choice, chips, page_header, run_backtest, show_run, version_table


def render(cfg: dict) -> None:
    page_header("Compare versions", "All versions of one strategy on the same prices and dates, against buy & hold.")
    names = library.names()
    if not names:
        st.error("No strategies found in the strategies/ folder.")
        return
    c1, c2, c3 = st.columns([2, 1, 1], vertical_alignment="bottom")
    name = c1.selectbox("Strategy", names, key="cmp_name")
    demo = c2.toggle("Demo data", value=False, key="cmp_demo")
    run = c3.button("Backtest all versions", type="primary", width="stretch")
    run_cfg = candle_choice(cfg, "cmp_candles")
    vs = library.versions(name)
    paper_ref = str(cfg.get("ibkr", {}).get("strategy", ""))
    chips([(f"v{x:03d}" + (" · paper" if f"{name}/v{x:03d}" == paper_ref else ""),
            "on" if f"{name}/v{x:03d}" == paper_ref else "") for x in vs])

    table = version_table(name)
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "after tax €": st.column_config.NumberColumn(format="€%,.0f"),
        "buy & hold €": st.column_config.NumberColumn(format="€%,.0f")})
    st.caption("Each row shows that version's latest saved backtest. Rows from different runs may use "
               "different dates or data; press Backtest all versions for a fair side-by-side run.")

    if run:
        folder = run_backtest([library.load(f"{name}/v{x:03d}") for x in vs], run_cfg, f"{name}-compare", demo, False)
        if folder:
            st.session_state["cmp_run"] = (name, str(folder))
    last = st.session_state.get("cmp_run")
    if last and last[0] == name and Path(last[1]).exists():
        st.divider()
        show_run(Path(last[1]))
