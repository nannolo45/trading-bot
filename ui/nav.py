"""The app's menu: four sections (plus Settings), each holding a few pages.

No Streamlit calls here, so tests can import it. Each page is a module in ui/ with a
render(cfg) function. To add a page, create ui/<module>.py and add it to a section's
pages below. Pages whose module doesn't exist yet are skipped. The module name is the
page's address too: ?page=<module> opens it (old bookmarks keep working).
"""
from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).parent

# key, menu label, one-line explanation, [(tab label, module in ui/)]
SECTIONS = [
    ("strategies", ":material/menu_book: Strategies", "Every strategy you have: what it does, its versions, and tweaks.",
     [("Library", "strategies"), ("Combine into a portfolio", "portfolio"), ("Compare versions", "compare"),
      ("Guide", "guide")]),
    ("holdings", ":material/account_balance_wallet: My portfolio", "What the paper account holds right now, how it tracks the plan, and tax.",
     [("Overview", "holdings"), ("Paper vs backtest", "paper_tracking"), ("Tax export", "tax_export")]),
    ("test", ":material/science: Test", "Try strategies on past or simulated prices before any bot trades them.",
     [("Backtest", "backtest"), ("Replay day by day", "replay"), ("Robustness", "validate"), ("History", "history")]),
    ("bots", ":material/smart_toy: Bots & agents", "Set up, watch and stop the paper bot and the AI agents.",
     [("Paper bot", "paper"), ("Safety limits", "risk"), ("Alerts", "alerts"), ("Share with Claude", "share"),
      ("AI lab", "lab")]),
    ("settings", ":material/settings: Settings", "Backtest period, instruments, costs and tax, updates.",
     [("Settings", "settings")]),
]


def sections() -> dict[str, tuple[str, str, list[tuple[str, str]]]]:
    """key -> (label, blurb, pages that exist). Sections without any page are left out."""
    out = {}
    for key, label, blurb, pages in SECTIONS:
        have = [(t, m) for t, m in pages if (HERE / f"{m}.py").exists()]
        if have:
            out[key] = (label, blurb, have)
    return out


def section_of(page: str) -> str | None:
    return next((k for k, (_, _, pages) in sections().items() if any(m == page for _, m in pages)), None)


def all_pages() -> list[str]:
    return [m for _, _, pages in sections().values() for _, m in pages]


def page_label(page: str) -> str:
    return next((t for _, _, pages in sections().values() for t, m in pages if m == page), page)
