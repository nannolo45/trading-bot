from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from . import bars, library
from .tax import yearly_tax


def metrics(equity: pd.Series, initial: float) -> dict:
    eq = equity.dropna()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    rets = bars.daily_last(eq).pct_change().dropna()
    dd = eq / eq.cummax() - 1
    return dict(
        final_eur=round(eq.iloc[-1], 2),
        cagr_pct=round(((eq.iloc[-1] / initial) ** (1 / years) - 1) * 100, 2) if years > 0 else np.nan,
        volatility_pct=round(rets.std() * np.sqrt(252) * 100, 2),
        sharpe=round(rets.mean() / rets.std() * np.sqrt(252), 2) if rets.std() > 0 else np.nan,
        max_drawdown_pct=round(dd.min() * 100, 2),
    )


def summarise(results: list[dict], cfg: dict, outdir: Path, data: str = "yahoo",
              record: bool = True) -> pd.DataFrame:
    """Write the report files. With record=True, also log each version's result in the library."""
    outdir.mkdir(parents=True, exist_ok=True)
    initial = cfg["backtest"]["initial_cash_eur"]
    rows, curves = [], {}
    for r in results:
        ref = r["strategy"]
        name = library.label(ref)
        fname = library.file_safe(ref)
        eq = r["equity"]
        years = list(range(eq.index[0].year, eq.index[-1].year + 1))
        tax = yearly_tax(r["lots"], cfg["tax"], years)
        total_tax = tax["tax"].sum() if len(tax) else 0.0
        m = metrics(eq, initial)
        rows.append(dict(strategy=name, ref=ref, **m,
                         round_trips=len(r["lots"]),
                         fees_eur=round(r["fees_eur"], 2),
                         tax_eur=round(total_tax, 2),
                         final_after_tax_eur=round(m["final_eur"] - total_tax, 2)))
        curves[name] = eq
        r["trades"].to_csv(outdir / f"trades_{fname}.csv", index=False)
        r["lots"].to_csv(outdir / f"tax_lots_{fname}.csv", index=False)
        tax.to_csv(outdir / f"tax_by_year_{fname}.csv", index=False)
    summary = pd.DataFrame(rows).set_index("strategy")
    summary.to_csv(outdir / "summary.csv")
    # Log each strategy version's result in strategies/<name>/results.csv
    bh_after = summary.loc["buy_and_hold", "final_after_tax_eur"] if "buy_and_hold" in summary.index else None
    first = min(c.index[0] for c in curves.values()).date()
    last = max(c.index[-1] for c in curves.values()).date()
    for name, row in summary.iterrows():
        if record and row["ref"] != "buy_and_hold":
            library.record_result(row["ref"], outdir.name, dict(
                data=data, period=f"{first} to {last}", instruments=len(cfg["instruments"]),
                **{k: row[k] for k in ["cagr_pct", "max_drawdown_pct", "sharpe", "round_trips",
                                       "fees_eur", "tax_eur", "final_after_tax_eur"]},
                buy_hold_after_tax_eur=bh_after))
    pd.DataFrame(curves).ffill().to_csv(outdir / "equity.csv")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        ax = pd.DataFrame(curves).ffill().plot(figsize=(10, 5), title="Portfolio value (EUR, before tax)")
        ax.set_ylabel("EUR")
        plt.tight_layout()
        plt.savefig(outdir / "equity.png", dpi=120)
        plt.close()
    except ImportError:
        pass
    return summary
