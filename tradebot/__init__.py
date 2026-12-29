"""Starter backtesting and paper trading toolkit for a German retail investor."""

# Shown in the app's sidebar, so you can see that an update worked.
# Bump both on every update.
__version__ = "1.26"
BUILD_DATE = "2026-12-29"
CHANGES = {
    "1.26": "Strategy and portfolio pages show how each one behaves: how long to stick with it, whether a faster version "
            "works, what it helps against, its upside, and how it did in real crashes and invented shocks.",
    "1.25": "New page Bots & agents > Share with Claude: sends the paper account's numbers to a private GitHub "
            "repository every weekday evening, so the weekly check can use real fills. Off until you add a key.",
    "1.24": "New portfolio steady_trend_stocks: each month it holds the ten S&P 500 stocks that rose most steadily, "
            "or cash while the index is below its 200-day average. Made for following on the paper account.",
    "1.23": "Fix: monthly strategies (momentum, and lab recipes that rebalance monthly) now change only at the end "
            "of a month on the paper account too. Before, the paper bot could trade them on any day.",
    "1.22": "New portfolio stocks_bonds_gold: each month it moves everything into whichever did best over six "
            "months, the S&P 500 fund, euro government bonds or gold. Backtest it, replay it or put it on the "
            "paper account; it brings its own three funds. New strategies and portfolios now arrive with updates.",
    "1.21": "AI lab: agents are now told to invent original ideas and mix rules by market situation, not only "
            "retune known strategies. The promotion checks stay the same.",
    "1.20": "Hourly candles in backtests: choose Daily or Hourly on the Backtest, Replay, Robustness, Library, "
            "Compare and Portfolio pages. Hourly prices go back almost 3 years, and a strategy's numbers then count "
            "hours instead of days. Paper trading stays on daily candles.",
    "1.19": "Gatekeeper tab: copy the latest card with one tap or download it (or all cards) as JSON; the AI "
            "model settings fold away; it says when the model is off.",
    "1.18": "Clearer menu: four sections (Strategies, My portfolio, Test, Bots & agents) plus Settings, with each "
            "section's pages as tabs. New: Overview of what the paper account holds, Replay to watch a strategy "
            "trade day by day on real past or simulated prices, and a plain-words 'What it does' on each strategy.",
    "1.17": "A page that stays blank now reloads itself after 20 seconds (at most three times in a row). "
            "Coming back to the app on the phone within 10 minutes keeps where you were. Streamlit is "
            "pinned to a tested version instead of whatever is newest on the night of the build.",
    "1.16": "Progress bar for Update now: checking, downloading (with the size), restarting, then done. "
            "It survives the app's restart and says if the update didn't finish.",
    "1.15": "Gatekeeper: the AI model on your PC can run in LM Studio as well as Ollama.",
    "1.14": "Faster pages: strategy and settings files are read once and remembered, only the open page and "
            "the open Lab tab are built, the first page after a restart no longer waits for the lab's AI "
            "connection, and Paper vs backtest no longer reruns its backtest on every click.",
    "1.13": "Update now no longer hangs: it starts the update in the background and says when to reload. "
            "Settings shows whether a newer version is ready, and the build number.",
    "1.12": "Update now explains that the page shows a connection error for a minute or two while the app restarts.",
    "1.11": "Gatekeeper phase 1: a local AI model on your PC (Qwen3.5 via Ollama) gives its opinion on each "
            "morning's situation, logged next to the rules and never acted on. Set it up and score it on past "
            "weeks on the Lab page, Gatekeeper tab.",
    "1.10": "Dark theme: the app follows your device's light or dark setting; or pick System, Light or "
            "Dark in the ⋮ menu (top right).",
    "1.9": "Automatic updates: GitHub builds each new version and the NAS installs it every night at 03:00, "
           "or right away with Settings > Update now. Your settings and data are never touched.",
    "1.8": "Lab: agents see instruments as ASSET_1.. (blind mode), 6-month gap before the locked holdout, "
           "look-alike strategies count as one family. Gatekeeper phase 0: daily situation card and rule "
           "decision in shadow mode (Lab page, Gatekeeper tab), replay dataset for training.",
    "1.7": "Separate lab instrument list (six Xetra funds incl. bonds and gold); bond ETF and gold tax rules; "
           "paper bot refuses strategies tested on other instruments.",
    "1.6": "See when an AI agent is connected and follow its work live (sidebar and Lab page, Live tab).",
    "1.5": "Version shown in the sidebar; start the lab's AI connection from the Lab page.",
    "1.4": "Strategy brief required when the lab crystallizes a strategy.",
    "1.3": "Strategy lab for AI agents (rule recipes, gate, MCP server, Lab page).",
}
