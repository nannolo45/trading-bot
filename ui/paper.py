"""Paper trading page: status, settings, preview and send orders to the IBKR paper account."""
from __future__ import annotations

import asyncio
import contextlib
import io
import os
import re
from datetime import datetime

import streamlit as st
import yaml

from tradebot import library
from tradebot.config import load_config
from tradebot.ibkr import LIVE_PORTS, run_paper
from ui.common import CONFIG, PAPER_LOG, RUNS, every_ref, page_header, save_config


def paper_call(execute: bool) -> str:
    """Run the IBKR hook and capture its output. Safety checks live in tradebot/ibkr.py."""
    asyncio.set_event_loop(asyncio.new_event_loop())  # ib_async needs a loop in this thread
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            result = run_paper(load_config(CONFIG), execute=execute)
            if isinstance(result, dict):
                print(f"Result: {result}")
        except SystemExit as e:
            print(f"Stopped: {e}")
        except Exception as e:
            print(f"Error: {e}")
    out = buf.getvalue()
    RUNS.mkdir(exist_ok=True)
    with open(PAPER_LOG, "a", encoding="utf-8") as f:
        f.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} {'EXECUTE' if execute else 'dry run'} ===\n{out}")
    return out




def render(cfg: dict) -> None:
    page_header("Paper trading", "The bot trades one fixed strategy version on your IBKR paper account. No real money.")
    icfg = cfg["ibkr"]
    stamps = re.findall(r"=== (\d{4}-\d\d-\d\d \d\d:\d\d)", PAPER_LOG.read_text(encoding="utf-8")[-20000:]) \
        if PAPER_LOG.exists() else []
    cols = st.columns(4)
    cols[0].metric("Status", "On" if icfg.get("enabled") else "Off", border=True)
    cols[1].metric("Daily check (German time)", str(icfg.get("schedule_time", "08:30")), border=True)
    cols[2].metric("Mode", "Sends orders" if icfg.get("auto_execute") else "Preview", border=True)
    cols[3].metric("Last check", stamps[-1][5:] if stamps else "never", border=True)
    if not icfg.get("enabled"):
        st.info("Paper trading is off. Set it up first (README, 'Turn on paper trading'), "
                "then switch it on here.")
    host = os.environ.get("IBKR_HOST", icfg["host"])
    port = os.environ.get("IBKR_PORT", icfg["port"])
    st.write(f"Connects to IB Gateway at `{host}:{port}` and trades "
             f"**{library.label(str(icfg['strategy']))}**. Only paper accounts (ids starting with DU) are accepted.")

    with st.expander("Paper trading settings"):
        p = yaml.safe_load(yaml.safe_dump(icfg))
        p["enabled"] = st.toggle("Enabled", value=bool(icfg.get("enabled")))
        if os.environ.get("IBKR_PORT"):
            st.caption("Host and port are set by docker-compose.")
        else:
            p["port"] = int(st.selectbox("Port", [7497, 4002], index=0 if int(icfg["port"]) != 4002 else 1,
                                         format_func=lambda x: f"{x} ({'TWS' if x == 7497 else 'IB Gateway'} paper)"))
        all_refs = every_ref()
        cur = str(icfg["strategy"])
        cur = library.resolve(cur) if cur.split("/")[0] in library.names() else cur
        p["strategy"] = st.selectbox("Strategy or portfolio version", all_refs,
                                     index=all_refs.index(cur) if cur in all_refs else 0,
                                     format_func=library.label,
                                     help="A fixed version, so later tweaks don't change what the bot trades")
        p["capital_fraction"] = st.slider("Share of the account to use", 0.1, 1.0,
                                          float(icfg.get("capital_fraction", 1.0)), 0.05)
        p["auto_execute"] = st.toggle(
            "Send orders automatically every weekday at the scheduled time",
            value=bool(icfg.get("auto_execute", False)),
            help="Only used by the scheduler container. Off = it only logs a preview.")
        p["schedule_time"] = st.text_input("Scheduled time (German time, HH:MM)",
                                           value=str(icfg.get("schedule_time", "08:30")))
        if st.button("Save paper settings"):
            assert p["port"] not in LIVE_PORTS
            save_config({**cfg, "ibkr": p})
            st.success("Saved")
            st.rerun()

    if st.button("Preview today's orders", width="stretch"):
        st.code(paper_call(execute=False) or "(no output)")
    confirm = st.checkbox("I want to send these orders to my paper account")
    if st.button("Send orders", type="primary", width="stretch", disabled=not confirm):
        st.code(paper_call(execute=True) or "(no output)")
    if PAPER_LOG.exists():
        with st.expander("Paper trading log"):
            st.code(PAPER_LOG.read_text(encoding="utf-8")[-5000:])

