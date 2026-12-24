"""Out-of-sample checks: train/test split, parameter sweeps and walk-forward analysis.

The idea: settings that only look good on the data they were tuned on are probably
luck. These tools measure a strategy on data it was *not* tuned on, and show how
results change for nearby settings.

All scores are after IBKR costs and German tax, with positions closed at the end of
each window so every window is taxed in full.
"""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd

from . import bars
from .engine import BENCHMARK, run
from .strategies import valid
from .tax import yearly_tax

METRICS = {
    "cagr_after_tax_pct": "Yearly return after tax (%)",
    "sharpe": "Sharpe ratio (return per unit of risk)",
    "cagr_pct": "Yearly return before tax (%)",
}
MAX_COMBOS = 400


def evaluate(cfg: dict, prices: dict, fx, spec: dict, start=None, end=None) -> dict:
    """Run one backtest in a window and return its key numbers."""
    r = run(cfg, prices, fx, spec, start, end)
    eq = r["equity"].dropna()
    if start is not None:
        eq = eq.loc[pd.Timestamp(start):]
    initial = cfg["backtest"]["initial_cash_eur"]
    years = max((eq.index[-1] - eq.index[0]).days / 365.25, 1 / 365.25)
    tax = yearly_tax(r["lots"], cfg["tax"])["tax"].sum() if len(r["lots"]) else 0.0
    after = eq.iloc[-1] - tax
    rets = bars.daily_last(eq).pct_change().dropna()
    return dict(
        start=eq.index[0].date(), end=eq.index[-1].date(),
        cagr_pct=((eq.iloc[-1] / initial) ** (1 / years) - 1) * 100,
        cagr_after_tax_pct=((max(after, 0.01) / initial) ** (1 / years) - 1) * 100,
        return_after_tax_pct=(after / initial - 1) * 100,
        sharpe=rets.mean() / rets.std() * math.sqrt(252) if rets.std() > 0 else 0.0,
        max_drawdown_pct=(eq / eq.cummax() - 1).min() * 100,
        round_trips=len(r["lots"]), fees_eur=r["fees_eur"], tax_eur=tax,
    )


# ------------------------------------------------------------ train / test --
def train_test(cfg, prices, fx, specs: list[dict], split, start=None, end=None) -> pd.DataFrame:
    """Each strategy on the training period (before `split`) and the test period (after)."""
    rows = []
    for spec in specs + [BENCHMARK]:
        tr = evaluate(cfg, prices, fx, spec, start, pd.Timestamp(split) - pd.Timedelta(days=1))
        te = evaluate(cfg, prices, fx, spec, split, end)
        rows.append(dict(strategy=spec["ref"],
                         **{f"train_{k}": v for k, v in tr.items() if k not in ("start", "end")},
                         **{f"test_{k}": v for k, v in te.items() if k not in ("start", "end")},
                         train_period=f"{tr['start']} to {tr['end']}",
                         test_period=f"{te['start']} to {te['end']}"))
    df = pd.DataFrame(rows).set_index("strategy")
    df["drop_in_cagr_after_tax"] = df["test_cagr_after_tax_pct"] - df["train_cagr_after_tax_pct"]
    return df


# ------------------------------------------------------------------ sweeps --
def combos(base: str, fixed: dict, grid: dict[str, list]) -> list[dict]:
    keys = list(grid)
    out = []
    for values in itertools.product(*(grid[k] for k in keys)):
        p = {**fixed, **dict(zip(keys, values))}
        if valid(base, p):
            out.append(p)
    if len(out) > MAX_COMBOS:
        raise ValueError(f"{len(out)} combinations; keep it under {MAX_COMBOS}.")
    return out


def sweep(cfg, prices, fx, spec: dict, grid: dict[str, list], start=None, end=None) -> pd.DataFrame:
    """Backtest every combination of the values in `grid` (other settings stay as in `spec`)."""
    rows = []
    for p in combos(spec["base"], spec["params"], grid):
        trial = dict(ref=spec["ref"], base=spec["base"], params=p)
        rows.append({**{k: p[k] for k in grid}, **evaluate(cfg, prices, fx, trial, start, end)})
    return pd.DataFrame(rows)


def robustness(results: pd.DataFrame, grid: dict[str, list], metric: str, current: dict,
               benchmark_score: float | None = None) -> dict:
    """How good is the best cell, and how good are its neighbours?

    A robust strategy has a broad area of good results, so the average of a cell's
    neighbours (one step away in each setting) is close to the cell itself.
    """
    keys = list(grid)
    idx = {k: {v: i for i, v in enumerate(grid[k])} for k in keys}
    table = {tuple(idx[k][r[k]] for k in keys): r[metric] for _, r in results.iterrows()}

    def neighbourhood(pos):
        vals = [table[q] for q in itertools.product(*[(p - 1, p, p + 1) for p in pos]) if q in table]
        return float(np.mean(vals)) if vals else float("nan")

    best = results.loc[results[metric].idxmax()]
    best_pos = tuple(idx[k][best[k]] for k in keys)
    cur_pos = tuple(idx[k].get(current.get(k)) for k in keys)
    out = dict(
        best={k: best[k] for k in keys}, best_score=float(best[metric]),
        best_neighbourhood=neighbourhood(best_pos),
        median_score=float(results[metric].median()),
        share_positive=float((results[metric] > 0).mean()),
    )
    if None not in cur_pos and cur_pos in table:
        out.update(current_score=float(table[cur_pos]), current_neighbourhood=neighbourhood(cur_pos))
    if benchmark_score is not None:
        out["share_beating_buy_hold"] = float((results[metric] > benchmark_score).mean())
    return out


# ------------------------------------------------------------ walk-forward --
def folds(first: pd.Timestamp, last: pd.Timestamp, train_years: float, test_years: float,
          anchored: bool = False) -> list[tuple]:
    """(train_start, train_end, test_start, test_end) windows rolling through the data."""
    out = []
    test_start = first + pd.DateOffset(months=round(train_years * 12))
    while test_start < last - pd.Timedelta(days=60):
        test_end = min(test_start + pd.DateOffset(months=round(test_years * 12)) - pd.Timedelta(days=1), last)
        train_start = first if anchored else test_start - pd.DateOffset(months=round(train_years * 12))
        out.append((train_start, test_start - pd.Timedelta(days=1), test_start, test_end))
        test_start = test_end + pd.Timedelta(days=1)
    return out


def walk_forward(cfg, prices, fx, spec: dict, grid: dict[str, list], metric: str,
                 train_years: float = 4, test_years: float = 1, anchored: bool = False,
                 progress=None) -> tuple[pd.DataFrame, dict]:
    """Re-tune on each training window, then trade the winner on the following window.

    Compares three things on the same unseen windows: the re-tuned strategy, the
    saved version unchanged, and buy-and-hold.
    """
    first = max(df.index[0] for df in prices.values())
    last = min(df.index[-1] for df in prices.values())
    if cfg["backtest"].get("start"):
        first = max(first, pd.Timestamp(cfg["backtest"]["start"]))
    first, last = first.normalize(), last.normalize()   # windows are whole days
    windows = folds(first, last, train_years, test_years, anchored)
    if not windows:
        raise ValueError("Not enough data for one training plus one test window.")
    rows = []
    for n, (tr_s, tr_e, te_s, te_e) in enumerate(windows, 1):
        if progress:
            progress(n / len(windows), f"Window {n} of {len(windows)}")
        res = sweep(cfg, prices, fx, spec, grid, tr_s, tr_e)
        best = res.loc[res[metric].idxmax()]
        tuned = dict(ref=spec["ref"], base=spec["base"], params={**spec["params"], **{k: best[k] for k in grid}})
        t = evaluate(cfg, prices, fx, tuned, te_s, te_e)
        f = evaluate(cfg, prices, fx, spec, te_s, te_e)
        b = evaluate(cfg, prices, fx, BENCHMARK, te_s, te_e)
        rows.append(dict(
            train=f"{tr_s.date()} to {tr_e.date()}", test=f"{te_s.date()} to {te_e.date()}",
            chosen=", ".join(f"{k}={best[k]}" for k in grid),
            train_score=best[metric],
            tuned_test_score=t[metric], version_test_score=f[metric], buy_hold_test_score=b[metric],
            tuned_return_after_tax_pct=t["return_after_tax_pct"],
            version_return_after_tax_pct=f["return_after_tax_pct"],
            buy_hold_return_after_tax_pct=b["return_after_tax_pct"],
        ))
    table = pd.DataFrame(rows)
    years = sum((pd.Timestamp(r[3]) - pd.Timestamp(r[2])).days for r in windows) / 365.25

    def chained(col):  # compound the window returns into one yearly figure
        growth = float(np.prod(1 + table[col] / 100))
        return (growth ** (1 / years) - 1) * 100 if years > 0 else float("nan")

    summary = dict(
        windows=len(windows), test_years=round(years, 1),
        tuned_cagr_after_tax_pct=chained("tuned_return_after_tax_pct"),
        version_cagr_after_tax_pct=chained("version_return_after_tax_pct"),
        buy_hold_cagr_after_tax_pct=chained("buy_hold_return_after_tax_pct"),
        mean_train_score=float(table["train_score"].mean()),
        mean_tuned_test_score=float(table["tuned_test_score"].mean()),
        params_changed=int(table["chosen"].nunique()),
    )
    return table, summary
