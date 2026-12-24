#!/usr/bin/env python3
"""Run the backtest for each strategy plus buy-and-hold and write reports.

    python backtest.py              # real data from Yahoo Finance
    python backtest.py --demo       # synthetic data, works offline
    python backtest.py --candles 1h # hourly candles, almost 3 years
"""
import argparse
from pathlib import Path

import pandas as pd

from tradebot import bars, library, portfolio
from tradebot.config import load_config
from tradebot.data import load_all
from tradebot.engine import BENCHMARK, run
from tradebot.report import summarise


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--demo", action="store_true", help="use synthetic prices (no internet needed)")
    ap.add_argument("--candles", choices=list(bars.NAMES), default=bars.DAILY,
                    help="candle size; on 1h, strategy settings count hours instead of days")
    ap.add_argument("--refresh", action="store_true", help="re-download data instead of using the cache")
    ap.add_argument("--strategies", nargs="*",
                    help="strategy versions like sma_crossover/v002, names (latest version) or "
                         "portfolios like portfolio:core; default: active_strategies in config. "
                         "'all' = latest of every strategy")
    ap.add_argument("--list", action="store_true", help="list the strategy library and exit")
    ap.add_argument("--out", default="reports")
    args = ap.parse_args()

    if args.list:
        for ref in library.all_refs():
            spec = library.load(ref)
            print(f"{ref:<32} {library.plain_params(spec['params'])}  {spec.get('notes', '')}")
        for ref in portfolio.all_refs():
            spec = portfolio.load(ref)
            print(f"{ref:<32} {spec['strategies']} {spec['sizing']['method']}  {spec.get('notes', '')}")
        return
    cfg = load_config(args.config)
    cfg["backtest"]["candles"] = args.candles
    refs = args.strategies or cfg.get("active_strategies") or library.latest_refs()
    if refs == ["all"]:
        refs = library.latest_refs()
    specs = [portfolio.load_any(r) for r in refs] + [BENCHMARK]
    prices, fx = load_all(cfg, demo=args.demo, refresh=args.refresh)
    results = [run(cfg, prices, fx, s) for s in specs]
    summary = summarise(results, cfg, Path(args.out), data=bars.data_tag(cfg, args.demo))

    pd.set_option("display.width", 200)
    print(("DEMO DATA (synthetic, not real prices)\n" if args.demo else "") + summary.to_string())
    print(f"\nReports written to {args.out}/ (summary, equity curve, trades, tax lots, tax by year)")


if __name__ == "__main__":
    main()
