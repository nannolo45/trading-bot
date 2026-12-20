"""The AI lab's status card in the sidebar. Kept apart from ui/lab.py so that every page can show
it without loading the whole lab (strategy engine, validation, gatekeeper)."""
from __future__ import annotations

import streamlit as st

from tradebot import activity, lab_server

_BADGE = {"working": ("#1f8a4c", "Agent working"), "connected": ("#1f8a4c", "Agent connected"),
          "idle": ("#9aa0ad", "No agent active"), "never": ("#9aa0ad", "No agent yet")}


def badge_html(s: dict) -> str:
    colour, text = _BADGE[s["state"]]
    who = ", ".join(s["agents"]) if s["agents"] else ""
    if s["state"] == "working" and s["running"]:
        e = s["running"][0]
        doing = f"{e['label']}" + (f" · {e['ref']}" if e.get("ref") else "")
    elif s["state"] in ("working", "connected") and s["last"]:
        doing = f"last: {s['last']['label']} · {activity.ago(s['ago'])}"
    else:
        doing = f"last seen {activity.ago(s['ago'])}" if s["ago"] is not None else ""
    return (f'<span class="tb-dot" style="background:{colour}"></span><b>{text}</b>'
            + (f" ({who})" if who else "") + (f"<br><small>{doing}</small>" if doing else ""))


@st.fragment(run_every=15)
def sidebar_badge() -> None:
    """Small card in the sidebar: is an AI agent connected and what is it doing. Refreshes itself every 15 seconds."""
    s = activity.status()
    if s["state"] == "never" and not lab_server.status()["running"]:
        return
    with st.container(border=True):
        st.markdown("**AI lab**<br>" + badge_html(s), unsafe_allow_html=True)
