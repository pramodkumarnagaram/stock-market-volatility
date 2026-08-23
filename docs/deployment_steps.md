# Deployment Steps

## Phase 0: Accounts and Subscriptions

1. Upstox developer app
   - Create app in Upstox developer console.
   - Generate API credentials and access token.
   - Export as `UPSTOX_ACCESS_TOKEN`.
   - Download/resolve instrument keys for configured symbols.

2. Manual practice trading
   - Use Neostox or another practice platform manually.
   - The app sends/records alerts only.
   - Automated order placement is parked until manual testing is complete.

3. OpenAI API
   - Create API project and key.
   - Use GPT-5.6 Sol for deep daily reviews and strategy analysis.
   - Use GPT-5.6 Luna/Terra for cheaper routine summaries and alert explanations.

4. AWS
   - Create IAM user/role for deployment.
   - Create S3 bucket for data/model artifacts.
   - Create PostgreSQL RDS or start with local DuckDB for experiments.
   - Create Secrets Manager entries for broker and LLM credentials.

## Phase 1: Real Data API

1. Fill `config/upstox_instruments.yaml`.
2. Add `/api/snapshots` endpoint backed by Upstox REST.
3. Add `/api/candles/{symbol}` endpoint for historical minute candles.
4. Store raw candles in S3 or local data folder.
5. Add validation checks for missing candles, stale ticks, and bad OHLC values.

## Phase 2: Manual Trade Logging API

1. Add database tables:
   - predictions
   - alerts
   - manual_trades
   - manual_exits
   - outcomes
   - model_runs
2. Add `/api/predict` for low-zone prediction.
3. Add `/api/manual/status` to show manual execution mode.
4. Add `/api/manual/trades` for manual entry logging.
5. Add `/api/outcomes/daily` for post-market evaluation.
6. Add email alert delivery.

Current local endpoints:

```text
GET  /api/analyze
GET  /api/manual/status
GET  /api/manual/trades
POST /api/manual/trades?symbol=ICICIBANK&quantity=1
```

The current trade endpoint records that the user manually placed or intends to place a trade outside this app. It deliberately keeps `auto_orders_enabled=false`.

## Phase 3: Models

1. Baseline numeric model:
   - LightGBM or XGBoost.
   - Predict low-zone quantiles, target-hit probability, and stop-loss probability.
2. LLM review model:
   - Daily failure summaries.
   - News/report context.
   - Strategy improvement suggestions.
3. Model registry:
   - Save model version, features, training date, metrics, and deployment status.

## Phase 4: Cloud Deployment

1. Containerize the app with Docker.
2. Deploy to AWS Lightsail or EC2 for early experiments, or Azure App Service / Container Apps if you prefer Azure.
3. Store secrets outside code:
   - AWS Secrets Manager or Azure Key Vault
   - `UPSTOX_ACCESS_TOKEN`
   - `OPENAI_API_KEY`
   - SMTP credentials
4. Move to ECS/Fargate or Azure Container Apps when background workers and live feeds are stable.
5. Add scheduled jobs:
   - 08:45 IST pre-market preparation.
   - 09:15-15:30 IST market monitor.
   - 15:45 IST post-market outcome evaluation.
   - Nightly/weekly retraining.
6. Add CloudWatch or Azure Monitor logs and alarms.

## Phase 4A: Real-Time Upgrade

1. Replace 5-minute REST refresh with Upstox WebSocket market feed.
2. Keep REST as fallback.
3. Save each tick/candle to PostgreSQL/TimescaleDB.
4. Recompute signal state every 1-5 minutes.
5. Send email alerts only when a new symbol enters alert state.
6. Keep execution manual until the manual-trade ledger is reliable.

## Phase 5: Broker Automation Later

1. Choose an API-capable broker or sandbox.
2. Implement authentication and quote/order adapters.
3. Implement paper/sandbox order adapter.
4. Only after stable manual results, add live order adapter with:
   - kill switch
   - max daily loss
   - max trades per day
   - manual approval option
   - order audit log

## Required Secrets

```text
UPSTOX_ACCESS_TOKEN
OPENAI_API_KEY
SMTP_HOST
SMTP_PORT
SMTP_USERNAME
SMTP_PASSWORD
ALERT_EMAIL_TO
```

Use comma-separated recipients for multiple alert emails:

```text
ALERT_EMAIL_TO=first@example.com,second@example.com
```

Do not store secrets in git.

Use `.env.example` as the local template and put real values in an untracked `.env` file or AWS Secrets Manager.
