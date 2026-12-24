"""Replay page: watch a backtest unfold day by day, as if it were happening live.

A replay is an ordinary backtest run (a folder in runs/), played back one trading day
at a time: the chart grows, each day's trades appear, and the holdings update. On real
past prices it shows how a strategy would have felt to live through; on demo data it is
a simulated market. Nothing is sent to a broker.
"""
from __future__ import annotations

from pathlib import Path

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from tradebot import bars, library
from ui.common import candle_choice, every_ref, list_runs, load_any, nice, page_header, run_backtest
from ui.common import equity_chart

SPEEDS = {"1 day": 1, "1 week": 5, "1 month": 21}      # in trading days
ONE_CANDLE = "1 candle"                                # only on hourly runs
TICK_SECONDS = 0.6


@st.cache_data(show_spinner=False)
def load_replay(folder: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The run's equity curves (labelled columns) and all its trades in one table."""
    f = Path(folder)
    equity = pd.read_csv(f / "equity.csv", index_col=0, parse_dates=True).ffill()
    summary = pd.read_csv(f / "summary.csv", index_col=0)
    names = {c: nice(library.label(c)) for c in equity.columns}
    trades = []
    for name, row in summary.iterrows():
        path = f / f"trades_{library.file_safe(row['ref'] if 'ref' in row else name)}.csv"
        if path.exists() and path.stat().st_size > 1:
            t = pd.read_csv(path, parse_dates=["date"])
            t.insert(0, "strategy", names.get(name, nice(str(name))))
            trades.append(t)
    trades = pd.concat(trades, ignore_index=True) if trades else pd.DataFrame(
        columns=["strategy", "date", "instrument", "side", "shares", "price"])
    return equity.rename(columns=names), trades


def _set(**values) -> None:
    for k, v in values.items():
        st.session_state[k] = v


def target(dates: pd.DatetimeIndex, i: int, speed: str, direction: int = 1) -> int:
    """Where one step from candle i lands: the next candle, or the last candle N trading days on."""
    if speed == ONE_CANDLE:
        return max(0, min(len(dates) - 1, i + direction))
    day = bars.day_numbers(dates)
    to = day[i] + direction * SPEEDS[speed]
    if to < 0:
        return 0
    return int(np.searchsorted(day, min(to, day[-1]), side="right")) - 1


def _step(dates: pd.DatetimeIndex, direction: int) -> None:
    now = min(int(st.session_state.get("rp_i", 0)), len(dates) - 1)
    st.session_state["rp_i"] = target(dates, now, st.session_state.get("rp_speed", "1 week"), direction)
    st.session_state["rp_play"] = False


def holdings(trades: pd.DataFrame) -> pd.DataFrame:
    """Shares held per strategy and instrument after these trades."""
    if trades.empty:
        return pd.DataFrame(columns=["strategy", "instrument", "shares"])
    signed = trades.assign(shares=trades["shares"].where(trades["side"].str.upper() == "BUY", -trades["shares"]))
    held = signed.groupby(["strategy", "instrument"], as_index=False)["shares"].sum()
    return held[held["shares"].round(6) != 0].reset_index(drop=True)


def prepare(cfg: dict) -> None:
    refs = every_ref()
    default = [library.resolve(r) for r in cfg.get("active_strategies", []) if r.split("/")[0] in library.names()]
    chosen = st.multiselect("Strategy or portfolio versions", refs, default=[r for r in default if r in refs][:2],
                            format_func=library.label, key="rp_refs")
    c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
    prices = c1.radio("Prices", ["Real past prices", "Simulated market (demo data)"], horizontal=True, key="rp_prices",
                      help="Simulated prices are made up, so you can watch a strategy without any download")
    run_cfg = candle_choice(cfg, "rp_candles")
    if c2.button("Prepare replay", type="primary", width="stretch", disabled=not chosen, key="rp_prepare"):
        folder = run_backtest([load_any(r) for r in chosen], run_cfg, "replay", prices.startswith("Simulated"), False,
                              record=False)
        if folder:
            _set(rp_run=str(folder), rp_i=0, rp_play=False)
            st.rerun()


def render(cfg: dict) -> None:
    page_header("Replay", "Watch strategies trade one day at a time, as if it were happening now: on real past "
                "prices or on a simulated market. Buy & hold runs alongside. Nothing is sent to a broker.")
    runs = list_runs()
    with st.expander("Prepare a new replay", expanded=not runs):
        prepare(cfg)
    if not runs:
        st.info("Prepare a replay above, or run a backtest on the Backtest tab and replay it here.")
        return

    current = st.session_state.get("rp_run")
    index = next((i for i, r in enumerate(runs) if str(r) == current), 0)
    folder = st.selectbox("Replay this run", runs, index=index, format_func=lambda p: p.name, key=f"rp_pick_{index}")
    if str(folder) != st.session_state.get("rp_for"):
        _set(rp_for=str(folder), rp_run=str(folder), rp_i=0, rp_play=False)
    if folder.name.endswith("_DEMO"):
        st.caption("Simulated market: made-up prices, not real results.")
    equity, trades = load_replay(str(folder))
    dates = equity.index
    last = len(dates) - 1
    if last < 1:
        st.warning("This run has too few days to replay.")
        return

    hourly = bars.is_intraday(dates)
    speeds = ([ONE_CANDLE] if hourly else []) + list(SPEEDS)
    if st.session_state.get("rp_speed", "1 week") not in speeds:
        st.session_state["rp_speed"] = "1 week"
    playing = bool(st.session_state.get("rp_play"))
    c = st.columns([1, 1, 1.4, 1, 1.6], vertical_alignment="bottom")
    c[0].button("⏮ Start", width="stretch", on_click=_set, kwargs=dict(rp_i=0, rp_play=False), key="rp_start")
    c[1].button("◀ Back", width="stretch", on_click=_step, args=(dates, -1),
                key="rp_back")
    c[2].button("⏸ Pause" if playing else "▶ Play", type="primary", width="stretch", key="rp_toggle",
                on_click=_set, kwargs=dict(rp_play=not playing))
    c[3].button("Next ▶", width="stretch", on_click=_step, args=(dates, 1),
                key="rp_next")
    st.session_state.setdefault("rp_speed", "1 week")
    c[4].selectbox("Each step", speeds, key="rp_speed")
    speed = st.session_state["rp_speed"]
    st.session_state["rp_i"] = min(int(st.session_state.get("rp_i", 0)), last)

    @st.fragment(run_every=TICK_SECONDS if playing else None)
    def stage() -> None:
        if st.session_state.get("rp_play"):
            st.session_state["rp_i"] = target(dates, st.session_state["rp_i"], speed)
            if st.session_state["rp_i"] >= last:
                st.session_state["rp_play"] = False
                st.rerun()  # stops the timer and turns the button back into Play
        if hourly:  # thousands of candles: a plain slider, without sending a label for each
            st.slider("Candle", 0, last, key="rp_i", label_visibility="collapsed")
        else:
            st.select_slider("Day", options=list(range(last + 1)), key="rp_i",
                             format_func=lambda k: f"{dates[k]:%a %d %b %Y}", label_visibility="collapsed")
        i = st.session_state["rp_i"]
        day = dates[i]
        today = equity.iloc[i]
        start = equity.iloc[0]
        st.markdown(f"#### {day:%A %d %B %Y, %H:%M} · candle {i + 1:,} of {last + 1:,}" if hourly else
                    f"#### {day:%A %d %B %Y} · day {i + 1} of {last + 1}")
        cols = st.columns(min(4, len(equity.columns)))
        for k, name in enumerate(equity.columns):
            cols[k % len(cols)].metric(name, f"€{today[name]:,.0f}",
                                       f"{(today[name] / start[name] - 1) * 100:+.1f}% since start", border=True)
        chart = equity_chart(bars.daily_last(equity.iloc[: i + 1])).encode(
            x=alt.X("date:T", title=None, scale=alt.Scale(domain=[dates[0].isoformat(), dates[-1].isoformat()])),
            y=alt.Y("eur:Q", title="EUR, before tax", axis=alt.Axis(format=",.0f"), scale=alt.Scale(zero=False)))
        st.altair_chart(chart, width="stretch")

        left, right = st.columns(2, gap="large")
        so_far = trades[trades["date"] <= day] if len(trades) else trades
        with left:
            st.markdown("**Trades today**")
            now = so_far[so_far["date"].dt.normalize() == day.normalize()] if len(so_far) else so_far
            if len(now):
                st.dataframe(now[[c for c in (["date"] if hourly else []) +
                                  ["strategy", "side", "instrument", "shares", "price", "currency", "reason"]
                                  if c in now.columns]], hide_index=True, width="stretch")
            else:
                st.caption("No trades today.")
            if len(so_far):
                with st.expander(f"All trades so far ({len(so_far)})"):
                    st.dataframe(so_far.iloc[::-1][[c for c in ["date", "strategy", "side", "instrument", "shares",
                                                                 "price"] if c in so_far.columns]],
                                 hide_index=True, width="stretch")
        with right:
            st.markdown("**Holding now**")
            held = holdings(so_far)
            if len(held):
                st.dataframe(held, hide_index=True, width="stretch")
            else:
                st.caption("Everything in cash.")

    stage()
