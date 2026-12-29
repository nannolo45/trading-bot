# Trading bot starter (Germany, IBKR)

A small, readable Python project to backtest simple stock strategies the way they
would run for a private investor in Germany trading through Interactive Brokers,
and later to run the same strategy on an IBKR paper account.

It is a learning and research tool, not financial or tax advice.

## What it does

- **Data:** daily prices from Yahoo Finance (via `yfinance`) for Xetra listings
  (`SAP.DE`, `SXR8.DE`) and US stocks (`AAPL`, `MSFT`), plus the EUR/USD rate.
  Data is cached in `data_cache/`.
- **Strategy library:** seven preloaded strategies (SMA and EMA crossovers, MACD
  trend, Donchian breakout, 12-1 momentum, RSI and Bollinger mean reversion), always
  compared with `buy_and_hold` on the same instruments. Every tweak is saved as a
  new version in `strategies/<name>/vNNN.yaml`, with each version's backtest
  results logged in `strategies/<name>/results.csv`.
  [docs/STRATEGIES.md](docs/STRATEGIES.md) explains each strategy (also in the app's
  Guide page).
- **Monthly switch:** the `stocks_bonds_gold` portfolio holds one fund at a time, the
  strongest of the S&P 500 fund, euro government bonds and gold over six months, and
  chooses again each month. It brings its own three funds, so your instrument list stays
  as it is. See [docs/STRATEGIES.md](docs/STRATEGIES.md).
- **Steady-trend stocks:** the `steady_trend_stocks` portfolio ranks the 500 companies in
  the S&P 500 each month and holds the ten that rose most steadily, or cash while the
  index is below its 200-day average. Meant for following on paper.
- **Portfolios:** all instruments share one account, like at IBKR. A portfolio
  version (`portfolios/<name>/vNNN.yaml`) picks one or more strategy versions, a
  sizing method (equal weight by default, fixed amount, or inverse volatility), a
  cash limit (most invested, largest position, number of positions, cash floor) and
  fee-aware trading rules. Tax lots are first-in, first-out. Preloaded: `core`
  (v001 without, v002 with risk limits) and `trend_vote`.
- **Risk limits:** stop-losses (fixed, trailing or ATR), a hard position cap and a
  drawdown / daily-loss kill switch, tested in backtests and enforced by the paper
  bot. Stops are real GTC stop orders at IBKR.
- **Out-of-sample checks** (Test > Robustness): train/test split, parameter sweeps with a
  robustness heatmap, and walk-forward analysis, all after costs and tax and logged
  per version in `strategies/<name>/validation.csv`.
- **Strategy lab for AI agents:** Claude or other AI agents (and you) write new
  strategies as rule recipes, backtest and validate them, and crystallize the ones
  that pass a strict gate (locked holdout years, deflated Sharpe, walk-forward,
  robustness) into the library, each with an easy-to-read brief on what it does,
  why it should work and what inspired it. Use it from the command line (`lab.py`), as MCP
  tools (`lab_mcp.py`, started with one button on the app's AI lab page) or on the AI lab page itself (Bots & agents > AI lab).
  The lab never changes what the paper account trades. See [docs/LAB.md](docs/LAB.md).
- **Gatekeeper (phase 0, shadow mode):** every weekday morning the scheduler records the
  situation for the paper strategy and what simple caution rules would decide, without
  acting on it. The lab can replay past years to build training data for a future local AI
  gatekeeper. Since 1.11 a local AI model on your PC (Qwen3.5 in LM Studio or Ollama) can add its opinion,
  also only logged. See [docs/GATEKEEPER.md](docs/GATEKEEPER.md) and the Lab page, Gatekeeper tab.
- **Costs:** IBKR Fixed pricing (Xetra 0.05%, min €3, max €99; US $0.005/share,
  min $1), the EUR→USD conversion fee on US trades, and 0.05% slippage.
- **German tax:** realised gains in EUR, 30% partial exemption on equity ETFs,
  share losses only against share gains (Aktienverlusttopf), loss carry-forward,
  €1,000 allowance, 25% + Soli (+ church tax if set).
- **Paper trading:** `paper_trade.py` computes today's target positions and can
  send them to an IBKR **paper** account. It is off until you turn it on. Every
  order is a limit order within 5% of the last close, with a maximum value per order
  and per day.
- **Paper vs backtest:** each evening the account's value, positions and fills are
  saved in `paper/` and compared with a "shadow" backtest of the same version:
  tracking gap, missed or extra trades, slippage and fees, and a suggested
  slippage setting from your real fills.
- **Phone alerts** through ntfy (a container on the NAS) or Telegram: orders, errors,
  stops, the kill switch, tracking gap and an evening summary, with quiet hours.
- **Tax export:** realised gains and losses, dividends and withholding tax per
  year, by line of Anlage KAP and KAP-INV, from an IBKR Flex Query (or a backtest).
- **Web app:** `app.py` (Streamlit) to run backtests, tweak strategies and
  settings, browse past runs and control paper trading from a PC or phone browser.
  The sidebar has four sections plus Settings, and each section's pages are tabs:
  - **Strategies**: Library (what each strategy does, tweak and save versions),
    Combine into a portfolio, Compare versions, Guide.
  - **My portfolio**: Overview (what the paper account holds now), Paper vs backtest,
    Tax export.
  - **Test**: Backtest, Replay day by day (watch a run unfold on real past or
    simulated prices), Robustness, History.
  - **Bots & agents**: Paper bot, Safety limits, Alerts, AI lab.

  Each page is a module in `ui/`; the menu is in `ui/nav.py`. It runs on one
  machine (your UGREEN NAS), so every device sees the same data.

## Run it on the UGREEN NAS (recommended)

The NAS runs three Docker containers: the web app, and, once you want paper
trading, IBKR's gateway (paper login only) plus a scheduler that runs the bot every
weekday morning. Your phone and PC reach the app privately through Tailscale.

**Check first:** this was written for a UGREEN NASync DH4300 Plus (ARM CPU, 8 GB
RAM). Open the App Center and make sure the **Docker** app is installed. Every
image used here has ARM64 builds.

1. **Copy the folder** `trading-bot` to the NAS, for example to a shared folder
   `docker/trading-bot`.
2. **Create the settings file:** copy `.env.example` to `.env` in that folder and
   set `APP_PASSWORD`. Leave the IBKR lines empty for now.
3. **Start the app:** in the Docker app go to *Project → Create*, choose the
   `trading-bot` folder (it finds `docker-compose.yml`) and start it. Or over SSH:
   `cd /volume1/docker/trading-bot && docker compose up -d`
4. **Open it at home:** `http://<NAS-IP>:8501`.
5. **Reach it from anywhere with Tailscale (free):**
   - Install Tailscale on the NAS: from the App Center if it is listed, otherwise as
     a Docker container (`tailscale/tailscale` image, see Tailscale's Docker guide).
   - Install the Tailscale app on your phone and PC and sign in with the same account.
   - Open `http://<NAS-tailscale-name>:8501` on any of them. Add it to your phone's
     home screen so it opens like an app.
   - Don't forward port 8501 on your router. Tailscale keeps the app off the
     public internet.

Your settings (`config.yaml`), strategy versions (`strategies/`), results
(`runs/`), price cache and old settings (`config_history/`) stay in that folder on
the NAS. Include it in your NAS backups.

**Turn on paper trading on the NAS** (once you have an IBKR paper account):
1. Put the paper username and password in `.env` (`TWS_USERID`, `TWS_PASSWORD`).
2. Start with the paper profile: `docker compose --profile paper up -d`
   (in the Docker app, edit the project and add the `paper` profile).
3. In the web app's **Bots & agents > Paper bot** page, switch it on, pick the strategy and press
   *Preview today's orders*.
4. The scheduler runs every weekday at the time you set (08:30 by default). It only
   logs a preview until you switch on *Send orders automatically*. Everything is
   logged in the page's log. At 22:30 it saves a snapshot for the *Paper vs
   backtest* page.
5. **Alerts (optional):** the paper profile also starts ntfy on port 8090. Set
   `NTFY_BASE_URL` in `.env` to the address your phone uses (for example
   `http://<NAS Tailscale name>:8090`), install the ntfy app, add that server and
   subscribe to the topic you choose on the *Alerts* page, then switch alerts on
   there and press *Send a test alert*. For Telegram instead, put
   `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`.
6. **Share with Claude (optional):** the page of that name under **Bots & agents** sends the
   account's value, positions, fills and log to a private GitHub repository every weekday
   evening, so Claude can check the real results. It shows how to create the access key.
7. **Tax export (optional):** create a Flex Query and a Flex Web Service token in
   the IBKR portal (steps on the *Tax export* page), put the token in `.env` as
   `IBKR_FLEX_TOKEN` and the query id on that page.

The gateway is fixed to `TRADING_MODE: paper`, it isn't reachable from outside
Docker, and the bot refuses live ports and any account that isn't a `DU…` paper
account. Going live later would mean changing those settings deliberately.

**Updates install themselves.** Each new version is pushed to the private GitHub
repository `nannolo45/trading-bot`; GitHub tests it, builds the image
(`.github/workflows/docker.yml`) and publishes it as `ghcr.io/nannolo45/trading-bot`.
The `updater` container (Watchtower) checks every night at 03:00 and restarts the
app and scheduler on the new image. To install right away, press **Update now** in
the app's Settings page. Only the app and scheduler are updated, never the IBKR
gateway. Your `config.yaml`, `strategies/`, `portfolios/`, `runs/`, `paper/`, `lab/`,
`lab_data/` and price cache live in the NAS folder and are never touched by an update.
The version at the bottom of the sidebar shows what is running; `tradebot/__init__.py`
lists the changes. A version whose tests fail on GitHub is never published.

**Switching an existing install to automatic updates (once):** in the Docker app,
open the `trading-bot` project, replace its compose file with the new
`docker-compose.yml` and redeploy. Nothing in `.env` needs to change.

**Light or dark:** the app follows your phone's or PC's light/dark setting. To pick
one yourself, open the ⋮ menu at the top right and choose System, Light or Dark. Each browser remembers its own choice. The colours of both
themes are in `.streamlit/config.toml`.

## Run it on a PC instead

```bash
pip install -r requirements.txt "streamlit>=1.50"
streamlit run app.py
```

## Run a backtest from the command line

Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python backtest.py                 # real data, 2015 to today
python backtest.py --demo          # synthetic prices, no internet needed
python backtest.py --candles 1h    # hourly candles, almost 3 years
python -m pytest -q                # checks for the tax, fee and IBKR logic
```

It prints one row per strategy (final value, CAGR, volatility, Sharpe, max
drawdown, round trips, fees, tax, value after tax) and writes to `reports/`:

| File | Contents |
| --- | --- |
| `summary.csv` | the table above |
| `equity.csv`, `equity.png` | daily portfolio value per strategy |
| `trades_<strategy>.csv` | every order with price, fees and EUR/USD rate |
| `tax_lots_<strategy>.csv` | each round trip with cost, proceeds and gain in EUR |
| `tax_by_year_<strategy>.csv` | the yearly tax calculation and loss carry-forward |

Change instruments, dates, fees and your tax details (church tax, how much of the
€1,000 allowance is free) in the web app's Settings page, or in `config.yaml`.

**Strategies and versions.** In the app's Strategies > Library page, pick a strategy and
version, change its settings, and *Try it now* (backtest without saving) or *Save
as new version*. *Save as a new strategy* starts a new folder. From the command line:

```bash
python backtest.py --list                                   # every strategy version
python backtest.py --strategies sma_crossover/v002 momentum # a version, or a name = latest
python backtest.py --strategies all                         # latest version of each
```

A new strategy idea usually doesn't need Python: write it as a rule recipe in the
strategy lab (`python lab.py draft my_idea --recipe idea.yaml`, see docs/LAB.md).
To add a new kind of strategy in code, write a function in `tradebot/strategies.py`,
register it in `STRATEGIES` and `PARAMS`, add `strategies/<name>/v001.yaml`, and
add a section to `docs/STRATEGIES.md` whose heading ends in `` (`<name>`) ``. A profile in
`docs/profiles.yaml` is optional.

## Turn on paper trading (later)

1. Open an IBKR account (IBKR Ireland serves German residents) and request a
   paper trading account in the Client Portal. Paper account ids start with `DU`.
2. Install and log in to **TWS** or **IB Gateway** with the paper login. In
   TWS go to *Global Configuration → API → Settings*, tick *Enable ActiveX and
   Socket Clients*, and check the port: 7497 (TWS paper) or 4002 (Gateway paper).
3. In `config.yaml` set `ibkr.enabled: true`, the port, and which strategy version
   to run (for example `sma_crossover/v001`).
4. `python paper_trade.py` prints the orders it would place. Add `--execute` to
   send them. Run it once a day before the markets open, for example at 08:30
   German time: the backtest also trades at the next open.

On the NAS, follow the Docker steps above instead of 1–2.

Safety rails: it refuses the live ports (7496, 4001, and 7498/4003 in Docker), refuses accounts that are not
paper accounts (`DU…`), and only sends orders with `--execute`. Without IBKR market
data subscriptions it falls back to Yahoo prices for the signals.

## Assumptions and limits

These are deliberate simplifications. Check the numbers that matter to you.

- **Hourly candles** (`--candles 1h`, or Hourly in the app) come from Yahoo too, which
  only keeps about the last 730 trading days. Re-downloading keeps older hours already
  in `data_cache/`. Yahoo adjusts hourly prices for splits only, so the bot adds the
  dividend adjustment from the daily prices. Times are German time. Lookbacks count
  hours: a Xetra day has 9 candles and a US day 7. Signals trade at the next hour's
  open. Volatility and Sharpe use daily values, so they compare with daily runs.
  Paper trading, the safety limits page and the AI lab use daily candles only.
- **Prices** are Yahoo's split- and dividend-adjusted daily bars. Dividends
  therefore appear as price gains: the model does not tax them separately and
  ignores US dividend withholding (15% with a W-8BEN, credited in Germany).
- **Fills** happen at the next day's open plus slippage. Whole shares only. No
  partial fills, no market impact, no shorting, no leverage.
- **Sleeves (strategy versions):** capital is split equally across instruments
  and never rebalanced between them. Each sleeve is either fully invested or in
  cash. **Portfolio versions** share one cash pool instead. Cash earns no interest
  in either mode.
- **Stops on daily bars** are simulated cautiously: if the open is already below
  the stop the sale happens at the open, otherwise at the stop price when the day's
  low touches it. In paper trading, new positions get their stop order from the
  next morning's run.
- **Tax** is calculated per year but not taken out of the portfolio during the
  backtest. It is subtracted at the end (`final_after_tax_eur`). With
  `close_at_end: true` everything is sold on the last day, so buy-and-hold also
  pays tax on its gains and the comparison is fair. Not modelled: the
  Vorabpauschale on accumulating ETFs, losses or allowance used at other banks,
  and joint filing for married couples (€2,000 allowance).
- **Fees** are IBKR Ireland Fixed pricing as published in December 2026. Tiered
  pricing, exchange fees and market data subscriptions (about €16/month for
  Xetra, a few dollars for US) are not included.
- **FX:** every US trade converts EUR↔USD at that day's Yahoo EUR/USD close. In
  practice you might keep a USD balance and convert less often.
- **Survivorship bias:** the backtest uses companies that exist and are well
  known today, which makes any stock-picking result look better than it would
  have been.
- **EU rules:** US-listed ETFs (SPY, QQQ…) can't be bought by EU retail investors
  because they have no KID (PRIIPs). Use UCITS ETFs such as `SXR8` instead.
- **Your tax return:** IBKR doesn't withhold German tax. You report gains,
  dividends and losses yourself in Anlage KAP (and KAP-INV for funds). The
  `tax_lots` and `trades` files are a starting point for that, not a substitute
  for a tax adviser.

## Layout

```
app.py                 web app shell: password, sidebar menu
ui/                    one module per page (render(cfg)); ui/common.py has shared helpers
portfolios/            portfolio versions: <name>/vNNN.yaml, results.csv
paper/                 paper account snapshots, fills and kill-switch state (created at runtime)
scheduler.py           daily paper trading run (used in Docker)
Dockerfile, docker-compose.yml, .env.example   NAS setup
backtest.py            run backtests and write reports
paper_trade.py         IBKR paper trading (off by default)
config.yaml            instruments, default strategies, fees, tax, IBKR settings
strategies/            strategy library: <name>/vNNN.yaml, results.csv, validation.csv
docs/STRATEGIES.md     strategy guide (also in the app)
docs/profiles.yaml     "How it behaves" on each strategy page: crash tests, holding time, upside
tradebot/data.py       Yahoo download, cache, synthetic demo data
tradebot/strategies.py strategy logic and parameter ranges
tradebot/library.py    loading and saving strategy versions
tradebot/validation.py train/test, parameter sweeps, walk-forward
docs/ROADMAP.md        plan for the next features
docs/LAB.md            the strategy lab for AI agents: recipes, gate, MCP setup
docs/GATEKEEPER.md     the gatekeeper: situation cards, rule baseline, shadow log, replay
tradebot/gatekeeper.py gatekeeper phase 0 (never changes orders)
tradebot/gatekeeper_model.py  gatekeeper phase 1: the local model's opinion (LM Studio or Ollama)
tradebot/blind.py      blind mode: agents see ASSET_1.. instead of instrument names
lab.py, lab_mcp.py     strategy lab command line and MCP server
tradebot/recipe.py     rule recipes (strategies as data)
tradebot/lab.py        lab drafts, locked holdout, budget, promotion gate, crystallize
lab/, lab_data/        lab drafts, experiment log, journal; unpacked data snapshot
tradebot/costs.py      IBKR fees, FX fee, slippage
tradebot/engine.py     the backtest loop (sleeves) and run() for any version
tradebot/portfolio.py  shared-cash portfolio engine, sizing, cash limit, FIFO lots
tradebot/risk.py       stop-losses, position cap, kill switch
tradebot/universes/    stock lists a portfolio can choose from
tradebot/paper_tracking.py  snapshots and the shadow-backtest comparison
tradebot/alerts.py     ntfy / Telegram alerts
tradebot/share.py      daily upload of the paper numbers to a private GitHub repository
tradebot/kap_export.py IBKR Flex Query download and the Anlage KAP / KAP-INV report
tradebot/tax.py        German tax rules
tradebot/report.py     metrics and report files
tradebot/ibkr.py       ib_async connection and order logic
tests/                 checks for tax, fees, strategies (incl. no look-ahead), versions, portfolios,
                       risk, paper bot, tracking, alerts, tax export, the lab and every app page
```
