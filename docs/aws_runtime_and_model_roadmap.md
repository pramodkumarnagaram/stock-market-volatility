# AWS Runtime And Model Roadmap

## 1. Current Objective

Lowday Lab is currently configured as a real-time, alert-first paper-trading research system.

The current runtime goal is:

```text
Use live Upstox market data
Use historical daily OHLC data from S3
Predict expected low/high range
Send email only when all alert rules pass
Avoid all local/fake/simulated fallback behavior
```

The system does not place real trades.

## 2. Current AWS Architecture

```text
EventBridge Scheduler
  -> invokes AWS Lambda every minute during market monitoring hours

AWS Lambda: lowday-alert-worker
  -> checks time policy
  -> reads live Upstox quote snapshots
  -> reads daily OHLC history from S3
  -> runs daily-ohlc-range-v1
  -> evaluates alert rules
  -> sends email through AWS SES
  -> writes latest analysis and sent-alert state to S3

S3
  -> stores daily OHLC data
  -> stores latest analysis
  -> stores sent-alert deduplication state
  -> stores learning snapshots and alert outcomes

SES
  -> sends alert emails to configured recipients

CloudWatch
  -> stores Lambda logs, errors, and runtime diagnostics
```

## 3. Current AWS Resources

### Lambda

Function name:

```text
lowday-alert-worker
```

Runtime:

```text
Python 3.12
```

Handler:

```text
lambda_alert_worker.lambda_handler
```

Recommended timeout:

```text
60 seconds
```

Recommended memory:

```text
512 MB
```

Deployment zip:

```text
build/lowday-alert-worker.zip
```

### S3

Daily OHLC object key:

```text
curated/daily_ohlc/daily_ohlc.csv
```

Other runtime objects:

```text
latest_analysis.json
sent_alerts/YYYY-MM-DD.json
learning/snapshots/YYYY-MM-DD/HHMMSS.json
learning/open_alerts/YYYY-MM-DD.json
learning/daily/YYYY-MM-DD.json
```

### EventBridge Scheduler

Recommended schedule:

```text
cron(* 9-14 ? * MON-FRI *)
```

Timezone:

```text
Asia/Kolkata
```

Flexible time window:

```text
Off
```

Payload:

```json
{
  "source": "eventbridge-market-monitor-1min"
}
```

This schedule runs every minute from 09:00 to 14:59, Monday-Friday. The Lambda code itself blocks predictions before 09:40 and fresh buy alerts after 14:45.

### SES

SES must have verified identities for:

```text
sender email
recipient email 1
recipient email 2
any additional recipient emails
```

If SES is still in sandbox mode, every recipient must be verified.

## 4. Lambda Environment Variables

Required:

```text
STATE_BUCKET=your-s3-bucket-name
DAILY_OHLC_S3_KEY=curated/daily_ohlc/daily_ohlc.csv
UPSTOX_ACCESS_TOKEN=your-upstox-token
SES_FROM_EMAIL=sender@example.com
ALERT_EMAIL_TO=first@example.com,second@example.com
AWS_REGION=ap-south-1
```

Optional:

```text
OPENAI_API_KEY=your-openai-key
OPENAI_MODEL=gpt-5
```

Do not set:

```text
ALLOW_LOCAL_DAILY_OHLC
```

The deployed runtime should not rely on local files, local PostgreSQL, `.env`, or simulated prices.

## 5. Current Model

Current prediction model:

```text
daily-ohlc-range-v1
```

This is not an LLM and not a purchased external forecasting model. It is an internal historical daily range model.

It uses:

```text
Historical daily OHLC from S3
Live Upstox quote snapshot
Time-window confidence policy
Risk/target rules
```

It does not use:

```text
local PostgreSQL
local CSV files
mock/demo data
deterministic simulated price data
OpenAI for price prediction
```

## 6. Current Prediction Flow

For each configured stock:

```text
1. Read daily OHLC history from S3.
2. Read live Upstox snapshot.
3. Calculate how far below open the stock usually moves.
4. Estimate today's expected low zone.
5. Estimate expected high from historical low-to-high movement.
6. Check whether current price is inside expected low zone.
7. Check whether +1% target has enough room.
8. Apply confidence threshold for current time window.
9. Send email only if all gates pass.
```

Example:

```text
Stock: INFY
Today open: 1510
Live current price: 1501

Historical behavior:
  typical low zone: 0.6%-0.9% below open
  expected high from low: around 1.2%

Predicted low zone:
  1496-1501

Expected high:
  1518

1% target from 1501:
  1516

Decision:
  Current price is inside low zone.
  Expected high is above 1% target.
  Alert can be considered if confidence and risk rules pass.
```

## 7. Time Policy

```text
09:15-09:40
  Observe only. No prediction.

09:40-11:30
  Main alert window. Minimum confidence: 65%.

11:30-13:30
  Secondary pullback window. Minimum confidence: 70%.

13:30-14:45
  Late high-confidence window. Minimum confidence: 75%.

After 14:45
  No fresh buy alerts.
```

## 8. Alert Gates

An email should be sent only when all conditions pass:

```text
Upstox live data is available
S3 daily OHLC file is available
Current time is inside allowed alert window
Current price is inside expected low zone
Expected high supports +1% target
Confidence passes current time threshold
Stop loss is within risk limit
Alert was not already sent today for the same symbol/zone
```

If Upstox or S3 fails, the Lambda should return an error state and send no trade alert.

## 9. Current Data Assets

Daily OHLC history:

```text
Source: Upstox daily historical candles
Symbols: HDFCBANK, RELIANCE, ICICIBANK, INFY, BHARTIARTL, LT, ITC, TCS, AXISBANK, KOTAKBANK, SBIN, M&M, HINDUNILVR, BAJFINANCE, SUNPHARMA, MARUTI, NTPC, HCLTECH, ULTRACEMCO, POWERGRID
Date range loaded locally: 2020-01-01 onward, regenerated whenever the configured universe changes
Rows: depends on latest collection date and configured symbol count
S3 key: curated/daily_ohlc/daily_ohlc.csv
```

Daily OHLC columns:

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

## 10. Why Not LightGBM/XGBoost Immediately

LightGBM/XGBoost can improve the prediction, but they need labeled outcomes.

The model needs examples like:

```text
At 09:45, INFY entered predicted low zone.
Entry price: 1501
Target: 1516
Stop: 1492
Result: target hit / stop hit / no result
```

Daily OHLC data gives range behavior, but it does not always show the order of events:

```text
Did low happen before high?
Did target happen after entry?
Did stop happen before target?
```

For this, we need either:

```text
1-minute or 5-minute historical candles
```

or:

```text
live minute-by-minute observations after alerts
```

## 11. LightGBM/XGBoost Introduction Roadmap

### Phase 1: Current Stage

Status:

```text
daily-ohlc-range-v1 active
S3 daily OHLC available
Lambda runs real-time
Email alert system works
No local/simulated fallback
```

Goal:

```text
Prove production data flow and alert discipline.
```

Recommended duration:

```text
1-2 weeks
```

### Phase 2: Outcome Logging

Add storage for every alert:

```text
alert_id
symbol
alert_time
entry_price
predicted_low_min
predicted_low_max
expected_high
target_1
target_2
stop_loss
confidence
news_sentiment
model_version
```

Then track result:

```text
target_hit
stop_hit
no_result
max_price_after_alert
min_price_after_alert
time_to_target
time_to_stop
failure_reason
```

Current implementation stores this learning data in S3:

```text
learning/snapshots/YYYY-MM-DD/HHMMSS.json
  Compact every-minute market/model observations.

learning/open_alerts/YYYY-MM-DD.json
  Alerts sent by email plus current outcome state.

learning/daily/YYYY-MM-DD.json
  Daily summary of open, target-hit, stop-hit, and no-result alerts.
```

Outcome labeling currently uses subsequent Lambda live prices:

```text
last price >= target_1
  -> target_1_hit

last price <= stop_loss
  -> stop_hit

market closed and neither target nor stop was reached
  -> no_result
```

Goal:

```text
At least 50-100 labeled alert outcomes.
```

Recommended duration:

```text
2-4 weeks, depending on alert frequency.
```

### Phase 3: First LightGBM/XGBoost Model

Introduce when:

```text
Minimum: 100 labeled alert outcomes
Better: 300-500 labeled outcomes
```

Model target:

```text
Probability that +1% target hits before stop loss.
```

Initial features:

```text
symbol
time_of_day
day_open
live_price
distance_from_expected_low
expected_high
expected_range_pct
recent_20_day_range_pct
recent_60_day_range_pct
volume
market_session_phase
news_sentiment
```

### Phase 4: Shadow Mode

Run LightGBM/XGBoost silently:

```text
daily-ohlc-range-v1 sends actual alerts
LightGBM/XGBoost predicts silently
```

Compare:

```text
target hit rate
stop hit rate
false alert rate
missed opportunity rate
average favorable move
average adverse move
performance by symbol
performance by time window
```

Recommended duration:

```text
2-4 weeks
```

### Phase 5: Promotion

Promote LightGBM/XGBoost only if it beats the current model.

Promotion criteria:

```text
Higher +1% hit rate
Lower stop-loss rate
Better reward/risk
Stable across multiple stocks
Stable across at least 2-4 weeks
No excessive alert volume
```

## 12. Practical Timeline

```text
Now
  Run daily-ohlc-range-v1 in real time.

Next 1 week
  Add outcome logging.

After 50 alerts
  Start early failure review.

After 100 labeled outcomes
  Train first LightGBM/XGBoost model.

After 300-500 outcomes
  Run serious model comparison.

After 2-4 weeks shadow testing
  Promote LightGBM/XGBoost only if it wins.
```

If historical 1-minute or 5-minute candles become available, this timeline can be accelerated because past outcomes can be simulated in bulk.

## 13. OpenAI Role

OpenAI should not be the direct price predictor.

Recommended OpenAI use:

```text
news classification
sentiment summary
alert explanation
failure review
daily strategy notes
```

Example:

```text
Historical model confidence: 72%
News sentiment: negative
Adjusted confidence: 58%
Decision: no alert
```

## 14. Cost Expectation

With Lambda running every minute from 09:00 to 14:59 Monday-Friday:

```text
Approximate runs/month: 6,700-8,000
```

Expected AWS cost should usually remain well below:

```text
Rs 1,000/month
```

Main cost drivers:

```text
Lambda invocations and duration
EventBridge Scheduler invocations
S3 GET/PUT requests
SES email sends
CloudWatch logs
```

For this volume, costs should normally be small, especially compared with AWS free-tier allowances.

## 15. Operational Checklist

Before market open:

```text
S3 daily OHLC file exists
Lambda env vars are present
EventBridge schedule is enabled
SES identities are verified
Upstox token is valid
CloudWatch logs are accessible
```

After market close:

```text
Review latest_analysis.json
Review sent_alerts/YYYY-MM-DD.json
Record manual/paper outcomes
Tag failures
Update learning dataset
```
