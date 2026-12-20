> **Example only:** made on random demo prices with the gate switched off, to show the format. Not a real result.

# trend v001

**Stay invested while the medium-term trend is up, step aside when it turns down.**

Crystallized 2026-12-08 13:16:47 by claude from `lab:trend/v002`. Data: demo; research 2015-01-01 to 2024-12-08, locked test 2024-12-09 to 2026-12-08.

## The idea

Hold a stock while its 20-day exponential average is above its 100-day one, and sit in cash otherwise. That keeps you in long rises and out of most long falls.

## The rules

**Hold the stock while all of these are true** (otherwise stay in cash):

- `f > s`

**Where:**

- `f` = 25-day exponential average (setting `fast`)
- `s` = 100-day exponential average (setting `slow`)

Signals use each day's close; orders go in at the next day's open.

## Results

After IBKR costs and German tax, next to simply buying and holding the same instruments.

| Period | Yearly return after tax % | Max drawdown % | Sharpe | Round trips |
| --- | --- | --- | --- | --- |
| Research: this strategy | 7.0 | -21.1 | 0.60 | 26 |
| Research: buy and hold | 8.5 | -37.7 | 0.58 | 2 |
| Locked test: this strategy | 15.6 | -15.1 | 1.17 | 6 |
| Locked test: buy and hold | 19.5 | -18.4 | 1.31 | 2 |

The locked test years were hidden while the strategy was developed and were looked at once.

## Why it should work

Prices trend because investors react slowly to news and then pile in; big funds also rebalance gradually. Selling when the trend turns avoids the worst of crashes, at the cost of whipsaws.

## Inspiration

The classic moving-average crossover (ema_crossover/v001, sma_crossover/v001): we kept the idea and used faster averages.

Library strategies it builds on: `ema_crossover/v001`, `sma_crossover/v001`

## How it evolved

v001 used 20/100. We tried 10/50 (too many trades eaten by fees) and 50/200 (too slow to exit).

| Version | Change | Yearly after tax % (research) | Round trips |
| --- | --- | --- | --- |
| `lab:trend/v001` | first try 20/100 | 7.82 | 27 |
| `lab:trend/v002` | slower fast average | 7.04 | 26 |

## When it struggles

Sideways, choppy markets: it buys after rises and sells after dips, losing a little each time.

## Checks it passed

| Check | Result |
| --- | --- |
| automatable | recipe ok |
| enough trades | 26 |
| works on several instruments | 2 of 2 positive |
| deflated Sharpe | 0.969 (Sharpe 0.60, luck threshold 0.02, 2 tries) |
| robust to nearby settings | neighbours keep 103% (7.28 vs 7.04 %/yr) |
| walk-forward | 67% of 6 test windows positive after tax |
| beats buy-and-hold on the locked holdout | 15.56 %/yr after tax vs 19.45; max drawdown -15.1% vs -18.4% |

Not investment advice. Paper trade it before real money.
