# Intraday Low Prediction Lab

MVP workspace for an alert-first trading research product focused on a small NSE universe:

- 20 configured liquid NIFTY 50-style stocks
- Top 3 stocks from NIFTY Bank
- Top 3 configured stocks from NIFTY IT for now
- Mandatory symbols include SBIN, ICICIBANK, HDFCBANK, RELIANCE, INFY, TCS, HCLTECH, and other configured NIFTY names

The first goal is not automated trading. It is to learn daily from manual paper/practice trades:

1. Select a liquid watchlist.
2. Predict an intraday low zone, not a magic exact low.
3. Alert only when price enters the zone and risk/reward is acceptable.
4. Place trades manually in Neostox or another practice platform.
5. Record manual execution, exit, outcome, miss, and failure reason.
6. Retrain/evaluate before promoting any strategy.

This is research software, not financial advice. Any automated order path is parked until manual testing proves the workflow is useful.

## Recommended Stack

- Data/trading API: start with `upstox`, because you already have an account. Keep Zerodha/DhanHQ as later adapter options.
- Execution: manual for now. Use Neostox or another platform yourself after receiving an alert.
- Numeric model: gradient boosting baseline first, then TFT/N-BEATS/TimesFM-style sequence models after enough intraday data.
- LLM model: OpenAI for sentiment/news review, alert explanation, strategy review, and post-trade failure analysis. LLMs are not used as the direct price predictor.
- Alerts: SMTP email first; Telegram/WhatsApp/Slack can be added after signal quality is proven.
- Storage: DuckDB locally for research, PostgreSQL for production.

## Repo Layout

```text
config/universe.yaml       Watchlist policy and seed symbols
config/upstox_instruments.yaml
                           Symbol to Upstox instrument_key mapping
docs/product_plan.md       Product architecture and rollout plan
src/lowday_lab/            Strategy, universe, provider, and alert interfaces
tests/                     Unit tests for strategy behavior
```

## Strategy Contract

The system predicts a buy zone and produces an alert only when all gates pass:

- confidence is above threshold
- predicted upside is at least target percentage
- stop loss is within max risk
- current price is inside the predicted low zone
- market regime filter allows long trades

Manual trade logging records whether the trade reached +1%, +2%, stop loss, or no-fill/no-target.

## Quick Start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
```

The package currently ships with provider interfaces and a deterministic strategy core. Broker credentials, live feeds, model training jobs, and dashboard/API endpoints should be added in the next implementation slice.

## Run Local Dashboard

```powershell
python local_app.py
```

Open `http://127.0.0.1:8765`.

The local dashboard starts prediction only after 09:40 IST on market days. Alert confidence
is time-window based: 65% from 09:40-11:30, 70% from 11:30-13:30, 75% from
13:30-14:45, and no fresh buy alerts after 14:45 IST. It requires live Upstox snapshots for analysis. If Upstox credentials,
instrument keys, or network/API access are unavailable, the dashboard shows the Upstox
error and does not generate deterministic fallback predictions. It also exposes manual
trade logging endpoints:

- `GET /api/analyze`
- `GET /api/manual/status`
- `GET /api/manual/trades`
- `POST /api/manual/trades?symbol=ICICIBANK&quantity=1`
- `POST /api/llm/review`

Broker order automation is deliberately parked; you can manually place and redeem trades outside the app.

## LLM Usage

The dashboard uses OpenAI only when you click **Review alert with AI**. This keeps token usage under your control.

LLM responsibilities:

- explain the current alert in simple language
- summarize risk and stop/target discipline
- later: analyze news and sentiment
- later: review failed/manual trades for improvement

Numeric low-zone prediction remains market-data driven.

## Manual Suggestion Output

The dashboard ranks the configured stocks and shows:

- best stock to watch
- predicted low zone
- likely low-time window
- manual entry range
- stop level
- 1% and 2% sell targets

On weekends or outside market hours, the app marks the market as closed and treats suggestions as planning/review data.

## Upstox Setup

Create an Upstox developer app, generate an access token, and set it in the shell:

```powershell
$env:UPSTOX_ACCESS_TOKEN = "your_access_token"
```

Then fill `config/upstox_instruments.yaml` with Upstox `instrument_key` values for the selected symbols. Upstox quote and candle endpoints require these keys, not plain symbols.

The first implemented adapter uses:

- `GET /v3/market-quote/ohlc` for current daily OHLC snapshots.
- `GET /v3/historical-candle/{instrument_key}/minutes/1/{to_date}/{from_date}` for 1-minute candles.

Live WebSocket streaming should be the next provider slice after the REST adapter is validated with your account token.

## Cloud Setup Plan

Recommended experiment deployment:

- AWS Lightsail or EC2 first, then ECS/Fargate after the app is stable.
- PostgreSQL RDS for trades, candles, predictions, alerts, and outcomes.
- S3 for raw candle files, model artifacts, and daily reports.
- AWS Secrets Manager for Upstox, OpenAI, SMTP, and later broker credentials.
- EventBridge Scheduler for pre-market, intraday, post-market, and retraining jobs.

Keep automated order placement disabled until the manual-trade ledger proves the strategy has positive expectancy after costs.
