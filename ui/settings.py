"""Settings page: edits config.yaml (the previous version goes to config_history/)."""
from __future__ import annotations

import os
import urllib.error
import urllib.request

import pandas as pd
import streamlit as st
import yaml

import tradebot
from tradebot import library, updates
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



@st.cache_data(ttl=600, show_spinner=False)
def latest_published() -> str | None:
    return updates.latest_published()


def start_update(url: str, token: str) -> tuple[str, str]:
    """Ask the updater to install the new version in the background. Returns (kind, message)."""
    req = urllib.request.Request(url.rstrip("/") + "/v1/update?async=true", method="POST",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=15):
            return "ok", ""
    except urllib.error.HTTPError as e:
        if e.code == 429:
            return "ok", ""  # one is already running: follow it
        if e.code == 401:
            return "error", "The updater refused the request: UPDATE_TOKEN differs between the app and the updater."
        return "error", f"The updater answered with an error ({e.code}). Try again later."
    except urllib.error.URLError as e:
        if isinstance(e.reason, ConnectionRefusedError):
            return "error", "The updater isn't running. Start the updater container in the Docker app."
        return "ok", ""
    except OSError:  # timeout, or the updater restarting this container right now
        return "ok", ""


@st.fragment(run_every=1)
def update_progress() -> None:
    """Progress bar for an update started here. The app restarts near the end: the page shows a
    connection error for a moment, then comes back on the new version and shows it as done."""
    state = updates.read()
    if not state:
        return
    frac, text, status = updates.progress(state, tradebot.__version__, os.environ.get("APP_BUILD", ""))
    st.progress(frac, text=text)
    if status == "running":
        st.caption("The bar is an estimate. Near the end the page shows a connection error for a moment "
                   "while the app restarts; it comes back by itself.")
        return
    updates.clear()
    (st.success if status == "done" else st.error)(text)


def updates_section() -> None:
    """Version info, the "Update now" button and its progress bar (the updater container on the NAS)."""
    st.subheader("Updates")
    build = os.environ.get("APP_BUILD", "")[:7]
    running = f"Running version **{tradebot.__version__}** ({tradebot.BUILD_DATE}{', build ' + build if build else ''})."
    url = os.environ.get("UPDATER_URL")
    if not url:
        st.write(running)
        st.caption("Automatic updates run on the NAS. Here, update by getting the new files.")
        return
    if updates.read():
        st.write(running)
        update_progress()
        return
    newest = latest_published()
    if newest and updates.version_key(newest) > updates.version_key(tradebot.__version__):
        st.write(f"{running} Version **{newest}** is ready to install.")
    elif newest:
        st.write(f"{running} This is the newest version.")
    else:
        st.write(running)
    st.caption("New versions install by themselves every night at 03:00. Updating restarts the app "
               "for a minute and stops the lab's AI connection until it restarts.")
    if st.button("Update now", width="stretch"):
        with st.spinner("Checking for a new version..."):
            mb = updates.download_mb(tradebot.__version__)
        if mb == 0:
            st.success("You already have the latest version.")
            return
        newer = newest if newest and updates.version_key(newest) > updates.version_key(tradebot.__version__) else None
        updates.start(tradebot.__version__, newer, mb)
        kind, msg = start_update(url, os.environ.get("UPDATE_TOKEN", ""))
        if kind == "error":
            updates.clear()
            st.error(msg)
            return
        st.rerun()
