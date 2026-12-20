"""Tax export page: realised gains and losses per year for Anlage KAP and KAP-INV."""
from __future__ import annotations

import os
from datetime import date

import pandas as pd
import streamlit as st

from tradebot import kap_export, library
from ui import common


def render(cfg: dict) -> None:
    common.page_header("Tax export", "Realised gains and losses, dividends and withholding tax per year, "
                       "laid out for Anlage KAP and KAP-INV. A help for the form, not tax advice.")
    source = st.radio("From", ["IBKR Flex Query (download)", "Flex Query file", "A backtest run"], horizontal=True)
    year = st.number_input("Tax year", 2015, 2100, date.today().year - (1 if date.today().month < 4 else 0))
    lots, cash = None, None
    if source == "IBKR Flex Query (download)":
        st.caption("In the IBKR portal: Performance & Reports → Flex Queries → create an Activity query with Trades "
                   "and Cash Transactions (XML, EUR base). Then Flex Web Service → create a token. Put the token "
                   "in .env as IBKR_FLEX_TOKEN and the query id below.")
        qid = st.text_input("Flex query id", str(cfg.get("tax", {}).get("flex_query_id", "")))
        if st.button("Download and calculate", type="primary", disabled=not qid):
            token = os.environ.get("IBKR_FLEX_TOKEN")
            if not token:
                st.error("IBKR_FLEX_TOKEN is not set in .env")
            else:
                try:
                    xml = kap_export.fetch_flex(token, qid)
                    st.session_state["kap_xml"] = xml
                    if str(cfg.get("tax", {}).get("flex_query_id")) != qid:
                        common.save_config({**cfg, "tax": {**cfg["tax"], "flex_query_id": qid}})
                except Exception as e:
                    st.error(str(e))
    elif source == "Flex Query file":
        up = st.file_uploader("Flex Query XML", type=["xml"])
        if up is not None:
            st.session_state["kap_xml"] = up.getvalue().decode("utf-8")
    else:
        runs = common.list_runs()
        if not runs:
            st.info("No backtest runs yet.")
            return
        run = st.selectbox("Run", runs, format_func=lambda p: p.name)
        files = sorted(run.glob("tax_lots_*.csv"))
        f = st.selectbox("Strategy", files, format_func=lambda p: p.stem.replace("tax_lots_", ""))
        if f is not None and f.stat().st_size > 1:
            lots = pd.read_csv(f)
        st.caption("Backtests have no dividends (prices include them), so only gains and losses appear.")
    if source != "A backtest run" and st.session_state.get("kap_xml"):
        try:
            trades, cash = kap_export.parse_flex(st.session_state["kap_xml"])
            lots = kap_export.fifo_lots(trades)
        except Exception as e:
            st.error(str(e))
            return
    if lots is None:
        return
    rep = kap_export.report(lots, cash, int(year))
    summary, lot_rows = kap_export.to_frames(rep)
    st.subheader(f"Anlage KAP {year}")
    st.dataframe(summary[summary["form"] == "Anlage KAP"][["item", "eur"]], hide_index=True, width="stretch")
    st.subheader(f"Anlage KAP-INV {year}")
    st.dataframe(summary[summary["form"] == "Anlage KAP-INV"][["item", "eur"]], hide_index=True, width="stretch")
    with st.expander(f"Sales in {year} ({len(lot_rows)} lots)"):
        st.dataframe(lot_rows, hide_index=True, width="stretch")
    for n in rep["notes"]:
        st.caption("• " + n)
    out = common.RUNS / "tax"
    out.mkdir(parents=True, exist_ok=True)
    c1, c2 = st.columns(2)
    c1.download_button("Download summary (CSV)", summary.to_csv(index=False), f"anlage_kap_{year}.csv", "text/csv")
    c2.download_button("Download sales (CSV)", lot_rows.to_csv(index=False), f"sales_{year}.csv", "text/csv")
