"""Risk limits page: stop-losses, position cap and kill switch per portfolio version,
plus the paper bot's order checks and the live kill switch status."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from tradebot import ibkr, library, portfolio, risk
from tradebot.data import load_all
from tradebot.engine import run
from tradebot.report import metrics
from ui import common
from ui.portfolio import pick_version


def risk_form(r: dict, key: str) -> dict:
    out = dict(r)
    st.markdown("**Stop-loss per position** (0 = off)")
    c1, c2, c3 = st.columns(3)
    out["stop_loss_pct"] = float(c1.number_input("Below entry (%)", 0.0, 90.0, float(r["stop_loss_pct"]), 1.0, key=f"{key}_sl"))
    out["trailing_stop_pct"] = float(c2.number_input("Trailing (%)", 0.0, 90.0, float(r["trailing_stop_pct"]), 1.0,
                                                     key=f"{key}_ts", help="Below the highest close since buying"))
    out["atr_stop_mult"] = float(c3.number_input("ATR multiple", 0.0, 20.0, float(r["atr_stop_mult"]), 0.5, key=f"{key}_atr",
                                                 help="N times the average daily range below the highest close"))
    out["reentry"] = st.radio("After a stop", ["signal_reset", "immediately"], horizontal=True, key=f"{key}_re",
                              index=0 if r["reentry"] == "signal_reset" else 1,
                              format_func={"signal_reset": "wait until the signal turns off and on again",
                                           "immediately": "buy again if the signal is still on"}.get)
    out["hard_position_cap"] = st.toggle("Trim any position above the largest-position limit at once",
                                         value=bool(r["hard_position_cap"]), key=f"{key}_cap")
    st.markdown("**Kill switch** (0 = off)")
    c1, c2 = st.columns(2)
    out["kill_switch_drawdown_pct"] = float(c1.number_input("Account below its peak (%)", 0.0, 90.0,
                                                            float(r["kill_switch_drawdown_pct"]), 1.0, key=f"{key}_dd"))
    out["kill_switch_daily_loss_pct"] = float(c2.number_input("Loss in one day (%)", 0.0, 50.0,
                                                              float(r["kill_switch_daily_loss_pct"]), 0.5, key=f"{key}_dl"))
    out["kill_switch_action"] = st.radio("Then", ["stop_buys", "flatten"], horizontal=True, key=f"{key}_act",
                                         index=0 if r["kill_switch_action"] == "stop_buys" else 1,
                                         format_func={"stop_buys": "stop new buys", "flatten": "sell everything"}.get)
    out["rearm_days"] = int(st.number_input("Backtest only: switch back on after (trading days)", 1, 500,
                                            int(r["rearm_days"]), key=f"{key}_ra",
                                            help="In paper trading you switch it back on yourself, below"))
    return out


def render(cfg: dict) -> None:
    common.page_header("Risk limits", "Stop-losses, a position cap and a kill switch, tested in the backtest "
                       "and enforced by the paper bot. Set per portfolio version.")
    spec = pick_version("rk")
    if spec is None:
        return
    r = risk.settings(spec)
    with st.container(border=True):
        new = risk_form(r, f"r_{spec['ref']}")
    changed = new != r
    name = portfolio._bare(spec["ref"]).split("/")[0]
    notes = st.text_input("Note", value="risk settings", key=f"rknote_{spec['ref']}")
    if st.button("Save as new version", type="primary", disabled=not changed):
        settings = {k: spec[k] for k in portfolio.DEFAULTS if k in spec}
        ref = portfolio.save_version(name, {**settings, "risk": new}, notes, parent=spec["ref"])
        st.success(f"Saved {library.label(ref)}")
        st.rerun()

    st.subheader("With and without these limits")
    demo = st.toggle("Demo data (synthetic, no internet)", value=False, key="rk_demo")
    if st.button("Compare", width="stretch", key="rk_run"):
        with st.spinner("Running..."):
            try:
                prices, fx = load_all(portfolio.config_for(cfg, spec), demo=demo)
                a = run(cfg, prices, fx, {**spec, "risk": new})
                b = run(cfg, prices, fx, {**spec, "risk": {}})
                initial = cfg["backtest"]["initial_cash_eur"]
                table = pd.DataFrame({"with limits": metrics(a["equity"], initial),
                                      "without": metrics(b["equity"], initial)})
                curves = pd.DataFrame({"with limits": a["equity"], "without": b["equity"]})
                st.session_state["rk"] = (spec["ref"], table, curves, a["risk_events"], demo)
            except Exception as e:
                st.error(f"Comparison failed: {e}")
    got = st.session_state.get("rk")
    if got and got[0] == spec["ref"]:
        _, table, curves, events, demo_used = got
        if demo_used:
            st.warning("Demo data: synthetic prices, not real results.")
        st.dataframe(table, width="stretch")
        st.line_chart(curves, width="stretch")
        if len(events):
            st.caption(f"{len(events)} risk events")
            st.dataframe(events, hide_index=True, width="stretch")

    st.subheader("Paper account")
    state = ibkr.load_state()
    if state.get("killed"):
        st.error(f"Kill switch is ON since it fired: {state.get('killed_reason')}. The bot makes no new buys.")
        if st.button("Switch trading back on", type="primary"):
            ibkr.rearm_kill_switch()
            st.success("Switched back on. The peak is reset to the last account value.")
            st.rerun()
    else:
        peak = state.get("peak_eur")
        st.write("Kill switch: not triggered" + (f" · account peak €{peak:,.0f}" if peak else ""))
    if state.get("blocked"):
        st.caption("Waiting for the signal to reset after a stop: " + ", ".join(state["blocked"]))

    st.markdown("**Checks on every paper order**")
    o = {**ibkr.ORDER_DEFAULTS, **(cfg["ibkr"].get("orders") or {})}
    c1, c2, c3 = st.columns(3)
    o2 = dict(max_order_eur=float(c1.number_input("Max per order (EUR)", 100, 1_000_000, int(o["max_order_eur"]), 500)),
              max_orders_per_run=int(c2.number_input("Max orders per day", 1, 100, int(o["max_orders_per_run"]))),
              max_price_deviation_pct=float(c3.number_input("Limit price within (%) of last close", 0.5, 20.0,
                                                            float(o["max_price_deviation_pct"]), 0.5)))
    if o2 != o and st.button("Save order checks"):
        common.save_config({**cfg, "ibkr": {**cfg["ibkr"], "orders": o2}})
        st.success("Saved")
        st.rerun()
