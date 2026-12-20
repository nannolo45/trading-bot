# The gatekeeper

A gatekeeper decides, once a day before the paper bot plans its orders, whether to go
ahead, hold new buys, tell you, or ask for the strategy to be re-checked. The long-term
idea is a small open AI model running on your PC (RTX 3060, 12 GB), fine-tuned on the
lab's history. The design is in the doc "Aurora-R1 lessons and a local AI gatekeeper".

## Phase 0 (built in 1.8): record and baselines, no model yet

Nothing in phase 0 changes an order or a setting.

- **Situation card.** Every weekday at 08:15 (German time) the scheduler writes down,
  for the strategy the paper bot trades: each instrument's signal and planned trade,
  distance from its 50- and 200-day averages, 20- and 60-day returns, volatility and how
  high it is compared with the past year, drawdown from the 1-year high; for the whole
  book the strategy's and buy-and-hold's last 6 and 12 months; and from the paper
  account the kill switch and the tracking gap, when there are any. It runs even while
  paper trading is off (the scheduler container must be running).
- **Rule baseline.** Simple written rules decide on each card:
  - hold new buys when a buy is planned while that market's volatility is in its top 10%
    of the past year and it is 15% or more below its 1-year high, or when the kill
    switch is on;
  - flag when the strategy trails buy-and-hold by 10 points over 6 months, or the paper
    account drifts from the backtest by more than the alert limit;
  - re-check when the strategy lost 5% over a year while buy-and-hold gained.

  They can only ever make things more cautious. Any model must beat them.
- **Shadow log.** Card and decision go to `paper/gatekeeper/decisions.jsonl`, shown on
  the Lab page, Gatekeeper tab (where you can also make today's card by hand).
- **Replay.** `python lab.py gatekeeper-replay <strategies>` labels past weeks with what
  each action would have earned (see docs/LAB.md) and scores always-proceed, the rules,
  a small classic model (logistic regression) and the hindsight best on the later years.

Settings (all optional, in config.yaml):

```yaml
gatekeeper:
  shadow: true          # log a card every weekday
  time: "08:15"
  horizon_days: 20      # replay: how long an action is judged over
  step_days: 5          # replay: one decision a week
  margin_pct: 0.5       # replay: another action must beat proceed by this much
  rules: {high_vol_pct: 90, deep_drawdown_pct: -15, trail_buy_hold_pct: 10, recheck_after_loss_pct: -5}
```

## First replay (20 Dec 2026, real data, six lab funds, 2015 to mid-2024)

Three library strategies (sma_crossover, momentum, rsi_mean_reversion), 1,275 weekly
decisions. On the test years (2021 to mid-2024), average return per decision over the
next 20 days: always proceed 0.322%, rules 0.322% (they never fired), classic model
0.323%, hindsight best 0.568%. So there is room in principle, but simple signals don't
find it yet. A model has to show it can before it gets any say.

## Next phases (not built)

1. An off-the-shelf small model (Qwen3.5 4B or similar, through Ollama on the PC) reads
   the same cards in shadow mode next to the rules.
2. Fine-tune it on replay data on the RTX 3060 (QLoRA; a 4B to 9B model fits in 12 GB).
3. Only if it beats the rules and the classic model on the holdout years and in months
   of shadow logs: let it hold buys or flag on its own. Anything that adds risk stays
   your decision.
