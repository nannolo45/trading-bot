"""Strategies page: pick a strategy and version, tweak it, save new versions."""
from __future__ import annotations

from pathlib import Path

import streamlit as st
import yaml

from tradebot import library
from ui.common import chips, guide_section, page_header, param_inputs, run_backtest, show_run, version_table


def render(cfg: dict) -> None:
    page_header("Strategies", "Each tweak is saved as a new version in strategies/<name>/. Old versions are never overwritten.")
    names = library.names()
    if not names:
        st.error("No strategies found in the strategies/ folder.")
        return
    c1, c2 = st.columns([3, 1])
    name = c1.selectbox("Strategy", names)
    vs = library.versions(name)
    v = c2.selectbox("Version", vs, index=len(vs) - 1, format_func=lambda x: f"v{x:03d}")
    spec = library.load(f"{name}/v{v:03d}")
    st.caption(f"Base: `{spec['base']}` · created {spec.get('created', '?')}"
               + (f" · tweaked from {library.label(spec['parent'])}" if spec.get("parent") else "")
               + (f" · {spec['notes']}" if spec.get("notes") else ""))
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
            try_it = st.button("Try it now (backtest without saving)", width="stretch")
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
            st.caption("No backtests of this strategy yet. Try it, or run it on the Backtest page.")
        with st.expander("How this strategy works"):
            st.markdown(guide_section(spec["base"]) or "No guide section for this base yet.")
        val = library.validations(name)
        if not val.empty:
            with st.expander("Out-of-sample checks (Robustness page)"):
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
        folder = run_backtest(specs, cfg, f"{name}-try", demo_try, False, record=not changed)
        if folder:
            st.session_state["try_run"] = (name, str(folder))
    tr = st.session_state.get("try_run")
    if tr and tr[0] == name and Path(tr[1]).exists():
        st.divider()
        show_run(Path(tr[1]))
