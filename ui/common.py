"""Shared pieces for the app's pages: paths, password, styling, the backtest runner and result view.

Pages live in ui/<name>.py and expose render(cfg). Other modules may import from here;
keep the function signatures stable.
"""
from __future__ import annotations

import os
import re
import shutil
from datetime import datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import yaml

from tradebot import bars, library
from tradebot.data import load_all
from tradebot.engine import BENCHMARK
from tradebot.report import summarise
from tradebot.strategies import param_specs

# Portfolio support comes from tradebot/portfolio.py and engine.run (portfolio thread).
# Fall back to plain strategies while those modules are not there.
try:
    from tradebot.engine import run as run_spec
except ImportError:  # older engine
    from tradebot.engine import run_portfolio as run_spec
try:
    from tradebot.portfolio import every_ref, load_any
except ImportError:
    every_ref, load_any = library.all_refs, library.load

CONFIG = Path("config.yaml")
CONFIG_HISTORY = Path("config_history")
RUNS = Path("runs")
PAPER_LOG = RUNS / "paper_log.txt"
GUIDE = Path("docs") / "STRATEGIES.md"
ROADMAP = Path("docs") / "ROADMAP.md"

BH_LABEL = "Buy & hold"
INK = "#8a8f9c"  # buy & hold line: mid grey, readable on the light and the dark theme
PALETTE = ["#ff4b4b", "#0068c9", "#29b09d", "#ffa421", "#7d53de", "#83c9ff", "#6d3fc0"]

CSS = """
<style>
/* Direction A: Streamlit, tidied up. Readable width on a PC, full width on a phone.
   Colours here must work on both themes (light and dark, see .streamlit/config.toml):
   use see-through tints and mid greys, never a solid white or near-black. */
.block-container {max-width: 1200px; padding-top: 2.2rem; padding-bottom: 3rem;}
h1 {font-size: 2.1rem !important; padding-bottom: 0.1rem !important;}
/* Sidebar page list: radio buttons drawn as a menu */
section[data-testid="stSidebar"] div[role="radiogroup"] {gap: 2px; width: 100%;}
section[data-testid="stSidebar"] div[role="radiogroup"] label {
  padding: 8px 12px; border-radius: 8px; width: 100%; margin: 0; min-height: 40px; align-items: center;}
section[data-testid="stSidebar"] div[role="radiogroup"] label:hover {background: rgba(128,132,149,0.14);}
section[data-testid="stSidebar"] div[role="radiogroup"] [data-testid="stRadioOption"][data-selected="true"] {background: rgba(255,75,75,0.12); font-weight: 600;}
section[data-testid="stSidebar"] div[role="radiogroup"] [data-testid="stRadioOption"][data-selected="true"] p {color: #ff4b4b;}
section[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"]) {display: none;}
/* Tabs of the open section (top of the page): the same radio buttons drawn as tabs */
.st-key-subnav {border-bottom: 1px solid rgba(128,132,149,0.30); margin-bottom: 0.4rem;}
.st-key-subnav div[role="radiogroup"] {gap: 4px; flex-wrap: wrap;}
.st-key-subnav div[role="radiogroup"] label {padding: 6px 14px 8px; margin: 0 0 -1px 0; border-bottom: 3px solid transparent;
  border-radius: 6px 6px 0 0;}
.st-key-subnav div[role="radiogroup"] label:hover {background: rgba(128,132,149,0.12);}
.st-key-subnav [data-testid="stRadioOption"][data-selected="true"] {border-bottom-color: #ff4b4b; font-weight: 600;}
.st-key-subnav [data-testid="stRadioOption"][data-selected="true"] p {color: #ff4b4b;}
.st-key-subnav [data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"]) {display: none;}
section[data-testid="stSidebar"] div[role="radiogroup"] label p {font-size: 1.02rem;}
.tb-chip {display: inline-block; padding: 3px 10px; margin: 2px 4px 2px 0; border-radius: 6px;
  border: 1px solid rgba(128,132,149,0.45); font-family: "Source Code Pro", monospace; font-size: 0.85rem; white-space: nowrap;}
.tb-chip.on {border-color: #ff4b4b; color: #ff4b4b; background: rgba(255,75,75,0.10);}
.tb-chip.draft {border-style: dashed; opacity: 0.75;}
.tb-arrow {color: #9aa0ad; margin-right: 4px;}
.tb-dot {display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px;}
</style>
"""


def inject_css() -> None:
    st.html(CSS)


# ---------------------------------------------------------------- password --
def check_password() -> bool:
    """Optional password: set APP_PASSWORD in the environment to require one."""
    expected = os.environ.get("APP_PASSWORD")
    if not expected or st.session_state.get("authed"):
        return True
    pw = st.text_input("Password", type="password")
    if pw and pw == expected:
        st.session_state["authed"] = True
        st.rerun()
    elif pw:
        st.error("Wrong password")
    return False


# ------------------------------------------------------------------ layout --
def page_header(title: str, subtitle: str = "") -> None:
    """The shell already shows the section's name and this page's tab, so a page only adds a
    one-line explanation. `title` is kept for the pages' readability (and older pages)."""
    if subtitle:
        st.caption(subtitle)


def _go(page: str, state: dict | None = None) -> None:
    from ui import nav
    st.session_state.update(state or {})
    section = nav.section_of(page)
    if section:
        st.session_state["section"] = section
        st.session_state[f"sub_{section}"] = page


def go_button(where, label: str, page: str, state: dict | None = None, **kw) -> bool:
    """A button that opens another page (by its module name in ui/), e.g. go_button(st, "Backtest it", "backtest").
    `where` is st or a column; `state` is put into st.session_state first (e.g. which run to open).
    Runs as a callback, so the menu can still change in this run."""
    return where.button(label, key=kw.pop("key", f"go_{page}_{label}"), width="stretch", on_click=_go,
                        args=(page, state), **kw)


def chips(items: list[tuple[str, str]]) -> None:
    """A row of small labels joined by arrows. items: (text, "on" | "draft" | "")."""
    html = ' <span class="tb-arrow">→</span>'.join(
        f'<span class="tb-chip {cls}">{text}</span>' for text, cls in items)
    st.markdown(html, unsafe_allow_html=True)


def _tail(path: Path, n: int) -> str:
    """The last n bytes of a file, without reading the rest (the paper log grows every day)."""
    with open(path, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - n))
        return f.read().decode("utf-8", errors="ignore")


def paper_status(cfg: dict) -> None:
    """Small status card for the sidebar."""
    icfg = cfg.get("ibkr", {})
    on = bool(icfg.get("enabled"))
    colour = "#1f8a4c" if on else "#9aa0ad"
    state = "On" if on else "Off"
    last = ""
    if PAPER_LOG.exists():
        stamps = re.findall(r"=== (\d{4}-\d\d-\d\d \d\d:\d\d)", _tail(PAPER_LOG, 20000))
        last = f"<br>Last check {stamps[-1]}" if stamps else ""
    with st.container(border=True):
        st.markdown(
            f'**Paper bot**<br><span class="tb-dot" style="background:{colour}"></span>{state} · '
            f'{library.label(str(icfg.get("strategy", "?")))}{last}', unsafe_allow_html=True)


# ----------------------------------------------------------------- helpers --
def save_config(cfg: dict) -> None:
    CONFIG_HISTORY.mkdir(exist_ok=True)
    if CONFIG.exists():
        shutil.copy(CONFIG, CONFIG_HISTORY / f"config_{datetime.now():%Y%m%d_%H%M%S}.yaml")
    with open(CONFIG, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)


def list_runs() -> list[Path]:
    if not RUNS.exists():
        return []
    return sorted((p for p in RUNS.iterdir() if (p / "summary.csv").exists()), reverse=True)


def guide_text() -> str:
    return GUIDE.read_text(encoding="utf-8") if GUIDE.exists() else "The strategy guide (docs/STRATEGIES.md) is missing."


def guide_section(base: str) -> str:
    """The part of the guide whose heading ends with (`base`)."""
    parts = re.split(r"(?m)^(?=## )", guide_text())
    return next((p for p in parts if p.splitlines()[0].rstrip().endswith(f"(`{base}`)")), "")


def nice(name: str) -> str:
    return BH_LABEL if name in ("buy_and_hold", "buy and hold") else name


def with_candles(cfg: dict, size: str) -> dict:
    """A copy of the settings for one run on daily or hourly candles. Never save this copy."""
    return {**cfg, "backtest": {**cfg["backtest"], "candles": size}}


def candle_choice(cfg: dict, key: str, where=st) -> dict:
    """Daily / Hourly switch. Returns the settings to run the backtest with."""
    size = where.radio("Candles", list(bars.NAMES), format_func=bars.NAMES.get, horizontal=True, key=key,
                       help="Hourly prices go back almost 3 years. A strategy's numbers count candles: a lookback "
                            "of 20 means 20 days on daily candles and 20 hours on hourly ones.")
    if size == bars.HOURLY:
        where.caption("Hourly: at most the last 3 years or so, and the strategy's numbers count **hours**, not days "
                      "(a Xetra day has 9, a US day 7). Backtests only: the paper bot trades daily candles.")
    return with_candles(cfg, size)


def run_backtest(specs: list[dict], cfg: dict, label: str, demo: bool, refresh: bool,
                 record: bool = True) -> Path | None:
    with st.spinner("Downloading prices and running..."):
        try:
            prices, fx = load_all(cfg, demo=demo, refresh=refresh)
            results = [run_spec(cfg, prices, fx, s) for s in specs + [BENCHMARK]]
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            slug = re.sub(r"[^A-Za-z0-9]+", "-", label.strip())[:40].strip("-")
            folder = RUNS / (stamp + (f"_{slug}" if slug else "") +
                             ("_hourly" if bars.size(cfg) == bars.HOURLY else "") + ("_DEMO" if demo else ""))
            summarise(results, cfg, folder, data=bars.data_tag(cfg, demo), record=record)
            used = {**cfg, "strategies_used": [{k: s[k] for k in ("ref", "base", "params", "strategies", "sizing", "limits", "risk")
                                               if k in s} for s in specs]}
            (folder / "config_used.yaml").write_text(yaml.safe_dump(used, sort_keys=False), encoding="utf-8")
            return folder
        except Exception as e:  # show the problem on the phone instead of a stack trace
            st.error(f"Backtest failed: {e}")
            return None


def equity_chart(equity: pd.DataFrame) -> alt.Chart:
    """Strategies as solid lines, buy & hold as a dashed dark line."""
    data = equity.rename(columns=nice).reset_index(names="date").melt("date", var_name="strategy", value_name="eur")
    names = [c for c in data["strategy"].unique() if c != BH_LABEL]
    domain = names + ([BH_LABEL] if BH_LABEL in data["strategy"].unique() else [])
    colours = [PALETTE[i % len(PALETTE)] for i in range(len(names))] + ([INK] if BH_LABEL in domain else [])
    return alt.Chart(data).mark_line(strokeWidth=2).encode(
        x=alt.X("date:T", title=None),
        y=alt.Y("eur:Q", title="EUR, before tax", axis=alt.Axis(format=",.0f")),
        color=alt.Color("strategy:N", scale=alt.Scale(domain=domain, range=colours),
                        legend=alt.Legend(orient="top", title=None)),
        strokeDash=alt.condition(f"datum.strategy == '{BH_LABEL}'", alt.value([6, 4]), alt.value([1, 0])),
        tooltip=["strategy", alt.Tooltip("date:T"), alt.Tooltip("eur:Q", format=",.0f")],
    ).properties(height=340)


RESULT_COLUMNS = {
    "final_after_tax_eur": "After tax €", "cagr_pct": "Yearly %", "max_drawdown_pct": "Max drawdown %",
    "sharpe": "Sharpe", "volatility_pct": "Volatility %", "round_trips": "Trades", "fees_eur": "Fees €",
    "tax_eur": "Tax €", "final_eur": "Before tax €",
}


def show_run(folder: Path) -> None:
    if folder.name.endswith("_DEMO"):
        st.warning("Demo data: synthetic prices, not real results.")
    summary = pd.read_csv(folder / "summary.csv", index_col=0)
    summary.index = [nice(i) for i in summary.index]
    strategies = summary.drop(index=BH_LABEL, errors="ignore")
    best = (strategies if len(strategies) else summary)["final_after_tax_eur"].idxmax()
    b = summary.loc[best]
    bh = summary.loc[BH_LABEL] if BH_LABEL in summary.index else None

    cols = st.columns(4)
    cols[0].metric(f"Best after tax: {best}", f"€{b['final_after_tax_eur']:,.0f}",
                   None if bh is None else f"{b['final_after_tax_eur'] - bh['final_after_tax_eur']:+,.0f} € vs buy & hold",
                   border=True)
    cols[1].metric("Yearly return", f"{b['cagr_pct']:.1f}%",
                   None if bh is None else f"{b['cagr_pct'] - bh['cagr_pct']:+.1f} pts vs buy & hold", border=True)
    cols[2].metric("Max drawdown", f"{b['max_drawdown_pct']:.1f}%",
                   None if bh is None else f"{b['max_drawdown_pct'] - bh['max_drawdown_pct']:+.1f} pts vs buy & hold",
                   border=True)
    cols[3].metric(f"Tax + fees · {int(b['round_trips'])} trades", f"€{b['tax_eur'] + b['fees_eur']:,.0f}",
                   None if bh is None else f"{b['tax_eur'] + b['fees_eur'] - bh['tax_eur'] - bh['fees_eur']:+,.0f} € vs buy & hold",
                   delta_color="inverse", border=True)

    st.subheader("Portfolio value")
    equity = pd.read_csv(folder / "equity.csv", index_col=0, parse_dates=True)
    equity.columns = [library.label(c) for c in equity.columns]
    if bars.is_intraday(equity.index):
        st.caption(f"Hourly candles, {equity.index[0]:%d %b %Y} to {equity.index[-1]:%d %b %Y}. "
                   "The chart shows each day's last value; trades are listed with their hour (German time).")
        equity = bars.daily_last(equity)
    st.altair_chart(equity_chart(equity), width="stretch")

    st.subheader("Results")
    table = summary.drop(columns=["ref"], errors="ignore").rename(columns=RESULT_COLUMNS)
    order = [c for c in RESULT_COLUMNS.values() if c in table.columns]
    st.dataframe(table[order], width="stretch", column_config={
        "After tax €": st.column_config.NumberColumn(format="€%,.0f"),
        "Before tax €": st.column_config.NumberColumn(format="€%,.0f"),
        "Fees €": st.column_config.NumberColumn(format="€%,.0f"),
        "Tax €": st.column_config.NumberColumn(format="€%,.0f")})

    raw = pd.read_csv(folder / "summary.csv", index_col=0)
    for name, row in raw.iterrows():
        fname = library.file_safe(row["ref"] if "ref" in row else name)
        with st.expander(f"{nice(name)}: tax by year, trades"):
            tax = folder / f"tax_by_year_{fname}.csv"
            if tax.exists():
                st.dataframe(pd.read_csv(tax), hide_index=True, width="stretch")
            trades = folder / f"trades_{fname}.csv"
            if trades.exists() and trades.stat().st_size > 1:
                st.dataframe(pd.read_csv(trades), hide_index=True, width="stretch")
    meta = folder / "config_used.yaml"
    if meta.exists():
        with st.expander("Settings used for this run"):
            st.code(meta.read_text(encoding="utf-8"), language="yaml")


def param_inputs(base: str, current: dict, key: str) -> dict:
    """Inputs for a strategy's parameters, with bounds from PARAMS in strategies.py."""
    out = {k: v for k, v in current.items() if str(k).startswith("_")}  # e.g. a recipe's rules
    for p, (lo, hi, step, help_) in param_specs(base, current).items():
        val = current.get(p)
        if isinstance(lo, list):  # a choice
            out[p] = st.selectbox(p, lo, index=lo.index(val) if val in lo else 0, help=help_, key=f"{key}_{p}")
        elif isinstance(step, float):
            out[p] = float(st.number_input(p, float(lo), float(hi), float(val if val is not None else lo),
                                           float(step), help=help_, key=f"{key}_{p}"))
        else:
            out[p] = int(st.number_input(p, int(lo), int(hi), int(val if val is not None else lo),
                                         int(step), help=help_, key=f"{key}_{p}"))
    return out


def version_table(name: str) -> pd.DataFrame:
    """One row per version: settings, what changed, its latest backtest and latest out-of-sample check."""
    rows = []
    res = library.results(name)
    val = library.validations(name)
    for v in library.versions(name):
        spec = library.load(f"{name}/v{v:03d}")
        tag = f"v{v:03d}"
        row = {"version": tag, "settings": ", ".join(f"{k} {x}" for k, x in library.plain_params(spec["params"]).items()),
               "notes": spec.get("notes") or ""}
        if spec.get("parent"):
            try:
                par = library.load(spec["parent"])["params"]
                diff = [f"{k} {par.get(k)}→{x}" for k, x in library.plain_params(spec["params"]).items() if par.get(k) != x]
                row["changed"] = f"from {spec['parent'].split('/')[-1]}: " + (", ".join(diff) or "no change")
            except KeyError:
                row["changed"] = f"from {spec['parent']}"
        else:
            row["changed"] = "original"
        if not res.empty and (res["version"] == tag).any():
            r = res[res["version"] == tag].iloc[-1]
            row.update({"after tax €": r.get("final_after_tax_eur"), "buy & hold €": r.get("buy_hold_after_tax_eur"),
                        "yearly %": r.get("cagr_pct"), "max dd %": r.get("max_drawdown_pct"),
                        "sharpe": r.get("sharpe"), "trades": r.get("round_trips"), "data": r.get("data")})
        if not val.empty and (val["version"] == tag).any():
            r = val[val["version"] == tag].iloc[-1]
            row["latest check"] = f"{r.get('kind')}: {r.get('verdict')}"
        rows.append(row)
    df = pd.DataFrame(rows)
    first = ["version", "settings", "changed", "after tax €", "buy & hold €", "yearly %", "max dd %", "sharpe",
             "trades", "latest check", "data", "notes"]
    return df[[c for c in first if c in df.columns]]
