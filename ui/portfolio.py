"""Portfolio page: build portfolio versions (strategies + sizing + cash limit) and backtest them."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

from tradebot import bars, library, portfolio, universes
from tradebot.report import summarise
from ui import common, profile

MARKET_RULE = {"yahoo": "^GSPC", "average": 200}
SIZING_HELP = {
    "equal_weight": "Every open position gets the same share of the money allowed in the market.",
    "fixed_amount": "Every position gets the same euro amount (scaled down if the cash limit is hit).",
    "inverse_volatility": "Calmer instruments get more money, wilder ones less, so each carries similar risk.",
}


def run_specs(specs: list[dict], cfg: dict, label: str, demo: bool) -> Path | None:
    """Backtest portfolio (or strategy) specs plus buy & hold and save a run folder."""
    with st.spinner("Downloading prices and running..."):
        try:
            results = portfolio.run_with_benchmark(cfg, specs, demo=demo)
            slug = re.sub(r"[^A-Za-z0-9]+", "-", label)[:40].strip("-")
            folder = common.RUNS / (datetime.now().strftime("%Y-%m-%d_%H%M%S") + f"_{slug}" +
                                    ("_hourly" if bars.size(cfg) == bars.HOURLY else "") + ("_DEMO" if demo else ""))
            summarise(results, cfg, folder, data=bars.data_tag(cfg, demo))
            for r in results:
                if "exposure" in r:
                    r["exposure"].rename("invested_share").to_csv(folder / f"exposure_{library.file_safe(r['strategy'])}.csv")
                if isinstance(r.get("risk_events"), pd.DataFrame) and len(r["risk_events"]):
                    r["risk_events"].to_csv(folder / f"risk_events_{library.file_safe(r['strategy'])}.csv", index=False)
            used = {**cfg, "specs_used": [{k: s[k] for k in s if k not in ("strategy_specs",)} for s in specs]}
            (folder / "config_used.yaml").write_text(yaml.safe_dump(used, sort_keys=False, default_flow_style=False),
                                                     encoding="utf-8")
            return folder
        except Exception as e:
            st.error(f"Backtest failed: {e}")
            return None


def pick_version(key: str) -> dict | None:
    names = portfolio.names()
    if not names:
        st.info("No portfolios yet.")
        return None
    c1, c2 = st.columns([2, 1])
    name = c1.selectbox("Portfolio", names, key=f"{key}_name")
    vs = portfolio.versions(name)
    v = c2.selectbox("Version", vs, index=len(vs) - 1, format_func=lambda x: f"v{x:03d}", key=f"{key}_ver")
    return portfolio.load(f"{name}/v{v:03d}")


def switch_form(spec: dict, key: str) -> dict:
    """A monthly switch has one setting: how far back it looks to find the strongest fund."""
    st.markdown("**Holds one of these at a time, whichever did best**")
    st.markdown("\n".join(f"- {i['name']}" for i in spec["instruments"]))
    s = {k: spec[k] for k in portfolio.DEFAULTS}
    s["rotation"] = dict(spec["rotation"], lookback=int(st.number_input(
        "Compare the last (trading days)", 20, 504, int(spec["rotation"]["lookback"]), key=f"{key}_look",
        help="126 trading days are about six months. It chooses again at the end of each month.")))
    return s


RANKED_WARNING = (
    "**The backtest looks better than it should.** It chooses from the companies that are in the S&P 500 *today*, "
    "so it already knows who became big. A fair test with the companies of the time made 9.0% a year in 2018 to 2026 "
    "after costs and tax, against 13.3% for an S&P 500 fund, with a smaller worst drop. "
    "Trust the paper account, not this backtest.")


def ranked_form(spec: dict, key: str) -> dict:
    """A portfolio that ranks a whole stock list: how many stocks, how far back, and the market rule."""
    rule = spec["rotation"]
    st.markdown(f"**Holds the {rule['hold']} stocks that rose most steadily**, chosen each month from "
                f"{len(universes.instruments(spec['universe']))} companies in the S&P 500")
    s = {k: spec[k] for k in portfolio.DEFAULTS}
    c1, c2 = st.columns(2)
    hold = int(c1.number_input("Stocks to hold", 5, 30, int(rule["hold"]), key=f"{key}_hold",
                               help="A stock is sold once it is no longer among the best three times this many."))
    look = int(c2.number_input("Compare the last (trading days)", 20, 252, int(rule["lookback"]), key=f"{key}_look",
                               help="126 trading days are about six months."))
    calm = st.toggle("Sell everything while the S&P 500 is below its 200-day average", value=bool(rule.get("market")),
                     key=f"{key}_market")
    s["rotation"] = {**rule, "lookback": look, "market": (rule.get("market") or MARKET_RULE) if calm else None}
    if hold != rule["hold"]:
        s["rotation"].update(hold=hold, keep=3 * hold)
        s["limits"] = {**spec["limits"], "max_positions": hold, "max_position_pct": round(100 / hold, 1)}
    return s


def settings_form(spec: dict, key: str) -> dict:
    if spec["universe"]:
        return ranked_form(spec, key)
    if spec["rotation"]:
        return switch_form(spec, key)
    s = {}
    s["strategies"] = st.multiselect("Strategy versions", library.all_refs(), default=spec["strategies"],
                                     format_func=library.label, key=f"{key}_strats",
                                     help="Their in/out signals decide which instruments to hold")
    if len(s["strategies"]) > 1:
        s["combine"] = st.radio("Hold an instrument when", portfolio.COMBINE, horizontal=True, key=f"{key}_comb",
                                index=portfolio.COMBINE.index(spec["combine"]),
                                format_func={"any": "any strategy says in", "all": "all say in",
                                             "majority": "most say in"}.get)
    else:
        s["combine"] = spec["combine"]
    st.markdown("**Position sizing**")
    method = st.radio("Method", portfolio.SIZING_METHODS, horizontal=True, key=f"{key}_method",
                      index=portfolio.SIZING_METHODS.index(spec["sizing"]["method"]),
                      format_func=lambda m: m.replace("_", " "))
    st.caption(SIZING_HELP[method])
    s["sizing"] = dict(spec["sizing"], method=method)
    if method == "fixed_amount":
        s["sizing"]["fixed_eur"] = float(st.number_input("Euros per position", 100, 1_000_000,
                                                         int(spec["sizing"]["fixed_eur"]), 100, key=f"{key}_fixed"))
    if method == "inverse_volatility":
        s["sizing"]["vol_lookback"] = int(st.number_input("Volatility window (days)", 10, 250,
                                                          int(spec["sizing"]["vol_lookback"]), key=f"{key}_vl"))
    st.markdown("**Cash limit and positions**")
    lim = spec["limits"]
    c1, c2 = st.columns(2)
    s["limits"] = dict(
        max_invested_pct=float(c1.slider("Most invested (%)", 10, 100, int(lim["max_invested_pct"]), key=f"{key}_inv")),
        max_position_pct=float(c2.slider("Largest position (%)", 5, 100, int(lim["max_position_pct"]), key=f"{key}_pos")),
        max_positions=int(c1.number_input("Max positions (0 = no limit)", 0, 50, int(lim["max_positions"]), key=f"{key}_mp")),
        min_cash_eur=float(c2.number_input("Keep at least this cash (EUR)", 0, 1_000_000, int(lim["min_cash_eur"]), 100,
                                           key=f"{key}_mc")),
    )
    st.markdown("**Trading**")
    c1, c2 = st.columns(2)
    s["trading"] = dict(
        min_trade_eur=float(c1.number_input("Smallest trade (EUR)", 0, 100_000, int(spec["trading"]["min_trade_eur"]), 50,
                                            key=f"{key}_mt", help="Smaller buys are skipped: IBKR's €3 minimum fee eats them")),
        rebalance_band_pct=float(c2.number_input("Resize when off target by (%)", 0, 1000,
                                                 int(spec["trading"]["rebalance_band_pct"]), 5, key=f"{key}_band")),
    )
    s["ranking"] = dict(lookback=int(st.number_input(
        "Ranking window (days) when there are more signals than slots", 20, 504, int(spec["ranking"]["lookback"]),
        key=f"{key}_rank")))
    s["risk"] = spec.get("risk") or {}
    return s


def render(cfg: dict) -> None:
    common.page_header("Portfolio", "All instruments share one account, like at IBKR. "
                       "Choose the strategies, how much goes into each position and how much stays in cash.")
    spec = pick_version("pf")
    if spec is None:
        return
    if spec.get("notes"):
        st.write(spec["notes"])
    st.caption(f"Created {spec.get('created', '?')}"
               + (f" · tweaked from {library.label(spec['parent'])}" if spec.get("parent") else ""))
    profile.render(spec)

    with st.container(border=True):
        new = settings_form(spec, f"f_{spec['ref']}")
    notes = st.text_input("What did you change, and why?", key=f"pfnote_{spec['ref']}")
    current = {k: spec.get(k) for k in new}
    changed = new != current
    name = portfolio._bare(spec["ref"]).split("/")[0]
    c1, c2 = st.columns(2)
    if c1.button("Save as new version", type="primary", disabled=not changed, width="stretch"):
        try:
            ref = portfolio.save_version(name, new, notes, parent=spec["ref"])
            st.success(f"Saved {library.label(ref)}")
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    if c2.button("Use for paper trading", width="stretch", help="The paper bot trades this exact version"):
        common.save_config({**cfg, "ibkr": {**cfg["ibkr"], "strategy": spec["ref"]}})
        st.success(f"Paper trading now uses {library.label(spec['ref'])}")
    if spec["universe"]:
        st.caption(f"On the paper account, one order is about 1/{spec['rotation']['hold']} of the account. Orders above "
                   "\"Max per order\" are skipped, so set that limit higher than this (Bots & agents > Safety limits). "
                   "It also sells US shares from the same list that it finds in the account and wouldn't pick.")
    elif spec["rotation"]:
        st.caption("On the paper account, one order is about the whole account. Orders above \"Max per order\" "
                   "are skipped, so set that limit above the account's value (Bots & agents > Safety limits).")
    with st.expander("Save as a new portfolio"):
        new_name = st.text_input("Name", placeholder=f"{name}_2", key=f"pfnew_{spec['ref']}")
        if st.button("Create portfolio"):
            try:
                if new_name in portfolio.names():
                    raise ValueError("That portfolio exists already.")
                ref = portfolio.save_version(new_name, new, notes, parent=spec["ref"])
                st.success(f"Created {library.label(ref)}")
                st.rerun()
            except ValueError as e:
                st.error(str(e))

    st.subheader("Backtest")
    demo = st.toggle("Demo data (synthetic, no internet)", value=False, key="pf_demo")
    if spec["universe"]:
        st.warning(RANKED_WARNING)
        st.caption("Buy & hold here is the S&P 500 fund (SXR8). The first run downloads about 500 price histories "
                   "and takes a minute or two.")
    run_cfg = cfg if spec["universe"] else common.candle_choice(cfg, "pf_candles")
    if st.button("Run backtest", width="stretch", key="pf_run"):
        specs = [spec]
        if changed and (new["strategies"] or new.get("rotation")):
            draft = portfolio.with_defaults(new)
            draft.update(ref=f"portfolio:{name}/draft", kind="portfolio",
                         strategy_specs=[library.load(s) for s in new["strategies"]])
            specs = [draft, spec]
        folder = run_specs(specs, run_cfg, f"portfolio-{name}", demo)
        if folder:
            st.session_state["pf_last_run"] = str(folder)
    fr = st.session_state.get("pf_last_run")
    if fr and Path(fr).exists():
        common.show_run(Path(fr))
        exp = sorted(Path(fr).glob("exposure_*.csv"))
        if exp:
            st.caption("Share of the account invested")
            st.line_chart(pd.concat({p.stem.replace("exposure_", ""): pd.read_csv(p, index_col=0, parse_dates=True)
                                     .iloc[:, 0] for p in exp}, axis=1), width="stretch")

    st.subheader("Versions and results")
    rows = [portfolio.load(f"{name}/v{x:03d}") for x in portfolio.versions(name)]
    st.dataframe(pd.DataFrame([dict(version=r["version"], created=r.get("created"), notes=r.get("notes"),
                                    strategies=", ".join(r["strategies"]) or
                                    (f"{r['rotation']['hold']} steadiest stocks" if r["universe"] else "monthly switch")
                                    + f", {r['rotation']['lookback']} days", sizing=r["sizing"]["method"],
                                    invested=r["limits"]["max_invested_pct"], per_position=r["limits"]["max_position_pct"],
                                    risk="on" if any((r.get("risk") or {}).values()) else "off") for r in rows]),
                 hide_index=True, width="stretch")
    res = library.results(name, root=portfolio.ROOT)
    if not res.empty:
        st.dataframe(res.iloc[::-1], hide_index=True, width="stretch")
