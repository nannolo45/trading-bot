"""The gatekeeper, phase 1: a local AI model gives its opinion on each situation card, in
shadow mode. It is logged next to the rules and never acted on.

The model runs on your PC with LM Studio (https://lmstudio.ai, its OpenAI-compatible
server, port 1234) or Ollama (https://ollama.com, port 11434), reached from the NAS over
your home network or Tailscale. Default: Qwen3.5 9B (LM Studio `qwen/qwen3.5-9b`, Ollama
`qwen3.5:9b`; about 6.6 GB, fits the RTX 3060's 12 GB with room to spare; the 4B is the
lighter choice). It answers with
one action from a fixed list, a confidence and a short reason, as JSON checked against a
schema. If the PC is off, the model is missing or the answer is invalid, the error is
logged and nothing else happens.

The card is shown blind: instruments become ASSET_1.., and the date and the strategy's
name are left out, so the model judges the numbers, not what it remembers about a market.

`evaluate()` scores the model on past weeks from a lab replay (lab/gatekeeper/), next to
always-proceed and the rules: the same yardstick a fine-tuned model must beat later.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import numpy as np

from . import gatekeeper

DEFAULTS = dict(
    enabled=False,                       # ask the model every morning (shadow only)
    provider="auto",                     # lmstudio, ollama, or auto (port 1234 or /v1 = LM Studio)
    url="http://localhost:11434",        # e.g. http://my-pc:1234 (LM Studio) or http://my-pc:11434 (Ollama)
    name="qwen3.5:9b",                   # LM Studio: qwen/qwen3.5-9b
    api_key="",                          # only if you switched on authentication in LM Studio
    timeout_s=180,                       # the first call loads the model into the GPU, which takes a while
    think=False,                         # Qwen's step-by-step "thinking": slower, rarely needed here
)

ACTIONS = gatekeeper.RULE_ACTIONS        # proceed, hold_buys, flag, recheck: no selling on its own

SYSTEM = """You are the gatekeeper of a small automated trading bot for a private investor. Every morning,
before the bot places its orders, you read a situation card and choose exactly one action:

- proceed: let the bot trade as its strategy says. This is the normal case.
- hold_buys: skip new buys for a week. Sells and stop-losses still happen. Use it when buying now looks
  unusually risky, for example into a fast, volatile fall.
- flag: trade as usual but alert the owner, when something looks wrong and a human should look,
  for example the strategy badly trailing buy-and-hold or the paper account drifting from the backtest.
- recheck: trade as usual but ask for the strategy to be re-tested on recent data, when it seems to have
  stopped working.

The card gives, per instrument: the strategy's signal (in or out of the market), the trade planned for today,
distance from the 50- and 200-day averages (%), 20- and 60-day returns (%), 20-day volatility (annualised %)
and its percentile over the past year, and drawdown from the 1-year high (%). For the whole book: how many
instruments are in the market, planned buys and sells, the strategy's and buy-and-hold's returns over 6 and
12 months (%), and paper-account facts when there are any (kill switch, tracking gap).

Holding buys has a cost: markets rise more often than they fall, and missed buys are missed gains. Only
deviate from proceed when the card gives a concrete reason. Answer with JSON only: the action, your
confidence from 0 to 1, and a reason of one or two plain sentences that cites the numbers you used."""

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ACTIONS},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["action", "confidence", "reason"],
}


def settings(cfg: dict) -> dict:
    s = {**DEFAULTS, **(((cfg.get("gatekeeper") or {}).get("model")) or {})}
    s["provider"] = provider(s)
    return s


def provider(s: dict) -> str:
    """lmstudio (OpenAI-compatible /v1 API) or ollama."""
    p = str(s.get("provider") or "auto").lower()
    if p in ("lmstudio", "openai"):
        return "lmstudio"
    if p == "ollama":
        return "ollama"
    url = str(s.get("url", "")).rstrip("/")
    return "lmstudio" if url.endswith(":1234") or url.endswith("/v1") else "ollama"


def _base(s: dict) -> str:
    url = s["url"].rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


def _json_in(text: str) -> dict:
    """The JSON object in a reply, ignoring any <think>...</think> text around it."""
    if "</think>" in text:
        text = text.split("</think>")[-1]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the answer")
    return json.loads(text[start:end + 1])


def blind_card(card: dict) -> dict:
    """The card as the model sees it: no date, no strategy name, instruments as ASSET_k."""
    insts = {f"ASSET_{k}": {f: v for f, v in facts.items() if f != "name"}
             for k, facts in enumerate(card["instruments"].values(), start=1)}
    return {"instruments": insts, "book": card["book"], **({"account": card["account"]} if card.get("account") else {})}


def _headers(api_key: str = "") -> dict:
    h = {"Content-Type": "application/json"}
    if api_key:
        h["Authorization"] = f"Bearer {api_key}"
    return h


def _post(url: str, body: dict, timeout: float, api_key: str = "") -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=_headers(api_key))
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310  the address is the owner's own setting
        return json.loads(r.read().decode())


def ask(cfg: dict, card: dict, post=_post) -> dict:
    """The model's decision on one card: {action, confidence, reason, model, seconds} or
    {error, model}. Never raises."""
    s = settings(cfg)
    started = time.time()
    messages = [dict(role="system", content=SYSTEM),
                dict(role="user", content=json.dumps(blind_card(card), ensure_ascii=False))]
    who = "LM Studio" if s["provider"] == "lmstudio" else "Ollama"
    try:
        if s["provider"] == "lmstudio":
            body = dict(model=s["name"], messages=messages, temperature=0, seed=42, stream=False,
                        response_format=dict(type="json_schema", json_schema=dict(
                            name="gatekeeper_decision", strict=True,
                            schema={**SCHEMA, "additionalProperties": False})))
            out = post(_base(s) + "/v1/chat/completions", body, float(s["timeout_s"]), s["api_key"])
            text = ((out.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        else:
            body = dict(model=s["name"], stream=False, think=bool(s["think"]), format=SCHEMA,
                        options=dict(temperature=0, seed=42), messages=messages)
            out = post(_base(s) + "/api/chat", body, float(s["timeout_s"]), s["api_key"])
            text = (out.get("message") or {}).get("content", "")
        ans = _json_in(text)
        action = str(ans.get("action", "")).strip()
        if action not in ACTIONS:
            return dict(error=f"answer outside the allowed actions: {action!r}", model=s["name"])
        conf = float(ans.get("confidence", 0))
        return dict(action=action, confidence=round(min(1.0, max(0.0, conf)), 2),
                    reason=str(ans.get("reason", ""))[:600], model=s["name"],
                    seconds=round(time.time() - started, 1))
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:200]
        hint = f" (is {s['name']} downloaded in {who}?)" if e.code in (400, 404) else ""
        return dict(error=f"{who} answered {e.code}{hint}: {detail}", model=s["name"])
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return dict(error=f"can't reach {who} at {s['url']} ({getattr(e, 'reason', e)}). Is the PC on, "
                          f"{who} running and reachable from the network (docs/GATEKEEPER.md)?", model=s["name"])
    except (ValueError, TypeError, AttributeError) as e:
        return dict(error=f"unreadable answer: {e}", model=s["name"])


def _get(url: str, api_key: str = "") -> dict:
    req = urllib.request.Request(url, headers=_headers(api_key))
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310  the owner's own address
        return json.loads(r.read().decode())


def check(cfg: dict, get=None) -> dict:
    """Is the model server reachable, and does it have the model? {ok, message, models}."""
    s = settings(cfg)
    lm = s["provider"] == "lmstudio"
    who = "LM Studio" if lm else "Ollama"
    url = _base(s) + ("/v1/models" if lm else "/api/tags")
    try:
        listing = get(url) if get else _get(url, s["api_key"])
    except urllib.error.HTTPError as e:
        why = " Authentication is on in LM Studio: copy its API token into the settings." if e.code == 401 else ""
        return dict(ok=False, models=[], message=f"{who} answered {e.code}.{why}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return dict(ok=False, models=[], message=f"Can't reach {who} at {s['url']} ({getattr(e, 'reason', e)}). "
                    f"Check that the PC is on, {who} is running and reachable from the network (see docs/GATEKEEPER.md, PC setup).")
    if lm:
        names = [m.get("id", "") for m in listing.get("data", [])]
        if s["name"] not in names:
            return dict(ok=False, models=names, message=f"LM Studio is reachable, but it doesn't offer {s['name']}. "
                        f"It offers: {', '.join(names) or 'nothing'}. Download {s['name']} in LM Studio (Discover), "
                        "and switch on Just-in-Time model loading in the Developer tab's server settings "
                        "(or load the model there), or copy one of the names above into the Model field.")
        return dict(ok=True, models=names, message=f"Connected: LM Studio at {s['url']} offers {s['name']}.")
    names = [m.get("name", "") for m in listing.get("models", [])]
    want = s["name"] if ":" in s["name"] else s["name"] + ":latest"
    if want not in names:
        return dict(ok=False, models=names, message=f"Ollama is reachable, but {s['name']} isn't downloaded yet. "
                    f"In the Ollama app, pick {s['name']} in the model list and send it any message once to download it.")
    return dict(ok=True, models=names, message=f"Connected: Ollama at {s['url']} has {s['name']}.")


# ---------------------------------------------------------------- evaluate --
def latest_replay() -> Path | None:
    files = sorted(gatekeeper.LAB_ROOT.glob("replay_*.jsonl")) if gatekeeper.LAB_ROOT.exists() else []
    return files[-1] if files else None


def evaluate(cfg: dict, rows: list[dict], n: int = 60, train_share: float | None = None,
             asker=None, progress=None) -> dict:
    """Ask the model about `n` weeks spread over the later (test) part of a replay and compare
    what its choices would have earned with always-proceed and the rules on the same weeks."""
    asker = asker or (lambda card: ask(cfg, card))
    share = train_share if train_share is not None else gatekeeper.settings(cfg)["train_share"]
    rows = sorted(rows, key=lambda r: r["date"])
    test = rows[int(len(rows) * share):]
    if not test:
        return dict(error="The replay has no test weeks.")
    pick = sorted(set(np.linspace(0, len(test) - 1, min(n, len(test))).round().astype(int)))
    as_trade = lambda a: a if a in gatekeeper.ACTIONS else "proceed"  # noqa: E731
    answers = []
    for k, i in enumerate(pick):
        r = test[i]
        ans = asker(r["card"])
        answers.append(dict(date=r["date"], strategy=r.get("strategy"), outcomes=r["outcomes"], label=r["label"],
                            rules=r.get("rules"), model=ans))
        if progress:
            progress(k + 1, len(pick))
    ok = [a for a in answers if "action" in a["model"]]
    if not ok:
        return dict(error=answers[0]["model"].get("error", "no valid answers"), asked=len(answers))
    avg = lambda f: round(float(np.mean([a["outcomes"][f(a)] for a in ok])), 3)  # noqa: E731
    counts = {}
    for a in ok:
        counts[a["model"]["action"]] = counts.get(a["model"]["action"], 0) + 1
    gatekeeper.LAB_ROOT.mkdir(parents=True, exist_ok=True)
    path = gatekeeper.LAB_ROOT / f"model_eval_{datetime.now():%Y-%m-%d_%H%M%S}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for a in answers:
            f.write(json.dumps(a, ensure_ascii=False, default=str) + "\n")
    return dict(
        model=settings(cfg)["name"], asked=len(answers), valid=len(ok), weeks=f"{ok[0]['date']} to {ok[-1]['date']}",
        model_actions=counts,
        avg_return_per_decision_pct=dict(
            always_proceed=avg(lambda a: "proceed"),
            rules=avg(lambda a: as_trade(a["rules"] or "proceed")),
            model=avg(lambda a: as_trade(a["model"]["action"])),
            hindsight_best=avg(lambda a: max(gatekeeper.ACTIONS, key=lambda x: a["outcomes"][x])),
        ),
        saved=str(path),
        note="Returns over the next 20 trading days per decision, averaged. Few weeks and overlapping "
             "periods: differences under a few tenths of a point are noise.",
    )
