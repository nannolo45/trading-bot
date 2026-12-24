"""Paper vs backtest page: compare the IBKR paper account with the shadow backtest."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

from tradebot import library, paper_tracking, portfolio
from tradebot.data import load_all
from ui import common


def _stamp() -> tuple:
    """Changes whenever the snapshots, the price cache or the strategy files change."""
    files = [*paper_tracking.PAPER.glob("*.csv"), *Path("data_cache").glob("*.csv")]
    return tuple(sorted((str(f), f.stat().st_mtime_ns) for f in files if f.exists()))


@st.cache_data(show_spinner="Comparing with the backtest...", max_entries=4, ttl=3600)
def _compare(cfg_yaml: str, demo: bool, stamp: tuple) -> dict | None:
    """The shadow backtest behind this page, kept until something it depends on changes
    instead of being run again on every click."""
    cfg = yaml.safe_load(cfg_yaml)
    prices, fx = load_all(portfolio.paper_config(cfg), demo=demo)
    return paper_tracking.compare(cfg, prices, fx)


def render(cfg: dict) -> None:
    common.page_header("Paper vs backtest", "Checks that the paper account does what the backtest says: "
                       "same trades, realistic prices and fees.")
    st.caption(f"Tracking {library.label(str(cfg['ibkr']['strategy']))}. The scheduler saves a snapshot every "
               f"weekday at {cfg['ibkr'].get('snapshot_time', '22:30')}.")
    c1, c2 = st.columns(2)
    if c1.button("Take a snapshot now", disabled=not cfg["ibkr"].get("enabled"), width="stretch"):
        import asyncio
        asyncio.set_event_loop(asyncio.new_event_loop())
        try:
            s = paper_tracking.snapshot(cfg)
            st.success(f"Saved: €{s['nlv_eur']:,.2f}, {s['positions']} positions, {s['new_fills']} fills")
        except (Exception, SystemExit) as e:
            st.error(f"Snapshot failed: {e}")
    demo = c2.toggle("Demo prices (testing only)", value=False, key="pt_demo")
    if not (paper_tracking.PAPER / "equity.csv").exists():
        st.info("No snapshots yet. They start once paper trading is switched on.")
        return
    try:
        rep = _compare(yaml.safe_dump(cfg), demo, _stamp())
    except Exception as e:
        st.error(f"Comparison failed: {e}")
        return
    if rep is None:
        st.info("Need at least two daily snapshots.")
        return
    c = rep["curves"]
    cols = st.columns(3)
    cols[0].metric("Paper account", f"€{c['paper'].iloc[-1]:,.0f}")
    cols[1].metric("Backtest", f"€{c['backtest'].iloc[-1]:,.0f}")
    cols[2].metric("Gap", f"{rep['tracking_gap_pct']:+.2f}%")
    st.line_chart(c, width="stretch")
    if rep["missed"] or rep["extra"]:
        st.markdown("**Trades that differ**")
        st.dataframe(pd.DataFrame([{**m, "what": "in backtest, not in account"} for m in rep["missed"]] +
                                  [{**m, "what": "in account, not in backtest"} for m in rep["extra"]]),
                     hide_index=True, width="stretch")
    else:
        st.caption("Every trade matches the backtest.")
    if len(rep["fills"]):
        st.markdown("**Fills**: slippage against the opening price the backtest assumes (positive = worse)")
        st.dataframe(rep["fills"], hide_index=True, width="stretch")
        st.caption(f"Fees: €{rep['fees_actual']:.2f} actual vs €{rep['fees_modelled']:.2f} modelled "
                   "(in each trade's currency)")
    sug = rep["suggested_slippage_bps"]
    if sug is not None:
        now = cfg["costs"]["slippage_bps"]
        st.write(f"Your fills suggest slippage of about **{sug} bps** (backtests use {now}).")
        if st.button(f"Use {sug} bps in backtests"):
            common.save_config({**cfg, "costs": {**cfg["costs"], "slippage_bps": sug}})
            st.success("Saved")
            st.rerun()
