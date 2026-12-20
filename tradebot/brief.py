"""The strategy brief: an easy-to-read document written when the lab crystallizes a
strategy. The agent explains the idea in its own words (required); the lab adds the
rules in plain words, the numbers, and how the strategy evolved.

Saved as strategies/<name>/vNNN_brief.md and shown on the app's Lab page.
"""
from __future__ import annotations

import re

from . import library

# field -> (minimum characters, what to write)
FIELDS = {
    "headline": (20, "One sentence: what the strategy does and what it aims for."),
    "idea": (80, "The idea in plain words, as you'd explain it to a friend who invests but doesn't code."),
    "why_it_works": (120, "Why it should keep working: the market behaviour it exploits, and who is on the "
                          "other side of the trade. Not just 'the backtest was good'."),
    "inspiration": (40, "Existing strategies, papers or well-known ideas it builds on, and what you took from each. "
                        "Name library strategies by ref (e.g. rsi_mean_reversion/v001)."),
    "what_we_tried": (80, "The main versions you tried, what changed and what you learned. Include dead ends."),
    "when_it_struggles": (60, "Markets or periods where it should do badly, and what that would look like."),
}


def template() -> dict:
    return {k: f"({n}+ characters) {help_}" for k, (n, help_) in FIELDS.items()}


def check(expl: dict | None) -> list[str]:
    if not isinstance(expl, dict):
        return ["An explanation is required: " + ", ".join(FIELDS)]
    problems = []
    for k, (n, help_) in FIELDS.items():
        v = expl.get(k)
        if isinstance(v, list):
            v = " ".join(str(x) for x in v)
        if not isinstance(v, str) or len(v.strip()) < n:
            problems.append(f"{k}: at least {n} characters. {help_}")
        elif v.strip().startswith("(") and "characters)" in v[:20]:
            problems.append(f"{k}: still the template text")
    if "headline" in expl and isinstance(expl["headline"], str) and len(expl["headline"]) > 200:
        problems.append("headline: at most 200 characters")
    extra = set(expl) - set(FIELDS)
    if extra:
        problems.append(f"Unknown fields: {sorted(extra)}")
    return problems


def inspired_refs(expl: dict) -> list[str]:
    """Library versions named in the inspiration text."""
    text = expl.get("inspiration")
    text = " ".join(text) if isinstance(text, list) else str(text or "")
    known = set(library.all_refs()) | set(library.names())
    found = re.findall(r"[a-z0-9][a-z0-9_-]*(?:/v\d{3})?", text)
    return sorted({f for f in found if f in known})


# ------------------------------------------------------------- plain words --
_IND = {
    "close": "price",
    "sma": "{period}-day average",
    "ema": "{period}-day exponential average",
    "rsi": "{period}-day RSI (0 to 100, low = oversold)",
    "atr": "average daily range over {period} days",
    "atr_pct": "average daily range over {period} days, as % of price",
    "macd": "MACD line ({fast}/{slow})",
    "macd_signal": "MACD signal line ({fast}/{slow}/{signal})",
    "macd_hist": "MACD histogram ({fast}/{slow}/{signal})",
    "bb_upper": "upper Bollinger band ({period} days, {num_std} std)",
    "bb_lower": "lower Bollinger band ({period} days, {num_std} std)",
    "highest": "highest value of the last {period} days",
    "lowest": "lowest value of the last {period} days",
    "roc": "% change over {period} days",
    "momentum": "% return from {lookback} to {skip} days ago",
    "volatility": "yearly volatility over {period} days, %",
    "zscore": "distance from the {period}-day average in standard deviations",
    "drawdown": "% below the {period}-day high",
    "day_of_week": "day of the week (0 = Monday)",
    "month": "month (1-12)",
    "day_of_month": "day of the month",
    "trading_day_of_month": "trading day of the month (1 = first)",
}


def describe_indicator(name: str, spec: dict, params: dict) -> str:
    from .recipe import INDICATORS
    args = {k: d for k, (d, _) in INDICATORS[spec["fn"]][1].items()}
    tunable = []
    for k, v in spec.items():
        if k in args:
            if isinstance(v, str):
                tunable.append(v)
                v = params[v]
            args[k] = v
    text = _IND.get(spec["fn"], spec["fn"]).format(**args)
    src = []
    if spec.get("field") and spec["field"] != "close":
        src.append(f"of the {spec['field']}")
    if spec.get("of"):
        src.append(f"of {spec['of']}")
    if spec.get("instrument"):
        src.append(f"for {spec['instrument']}")
    return (f"`{name}` = {text}" + (" " + " ".join(src) if src else "")
            + (f" (setting {', '.join(f'`{t}`' for t in tunable)})" if tunable else ""))


def _rules(block) -> tuple[str, list[str]]:
    from .recipe import _rule_list
    return _rule_list(block)


def describe_rules(spec: dict) -> list[str]:
    """The strategy's rules as markdown lines."""
    params = library.plain_params(spec["params"])
    r = spec.get("recipe")
    if not r:
        return [f"Built-in strategy `{spec['base']}` with settings " +
                ", ".join(f"{k} = {v}" for k, v in params.items()) + " (see Strategies > Guide in the app)."]
    out = []
    if r.get("when"):
        how, rules = _rules(r["when"])
        out.append(f"**Hold the stock while {'all' if how == 'all' else 'any'} of these are true** (otherwise stay in cash):\n")
        out += [f"- `{x}`" for x in rules] + [""]
    else:
        how, rules = _rules(r["entry"])
        out.append(f"**Buy when {'all' if how == 'all' else 'any'} of these are true:**\n")
        out += [f"- `{x}`" for x in rules] + [""]
        exits = []
        if r.get("exit"):
            how, rules = _rules(r["exit"])
            out.append(f"**Sell when {'all' if how == 'all' else 'any'} of these are true,** or a limit below is hit:\n")
            exits = [f"- `{x}`" for x in rules] + [""]
        out += exits
    limits = []
    for key, txt in (("max_hold_days", "after {} trading days at most"), ("stop_loss_pct", "when down {}% from the buy price"),
                     ("take_profit_pct", "when up {}% from the buy price")):
        v = r.get(key)
        if v:
            limits.append("- Sell " + txt.format(params.get(v, v) if isinstance(v, str) else v))
    if limits:
        out.append("**Limits:**\n")
        out += limits + [""]
    if r.get("rebalance") == "monthly":
        out += ["Positions only change at month ends.", ""]
    if r.get("indicators"):
        out.append("**Where:**\n")
        out += [f"- {describe_indicator(n, s, params)}" for n, s in r["indicators"].items()] + [""]
    out.append("Signals use each day's close; orders go in at the next day's open.")
    if spec.get("instruments"):
        out.append("Trades only: " + ", ".join(spec["instruments"]) + ".")
    return out


# ------------------------------------------------------------------ render --
def _row(label, m):
    f = lambda k, d=1: "" if m.get(k) is None else f"{m[k]:.{d}f}"  # noqa: E731
    return (f"| {label} | {f('cagr_after_tax_pct')} | {f('max_drawdown_pct')} | {f('sharpe', 2)} | "
            f"{m.get('round_trips', '')} |")


def render(new_ref: str, spec: dict, expl: dict, result: dict, lineage: list[dict]) -> str:
    title = library.label(new_ref)
    lines = [f"# {title}", "", f"**{expl['headline'].strip()}**", "",
             f"Crystallized {result.get('date', '')} by {spec.get('agent') or 'an agent'} from `{spec['ref']}`. "
             f"Data: {result['data']}; research {result['research_period']}, "
             f"locked test {result['holdout_period'].replace(' (locked)', '')}.", "",
             "## The idea", "", expl["idea"].strip(), "",
             "## The rules", ""] + describe_rules(spec) + [
             "", "## Results", "",
             "After IBKR costs and German tax, next to simply buying and holding the same instruments.", "",
             "| Period | Yearly return after tax % | Max drawdown % | Sharpe | Round trips |",
             "| --- | --- | --- | --- | --- |",
             _row("Research: this strategy", result.get("research") or {}),
             _row("Research: buy and hold", result.get("research_buy_hold") or {}),
             _row("Locked test: this strategy", result.get("holdout") or {}),
             _row("Locked test: buy and hold", result.get("holdout_buy_hold") or {}),
             "", "The locked test years were hidden while the strategy was developed and were looked at once.",
             "", "## Why it should work", "", expl["why_it_works"].strip(), "",
             "## Inspiration", "", _text(expl["inspiration"]), ""]
    refs = inspired_refs(expl)
    if refs:
        lines += ["Library strategies it builds on: " + ", ".join(f"`{r}`" for r in refs) + "", ""]
    lines += ["## How it evolved", "", _text(expl["what_we_tried"]), ""]
    if lineage:
        lines += ["| Version | Change | Yearly after tax % (research) | Round trips |", "| --- | --- | --- | --- |"]
        for v in lineage:
            lines.append(f"| `{v['ref']}` | {v.get('notes') or ''} | {v.get('cagr', '')} | {v.get('trades', '')} |")
        lines.append("")
    lines += ["## When it struggles", "", expl["when_it_struggles"].strip(), "",
              "## Checks it passed", "", "| Check | Result |", "| --- | --- |"]
    lines += [f"| {c['check']} | {c['value']} |" for c in result["checks"]]
    lines += ["", "Not investment advice. Paper trade it before real money."]
    return "\n".join(lines) + "\n"


def _text(v) -> str:
    if isinstance(v, list):
        return "\n".join(f"- {x}" for x in v)
    return str(v).strip()
