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

## Phase 1 (built in 1.11): a local AI model's opinion, in shadow mode

Every morning, after the rules, the scheduler sends the same card to an AI model running
on your PC with [LM Studio](https://lmstudio.ai) or [Ollama](https://ollama.com) and logs
its answer next to the rules. It changes nothing. Default model: **Qwen3.5 9B**
(LM Studio `qwen/qwen3.5-9b`, Ollama `qwen3.5:9b`, about 6.6 GB). It fits the
RTX 3060's 12 GB easily, and speed doesn't matter for one question a day.
The 4B is the lighter choice and the likely one to fine-tune later.

- The model sees the card *blind*: ASSET_1.. instead of fund names, no date, no strategy
  name, so it judges the numbers rather than what it remembers.
- It must answer with JSON from a fixed list: proceed, hold_buys, flag or recheck, with
  a confidence and a short reason. It has no way to sell, place or cancel orders. Anything
  else is logged as an error.
- If the PC is off or Ollama isn't running, the log says so and the rules carry on.
- **Score it on past weeks** (Lab page, Gatekeeper tab, or `python lab.py
  gatekeeper-model-eval --n 60`): the model is asked about weeks from the later part of a
  lab replay, and what its choices would have earned is compared with always proceeding
  and with the rules on the same weeks.

### PC setup with LM Studio (once, no terminal)

1. In LM Studio, open **Discover** (magnifying glass), search for `qwen3.5 9b` and
   download **qwen/qwen3.5-9b** (about 6.6 GB). The 4B (`qwen/qwen3.5-4b`) works too.
2. Open the **Developer** tab and its server **Settings**:
   - switch on **Serve on Local Network**, so the NAS can reach it;
   - switch on **Just-in-Time Model Loading**, so the model loads by itself when the NAS
     asks (otherwise load it by hand there);
   - then switch the server on (Status: Running). Port 1234 is the default.
   - If Windows asks about the firewall, allow **private networks only**.
3. To have it ready every morning without opening LM Studio: in LM Studio's settings,
   switch on running the server when you log in (on newer versions this is under
   *App settings*, "Run LLM server on login"; if your version doesn't have it, just keep
   LM Studio open).
4. In the app (Lab page, Gatekeeper tab, *AI model on your PC*): choose **LM Studio**,
   enter `http://<your PC's Tailscale name>:1234`, keep `qwen/qwen3.5-9b`, switch on
   *Ask the model every morning*, press **Save model settings**, then **Test the
   connection**. If you switched on authentication in LM Studio, paste its API token too.
5. Press **Make today's card now** to see its first answer, and **Score the model** to see
   how it would have done on past weeks.

### PC setup with Ollama (once, no terminal)

1. Install Ollama from https://ollama.com/download and start it.
2. Download the model: open the Ollama app, pick `qwen3.5:9b` in the model list at the
   bottom of the chat window and send any message ("hi"). The first message downloads it
   (about 6.6 GB).
3. Let the NAS reach it. Ollama only listens to the PC itself by default.
   - If the Ollama app's **Settings** has **Expose Ollama to the network**, switch it on.
   - Otherwise: quit Ollama (tray icon, Quit), open Windows Settings, search for
     *environment variables*, choose *Edit environment variables for your account*,
     add a new variable `OLLAMA_HOST` with value `0.0.0.0`, press OK, and start Ollama again.
   - If Windows asks whether to allow Ollama through the firewall, allow it for
     **private networks only**. Ollama has no password, so don't open it to public networks.
4. In the app (Lab page, Gatekeeper tab, *AI model on your PC*): enter
   `http://<your PC's Tailscale name>:11434` (or its home-network address), keep
   `qwen3.5:9b`, switch on *Ask the model every morning*, press **Save model settings**,
   then **Test the connection**.
5. Press **Make today's card now** to see its first answer, and **Score the model** to see
   how it would have done on past weeks.

The PC has to be on at 08:15 for the morning answer; on days it is off the log just says
so.

## Next phases (not built)

1. Fine-tune it on replay data on the RTX 3060 (QLoRA; a 4B to 9B model fits in 12 GB).
3. Only if it beats the rules and the classic model on the holdout years and in months
   of shadow logs: let it hold buys or flag on its own. Anything that adds risk stays
   your decision.
