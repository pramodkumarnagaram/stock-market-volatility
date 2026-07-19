# Market Data Storage Guide

This guide explains where to store raw market data, clean candles, model features, predictions, and trained model files.

| Local storage | Cloud equivalent | What it contains | Who uses it | Why it is needed |
|---|---|---|---|---|
| `data/raw/` | S3 / Cloudflare R2 object storage | Original unchanged Upstox API JSON responses and raw news responses | Data-cleaning jobs, audit/reprocessing jobs | Keeps the exact original data received from the provider. If the cleaning process has a mistake, rebuild from raw data. |
| `data/curated/` | Parquet data lake in S3/R2 | Cleaned, validated candle data: timestamp, OHLCV, instrument key | DuckDB/ClickHouse loaders, feature jobs, ML training jobs | Trusted historical market dataset with a consistent schema. |
| `data/features/` | Parquet data lake + ClickHouse | Derived values: returns, volatility, relative volume, news sentiment, India VIX change | ML training, prediction, and analytics jobs | These are the inputs used by the model and can be rebuilt when formulas change. |
| `data/predictions/` | ClickHouse prediction-history table | Stock, time, probability, reason, model version, later actual result | Dashboard, alerts, and model evaluation | Measures whether the model was correct and compares model versions. |
| `market.duckdb` | ClickHouse for market analysis | Local SQL views, temporary analytical tables, query results | Developer/data analyst | DuckDB is local and single-user; ClickHouse is for high-volume queries later. |
| `data/models/` | Object storage model registry | Trained model files, configuration, feature list, training dates, accuracy metrics | Prediction and retraining services | Supports model versioning and rollback. |

## Recommended local folder structure

```text
Stock Market/
├─ data/
│  ├─ raw/
│  │  └─ upstox/
│  │     ├─ candles_5m/
│  │     └─ news/
│  ├─ curated/
│  │  └─ candles_5m/
│  ├─ features/
│  ├─ predictions/
│  └─ models/
└─ market.duckdb
```

## 1. Raw data

Store the exact API response without modifying it.

```text
data/raw/upstox/candles_5m/date=2026-07-19/RELIANCE.json
data/raw/upstox/news/date=2026-07-19/news_10-15.json
```

Raw data is permanent evidence. It can be reused when cleaning logic, feature formulas, or model requirements change.

## 2. Curated candle data

Convert raw JSON into validated Parquet files.

```text
data/curated/candles_5m/
  symbol=RELIANCE/
    year=2026/
      month=07/
        candles.parquet
```

Each candle row should include:

```text
instrument_key, symbol, timestamp, interval,
open, high, low, close, volume, open_interest, retrieved_at
```

The unique key should be:

```text
instrument_key + timestamp + interval
```

## 3. Feature data

Features are calculated values and should remain separate from raw candles.

```text
data/features/interval=5m/date=2026-07-19/stock_features.parquet
```

Examples:

```text
return_5m
return_5d
volatility_30m
volatility_1h
volatility_1d
relative_volume
news_sentiment
news_count
event_severity
india_vix_change
```

Keep feature data separate because calculations may change later. Rebuild features from curated candle and news data instead of modifying the original history.

## 4. News storage

Store raw news first, then a processed version after sentiment/event classification.

```text
data/news/raw/2026-07-19.json
data/news/processed/2026-07-19.parquet
```

Suggested news fields:

```text
article_id, instrument_key, symbol, published_at,
headline, summary, article_url, source,
sentiment, sentiment_score, event_type, severity, model_version
```

Only attach a news record to market features after its published timestamp. This prevents future-data leakage during backtesting.

## 5. Prediction history

Save every prediction and later attach the actual outcome.

```text
data/predictions/date=2026-07-19/predictions.parquet
```

Suggested fields:

```text
instrument_key, symbol, prediction_time, model_version,
probability_positive_1pct, reasons,
actual_return_pct, target_positive_1pct
```

Prediction history answers these questions:

```text
Was the model accurate?
Which stock/sector has the highest false-positive rate?
Did a new model improve on the previous model?
```

## 6. Model files

Store every trained model version separately.

```text
data/models/
  positive_move_v1/
    model.pkl
    metadata.json
    feature_list.json
    evaluation.json
```

The metadata should include the training period, model version, feature list, data version, and validation metrics.

## End-to-end flow

```text
Upstox API
→ raw JSON stored permanently
→ cleaned Parquet candle/news data
→ derived Parquet features
→ ML training
→ saved versioned model
→ prediction history
→ latest ranking shown to users
```

## Key principle

```text
Raw data = never modify
Curated data = clean reusable history
Features = rebuildable model inputs
Predictions = permanent model-performance record
Models = versioned artifacts for rollback and audit
```
