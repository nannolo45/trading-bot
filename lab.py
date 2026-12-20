#!/usr/bin/env python3
"""The strategy lab from the command line, for you and for AI agents. Prints JSON.

    python lab.py info                                   # data periods, budget, the recipe language
    python lab.py list                                   # drafts and library strategies
    python lab.py show lab:dip_buyer                     # one draft or library version
    python lab.py draft dip_buyer --recipe recipe.yaml --notes "RSI(3) dips in an uptrend"
    python lab.py draft dip_buyer --parent lab:dip_buyer --params '{"buy_below": 10}'
    python lab.py backtest lab:dip_buyer                 # research period only, next to buy-and-hold
    python lab.py sweep lab:dip_buyer --grid '{"rsi_len": [2,3,4,5]}'
    python lab.py walk-forward lab:dip_buyer
    python lab.py compare lab:dip_buyer momentum sma_crossover/v001
    python lab.py check lab:dip_buyer                    # the gate without the holdout
    python lab.py explain-template > why.yaml            # fill in: the brief Tom reads
    python lab.py crystallize lab:dip_buyer --explain why.yaml   # full gate, one look at the holdout
    python lab.py journal "Tried a 3-day RSI; too few trades on SAP" --ref lab:dip_buyer
    python lab.py gatekeeper-replay momentum/v001 lab:dip_buyer   # label past situations for the gatekeeper
    python lab.py gatekeeper-model-eval --n 60          # ask the local model (Ollama) about past weeks
    python lab.py snapshot                               # zip data_cache/ for agents without Yahoo
    python lab.py load-snapshot lab_data_snapshot.zip    # unpack it into lab_data/

Options before the command: --agent NAME (or env LAB_AGENT), --data auto|snapshot|yahoo|demo.
See docs/LAB.md.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

from tradebot import blind, lab, library, recipe
from tradebot.config import load_config


def _json_arg(text: str | None, what: str):
    if not text:
        return None
    p = Path(text)
    raw = p.read_text(encoding="utf-8") if p.suffix in (".yaml", ".yml", ".json") and p.exists() else text
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise lab.LabError(f"Can't read {what}: {e}") from None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--agent", default=os.environ.get("LAB_AGENT", "cli"))
    ap.add_argument("--data", default="auto", choices=["auto", "snapshot", "yahoo", "demo"])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    sub.add_parser("list")
    s = sub.add_parser("show"); s.add_argument("ref")
    d = sub.add_parser("draft")
    d.add_argument("name")
    d.add_argument("--recipe", help="recipe as YAML/JSON text or a .yaml/.json file")
    d.add_argument("--base", help="a built-in base instead of a recipe, e.g. momentum")
    d.add_argument("--params", help="params as JSON/YAML")
    d.add_argument("--parent", help="start from this draft or library version")
    d.add_argument("--sweep", help="grid for robustness checks, e.g. '{\"period\": [10, 20, 30]}'")
    d.add_argument("--instruments", nargs="*", help="only these tickers (default: all in config)")
    d.add_argument("--notes", default="")
    b = sub.add_parser("backtest"); b.add_argument("refs", nargs="+")
    c = sub.add_parser("compare"); c.add_argument("refs", nargs="+")
    w = sub.add_parser("sweep"); w.add_argument("ref"); w.add_argument("--grid")
    f = sub.add_parser("walk-forward"); f.add_argument("ref"); f.add_argument("--grid")
    k = sub.add_parser("check"); k.add_argument("ref")
    z = sub.add_parser("crystallize"); z.add_argument("ref"); z.add_argument("--name"); z.add_argument("--notes", default="")
    z.add_argument("--explain", required=True, help="YAML file (or text) with the explanation; see explain-template")
    sub.add_parser("explain-template")
    j = sub.add_parser("journal"); j.add_argument("text"); j.add_argument("--ref")
    r = sub.add_parser("read-journal"); r.add_argument("--limit", type=int, default=30)
    g = sub.add_parser("gatekeeper-replay", help="replay research years: what each gatekeeper action would have earned")
    g.add_argument("refs", nargs="+")
    ge = sub.add_parser("gatekeeper-model-eval", help="ask the local model (Ollama) about past weeks of the latest replay")
    ge.add_argument("--file", help="a replay file (default: the latest in lab/gatekeeper/)")
    ge.add_argument("--n", type=int, default=60, help="how many weeks to ask about")
    sub.add_parser("snapshot")
    ls = sub.add_parser("load-snapshot"); ls.add_argument("zip")
    a = ap.parse_args(argv)

    import time
    from tradebot import activity
    tool = {"draft": "draft_strategy", "check": "gate_check", "walk-forward": "walk_forward",
            "journal": "lab_journal", "info": "lab_info", "list": "list_strategies"}.get(a.cmd, a.cmd)
    ref = getattr(a, "ref", None) or (", ".join(a.refs) if getattr(a, "refs", None) else None) \
        or (f"lab:{a.name}" if a.cmd == "draft" else None)
    logged = a.cmd not in ("explain-template", "read-journal", "snapshot", "load-snapshot", "show")
    started = time.time()
    eid = activity.start(tool, a.agent, ref) if logged else None
    try:
        out = run(a)
        code = 0
    except lab.LabError as e:
        out, code = dict(error=str(e)), 2
    except (ValueError, KeyError, FileNotFoundError) as e:
        out, code = dict(error=f"{type(e).__name__}: {e}"), 2
    if eid:
        activity.finish(eid, tool, a.agent, ref, out, started)
    try:
        out = blind.mask(out, load_config(a.config))
    except (OSError, ValueError, KeyError):
        pass
    print(json.dumps(out, indent=1, default=str, ensure_ascii=False))
    return code


def run(a) -> dict:
    cfg = load_config(a.config)
    agent = a.agent
    un = lambda x: blind.unmask(x, cfg)  # noqa: E731  agents may write ASSET_k
    if a.cmd == "info":
        data = lab.Data(cfg, a.data)
        return dict(**data.describe(), agent=agent, budget_left_today=lab.budget_left(cfg, agent),
                    blind_mode=blind.note(cfg), settings=lab.settings(cfg), recipe_language=recipe.building_blocks())
    if a.cmd == "list":
        return lab.list_all()
    if a.cmd == "show":
        spec = lab.load(a.ref)
        spec["params"] = library.plain_params(spec["params"])
        return spec
    if a.cmd == "draft":
        return lab.save_draft(a.name, recipe=un(_json_arg(a.recipe, "recipe")), base=a.base,
                              params=_json_arg(a.params, "params"), parent=a.parent, notes=un(a.notes),
                              sweep_grid=_json_arg(a.sweep, "sweep"), instruments=un(a.instruments), agent=agent)
    if a.cmd == "explain-template":
        from tradebot import brief
        return brief.template()
    if a.cmd == "journal":
        return lab.journal(agent, un(a.text), a.ref)
    if a.cmd == "read-journal":
        return dict(entries=lab.read_journal(a.limit))
    if a.cmd == "snapshot":
        return dict(written=str(lab.make_snapshot()))
    if a.cmd == "load-snapshot":
        return dict(unpacked=lab.load_snapshot(Path(a.zip)), into=str(lab.SNAPSHOT_DIR))
    if a.cmd == "gatekeeper-model-eval":
        from tradebot import gatekeeper_model
        path = Path(a.file) if a.file else gatekeeper_model.latest_replay()
        if not path or not path.exists():
            raise lab.LabError("No replay yet: run gatekeeper-replay first.")
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        return dict(replay=str(path), **gatekeeper_model.evaluate(cfg, rows, a.n))
    data = lab.Data(cfg, a.data)
    if a.cmd == "backtest":
        return lab.backtest(cfg, a.refs, agent, data)
    if a.cmd == "compare":
        return lab.compare(cfg, a.refs, agent, data)
    if a.cmd == "sweep":
        return lab.run_sweep(cfg, a.ref, agent, _json_arg(a.grid, "grid"), data)
    if a.cmd == "walk-forward":
        return lab.run_walk_forward(cfg, a.ref, agent, _json_arg(a.grid, "grid"), data)
    if a.cmd == "check":
        return lab.gate_checks(cfg, a.ref, agent, data)
    if a.cmd == "gatekeeper-replay":
        from tradebot import gatekeeper
        return gatekeeper.run_replay(cfg, a.refs, data, agent)
    if a.cmd == "crystallize":
        return lab.crystallize(cfg, a.ref, agent, a.name, un(a.notes), data, un(_json_arg(a.explain, "explanation")))
    raise lab.LabError(f"Unknown command {a.cmd}")


if __name__ == "__main__":
    sys.exit(main())
