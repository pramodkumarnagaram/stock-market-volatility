# Market Volatility App — Simple Functional Flow

## The simple idea

Imagine this app as a person who watches the market every five minutes.

1. It notes the price and volume of selected stocks.
2. It reads recent news about those stocks.
3. It checks which stocks are moving unusually fast.
4. It shows only stocks with positive news and positive price behaviour.
5. It saves the result so that it can later check whether its estimate was useful.

The app should show an estimated probability, not a guarantee of profit.

## Example: how one stock is handled

Suppose RELIANCE is being monitored.

```text
09:15 AM  Price = ₹1,450
09:20 AM  Price = ₹1,458
09:25 AM  Price = ₹1,466
10:10 AM  Positive order-win news is published
10:15 AM  Trading volume becomes 1.8× its usual level
10:30 AM  The app calculates a high recent volatility score
```

The app creates a record like:

```text
Stock: RELIANCE
Recent one-hour volatility: high
Price momentum: positive
News sentiment: positive
Volume: 1.8× normal
Estimated probability of a positive 1% move: 67%
```

It does **not** mean that RELIANCE will definitely rise by 1%. It means that this situation looks more similar to historic situations where a positive move happened.

## Step-by-step data flow

```text
Upstox provides a five-minute candle
→ save the original response
→ clean the data
→ calculate returns, volatility, and volume signals
→ attach only news that was published before the current time
→ score the stock
→ save the score and show it to the user
→ later compare the score with the real market result
```

## Technologies used at each step

| Step | Local technology | Later scalable technology | What it does |
|---|---|---|---|
| Download data | Python + official Upstox Python SDK or `requests` | Python workers running on cloud containers | Calls the Upstox candle/news APIs on a schedule |
| Save original data | Local disk folders | S3, Cloudflare R2, or another object store | Keeps the exact data received from the provider |
| Clean and curate data | Python + Polars/Pandas | Python/Spark/Polars jobs | Converts provider responses into a consistent trusted dataset |
| Store clean history | Parquet files | Parquet files in object storage | Keeps compressed historical candle/news data for training |
| Query history | DuckDB | ClickHouse | Calculates volatility, returns, volume comparisons, and reports |
| Train model | Python + scikit-learn/CatBoost/LightGBM | Scheduled model-training service | Learns patterns from historic features and outcomes |
| Serve latest rankings | Local API memory | Redis cache + application API | Makes the latest result fast for users |
| Store user settings | Optional local SQLite | PostgreSQL | Saves watchlists, alert settings, subscriptions, and user data |

## What “cleaning” means

Cleaning means checking whether raw provider data can be trusted and made consistent. It does **not** mean changing the real market history to make it look better.

For five-minute candles, the cleaning job performs these checks:

| Check | Example | Action |
|---|---|---|
| Timestamp format | `2026-07-19T09:15:00+05:30` | Convert to one standard India-time timestamp format |
| Number format | `"1458.50"` arrives as text | Convert to decimal/number |
| Duplicate candle | RELIANCE 09:15 candle arrives twice | Keep one record using the unique key |
| Invalid price relationship | High is lower than Low | Quarantine the row and record a data-quality error |
| Missing candle | No 10:20 candle on a trading day | Mark it as missing; do not invent a price |
| Instrument mapping | API key is `NSE_EQ|INE002A01018` | Map it to `RELIANCE` using the instrument master |
| Trading calendar | Candle appears on a market holiday | Flag it for review |
| API retry/duplicate response | Same API response downloaded twice | Retain raw files, but write one clean candle row |

The unique clean-candle key is:

```text
instrument_key + timestamp + interval
```

For example:

```text
NSE_EQ|INE002A01018 + 2026-07-19 09:15:00+05:30 + 5m
```

## What “curation” means

Curation means preparing clean data in a useful, standard structure so every future job understands it.

It includes:

```text
Giving every field a fixed name
Giving every field the correct data type
Keeping the same timestamp format across stocks
Partitioning files by stock/date/interval
Adding source and retrieval information
Keeping data-quality status
```

Raw data answers:

```text
What exactly did Upstox send us?
```

Curated data answers:

```text
What is the reliable standard candle history our application can use?
```

## Before-and-after example

### Original raw Upstox response

The original provider response is saved without modification:

```json
{
  "status": "success",
  "data": {
    "candles": [
      ["2026-07-19T09:15:00+05:30", 1450, 1461, 1448, 1458, 250000, 0]
    ]
  }
}
```

Save it locally here:

```text
data/raw/upstox/candles_5m/
  date=2026-07-19/
    RELIANCE_2026-07-19_0915.json
```

Cloud equivalent:

```text
s3://market-lake/raw/upstox/candles_5m/date=2026-07-19/RELIANCE_2026-07-19_0915.json
```

Do not edit, overwrite, or use this raw file directly in the model.

### Curated candle row

The cleaning/curation job turns the provider array into named columns:

| instrument_key | symbol | timestamp_ist | interval | open | high | low | close | volume | open_interest | source | retrieved_at | quality_status |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|
| `NSE_EQ\|INE002A01018` | RELIANCE | 2026-07-19 09:15:00 | 5m | 1450 | 1461 | 1448 | 1458 | 250000 | 0 | upstox | 2026-07-19 09:20:04 | valid |

The curated data is saved as Parquet:

```text
data/curated/candles_5m/
  symbol=RELIANCE/
    year=2026/
      month=07/
        candles.parquet
```

Parquet is efficient because it saves repeated columns compactly and lets DuckDB/Python read only the required fields.

## How the curation job works

```text
1. Read a raw JSON file
2. Identify the instrument key and request metadata
3. Convert candle arrays into named columns
4. Convert timestamps to India Standard Time
5. Convert prices/volume to correct numeric data types
6. Validate High ≥ Open/Close and Low ≤ Open/Close
7. Remove duplicate unique keys
8. Record missing/invalid rows in a data-quality log
9. Write valid clean rows into a partitioned Parquet file
10. Never delete the original raw JSON
```

Example pseudocode:

```text
raw JSON from Upstox
→ Python collector reads candle array
→ Polars/Pandas creates columns
→ validation rules run
→ valid rows written to Parquet
→ invalid rows written to data/quality_errors/
```

## Where every type of data is saved

| Data type | Local location | Cloud location | Can it be changed? |
|---|---|---|---|
| Original candle/news response | `data/raw/` | Object storage such as S3/R2 | No; retain original copy |
| Invalid/raw quality issue | `data/quality_errors/` | Object storage + monitoring/log service | No; keep for diagnosis |
| Clean candles | `data/curated/` | Parquet data lake | Rebuild from raw if logic changes |
| News sentiment/event result | `data/news/processed/` | Parquet + ClickHouse | Rebuild when AI classifier changes |
| Model features | `data/features/` | Parquet + ClickHouse | Rebuild from curated data |
| Prediction result | `data/predictions/` | ClickHouse | Keep as an audit/performance record |
| Model version | `data/models/` | Object storage model registry | Keep every approved version |

## Why each storage technology is chosen

The application does not use one database for everything. Each technology is chosen for the type of work it does best.

| Data layer | Local choice | Cloud choice | Main job |
|---|---|---|---|
| Raw provider responses | Files in `data/raw/` | S3/R2 object storage | Keep the original evidence from Upstox/news providers |
| Clean market history | Parquet files | Parquet files in object storage, called a data lake | Keep years of clean candle history cheaply for analysis and ML |
| Features | Parquet + DuckDB | Parquet + ClickHouse | Train models from history and query recent features quickly |
| Predictions | Parquet/local files | ClickHouse | Keep a large searchable record of every model decision and outcome |
| Local analysis | DuckDB | ClickHouse | Run SQL analysis over large historical market data |
| Trained models | Local model files | Object storage | Keep model versions and load them into prediction services |

### 1. Raw data: files locally, object storage in cloud

#### Why this choice

Raw API data is normally JSON and can be large. It should be retained exactly as received, but it is not queried every second.

Locally, normal folders are enough:

```text
data/raw/upstox/candles_5m/date=2026-07-19/RELIANCE.json
```

In cloud, object storage is the equivalent of a very large, durable file warehouse:

```text
s3://market-lake/raw/upstox/candles_5m/date=2026-07-19/RELIANCE.json
```

#### Example

At 10:20 AM, the collector downloads a RELIANCE five-minute candle response.

```text
1. Save the original response as JSON.
2. Store the collection timestamp and endpoint version.
3. Never edit this original file.
4. Later, a cleaner reads it and creates clean data.
```

#### Why not store raw data only in PostgreSQL or ClickHouse?

| Alternative | Why it is less suitable for raw data |
|---|---|
| PostgreSQL | More expensive for large JSON archives; designed mainly for application transactions |
| ClickHouse | Excellent for analysed/queryable rows, but not required for untouched raw source files |
| CSV | Larger, less structured, and loses the complete original provider response easily |
| One local hard disk only | Can be lost when the laptop/disk fails; no durable backup |

Object storage is cheap for long retention and keeps the original source available for audit or reprocessing.

### 2. Curated data: Parquet data lake

#### Why this choice

Curated data is the clean, standard candle history used for training.

```text
Raw JSON
→ remove duplicates
→ validate prices/timestamps
→ give fields fixed names
→ write Parquet
```

Example Parquet location:

```text
data/curated/candles_5m/symbol=RELIANCE/year=2026/month=07/candles.parquet
```

A **data lake** is not a separate database product. It means well-organised files, usually Parquet, kept in inexpensive object storage.

#### Example

Instead of a raw candle array:

```text
["2026-07-19T09:15:00+05:30", 1450, 1461, 1448, 1458, 250000, 0]
```

the curated Parquet row has clear columns:

```text
symbol=RELIANCE
timestamp=2026-07-19 09:15:00+05:30
open=1450
high=1461
low=1448
close=1458
volume=250000
```

#### Why Parquet instead of CSV, Excel, or one large database table?

| Alternative | Why Parquet is better for historical ML data |
|---|---|
| CSV | Larger files, weak data types, slower for analytical reads |
| Excel | Not designed for millions of five-minute candles or automated pipelines |
| SQLite | Fine for small metadata, but not ideal as the main historical ML archive |
| PostgreSQL only | More costly for years of read-heavy historical data; not needed for bulk ML file scans |
| One huge Parquet file | Harder to update/query efficiently; partitioning by stock/date is better |

Parquet keeps data compressed by column. A model that needs only `close`, `volume`, and `timestamp` does not need to read every other field.

### 3. Feature data: Parquet for training, ClickHouse for fast queries

#### Why two places?

Features are calculations created from candles and news:

```text
one-hour volatility
relative volume
five-day return
positive news sentiment
India VIX change
```

Use Parquet for full historical model training, because training scans a large amount of history.

Use ClickHouse for fast questions about recent features, because the dashboard or operations team may ask:

```text
Which Nifty 50 stocks have high one-hour volatility right now?
Which stocks have positive sentiment and above-normal volume?
```

#### Example

```text
Feature row at 10:30 AM:
RELIANCE | volatility_1h=0.81% | relative_volume=1.8 |
news_sentiment=0.72 | return_1h=0.85%
```

The full feature history goes to Parquet. The latest/recent feature rows also go to ClickHouse.

#### Why not use only one of them?

| Alternative | Limitation |
|---|---|
| Only Parquet | Good for training, but not ideal for fast many-user dashboard queries |
| Only ClickHouse | Good for query speed, but more expensive/complex as the sole long-term ML training archive |
| Only Redis | Data may expire; Redis is not permanent historical storage |
| Only PostgreSQL | Works initially, but heavy time-series feature analytics become harder at scale |

### 4. Prediction history: ClickHouse

#### Why this choice

Every five minutes, the model may produce a prediction for many stocks. Over time this becomes a large, time-based dataset.

Example prediction:

```text
time=2026-07-19 10:30
symbol=RELIANCE
model=positive_move_v3
probability=67%
reasons=positive news, high volume, positive momentum
actual_1h_return=+1.2%
```

ClickHouse is useful because it can quickly analyse many prediction rows over long time periods.

#### Example questions

```text
Which model version had the best accuracy over the past 90 days?
Which sectors have the most false positives?
How often did a score above 70% produce a positive 1% move?
```

#### Why not use only PostgreSQL or Redis?

| Alternative | Limitation |
|---|---|
| PostgreSQL | Best for user/account transactions; not the preferred large analytical engine for many years of prediction events |
| Redis | Latest cache only; data can expire and should not be the audit record |
| Raw files only | Harder to answer interactive accuracy/analytics questions quickly |

### 5. Local analysis: DuckDB, then ClickHouse at scale

#### Why DuckDB locally?

DuckDB runs inside your Python application or as one local file. It can query Parquet directly.

Example local question:

```sql
SELECT symbol, avg(volatility_1h)
FROM read_parquet('data/features/**/*.parquet')
GROUP BY symbol;
```

It is simple because there is no database server to manage on your laptop.

#### Why ClickHouse later?

At large scale, users and operations need frequent fast queries across large data.

```text
Millions of candle rows
Millions of feature rows
Millions of prediction rows
Many concurrent users
```

ClickHouse is designed for fast column-based analytical queries over such large time-based datasets.

#### Why not SQLite, Pandas, or PostgreSQL for this job?

| Alternative | Limitation |
|---|---|
| SQLite | Simple local database, but not the best engine for large market-data analytics or many users |
| Pandas only | Excellent Python library, but keeps much data in memory and is not a shared SQL database |
| PostgreSQL | Excellent for users/transactions; can handle analytics, but ClickHouse is more appropriate for very large analytical scans |

### 6. Model files: object storage model registry

#### Why this choice

A trained model is a versioned file. It is not an ordinary database row.

Example:

```text
models/positive_move_v3/
  model.pkl
  metadata.json
  feature_list.json
  evaluation.json
```

The prediction service loads an approved model version and uses it to score recent features.

#### Example metadata

```json
{
  "model_version": "positive_move_v3",
  "training_period": "2022-01-01 to 2026-06-30",
  "features": ["return_1h", "volatility_1h", "relative_volume", "news_sentiment"],
  "validation_precision": 0.61
}
```

#### Why not store a model only in PostgreSQL or Git?

| Alternative | Limitation |
|---|---|
| PostgreSQL | Possible for small files, but not ideal for larger model artifacts and related files |
| Git repository | Source code belongs in Git; generated model binaries and large training artifacts do not |
| One server disk | A server replacement/failure can remove the approved model version |

Object storage gives durable, versioned storage for models and their training metadata.

## Simple decision guide

```text
Need to keep the original provider response? → raw file / object storage
Need to train on years of candle history? → Parquet data lake
Need a fast dashboard or analytics query? → ClickHouse
Need local analysis on a laptop? → DuckDB
Need user login/watchlists/subscriptions? → PostgreSQL
Need latest ranking in milliseconds? → Redis
Need model version files? → object storage
```

## Example of feature creation from curated data

The curated candle data is used to calculate features. The raw candle itself is not changed.

```text
Curated RELIANCE candles from 09:30 to 10:30
→ calculate one-hour return
→ calculate one-hour volatility
→ compare current volume with normal volume
→ join positive news published before 10:30
→ write one feature row for 10:30
```

Example feature row:

| symbol | as_of_time | return_1h | volatility_1h | relative_volume | news_sentiment | news_event | feature_version |
|---|---|---:|---:|---:|---:|---|---|
| RELIANCE | 2026-07-19 10:30 | 0.85% | 0.81% | 1.8× | 0.72 | order_win | `features_v1` |

This feature row is what the model uses to make a prediction.

## Detailed news-processing pipeline

News must be treated as a separate data pipeline. The model should not read a headline directly at prediction time without saving and processing it first.

```text
News provider / Upstox News API
→ save original news response
→ clean and deduplicate articles
→ map article to one or more stocks
→ classify sentiment and event type
→ apply positive-news screening rules
→ join eligible news to five-minute candle features
→ save the final feature used by the model
```

### Step 1: collect and store original news

Poll the permitted news provider regularly, for example every 15 minutes during market hours.

Store the exact provider response first:

```text
data/news/raw/
  date=2026-07-19/
    hour=10/
      upstox_news_10-15.json
```

Cloud equivalent:

```text
s3://market-lake/raw/news/date=2026-07-19/hour=10/upstox_news_10-15.json
```

The raw record should preserve:

```text
provider article ID
headline
summary supplied by provider
article URL
provider/source name
published timestamp
instrument key, if supplied
collection timestamp
original JSON response
```

Do not scrape full text from the linked article unless the publisher's licence and terms allow it. In the first version, use the provider's permitted headline and summary.

### Step 2: normalise and deduplicate news

The same news is often published by several sources or returned repeatedly by an API.

The normalisation job creates a standard record:

| Field | Example |
|---|---|
| `article_id` | `upstox_181757` |
| `published_at_ist` | `2026-07-19 10:12:00+05:30` |
| `headline` | Company wins ₹1,000 crore order |
| `summary` | Provider-supplied summary |
| `source` | Upstox News |
| `article_url` | Original article link |
| `content_hash` | Hash of normalised headline + summary |
| `instrument_key` | `NSE_EQ|INE002A01018` |
| `symbol` | RELIANCE |

Duplicate rules can be:

```text
Same provider article ID → duplicate
Same normalised URL → duplicate
Same headline/summary hash within a short period → likely duplicate
```

Keep the first original article as the canonical record and link duplicates to it. Do not count the same event five times as five separate positive-news events.

### Step 3: map news to the right stock

Use the instrument key supplied by Upstox whenever available. It is safer than matching only a company name.

If an article is not already linked to an instrument:

```text
Article: “Reliance Industries wins large order”
→ entity recognition finds “Reliance Industries”
→ company/instrument mapping finds RELIANCE
→ attach the correct Upstox instrument key
```

Maintain a company mapping table:

| Company name / alias | Symbol | Instrument key |
|---|---|---|
| Reliance Industries | RELIANCE | `NSE_EQ|INE002A01018` |
| RIL | RELIANCE | `NSE_EQ|INE002A01018` |
| Infosys | INFY | Upstox INFY instrument key |

An article can be attached to more than one stock only when there is a clear relationship, for example a merger involving two listed companies.

### Step 4: classify the article using AI plus rules

An AI/LLM reads the permitted headline and summary and returns structured information. The output must be JSON-like fields, not only free text.

Example input:

```text
Headline: “ABC Ltd wins ₹1,000 crore government order”
Summary: “The company announced a large multi-year contract.”
```

Example processed result:

```json
{
  "sentiment": "positive",
  "sentiment_score": 0.82,
  "confidence": 0.91,
  "event_type": "order_win",
  "severity": "high",
  "is_market_relevant": true,
  "reason": "Large confirmed order can materially affect expected revenue"
}
```

Useful event types:

| Event type | Typical meaning |
|---|---|
| `earnings_beat` | Reported results stronger than expected/previous period |
| `order_win` | New material customer/government order |
| `rating_upgrade` | Credit or analyst rating improvement |
| `buyback_dividend` | Shareholder-return announcement |
| `merger_acquisition` | Corporate transaction |
| `regulatory_approval` | Important approval received |
| `earnings_miss` | Negative result event |
| `regulatory_action` | Investigation, penalty, or restriction |
| `rating_downgrade` | Negative credit/analyst action |
| `promoter_selling` | Potentially negative ownership event |

### Step 5: apply positive-news screening rules

The application should not show a stock simply because an AI says one article sounds positive.

Example positive-screen rules:

```text
sentiment = positive
AND sentiment_score >= 0.20
AND confidence >= 0.70
AND is_market_relevant = true
AND event severity is medium or high
AND no high-severity negative article exists in the last 24 hours
```

Example exclusion:

```text
Positive order win at 10:10 AM
but regulatory investigation at 09:45 AM
→ exclude stock or mark it for manual review
```

This is important because a positive headline can coexist with a more important negative event.

### Step 6: join news to five-minute candle data without future leakage

Only use news after it has actually been published.

Example:

```text
Positive article published at 10:12 AM

09:15 to 10:10 candle features → news feature = 0
10:15 candle features onward → news feature = positive score 0.82
```

At 10:30 AM, create the feature row:

| Symbol | As-of time | News score | News count | Event type | 1h volatility | Relative volume |
|---|---|---:|---:|---|---:|---:|
| RELIANCE | 10:30 | 0.82 | 1 | order win | 0.81% | 1.8× |

This is the row the ML model sees at 10:30 AM. It never receives information published after 10:30 AM.

### Step 7: store processed news and news features

Store the processed article record separately from the aggregated stock feature.

```text
data/news/processed/date=2026-07-19/news_articles.parquet
data/features/interval=5m/date=2026-07-19/stock_features.parquet
```

Processed news row:

```text
article_id, symbol, published_at, headline, source,
sentiment, sentiment_score, confidence,
event_type, severity, is_market_relevant, classifier_version
```

Aggregated feature row:

```text
symbol, as_of_time,
positive_news_count_1h,
positive_news_score_max_1h,
negative_news_flag_24h,
latest_event_type,
volatility_1h, relative_volume, return_1h
```

### Step 8: measure whether news processing is useful

Later, compare processed news features with actual future stock movement.

```text
At 10:30 AM:
positive-news score = 0.82
model probability = 67%

At 11:30 AM:
actual return = +1.2%
target achieved = yes
```

Over many articles, evaluate:

```text
Did order-win news help the model?
Are rating upgrades useful signals?
Does the AI wrongly label too many articles as positive?
Does negative-news blocking reduce false positives?
```

## News data summary

```text
Raw news = exact provider response, never edited
Processed news = deduplicated, stock-mapped, sentiment/event-labelled article
News feature = time-safe numerical value used by the ML model
Prediction = model output that is later compared with actual price movement
```

### Step 1: collect five-minute candles

Every five minutes, collect for each selected stock:

```text
Time, Open, High, Low, Close, Volume
```

Example:

| Time | Open | High | Low | Close | Volume |
|---|---:|---:|---:|---:|---:|
| 10:15 | 1458 | 1464 | 1457 | 1462 | 120,000 |
| 10:20 | 1462 | 1468 | 1461 | 1466 | 160,000 |

### Step 2: save the original data

Save exactly what the provider sends. This is like retaining the original bill after buying something.

```text
data/raw/upstox/candles_5m/date=2026-07-19/RELIANCE.json
```

Do not change this file.

### Step 3: create clean historical data

Convert the raw response into clean Parquet data. Parquet is an efficient file format for large historical data.

```text
data/curated/candles_5m/symbol=RELIANCE/year=2026/month=07/candles.parquet
```

This becomes the reliable history used for analysis and model training.

### Step 4: read and save news

Save each news item with its exact publication time.

```text
RELIANCE
Published: 10:10 AM
Headline: Company wins a large order
Sentiment: positive
Event type: order win
Severity: high
```

The system must only use this news from 10:10 AM onward. It cannot use this news to predict what happened at 9:30 AM.

### Step 5: calculate useful signals

From the five-minute candle history, calculate:

```text
Last 30-minute volatility
Last one-hour volatility
Price movement during last one hour
Current volume compared with usual volume
Five-day price momentum
Positive-news sentiment score
```

These are called **features**. They are the facts the model sees before it makes an estimate.

### Step 6: create a prediction

The model sees the features and returns a probability:

```text
Positive news: yes
One-hour volatility: high
Price momentum: positive
Volume: above normal

Estimated chance of a positive 1% move in the next hour: 67%
```

### Step 7: check the result later

After one hour, store the actual price movement:

```text
Prediction at 10:30 AM: 67%
Actual one-hour return: +1.2%
Target achieved: yes
```

This is how the application learns whether its predictions are useful.

## Feature: Recent one-hour high-volatility stocks with positive news

This feature is a scanner, not a buy recommendation.

### Purpose

Show stocks that are:

```text
1. Highly volatile during the most recent one-hour period
2. Moving upward during that period
3. Supported by recent positive news
4. Trading at above-normal volume
5. Free from detected negative news during the same period
```

### Scanner rules

Example starting rules:

| Rule | Example condition |
|---|---|
| Recent volatility | In the top 20% of the selected stock universe during the last hour |
| One-hour momentum | Positive return during the last hour |
| Relative volume | Current volume at least 1.3× its normal volume |
| News | Positive sentiment score above 0.20 |
| Negative-news block | Exclude any stock with high-severity negative news in the past 24 hours |
| Liquidity | Exclude low-volume or illiquid stocks |

### Example dashboard result

```text
Recent positive-volatility scanner

1. RELIANCE
   One-hour return: +0.85%
   One-hour volatility: high
   Relative volume: 1.8×
   Positive news: large order win
   Model probability of positive 1% move: 67%

2. INFY
   One-hour return: +0.52%
   One-hour volatility: high
   Relative volume: 1.5×
   Positive news: earnings/rating-related event
   Model probability of positive 1% move: 62%
```

The app should also display why a stock was excluded:

```text
TCS excluded: negative news detected
HDFCBANK excluded: price momentum is negative
ABC Ltd excluded: low trading volume
```

## Local approach — first stage

Use this on one computer while learning:

```text
Upstox API
→ raw JSON files
→ cleaned Parquet files
→ DuckDB for analysis
→ Python model
→ local dashboard
```

| Item | Local choice | Simple purpose |
|---|---|---|
| Original API responses | Files in `data/raw/` | Keep original evidence |
| Historical candles/news | Parquet files | Store large training history efficiently |
| Query and analysis | DuckDB | Ask questions using SQL locally |
| Model | Python file in `data/models/` | Save each trained version |
| Dashboard results | Local API memory/file | Show latest scanner results |

## Scalable approach — many users

When the application has many users, calculate the common stock ranking once and let all users read that prepared result.

```text
Data provider
→ central collector
→ object storage + Parquet
→ feature/prediction service
→ Redis cache
→ many users see the same ranking instantly
```

| Need | Scalable choice | Why |
|---|---|---|
| Permanent raw history | Object storage such as S3/R2 | Cheap and durable storage for large files |
| Large historical training data | Parquet in object storage | Efficient for batch ML training |
| Fast market calculations | ClickHouse | Handles large time-based analytics efficiently |
| User accounts/watchlists | PostgreSQL | Handles user and subscription transactions safely |
| Latest scanner results | Redis | Shows precomputed rankings very quickly |
| Live events between services | Kafka/Redpanda | Moves price/news events reliably |

### Important scaling rule

Do not do this:

```text
One user opens dashboard
→ application calls Upstox
→ application trains/runs the model again
```

Do this instead:

```text
Collector gets market/news data once
→ prediction job scores stocks once every five minutes
→ latest positive-volatility ranking is saved in Redis
→ every user receives the same prepared result quickly
```

## Safety and validation

Before showing a public signal, verify:

```text
The news existed before the prediction time
The candle data is complete
The stock has enough liquidity
The model was backtested without future-data leakage
The output is labelled as a probability, not guaranteed profit
```
