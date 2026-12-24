"""Stock lists a portfolio can choose from (`universe:` in its YAML).

A list is a CSV with IBKR's symbol and the company name. Its name carries the month it was
made, because a portfolio version must keep choosing from the same stocks: when the index
changes, add a new file and a new portfolio version instead of editing an old list.
Companies with two share classes are listed once."""
from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent
# What buy & hold means for a list: one fund on the same index.
FUND = {"name": "iShares Core S&P 500 UCITS ETF (Acc)", "yahoo": "SXR8.DE", "kind": "equity_etf", "venue": "XETRA",
        "ibkr": {"symbol": "SXR8", "exchange": "IBIS2", "currency": "EUR"}}
FUNDS = {"sp500_2026_12": FUND}


@lru_cache
def _rows(name: str) -> tuple[tuple[str, str], ...]:
    path = HERE / f"{name}.csv"
    if name not in FUNDS or not path.exists():
        raise KeyError(f"Unknown stock list {name!r}")
    with open(path, encoding="utf-8", newline="") as f:
        return tuple((r["symbol"], r["name"]) for r in csv.DictReader(f))


def instruments(name: str) -> list[dict]:
    """The list in the same form as `instruments:` in config.yaml."""
    return [{"name": label, "yahoo": symbol.replace(" ", "-"), "kind": "stock", "venue": "US",
             "ibkr": {"symbol": symbol, "exchange": "SMART", "currency": "USD"}} for symbol, label in _rows(name)]
