"""Rule recipes: strategies written as data instead of Python.

A recipe names some indicators, then says when to be in the market. The lab and AI
agents write recipes; no code runs, so a recipe can only read past prices.

    params:                      # numbers the rules refer to; sweeps change these
      rsi_len: 3
      trend_len: 150
      buy_below: 15
    indicators:
      rsi: {fn: rsi, period: rsi_len}
      trend: {fn: sma, period: trend_len}
      market: {fn: sma, period: 200, instrument: SXR8.DE}   # another instrument (cross-asset)
      market_close: {fn: close, instrument: SXR8.DE}
    entry: {all: ["close > trend", "rsi < buy_below", "market_close > market"]}
    exit:  {any: ["rsi > 65"]}
    max_hold_days: 10            # optional exits, checked at each close
    stop_loss_pct: 8
    take_profit_pct: 0
    rebalance: daily             # or monthly: only change at month ends

Instead of entry/exit, `when: {all: [...]}` keeps the position on exactly while the
conditions hold.

Conditions are small expressions: indicator and param names, open/high/low/close,
numbers, + - * /, < <= > >= == !=, and/or/not, and the functions crosses_above(a, b),
crosses_below(a, b), prev(x, n), rising(x, n), falling(x, n), abs(x), min(a, b), max(a, b).

Like every strategy, the result for day t uses data up to day t's close and is
traded at day t+1's open.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import operator
from typing import Callable

import numpy as np
import pandas as pd

from . import bars

# ------------------------------------------------------------ market context --
# Other instruments a recipe may refer to ({yahoo ticker: OHLC frame}). Filled by
# data.load_all and by the paper bot after it downloads its bars.
_MARKET: dict[str, pd.DataFrame] = {}


def set_market(prices: dict[str, pd.DataFrame]) -> None:
    _MARKET.clear()
    _MARKET.update(prices)


def market_tickers() -> list[str]:
    return sorted(_MARKET)


# ---------------------------------------------------------------- indicators --
def _src(df: pd.DataFrame, field: str = "close") -> pd.Series:
    return df[field.capitalize()]


def _rsi(s: pd.Series, period: int) -> pd.Series:
    d = s.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


def _atr(df: pd.DataFrame, period: int) -> pd.Series:
    prev = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def _macd(s, fast, slow, signal):
    line = s.ewm(span=fast, adjust=False).mean() - s.ewm(span=slow, adjust=False).mean()
    sig = line.ewm(span=signal, adjust=False).mean()
    return line, sig


def _p(x) -> int:
    v = int(round(float(x)))
    if v < 1:
        raise ValueError("periods must be at least 1")
    return v


# name -> (function(df, source series, **args), {arg: (default, help)}, description)
INDICATORS: dict[str, tuple[Callable, dict, str]] = {
    "close": (lambda df, s: s, {}, "The price itself (use field: open/high/low/close to pick another)"),
    "sma": (lambda df, s, period=50: s.rolling(_p(period)).mean(), {"period": (50, "days")}, "Simple moving average"),
    "ema": (lambda df, s, period=20: s.ewm(span=_p(period), adjust=False).mean(), {"period": (20, "span")},
            "Exponential moving average"),
    "rsi": (lambda df, s, period=14: _rsi(s, _p(period)), {"period": (14, "days")}, "Relative strength index, 0-100"),
    "atr": (lambda df, s, period=14: _atr(df, _p(period)), {"period": (14, "days")}, "Average true range, in price units"),
    "atr_pct": (lambda df, s, period=14: _atr(df, _p(period)) / df["Close"] * 100, {"period": (14, "days")},
                "Average true range as % of the close"),
    "macd": (lambda df, s, fast=12, slow=26, signal=9: _macd(s, _p(fast), _p(slow), _p(signal))[0],
             {"fast": (12, ""), "slow": (26, ""), "signal": (9, "")}, "MACD line"),
    "macd_signal": (lambda df, s, fast=12, slow=26, signal=9: _macd(s, _p(fast), _p(slow), _p(signal))[1],
                    {"fast": (12, ""), "slow": (26, ""), "signal": (9, "")}, "MACD signal line"),
    "macd_hist": (lambda df, s, fast=12, slow=26, signal=9: (lambda a: a[0] - a[1])(_macd(s, _p(fast), _p(slow), _p(signal))),
                  {"fast": (12, ""), "slow": (26, ""), "signal": (9, "")}, "MACD line minus signal line"),
    "bb_upper": (lambda df, s, period=20, num_std=2.0: s.rolling(_p(period)).mean() + float(num_std) * s.rolling(_p(period)).std(),
                 {"period": (20, "days"), "num_std": (2.0, "")}, "Upper Bollinger band"),
    "bb_lower": (lambda df, s, period=20, num_std=2.0: s.rolling(_p(period)).mean() - float(num_std) * s.rolling(_p(period)).std(),
                 {"period": (20, "days"), "num_std": (2.0, "")}, "Lower Bollinger band"),
    "highest": (lambda df, s, period=20: s.rolling(_p(period)).max(), {"period": (20, "days")},
                "Highest value over the last N days, including today"),
    "lowest": (lambda df, s, period=20: s.rolling(_p(period)).min(), {"period": (20, "days")},
               "Lowest value over the last N days, including today"),
    "roc": (lambda df, s, period=20: (s / s.shift(_p(period)) - 1) * 100, {"period": (20, "days")},
            "Return over N days, %"),
    "momentum": (lambda df, s, lookback=252, skip=21: (s.shift(int(skip)) / s.shift(_p(lookback)) - 1) * 100,
                 {"lookback": (252, "days"), "skip": (21, "most recent days ignored")},
                 "Return from `lookback` to `skip` days ago, % (12-1 momentum)"),
    "volatility": (lambda df, s, period=20: s.pct_change().rolling(_p(period)).std() * math.sqrt(bars.per_year(s.index)) * 100,
                   {"period": (20, "days")}, "Annualised volatility of daily returns, %"),
    "zscore": (lambda df, s, period=20: (s - s.rolling(_p(period)).mean()) / s.rolling(_p(period)).std(),
               {"period": (20, "days")}, "Distance from the N-day mean in standard deviations"),
    "drawdown": (lambda df, s, period=252: (s / s.rolling(_p(period), min_periods=1).max() - 1) * 100,
                 {"period": (252, "days")}, "% below the N-day high (0 or negative)"),
    "day_of_week": (lambda df, s: pd.Series(df.index.dayofweek, index=df.index, dtype=float), {}, "0 = Monday"),
    "month": (lambda df, s: pd.Series(df.index.month, index=df.index, dtype=float), {}, "1-12"),
    "day_of_month": (lambda df, s: pd.Series(df.index.day, index=df.index, dtype=float), {}, "1-31"),
    "trading_day_of_month": (lambda df, s: pd.Series(df.index.normalize(), index=df.index).groupby(df.index.to_period("M"))
                             .rank(method="dense").astype(float), {}, "1 = first trading day of the month"),
}

PRICE_NAMES = ("open", "high", "low", "close")
RESERVED = set(PRICE_NAMES) | {"and", "or", "not", "True", "False"}


# ------------------------------------------------------------- expressions --
def _crosses_above(a, b):
    a, b = _as_series(a), _as_series(b, a.index)
    return (a > b) & (a.shift(1) <= b.shift(1))


def _crosses_below(a, b):
    a, b = _as_series(a), _as_series(b, a.index)
    return (a < b) & (a.shift(1) >= b.shift(1))


def _as_series(x, index=None):
    if isinstance(x, pd.Series):
        return x
    return pd.Series(float(x), index=index)


def _prev(x, n=1):
    return x.shift(int(n)) if isinstance(x, pd.Series) else x


FUNCS = {
    "crosses_above": _crosses_above,
    "crosses_below": _crosses_below,
    "prev": _prev,
    "rising": lambda x, n=1: x > x.shift(int(n)),
    "falling": lambda x, n=1: x < x.shift(int(n)),
    "abs": lambda x: x.abs() if isinstance(x, pd.Series) else abs(x),
    "min": lambda a, b: np.minimum(a, b),
    "max": lambda a, b: np.maximum(a, b),
}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_CMP = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
        ast.Eq: operator.eq, ast.NotEq: operator.ne}


def _parse(expr: str) -> ast.AST:
    if not isinstance(expr, str) or len(expr) > 300:
        raise ValueError(f"Condition must be text under 300 characters: {expr!r}")
    try:
        return ast.parse(expr, mode="eval").body
    except SyntaxError as e:
        raise ValueError(f"Can't read condition {expr!r}: {e.msg}") from None


def _names(node: ast.AST) -> set[str]:
    """Names a condition uses; raises on anything outside the allowed grammar."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name) or n.func.id not in FUNCS or n.keywords:
                raise ValueError(f"Unknown function in condition: {ast.unparse(n.func)}")
        elif not isinstance(n, (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
                                ast.BinOp, ast.Compare, ast.Constant, ast.Load, *_BIN, *_CMP)):
            raise ValueError(f"Not allowed in a condition: {ast.unparse(n) if hasattr(n, 'lineno') else type(n).__name__}")
        if isinstance(n, ast.Constant) and not isinstance(n.value, (int, float, bool)):
            raise ValueError("Conditions may only contain numbers, names and operators")
    return out - set(FUNCS)


def _eval(node: ast.AST, env: dict):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env[node.id]
    if isinstance(node, ast.BinOp):
        return _BIN[type(node.op)](_eval(node.left, env), _eval(node.right, env))
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, env)
        if isinstance(node.op, ast.USub):
            return -v
        return ~_bool(v)
    if isinstance(node, ast.BoolOp):
        vals = [_bool(_eval(v, env)) for v in node.values]
        out = vals[0]
        for v in vals[1:]:
            out = (out & v) if isinstance(node.op, ast.And) else (out | v)
        return out
    if isinstance(node, ast.Compare):
        left, out = _eval(node.left, env), None
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, env)
            r = _CMP[type(op)](left, right)
            out = r if out is None else (out & r)
            left = right
        return out
    if isinstance(node, ast.Call):
        return FUNCS[node.func.id](*[_eval(a, env) for a in node.args])
    raise ValueError(f"Not allowed: {ast.dump(node)}")


def _bool(v):
    if isinstance(v, pd.Series):
        return v.fillna(False).astype(bool)
    return bool(v)


# ------------------------------------------------------------------ recipes --
def _resolve(value, params: dict):
    """An indicator argument: a number, or the name of a param."""
    if isinstance(value, str):
        if value not in params:
            raise ValueError(f"Unknown param {value!r}")
        return params[value]
    return value


def _rule_list(block) -> tuple[str, list[str]]:
    if block is None:
        return "all", []
    if isinstance(block, str):
        return "all", [block]
    if isinstance(block, list):
        return "all", block
    if isinstance(block, dict) and len(block) == 1 and next(iter(block)) in ("all", "any"):
        how, rules = next(iter(block.items()))
        return how, [rules] if isinstance(rules, str) else list(rules)
    raise ValueError("Rules must be a condition, a list, or {all: [...]} / {any: [...]}")


ALLOWED_KEYS = {"params", "indicators", "entry", "exit", "when", "max_hold_days", "stop_loss_pct",
                "take_profit_pct", "rebalance", "description"}


def check(recipe: dict, params: dict | None = None) -> list[str]:
    """Problems with a recipe (empty list = fine). Doesn't need price data."""
    problems = []
    if not isinstance(recipe, dict):
        return ["A recipe must be a mapping"]
    extra = set(recipe) - ALLOWED_KEYS
    if extra:
        problems.append(f"Unknown keys: {sorted(extra)}")
    p = {**(recipe.get("params") or {}), **(params or {})}
    for k, v in p.items():
        if k.startswith("_"):
            continue
        if not isinstance(v, (int, float, np.integer, np.floating)) or isinstance(v, (bool, np.bool_)):
            problems.append(f"param {k} must be a number")
    inds = recipe.get("indicators") or {}
    if not isinstance(inds, dict):
        return problems + ["indicators must be a mapping of name -> {fn: ..., ...}"]
    for name, spec in inds.items():
        if name in RESERVED or name in FUNCS or name in p or not name.isidentifier():
            problems.append(f"Indicator name {name!r} is not allowed (clashes or not a plain name)")
        if not isinstance(spec, dict) or spec.get("fn") not in INDICATORS:
            problems.append(f"Indicator {name}: fn must be one of {sorted(INDICATORS)}")
            continue
        args = INDICATORS[spec["fn"]][1]
        for k, v in spec.items():
            if k in ("fn",):
                continue
            if k == "field":
                if v not in PRICE_NAMES:
                    problems.append(f"Indicator {name}: field must be one of {PRICE_NAMES}")
            elif k == "of":
                if v not in inds or v == name:
                    problems.append(f"Indicator {name}: of={v!r} must name another indicator")
            elif k == "instrument":
                if not isinstance(v, str):
                    problems.append(f"Indicator {name}: instrument must be a ticker")
            elif k not in args:
                problems.append(f"Indicator {name}: unknown argument {k!r} for {spec['fn']} (allowed: {sorted(args)})")
            elif isinstance(v, str) and v not in p:
                problems.append(f"Indicator {name}: {k} refers to unknown param {v!r}")
    known = set(inds) | set(p) | set(PRICE_NAMES)
    has_when = "when" in recipe
    if has_when and ("entry" in recipe or "exit" in recipe):
        problems.append("Use either when, or entry/exit, not both")
    if not has_when and "entry" not in recipe:
        problems.append("A recipe needs entry (and usually exit) or when")
    for key in ("entry", "exit", "when"):
        if key not in recipe:
            continue
        try:
            _, rules = _rule_list(recipe[key])
        except ValueError as e:
            problems.append(f"{key}: {e}")
            continue
        for r in rules:
            try:
                missing = _names(_parse(r)) - known
                if missing:
                    problems.append(f"{key}: {r!r} uses unknown names {sorted(missing)}")
            except ValueError as e:
                problems.append(f"{key}: {e}")
    for key in ("max_hold_days", "stop_loss_pct", "take_profit_pct"):
        v = recipe.get(key, 0)
        if isinstance(v, str):
            v = p.get(v)
        if v is None or not isinstance(v, (int, float, np.integer, np.floating)) or v < 0:
            problems.append(f"{key} must be a number >= 0 or a param name")
    if recipe.get("rebalance", "daily") not in ("daily", "monthly"):
        problems.append("rebalance must be daily or monthly")
    if len(inds) > 30:
        problems.append("At most 30 indicators")
    return problems


def _indicator_series(name: str, inds: dict, df: pd.DataFrame, params: dict, cache: dict) -> pd.Series:
    if name in cache:
        return cache[name]
    spec = inds[name]
    fn, args, _ = INDICATORS[spec["fn"]]
    frame = df
    if spec.get("instrument"):
        t = spec["instrument"]
        if t not in _MARKET:
            raise KeyError(f"Indicator {name} needs {t}, which isn't loaded. Add it to instruments in config.yaml.")
        frame = _MARKET[t].reindex(df.index.union(_MARKET[t].index)).ffill().reindex(df.index)
    source = _indicator_series(spec["of"], inds, df, params, cache) if spec.get("of") else _src(frame, spec.get("field", "close"))
    kwargs = {k: _resolve(v, params) for k, v in spec.items() if k in args}
    out = fn(frame, source, **kwargs)
    cache[name] = out.astype(float)
    return cache[name]


def _rules(block, env) -> pd.Series:
    how, rules = _rule_list(block)
    index = env["close"].index
    if not rules:
        return pd.Series(how == "all", index=index)
    vals = [_bool(_as_series(_eval(_parse(r), env), index)) for r in rules]
    out = vals[0]
    for v in vals[1:]:
        out = (out & v) if how == "all" else (out | v)
    return out


def signal(df: pd.DataFrame, recipe: dict, params: dict | None = None) -> pd.Series:
    """1/0 per day for one instrument."""
    p = {k: v for k, v in {**(recipe.get("params") or {}), **(params or {})}.items() if not k.startswith("_")}
    problems = check(recipe, p)
    if problems:
        raise ValueError("Recipe problems: " + "; ".join(problems))
    inds = recipe.get("indicators") or {}
    cache: dict = {}
    env = {k: df[k.capitalize()].astype(float) for k in PRICE_NAMES}
    env.update(p)
    for name in inds:
        env[name] = _indicator_series(name, inds, df, p, cache)

    def num(key):
        v = recipe.get(key, 0) or 0
        return float(p[v]) if isinstance(v, str) else float(v)

    max_hold, stop, take = num("max_hold_days"), num("stop_loss_pct"), num("take_profit_pct")
    if "when" in recipe:
        entry = _rules(recipe["when"], env).to_numpy()
        exit_ = ~entry
    else:
        entry = _rules(recipe["entry"], env).to_numpy()
        exit_ = _rules(recipe["exit"], env).to_numpy() if "exit" in recipe else np.zeros(len(df), bool)
    close = df["Close"].to_numpy()
    pos = np.zeros(len(df))
    on, since, ref_px, blocked = False, 0, 0.0, False
    for i in range(len(df)):
        if on:
            since += 1
            r = close[i] / ref_px - 1
            forced = bool((max_hold and since >= max_hold) or (stop and r <= -stop / 100)
                          or (take and r >= take / 100))
            if exit_[i] or forced:
                on = False
                # with `when`, a forced exit waits until the conditions switch off once
                blocked = "when" in recipe and forced and not exit_[i]
        elif blocked:
            blocked = bool(entry[i])
        elif entry[i]:
            on, since, ref_px = True, 0, close[i]
        pos[i] = 1.0 if on else 0.0
    out = pd.Series(pos, index=df.index)
    if recipe.get("rebalance") == "monthly":
        month = df.index.to_period("M")
        last = pd.Series(month, index=df.index) != pd.Series(month, index=df.index).shift(-1)
        out = out.where(last).ffill().fillna(0.0)
    return out


def fingerprint(recipe: dict, params: dict | None = None) -> str:
    """Stable id of a recipe with its params (used for the holdout log and trial counts)."""
    p = {k: v for k, v in {**(recipe.get("params") or {}), **(params or {})}.items() if not k.startswith("_")}
    body = {k: v for k, v in recipe.items() if k not in ("params", "description")}
    blob = json.dumps({"r": body, "p": p}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def building_blocks() -> dict:
    """The recipe language, for agents: indicators, functions and options."""
    return dict(
        indicators={k: dict(args={a: dict(default=d, help=h) for a, (d, h) in args.items()}, help=desc)
                    for k, (_, args, desc) in INDICATORS.items()},
        indicator_options=dict(field="open/high/low/close (default close)", of="another indicator's name",
                               instrument="a yahoo ticker from config instruments, for cross-asset rules"),
        prices=list(PRICE_NAMES),
        functions=sorted(FUNCS),
        operators="+ - * /  < <= > >= == !=  and or not",
        keys=dict(entry="rules to open", exit="rules to close", when="alternative: in the market while rules hold",
                  max_hold_days="close after N days (0 = off)", stop_loss_pct="close when down X% from entry",
                  take_profit_pct="close when up X% from entry", rebalance="daily | monthly",
                  params="numbers referenced by name in indicators and rules; sweeps change these"),
        loaded_instruments=market_tickers(),
    )
