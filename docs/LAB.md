# Strategy lab

The lab is a sandbox where AI agents (Claude or others) and you invent strategies,
test them, tweak them, and **crystallize** the ones that prove themselves into the
strategy library. Every strategy is fully automated: a set of rules over daily
prices, with no manual steps.

Only you decide what the paper account trades. The lab can't change it.

## How an agent works in the lab

1. `lab_info`: see the data periods, the remaining budget and the recipe language.
2. `draft_strategy`: write a recipe (or fork a library strategy). Saved in
   `lab/drafts/<name>/vNNN.yaml`; versions are never overwritten.
3. `backtest`: run it on the research period, after IBKR costs and German tax, next
   to buy-and-hold.
4. `sweep`, `walk_forward`, `compare`: check that it isn't luck, compare with others.
5. Tweak: a new draft version with `parent`, changing only what's needed.
6. `gate_check`: every promotion check except the holdout.
7. `crystallize`: the full gate plus one look at the locked holdout years. The agent
   must explain the strategy in plain words (see below). If it passes, the draft is
   frozen as `strategies/<name>/vNNN.yaml` with a **strategy brief**
   (`vNNN_brief.md`) and a technical report card (`vNNN_report.md`).
8. `lab_journal`: notes on what was tried and why, shown in the app and the report card.

The same actions exist as command-line commands (`python lab.py --help`) and as MCP
tools (`lab_mcp.py`).

## Think outside the box

The owner wants agents to invent, not only to retune known strategies such as moving-average
crossovers. This goes for every agent, including local models.

- **Start from a situation, not an indicator.** Who is forced to buy or sell here, and what
  usually happens next? Then write the rules that recognise it.
- **Mix by setup.** Use different entry rules for different markets (calm or rough, rising or
  falling, stocks weaker than gold), and stay out when nothing looks promising. In a recipe,
  write each setup as one line under `entry: any:`, such as
  `"vol < 0.15 and close > trend"` and `"vol >= 0.15 and rsi < 10"`, and read other
  instruments with `instrument:`.
- **Trade less, choose better.** A limit such as three new trades a day is a maximum, never a
  target. Every trade has to earn back its fees.
- **Try at least one idea that isn't in the library** in each session, next to any known one.
- **Decide first what would prove it wrong.** Write the idea, the expected result and the
  failure test in the journal before the first backtest.
- **Compare it with its plain parts.** A clever mix must beat buy-and-hold, each of its rules
  alone, and ideally the same number of random trades. If it only wins with one exact
  setting, it's luck.
- **Report failures too.** A clear "this doesn't work, because" is a useful result.

Original ideas get no discount: they pass the same gate and use the same budget. The lab
can't yet rank setups across instruments or limit trades per day over the whole account. If
an idea needs that, describe it in the journal instead of forcing it into a recipe.

The first test of this kind (24 December 2026) was a model that learned to choose among 13
setups, at most three new trades a day. It lost to buy-and-hold in the hidden years, and its
predictions had almost no link to the results. The daily limit hardly mattered. Don't repeat
it with small changes; bring new information or a different idea.

## Instruments

The lab tests on its own list, `lab.instruments` in `config.yaml` (shown on the Lab
page, Setup tab, where you can also add it with one button). The paper bot keeps the
main `instruments` list. The research list: SXR8 (S&P 500), EXSA (Europe 600), IS3N
(emerging markets), EUNN (Japan), EUNH (euro government bonds, taxed without partial
exemption) and 4GLD (Xetra-Gold, tax-free after a year; sales within a year are
approximated as capital income). All trade on Xetra in EUR.

Every test records the instrument set it ran on. Tries for the deflated Sharpe check and
holdout looks are counted per set, and results from before 1.7 are labelled as the old
set (SXR8, SAP, AAPL, MSFT). A crystallized strategy records the instruments it was
tested on, and the paper bot refuses to trade it on a different list.

## Blind mode

Agents see the instruments as `ASSET_1` to `ASSET_6`, not as SXR8, Xetra-Gold and so
on. An AI remembers how markets went: told it is testing the S&P 500 from 2015, it can
build a strategy around what it knows happened. Masked names (an idea from Aurora-R1's
blind tests) take most of that away. Dates, price levels and the fund kind (equity, bond,
gold) are still visible, so it is a speed bump, not a wall.

Only what agents see is masked. What they write (recipes such as `instrument: ASSET_1`,
notes, the strategy brief) is turned back into the real tickers before it is saved, so
the app, report cards and briefs show real names. Switch it off with
`lab: {blind_agents: false}`.

## Watching agents work

The sidebar shows an **AI lab** card whenever an agent is connected: *Agent working*
(with the step it's on), *Agent connected*, or when it was last seen. The Lab page's
**Live** tab lists every step as it happens, newest first, with the result in plain
words (for example the yearly return after tax next to buy-and-hold, or which gate
checks failed). Both refresh by themselves every few seconds, also on the phone. The
log is `lab/activity.jsonl`.

## The strategy brief

Crystallize is refused until the agent gives an explanation with these fields
(`python lab.py explain-template` prints them):

| Field | What it says |
| --- | --- |
| `headline` | One sentence: what it does and aims for |
| `idea` | The idea in plain words |
| `why_it_works` | The market behaviour it exploits and who is on the other side, not just "the backtest was good" |
| `inspiration` | Existing strategies, papers or known ideas it builds on, and what was taken from each |
| `what_we_tried` | The versions tried, what changed, dead ends |
| `when_it_struggles` | Markets or periods where it should do badly |

The lab adds the rules in plain words, the results after costs and tax next to
buy-and-hold (research years and the locked test years), the version history and the
checks passed. The brief is the first thing on the Lab page, with a download button.

## Recipes

```yaml
params: {rsi_len: 3, trend_len: 150, buy_below: 15}
indicators:
  rsi:    {fn: rsi, period: rsi_len}
  trend:  {fn: sma, period: trend_len}
  market: {fn: sma, period: 200, instrument: SXR8.DE}    # another instrument
  mclose: {fn: close, instrument: SXR8.DE}
entry: {all: ["close > trend", "rsi < buy_below", "mclose > market"]}
exit:  {any: ["rsi > 65"]}
max_hold_days: 10
stop_loss_pct: 8
```

- **Indicators:** close, sma, ema, rsi, atr, atr_pct, macd, macd_signal, macd_hist,
  bb_upper, bb_lower, highest, lowest, roc, momentum, volatility, zscore, drawdown,
  day_of_week, month, day_of_month, trading_day_of_month. Options: `field`
  (open/high/low/close), `of` (another indicator), `instrument` (a ticker from
  `config.yaml`).
- **Conditions:** names, numbers, `+ - * /`, comparisons, `and or not`, and
  `crosses_above(a, b)`, `crosses_below(a, b)`, `prev(x, n)`, `rising(x, n)`,
  `falling(x, n)`, `abs`, `min`, `max`. Nothing else is accepted, so a recipe can't run
  code or read files.
- **Position:** `entry`/`exit`, or `when` (in the market while the rules hold).
  Optional `max_hold_days`, `stop_loss_pct`, `take_profit_pct`, `rebalance: monthly`.
- Values in `params` can be swept and tuned; indicator arguments refer to them by name.

The signal for day t uses data up to that day's close and is traded at the next open,
like every strategy here.

## Guards against overfitting

| Guard | Default (`config.yaml`, `lab:`) |
| --- | --- |
| Locked holdout: the latest years are hidden until crystallize | 2 years |
| Embargo: months before the holdout that nobody uses, so 200-day averages at the end of the research period can't see into it | 6 months (`embargo_months`) |
| Look-alikes: families in the market on at least this share of the same days count as one family, for tries and holdout looks | 80% (`gate.look_alike_overlap`) |
| One holdout look per recipe and settings; a few per family (draft + forks) | 3 per family |
| Daily backtest budget per agent (a walk-forward counts each run) | 1000 |
| Every backtest is logged in `lab/experiments.csv` and counts as a try | always |

## The promotion gate

| Check | Default threshold |
| --- | --- |
| Automatable | Valid recipe (or a built-in base) |
| Enough trades | At least 30 round trips in the research period |
| Several instruments | Positive on at least 2 instruments |
| Deflated Sharpe ratio | At least 0.95, given how often the family and its look-alikes were tried |
| Robust to nearby settings | Neighbouring settings keep at least 70% of the yearly return |
| Walk-forward | Positive after tax in at least 60% of test windows |
| Locked holdout | Beats buy-and-hold after tax, or is within 0.5 points a year with a 25% smaller max drawdown |

The holdout check runs only when all others pass, so a weak draft doesn't use up the
holdout. Crystallizing on demo data is refused.

## Gatekeeper replay

`python lab.py gatekeeper-replay momentum/v001 lab:dip_buyer` (MCP: `gatekeeper_replay`)
walks through the research years one week at a time. For each week it writes the
*situation card* the gatekeeper would have seen (data up to that day only) and what
three actions would have earned over the next 20 trading days: trade as the strategy says,
hold new buys for a week, or go to cash. The label is the best action, but only if it
beats "trade as usual" by half a point. It saves the rows to `lab/gatekeeper/` (training
data) and scores the policies on the later years: always proceed, the written rules, a
small classic model, and the hindsight best. The holdout years are never used. See
docs/GATEKEEPER.md.

## Where agents run

- **On the NAS:** open the app's **Lab** page and press **Start** under *AI
  connection* (switch on *Start automatically* to keep it on after restarts). The box
  shows the address (`http://<nas-tailscale-name>:8765/mcp`), the token and the
  command for Claude Code:
  `claude mcp add --transport http trading-lab http://<nas-tailscale-name>:8765/mcp --header "Authorization: Bearer <token>"`.
  Every request needs that token. Port 8765 is published by the app container; reach
  it through Tailscale only and don't forward it on your router.
- **On your PC (stdio):** `claude mcp add trading-lab -- python /path/to/trading-bot/lab_mcp.py`
  (run from the project folder).
- **Claude in this project's cloud:** it can't download from Yahoo. On the app's Lab
  page, Setup tab, make and download a data snapshot, then upload
  `lab_data_snapshot.zip` to the project. `python lab.py load-snapshot <zip>` unpacks it
  into `lab_data/`, which the lab then uses automatically.

## Files

| Path | What |
| --- | --- |
| `tradebot/recipe.py` | The recipe language |
| `tradebot/lab.py` | Drafts, holdout, budget, gate, crystallize |
| `lab.py` | Command line (prints JSON) |
| `lab_mcp.py` | MCP server |
| `ui/lab.py` | The Lab page in the app |
| `lab/` | Drafts, experiments, holdout log, journal, lab runs |
| `lab_data/` | Unpacked data snapshot |
