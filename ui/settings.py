"""Settings page: edits config.yaml (the previous version goes to config_history/)."""
from __future__ import annotations

import os
import urllib.error
import urllib.request

import pandas as pd
import streamlit as st
import yaml

import tradebot
from tradebot import library
from ui.common import page_header, save_config


def render(cfg: dict) -> None:
    page_header("Settings", "Saved to config.yaml on the machine running the app, so every device sees them.")
    new = yaml.safe_load(yaml.safe_dump(cfg))  # deep copy

    st.subheader("Backtest")
    c1, c2 = st.columns(2)
    new["backtest"]["start"] = str(c1.date_input("Start", pd.Timestamp(cfg["backtest"]["start"])))
    end = c2.date_input("End (empty = today)", pd.Timestamp(cfg["backtest"]["end"]) if cfg["backtest"]["end"] else None)
    new["backtest"]["end"] = str(end) if end else None
    new["backtest"]["initial_cash_eur"] = st.number_input(
        "Starting capital (EUR)", min_value=500, step=500, value=int(cfg["backtest"]["initial_cash_eur"]))
    new["active_strategies"] = st.multiselect(
        "Strategies selected by default", library.names(),
        default=[r.split("/")[0] for r in cfg.get("active_strategies", []) if r.split("/")[0] in library.names()],
        help="Their latest versions are preselected in the Backtest tab and used by backtest.py")

    st.subheader("Instruments")
    inst_df = pd.DataFrame([{**{k: v for k, v in i.items() if k != "ibkr"},
                             "ibkr_symbol": i["ibkr"]["symbol"], "ibkr_exchange": i["ibkr"]["exchange"],
                             "ibkr_currency": i["ibkr"]["currency"]} for i in cfg["instruments"]])
    edited = st.data_editor(
        inst_df, num_rows="dynamic", hide_index=True, width="stretch",
        column_config={
            "kind": st.column_config.SelectboxColumn(options=["stock", "equity_etf", "bond_etf", "gold_etc"], required=True),
            "venue": st.column_config.SelectboxColumn(options=["XETRA", "US"], required=True),
        })
    st.caption("Yahoo tickers: Xetra ends in .DE (SAP.DE), US has no suffix (AAPL). "
               "IBKR exchange: IBIS for Xetra, SMART for US.")
    new["instruments"] = [
        dict(name=r["name"], yahoo=r["yahoo"], kind=r["kind"], venue=r["venue"],
             ibkr=dict(symbol=r["ibkr_symbol"], exchange=r["ibkr_exchange"], currency=r["ibkr_currency"]))
        for r in edited.dropna(subset=["name", "yahoo"]).to_dict("records")]

    st.subheader("Costs and tax")
    new["costs"]["slippage_bps"] = st.number_input("Slippage (basis points)", 0.0, 100.0,
                                                   float(cfg["costs"]["slippage_bps"]))
    church = {"None": 0.0, "8% (Bavaria, Baden-Württemberg)": 0.08, "9% (other states)": 0.09}
    current = next((k for k, v in church.items() if v == cfg["tax"].get("church_tax", 0.0)), "None")
    new["tax"]["church_tax"] = church[st.selectbox("Church tax", list(church), index=list(church).index(current))]
    new["tax"]["allowance_eur"] = st.number_input("Free allowance left for this account (EUR)", 0, 2000,
                                                  int(cfg["tax"]["allowance_eur"]), step=100)

    if st.button("Save settings", type="primary", width="stretch"):
        if not new["instruments"]:
            st.error("Add at least one instrument")
        else:
            save_config(new)
            st.success("Saved")
            st.rerun()

    updates_section()



def updates_section() -> None:
    """Version info and the "Update now" button (asks the updater container on the NAS)."""
    st.subheader("Updates")
    st.write(f"Running version **{tradebot.__version__}** ({tradebot.BUILD_DATE}).")
    url = os.environ.get("UPDATER_URL")
    if not url:
        st.caption("Automatic updates run on the NAS. Here, update by getting the new files.")
        return
    st.caption("New versions install by themselves every night at 03:00. Updating restarts the app "
               "for a minute and stops the lab's AI connection until it restarts.")
    if st.button("Update now", width="stretch"):
        req = urllib.request.Request(url.rstrip("/") + "/v1/update", method="POST", headers={
            "Authorization": f"Bearer {os.environ.get('UPDATE_TOKEN', '')}"})
        try:
            with st.spinner("Looking for a new version... If there is one, the app restarts: this page then shows "
                            "\"Connection error\" for a minute or two. Reload it after that."):
                urllib.request.urlopen(req, timeout=300).read()
            st.success("You already have the latest version.")
        except urllib.error.HTTPError as e:
            st.error(f"The updater answered with an error ({e.code}). Try again later.")
        except urllib.error.URLError as e:
            if isinstance(e.reason, ConnectionRefusedError):
                st.error("The updater isn't running. Check the updater container in the Docker app.")
            else:
                st.info("Installing the new version. Reload this page in a minute or two.")
        except (TimeoutError, ConnectionError, OSError):
            # The updater stops this container while it installs the new version.
            st.info("Installing the new version. Reload this page in a minute or two.")
