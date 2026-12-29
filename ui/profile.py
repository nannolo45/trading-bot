"""The "How it behaves" card on the Library and Portfolio pages. Its texts and numbers are in docs/profiles.yaml."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from tradebot.config import read_yaml

FILE = Path("docs") / "profiles.yaml"
QUESTIONS = {"stick": "How long to stick with it", "faster": "Faster versions", "helps": "Helps against",
             "hurts": "Struggles with", "share": "Upside and share of the budget"}


def find(spec: dict) -> dict | None:
    """The profile of a strategy (by its base rule) or a portfolio (by its name), if it has one."""
    profiles = read_yaml(FILE) if FILE.exists() else {}
    key = spec["ref"].split("/")[0] if spec.get("kind") == "portfolio" else spec["base"]
    return profiles.get(key) if key != "fund" else None


def is_other_version(spec: dict, profile: dict) -> bool:
    """True when the numbers were measured with other settings than this version's."""
    return profile["params"] != spec["params"] if "params" in profile else spec["version"] != 1


def table(profile: dict, fund: dict, part: str) -> pd.DataFrame:
    return pd.DataFrame({"This strategy": profile[part], "S&P 500 fund": fund[part]}).rename_axis("").map(lambda x: f"{x:+d}%" if x else "0%")


def render(spec: dict) -> None:
    p = find(spec)
    if not p:
        return
    fund = read_yaml(FILE)["fund"]
    with st.container(border=True):
        st.markdown("**How it behaves**")
        st.markdown("\n".join(f"- **{title}:** {p[k]}" for k, title in QUESTIONS.items()))
        st.markdown(f"Since July 2008: **{p['per_year']}% a year**, worst drop {-p['worst_drop']}%. "
                    f"S&P 500 fund: {fund['per_year']}% a year, worst drop {-fund['worst_drop']}%.")
        with st.expander("In real crashes and invented shocks"):
            st.markdown("**What happened in real crashes**")
            st.table(table(p, fund, "crashes"))
            st.markdown("**Ten invented years:** the typical result after 12 months")
            st.table(table(p, fund, "invented"))
            st.markdown(f"Any 12 months since 2008: worst {p['worst_year']:+d}%, typical {p['typical_year']:+d}%, "
                        f"best {p['best_year']:+d}%.")
        st.caption(f"Tested on {p['tested_on']}, July 2008 to 28 December 2026, in euros, after trading costs, before tax. "
                   + ("**Measured with the preloaded settings, not this version's.** " if is_other_version(spec, p) else "")
                   + "Invented years are assumptions, not forecasts.")
