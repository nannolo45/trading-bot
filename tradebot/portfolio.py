"""Portfolio backtests: one shared euro account, position sizing and a cash limit.

Unlike the simple sleeve mode (engine.run_portfolio), all instruments draw on the
same cash, like a real IBKR account:

- Strategies still say "in" or "out" per instrument. A portfolio version combines
  one or more strategy versions and decides *how much* to hold.
- Sizing: equal_weight (default), fixed_amount, or inverse_volatility.
- Limits: share of the account invested, size per position, number of positions,
  and a cash floor. When more instruments signal than there are slots, held
  positions keep their place and the rest are ranked by trailing return.
- Fee-aware: buys or top-ups smaller than `min_trade_eur` are skipped, and held
  positions are only resized when they drift more than `rebalance_band_pct`.
- Tax lots are first-in, first-out, as German law requires within one account.

A portfolio can also be a *monthly switch* (`rotation:`): instead of asking strategies, it
holds only the instrument with the best return over the last `lookback` candles and
chooses again at each month end. It brings its own `instruments:`, used in place of the
main list in config.yaml (backtest, paper bot and tracking alike).

With `universe:` (a list in tradebot/universes/) the switch *ranks* hundreds of stocks instead:
each month end it scores them all, buys the best `hold`, and keeps a stock until it leaves the
best `keep`. A `market:` rule sells everything while an index is below its average.

Portfolio versions live in portfolios/<name>/vNNN.yaml, like strategy versions.
`plan_orders` is shared with the paper bot, so paper trading follows the same rules.
"""
from __future__ import annotations

import copy
import math
import os
import re
import shutil
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .config import read_yaml
from . import bars, library, universes
from .data import load_all
from .engine import BENCHMARK, run
from .risk import RiskManager
from .costs import affordable_shares, commission, fill_price, fx_fee_usd
from .recipe import set_market
from .strategies import signal_for

ROOT = Path("portfolios")
PREFIX = "portfolio:"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,48}$")
SIZING_METHODS = ["equal_weight", "fixed_amount", "inverse_volatility"]
COMBINE = ["any", "all", "majority"]
KEEP = 0.5            # a ranked portfolio's signal for "keep it if held, but don't buy it"

DEFAULTS = {
    "strategies": [],
    "combine": "any",                      # how several strategies' signals are combined
    "sizing": {"method": "equal_weight", "fixed_eur": 2000.0, "vol_lookback": 60},
    "limits": {
        "max_invested_pct": 90.0,          # cash limit: at most this share of the account invested
        "max_position_pct": 35.0,          # at most this share in one position
        "max_positions": 0,                # 0 = no limit
        "min_cash_eur": 0.0,               # never let cash fall below this
    },
    "trading": {"min_trade_eur": 300.0, "rebalance_band_pct": 20.0,
                "max_new_per_day": 0},     # new positions per day, 0 = no limit
    "ranking": {"lookback": 126},          # trailing return used when slots are scarce
    "risk": {},                            # see tradebot/risk.py
    "rotation": {},                        # {lookback: 126} = hold only the strongest, chosen monthly
    "instruments": [],                     # its own instrument list; empty = the one in config.yaml
    "universe": "",                        # or a stock list from tradebot/universes/ to rank
}


# ----------------------------------------------------------------- versions --
def is_ref(ref: str) -> bool:
    return str(ref).startswith(PREFIX)


def _bare(ref: str) -> str:
    return ref[len(PREFIX):] if is_ref(ref) else ref


def names() -> list[str]:
    if not ROOT.exists():
        return []
    return sorted(p.name for p in ROOT.iterdir() if p.is_dir() and any(p.glob("v*.yaml")))


def versions(name: str) -> list[int]:
    return sorted(int(p.stem[1:]) for p in (ROOT / name).glob("v[0-9][0-9][0-9].yaml"))


def all_refs() -> list[str]:
    return [f"{PREFIX}{n}/v{v:03d}" for n in names() for v in versions(n)]


def resolve(ref: str) -> str:
    bare = _bare(ref)
    if "/" not in bare:
        vs = versions(bare)
        if not vs:
            raise KeyError(f"Unknown portfolio {bare!r}")
        bare = f"{bare}/v{vs[-1]:03d}"
    return PREFIX + bare


def with_defaults(spec: dict) -> dict:
    out = copy.deepcopy(DEFAULTS)
    for k, v in spec.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def load(ref: str) -> dict:
    ref = resolve(ref)
    name, v = _bare(ref).split("/")
    path = ROOT / name / f"{v}.yaml"
    if not path.exists():
        raise KeyError(f"Unknown portfolio version {ref!r}")
    spec = with_defaults(read_yaml(path))
    spec.update(ref=ref, kind="portfolio")
    spec["strategy_specs"] = [library.load(s) for s in spec["strategies"]]
    if not spec["strategy_specs"] and not spec["rotation"]:
        raise ValueError(f"{ref}: no strategies")
    return spec


def save_version(name: str, settings: dict, notes: str = "", parent: str | None = None) -> str:
    """Write the next version of portfolio `name`. `settings` holds strategies, sizing, limits..."""
    if not NAME_RE.match(name):
        raise ValueError("Use lowercase letters, digits, - and _ (max 49 characters).")
    if not settings.get("strategies") and not settings.get("rotation"):
        raise ValueError("Pick at least one strategy version.")
    for s in settings["strategies"]:
        library.load(s)  # fails early on unknown versions
    (ROOT / name).mkdir(parents=True, exist_ok=True)
    v = (versions(name) or [0])[-1] + 1
    keep = {k: settings[k] for k in DEFAULTS if k in settings}
    data = dict(name=name, version=v, parent=parent, created=datetime.now().strftime("%Y-%m-%d %H:%M"),
                notes=notes, **keep)
    (ROOT / name / f"v{v:03d}.yaml").write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                                                encoding="utf-8")
    return f"{PREFIX}{name}/v{v:03d}"


def install_presets(presets: Path = Path("presets")) -> list[str]:
    """Copy strategies and portfolios that came with a new version into the user's folders.

    On the NAS those folders are mounted over the image's own, so new ones wouldn't show up
    after an update. The image keeps a copy in presets/. Existing folders are never touched."""
    added = []
    for root in (library.ROOT, ROOT):
        for src in sorted((presets / root.name).glob("*/")):
            dest = root / src.name
            if dest.exists():
                continue
            tmp = root / f".{src.name}.{os.getpid()}.tmp"
            try:
                shutil.copytree(src, tmp)
                tmp.rename(dest)            # appears complete, also for the other container
                added.append(str(dest))
            except OSError as e:
                shutil.rmtree(tmp, ignore_errors=True)
                print(f"Could not add {dest}: {e}")
    return added


# -------------------------------------------------------------- instruments --
def config_for(cfg: dict, spec: dict) -> dict:
    """The settings a version runs with: its own instrument list, if it has one."""
    if spec.get("kind") != "portfolio":
        return cfg
    if spec.get("universe"):
        market = market_ticker(spec)
        return {**cfg, "instruments": universes.instruments(spec["universe"]), "universe": spec["universe"],
                "also_load": [market] if market else []}
    return {**cfg, "instruments": spec["instruments"]} if spec.get("instruments") else cfg


def market_ticker(spec: dict) -> str | None:
    """The index a ranked portfolio's market rule watches (a price series, never traded)."""
    return ((spec.get("rotation") or {}).get("market") or {}).get("yahoo")


def paper_config(cfg: dict) -> dict:
    """The settings the paper bot runs with, for the version it is set to trade."""
    return config_for(cfg, load_any(cfg["ibkr"]["strategy"]))


def run_with_benchmark(cfg: dict, specs: list[dict], demo: bool = False, refresh: bool = False) -> list[dict]:
    """Backtest versions next to buy & hold. Buy & hold covers the instruments the versions
    trade when they all share one list, otherwise the main list. For a list of hundreds of
    stocks it is a fund on the same index."""
    cfgs = [config_for(cfg, s) for s in specs]
    lists = {tuple(i["yahoo"] for i in c["instruments"]): c for c in cfgs}
    bench = next(iter(lists.values())) if len(lists) == 1 else cfg
    if bench.get("universe"):
        bench = {**cfg, "instruments": [universes.FUNDS[bench["universe"]]]}
    prices, fx = {}, None
    for c in {id(c): c for c in [*lists.values(), bench]}.values():
        more, rate = load_all(c, demo=demo, refresh=refresh)
        prices.update(more)
        fx = rate if fx is None else fx
    set_market(prices)
    return [run(c, prices, fx, s) for c, s in zip([*cfgs, bench], [*specs, BENCHMARK])]


# ------------------------------------------------------------------ signals --
def strongest_signal(frames: list[pd.DataFrame], lookback: int) -> list[pd.Series]:
    """1 for the instrument with the best return over `lookback` candles, chosen at each month
    end and held for the next month, 0 for the others. Not yet shifted."""
    close = pd.concat([f["Close"] for f in frames], axis=1, keys=range(len(frames))).sort_index().ffill()
    past = close.pct_change(int(lookback), fill_method=None)[bars.month_ends(close.index)].dropna(how="all")
    choice = past.idxmax(axis=1).reindex(close.index).ffill()
    return [(choice == k).astype(float).reindex(f.index) for k, f in enumerate(frames)]


def steady_scores(close: pd.DataFrame, lookback: int) -> pd.DataFrame:
    """How steadily each stock rose: its gain over `lookback` candles divided by the distance its
    price walked to get there. 1 = straight up, 0 = went nowhere. Empty for stocks without a
    price in the last 5 candles, or with a jump of over 80% in a day (a data error)."""
    filled = close.ffill()
    moves = filled.pct_change(fill_method=None).abs()
    score = np.log(filled / filled.shift(lookback)) / moves.rolling(lookback).sum()
    return score.where(close.ffill(limit=5).notna() & (moves.rolling(lookback).max() <= 0.8))


def ranked_signal(frames: list[pd.DataFrame], rule: dict, market: pd.DataFrame | None) -> list[pd.Series]:
    """Which stocks to buy or keep, decided at each month end. Not yet shifted.

    Above 1 = buy (the best `hold`, the strongest highest), KEEP = don't buy, but keep it if
    held (the best `keep`), 0 = sell."""
    hold, keep = int(rule["hold"]), int(rule["keep"])
    close = pd.concat([f["Close"] for f in frames], axis=1, keys=range(len(frames))).sort_index()
    ends = bars.month_ends(close.index)
    rank = steady_scores(close, int(rule["lookback"]))[ends].rank(axis=1, ascending=False, method="first")
    sig = (2 - (rank - 1) / hold).where(rank <= hold, (rank <= keep) * KEEP)
    if rule.get("market"):
        if market is None:
            raise ValueError(f"No prices for {rule['market']['yahoo']}, needed for the market rule.")
        index = market["Close"]
        up = index > index.rolling(int(rule["market"]["average"])).mean()
        sig[~up.reindex(sig.index, method="ffill", fill_value=False)] = 0.0
    sig = sig.reindex(close.index).ffill().fillna(0.0)
    return [sig[k].reindex(f.index) for k, f in enumerate(frames)]


def signals(spec: dict, frames: list[pd.DataFrame], market: pd.DataFrame | None = None) -> list[pd.Series]:
    """1/0 per candle for each instrument (not yet shifted). A ranked portfolio also uses the
    values explained in ranked_signal, and needs the prices of its market_ticker."""
    if spec.get("universe"):
        return ranked_signal(frames, spec["rotation"], market)
    if spec.get("rotation"):
        return strongest_signal(frames, spec["rotation"]["lookback"])
    return [combined_signal(spec, df) for df in frames]


def combined_signal(spec: dict, df: pd.DataFrame) -> pd.Series:
    """1/0 per day from the portfolio's strategies (not yet shifted)."""
    sigs = pd.concat([signal_for(s["base"], df, s["params"]) for s in spec["strategy_specs"]], axis=1)
    how = spec.get("combine", "any")
    if how == "all":
        return (sigs.min(axis=1) > 0).astype(float)
    if how == "majority":
        return (sigs.mean(axis=1) > 0.5).astype(float)
    return (sigs.max(axis=1) > 0).astype(float)


def instrument_inputs(spec: dict, df: pd.DataFrame, signal: pd.Series) -> pd.DataFrame:
    """Per-candle inputs for one instrument, known at the *next* open: want, score, vol.
    `signal` is its entry from signals()."""
    close = df["Close"]
    out = pd.DataFrame(index=df.index)
    out["want"] = signal.shift(1).fillna(0.0)
    lb = int(spec["ranking"]["lookback"])
    out["score"] = out["want"] if spec.get("universe") else (close / close.shift(lb) - 1).shift(1)
    vl = int(spec["sizing"].get("vol_lookback", 60))
    out["vol"] = (close.pct_change().rolling(vl).std() * math.sqrt(bars.per_year(df.index))).shift(1)
    return out


# ------------------------------------------------------------------ sizing --
def target_values(spec: dict, want, score, vol, held, equity_eur: float) -> np.ndarray:
    """Target position value in EUR per instrument."""
    n = len(want)
    lim = spec["limits"]
    active = [i for i in range(n) if want[i] > (0 if held[i] else KEEP)]
    mp = int(lim.get("max_positions") or 0)
    if mp and len(active) > mp:
        def rank(i):
            s = score[i]
            return (0 if held[i] else 1, -(s if np.isfinite(s) else -1e9))
        active = sorted(active, key=rank)[:mp]
    out = np.zeros(n)
    if not active or equity_eur <= 0:
        return out
    budget = min(equity_eur * lim["max_invested_pct"] / 100, equity_eur - lim.get("min_cash_eur", 0.0))
    budget = max(budget, 0.0)
    cap = equity_eur * lim["max_position_pct"] / 100
    method = spec["sizing"]["method"]
    if method == "fixed_amount":
        vals = np.full(len(active), float(spec["sizing"]["fixed_eur"]))
        if vals.sum() > budget:
            vals *= budget / vals.sum()
    elif method == "inverse_volatility":
        v = np.array([vol[i] if np.isfinite(vol[i]) and vol[i] > 0 else np.nan for i in active])
        v = np.where(np.isnan(v), np.nanmedian(v) if np.isfinite(v).any() else 1.0, v)
        w = (1 / v) / (1 / v).sum()
        vals = budget * w
    else:  # equal_weight
        vals = np.full(len(active), budget / len(active))
    out[active] = np.minimum(vals, cap)
    return out


def plan_orders(spec: dict, costs: dict, venues: list[str], want, score, vol, shares, px_ccy, rate,
                tradable, cash_eur: float, blocked_buys=False) -> dict[int, int]:
    """Orders (instrument index -> share delta) for one trading morning.

    Sells first, then buys within the cash that is left. Used by the backtest and by
    the paper bot, so both follow the same rules. `blocked_buys` is True (no buys at
    all, e.g. kill switch) or a set of instrument indices that may not be bought."""
    n = len(want)
    px_eur = np.array([px_ccy[i] / rate[i] for i in range(n)])
    value = np.array([shares[i] * px_eur[i] for i in range(n)])
    equity = cash_eur + value.sum()
    held = [shares[i] > 0 for i in range(n)]
    target = target_values(spec, want, score, vol, held, equity)
    band = spec["trading"]["rebalance_band_pct"] / 100
    min_trade = spec["trading"]["min_trade_eur"]
    orders: dict[int, int] = {}
    cash = cash_eur
    invest_cap = equity * spec["limits"]["max_invested_pct"] / 100
    # Prices drifting up can push the account past its cash limit; more than 5 points
    # over it, trim every position back to target regardless of the band.
    over_limit = value.sum() > invest_cap + 0.05 * equity
    invested = value.sum()
    for i in range(n):  # sells
        if not tradable[i] or shares[i] == 0:
            continue
        if target[i] == 0:
            orders[i] = -int(shares[i])
        elif over_limit and value[i] > target[i] and value[i] - target[i] >= px_eur[i]:
            orders[i] = int(target[i] // px_eur[i]) - int(shares[i])
        elif (spec.get("risk") or {}).get("hard_position_cap") and \
                shares[i] > int(equity * spec["limits"]["max_position_pct"] / 100 // px_eur[i]):
            # hard cap: trim as soon as the position holds more whole shares than fit
            # under the cap (it used to wait until it was a full share over, which let
            # an expensive share sit a couple of points above the limit)
            orders[i] = int(target[i] // px_eur[i]) - int(shares[i])
        elif value[i] > target[i] * (1 + band) and value[i] - target[i] >= min_trade:
            keep = int(target[i] // px_eur[i])
            if keep < shares[i]:
                orders[i] = keep - int(shares[i])
        if orders.get(i):
            cash += -orders[i] * px_eur[i] * 0.995  # rough net of costs; exact fills come later
            invested += orders[i] * px_eur[i]
        else:
            orders.pop(i, None)
    if blocked_buys is True:
        return orders
    blocked = set(blocked_buys or ())
    order = sorted(range(n), key=lambda i: -(score[i] if np.isfinite(score[i]) else -1e9))
    new_left = int(spec["trading"].get("max_new_per_day") or 0) or n
    for i in order:  # buys
        if not tradable[i] or target[i] <= 0 or orders.get(i, 0) < 0 or i in blocked:
            continue
        gap = target[i] - value[i]
        if shares[i] > 0 and value[i] >= target[i] * (1 - band):
            continue
        if gap < min_trade:
            continue
        spendable = min(gap, cash - spec["limits"].get("min_cash_eur", 0.0), invest_cap - invested)
        if spendable < min_trade or (shares[i] == 0 and new_left == 0):
            continue
        n_sh = affordable_shares(spendable * rate[i], px_ccy[i] * (1 + costs["slippage_bps"] / 10_000),
                                 venues[i], costs)
        if n_sh <= 0 or n_sh * px_eur[i] < min_trade:
            continue
        orders[i] = n_sh
        new_left -= shares[i] == 0
        cash -= n_sh * px_eur[i] * 1.005
        invested += n_sh * px_eur[i]
    return orders


# --------------------------------------------------------------- backtest --
def run_book(cfg: dict, prices: dict, fx: pd.Series | None, spec: dict, start=None, end=None) -> dict:
    """Backtest a portfolio version. Same output shape as engine.run_portfolio."""
    insts = config_for(cfg, spec)["instruments"]
    if spec.get("universe"):                       # a few of the hundreds may have no prices
        insts = [i for i in insts if i["yahoo"] in prices]
    costs = cfg["costs"]
    n = len(insts)
    venues = [i["venue"] for i in insts]
    frames = []
    for inst in insts:
        df = prices[inst["yahoo"]]
        if end is not None:
            df = df.loc[:bars.window_end(end)]
        frames.append(df)
    inputs = [instrument_inputs(spec, df, s) for df, s in zip(frames, signals(spec, frames, prices.get(market_ticker(spec))))]
    dates = sorted(set().union(*[f.index for f in frames]))
    dates = pd.DatetimeIndex(dates)
    if start is not None:
        dates = dates[dates >= pd.Timestamp(start)]

    def col(frame, name, fill):
        s = frame[name].reindex(dates)
        return s.ffill().to_numpy() if fill else s.to_numpy()

    opens = np.column_stack([col(f, "Open", False) for f in frames])
    closes = np.column_stack([col(f, "Close", True) for f in frames])
    want = np.column_stack([col(x, "want", True) for x in inputs])
    score = np.column_stack([col(x, "score", True) for x in inputs])
    vol = np.column_stack([col(x, "vol", True) for x in inputs])
    if fx is not None:
        fxa = fx.reindex(dates).ffill().bfill().to_numpy()
    rate = np.column_stack([fxa if v == "US" else np.ones(len(dates)) for v in venues])

    cash = float(cfg["backtest"]["initial_cash_eur"])
    shares = np.zeros(n, dtype=int)
    lots = [deque() for _ in range(n)]  # [buy_date, shares, cost_per_share_eur]
    trades, realised = [], []
    fees_total = 0.0
    equity = np.empty(len(dates))
    values = np.zeros((len(dates), n))
    risk = RiskManager(spec, dates, frames)

    def execute(t, i, delta, raw_px, reason):
        nonlocal cash, fees_total
        inst = insts[i]
        is_usd = venues[i] == "US"
        side = "BUY" if delta > 0 else "SELL"
        qty = abs(int(delta))
        px = fill_price(raw_px, side, costs)
        fee = commission(venues[i], qty, px, costs)
        fx_fee = fx_fee_usd(qty * px, costs) if is_usd else 0.0
        r = rate[t, i]
        if side == "BUY":
            cost_eur = (qty * px + fee + fx_fee) / r
            if cost_eur > cash + 1e-9:  # not enough cash after all: shrink
                qty = affordable_shares(cash * r, px, venues[i], costs)
                if qty <= 0:
                    return
                fee = commission(venues[i], qty, px, costs)
                fx_fee = fx_fee_usd(qty * px, costs) if is_usd else 0.0
                cost_eur = (qty * px + fee + fx_fee) / r
            cash -= cost_eur
            risk.on_buy(i, shares[i], qty, px)
            shares[i] += qty
            lots[i].append([dates[t], qty, cost_eur / qty])
            flow = -cost_eur
        else:
            proceeds = (qty * px - fee - fx_fee) / r
            cash += proceeds
            shares[i] -= qty
            per_share = proceeds / qty
            left = qty
            while left > 0:  # FIFO
                lot = lots[i][0]
                take = min(left, lot[1])
                realised.append(dict(instrument=inst["name"], kind=inst["kind"], buy_date=lot[0],
                                     sell_date=dates[t], shares=take, cost_eur=round(take * lot[2], 2),
                                     proceeds_eur=round(take * per_share, 2),
                                     gain_eur=round(take * (per_share - lot[2]), 2)))
                lot[1] -= take
                left -= take
                if lot[1] == 0:
                    lots[i].popleft()
            flow = proceeds
        fees_total += (fee + fx_fee) / r
        trades.append(dict(date=dates[t], instrument=inst["name"], side=side, shares=qty, price=round(px, 4),
                           currency="USD" if is_usd else "EUR", fees=round(fee + fx_fee, 2),
                           eurusd=round(r, 5) if is_usd else None, cash_flow_eur=round(flow, 2), reason=reason))

    for t in range(len(dates)):
        tradable = ~np.isnan(opens[t])
        px_now = np.where(tradable, opens[t], closes[t - 1] if t else opens[t])
        # risk controls first: stops and the kill switch (tradebot/risk.py)
        stops, block_all, flatten = risk.start_of_day(t, dates, equity, want[t], shares, opens, tradable)
        for i, px, reason in stops:
            execute(t, i, -int(shares[i]), px, reason)
        if flatten:
            for i in range(n):
                if shares[i] > 0 and tradable[i]:
                    execute(t, i, -int(shares[i]), opens[t, i], "kill switch")
        blocked = True if block_all else risk.blocked
        orders = plan_orders(spec, costs, venues, want[t], score[t], vol[t], shares,
                             np.nan_to_num(px_now, nan=0.0), rate[t], tradable, cash, blocked_buys=blocked)
        for i in sorted(orders, key=lambda k: orders[k]):  # sells (negative) first
            if tradable[i] and orders[i] != 0:
                execute(t, i, orders[i], opens[t, i], "signal" if orders[i] > 0 or want[t, i] == 0 else "rebalance")
        values[t] = shares * np.nan_to_num(closes[t]) / rate[t]
        equity[t] = cash + values[t].sum()
        risk.on_close(t, closes, shares)

    if cfg["backtest"].get("close_at_end", True) and len(dates):
        t = len(dates) - 1
        for i in range(n):
            if shares[i] > 0:
                execute(t, i, -int(shares[i]), closes[t, i], "close_at_end")
        values[t] = 0
        equity[t] = cash

    eq = pd.Series(equity, index=dates)
    return dict(
        strategy=spec["ref"], equity=eq,
        sleeves=pd.DataFrame(values, index=dates, columns=[i["name"] for i in insts]),
        exposure=pd.Series(values.sum(axis=1), index=dates) / eq.replace(0, np.nan),
        trades=pd.DataFrame(trades), lots=pd.DataFrame(realised), fees_eur=fees_total,
        risk_events=pd.DataFrame([{**e, "instrument": insts[e["instrument"]]["name"]
                                   if isinstance(e["instrument"], int) else e["instrument"]} for e in risk.events]),
    )


def load_any(ref: str) -> dict:
    """Load a strategy version ('sma_crossover/v002') or a portfolio ('portfolio:core/v001')."""
    return load(ref) if is_ref(ref) else library.load(ref)


def every_ref() -> list[str]:
    """All strategy versions, then all portfolio versions."""
    return library.all_refs() + all_refs()
