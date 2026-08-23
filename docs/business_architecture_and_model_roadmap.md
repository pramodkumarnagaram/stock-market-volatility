# Lowday Lab Business Architecture And Model Roadmap

## 1. Executive Summary

Lowday Lab is an alert-first intraday stock research system for selected NSE stocks. The current system watches live market data from Upstox, evaluates whether a stock has entered a possible intraday low buying zone, and sends an email alert for manual paper-trading review.

The system does not place real trades. It is designed to support manual decision-making, paper trading, and learning from outcomes before any automation is considered.

The current AWS deployment is working with:

- EventBridge Scheduler
- AWS Lambda
- Upstox live market data
- AWS SES email alerts
- S3 state storage

The next business objective is to move from the current rule-based baseline to a historical-data-trained model that learns from alerts, failures, and trade outcomes.

## 2. Current Production Flow

```text
EventBridge Scheduler
  -> triggers Lambda every 1 minute during market monitoring hours

Lambda
  -> checks market timing rules
  -> connects to Upstox
  -> fetches live quote/OHLC snapshots
  -> reads curated/daily_ohlc/daily_ohlc.csv from S3
  -> estimates expected low zone and expected high using historical daily OHLC behavior
  -> applies confidence and risk gates
  -> sends email alert through AWS SES if alert is valid
  -> saves latest analysis and sent-alert history to S3
```

## 3. What Has Been Achieved

The current implementation has achieved the following:

- Live AWS scheduled execution is working.
- Email delivery through AWS SES is working.
- Multiple alert recipients are supported.
- Upstox live data is required for analysis.
- Deterministic fake fallback predictions are disabled.
- If Upstox is unavailable, the system reports the error and does not generate fake alerts.
- Prediction is blocked before 09:40 IST.
- Fresh buy alerts are blocked after 14:45 IST.
- Alert confidence thresholds change by time of day.
- Duplicate alert emails are prevented using S3 sent-alert state.
- Daily OHLC history from S3 can be used by Lambda when `DAILY_OHLC_S3_KEY` is configured.
- AWS Lambda requires `STATE_BUCKET` and `DAILY_OHLC_S3_KEY`; it does not depend on local daily data files.

## 4. Market Timing Policy

The system uses the following intraday schedule:

```text
09:15-09:40 IST
  Observe only. No prediction.

09:40-11:30 IST
  Main alert window. Minimum confidence: 65%.

11:30-13:30 IST
  Secondary pullback window. Minimum confidence: 70%.

13:30-14:45 IST
  Late high-confidence window. Minimum confidence: 75%.

After 14:45 IST
  No fresh buy alerts.
```

The reason for starting after 09:40 is that the first 25 minutes of trading are often noisy. By 09:40, the system has useful information about the opening range, early high and low, volume, gap direction, and market/sector behavior.

## 5. Current Alert Logic

An alert is sent only when all required gates pass:

```text
Live Upstox data is available
Current time is inside an allowed alert window
The stock price enters the predicted low zone
Confidence is above the time-window threshold
Stop loss is within the configured risk limit
The same alert was not already sent today
```

Current risk/target structure:

```text
Entry price = current live price when it enters the low zone
Stop loss = around 0.6% below entry
Target 1 = 1% above entry
Target 2 = 2% above entry
```

## 6. What "Low Zone" Means Now

The upgraded prediction uses historical daily OHLC behavior as the anchor.

Instead of simply using today's live low, the system looks at past daily records and asks:

```text
For this stock, how far below open does it normally make its daily low?
After making a low, how much room does the stock usually have toward the high/close?
```

This creates an expected low zone and expected high zone.

### Example: INFY

Assume historical daily data says INFY often makes its low around 0.6% to 0.9% below open.

Today Upstox live data says:

```text
Day open: 1510
Current price: 1501
```

The historical daily model estimates:

```text
Expected low zone: 1496-1501
Expected high: 1518
```

If the current price is 1501, the stock is inside the expected low zone.

Then the system checks whether the +1% target has enough room:

```text
Entry: 1501
1% target: 1516
Expected high: 1518
```

Because expected high is above the 1% target, the setup has possible room.

The alert is sent only if all other gates pass:

```text
Upstox live data available
Daily OHLC history available
Current time is inside allowed alert window
Current price is inside expected low zone
Confidence passes threshold
Stop loss is acceptable
No duplicate alert was already sent
```

## 7. Important Current Limitation

The daily OHLC model is stronger than the earlier simple baseline, but it is still not a full intraday sequence model.

Daily high/low data can show range potential:

```text
How far below open does the stock usually go?
How far above low does it usually recover?
How often does it close at least 1% above the low?
```

But daily data does not always tell whether the high happened before or after the low. For exact sequence learning, the system would need intraday candles or live minute snapshots after each alert.

Therefore, the current daily model should be treated as:

```text
Historical range prediction + live trigger validation
```

not as:

```text
Guaranteed intraday path prediction
```

## 8. Target Future Model

The future model should answer a more useful business question:

```text
If this stock enters this low zone after 09:40, what is the probability that it reaches +1% before hitting the stop loss?
```

That is better than simply asking:

```text
What will the stock price be?
```

The model should predict:

- Probable intraday low zone
- Best low-time window
- Probability of hitting +1%
- Probability of hitting stop loss
- Whether the setup should be avoided

## 9. What Data The Model Needs

The model should be trained on historical and live data such as:

```text
timestamp
symbol
open
high
low
close
volume
VWAP
previous close
gap percentage
opening range high
opening range low
day high so far
day low so far
volume ratio
ATR or volatility
NIFTY 50 trend
sector index trend
time of day
```

It also needs outcome data:

```text
alert time
suggested entry zone
actual price after alert
target 1% hit or not
target 2% hit or not
stop loss hit or not
maximum profit after alert
maximum loss after alert
time to target
time to stop
failure reason
```

## 10. Learning From Failures

The model does not require real stock purchases to learn from failures.

It can learn from:

- Historical backtests
- Paper alerts
- Manual practice trades
- Missed setups
- Stop-loss outcomes
- No-target outcomes

Example failure:

```text
Symbol: INFY
Alert time: 10:10
Entry zone: 1500-1506
Current price at alert: 1503
Target 1: 1518
Stop: 1494
Outcome: stop hit before target
```

The system can later analyze why it failed:

```text
NIFTY IT was weak
INFY was below VWAP
Selling volume was high
Alert happened during a downtrend
```

Next time, the model can reduce confidence for similar conditions.

## 11. Recommended Model Roadmap

### Phase 1: Data Storage

Store all snapshots, alerts, and outcomes.

Recommended storage:

```text
S3 first
PostgreSQL or TimescaleDB later
```

### Phase 2: Outcome Tracking

Record what happened after each alert:

```text
Did it hit +1%?
Did it hit stop loss?
How long did it take?
Was the alert too early or too late?
```

### Phase 3: First Self-Trained Model

Use a tabular model such as:

```text
LightGBM or XGBoost
```

These models are cost-effective, fast, and good for structured market features.

### Phase 4: Shadow Mode

Run the trained model beside the current baseline without using it for live decisions immediately.

```text
Baseline model sends alerts
New model predicts silently
Compare results after market close
```

### Phase 5: External Model Benchmark

After the self-trained model is measurable, compare it with external forecasting models:

- TimeGPT
- Google TimesFM
- Amazon Chronos
- Lag-Llama

Only pay for an external model if it performs better than the internal model on actual NSE intraday backtests.

## 12. When To Introduce External Models

External models should be introduced after the system has:

- Clean historical candle data
- Stored alert history
- Outcome labels
- A basic self-trained benchmark model

Recommended timing:

```text
After 2-4 weeks of reliable stored data and backtesting
```

The first paid model to test should be TimeGPT because it is API-based and easier to integrate quickly.

## 13. Business Value

The value of this approach is that it avoids jumping directly into automated trading. Instead, it builds discipline in stages:

```text
Live data reliability
Alert delivery
Manual validation
Outcome measurement
Failure learning
Model improvement
External model comparison
Automation only after evidence
```

This reduces operational and financial risk while creating a measurable research system.

## 14. Next Recommended Work

The next engineering step is to add persistent storage for:

- Live snapshots
- Generated predictions
- Sent alerts
- Paper trade outcomes
- Daily failure summaries

After that, the project can move into historical backtesting and the first trained model.

## 15. Historical Candle Pipeline

The project now supports building a historical confidence artifact from local PostgreSQL
5-minute candles.

Expected candle table columns:

```text
symbol
timestamp
open
high
low
close
volume
```

Recommended local environment variables:

```text
DATABASE_URL=postgresql://user:password@localhost:5432/market_data
CANDLE_TABLE=candles_5m
STATE_BUCKET=your-s3-bucket-name
```

Build historical confidence:

```powershell
python scripts/build_historical_confidence.py
```

Upload the generated model artifact to S3:

```powershell
python scripts/upload_artifact_to_s3.py
```

The generated file is:

```text
data/model_artifacts/historical_confidence.json
```

This file summarizes, per stock, how often historical low-zone entries reached the
+1% target before hitting the 0.6% stop loss.

### Current Local PostgreSQL Findings

The local PostgreSQL candle table `public.candles_5m` was inspected.

Current available data:

```text
Rows: 9,646,275
Date range: 2025-08-01 09:15 IST to 2026-08-20 15:25 IST
Configured symbols tested: HCLTECH, HDFCBANK, ICICIBANK, INFY, RELIANCE, SBIN, TCS
```

The first historical backtest used the current simple low-zone rule:

```text
Prediction time: after 09:40 IST
Low zone: early day low to 0.4% above that low
Target: +1%
Stop loss: -0.6%
```

Result:

```text
HCLTECH: 1 target hit out of 102 candidates
HDFCBANK: 1 target hit out of 141 candidates
ICICIBANK: 2 target hits out of 135 candidates
INFY: 0 target hits out of 121 candidates
RELIANCE: 1 target hit out of 132 candidates
SBIN: 1 target hit out of 127 candidates
TCS: 1 target hit out of 118 candidates
```

Business interpretation:

```text
The current low-zone rule is not strong enough for a +1% target by itself.
It should not be promoted as a final prediction model.
The AWS alert infrastructure is working, but the prediction logic needs a better historical model.
```

Additional quick comparison:

```text
0.5% target produced better, but still modest, hit rates.
0.75% target was weak.
1.0% target was very weak under the current rule.
```

This does not mean the business idea is invalid. It means the current entry rule is too simple. The next model must include richer features such as VWAP, opening range direction, volume behavior, market/sector trend, previous day context, and news filters.

## 16. News And Sentiment Approach

News should be used as a confidence filter, not as the main price predictor.

Recommended approach:

```text
Historical candle model
  -> calculates base confidence from price/volume behavior

News sentiment model
  -> checks whether recent stock-specific news is positive, neutral, or negative

Final decision
  -> alert only if historical confidence remains strong after news/risk adjustment
```

Example:

```text
INFY historical confidence: 72%
News sentiment: major negative headline
Adjusted confidence: 58%
Decision: no alert
```

Another example:

```text
INFY historical confidence: 68%
News sentiment: neutral or mildly positive
Adjusted confidence: 68-71%
Decision: alert allowed if price enters low zone
```

Upstox has an official News API in its Market Data API set. That should be the preferred
source when available through the account plan. OpenAI should then be used to classify
and summarize that news, not to directly guess the stock price.

## 17. Daily High/Low Dataset Approach

The system can also maintain a daily OHLC dataset without storing 5-minute candles.

Daily dataset columns:

```text
symbol
instrument_key
trade_date
day_open
day_high
day_low
day_close
day_volume
open_interest
range_pct
close_from_low_pct
close_from_high_pct
```

Collect daily OHLC from Upstox:

```powershell
$env:UPSTOX_ACCESS_TOKEN="your_upstox_token"
python scripts/collect_daily_ohlc.py --from-date 2025-01-01 --to-date 2026-08-23
```

Generated file:

```text
data/daily_ohlc/daily_ohlc.csv
```

Create/load the local PostgreSQL table:

```powershell
$env:DATABASE_URL="postgresql://market:admin%40123@localhost:5433/market_data"
python scripts/load_daily_ohlc_to_postgres.py
```

PostgreSQL table:

```text
public.daily_ohlc
```

This file can be uploaded to S3:

```powershell
python scripts/upload_artifact_to_s3.py --file data/daily_ohlc/daily_ohlc.csv --key curated/daily_ohlc/daily_ohlc.csv
```

### How Daily High/Low Can Predict

Daily high/low data should be used to learn the normal price range of a stock.

Example:

```text
INFY previous close: 1500
Historical average daily range: 2.0%
Typical downside from open: 0.7%
Typical upside from low: 1.1%
```

If INFY opens today at 1510, the model can estimate:

```text
Expected low zone: around 1499-1504
Expected high zone: around 1520-1530
```

Then live Upstox data checks whether the current price reaches the expected low zone.

Important rule:

```text
For live prediction, use past days' final high/low and today's current live price.
Do not use today's final high/low before market close.
```

Today's final high and low are only known after the day is complete. They are useful for
training and next-day prediction, but not for a same-day morning prediction before the
market has finished trading.
