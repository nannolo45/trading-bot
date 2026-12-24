"""Web app for the trading bot. Works in a phone or desktop browser.

    streamlit run app.py

Everything lives in this folder on the machine that runs the app (config.yaml,
strategies/, runs/, data_cache/), so every device that opens the app sees the same
settings, strategy versions and results. See README for the NAS setup.

This file is only the shell: password, theme and the menu. The menu has four sections
(Strategies, My portfolio, Test, Bots & agents) plus Settings in the sidebar; the pages
of the open section are tabs along the top. Sections and pages are listed in ui/nav.py.
"""
from __future__ import annotations

import importlib
import threading

import streamlit as st

import tradebot
from tradebot import portfolio
from tradebot.config import load_config
from ui import common, nav

# The About entry keeps the ⋮ menu (top right) visible; it also holds the Light / Dark / System theme picker.
st.set_page_config(page_title="Trading bot", page_icon="📈", layout="wide",
                   menu_items={"About": f"Trading bot {tradebot.__version__} · {tradebot.BUILD_DATE}"})
common.inject_css()

if not common.check_password():
    st.stop()


def load_page(mod: str):
    """The page's module, or the exception if it fails to import: a bug in one page never
    takes down the others."""
    try:
        return importlib.import_module(f"ui.{mod}")
    except Exception as e:  # noqa: BLE001
        return e


sections = nav.sections()
cfg = load_config(common.CONFIG)

# Which section and tab are open. ?page=<module> (a bookmark) picks both on the first visit.
wanted = st.query_params.get("page")
if st.session_state.get("section") not in sections:
    st.session_state["section"] = nav.section_of(wanted) or next(iter(sections))
    if nav.section_of(wanted):
        st.session_state[f"sub_{st.session_state['section']}"] = wanted

with st.sidebar:
    st.markdown("### 📈 Trading bot")
    section = st.radio("Sections", list(sections), key="section", format_func=lambda k: sections[k][0],
                       label_visibility="collapsed")
    common.paper_status(cfg)
    try:  # AI lab status; never let it break the app
        from ui.lab_status import sidebar_badge
        sidebar_badge()
    except Exception:  # noqa: BLE001
        pass
    st.caption(f"Version {tradebot.__version__} · {tradebot.BUILD_DATE}",
               help=tradebot.CHANGES.get(tradebot.__version__, ""))

title, blurb, tabs = sections[section]
slugs = [m for _, m in tabs]
sub = f"sub_{section}"
if st.session_state.get(sub) not in slugs:
    st.session_state[sub] = slugs[0]
st.title(title.split(maxsplit=1)[-1])
st.caption(blurb)
if len(slugs) > 1:
    with st.container(key="subnav"):
        page = st.radio("Page", slugs, key=sub, horizontal=True, label_visibility="collapsed",
                        format_func=dict((m, t) for t, m in tabs).get)
else:
    page = slugs[0]
st.query_params["page"] = page  # bookmarkable, e.g. ?page=paper on the phone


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


@st.cache_resource
def _install_presets() -> list[str]:
    """Once per app process: add strategies and portfolios that came with this version."""
    return portfolio.install_presets()


_autostart_lab_server()
_install_presets()

module = load_page(page)
if isinstance(module, Exception):
    st.error(f"This page failed to load: {module}")
else:
    module.render(cfg)
