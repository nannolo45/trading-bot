# Strategy guide

This guide explains the strategies that come with the bot: the idea behind each
one, the exact rules the code follows, what each setting does, and where each
strategy tends to work or fail. You can read it here or in the app's **Guide** page.
Each strategy's page in the app also shows its own section.

None of this is a recommendation to trade. These are well-known textbook rules,
included as starting points to learn from and improve.

## How every strategy runs

These rules are the same for every strategy, so differences in results come only
from the strategy logic.

- **One sleeve per instrument.** Your starting capital is split equally across the
  instruments in Settings. Each slice is either **fully invested** in its instrument
  or **in cash**. Nothing is shorted and nothing is leveraged.
- **Signals at the close, trades at the next open.** A strategy looks at prices up
  to today's close and decides "in" or "out". The order is filled at tomorrow's
  opening price plus slippage. This is exactly what the paper bot does when it runs
  each morning before the market opens.
- **Real costs.** Every trade pays IBKR's fee (Xetra: at least €3; US: at least $1),
  slippage, and on US stocks the euro-to-dollar conversion fee.
- **German tax.** Gains are taxed when you sell, at about 26.4%, after the €1,000
  allowance. Share losses only offset share gains. Equity ETFs are 30% tax free.
  See the README for details.
- **Buy-and-hold is always shown** next to your strategies, after the same costs
  and tax. It is the bar to beat.

**Two things that hurt active strategies in Germany.** First, the €3 minimum fee
is large on small trades: a €2,500 sleeve pays at least 0.12% per trade each way.
Second, tax is due every time you sell at a profit, while buy-and-hold postpones
tax until the end. So a strategy that trades often must earn noticeably more just
to keep up. The `round_trips`, `fees_eur` and `tax_eur` columns show what each
strategy pays.

## Strategies inside a portfolio

On their own, strategies run in "sleeves": each instrument has a fixed slice of
money. A **portfolio** (Portfolio page) puts one or more strategy versions into one
shared account. The strategies still only say "in" or "out". The portfolio decides
how much to buy, keeps a cash limit, and can add stop-losses and a kill switch
(Risk limits page). With several strategies, choose whether an instrument is held
when *any*, *all* or *most* of them say "in". The preloaded `trend_vote` portfolio
holds an instrument when at least two of three trend rules agree.

## How versions work

Every strategy is a folder in `strategies/`, and every saved tweak is a new file in
that folder:

```
strategies/sma_crossover/v001.yaml   the preloaded version
strategies/sma_crossover/v002.yaml   your tweak (records which version it came from)
strategies/sma_crossover/results.csv every backtest of every version
```

- **Save as new version** keeps the strategy and adds `v002`, `v003`, and so on.
  Old versions are never changed, so every result can be traced back.
- **Save as a new strategy** starts a new folder with its own `v001`. Use it when a
  tweak becomes a different idea, for example a fast and a slow variant.
- **Try it now** backtests your unsaved settings next to the saved version without
  saving anything.
- The paper bot trades one **fixed version** (Paper trading page), so experimenting
  never changes what it trades.


## The monthly switch: stocks, bonds or gold

The `stocks_bonds_gold` portfolio (Portfolio page) doesn't use the strategies below. It
owns one fund at a time.

**Rules.** At the end of each month, compare the return of the S&P 500 fund, the euro
government bond fund and Xetra-Gold over the last 126 trading days (about six months).
Put everything into the best one at the next open. If it's the same fund, do nothing.

**Works well** when one of the three keeps rising for many months, as gold did in 2025.
**Struggles** when the lead changes often, or after a sudden crash, because it reacts at
the end of the month. It also holds the best of the three when all of them fall.

**What the tests showed** (after costs and tax, 24 December 2026):

| | Switch | Holding all three |
| --- | --- | --- |
| 2012 to June 2024 | 9.1% a year, worst drop 25% | 8.6%, worst drop 21% |
| 2016 to June 2024 | 6.8% a year, worst drop 25% | 8.5%, worst drop 16% |
| 24 Dec 2024 to 22 Dec 2026 | 18.4% a year, worst drop 17% | 8.1%, worst drop 12% |

So most of its lead comes from the last two years. That is why it belongs on paper first.

**On the paper account.** Press *Use for paper trading* on its Portfolio page. One order is
about the whole account, so set *Max per order* on the Safety limits page above the
account's value, or the order is skipped. The bot leaves other shares in the account alone.

## Steady-trend stocks

The `steady_trend_stocks` portfolio (Portfolio page) picks from all 500 companies in the
S&P 500 and holds ten.

**Rules.** At the end of each month, score every company: its gain over the last 126
trading days (about six months), divided by the distance its price walked up and down to
get there. A straight climb scores high, a wild ride to the same place scores low. Buy the
best ten in equal parts, at most three new ones a day. Keep a stock until it is no longer
among the best 30. If the S&P 500 is below its 200-day average at the month end, sell
everything and wait in cash.

**Works well** in long, calm uptrends, and it steps aside in long falls such as 2008.
**Struggles** when the market drops and recovers quickly, because it sells low and is late
to return. Expect about 65 to 80 orders a year.

**What the tests showed** (S&P 500 companies of the time, after costs and tax):

| | Steady trend | S&P 500 fund |
| --- | --- | --- |
| 2018 to 2026 | 9.0% a year, worst drop 22% | 13.3%, worst drop 33% |

So it lowered the drops but earned less than the fund. It is on paper to see whether that
holds on new data, not because it won.

**The app's own backtest looks far too good**: about 25% a year before tax since 2018. It
chooses from the companies that are in the S&P 500 today, so it already knows who became
big. Judge this strategy by the paper account and the table above.

**On the paper account.** Press *Use for paper trading* on its Portfolio page. One order is
about a tenth of the account, so *Max per order* on the Safety limits page must be higher
than that. The bot trades one strategy or portfolio at a time: choosing this one stops the
previous one, and US shares from the list that it wouldn't pick are sold. A share that
costs more than a tenth of the account is skipped, and that part stays in cash.

The stock list is fixed per version (`tradebot/universes/sp500_2026_12.csv`), so it needs a
new version when the index has changed a lot.

---

## SMA crossover (`sma_crossover`)

**Idea.** Prices that are trending up tend to keep trending for a while. Moving
averages smooth out daily noise. When the short-term average is above the
long-term one, the trend is up.

**Rules.**
- In when the `fast`-day simple moving average is above the `slow`-day average.
- Out when it drops below.
- The preloaded 50/200 version is the classic "golden cross" / "death cross".

**Settings.**
| Setting | Preloaded | Meaning |
| --- | --- | --- |
| `fast` | 50 | days in the short average |
| `slow` | 200 | days in the long average |

**Works well** in long, steady trends and big bear markets, because it is out for
much of a long decline. **Struggles** in sideways markets, where it gets whipsawed
(buys high, sells low) and pays fees each time. It always enters and exits late.

**Things to try.** Faster pairs (20/100) react sooner but trade more. Slower pairs
(100/300) trade rarely and suit German tax better. Keep `fast` well below `slow`.

## EMA crossover (`ema_crossover`)

**Idea.** The same as the SMA crossover, but exponential averages weigh recent days
more, so they react faster to turns.

**Rules.**
- In when the `fast` EMA is above the `slow` EMA, out otherwise.
- The first `slow` days are skipped while the averages warm up.

**Settings.**
| Setting | Preloaded | Meaning |
| --- | --- | --- |
| `fast` | 20 | span of the fast EMA |
| `slow` | 100 | span of the slow EMA |

**Works well** when trends turn sharply. **Struggles** with more false signals than
the SMA version in choppy markets.

**Things to try.** Compare 20/100 with SMA 50/200 over the same period: it is a good
first lesson in the trade-off between speed and noise.

## MACD trend (`macd_trend`)

**Idea.** MACD is the gap between a fast and a slow EMA. Its "signal line" is an
average of that gap. When MACD is above its signal line, upward momentum is
building. Also requiring MACD above zero means the fast trend is above the slow
trend, which filters out bounces inside a downtrend.

**Rules.**
- MACD = EMA(`fast`) − EMA(`slow`); signal line = EMA(`signal`) of MACD.
- In when MACD > signal line, and (if `require_positive` is 1) MACD > 0.
- Out otherwise.

**Settings.**
| Setting | Preloaded | Meaning |
| --- | --- | --- |
| `fast` | 12 | fast EMA span |
| `slow` | 26 | slow EMA span |
| `signal` | 9 | signal line span |
| `require_positive` | 1 | 1 = only trade when MACD is above zero |

**Works well** at catching the middle of medium-term swings. **Struggles** with
costs: the classic 12/26/9 setting flips often on daily data. Watch `round_trips`
and `fees_eur`.

**Things to try.** Slower settings (for example 24/52/18) cut trading sharply.
Setting `require_positive` to 0 shows how much the zero filter helps.

## Donchian breakout (`donchian_breakout`)

**Idea.** A price that breaks above its highest level of recent months is starting
a new trend. Exit when it breaks below a shorter-term low. This is the core of the
famous "Turtle" trend-following rules.

**Rules.**
- In when today's close is above the highest high of the previous `entry` days.
- Stay in until the close drops below the lowest low of the previous `exit` days.
- Then wait for a new breakout.

**Settings.**
| Setting | Preloaded | Meaning |
| --- | --- | --- |
| `entry` | 55 | breakout window in days |
| `exit` | 20 | exit window in days (shorter = tighter stop) |

**Works well** with strong, persistent trends, and it cuts losers quickly.
**Struggles** in ranges, where many breakouts fail. Expect many small losses and a
few large winners.

**Things to try.** 20/10 (faster, more trades) or 100/50 (slower). The exit window
matters as much as the entry one.

## Daily or hourly candles

Backtests use daily candles unless you choose **Hourly**. The rules stay the same, but
every number counts candles, so on hourly candles a 20-candle average covers 20 trading
hours: about two Xetra days (9 candles each) or three US days (7 each). To keep the same
time span, multiply a daily setting by 9 for Xetra or 7 for US shares.

- Hourly prices go back almost 3 years. That is one market phase, so trust it less than
  a daily backtest over ten years.
- Shorter candles usually mean more trades, and every trade pays a fee and slippage.
  Compare the Fees column before the return.
- The paper bot trades daily candles. A version tuned on hours would read its numbers as
  days there, so don't pick one for paper trading.

## Momentum (`momentum`)

**Idea.** Time-series momentum: an asset that has risen over the past year tends to
keep rising over the next month, and vice versa. It is one of the most studied
effects in finance. Skipping the most recent month ("12-1 momentum") avoids the
short-term reversal that often follows sharp moves.

**Rules.**
- Return = price `skip` days ago ÷ price `lookback` days ago − 1.
- In if that return is positive, out if it is negative.
- With `rebalance: monthly`, the decision is only made on the last trading day of
  each month, which keeps trading (and tax events) low.

**Settings.**
| Setting | Preloaded | Meaning |
| --- | --- | --- |
| `lookback` | 252 | days of past return (252 ≈ one year) |
| `skip` | 21 | most recent days ignored (21 ≈ one month) |
| `rebalance` | monthly | `monthly`, `daily` or `hourly` (hourly candles only) |

**Works well** at sitting out long bear markets while trading rarely, which suits
German tax. **Struggles** at sharp V-shaped turns: it exits after the fall and
re-enters after much of the rebound.

**Things to try.** A 6-month lookback (126) reacts faster. `skip: 0` shows what the
skip month does. Daily rebalancing trades more for usually little gain.

## RSI mean reversion (`rsi_mean_reversion`)

**Idea.** Over a few days, sharp drops in a stock that is in an uptrend tend to
bounce back. The RSI (Relative Strength Index) measures how stretched recent moves
are, from 0 (heavily sold) to 100 (heavily bought). A very short RSI(2) catches
2–3 day sell-offs. The trend filter avoids buying dips in a falling market.

**Rules.**
- RSI over `period` days, using Wilder's smoothing.
- In when RSI < `lower` **and** the price is above its `trend`-day average.
- Out when RSI > `upper`.

**Settings.**
| Setting | Preloaded | Meaning |
| --- | --- | --- |
| `period` | 2 | RSI length in days |
| `lower` | 10 | buy below this RSI |
| `upper` | 70 | sell above this RSI |
| `trend` | 200 | only buy above this many days' average (0 = no filter) |

**Works well** on broad, liquid indices and large stocks in bull markets. Trades
are short and win often. **Struggles** in crashes, where "cheap" gets cheaper.
It is also the most cost-sensitive strategy here: many short trades pay the
minimum fee and turn small gains into taxable events. Real results need bigger
sleeves than the default.

**Things to try.** Fewer instruments with more capital each (Settings) to dilute
the €3 minimum. Thresholds of 5/60 or 15/80. `trend: 0` shows why the filter
matters.

## Bollinger band reversion (`bollinger_reversion`)

**Idea.** Bollinger bands sit a few standard deviations above and below a moving
average. A close below the lower band is unusually low for recent volatility, and
in an uptrend the price often returns to the average.

**Rules.**
- Middle band = `period`-day average. Lower band = middle − `num_std` × standard
  deviation.
- In when the close is below the lower band **and** above the `trend`-day average.
- Out when the close is back above the middle band.

**Settings.**
| Setting | Preloaded | Meaning |
| --- | --- | --- |
| `period` | 20 | days for the average and bands |
| `num_std` | 2.0 | band width in standard deviations |
| `trend` | 200 | only buy above this many days' average (0 = off) |

**Works well** in calm, range-bound uptrends. **Struggles** when a fall turns into
a real downtrend, and it spends most of its time in cash, so it often lags
buy-and-hold in strong bull markets.

**Things to try.** `num_std` 1.5 trades more often; 2.5 waits for deeper dips.

## Buy and hold (`buy_and_hold`)

**Idea.** Buy every instrument on day one and never sell. This is the benchmark
every strategy is compared with, using the same costs and tax. It can't be edited.

---

## Iterating without fooling yourself

Tweaking settings until the backtest looks great is the easiest way to build a
strategy that fails with real money. This is called overfitting. The app's
**Robustness** page has three checks for it. Each one is logged in
`strategies/<name>/validation.csv` and shown on the strategy's page.

- **Train/test split.** Runs the version on the training years and on the later
  test years separately. If the yearly return after tax drops a lot in the test
  years, the settings were probably fitted to the past.
- **Parameter sweep.** Backtests a grid of nearby settings (one or two at a time)
  and draws a heatmap, with the current version outlined. Look for a broad green
  area, not a single bright cell. "Its neighbours" shows the average of the cells
  around the best one: if it is far below the best, the peak is luck. By default it
  only uses the training years, so the test years stay unseen. Any cell can be
  saved as a new version.
- **Walk-forward.** Repeats "tune on the past few years, trade the next year" all
  the way through history. It compares three results on years the tuning never
  saw: re-tuning every year, keeping this version unchanged, and buy-and-hold. If
  re-tuning loses to the unchanged version, the best settings of the past didn't
  stay best, and fine-tuning is mostly fitting noise.

Some habits that help:

1. **Write down why** before you change a setting (the app asks for a note). If the
   reason is only "the number got better", be suspicious.
2. **Prefer broad plateaus over sharp peaks.** If 50/200 works but 45/200 and
   55/200 don't, the result is luck. Good settings have good neighbours.
3. **Keep data aside.** Tune on, say, 2015–2021 (Settings → End), then run the final
   version once on 2022 to today without touching it again.
4. **Compare after costs and tax** with buy-and-hold, not before.
5. **Count the trades.** Results built on a handful of trades are anecdotes.
6. **Mind survivorship bias.** The default instruments are today's winners. A
   strategy that only works on SAP, Apple and Microsoft is probably picking up
   their history, not a real edge.
7. **Paper trade before real money.** Run a fixed version on the paper account for a
   few months and check that live fills match what the backtest expected.

## Strategies from the lab (`recipe`)

Strategies crystallized by the strategy lab use the base `recipe`: their rules are
written out in the version file under `recipe:` (indicators, entry and exit rules),
and their report card sits next to it as `vNNN_report.md`. They passed the lab's gate,
including two years of data the lab never saw while developing them. You can tweak
their params like any other strategy. See docs/LAB.md for the recipe language.
