"""My portfolio > Overview: what the IBKR paper account holds right now.

Reads the snapshots the scheduler saves every weekday evening in paper/ (see
tradebot/paper_tracking.py): account value, positions and fills. Nothing here sends orders.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from tradebot import library
from tradebot.paper_tracking import PAPER
from ui.common import go_button, page_header


def _read(name: str, **kw) -> pd.DataFrame:
    path = PAPER / name
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path, **kw)
    except Exception:  # noqa: BLE001 - a half-written file shouldn't break the page
        return pd.DataFrame()


def render(cfg: dict) -> None:
    page_header("Overview", "Your IBKR paper account: what it's worth, what it holds and its latest trades. "
                "No real money. Updated every weekday evening.")
    icfg = cfg.get("ibkr", {})
    equity = _read("equity.csv", parse_dates=["date"])
    plan = library.label(str(icfg.get("strategy", "?")))

    st.markdown(f"The paper bot is **{'on' if icfg.get('enabled') else 'off'}** and trades **{plan}**.")
    cols = st.columns(2)
    if equity.empty:
        cols[0].metric("Account value", "–", border=True)
        cols[1].metric("Invested", "–", border=True)
        st.info("No snapshot of the paper account yet. Snapshots start once the paper bot is switched on: "
                "every weekday evening it saves the account's value, positions and fills, and they show here.")
        c1, c2 = st.columns(2)
        go_button(c1, "Set up the paper bot", "paper")
        go_button(c2, f"Meanwhile: replay {plan} day by day", "replay")
        return

    equity = equity.sort_values("date")
    now = equity.iloc[-1]
    first = equity.iloc[0]
    prev = equity.iloc[-2] if len(equity) > 1 else None
    cols[0].metric(f"Account value · {now['date']:%d %b}", f"€{now['nlv_eur']:,.0f}",
                   None if prev is None else f"{now['nlv_eur'] - prev['nlv_eur']:+,.0f} € since {prev['date']:%d %b}",
                   border=True)
    cash = now.get("cash_eur")
    invested = None if pd.isna(cash) or not now["nlv_eur"] else 1 - cash / now["nlv_eur"]
    cols[1].metric("Invested", "–" if invested is None else f"{invested:.0%}",
                   None if invested is None else f"€{cash:,.0f} in cash", delta_color="off", border=True)

    st.subheader("Account value")
    st.caption(f"Since the first snapshot on {first['date']:%d %b %Y}: "
               f"{(now['nlv_eur'] / first['nlv_eur'] - 1) * 100:+.1f}%")
    st.line_chart(equity.set_index("date")["nlv_eur"].rename("Account value (EUR)"), width="stretch", height=260)

    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Holdings")
        pos = _read("positions.csv")
        if pos.empty:
            st.caption("No positions: everything is in cash.")
        else:
            latest = pos[pos["date"] == pos["date"].max()]
            latest = latest[latest["shares"] != 0]
            if latest.empty:
                st.caption("No positions: everything is in cash.")
            else:
                st.dataframe(latest.assign(cost=latest["shares"] * latest["avg_cost"])
                             [["instrument", "shares", "avg_cost", "cost"]]
                             .rename(columns={"avg_cost": "average price", "cost": "cost (trade currency)"}),
                             hide_index=True, width="stretch")
                st.caption(f"As of {latest['date'].iloc[0]}. Prices in each instrument's own currency.")
    with right:
        st.subheader("Latest trades")
        fills = _read("fills.csv")
        if fills.empty:
            st.caption("No trades yet.")
        else:
            show = [c for c in ["time", "side", "instrument", "shares", "price", "commission", "stop"] if c in fills.columns]
            st.dataframe(fills.sort_values("time", ascending=False).head(15)[show], hide_index=True, width="stretch")
    c1, c2 = st.columns(2)
    go_button(c1, "Does it match the backtest?", "paper_tracking")
    go_button(c2, "Paper bot settings", "paper")
