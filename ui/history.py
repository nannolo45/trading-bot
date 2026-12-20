"""History page: every saved backtest run."""
from __future__ import annotations

import shutil

import streamlit as st

from ui.common import list_runs, page_header, show_run


def render(cfg: dict) -> None:
    page_header("History", "Every backtest you ran, newest first. Each one is a folder in runs/.")
    runs = list_runs()
    if not runs:
        st.info("No runs yet. Start one in the Backtest tab.")
    else:
        pick = st.selectbox("Run", runs, format_func=lambda p: p.name)
        show_run(pick)
        if st.button("Delete this run"):
            shutil.rmtree(pick)
            st.rerun()

