"""Strategies page: pick a strategy and version, tweak it, save new versions."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

from tradebot import library
from ui import profile
from ui.common import (candle_choice, chips, go_button, guide_section, page_header, param_inputs, run_backtest, show_run,
                       version_table)


def _split_guide(text: str) -> tuple[str, str]:
    """A guide section's short part (idea and rules) and the rest (settings, when it works, things to try)."""
    body = text.split("\n", 1)[1] if "\n" in text else text
    cut = body.find("**Settings.**")
    return (body[:cut], body[cut:]) if cut > 0 else (body, "")


def explain(spec: dict) -> None:
    """What the strategy does, in plain words, before any numbers."""
    name, v = spec["ref"].split("/")
    brief = library.ROOT / name / f"{v}_brief.md"
    with st.container(border=True):
        st.markdown("**What it does**")
        if brief.exists():
            text = brief.read_text(encoding="utf-8")
            st.markdown(text.split("\n## ", 2)[1].split("\n", 1)[-1] if text.count("\n## ") >= 1 else text)
            with st.expander("The whole brief from the AI lab"):
                st.markdown(text)
            return
        short, rest = _split_guide(guide_section(spec["base"]))
        st.markdown(short.strip() or "No explanation for this strategy yet. See Strategies > Guide.")
        if rest.strip():
            with st.expander("Settings explained, when it works, things to try"):
                st.markdown(rest)


def overview(cfg: dict) -> None:
    """All strategies at a glance: what each is, how many versions, which one the paper bot trades."""
    paper_ref = str(cfg.get("ibkr", {}).get("strategy", ""))
    rows = []
    for n in library.names():
        vs = library.versions(n)
        latest = library.load(f"{n}/v{vs[-1]:03d}")
        title = guide_section(latest["base"]).split("\n", 1)[0].lstrip("# ").split(" (`")[0]
        if latest.get("crystallized"):
            title = "From the AI lab" + (f": {latest['notes']}" if latest.get("notes") else "")
        res = library.results(n)
        if not res.empty and "data" in res:   # hourly runs cover other years, so they don't compare
            res = res[~res["data"].astype(str).str.contains("hourly")]
        rows.append({"strategy": n, "what it is": title or latest["base"], "versions": len(vs),
                     "paper bot": paper_ref.split("/")[0] == n and "yes" or "",
                     "latest result €": res["final_after_tax_eur"].iloc[-1] if not res.empty and
                     "final_after_tax_eur" in res else None})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
        "latest result €": st.column_config.NumberColumn(format="€%,.0f", help="After tax, latest backtest on daily candles")})


def render(cfg: dict) -> None:
    page_header("Library", "Pick a strategy to see what it does, tweak its settings and save the tweak as a new "
                "version. Old versions are never overwritten.")
    names = library.names()
    if not names:
        st.error("No strategies found in the strategies/ folder.")
        return
    with st.expander(f"All {len(names)} strategies at a glance"):
        overview(cfg)
    c1, c2 = st.columns([3, 1])
    name = c1.selectbox("Strategy", names)
    vs = library.versions(name)
    v = c2.selectbox("Version", vs, index=len(vs) - 1, format_func=lambda x: f"v{x:03d}")
    spec = library.load(f"{name}/v{v:03d}")
    st.caption(f"Base: `{spec['base']}` · created {spec.get('created', '?')}"
               + (f" · tweaked from {library.label(spec['parent'])}" if spec.get("parent") else "")
               + (f" · {spec['notes']}" if spec.get("notes") else ""))
    explain(spec)
    profile.render(spec)
    if spec.get("recipe"):
        with st.expander("Rules of this recipe" + (" · crystallized by the AI lab" if spec.get("crystallized") else "")):
            st.code(yaml.safe_dump(spec["recipe"], sort_keys=False, allow_unicode=True), language="yaml")
    lineage = st.empty()
    paper_ref = str(cfg.get("ibkr", {}).get("strategy", ""))

    left, right = st.columns([2, 3], gap="large")
    with left:
        with st.container(border=True):
            st.markdown(f"**Tweak v{v:03d}**")
            key = f"p_{spec['ref']}"
            params = param_inputs(spec["base"], spec["params"], key)
            notes = st.text_input("What did you change, and why?", key=f"{key}_notes")
            changed = params != spec["params"]
            if st.button("Save as new version", type="primary", width="stretch", disabled=not changed,
                         help="Change a setting first"):
                ref = library.save_version(name, spec["base"], params, notes, parent=spec["ref"])
                st.success(f"Saved {library.label(ref)}")
                st.rerun()
            demo_try = st.toggle("Demo data", value=False, key=f"{key}_demo")
            try_cfg = candle_choice(cfg, f"{key}_candles")
            try_it = st.button("Try it now (backtest without saving)", width="stretch")
        c1, c2 = st.columns(2)
        go_button(c1, "Replay day by day", "replay", help="Watch it trade one day at a time (Test > Replay)")
        go_button(c2, "Check robustness", "validate", help="Is it luck? (Test > Robustness)")
        with st.expander("Save as a new strategy (own folder)"):
            new_name = st.text_input("New strategy name", placeholder=f"{name}_fast", key=f"{key}_newname")
            if st.button("Create strategy"):
                try:
                    if new_name in names:
                        raise ValueError("That strategy exists already. Save a new version instead.")
                    ref = library.save_version(new_name, spec["base"], params, notes, parent=spec["ref"])
                    st.success(f"Created {library.label(ref)}")
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))

    with right:
        st.markdown("**All versions**")
        table = version_table(name)
        st.dataframe(table, hide_index=True, width="stretch", column_config={
            "after tax €": st.column_config.NumberColumn(format="€%,.0f"),
            "buy & hold €": st.column_config.NumberColumn(format="€%,.0f")})
        if "after tax €" not in table.columns:
            st.caption("No backtests of this strategy yet. Try it, or run it in Test > Backtest.")
        val = library.validations(name)
        if not val.empty:
            with st.expander("Out-of-sample checks (Test > Robustness)"):
                st.dataframe(val.iloc[::-1], hide_index=True, width="stretch")

    items = [(f"v{x:03d}" + (" · paper" if f"{name}/v{x:03d}" == paper_ref else ""), "on" if x == v else "")
             for x in vs]
    if changed:
        items.append((f"v{vs[-1] + 1:03d} · unsaved", "draft"))
    with lineage.container():
        chips(items)

    if try_it:
        # Unsaved tweaks run as "draft" next to the saved version; drafts are not logged.
        specs = [dict(ref=f"{name}/draft", base=spec["base"], params=params), spec] if changed else [spec]
        folder = run_backtest(specs, try_cfg, f"{name}-try", demo_try, False, record=not changed)
        if folder:
            st.session_state["try_run"] = (name, str(folder))
    tr = st.session_state.get("try_run")
    if tr and tr[0] == name and Path(tr[1]).exists():
        st.divider()
        show_run(Path(tr[1]))
