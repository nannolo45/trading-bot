"""The strategy lab: a sandbox where you or AI agents invent, test and tweak strategies,
then crystallize the ones that pass a strict gate into the strategy library.

    lab/
      drafts/<name>/vNNN.yaml   drafts (never overwritten, like the library)
      experiments.csv           every backtest the lab ran: the trial counter
      holdout_log.csv           every look at the locked holdout years
      journal.jsonl             notes agents write about what they tried and why
      runs/                     report files of lab backtests

Rules the code enforces (agents can't switch them off):
- The most recent `holdout_years` of data are hidden from drafts, backtests and
  validation, and `embargo_months` before them are used by nobody, so slow indicators
  in the research period can't reach into the holdout. Only crystallize looks at them, once per recipe and at most
  `max_holdout_attempts` times per family (a draft and all its forks).
- Every backtest is counted. The deflated Sharpe ratio needs a stronger result
  when a family has been tried many times. Families that trade almost the same days
  (look-alikes) are counted together, so renaming an idea doesn't reset its count.
- A daily budget of backtests per agent.
- Crystallizing writes a frozen version into strategies/<name>/ with a report
  card. It never touches the paper bot: only you choose what paper trades.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .config import read_yaml
from . import brief, library, recipe as rcp
from .data import FX_TICKER, demo_prices
from .engine import BENCHMARK, run
from .strategies import STRATEGIES, param_specs
from .validation import evaluate, robustness, sweep, walk_forward

ROOT = Path("lab")
SNAPSHOT_DIR = Path("lab_data")       # unpacked data snapshot (see `lab snapshot`)
NAME_RE = library.NAME_RE
METRIC = "cagr_after_tax_pct"

DEFAULTS = dict(
    holdout_years=2,
    embargo_months=6,               # gap between the research period and the holdout, unused by both
    blind_agents=True,              # agents see ASSET_1.. instead of names (tradebot/blind.py)
    daily_backtest_budget=1000,
    max_holdout_attempts=3,
    allow_demo_crystallize=False,   # only for tests: demo prices are random
    walk_forward=dict(train_years=4, test_years=1),
    gate=dict(
        min_round_trips=30,
        walk_forward_positive_share=0.6,
        robustness_keep=0.7,
        deflated_sharpe_confidence=0.95,
        min_positive_instruments=2,
        drawdown_reduction=0.25,         # alternative win: similar return, 25% smaller max drawdown
        similar_return_pct=0.5,          # "similar" = at most 0.5 points per year below buy-and-hold
        look_alike_overlap=0.8,          # families whose market days overlap this much count as one
    ),
)


# The research list Tom approved on 8 Dec 2026, offered on the Lab page when config.yaml has none.
SUGGESTED_INSTRUMENTS = [{'name': 'iShares Core S&P 500 UCITS ETF (Acc)', 'yahoo': 'SXR8.DE', 'kind': 'equity_etf', 'venue': 'XETRA', 'ibkr': {'symbol': 'SXR8', 'exchange': 'IBIS', 'currency': 'EUR'}}, {'name': 'iShares STOXX Europe 600 UCITS ETF', 'yahoo': 'EXSA.DE', 'kind': 'equity_etf', 'venue': 'XETRA', 'ibkr': {'symbol': 'EXSA', 'exchange': 'IBIS', 'currency': 'EUR'}}, {'name': 'iShares Core MSCI EM IMI UCITS ETF', 'yahoo': 'IS3N.DE', 'kind': 'equity_etf', 'venue': 'XETRA', 'ibkr': {'symbol': 'IS3N', 'exchange': 'IBIS', 'currency': 'EUR'}}, {'name': 'iShares Core MSCI Japan IMI UCITS ETF', 'yahoo': 'EUNN.DE', 'kind': 'equity_etf', 'venue': 'XETRA', 'ibkr': {'symbol': 'EUNN', 'exchange': 'IBIS', 'currency': 'EUR'}}, {'name': 'iShares Core Euro Government Bond UCITS ETF', 'yahoo': 'EUNH.DE', 'kind': 'bond_etf', 'venue': 'XETRA', 'ibkr': {'symbol': 'EUNH', 'exchange': 'IBIS', 'currency': 'EUR'}}, {'name': 'Xetra-Gold', 'yahoo': '4GLD.DE', 'kind': 'gold_etc', 'venue': 'XETRA', 'ibkr': {'symbol': '4GLD', 'exchange': 'IBIS', 'currency': 'EUR'}}]


class LabError(Exception):
    """A request the lab refuses, with a message meant for the agent."""


def settings(cfg: dict) -> dict:
    lab = cfg.get("lab") or {}
    out = {**DEFAULTS, **{k: v for k, v in lab.items() if k not in ("gate", "walk_forward")}}
    out["gate"] = {**DEFAULTS["gate"], **(lab.get("gate") or {})}
    out["walk_forward"] = {**DEFAULTS["walk_forward"], **(lab.get("walk_forward") or {})}
    return out


def lab_config(cfg: dict) -> dict:
    """The config the lab works with: `lab.instruments`, when set, replaces the main
    instrument list (which stays the paper bot's). Safe to call twice."""
    if cfg.get("_lab_config"):
        return cfg
    insts = (cfg.get("lab") or {}).get("instruments")
    return {**cfg, "instruments": insts or cfg["instruments"], "_lab_config": True,
            "_main_instruments": cfg["instruments"]}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ===================================================================== data ==
def _snapshot_frame(ticker: str) -> pd.DataFrame | None:
    safe = ticker.replace("=", "_").replace("^", "_")
    files = sorted(SNAPSHOT_DIR.glob(f"{safe}_*.csv"), key=lambda p: p.stat().st_mtime)
    return pd.read_csv(files[-1], index_col=0, parse_dates=True) if files else None


def data_source(requested: str = "auto") -> str:
    """auto = the snapshot if there is one, else the app's Yahoo cache."""
    if requested != "auto":
        return requested
    return "snapshot" if any(SNAPSHOT_DIR.glob("*.csv")) else "yahoo"


def load_data(cfg: dict, source: str = "auto") -> tuple[dict, pd.Series | None, str]:
    """({ticker: OHLC}, EURUSD or None, source used) for every instrument in cfg."""
    source = data_source(source)
    bt = cfg["backtest"]
    tickers = [i["yahoo"] for i in cfg["instruments"]]
    needs_fx = any(i["venue"] == "US" for i in cfg["instruments"])
    if source == "demo":
        get = lambda t: demo_prices(t, bt["start"], bt["end"])  # noqa: E731
    elif source == "snapshot":
        def get(t):
            df = _snapshot_frame(t)
            if df is None:
                raise LabError(f"No data for {t} in {SNAPSHOT_DIR}/. Make a new snapshot on the NAS (lab snapshot).")
            return df.loc[pd.Timestamp(bt["start"]):]
    elif source == "yahoo":
        from .data import load_prices
        get = lambda t: load_prices(t, bt["start"], bt["end"])  # noqa: E731
    else:
        raise LabError("data must be auto, snapshot, yahoo or demo")
    prices = {t: get(t) for t in tickers}
    fx = get(FX_TICKER)["Close"] if needs_fx else None
    return prices, fx, source


def periods(prices: dict, holdout_years: float, embargo_months: int = 0) -> dict:
    """Research period, embargo gap and locked holdout period, from the data on hand."""
    first = max(df.index[0] for df in prices.values())
    last = min(df.index[-1] for df in prices.values())
    split = last - pd.DateOffset(months=int(round(holdout_years * 12)))
    research_end = split - pd.DateOffset(months=int(embargo_months or 0))
    if research_end <= first + pd.DateOffset(years=3):
        raise LabError("Not enough history for a research period of at least 3 years plus the embargo and holdout.")
    return dict(first=first, research_end=research_end, holdout_start=split + pd.Timedelta(days=1), last=last,
                embargo_months=int(embargo_months or 0))


class Data:
    """Prices split into what the lab may see (research) and the locked holdout."""

    def __init__(self, cfg: dict, source: str = "auto"):
        cfg = lab_config(cfg)
        self.cfg = cfg
        self.full, self.fx_full, self.source = load_data(cfg, source)
        st = settings(cfg)
        self.p = periods(self.full, st["holdout_years"], st["embargo_months"])
        end = self.p["research_end"]
        self.research = {t: df.loc[:end] for t, df in self.full.items()}
        self.fx = self.fx_full.loc[:end] if self.fx_full is not None else None
        rcp.set_market(self.research)

    def describe(self) -> dict:
        f = lambda d: str(d.date())  # noqa: E731
        out = dict(data=self.source, research_period=f"{f(self.p['first'])} to {f(self.p['research_end'])}")
        if self.p.get("embargo_months"):
            out["embargo"] = (f"{self.p['embargo_months']} months after the research period, unused "
                              "(a gap so slow indicators can't reach into the holdout)")
        return dict(**out, holdout_period=f"{f(self.p['holdout_start'])} to {f(self.p['last'])} (locked)",
                    instruments={i["yahoo"]: f"{i['name']} ({i['kind']})" for i in self.cfg["instruments"]})


# =================================================================== drafts ==
def _dfile(name: str, v: int) -> Path:
    return ROOT / "drafts" / name / f"v{v:03d}.yaml"


def draft_names() -> list[str]:
    d = ROOT / "drafts"
    return sorted(p.name for p in d.iterdir() if p.is_dir() and any(p.glob("v*.yaml"))) if d.exists() else []


def draft_versions(name: str) -> list[int]:
    return sorted(int(p.stem[1:]) for p in (ROOT / "drafts" / name).glob("v[0-9][0-9][0-9].yaml"))


def is_draft(ref: str) -> bool:
    return ref.startswith("lab:")


def resolve(ref: str) -> str:
    if not is_draft(ref):
        return library.resolve(ref)
    body = ref[4:]
    if "/" in body:
        return ref
    vs = draft_versions(body)
    if not vs:
        raise LabError(f"No lab draft called {body!r}")
    return f"lab:{body}/v{vs[-1]:03d}"


def load(ref: str) -> dict:
    """A lab draft (lab:name/vNNN) or a library version (name/vNNN), ready for the engine."""
    ref = resolve(ref)
    if not is_draft(ref):
        try:
            spec = library.load(ref)
        except KeyError as e:
            raise LabError(str(e)) from None
        spec.setdefault("family", f"library:{ref.split('/')[0]}")
        return spec
    name, v = ref[4:].split("/")
    path = _dfile(name, int(v[1:]))
    if not path.exists():
        raise LabError(f"No lab draft {ref}")
    spec = read_yaml(path)
    spec["ref"] = ref
    spec["params"] = dict(spec.get("params") or {})
    if spec.get("recipe"):
        spec["params"]["_recipe"] = spec["recipe"]
    return spec


def _clean_recipe(recipe: dict) -> tuple[dict, dict]:
    """Split a recipe's params out (they live in the version's params, like other strategies)."""
    recipe = dict(recipe)
    params = dict(recipe.pop("params", None) or {})
    return recipe, params


def save_draft(name: str, *, recipe: dict | None = None, base: str | None = None, params: dict | None = None,
               parent: str | None = None, notes: str = "", sweep_grid: dict | None = None,
               instruments: list[str] | None = None, agent: str = "unknown") -> dict:
    """Create the next version of a draft. With `parent`, start from that draft or library
    version and change only what is given. Returns {ref, problems: []}."""
    if not NAME_RE.match(name or ""):
        raise LabError("Name: lowercase letters, digits, - and _ (max 49 characters).")
    start: dict = {}
    if parent:
        p = load(parent)
        start = dict(base=p["base"], recipe=p.get("recipe"), params=library.plain_params(p["params"]),
                     sweep=p.get("sweep"), instruments=p.get("instruments"),
                     family=p.get("family") or (p["ref"][4:].split("/")[0] if is_draft(p["ref"]) else f"library:{p['ref'].split('/')[0]}"))
    if recipe is not None:
        recipe, rparams = _clean_recipe(recipe)
        base = "recipe"
        params = {**rparams, **(params or {})}
    else:
        recipe = start.get("recipe")
    base = base or start.get("base") or ("recipe" if recipe else None)
    if base is None:
        raise LabError("Give a recipe, or a base strategy with params, or a parent to start from.")
    if base not in STRATEGIES or base == "buy_and_hold":
        raise LabError(f"Unknown base {base!r}. Bases: {sorted(set(STRATEGIES) - {'buy_and_hold'})}")
    merged = {**(start.get("params") or {}), **(params or {})}
    if base == "recipe":
        if not recipe:
            raise LabError("A recipe draft needs its recipe.")
        problems = rcp.check(recipe, merged)
    else:
        allowed = set(param_specs(base))
        unknown = set(merged) - allowed
        problems = [f"Unknown params for {base}: {sorted(unknown)} (allowed: {sorted(allowed)})"] if unknown else []
        merged = {**{k: v for k, v in (library.load(base).get("params", {}) if base in library.names() else {}).items()
                     if k in allowed}, **merged}
        recipe = None
    if problems:
        raise LabError("Draft not saved: " + "; ".join(problems))
    grid = sweep_grid if sweep_grid is not None else start.get("sweep")
    if grid:
        bad = [k for k in grid if k not in merged]
        if bad:
            raise LabError(f"sweep refers to unknown params {bad}")
    folder = ROOT / "drafts" / name
    folder.mkdir(parents=True, exist_ok=True)
    v = (draft_versions(name) or [0])[-1] + 1
    family = start.get("family", name) if parent else name
    spec = dict(name=name, version=v, kind="recipe" if base == "recipe" else "base", base=base,
                parent=resolve(parent) if parent else None, family=family, created=_now(), agent=agent,
                notes=notes, params=merged)
    if recipe:
        spec["recipe"] = recipe
    if grid:
        spec["sweep"] = {k: list(vs) for k, vs in grid.items()}
    if instruments or start.get("instruments"):
        spec["instruments"] = list(instruments or start.get("instruments"))
    _dfile(name, v).write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return dict(ref=f"lab:{name}/v{v:03d}", family=family)


def list_all() -> dict:
    """Lab drafts and library strategies with their latest result on the research period."""
    exp = experiments()
    drafts = []
    for n in draft_names():
        for v in draft_versions(n):
            ref = f"lab:{n}/v{v:03d}"
            s = load(ref)
            row = dict(ref=ref, family=s.get("family"), base=s["base"], agent=s.get("agent"),
                       notes=s.get("notes"), params=library.plain_params(s["params"]))
            if not exp.empty and (exp["ref"] == ref).any():
                last = exp[(exp["ref"] == ref) & (exp["kind"] == "backtest")]
                if len(last):
                    r = last.iloc[-1]
                    row.update(cagr_after_tax_pct=r["cagr_after_tax_pct"], sharpe=r["sharpe"],
                               max_drawdown_pct=r["max_drawdown_pct"], round_trips=r["round_trips"], data=r["data"],
                               instruments=r.get("universe") if isinstance(r.get("universe"), str)
                               else "SXR8, SAP, AAPL, MSFT (before 1.7)")
            drafts.append(row)
    lib = [dict(ref=r, base=library.load(r)["base"], notes=library.load(r).get("notes"),
                crystallized=bool(library.load(r).get("crystallized")))
           for r in library.latest_refs()]
    return dict(drafts=drafts, library=lib)


# ============================================================ bookkeeping ==
def _append_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, mode="a", header=not path.exists(), index=False)


def experiments() -> pd.DataFrame:
    p = ROOT / "experiments.csv"
    return pd.read_csv(p) if p.exists() else pd.DataFrame()


def holdout_log() -> pd.DataFrame:
    p = ROOT / "holdout_log.csv"
    return pd.read_csv(p) if p.exists() else pd.DataFrame()


def _fp(spec: dict) -> str:
    rec = spec["params"].get("_recipe") or {"base": spec["base"]}
    return rcp.fingerprint(rec, library.plain_params(spec["params"]))


def budget_left(cfg: dict, agent: str) -> int:
    exp = experiments()
    today = datetime.now().strftime("%Y-%m-%d")
    if exp.empty:
        return int(settings(cfg)["daily_backtest_budget"])
    mine = exp[(exp["date"].astype(str).str[:10] == today) & (exp["agent"] == agent)]
    used = int(mine["runs"].fillna(1).sum()) if "runs" in mine else len(mine)
    return int(settings(cfg)["daily_backtest_budget"]) - used


def _spend(cfg: dict, agent: str, n: int) -> None:
    left = budget_left(cfg, agent)
    if n > left:
        raise LabError(f"Daily backtest budget: {left} left today for {agent}, this needs {n}. "
                       "Try fewer sweep values, or continue tomorrow.")


def universe(cfg: dict, spec: dict | None = None) -> str:
    """The instrument set a test ran on, e.g. "4GLD.DE,EUNH.DE,...". Tries and holdout looks
    are only compared within the same set."""
    c = _cfg_for(lab_config(cfg), spec or {})
    return ",".join(sorted(i["yahoo"] for i in c["instruments"]))


def _with_universe(df: pd.DataFrame, cfg: dict) -> pd.Series:
    """Universe per logged row; rows from before v1.7 ran on the main instrument list."""
    old = ",".join(sorted(i["yahoo"] for i in lab_config(cfg)["_main_instruments"]))
    return df["universe"].fillna(old) if "universe" in df else pd.Series(old, index=df.index)


def _log(spec: dict, agent: str, kind: str, data: Data, m: dict, runs: int = 1) -> None:
    _append_csv(ROOT / "experiments.csv", [dict(
        date=_now(), agent=agent, kind=kind, runs=runs, ref=spec["ref"], family=spec.get("family", ""),
        universe=universe(data.cfg, spec),
        fingerprint=_fp(spec), params=json.dumps(library.plain_params(spec["params"]), sort_keys=True, default=str),
        data=data.source, **{k: (round(float(m[k]), 4) if k in m else None) for k in
                             ("cagr_after_tax_pct", "return_after_tax_pct", "sharpe", "max_drawdown_pct",
                              "round_trips", "fees_eur", "tax_eur")})])


def journal(agent: str, text: str, ref: str | None = None) -> dict:
    if not text or len(text) > 4000:
        raise LabError("Journal entries need text, at most 4000 characters.")
    entry = dict(date=_now(), agent=agent, ref=ref, text=text)
    (ROOT).mkdir(parents=True, exist_ok=True)
    with open(ROOT / "journal.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_journal(limit: int = 50, family: str | None = None) -> list[dict]:
    p = ROOT / "journal.jsonl"
    if not p.exists():
        return []
    entries = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    if family:
        keep = []
        for e in entries:
            try:
                if e.get("ref") and load(e["ref"]).get("family") == family:
                    keep.append(e)
            except LabError:
                pass
        entries = keep
    return entries[-limit:]


# =================================================================== tests ==
def _cfg_for(cfg: dict, spec: dict) -> dict:
    """The config with only the instruments the draft targets (all if it names none)."""
    want = spec.get("instruments")
    if not want:
        return cfg
    insts = [i for i in cfg["instruments"] if i["yahoo"] in want]
    if not insts:
        raise LabError(f"None of {want} is in config instruments {[i['yahoo'] for i in cfg['instruments']]}")
    return {**cfg, "instruments": insts}


def _engine_spec(spec: dict) -> dict:
    return dict(ref=spec["ref"], base=spec["base"], params=spec["params"])


def backtest(cfg: dict, refs: list[str], agent: str, data: Data | None = None, write_report: bool = True) -> dict:
    """Backtest drafts or library versions on the research period, next to buy-and-hold."""
    cfg = lab_config(cfg)
    data = data or Data(cfg)
    specs = [load(r) for r in refs]
    _spend(cfg, agent, len(specs))
    end = data.p["research_end"]
    rows, results = [], []
    for s in specs + [dict(BENCHMARK, family="benchmark")]:
        c = _cfg_for(cfg, s if s["ref"] != "buy_and_hold" else (specs[0] if len(specs) == 1 else {}))
        try:
            m = evaluate(c, data.research, data.fx, _engine_spec(s), None, end)
        except (ValueError, KeyError) as e:
            raise LabError(f"{s['ref']}: {e}") from None
        if s["ref"] != "buy_and_hold":
            _log(s, agent, "backtest", data, m)
        rows.append(dict(ref=s["ref"], **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in m.items()
                                          if k not in ("start", "end")}))
        if write_report:
            results.append(run(c, data.research, data.fx, _engine_spec(s), None, end))
    out = dict(**data.describe(), results=rows, budget_left_today=budget_left(cfg, agent))
    if write_report and results:
        from .report import summarise
        folder = ROOT / "runs" / f"{datetime.now():%Y-%m-%d_%H%M%S}_{library.file_safe(specs[0]['ref'].replace('lab:', ''))}"
        summarise(results, cfg, folder, data=data.source, record=False)
        trades = results[0]["trades"]
        out["report_folder"] = str(folder)
        out["recent_trades"] = trades.tail(10).astype(str).to_dict("records") if len(trades) else []
    return out


def auto_grid(spec: dict, n: int = 5, max_params: int = 2) -> dict:
    """Values around the current settings, for robustness checks when the draft gives no sweep."""
    if spec.get("sweep"):
        return {k: list(v) for k, v in spec["sweep"].items()}
    specs = param_specs(spec["base"], spec["params"])
    grid = {}
    for k, (lo, hi, step, _) in specs.items():
        if isinstance(lo, list) or len(grid) >= max_params:
            continue
        v = spec["params"].get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v == 0:
            continue
        factors = np.linspace(0.6, 1.4, n)
        if isinstance(v, int):
            vals = sorted({max(int(lo), min(int(hi), int(round(v * f)))) for f in factors})
            if len(vals) < 3:
                continue
        else:
            vals = sorted({round(max(lo, min(hi, v * f)), 4) for f in factors})
        if v not in vals:
            vals = sorted(set(vals) | {v})
        grid[k] = vals
    return grid


def _valid_combo_count(spec: dict, grid: dict) -> int:
    from .validation import combos
    return len(combos(spec["base"], spec["params"], grid))


def run_sweep(cfg: dict, ref: str, agent: str, grid: dict | None = None, data: Data | None = None) -> dict:
    cfg = lab_config(cfg)
    data = data or Data(cfg)
    spec = load(ref)
    grid = grid or auto_grid(spec)
    if not grid:
        raise LabError("No numeric params to sweep. Give a grid such as {\"period\": [10, 20, 30]}.")
    _spend(cfg, agent, _valid_combo_count(spec, grid))
    c = _cfg_for(cfg, spec)
    res = sweep(c, data.research, data.fx, _engine_spec(spec), grid, None, data.p["research_end"])
    for _, r in res.iterrows():
        trial = dict(spec, params={**spec["params"], **{k: _py(r[k]) for k in grid}})
        _log(trial, agent, "sweep", data, r.to_dict())
    bh = evaluate(c, data.research, data.fx, BENCHMARK, None, data.p["research_end"])[METRIC]
    rob = robustness(res, grid, METRIC, spec["params"], bh)
    return dict(**data.describe(), grid=grid, robustness=_plain(rob), buy_hold_score=round(bh, 2),
                table=res.round(3).astype(object).where(res.notna(), None).to_dict("records"),
                budget_left_today=budget_left(cfg, agent))


def run_walk_forward(cfg: dict, ref: str, agent: str, grid: dict | None = None, data: Data | None = None) -> dict:
    cfg = lab_config(cfg)
    data = data or Data(cfg)
    spec = load(ref)
    grid = grid or auto_grid(spec)
    if not grid:
        raise LabError("Walk-forward re-tunes params; this draft has none to vary.")
    st = settings(cfg)["walk_forward"]
    c = _cfg_for(cfg, spec)
    from .validation import folds
    first, last = data.p["first"], data.p["research_end"]
    n_windows = len(folds(first, last, st["train_years"], st["test_years"]))
    cost = n_windows * (_valid_combo_count(spec, grid) + 2)
    _spend(cfg, agent, cost)
    table, summary = walk_forward(c, data.research, data.fx, _engine_spec(spec), grid, METRIC,
                                  st["train_years"], st["test_years"])
    _log(spec, agent, "walk_forward", data, dict(cagr_after_tax_pct=summary["tuned_cagr_after_tax_pct"]), runs=cost)
    share = float((table["tuned_return_after_tax_pct"] > 0).mean())
    beat = float((table["tuned_return_after_tax_pct"] > table["buy_hold_return_after_tax_pct"]).mean())
    return dict(**data.describe(), grid=grid, summary=_plain(summary), positive_window_share=round(share, 2),
                beats_buy_hold_share=round(beat, 2), windows=table.round(2).to_dict("records"),
                budget_left_today=budget_left(cfg, agent))


def compare(cfg: dict, refs: list[str], agent: str, data: Data | None = None) -> dict:
    out = backtest(cfg, refs, agent, data, write_report=False)
    out["results"] = sorted(out["results"], key=lambda r: -(r.get(METRIC) or -1e9))
    return out


# ============================================================ crystallize ==
def _py(x):
    return x.item() if hasattr(x, "item") else x


def _plain(d: dict) -> dict:
    return {k: (_plain(v) if isinstance(v, dict) else round(_py(v), 4) if isinstance(_py(v), float) else _py(v))
            for k, v in d.items()}


def deflated_sharpe(returns: pd.Series, trial_sharpes: list[float]) -> dict:
    """Probability that the true Sharpe is above what the best of N random tries would show
    (Bailey and López de Prado, 2014). Sharpe ratios here are daily, not annualised."""
    r = returns.dropna()
    t = len(r)
    if t < 30 or r.std() == 0:
        return dict(dsr=0.0, trials=len(trial_sharpes), sharpe=0.0, threshold=0.0)
    sr = float(r.mean() / r.std())
    skew = float(r.skew())
    kurt = float(r.kurt()) + 3.0
    n = max(1, len(trial_sharpes))
    if n > 1:
        var = float(np.var(trial_sharpes, ddof=1))
        nd = statistics.NormalDist()
        g = 0.5772156649
        sr0 = math.sqrt(var) * ((1 - g) * nd.inv_cdf(1 - 1 / n) + g * nd.inv_cdf(1 - 1 / (n * math.e)))
    else:
        sr0 = 0.0
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr ** 2))
    z = (sr - sr0) * math.sqrt(t - 1) / denom
    return dict(dsr=statistics.NormalDist().cdf(z), trials=n, sharpe=sr * math.sqrt(252),
                threshold=sr0 * math.sqrt(252))


def _family_trials(family: str | list[str], data_source: str, cfg: dict, uni: str) -> list[float]:
    exp = experiments()
    if exp.empty:
        return []
    fams = [family] if isinstance(family, str) else list(family)
    e = exp[exp["family"].isin(fams) & (exp["data"] == data_source) & exp["kind"].isin(["backtest", "sweep"])
            & (_with_universe(exp, cfg) == uni)]
    e = e.dropna(subset=["sharpe"]).drop_duplicates("fingerprint", keep="last")
    return [float(s) / math.sqrt(252) for s in e["sharpe"]]


def _in_market(spec: dict, c: dict, data: Data) -> np.ndarray | None:
    """Days in the market (1/0) per instrument over the research period, stacked."""
    from .strategies import signal_for
    parts = []
    for inst in c["instruments"]:
        df = data.research.get(inst["yahoo"])
        if df is None:
            return None
        try:
            parts.append((signal_for(spec["base"], df, spec["params"]).fillna(0).to_numpy() > 0))
        except (ValueError, KeyError):
            return None
    return np.concatenate(parts) if parts else None


def look_alikes(cfg: dict, spec: dict, data: Data) -> list[dict]:
    """Other families whose latest tested version is in the market on almost the same days
    as `spec` (overlap = shared market days / market days of either, on the same instruments).
    Their tries and holdout looks count as this family's: a renamed idea is the same idea."""
    cfg = lab_config(cfg)
    exp = experiments()
    if exp.empty or "family" not in exp:
        return []
    threshold = float(settings(cfg)["gate"]["look_alike_overlap"])
    c = _cfg_for(cfg, spec)
    uni = universe(cfg, spec)
    mine = _in_market(spec, c, data)
    if mine is None or not mine.any():
        return []
    e = exp[(exp["data"] == data.source) & (_with_universe(exp, cfg) == uni) & (exp["family"] != spec.get("family"))]
    out = []
    for fam, rows in e.groupby("family"):
        ref = str(rows["ref"].iloc[-1])
        try:
            other = load(ref)
        except LabError:
            continue
        theirs = _in_market(other, c, data)
        if theirs is None or len(theirs) != len(mine) or not theirs.any():
            continue
        overlap = float((mine & theirs).sum() / (mine | theirs).sum())
        if overlap >= threshold:
            out.append(dict(family=str(fam), ref=ref, overlap=round(overlap, 3)))
    return sorted(out, key=lambda r: -r["overlap"])


def gate_checks(cfg: dict, ref: str, agent: str, data: Data | None = None) -> dict:
    """Every gate check except the holdout. Safe to run as often as the budget allows."""
    cfg = lab_config(cfg)
    data = data or Data(cfg)
    st = settings(cfg)
    g = st["gate"]
    spec = load(ref)
    c = _cfg_for(cfg, spec)
    end = data.p["research_end"]
    checks = []

    def add(name, passed, value, need):
        checks.append(dict(check=name, passed=bool(passed), value=value, needed=need))

    if spec["base"] == "recipe":
        problems = rcp.check(spec["params"]["_recipe"], spec["params"])
        add("automatable", not problems, "; ".join(problems) or "recipe ok", "valid recipe, no manual steps")
    else:
        add("automatable", spec["base"] in STRATEGIES, spec["base"], "built-in base")
    _spend(cfg, agent, 1)
    r = run(c, data.research, data.fx, _engine_spec(spec), None, end)
    m = evaluate(c, data.research, data.fx, _engine_spec(spec), None, end)
    _log(spec, agent, "gate", data, m)
    add("enough trades", m["round_trips"] >= g["min_round_trips"], m["round_trips"], f">= {g['min_round_trips']} round trips")
    sl = r["sleeves"]
    pos = int((sl.iloc[-1] / sl.iloc[0] > 1).sum())
    need_pos = min(int(g["min_positive_instruments"]), sl.shape[1])
    add("works on several instruments", pos >= need_pos, f"{pos} of {sl.shape[1]} positive", f">= {need_pos}")
    alikes = look_alikes(cfg, spec, data)
    fams = [spec.get("family", "")] + [a["family"] for a in alikes]
    trials = _family_trials(fams, data.source, cfg, universe(cfg, spec))
    ds = deflated_sharpe(r["equity"].pct_change(), trials)
    also = f", incl. look-alike families {', '.join(a['family'] for a in alikes)}" if alikes else ""
    add("deflated Sharpe", ds["dsr"] >= g["deflated_sharpe_confidence"],
        f"{ds['dsr']:.3f} (Sharpe {ds['sharpe']:.2f}, luck threshold {ds['threshold']:.2f}, {ds['trials']} tries{also})",
        f">= {g['deflated_sharpe_confidence']}")
    grid = auto_grid(spec)
    if grid:
        sw = run_sweep(cfg, ref, agent, grid, data)
        rob = sw["robustness"]
        cur, nb = rob.get("current_score"), rob.get("current_neighbourhood")
        keep = (nb / cur) if cur and cur > 0 and nb is not None else 0.0
        add("robust to nearby settings", keep >= g["robustness_keep"],
            f"neighbours keep {keep:.0%} ({nb if nb is None else round(nb, 2)} vs {cur if cur is None else round(cur, 2)} %/yr)",
            f">= {g['robustness_keep']:.0%}")
        try:
            wf = run_walk_forward(cfg, ref, agent, grid, data)
            add("walk-forward", wf["positive_window_share"] >= g["walk_forward_positive_share"],
                f"{wf['positive_window_share']:.0%} of {len(wf['windows'])} test windows positive after tax",
                f">= {g['walk_forward_positive_share']:.0%}")
        except ValueError as e:
            add("walk-forward", False, str(e), "enough data")
    else:
        add("robust to nearby settings", False, "no numeric params to vary", "params to test")
        add("walk-forward", False, "no numeric params to re-tune", "params to test")
    return dict(ref=spec["ref"], **data.describe(), research=_plain({k: v for k, v in m.items() if k not in ("start", "end")}),
                look_alikes=alikes, checks=checks, passed=all(c["passed"] for c in checks), budget_left_today=budget_left(cfg, agent))


def lineage(ref: str) -> list[dict]:
    """The draft and its ancestors in the lab, oldest first, with their latest research result."""
    exp = experiments()
    out, seen = [], set()
    while ref and is_draft(ref) and ref not in seen:
        seen.add(ref)
        try:
            s = load(ref)
        except LabError:
            break
        row = dict(ref=s["ref"], notes=s.get("notes") or "")
        if not exp.empty:
            e = exp[(exp["ref"] == s["ref"]) & (exp["kind"].isin(["backtest", "gate"]))]
            if len(e):
                row.update(cagr=round(float(e.iloc[-1]["cagr_after_tax_pct"]), 2),
                           trades=int(e.iloc[-1]["round_trips"]))
        out.append(row)
        ref = s.get("parent")
    return out[::-1]


def crystallize(cfg: dict, ref: str, agent: str, name: str | None = None, notes: str = "",
                data: Data | None = None, explanation: dict | None = None) -> dict:
    """Run the full gate, including one look at the locked holdout. If everything passes,
    freeze the draft into strategies/<name>/vNNN.yaml with a report card and a strategy
    brief built from `explanation` (required; see tradebot/brief.py FIELDS)."""
    cfg = lab_config(cfg)
    problems = brief.check(explanation)
    if problems:
        raise LabError("Explain the strategy first (it becomes the brief Tom reads). " + " | ".join(problems))
    data = data or Data(cfg)
    st = settings(cfg)
    g = st["gate"]
    spec = load(ref)
    if not is_draft(spec["ref"]):
        raise LabError("Only lab drafts can be crystallized. Fork the library version into a draft first.")
    if data.source == "demo" and not st["allow_demo_crystallize"]:
        raise LabError("Demo prices are random numbers; crystallize needs real data (snapshot or yahoo).")
    target = name or spec["name"]
    if not NAME_RE.match(target):
        raise LabError("Name: lowercase letters, digits, - and _.")
    if target in library.names():
        existing = library.load(target)
        if (existing.get("crystallized") or {}).get("family") != spec.get("family"):
            raise LabError(f"The library already has a strategy called {target!r} that isn't from this family. Pick another name.")
    fp = _fp(spec)
    log = holdout_log()
    if not log.empty:
        same = log[log["data"] == data.source]
        uni = universe(cfg, spec)
        same_uni = same[_with_universe(same, cfg) == uni]
        if (same_uni["fingerprint"] == fp).any():
            raise LabError("This exact recipe and settings already had its look at the holdout. Change the idea, not just retry.")
        fams = [spec.get("family")] + [a["family"] for a in look_alikes(cfg, spec, data)]
        used = int(same["family"].isin(fams).sum())
        if used >= st["max_holdout_attempts"]:
            who = f"Family {spec.get('family')}" + (" and its look-alikes " + ", ".join(fams[1:]) if len(fams) > 1 else "")
            raise LabError(f"{who} used {used} holdout attempts. Start a genuinely new idea.")

    pre = gate_checks(cfg, ref, agent, data)
    if not pre["passed"]:
        return dict(pre, crystallized=False, holdout="not used: fix the failed checks first (the holdout stays unspent)")

    # ---- the one look at the holdout
    c = _cfg_for(cfg, spec)
    rcp.set_market(data.full)
    try:
        hs, he = data.p["holdout_start"], data.p["last"]
        h = evaluate(c, data.full, data.fx_full, _engine_spec(spec), hs, he)
        b = evaluate(c, data.full, data.fx_full, BENCHMARK, hs, he)
        rb = evaluate(c, data.research, data.fx, BENCHMARK, None, data.p["research_end"])
    finally:
        rcp.set_market(data.research)
    better = h[METRIC] > b[METRIC]
    safer = (h[METRIC] >= b[METRIC] - g["similar_return_pct"]
             and abs(h["max_drawdown_pct"]) <= (1 - g["drawdown_reduction"]) * abs(b["max_drawdown_pct"]))
    passed = bool(better or safer)
    _append_csv(ROOT / "holdout_log.csv", [dict(
        date=_now(), agent=agent, ref=spec["ref"], family=spec.get("family"), fingerprint=fp, data=data.source,
        universe=universe(cfg, spec), passed=passed, cagr_after_tax_pct=round(h[METRIC], 3), buy_hold_cagr_after_tax_pct=round(b[METRIC], 3),
        max_drawdown_pct=round(h["max_drawdown_pct"], 2), buy_hold_max_drawdown_pct=round(b["max_drawdown_pct"], 2))])
    checks = pre["checks"] + [dict(
        check="beats buy-and-hold on the locked holdout", passed=passed,
        value=(f"{h[METRIC]:.2f} %/yr after tax vs {b[METRIC]:.2f}; max drawdown {h['max_drawdown_pct']:.1f}% "
               f"vs {b['max_drawdown_pct']:.1f}%"),
        needed=f"higher after-tax return, or within {g['similar_return_pct']} points with "
               f"{g['drawdown_reduction']:.0%} smaller drawdown")]
    result = dict(pre, checks=checks, holdout=_plain({k: v for k, v in h.items() if k not in ("start", "end")}),
                  holdout_buy_hold=_plain({k: v for k, v in b.items() if k not in ("start", "end")}),
                  research_buy_hold=_plain({k: v for k, v in rb.items() if k not in ("start", "end")}))
    if not passed:
        return dict(result, passed=False, crystallized=False)

    # ---- freeze into the library
    folder = library.ROOT / target
    folder.mkdir(parents=True, exist_ok=True)
    v = (library.versions(target) or [0])[-1] + 1
    frozen = dict(name=target, version=v, base=spec["base"], parent=spec["ref"], created=_now(),
                  notes=notes or spec.get("notes") or "", params=library.plain_params(spec["params"]))
    if spec.get("recipe"):
        frozen["recipe"] = spec["recipe"]
    if spec.get("instruments"):
        frozen["instruments"] = spec["instruments"]
    frozen["crystallized"] = dict(date=_now(), agent=agent, family=spec.get("family"), data=data.source,
                                  research=data.describe()["research_period"],
                                  holdout=data.describe()["holdout_period"].replace(" (locked)", ""),
                                  checks={c_["check"]: c_["value"] for c_ in checks},
                                  headline=explanation["headline"].strip(),
                                  tested_on=[i["yahoo"] for i in c["instruments"]])
    (folder / f"v{v:03d}.yaml").write_text(yaml.safe_dump(frozen, sort_keys=False, allow_unicode=True), encoding="utf-8")
    new_ref = f"{target}/v{v:03d}"
    card = report_card(new_ref, spec, result)
    (folder / f"v{v:03d}_report.md").write_text(card, encoding="utf-8")
    doc = brief.render(new_ref, spec, explanation, dict(result, date=frozen["created"]), lineage(spec["ref"]))
    (folder / f"v{v:03d}_brief.md").write_text(doc, encoding="utf-8")
    journal(agent, f"Crystallized {spec['ref']} as {new_ref}.", spec["ref"])
    return dict(result, passed=True, crystallized=True, library_ref=new_ref,
                brief=str(folder / f"v{v:03d}_brief.md"),
                next_step="Tom can now put it on the paper account from the app (Bots & agents > Paper bot, or the AI lab tab).")


def report_card(new_ref: str, spec: dict, result: dict) -> str:
    lines = [f"# {new_ref}: report card", "",
             f"Crystallized {_now()} from `{spec['ref']}` (family `{spec.get('family')}`, agent {spec.get('agent')}).",
             f"Data: {result['data']}. Research period {result['research_period']}; "
             f"holdout {result['holdout_period'].replace(' (locked)', '')}.",
             "", "## Gate", "", "| Check | Result | Needed | Pass |", "| --- | --- | --- | --- |"]
    for c in result["checks"]:
        lines.append(f"| {c['check']} | {c['value']} | {c['needed']} | {'yes' if c['passed'] else 'no'} |")
    lines += ["", "## Rules", "", "```yaml",
              yaml.safe_dump(dict(params=library.plain_params(spec["params"]), **({"recipe": spec["recipe"]} if spec.get("recipe") else {"base": spec["base"]})),
                             sort_keys=False, allow_unicode=True).rstrip(), "```", ""]
    notes = read_journal(200, spec.get("family"))
    if notes:
        lines += ["## Lab journal", ""] + [f"- {e['date']} ({e['agent']}): {e['text']}" for e in notes] + [""]
    return "\n".join(lines)


# ================================================================ snapshot ==
def make_snapshot(cache_dir: Path = Path("data_cache"), out: Path = Path("lab_data_snapshot.zip")) -> Path:
    """Zip the app's price cache so agents without internet access to Yahoo can use real data."""
    import zipfile
    files = sorted(cache_dir.glob("*.csv"))
    if not files:
        raise LabError(f"No price files in {cache_dir}/. Run a backtest on real data first.")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.name)
    return out


def load_snapshot(zip_path: Path) -> list[str]:
    """Unpack a snapshot into lab_data/ (CSV files only)."""
    import zipfile
    SNAPSHOT_DIR.mkdir(exist_ok=True)
    names = []
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            base = Path(info.filename).name
            if not re.fullmatch(r"[A-Za-z0-9._\-]+\.csv", base):
                continue
            (SNAPSHOT_DIR / base).write_bytes(z.read(info))
            names.append(base)
    return names
