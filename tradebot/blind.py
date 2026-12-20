"""Blind mode: AI agents see the lab's instruments as ASSET_1, ASSET_2, ... instead of
their names and tickers.

A language model remembers market history: told it is testing on the S&P 500 from 2015
to 2024, it can design a strategy around what it knows happened instead of finding a
rule that works. Masking the names (an idea from Aurora-R1's blind tests) takes most of
that away. It is not perfect: dates, price levels and the fund kind (equity, bond, gold)
are still visible.

Only what agents see is masked: the CLI's and MCP server's answers. Anything an agent
writes (recipes, instrument lists, journal notes, the strategy brief) is unmasked before
it is saved, so the app, report cards and briefs always show the real names.
Switch it off with `lab: {blind_agents: false}` in config.yaml.
"""
from __future__ import annotations

import re

TOKEN = "ASSET_"
_TOKEN_RE = re.compile(r"\bASSET_(\d+)\b")


def enabled(cfg: dict) -> bool:
    return bool((cfg.get("lab") or {}).get("blind_agents", True))


def _instruments(cfg: dict) -> list[dict]:
    lab = cfg.get("lab") or {}
    return list(lab.get("instruments") or cfg.get("instruments") or [])


def mapping(cfg: dict) -> list[tuple[str, str]]:
    """(real text, mask) pairs, longest real text first so that "SXR8.DE" is replaced
    before "SXR8". Covers the Yahoo ticker, the IBKR symbol and the fund name."""
    pairs = []
    for k, inst in enumerate(_instruments(cfg), start=1):
        mask = f"{TOKEN}{k}"
        for real in (inst.get("yahoo"), (inst.get("ibkr") or {}).get("symbol"), inst.get("name")):
            if real and len(str(real)) >= 3:
                pairs.append((str(real), mask))
    return sorted(set(pairs), key=lambda p: -len(p[0]))


def _mask_text(text: str, pairs) -> str:
    for real, mask in pairs:
        if real in text:
            # whole words only for short symbols, so "SAP" doesn't hit "SAPPHIRE"
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(real)}(?![A-Za-z0-9])", mask, text)
    return text


def _walk(obj, fn):
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, dict):
        return {(_walk(k, fn) if isinstance(k, str) else k): _walk(v, fn) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_walk(v, fn) for v in obj)
    return obj


def mask(obj, cfg: dict):
    """Replace instrument names and tickers in any JSON-like answer (when blind mode is on)."""
    if not enabled(cfg):
        return obj
    pairs = mapping(cfg)
    return _walk(obj, lambda s: _mask_text(s, pairs))


def unmask(obj, cfg: dict):
    """Turn ASSET_k back into the real Yahoo ticker in anything an agent sends. Always on,
    so an agent that keeps using masked names after blind mode is switched off still works."""
    insts = _instruments(cfg)

    def fix(s: str) -> str:
        def sub(m):
            k = int(m.group(1))
            return insts[k - 1]["yahoo"] if 1 <= k <= len(insts) else m.group(0)
        return _TOKEN_RE.sub(sub, s)
    return _walk(obj, fix)


def note(cfg: dict) -> str | None:
    """A line for lab_info, so agents know why they see ASSET_k."""
    if not enabled(cfg):
        return None
    return ("Blind mode: instruments are shown as ASSET_1..ASSET_N so you judge the rules, not what you "
            "remember about these markets. Use the same names in recipes (instrument: ASSET_1) and notes.")
