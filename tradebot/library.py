"""Strategy library: one folder per strategy, one YAML file per version.

    strategies/
      sma_crossover/
        v001.yaml        the preloaded version
        v002.yaml        your tweak, saved from the app
        results.csv      every backtest run of every version, for comparison
      my_fast_trend/     a new strategy you created from sma_crossover
        v001.yaml

A version file:
    name: sma_crossover
    version: 2
    base: sma_crossover          # which function in tradebot/strategies.py
    parent: sma_crossover/v001   # what it was tweaked from
    created: 2026-12-05 15:50
    notes: faster averages
    params: {fast: 20, slow: 100}

A reference to a version is "name/vNNN"; "name" alone means its latest version.
Saved versions are never overwritten, so every result can be traced back.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

from .strategies import STRATEGIES

ROOT = Path("strategies")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,48}$")


def _vfile(name: str, version: int) -> Path:
    return ROOT / name / f"v{version:03d}.yaml"


def names() -> list[str]:
    if not ROOT.exists():
        return []
    return sorted(p.name for p in ROOT.iterdir() if p.is_dir() and any(p.glob("v*.yaml")))


def versions(name: str) -> list[int]:
    return sorted(int(p.stem[1:]) for p in (ROOT / name).glob("v[0-9][0-9][0-9].yaml"))


def all_refs() -> list[str]:
    return [f"{n}/v{v:03d}" for n in names() for v in versions(n)]


def latest_refs() -> list[str]:
    return [f"{n}/v{versions(n)[-1]:03d}" for n in names()]


def resolve(ref: str) -> str:
    """'name' -> 'name/vNNN' (latest). 'name/vNNN' is returned unchanged."""
    if "/" in ref:
        return ref
    vs = versions(ref)
    if not vs:
        raise KeyError(f"Unknown strategy {ref!r}")
    return f"{ref}/v{vs[-1]:03d}"


def load(ref: str) -> dict:
    ref = resolve(ref)
    name, v = ref.split("/")
    path = _vfile(name, int(v[1:]))
    if not path.exists():
        raise KeyError(f"Unknown strategy version {ref!r}")
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec["ref"] = ref
    spec["params"] = dict(spec.get("params") or {})
    if spec.get("recipe"):  # rule recipe (tradebot/recipe.py): the engine gets it through the params
        spec["params"]["_recipe"] = spec["recipe"]
    if spec["base"] not in STRATEGIES:
        raise KeyError(f"{ref}: unknown base {spec['base']!r}")
    return spec


def plain_params(params: dict) -> dict:
    """Params without internal entries (such as a recipe's rules), for display."""
    return {k: v for k, v in params.items() if not str(k).startswith("_")}


def required_instruments(spec: dict) -> list[str] | None:
    """Tickers a strategy (or portfolio) was built for: its own `instruments`, or the ones
    the lab tested it on. None = no restriction recorded (the preloaded strategies)."""
    if spec.get("kind") == "portfolio":
        sets = [required_instruments(s) for s in spec.get("strategy_specs", [])]
        sets = [s for s in sets if s]
        return sorted(set().union(*sets)) if sets else None
    own = spec.get("instruments") or (spec.get("crystallized") or {}).get("tested_on")
    return sorted(own) if own else None


def instrument_mismatch(spec: dict, instruments: list[dict]) -> str | None:
    """A message if the account would trade other instruments than the strategy was tested on."""
    need = required_instruments(spec)
    have = sorted(i["yahoo"] for i in instruments)
    if need is None or need == have:
        return None
    return (f"{spec.get('ref')} was tested on {', '.join(need)}, but the paper account trades "
            f"{', '.join(have)}. Change the instruments in Settings to match, or pick another strategy.")


def label(ref: str) -> str:
    return ref.replace("/", " ")


def file_safe(ref: str) -> str:
    return ref.replace("portfolio:", "portfolio-").replace("/", "_").replace(":", "-")


def _folder(ref: str) -> tuple[Path, str]:
    """(folder of the strategy or portfolio, version) for a ref."""
    if ref.startswith("portfolio:"):
        name, v = ref[len("portfolio:"):].split("/")
        return Path("portfolios") / name, v
    name, v = ref.split("/")
    return ROOT / name, v


def save_version(name: str, base: str, params: dict, notes: str = "", parent: str | None = None) -> str:
    """Write the next version of `name` (creating the strategy if it is new). Returns its ref."""
    if not NAME_RE.match(name):
        raise ValueError("Use lowercase letters, digits, - and _ (max 49 characters).")
    if base not in STRATEGIES or base == "buy_and_hold":
        raise ValueError(f"Unknown base strategy {base!r}")
    params = dict(params)
    recipe = params.pop("_recipe", None)
    (ROOT / name).mkdir(parents=True, exist_ok=True)
    v = (versions(name) or [0])[-1] + 1
    spec = dict(name=name, version=v, base=base, parent=parent,
                created=datetime.now().strftime("%Y-%m-%d %H:%M"), notes=notes, params=params)
    if recipe:
        spec["recipe"] = recipe
    _vfile(name, v).write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return f"{name}/v{v:03d}"


def record_result(ref: str, run_folder: str, row: dict) -> None:
    """Append one backtest result to strategies/<name>/results.csv (or portfolios/...)."""
    folder, version = _folder(ref)
    path = folder / "results.csv"
    entry = pd.DataFrame([{"version": version, "run": run_folder,
                           "date": datetime.now().strftime("%Y-%m-%d %H:%M"), **row}])
    entry.to_csv(path, mode="a", header=not path.exists(), index=False)


def results(name: str, root: Path | None = None) -> pd.DataFrame:
    path = (root or ROOT) / name / "results.csv"
    return pd.read_csv(path) if path.exists() else pd.DataFrame()


def record_validation(ref: str, kind: str, run_folder: str, row: dict) -> None:
    """Append an out-of-sample check (train/test, sweep, walk-forward) to
    strategies/<name>/validation.csv. Every kind uses the same columns."""
    folder, version = _folder(ref)
    path = folder / "validation.csv"
    cols = ["version", "date", "kind", "data", "period", "metric", "in_sample", "out_of_sample",
            "buy_hold", "verdict", "details", "run"]
    entry = {c: "" for c in cols}
    entry.update(version=version, date=datetime.now().strftime("%Y-%m-%d %H:%M"),
                 kind=kind, run=run_folder, **row)
    pd.DataFrame([entry])[cols].to_csv(path, mode="a", header=not path.exists(), index=False)


def validations(name: str, root: Path | None = None) -> pd.DataFrame:
    path = (root or ROOT) / name / "validation.csv"
    return pd.read_csv(path) if path.exists() else pd.DataFrame()
