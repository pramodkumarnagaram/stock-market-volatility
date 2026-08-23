from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import time
import json
from pathlib import Path
from typing import Any

import pandas as pd
import yaml


@dataclass(frozen=True)
class HistoricalSetupStats:
    symbol: str
    evaluated_days: int
    candidate_count: int
    target_hits: int
    stop_hits: int
    no_result: int
    confidence: float
    avg_max_favorable_pct: float
    avg_max_adverse_pct: float


REQUIRED_COLUMNS = {"symbol", "timestamp", "open", "high", "low", "close", "volume"}


def load_symbol_instrument_map(path: str | Path) -> dict[str, str]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {str(symbol).upper(): str(key) for symbol, key in raw.get("symbols", {}).items()}


def read_candles_from_postgres(
    database_url: str,
    table: str = "public.candles_5m",
    symbol_instruments: dict[str, str] | None = None,
    symbol_column: str = "instrument_key",
    timestamp_column: str = "candle_time",
) -> pd.DataFrame:
    import psycopg

    schema_table = table if "." in table else f"public.{table}"
    instrument_to_symbol = {key: symbol for symbol, key in (symbol_instruments or {}).items()}
    requested_keys = list(instrument_to_symbol) if instrument_to_symbol else []
    where_clause = ""
    params: list[Any] = []
    if requested_keys:
        placeholders = ", ".join(["%s"] * len(requested_keys))
        where_clause = f"where {symbol_column} in ({placeholders})"
        params.extend(requested_keys)
    query = f"""
        select {symbol_column} as symbol, {timestamp_column} as timestamp, open, high, low, close, volume
        from {schema_table}
        {where_clause}
        order by {symbol_column}, {timestamp_column}
    """
    with psycopg.connect(database_url) as conn:
        frame = pd.read_sql_query(query, conn, params=params or None)
    if instrument_to_symbol:
        frame["symbol"] = frame["symbol"].map(instrument_to_symbol).fillna(frame["symbol"])
    return frame


def normalize_candles(frame: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED_COLUMNS - set(frame.columns)
    if missing:
        raise ValueError(f"Missing candle columns: {', '.join(sorted(missing))}")

    candles = frame.copy()
    candles["symbol"] = candles["symbol"].astype(str).str.upper()
    candles["timestamp"] = pd.to_datetime(candles["timestamp"])
    for column in ["open", "high", "low", "close", "volume"]:
        candles[column] = pd.to_numeric(candles[column], errors="coerce")
    candles = candles.dropna(subset=["symbol", "timestamp", "open", "high", "low", "close"])
    candles["trade_date"] = candles["timestamp"].dt.date
    candles["clock"] = candles["timestamp"].dt.time
    return candles.sort_values(["symbol", "timestamp"]).reset_index(drop=True)


def backtest_low_zone_confidence(
    candles: pd.DataFrame,
    target_pct: float = 1.0,
    stop_loss_pct: float = 0.6,
    zone_width_pct: float = 0.4,
    prediction_start: time = time(9, 40),
    alert_cutoff: time = time(14, 45),
) -> list[HistoricalSetupStats]:
    normalized = normalize_candles(candles)
    stats: list[HistoricalSetupStats] = []
    for symbol, symbol_frame in normalized.groupby("symbol", sort=True):
        outcomes: list[dict[str, float | str]] = []
        evaluated_days = 0
        for _, day_frame in symbol_frame.groupby("trade_date", sort=True):
            day_frame = day_frame.sort_values("timestamp")
            after_start = day_frame[day_frame["clock"] >= prediction_start]
            if after_start.empty:
                continue
            evaluated_days += 1
            day_low = float(day_frame[day_frame["clock"] <= prediction_start]["low"].min())
            zone_min = day_low
            zone_max = day_low * (1 + zone_width_pct / 100)
            candidates = after_start[
                (after_start["clock"] <= alert_cutoff)
                & (after_start["low"] <= zone_max)
                & (after_start["high"] >= zone_min)
            ]
            if candidates.empty:
                continue

            entry_row = candidates.iloc[0]
            entry = min(max(float(entry_row["close"]), zone_min), zone_max)
            target = entry * (1 + target_pct / 100)
            stop = entry * (1 - stop_loss_pct / 100)
            future = day_frame[day_frame["timestamp"] >= entry_row["timestamp"]]
            outcome = classify_trade_path(future, target=target, stop=stop)
            outcomes.append(
                {
                    "outcome": outcome,
                    "max_favorable_pct": max((float(future["high"].max()) - entry) / entry * 100, 0.0),
                    "max_adverse_pct": min((float(future["low"].min()) - entry) / entry * 100, 0.0),
                }
            )
        stats.append(_summarize_symbol(symbol, evaluated_days, outcomes))
    return stats


def classify_trade_path(future: pd.DataFrame, target: float, stop: float) -> str:
    for _, row in future.iterrows():
        low = float(row["low"])
        high = float(row["high"])
        if low <= stop:
            return "stop"
        if high >= target:
            return "target"
    return "no_result"


def write_stats(stats: list[HistoricalSetupStats], path: str | Path) -> None:
    payload = {
        "model": "historical-5m-low-zone-v1",
        "description": "Historical confidence from 5-minute candles: probability of +1% target before 0.6% stop after low-zone entry.",
        "symbols": {item.symbol: asdict(item) for item in stats},
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _summarize_symbol(symbol: str, evaluated_days: int, outcomes: list[dict[str, Any]]) -> HistoricalSetupStats:
    candidate_count = len(outcomes)
    target_hits = sum(1 for item in outcomes if item["outcome"] == "target")
    stop_hits = sum(1 for item in outcomes if item["outcome"] == "stop")
    no_result = sum(1 for item in outcomes if item["outcome"] == "no_result")
    confidence = round(target_hits / candidate_count, 4) if candidate_count else 0.0
    avg_mfe = round(sum(float(item["max_favorable_pct"]) for item in outcomes) / candidate_count, 4) if candidate_count else 0.0
    avg_mae = round(sum(float(item["max_adverse_pct"]) for item in outcomes) / candidate_count, 4) if candidate_count else 0.0
    return HistoricalSetupStats(
        symbol=symbol,
        evaluated_days=evaluated_days,
        candidate_count=candidate_count,
        target_hits=target_hits,
        stop_hits=stop_hits,
        no_result=no_result,
        confidence=confidence,
        avg_max_favorable_pct=avg_mfe,
        avg_max_adverse_pct=avg_mae,
    )
