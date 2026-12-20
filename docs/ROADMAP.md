# Roadmap: the next four features

**Update, 5 December 2026: all four are built** (first versions). Defaults chosen:
equal weight with a 90% cash limit and 35% per position; ntfy for alerts; the
kill switch stops new buys and waits for you to switch it back on. The sections
below describe the design; the README covers how to use it.

**Update, 8 December 2026: the strategy lab is built** (docs/LAB.md): rule recipes,
a sandbox for AI agents with a locked holdout and a promotion gate, a command line,
an MCP server and a Lab page. Python plugin strategies written by agents are not
built yet; they would need your review before crystallizing.

Possible next steps: Robustness checks (sweeps, walk-forward) for portfolio and
risk settings, sector limits, interest on idle cash, and the Vorabpauschale in the
tax export.

Status before this update, as of December 2026. Already built: backtests with IBKR costs and German
tax, a versioned strategy library, out-of-sample checks (train/test, parameter
sweeps, walk-forward), the web app on the NAS, and paper trading that is off by
default.

This plan covers what comes next, in the order I suggest building it:

1. **Portfolio backtests:** a shared cash pool, position sizing and a cash limit.
2. **Risk controls:** stop-losses, position limits and a drawdown kill switch.
3. **Paper tracking and alerts:** compare the paper account with the backtest, with
   phone notifications.
4. **Tax export:** realised gains and losses per year, laid out for Anlage KAP.

Features 1 and 2 change how the bot decides what to hold, so they come first. The
paper account should run the final logic before it is worth tracking (3). The tax
export (4) doesn't depend on the others and can move earlier if real-money trading
gets closer.

Each section says what you get, how it would work, how it fits what exists, what
I need you to decide, and how we'll know it works.

---

## 1. Portfolio backtests with position sizing and a cash limit

**What you get.** Today every instrument has its own fixed slice of money, either
fully invested or in cash. After this change, all positions share one account, like
a real IBKR account, and you control how much goes into each.

**How it works**
- **One cash pool.** Signals from any strategy version compete for the same money.
- **Sizing methods**, chosen in Settings:
  - *Equal weight:* each open position gets 1/N of the account.
  - *Fixed amount:* for example €2,000 per position.
  - *Volatility target:* calmer stocks get more money and wilder ones less, so each
    position carries about the same risk.
- **Cash limit.** A maximum share invested (for example 80%), a minimum cash buffer,
  and a maximum number of open positions. When more signals fire than there are
  slots, they are ranked, for example by momentum strength.
- **Fee-aware trading.** Trades smaller than a set amount are skipped, because
  IBKR's €3 minimum fee eats small orders. Positions are only resized when they
  drift more than a set band, for example 20%.
- **Partial sells with FIFO tax lots.** German tax law requires first-in, first-out
  within one account, so the tax module moves from "one round trip = one lot" to
  proper FIFO lots.
- **Optional interest on idle cash**, using IBKR's published rates.

**How it fits.** Strategies keep returning "in or out". The new layer decides how
much. A portfolio setup (which strategy versions, sizing, cash limit, instruments)
is saved as versions too, in `portfolios/<name>/vNNN.yaml`, so it works with the
Validate tab and the paper bot. The current sleeve mode stays as "simple mode" for
comparison.

**Decide:** which sizing method should be the default (I'd start with equal weight
plus a cash limit), and whether one portfolio may mix several strategies.

**Done when:** a portfolio with one instrument gives the same result as today's
sleeve, FIFO lots match a hand-checked example, and the cash limit is never
exceeded in tests.

**Effort:** large. It is the biggest change to the engine.

---

## 2. Risk controls

**What you get.** Rules that limit losses, tested in backtests and enforced by the
paper bot.

**How it works**
- **Stop-loss per position:** a fixed percentage below the entry price, a trailing
  stop, or a stop based on recent volatility (ATR). In backtests, if the day's low
  touches the stop, the position is sold at the stop price, or at the open if the
  price gaps below it. That is the cautious assumption. In paper trading, a real
  stop order is placed at IBKR, so it works during the day even if the NAS is off.
- **Position limits:** a maximum share of the account per position and in total.
  Sector limits come later.
- **Drawdown kill switch:** if the account falls, say, 15% from its peak, or loses
  more than 5% in a day, the bot stops opening positions and can also close
  everything. It stays off until you turn it back on in the app. In backtests it
  turns back on by a rule you choose (after N days, or once the price is back
  above a moving average), so you can measure what it costs or saves.
- **Order sanity checks** before anything is sent: a maximum order value, a maximum
  number of orders per day, and a check that the price is near the last close.
  These are on top of the existing paper-only rules.

**How it fits.** Risk settings are part of the portfolio version, so they can be
swept like strategy settings (for example, stops of 5–20% on a heatmap) and checked
with walk-forward.

**Decide:** default kill-switch levels, and whether triggering it should only stop
new buys or also sell everything.

**Done when:** tests show stops filling correctly on gaps, limits never breached,
and the kill switch staying off until it is reset.

**Effort:** medium.

---

## 3. Paper account tracking and phone alerts

**What you get.** A daily comparison of what the paper account actually did with
what the backtest says it should have done, plus push notifications on your phone.

**How it works**
- **Daily snapshot.** After the US close (around 22:30 German time) the scheduler
  saves the paper account's value, positions, fills and fees from IBKR into
  `paper/`.
- **Shadow backtest.** The pinned strategy or portfolio version is re-run from the
  day paper trading started, on the same prices. The app shows both curves next to
  buy-and-hold, plus:
  - missed or extra trades,
  - slippage on each fill (actual price against the opening price the backtest
    assumed),
  - actual fees against modelled fees,
  - a "tracking gap" figure.
- **Cost calibration.** After a few weeks, the app suggests a realistic
  `slippage_bps` from your real fills. Backtests then use your own costs.
- **Alerts.** Recommended: **ntfy**, a free, open-source push service. It runs as one
  more small container on the NAS (ARM64 is supported), is reached through
  Tailscale, and has iOS and Android apps. Telegram (free) and Pushover (one-time
  fee) are alternatives. Alerts:
  - orders sent, filled or rejected,
  - the gateway disconnected or needs a login,
  - the scheduler failed,
  - a stop or the kill switch fired,
  - the tracking gap exceeds a threshold,
  - an optional short daily summary.

  Quiet hours are configurable.

**How it fits.** It uses the existing scheduler and IBKR connection, and adds a
"Paper performance" section to the Paper trading tab.

**Decide:** ntfy or Telegram, and which alerts you want by default.

**Done when:** a simulated day with fake fills produces the right comparison and
alerts in tests, and a week of real paper trading shows a sensible tracking report.

**Effort:** medium. Real IBKR market data (about €16 a month for Xetra) makes the
comparison more exact but isn't required.

---

## 4. Yearly gains and losses export for Anlage KAP

**What you get.** Once a year, a report of your realised gains, losses, dividends
and foreign withholding tax in euros, laid out by the lines of the German tax form.
IBKR doesn't withhold German tax, so you have to declare this yourself.

**How it works**
- **Source.** An IBKR *Flex Query* (a scheduled export of trades, dividends,
  withholding tax, interest and fees), downloaded automatically with a token you
  create in the IBKR portal. Backtests can produce the same report from simulated
  trades, for learning.
- **Euro conversion** on each transaction day, using the ECB reference rate or
  IBKR's own rate. FIFO lots, with fees included in cost and proceeds.
- **Output** (CSV and a printable page), per tax year:
  - Anlage KAP (2025 form numbering, checked against current guides):
    - line 19: foreign capital income not taxed in Germany, net
    - line 20: of which share gains
    - line 22: other losses
    - line 23: share losses
    - line 41: foreign withholding tax that can be credited, for example 15% on
      US dividends
  - Anlage KAP-INV for ETFs: amounts before the partial exemption, by fund type,
    plus the Vorabpauschale for accumulating ETFs. That needs the Basiszins the
    finance ministry publishes each January.
  - A transaction list to keep with your records.
- **Line numbers change** between years, so the mapping is a small table per tax
  year that can be updated without code changes.

**How it fits.** It reuses the tax module (already modelling share and other
losses, carry-forward, the allowance and the 30% ETF exemption) and adds an Export
section to the app.

**Decide:** whether you want this before real-money trading starts (it is useful for
practice with the paper account), and whether you use a tax adviser who prefers a
particular format.

**Done when:** the export matches a hand-worked example per line, and figures match
IBKR's own annual statement.

**Effort:** small to medium. This is a help for filling in the form, not tax advice.
Have the first year checked by a tax adviser.

---

## Suggested order and checkpoints

| Step | Feature | Depends on | Checkpoint with you |
| --- | --- | --- | --- |
| 1 | Portfolio engine, sizing, cash limit | – | pick the default sizing |
| 2 | Risk controls | 1 | pick kill-switch levels |
| 3 | Paper tracking and alerts | 1, 2, IBKR paper account running | pick the alert channel |
| 4 | Anlage KAP export | – (can move earlier) | timing, adviser format |

Between steps: run the new logic on real data on the NAS and look at the Validate
tab before moving on.
