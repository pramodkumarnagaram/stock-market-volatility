# Product Plan: NSE Intraday Low Prediction

## Objective

Build an AI-assisted paper-trading system that focuses on a tight NSE universe: 20 configured liquid NIFTY 50-style stocks, top configured stocks from NIFTY Bank, the configured NIFTY IT basket, plus mandatory symbols including SBIN, ICICIBANK, HDFCBANK, RELIANCE, INFY, TCS, and HCLTECH. The system should identify a probable intraday low zone, send a timely alert, and track whether a 1% to 2% intraday target was practical after entry.

## Important Product Principle

Do not ask an LLM to directly guess prices from prompts. Use numeric/time-series models for prices and use LLMs for sentiment, text-heavy interpretation, feature explanation, market context, and failure review.

## Universe Selection

Use a monthly refresh job:

- Pull official index constituents and weights where available.
- Rank by index weight, liquidity, spread, and intraday volatility.
- Keep 20 configured liquid NIFTY 50-style stocks, top 3 from NIFTY Bank, and top 4 from NIFTY IT.
- Always include SBIN, ICICIBANK, HDFCBANK, RELIANCE, INFY, TCS, and HCLTECH even if ranking changes.
- De-duplicate symbols across categories.
- Exclude stocks with abnormal events, illiquidity, circuit risk, or unreliable data.

Seed symbols are stored in `config/universe.yaml`, but production should refresh from the data provider or NSE/index-source files.

## Model Pipeline

### Baseline

- Features: previous day OHLC, gap %, opening range, VWAP distance, ATR, realized volatility, volume ratio, index trend, sector trend, India VIX, FII/DII optional.
- Labels:
  - low_time_bucket: first 15m, 15-30m, 30-60m, later
  - low_price_offset_pct: low relative to open/VWAP/previous close
  - max_favorable_excursion_after_entry
  - max_adverse_excursion_after_entry
- Models:
  - LightGBM/XGBoost/CatBoost for tabular baseline
  - quantile regression for low-zone prediction
  - calibration model for signal confidence

### Advanced

- Temporal sequence models only after collecting clean minute candles.
- Regime classifier for trending, mean-reverting, high-volatility, and event-driven days.
- LLM daily review that tags failure causes from structured trade logs plus news.

## Signal Logic

The alert should include:

- symbol
- predicted low zone
- current price
- entry range
- initial stop loss
- +1% trailing stop activation
- +1% and +2% targets
- confidence and model version
- reasons and risk notes

Alerts should be advisory in paper mode. Live orders must require a separate risk switch.

## Provider Recommendation

Start with Upstox first because the account is already available. Keep the broker API behind an adapter so the product can switch later if data quality, latency, limits, or execution ergonomics become a problem.

- Upstox: first implementation target. REST endpoints can validate snapshots and historical candles quickly; V3 streaming uses WebSocket plus Protobuf, so plan for binary decoding in the live-alert phase.
- Manual practice execution: use Neostox or another platform manually after alerts; broker automation is parked.
- Zerodha Kite Connect: mature ecosystem, paid Connect tier includes realtime WebSocket and historical candles.
- DhanHQ: attractive if the trading/data API availability and account setup fit your workflow.
- NSE realtime feed/vendor: use later if this becomes a commercial-grade product needing exchange-authorized data distribution.

Keep a provider interface so switching from Upstox to Zerodha/Dhan does not rewrite strategy code.

## Rollout

### Phase 1: Research MVP

- Load universe config.
- Ingest historical minute candles.
- Generate features and labels.
- Backtest low-zone strategy.
- Store paper trades and daily review notes.

### Phase 2: Paper Alerts

- Connect live WebSocket feed.
- Run model every 1-5 minutes.
- Send email alerts.
- Track missed fills and false positives.

### Phase 3: Manual Execution Review

- Record manual entries, exits, gain/loss, and notes.
- Add max trades, cooldowns, and risk rules to alert generation.
- Review whether alerts were practical to act on manually.

### Phase 4: Limited Automation Later

- Only after several months of paper evidence.
- Start with tiny capital.
- Strict per-trade and per-day risk caps.

## Success Metrics

- hit_rate_1pct_after_entry
- average_mfe_pct
- average_mae_pct
- stop_loss_rate
- alert_precision
- missed_low_rate
- slippage_estimate
- expectancy_after_costs
- performance by market regime, category, and symbol

## Risk Controls

- No trade in first minutes unless a dedicated opening-range strategy is enabled.
- No alert on event/news shock without human review.
- No signal if spread or volatility is abnormal.
- No live order without max-loss limits.
- Always include brokerage, taxes, slippage, and latency in backtests.
