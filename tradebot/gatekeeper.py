"""The gatekeeper, phase 0: situation cards, a rule baseline, shadow logging and a replay
dataset. Nothing here changes an order.

The plan (see the "Aurora-R1 lessons and a local AI gatekeeper" doc): a small local
language model reads a daily *situation card* and chooses one action from a short list.
Phase 1 (tradebot/gatekeeper_model.py) asks a local model via Ollama, in shadow mode. Before any model, this module

1. builds the card from prices and the pinned strategy (`situation_card`),
2. decides with simple written rules (`rule_baseline`), the yardstick any model must beat,
3. logs both every weekday in shadow mode (`shadow_day`, called by the scheduler and the
   Lab page) to paper/gatekeeper/decisions.jsonl,
4. replays the lab's research years to label what each action *would* have earned
   (`replay`), giving training data and a fair score for every policy (`score`), including
   a small classic model (logistic regression) as a second baseline.

Actions:
- proceed    trade as the strategy says
- hold_buys  no new buys for a week (sells and stops still go through)
- to_cash    sell everything and stay out for the horizon (the replay only; never automatic)
- flag       tell Tom (the rules use it; in the replay it trades like proceed)
- recheck    run walk-forward on recent data (rules; trades like proceed)

The replay only uses the lab's research period: the locked holdout years stay unseen.
Returns in the replay are approximate (open-to-open moves, a flat cost per switch), good
enough to rank actions, not to report performance.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path("paper") / "gatekeeper"          # mounted in both the app and the scheduler
LAB_ROOT = Path("lab") / "gatekeeper"        # replay datasets
ACTIONS = ["proceed", "hold_buys", "to_cash"]          # the ones the replay can price
RULE_ACTIONS = ["proceed", "hold_buys", "flag", "recheck"]

DEFAULTS = dict(
    shadow=True,            # log a card and the rule decision every weekday (changes nothing)
    time="08:15",           # German time, before the paper bot plans orders
    horizon_days=20,        # replay: trading days over which an action is judged
    step_days=5,            # replay: one decision a week
    margin_pct=0.5,         # replay: another action must beat proceed by this much to be the label
    switch_cost_pct=0.15,   # replay: cost of one buy or sell (fees + slippage), % of the position
    train_share=0.6,        # replay scoring: first 60% of dates train, the rest test
    rules=dict(
        high_vol_pct=90,             # volatility above its 90th percentile of the past year ...
        deep_drawdown_pct=-15,       # ... while the market is 15% below its 1-year high: hold buys
        trail_buy_hold_pct=10,       # strategy trails buy-and-hold by 10 points over 6 months: flag
        recheck_after_loss_pct=-5,   # strategy lost 5% over a year while buy-and-hold gained: recheck
    ),
)


def settings(cfg: dict) -> dict:
    g = cfg.get("gatekeeper") or {}
    out = {**DEFAULTS, **{k: v for k, v in g.items() if k != "rules"}}
    out["rules"] = {**DEFAULTS["rules"], **(g.get("rules") or {})}
    return out


# ------------------------------------------------------------------ signals --
def _signals(spec: dict, prices: dict) -> dict:
    """{ticker: 1/0 per day (not shifted)} for a strategy version or a portfolio."""
    if spec.get("kind") == "portfolio":
        from .portfolio import market_ticker, signals
        if spec.get("universe"):               # a ranked stock list: 1 while a stock is among the best
            market = market_ticker(spec)
            stocks = {t: df for t, df in prices.items() if t != market}
            sigs = signals(spec, list(stocks.values()), prices.get(market))
            return {t: (s >= 1).astype(float) for t, s in zip(stocks, sigs)}
        return {t: s.fillna(0.0) for t, s in zip(prices, signals(spec, list(prices.values())))}
    from .strategies import signal_for
    return {t: signal_for(spec["base"], df, spec["params"]).fillna(0.0) for t, df in prices.items()}


def _r(x, n=2):
    x = float(x)
    return None if not math.isfinite(x) else round(x, n)


# -------------------------------------------------------------------- card --
def _instrument_card(df: pd.DataFrame, sig: pd.Series, i: int) -> dict:
    """Facts about one instrument known at the close of day i (index position)."""
    close = df["Close"].iloc[: i + 1]
    c = float(close.iloc[-1])
    rets = close.pct_change()
    vol20 = rets.rolling(20).std() * math.sqrt(252) * 100
    vol_now = vol20.iloc[-1]
    vol_hist = vol20.iloc[-252:].dropna()
    s = sig.iloc[: i + 1]
    changes = s.diff().fillna(0).to_numpy().nonzero()[0]
    days_since = int(len(s) - 1 - changes[-1]) if len(changes) else len(s)
    sma = lambda n: close.iloc[-n:].mean() if len(close) >= n else np.nan  # noqa: E731
    roc = lambda n: (c / close.iloc[-n - 1] - 1) * 100 if len(close) > n else np.nan  # noqa: E731
    want, before = float(s.iloc[-1]), float(s.iloc[-2]) if len(s) > 1 else 0.0
    return dict(
        signal="in" if want > 0 else "out",
        planned="buy" if want > before else "sell" if want < before else "none",
        days_since_signal_change=days_since,
        vs_sma50_pct=_r((c / sma(50) - 1) * 100), vs_sma200_pct=_r((c / sma(200) - 1) * 100),
        return_20d_pct=_r(roc(20)), return_60d_pct=_r(roc(60)),
        vol_20d_pct=_r(vol_now), vol_percentile_1y=_r((vol_hist <= vol_now).mean() * 100, 0) if len(vol_hist) else None,
        drawdown_1y_pct=_r((c / close.iloc[-252:].max() - 1) * 100),
    )


def _strategy_track(prices: dict, sigs: dict, i_by: dict, days: int) -> tuple[float | None, float | None]:
    """Approximate return of the strategy and of buy-and-hold over the last `days` days, %."""
    strat, bh = [], []
    for t, df in prices.items():
        i = i_by[t]
        if i < days + 1:
            continue
        o = df["Open"].to_numpy()[: i + 1]
        r = o[1:] / o[:-1] - 1
        pos = sigs[t].shift(1).fillna(0).to_numpy()[1: i + 1]   # held at the open after the signal
        strat.append(np.prod(1 + (pos * r)[-days:]) - 1)
        bh.append(np.prod(1 + r[-days:]) - 1)
    if not strat:
        return None, None
    return _r(np.mean(strat) * 100), _r(np.mean(bh) * 100)


def _ranked_track(prices: dict, sigs: dict, asof, days: int) -> tuple[float | None, float | None]:
    """Like _strategy_track for a ranked stock list: the picked stocks in equal parts against all of them."""
    opens = pd.DataFrame({t: prices[t]["Open"] for t in sigs}).loc[:asof]
    if len(opens) < days + 1:
        return None, None
    r = opens.pct_change(fill_method=None)
    held = pd.DataFrame(sigs).reindex(opens.index).shift(2) > 0       # signal, next open, the open after that
    picked = r.where(held).mean(axis=1).fillna(0.0).iloc[-days:]
    return _r((np.prod(1 + picked) - 1) * 100), _r((np.prod(1 + r.mean(axis=1).iloc[-days:]) - 1) * 100)


def situation_card(cfg: dict, prices: dict, spec: dict, asof=None, sigs: dict | None = None,
                   account: dict | None = None) -> dict:
    """Everything the gatekeeper knows on day `asof` (default: the last day), from data up to
    that day's close only. `account` adds paper-account facts when there are any."""
    sigs = sigs or _signals(spec, prices)
    ranked = bool(spec.get("universe"))
    if asof is None:                           # one stock without recent prices shouldn't hold back a whole list
        asof = max(df.index[-1] for df in prices.values()) if ranked else min(df.index[-1] for df in prices.values())
    asof = pd.Timestamp(asof)
    i_by = {t: int(df.index.searchsorted(asof, side="right")) - 1 for t, df in prices.items()}
    names = {i["yahoo"]: i["name"] for i in cfg.get("instruments", [])}
    insts = {}
    for t, df in prices.items():
        if i_by[t] < 60 or (ranked and (t not in sigs or not sigs[t].iloc[: i_by[t] + 1].iloc[-2:].any())):
            continue                           # of a ranked list, only the stocks it picks or just dropped
        insts[t] = dict(name=names.get(t, t), **_instrument_card(df, sigs[t], i_by[t]))
    track = (lambda days: _ranked_track(prices, sigs, asof, days)) if ranked else \
        (lambda days: _strategy_track(prices, sigs, i_by, days))
    (s126, b126), (s252, b252) = track(126), track(252)
    planned = [v["planned"] for v in insts.values()]
    card = dict(
        date=str(asof.date()), strategy=spec.get("ref"),
        instruments=insts,
        book=dict(
            in_market=sum(v["signal"] == "in" for v in insts.values()), instruments=len(insts),
            planned_buys=planned.count("buy"), planned_sells=planned.count("sell"),
            strategy_6m_pct=s126, buy_hold_6m_pct=b126, strategy_1y_pct=s252, buy_hold_1y_pct=b252,
            median_vol_percentile=_r(np.median([v["vol_percentile_1y"] for v in insts.values()
                                                if v["vol_percentile_1y"] is not None] or [np.nan]), 0),
            worst_drawdown_1y_pct=_r(min([v["drawdown_1y_pct"] for v in insts.values()
                                          if v["drawdown_1y_pct"] is not None] or [np.nan])),
        ),
    )
    if account:
        card["account"] = account
    return card


# ------------------------------------------------------------ rule baseline --
def rule_baseline(card: dict, cfg: dict | None = None) -> dict:
    """The written-rules gatekeeper: the yardstick a model has to beat. Returns
    {action, reasons}. Only ever more cautious than `proceed`."""
    r = settings(cfg or {})["rules"]
    b = card["book"]
    reasons, action = [], "proceed"
    stressed = [n for n, v in card["instruments"].items()
                if v["planned"] == "buy" and (v["vol_percentile_1y"] or 0) >= r["high_vol_pct"]
                and (v["drawdown_1y_pct"] or 0) <= r["deep_drawdown_pct"]]
    if stressed:
        action = "hold_buys"
        reasons.append(f"buy planned in a stressed market (volatility in its top {100 - r['high_vol_pct']}% "
                       f"and {abs(r['deep_drawdown_pct'])}%+ below the 1-year high): {', '.join(stressed)}")
    acc = card.get("account") or {}
    if acc.get("kill_switch"):
        action = "hold_buys"
        reasons.append(f"kill switch is on: {acc['kill_switch']}")
    if b["strategy_6m_pct"] is not None and b["buy_hold_6m_pct"] is not None \
            and b["buy_hold_6m_pct"] - b["strategy_6m_pct"] >= r["trail_buy_hold_pct"]:
        if action == "proceed":
            action = "flag"
        reasons.append(f"strategy trails buy-and-hold by {b['buy_hold_6m_pct'] - b['strategy_6m_pct']:.1f} "
                       "points over 6 months")
    if b["strategy_1y_pct"] is not None and b["strategy_1y_pct"] <= r["recheck_after_loss_pct"] \
            and (b["buy_hold_1y_pct"] or 0) > 0:
        if action == "proceed":
            action = "recheck"
        reasons.append(f"strategy lost {abs(b['strategy_1y_pct']):.1f}% over a year while buy-and-hold gained")
    gap = acc.get("tracking_gap_pct")
    if gap is not None and abs(gap) > float(acc.get("tracking_gap_limit_pct", 3.0)):
        if action == "proceed":
            action = "flag"
        reasons.append(f"paper account {gap:+.1f}% away from the backtest")
    return dict(action=action, reasons=reasons or ["nothing unusual"])


# ------------------------------------------------------------- shadow mode --
def _account_facts(cfg: dict) -> dict:
    out = {}
    try:
        from .ibkr import load_state
        st = load_state()
        if st.get("killed"):
            out["kill_switch"] = st.get("killed_reason") or "on"
    except Exception:  # noqa: BLE001  the card works without a paper account
        pass
    try:
        from .alerts import settings as alert_settings
        p = ROOT / "last_tracking.json"
        if p.exists():
            t = json.loads(p.read_text(encoding="utf-8"))
            out["tracking_gap_pct"] = _r(t["tracking_gap_pct"])
            out["tracking_gap_limit_pct"] = alert_settings(cfg)["tracking_gap_pct"]
    except Exception:  # noqa: BLE001
        pass
    return out


def remember_tracking(report: dict) -> None:
    """Called by the scheduler's evening job: keep the latest tracking gap for tomorrow's card."""
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "last_tracking.json").write_text(json.dumps(dict(
        date=datetime.now().isoformat(timespec="seconds"), tracking_gap_pct=report["tracking_gap_pct"],
        days=report.get("days"))), encoding="utf-8")


def shadow_day(cfg: dict, prices: dict | None = None, spec: dict | None = None) -> dict:
    """Build today's card for the pinned paper strategy, decide with the rules, and append
    both to paper/gatekeeper/decisions.jsonl. Changes no order and no setting."""
    from .portfolio import config_for, load_any
    spec = spec or load_any(cfg["ibkr"]["strategy"])
    cfg = config_for(cfg, spec)
    if prices is None:
        from .data import load_all
        prices, _ = load_all(cfg, refresh=True)
    card = situation_card(cfg, prices, spec, account=_account_facts(cfg))
    deciders = {"rules": rule_baseline(card, cfg)}
    from . import gatekeeper_model
    if gatekeeper_model.settings(cfg)["enabled"]:
        deciders["model"] = gatekeeper_model.ask(cfg, card)      # never raises; errors are logged
    entry = dict(logged=datetime.now().isoformat(timespec="seconds"), mode="shadow",
                 deciders=deciders, card=card)
    ROOT.mkdir(parents=True, exist_ok=True)
    with open(ROOT / "decisions.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    return entry


def recent(limit: int = 30) -> list[dict]:
    p = ROOT / "decisions.jsonl"
    if not p.exists():
        return []
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [json.loads(ln) for ln in lines[-limit:]][::-1]


# ------------------------------------------------------------------ replay --
def _action_return(pos: np.ndarray, r: np.ndarray, held0: float, action: str, hold_days: int,
                   cost: float) -> float:
    """Return over the horizon for one instrument. pos[k] = position the strategy wants at the
    open of day k of the horizon, r[k] = open-to-open return from day k to k+1."""
    p = pos.astype(float).copy()
    if action == "hold_buys":
        cur = held0
        for k in range(min(hold_days, len(p))):
            p[k] = min(p[k], cur)
            cur = p[k]
    elif action == "to_cash":
        p[:] = 0.0
    switches = np.abs(np.diff(np.concatenate([[held0], p]))).sum()
    return float(np.prod(1 + p * r) - 1 - switches * cost)


def replay(cfg: dict, prices: dict, spec: dict, end=None, horizon: int | None = None,
           step: int | None = None) -> list[dict]:
    """One row per decision date: the card (data up to that day only), what each action would
    have returned over the next `horizon` trading days (average over instruments, %), and the
    label: the best action if it beats proceed by `margin_pct`, else proceed."""
    st = settings(cfg)
    horizon = int(horizon or st["horizon_days"])
    step = int(step or st["step_days"])
    cost = float(st["switch_cost_pct"]) / 100
    if end is not None:
        prices = {t: df.loc[:pd.Timestamp(end)] for t, df in prices.items()}
    sigs = _signals(spec, prices)
    common = sorted(set.intersection(*[set(df.index) for df in prices.values()]))
    rows = []
    for d in common[260: len(common) - horizon - 2: step]:
        card = situation_card(cfg, prices, spec, d, sigs)
        outcomes = {a: [] for a in ACTIONS}
        for t, df in prices.items():
            i = int(df.index.get_loc(d))
            o = df["Open"].to_numpy()
            want = sigs[t].to_numpy()
            pos = want[i: i + horizon]                     # signal at close i -> held from open i+1
            r = o[i + 2: i + 2 + horizon] / o[i + 1: i + 1 + horizon] - 1
            if len(r) < horizon:
                break
            held0 = float(want[i - 1]) if i > 0 else 0.0
            for a in ACTIONS:
                outcomes[a].append(_action_return(pos, r, held0, a, step, cost))
        if not outcomes["proceed"] or len(outcomes["proceed"]) != len(prices):
            continue
        out = {a: round(float(np.mean(v)) * 100, 3) for a, v in outcomes.items()}
        best = max(ACTIONS, key=lambda a: out[a])
        label = best if out[best] - out["proceed"] >= st["margin_pct"] else "proceed"
        rows.append(dict(date=card["date"], strategy=spec.get("ref"), card=card, outcomes=out, label=label,
                         rules=rule_baseline(card, cfg)["action"]))
    return rows


# ------------------------------------------------------- classic baseline --
FEATURES = ["vs_sma50_pct", "vs_sma200_pct", "return_20d_pct", "return_60d_pct", "vol_20d_pct",
            "vol_percentile_1y", "drawdown_1y_pct"]


def features(card: dict) -> list[float]:
    """A fixed-length vector from a card: book facts plus the mean and worst of each
    instrument fact (so it works for any number of instruments)."""
    b = card["book"]
    vals = [b["in_market"] / max(1, b["instruments"]), b["planned_buys"], b["planned_sells"],
            b["strategy_6m_pct"] or 0, b["buy_hold_6m_pct"] or 0, b["strategy_1y_pct"] or 0, b["buy_hold_1y_pct"] or 0]
    insts = list(card["instruments"].values())
    for f in FEATURES:
        xs = [v[f] for v in insts if v.get(f) is not None]
        vals += [float(np.mean(xs)) if xs else 0.0, float(np.min(xs)) if xs else 0.0]
    return vals


class Logistic:
    """Multinomial logistic regression in plain numpy (no extra dependency)."""

    def __init__(self, l2: float = 1.0, steps: int = 400, lr: float = 0.1):
        self.l2, self.steps, self.lr = l2, steps, lr

    def fit(self, X: np.ndarray, y: list[str]) -> "Logistic":
        self.classes = sorted(set(y))
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = (X - self.mu) / self.sd
        Y = np.array([[c == v for c in self.classes] for v in y], dtype=float)
        self.W = np.zeros((Z.shape[1], len(self.classes)))
        self.b = np.log(Y.mean(0) + 1e-9)
        for _ in range(self.steps):
            P = self._p(Z)
            self.W -= self.lr * (Z.T @ (P - Y) / len(Z) + self.l2 * self.W / len(Z))
            self.b -= self.lr * (P - Y).mean(0)
        return self

    def _p(self, Z):
        L = Z @ self.W + self.b
        L -= L.max(1, keepdims=True)
        E = np.exp(L)
        return E / E.sum(1, keepdims=True)

    def predict(self, X: np.ndarray) -> list[str]:
        P = self._p((X - self.mu) / self.sd)
        return [self.classes[k] for k in P.argmax(1)]


def score(rows: list[dict], train_share: float = 0.6) -> dict:
    """Average return per decision of each policy on the later (test) part of the replay:
    always proceed, the rules, the classic model, and the best possible (hindsight)."""
    rows = sorted(rows, key=lambda r: r["date"])
    if len(rows) < 30:
        return dict(error="Too few decisions to score (need 30).", decisions=len(rows))
    cut = int(len(rows) * train_share)
    train, test = rows[:cut], rows[cut:]
    as_trade = lambda a: a if a in ACTIONS else "proceed"  # noqa: E731  flag/recheck trade like proceed
    model = Logistic().fit(np.array([features(r["card"]) for r in train]), [r["label"] for r in train])
    picks = model.predict(np.array([features(r["card"]) for r in test]))

    def avg(choose):
        return round(float(np.mean([r["outcomes"][choose(k, r)] for k, r in enumerate(test)])), 3)
    labels = pd.Series([r["label"] for r in rows]).value_counts().to_dict()
    return dict(
        decisions=len(rows), train=f"{train[0]['date']} to {train[-1]['date']}",
        test=f"{test[0]['date']} to {test[-1]['date']}", labels=labels,
        avg_return_per_decision_pct=dict(
            always_proceed=avg(lambda k, r: "proceed"),
            rules=avg(lambda k, r: as_trade(r["rules"])),
            classic_model=avg(lambda k, r: picks[k]),
            hindsight_best=avg(lambda k, r: max(ACTIONS, key=lambda a: r["outcomes"][a])),
        ),
        rules_not_proceed=sum(as_trade(r["rules"]) != "proceed" for r in test),
        model_not_proceed=sum(p != "proceed" for p in picks),
        note="Returns over each decision's horizon, averaged; decisions overlap, so treat differences "
             "under a few tenths of a point as noise.",
    )


def run_replay(cfg: dict, refs: list[str], data, agent: str = "cli") -> dict:
    """Replay strategies over the lab's research period, save the dataset to
    lab/gatekeeper/replay_<date>.jsonl, and score the policies."""
    from . import lab
    st = settings(cfg)
    rows = []
    for ref in refs:
        spec = lab.load(ref)
        c = lab._cfg_for(lab.lab_config(cfg), spec)
        px = {i["yahoo"]: data.research[i["yahoo"]] for i in c["instruments"]}
        rows += replay(c, px, spec)
    LAB_ROOT.mkdir(parents=True, exist_ok=True)
    path = LAB_ROOT / f"replay_{datetime.now():%Y-%m-%d_%H%M%S}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    by_strategy = {}
    for ref in sorted({r["strategy"] for r in rows}):
        by_strategy[ref] = score([r for r in rows if r["strategy"] == ref], st["train_share"])
    return dict(**data.describe(), saved=str(path), rows=len(rows),
                horizon_days=st["horizon_days"], step_days=st["step_days"],
                score_all=score(rows, st["train_share"]) if len({r['strategy'] for r in rows}) == 1 else
                _score_pooled(rows, st["train_share"]), by_strategy=by_strategy)


def _score_pooled(rows: list[dict], share: float) -> dict:
    """Pooled score across strategies, split by date so the test years stay later."""
    dates = sorted({r["date"] for r in rows})
    if len(dates) < 30:
        return dict(error="Too few dates to score.")
    cut = dates[int(len(dates) * share)]
    ordered = sorted(rows, key=lambda r: (r["date"] >= cut, r["date"]))
    n_train = sum(r["date"] < cut for r in rows)
    return score(ordered, n_train / len(ordered))
