"""Alerts page: phone notifications through ntfy (on the NAS) or Telegram."""
from __future__ import annotations

import streamlit as st

from tradebot import alerts
from ui import common

EVENTS = {"orders": "Orders sent or previewed", "errors": "Errors, gateway down, login needed",
          "kill_switch": "Kill switch fired", "stops": "Position stopped out",
          "tracking_gap": "Paper drifting from the backtest", "daily_summary": "Evening summary"}


def render(cfg: dict) -> None:
    common.page_header("Alerts", "Push notifications on your phone from the paper bot.")
    a = alerts.settings(cfg)
    new = dict(a)
    new["enabled"] = st.toggle("Send alerts", value=a["enabled"])
    new["provider"] = st.radio("Service", ["ntfy", "telegram"], horizontal=True,
                               index=0 if a["provider"] == "ntfy" else 1)
    if new["provider"] == "ntfy":
        st.caption("ntfy runs as a container on the NAS (docker-compose profile 'paper'). Install the ntfy app, "
                   "add your server (http://<NAS Tailscale name>:8090) and subscribe to the topic below.")
        new["ntfy_url"] = st.text_input("Server address used by the bot", a["ntfy_url"])
        new["topic"] = st.text_input("Topic (hard to guess)", a["topic"])
    else:
        st.caption("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in the .env file on the NAS.")
    c1, c2 = st.columns(2)
    new["quiet_hours"] = c1.text_input("Quiet hours (German time)", a["quiet_hours"],
                                       help="Only errors, stops and the kill switch get through")
    new["tracking_gap_pct"] = float(c2.number_input("Alert when paper and backtest differ by (%)", 0.5, 50.0,
                                                    float(a["tracking_gap_pct"]), 0.5))
    st.markdown("**What to send**")
    new["events"] = {k: st.toggle(label, value=a["events"].get(k, True), key=f"al_{k}") for k, label in EVENTS.items()}
    if st.button("Save alert settings", type="primary"):
        common.save_config({**cfg, "alerts": new})
        st.success("Saved")
        st.rerun()
    if st.button("Send a test alert"):
        ok = alerts.send({"alerts": {**new, "enabled": True, "quiet_hours": ""}}, "errors", "Test alert",
                         "If you can read this, alerts work.")
        (st.success if ok else st.error)("Sent" if ok else "Not sent: check the server address, topic or tokens.")
