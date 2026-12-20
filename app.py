"""Web app for the trading bot. Works in a phone or desktop browser.

    streamlit run app.py

Everything lives in this folder on the machine that runs the app (config.yaml,
strategies/, runs/, data_cache/), so every device that opens the app sees the same
settings, strategy versions and results. See README for the NAS setup.

This file is only the shell: password, theme and the sidebar menu. Each page is a
module in ui/ with a render(cfg) function. To add a page, create ui/<module>.py and
add one line to PAGES below. Pages whose module doesn't exist yet are skipped.
"""
from __future__ import annotations

import importlib
import threading
from pathlib import Path

import streamlit as st

import tradebot
from tradebot.config import load_config
from ui import common

# (menu label, module in ui/)
PAGES = [
    ("Backtest", "backtest"),
    ("Strategies", "strategies"),
    ("Compare versions", "compare"),
    ("Robustness", "validate"),
    ("Lab", "lab"),
    ("Portfolio", "portfolio"),
    ("Paper trading", "paper"),
    ("Paper vs backtest", "paper_tracking"),
    ("Risk limits", "risk"),
    ("Alerts", "alerts"),
    ("Tax export", "tax_export"),
    ("History", "history"),
    ("Guide", "guide"),
    ("Settings", "settings"),
]

# The About entry keeps the ⋮ menu (top right) visible; it also holds the Light / Dark / System theme picker.
st.set_page_config(page_title="Trading bot", page_icon="📈", layout="wide",
                   menu_items={"About": f"Trading bot {tradebot.__version__} · {tradebot.BUILD_DATE}"})
common.inject_css()

if not common.check_password():
    st.stop()


def available_pages() -> dict[str, str]:
    """slug -> label for every page whose module exists. Only the open page is imported (below),
    so the first visit after a restart doesn't wait for all fourteen pages to load."""
    here = Path(__file__).parent / "ui"
    return {mod: label for label, mod in PAGES if (here / f"{mod}.py").exists()}


def load_page(mod: str):
    """The page's module, or the exception if it fails to import: a bug in one page never
    takes down the others."""
    try:
        return importlib.import_module(f"ui.{mod}")
    except Exception as e:  # noqa: BLE001
        return e


pages = available_pages()
cfg = load_config(common.CONFIG)

with st.sidebar:
    st.markdown("### 📈 Trading bot")
    slugs = list(pages)
    wanted = st.query_params.get("page")
    if "nav" not in st.session_state or st.session_state["nav"] not in slugs:
        st.session_state["nav"] = wanted if wanted in slugs else slugs[0]
    page = st.radio("Pages", slugs, key="nav", format_func=lambda s: pages[s], label_visibility="collapsed")
    st.query_params["page"] = page  # bookmarkable, e.g. ?page=paper on the phone
    common.paper_status(cfg)
    try:  # AI lab status; never let it break the app
        from ui.lab_status import sidebar_badge
        sidebar_badge()
    except Exception:  # noqa: BLE001
        pass
    st.caption(f"Version {tradebot.__version__} · {tradebot.BUILD_DATE}",
               help=tradebot.CHANGES.get(tradebot.__version__, ""))


@st.cache_resource
def _autostart_lab_server() -> bool:
    """Once per app process: restart the lab's AI connection if it was set to start automatically.
    In the background, so the first page after a restart doesn't wait for the server to come up."""
    def go():
        try:
            from tradebot import lab_server
            lab_server.ensure_autostart()
        except Exception:  # noqa: BLE001 - never let this stop the app
            pass
    threading.Thread(target=go, name="lab-autostart", daemon=True).start()
    return True


_autostart_lab_server()

label, module = pages[page], load_page(page)
if isinstance(module, Exception):
    st.title(label)
    st.error(f"This page failed to load: {module}")
else:
    module.render(cfg)
