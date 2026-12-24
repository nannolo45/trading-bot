"""Robustness page: train/test split, parameter sweep and walk-forward (moved unchanged from the old Validate tab)."""
from __future__ import annotations

from datetime import datetime

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st
import yaml

from tradebot import bars, library, validation
from tradebot.data import load_all
from tradebot.engine import BENCHMARK
from tradebot.strategies import param_specs
from tradebot.validation import METRICS
from ui.common import RUNS, candle_choice, page_header


def grid_inputs(base: str, current: dict, key: str) -> dict[str, list]:
    """Pick one or two settings and the range of values to test."""
    specs = param_specs(base, current)
    numeric = [p for p, spec in specs.items() if not isinstance(spec[0], list)]
    chosen = st.multiselect("Settings to vary (one or two)", numeric, default=numeric[:2],
                            max_selections=2, key=f"{key}_params")
    grid = {}
    for p in chosen:
        lo, hi, step, _ = specs[p]
        val = current.get(p, lo)
        is_float = isinstance(step, float)
        width = max(step, round(abs(val) * 0.2 / step) * step) if val else step
        c1, c2, c3 = st.columns(3)
        cast = float if is_float else int
        a = cast(c1.number_input(f"{p} from", cast(lo), cast(hi), cast(max(lo, val - 3 * width)), cast(step), key=f"{key}_{p}_a"))
        b = cast(c2.number_input(f"{p} to", cast(lo), cast(hi), cast(min(hi, val + 3 * width)), cast(step), key=f"{key}_{p}_b"))
        s = cast(c3.number_input(f"{p} step", cast(step), cast(hi), cast(width), cast(step), key=f"{key}_{p}_s"))
        values = list(np.round(np.arange(a, b + s / 2, s), 4)) if is_float else list(range(a, b + 1, s))
        grid[p] = [cast(x) for x in values]
    return grid


def heatmap(res: pd.DataFrame, grid: dict, metric: str, current: dict):
    keys = list(grid)
    data = res.copy()
    data["score"] = data[metric].round(2)
    data["is_current"] = data.apply(lambda r: all(r[k] == current.get(k) for k in keys), axis=1)
    if len(keys) == 1:
        x = alt.X(f"{keys[0]}:O", title=keys[0])
        base = alt.Chart(data).encode(x=x)
        bars = base.mark_bar().encode(y=alt.Y("score:Q", title=METRICS[metric]),
                                      color=alt.condition("datum.is_current", alt.value("#e45756"), alt.value("#4c78a8")))
        return bars
    base = alt.Chart(data).encode(x=alt.X(f"{keys[0]}:O", title=keys[0]),
                                  y=alt.Y(f"{keys[1]}:O", title=keys[1], sort="descending"))
    rect = base.mark_rect().encode(color=alt.Color("score:Q", title=METRICS[metric], scale=alt.Scale(scheme="redyellowgreen")),
                                   tooltip=keys + ["score", "round_trips", "max_drawdown_pct"])
    text = base.mark_text(fontSize=11).encode(text=alt.Text("score:Q", format=".1f"))
    outline = base.transform_filter("datum.is_current").mark_rect(fill=None, stroke="black", strokeWidth=3)
    return rect + text + outline


def save_artifacts(kind: str, ref: str, frames: dict, meta: dict) -> str:
    folder = RUNS / f"{datetime.now():%Y-%m-%d_%H%M%S}_{kind}_{library.file_safe(ref)}"
    folder.mkdir(parents=True, exist_ok=True)
    for name, df in frames.items():
        df.to_csv(folder / f"{name}.csv")
    (folder / "meta.yaml").write_text(yaml.safe_dump(meta, sort_keys=False, default_flow_style=False), encoding="utf-8")
    return folder.name


def plain(d: dict) -> dict:
    return {k: (v.item() if hasattr(v, "item") else v) for k, v in d.items()}



def render(cfg: dict) -> None:
    page_header("Robustness", "Does a strategy hold up on data it wasn't tuned on? Train/test split, parameter sweep and walk-forward.")
    st.caption("Check whether a strategy holds up on data it wasn't tuned on. "
               "Results are after IBKR costs and German tax. See the Guide, 'Iterating without fooling yourself'.")
    vnames = library.names()
    c1, c2 = st.columns(2)
    vname = c1.selectbox("Strategy", vnames, key="val_name")
    vvs = library.versions(vname)
    vv = c2.selectbox("Version", vvs, index=len(vvs) - 1, format_func=lambda x: f"v{x:03d}", key="val_ver")
    vspec = library.load(f"{vname}/v{vv:03d}")
    st.caption(f"Settings: {library.plain_params(vspec['params'])}")
    vdemo = st.toggle("Demo data (synthetic, no internet)", value=False, key="val_demo")
    cfg = candle_choice(cfg, "val_candles")
    hourly = bars.size(cfg) == bars.HOURLY
    data_tag = bars.data_tag(cfg, vdemo)
    check = st.radio("Check", ["Train/test split", "Parameter sweep", "Walk-forward"], horizontal=True)
    first_day = pd.Timestamp(cfg["backtest"]["start"])
    last_day = pd.Timestamp(cfg["backtest"]["end"]) if cfg["backtest"]["end"] else pd.Timestamp.today().normalize()
    if hourly:
        first_day = max(first_day, pd.Timestamp.today().normalize() - pd.Timedelta(days=1050))
    default_split = (first_day + (last_day - first_day) * 0.7).normalize()

    @st.cache_data(show_spinner=False, ttl=3600)
    def cached_prices(cfg_yaml: str, demo: bool):
        return load_all(yaml.safe_load(cfg_yaml), demo=demo)

    def get_prices():
        return cached_prices(yaml.safe_dump(cfg), vdemo)

    # ---- train / test
    if check == "Train/test split":
        st.write("Tune on the **training** years, then look at the **test** years the settings never saw. "
                 "A big drop from train to test is a sign of overfitting.")
        split = st.date_input("Test period starts", default_split, key="tt_split_h" if hourly else "tt_split")
        if st.button("Run train/test", type="primary", width="stretch"):
            with st.spinner("Running..."):
                try:
                    prices, fx = get_prices()
                    df = validation.train_test(cfg, prices, fx, [vspec], pd.Timestamp(split))
                    st.session_state["tt"] = (vspec["ref"], df, data_tag)
                    v, b = df.loc[vspec["ref"]], df.loc["buy_and_hold"]
                    drop = v["drop_in_cagr_after_tax"]
                    verdict = ("held up out of sample" if drop > -2 else "much weaker out of sample") + \
                              ("; beat buy-and-hold in the test" if v["test_cagr_after_tax_pct"] > b["test_cagr_after_tax_pct"]
                               else "; lagged buy-and-hold in the test")
                    run = save_artifacts("traintest", vspec["ref"], {"train_test": df}, {"split": str(split), "data": data_tag})
                    library.record_validation(vspec["ref"], "train_test", run, dict(
                        data=data_tag, period=f"{v['train_period']} | {v['test_period']}",
                        metric="cagr_after_tax_pct", in_sample=round(v["train_cagr_after_tax_pct"], 2),
                        out_of_sample=round(v["test_cagr_after_tax_pct"], 2),
                        buy_hold=round(b["test_cagr_after_tax_pct"], 2), verdict=verdict))
                except Exception as e:
                    st.error(f"Train/test failed: {e}")
        if st.session_state.get("tt") and st.session_state["tt"][0] == vspec["ref"]:
            _, df, tag = st.session_state["tt"]
            if tag.endswith("hourly"):
                st.caption("These results are on hourly candles.")
            if tag.startswith("demo"):
                st.warning("Demo data: synthetic prices, not real results.")
            v = df.loc[vspec["ref"]]
            cols = st.columns(3)
            cols[0].metric("Train, yearly after tax", f"{v['train_cagr_after_tax_pct']:.1f}%")
            cols[1].metric("Test, yearly after tax", f"{v['test_cagr_after_tax_pct']:.1f}%",
                           f"{v['drop_in_cagr_after_tax']:+.1f} pts")
            cols[2].metric("Buy-and-hold, test", f"{df.loc['buy_and_hold', 'test_cagr_after_tax_pct']:.1f}%")
            show = ["cagr_after_tax_pct", "sharpe", "max_drawdown_pct", "round_trips", "tax_eur"]
            table = pd.DataFrame({f"{who} {part}": df.loc[ref, [f"{part}_{m}" for m in show]].to_numpy()
                                  for ref, who in [(vspec["ref"], library.label(vspec["ref"])), ("buy_and_hold", "buy&hold")]
                                  for part in ("train", "test")}, index=show).round(2)
            st.dataframe(table, width="stretch")
            st.caption(f"Train {v['train_period']}, test {v['test_period']}")

    # ---- sweep
    elif check == "Parameter sweep":
        st.write("Backtest a grid of nearby settings. Good settings sit in a **broad area** of good "
                 "results; a lone bright cell is usually luck. The current version is outlined.")
        grid = grid_inputs(vspec["base"], vspec["params"], f"sw_{vspec['ref']}")
        metric = st.selectbox("Score", list(METRICS), format_func=METRICS.get, key="sw_metric")
        train_only = st.toggle("Only use the training years (keeps the test years unseen)", value=True)
        split = st.date_input("Training years end at", default_split, key="sw_split_h" if hourly else "sw_split", disabled=not train_only)
        n = len(validation.combos(vspec["base"], vspec["params"], grid)) if grid else 0
        st.caption(f"{n} combinations")
        if st.button("Run sweep", type="primary", width="stretch", disabled=not grid or n == 0):
            with st.spinner(f"Running {n} backtests..."):
                try:
                    prices, fx = get_prices()
                    end = pd.Timestamp(split) - pd.Timedelta(days=1) if train_only else None
                    res = validation.sweep(cfg, prices, fx, vspec, grid, None, end)
                    bh = validation.evaluate(cfg, prices, fx, BENCHMARK, None, end)[metric]
                    rob = validation.robustness(res, grid, metric, vspec["params"], bh)
                    st.session_state["sw"] = (vspec["ref"], res, grid, metric, rob, bh, data_tag)
                    fragile = rob["best_score"] - rob["best_neighbourhood"]
                    verdict = (f"best {rob['best']} scores {rob['best_score']:.2f}, its neighbours {rob['best_neighbourhood']:.2f}; "
                               + ("broad area, looks robust" if fragile < 0.25 * abs(rob["best_score"]) + 0.5 else "sharp peak, likely luck"))
                    run = save_artifacts("sweep", vspec["ref"], {"grid": res}, {
                        "grid": {k: [plain({"v": x})["v"] for x in vals] for k, vals in grid.items()},
                        "metric": metric, "end": str(end.date()) if end is not None else None, "data": data_tag})
                    library.record_validation(vspec["ref"], "sweep", run, dict(
                        data=data_tag, period=f"to {end.date()}" if end is not None else "full",
                        metric=metric, in_sample=round(rob.get("current_score", float("nan")), 2),
                        buy_hold=round(bh, 2), verdict=verdict,
                        details=f"{n} combos; current neighbourhood {rob.get('current_neighbourhood', float('nan')):.2f}; "
                                f"{rob['share_beating_buy_hold']:.0%} beat buy-and-hold"))
                except Exception as e:
                    st.error(f"Sweep failed: {e}")
        if st.session_state.get("sw") and st.session_state["sw"][0] == vspec["ref"]:
            _, res, sgrid, smetric, rob, bh, tag = st.session_state["sw"]
            if tag.endswith("hourly"):
                st.caption("These results are on hourly candles.")
            if tag.startswith("demo"):
                st.warning("Demo data: synthetic prices, not real results.")
            st.altair_chart(heatmap(res, sgrid, smetric, vspec["params"]), width="stretch")
            cols = st.columns(3)
            cols[0].metric("Best cell", f"{rob['best_score']:.2f}", help=str(plain(rob["best"])))
            cols[1].metric("Its neighbours", f"{rob['best_neighbourhood']:.2f}")
            cols[2].metric("Beat buy-and-hold", f"{rob['share_beating_buy_hold']:.0%}", help=f"buy-and-hold: {bh:.2f}")
            if "current_score" in rob:
                st.caption(f"Current version: {rob['current_score']:.2f}, its neighbours {rob['current_neighbourhood']:.2f}. "
                           f"Median of the grid: {rob['median_score']:.2f}.")
            st.write("**Save a cell as a new version**")
            pick = {}
            pcols = st.columns(len(sgrid))
            for i, (k, vals) in enumerate(sgrid.items()):
                best_v = plain(rob["best"])[k]
                pick[k] = pcols[i].selectbox(k, vals, index=vals.index(best_v) if best_v in vals else 0, key=f"sw_pick_{k}")
            note = st.text_input("Note", value=f"from sweep ({METRICS[smetric]})", key="sw_note")
            new_params = {**vspec["params"], **pick}
            if st.button("Save as new version", key="sw_save", disabled=new_params == vspec["params"]):
                ref = library.save_version(vname, vspec["base"], new_params, note, parent=vspec["ref"])
                st.success(f"Saved {library.label(ref)}")
            with st.expander("All results"):
                st.dataframe(res.round(2), hide_index=True, width="stretch")

    # ---- walk-forward
    else:
        st.write("Rolls through history: tune on a few years, trade the winning settings on the next year, "
                 "repeat. It shows what re-tuning would really have earned, compared with keeping this "
                 "version unchanged and with buy-and-hold, all on years the tuning never saw.")
        grid = grid_inputs(vspec["base"], vspec["params"], f"wf_{vspec['ref']}")
        metric = st.selectbox("Tune for", list(METRICS), format_func=METRICS.get, key="wf_metric")
        c1, c2 = st.columns(2)
        if hourly:  # under 3 years of data: count in months
            train_years = c1.number_input("Training months", 3, 24, 12, key="wf_train_h") / 12
            test_years = c2.number_input("Test months per step", 1, 12, 3, key="wf_test_h") / 12
        else:
            train_years = c1.number_input("Training years", 1, 10, 4, key="wf_train")
            test_years = c2.number_input("Test years per step", 1, 5, 1, key="wf_test")
        anchored = st.toggle("Anchored (training always starts at the beginning)", value=False)
        n = len(validation.combos(vspec["base"], vspec["params"], grid)) if grid else 0
        if st.button("Run walk-forward", type="primary", width="stretch", disabled=not grid or n == 0):
            bar = st.progress(0.0, "Starting...")
            try:
                prices, fx = get_prices()
                table, summ = validation.walk_forward(cfg, prices, fx, vspec, grid, metric, train_years, test_years,
                                                      anchored, progress=lambda f, t: bar.progress(f, t))
                bar.empty()
                st.session_state["wf"] = (vspec["ref"], table, summ, data_tag)
                parts = []
                parts.append("re-tuning helped" if summ["tuned_cagr_after_tax_pct"] > summ["version_cagr_after_tax_pct"]
                             else "re-tuning did not help")
                parts.append("version beat buy-and-hold" if summ["version_cagr_after_tax_pct"] > summ["buy_hold_cagr_after_tax_pct"]
                             else "version lagged buy-and-hold")
                run = save_artifacts("walkforward", vspec["ref"], {"windows": table},
                                     {"summary": plain(summ), "train_years": round(train_years, 2), "test_years": round(test_years, 2),
                                      "anchored": anchored, "metric": metric, "data": data_tag})
                library.record_validation(vspec["ref"], "walk_forward", run, dict(
                    data=data_tag, period=f"{table['test'].iloc[0][:10]} to {table['test'].iloc[-1][-10:]}",
                    metric="cagr_after_tax_pct", in_sample=round(summ["mean_train_score"], 2),
                    out_of_sample=round(summ["version_cagr_after_tax_pct"], 2),
                    buy_hold=round(summ["buy_hold_cagr_after_tax_pct"], 2), verdict="; ".join(parts),
                    details=f"{summ['windows']} windows, {train_years:g}y train / {test_years:g}y test; "
                            f"re-tuned {summ['tuned_cagr_after_tax_pct']:.2f}%"))
            except Exception as e:
                bar.empty()
                st.error(f"Walk-forward failed: {e}")
        if st.session_state.get("wf") and st.session_state["wf"][0] == vspec["ref"]:
            _, table, summ, tag = st.session_state["wf"]
            if tag.endswith("hourly"):
                st.caption("These results are on hourly candles.")
            if tag.startswith("demo"):
                st.warning("Demo data: synthetic prices, not real results.")
            st.caption(f"Yearly return after tax over {summ['windows']} unseen windows ({summ['test_years']} years)")
            cols = st.columns(3)
            cols[0].metric("Re-tuned each step", f"{summ['tuned_cagr_after_tax_pct']:.1f}%")
            cols[1].metric("This version, unchanged", f"{summ['version_cagr_after_tax_pct']:.1f}%")
            cols[2].metric("Buy-and-hold", f"{summ['buy_hold_cagr_after_tax_pct']:.1f}%")
            st.caption(f"Average training score {summ['mean_train_score']:.2f} vs {summ['mean_tuned_test_score']:.2f} "
                       f"on the following unseen window. The winning settings changed {summ['params_changed']} times.")
            chart = table.set_index("test")[["tuned_return_after_tax_pct", "version_return_after_tax_pct",
                                             "buy_hold_return_after_tax_pct"]]
            chart.columns = ["re-tuned", "this version", "buy-and-hold"]
            st.bar_chart(chart, stack=False, width="stretch")
            st.dataframe(table.round(2), hide_index=True, width="stretch")


