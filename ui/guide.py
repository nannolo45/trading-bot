"""Guide page: the strategy guide and the roadmap."""
from __future__ import annotations

import streamlit as st

from ui.common import ROADMAP, guide_text, page_header


def render(cfg: dict) -> None:
    page_header("Guide", "How each strategy works, how to tweak without fooling yourself, and what's planned.")
    doc = st.segmented_control("Document", ["Strategy guide", "Roadmap"], default="Strategy guide",
                               label_visibility="collapsed")
    if doc == "Roadmap":
        st.markdown(ROADMAP.read_text(encoding="utf-8") if ROADMAP.exists() else "Roadmap missing.")
    else:
        st.markdown(guide_text())
