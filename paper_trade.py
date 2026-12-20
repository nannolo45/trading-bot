#!/usr/bin/env python3
"""Compute today's target positions and (optionally) send them to an IBKR paper account.

    python paper_trade.py             # dry run: prints the orders
    python paper_trade.py --execute   # sends market orders to the paper account
"""
import argparse

from tradebot.config import load_config
from tradebot.ibkr import run_paper

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    run_paper(load_config(args.config), execute=args.execute)
