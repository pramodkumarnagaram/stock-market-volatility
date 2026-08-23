from __future__ import annotations

import csv
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from io import StringIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import smtplib
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from lowday_lab.models import LowPrediction, MarketSnapshot, Signal, SignalDecision
from lowday_lab.strategy import LowZoneStrategy


PORT = 8765
MARKET_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")
MANUAL_TRADES: list[dict[str, object]] = []
TOKEN_USAGE = {
    "trade_date": "",
    "llm_calls": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "total_tokens": 0,
}
LAST_ANALYSIS: dict[str, object] | None = None
LAST_LLM_REVIEW: dict[str, object] | None = None
NEWS_CACHE: dict[str, dict[str, object]] = {}
DAILY_OHLC_CACHE: dict[str, object] | None = None


def market_now() -> datetime:
    return datetime.now(MARKET_TZ)


def token_usage() -> dict[str, object]:
    trade_date = market_now().date().isoformat()
    if TOKEN_USAGE["trade_date"] != trade_date:
        TOKEN_USAGE.update(
            {
                "trade_date": trade_date,
                "llm_calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
            }
        )
    return {
        **TOKEN_USAGE,
        "llm_configured": bool(os.environ.get("OPENAI_API_KEY")),
        "source": "local_runtime_counters",
        "note": "Counters update after OpenAI API calls are wired into the app.",
    }


def add_token_usage(usage: dict[str, object] | None) -> None:
    if not isinstance(usage, dict):
        return
    token_usage()
    input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or input_tokens + output_tokens)
    TOKEN_USAGE["llm_calls"] = int(TOKEN_USAGE["llm_calls"]) + 1
    TOKEN_USAGE["input_tokens"] = int(TOKEN_USAGE["input_tokens"]) + input_tokens
    TOKEN_USAGE["output_tokens"] = int(TOKEN_USAGE["output_tokens"]) + output_tokens
    TOKEN_USAGE["total_tokens"] = int(TOKEN_USAGE["total_tokens"]) + total_tokens


def load_seed_symbols() -> dict[str, list[str]]:
    categories: dict[str, list[str]] = {}
    current_category: str | None = None
    in_categories = False
    in_seed_symbols = False
    for raw_line in (ROOT / "config" / "universe.yaml").read_text(encoding="utf-8").splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if stripped == "categories:":
            in_categories = True
            current_category = None
            in_seed_symbols = False
        elif stripped in {"mandatory_symbols:", "risk:"}:
            in_categories = False
            current_category = None
            in_seed_symbols = False
        elif in_categories and raw_line.startswith("  ") and not raw_line.startswith("    ") and stripped.endswith(":"):
            current_category = stripped[:-1]
            categories[current_category] = []
            in_seed_symbols = False
        elif in_categories and stripped == "seed_symbols:":
            in_seed_symbols = True
        elif in_categories and in_seed_symbols and stripped.startswith("- ") and current_category:
            categories[current_category].append(stripped[2:])
        elif stripped and not stripped.startswith("- ") and not stripped.startswith("#"):
            in_seed_symbols = False
    return categories


def load_upstox_instruments() -> dict[str, str]:
    path = ROOT / "config" / "upstox_instruments.yaml"
    if not path.exists():
        return {}
    instruments: dict[str, str] = {}
    in_symbols = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped == "symbols:":
            in_symbols = True
            continue
        if in_symbols and ":" in stripped:
            symbol, value = stripped.split(":", 1)
            instruments[symbol.strip().upper()] = value.strip().strip('"').strip("'")
    return instruments


def load_upstox_snapshots(symbols: list[str]) -> tuple[dict[str, MarketSnapshot], str | None]:
    access_token = os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
    instruments = load_upstox_instruments()
    if not access_token:
        return {}, "UPSTOX_ACCESS_TOKEN is not configured."
    missing = [symbol for symbol in symbols if symbol not in instruments]
    if missing:
        return {}, f"Missing Upstox instrument keys for: {', '.join(missing)}"

    instrument_keys = [instruments[symbol] for symbol in symbols]
    url = "https://api.upstox.com/v3/market-quote/ohlc?" + urlencode(
        {
            "instrument_key": ",".join(instrument_keys),
            "interval": "1d",
        }
    )
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "lowday-lab/0.1 (+local-research-app)",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        return {}, f"Upstox HTTP {exc.code}: {detail[:300]}"
    except (URLError, TimeoutError, OSError) as exc:
        return {}, f"Upstox request failed: {exc}"

    if payload.get("status") != "success":
        return {}, f"Upstox returned non-success response: {payload}"
    data = payload.get("data")
    if not isinstance(data, dict):
        return {}, f"Upstox response has no data object: {payload}"

    snapshots: dict[str, MarketSnapshot] = {}
    for symbol, instrument_key in zip(symbols, instrument_keys, strict=True):
        quote_data = find_upstox_quote(data, instrument_key)
        if quote_data is None:
            return {}, f"Upstox response did not include {instrument_key} for {symbol}."
        try:
            snapshots[symbol] = upstox_quote_to_snapshot(symbol, quote_data)
        except (KeyError, TypeError, ValueError) as exc:
            return {}, f"Could not parse Upstox quote for {symbol}: {exc}"
    return snapshots, None


def find_upstox_quote(data: dict[str, object], instrument_key: str) -> dict[str, object] | None:
    if isinstance(data.get(instrument_key), dict):
        return data[instrument_key]  # type: ignore[return-value]
    for quote_data in data.values():
        if isinstance(quote_data, dict) and quote_data.get("instrument_token") == instrument_key:
            return quote_data
    return None


def upstox_quote_to_snapshot(symbol: str, quote_data: dict[str, object]) -> MarketSnapshot:
    ohlc = quote_data.get("live_ohlc") or quote_data.get("ohlc") or {}
    if not isinstance(ohlc, dict):
        raise ValueError("missing OHLC payload")
    timestamp = ohlc.get("ts") or quote_data.get("timestamp") or quote_data.get("last_trade_time")
    return MarketSnapshot(
        symbol=symbol,
        last_price=float(quote_data["last_price"]),
        day_open=float(ohlc["open"]),
        day_high=float(ohlc["high"]),
        day_low=float(ohlc["low"]),
        volume=int(ohlc.get("volume") or quote_data.get("volume") or 0),
        timestamp=parse_market_timestamp(timestamp),
    )


def parse_market_timestamp(value: object) -> datetime:
    if value is None:
        return market_now()
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, tz=MARKET_TZ)
    text = str(value)
    if text.isdigit():
        return parse_market_timestamp(int(text))
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed.astimezone(MARKET_TZ) if parsed.tzinfo else parsed.replace(tzinfo=MARKET_TZ)


def company_query(symbol: str) -> str:
    names = {
        "HDFCBANK": "HDFC Bank",
        "ICICIBANK": "ICICI Bank",
        "RELIANCE": "Reliance Industries",
        "INFY": "Infosys",
        "TCS": "Tata Consultancy Services",
        "SBIN": "State Bank of India SBI",
        "HCLTECH": "HCLTech",
    }
    return names.get(symbol.upper(), symbol.upper())


def fetch_stock_news(symbol: str, limit: int = 6) -> dict[str, object]:
    symbol = symbol.upper()
    now = market_now()
    cached = NEWS_CACHE.get(symbol)
    if cached:
        cached_at = cached.get("cached_at")
        if isinstance(cached_at, datetime) and (now - cached_at).total_seconds() < 900:
            return cached

    query = f"{company_query(symbol)} NSE stock"
    url = "https://news.google.com/rss/search?" + urlencode(
        {
            "q": query,
            "hl": "en-IN",
            "gl": "IN",
            "ceid": "IN:en",
        }
    )
    request = Request(
        url,
        headers={
            "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
            "User-Agent": "lowday-lab/0.1 (+local-research-app)",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=20) as response:
            raw_xml = response.read()
        root = ET.fromstring(raw_xml)
    except (ET.ParseError, URLError, TimeoutError, OSError) as exc:
        result = {
            "symbol": symbol,
            "status": "error",
            "source": "google_news_rss",
            "error": str(exc),
            "note": "News feed request failed. Verify network access or try again later.",
            "headlines": [],
            "positive_news": [],
            "negative_news": [],
            "neutral_news": [],
            "cached_at": now,
        }
        NEWS_CACHE[symbol] = result
        return result

    headlines = []
    for item in root.findall(".//item")[:limit]:
        title = clean_rss_text(item.findtext("title") or "")
        link = item.findtext("link") or ""
        published = item.findtext("pubDate") or ""
        if title:
            sentiment = classify_headline(title)
            headlines.append(
                {
                    "title": title,
                    "link": link,
                    "published": published,
                    "sentiment": sentiment,
                }
            )
    result = {
        "symbol": symbol,
        "status": "connected",
        "source": "google_news_rss",
        "query": query,
        "note": "Recent headlines from Google News RSS. Sentiment tags are simple keyword labels and should be verified.",
        "headlines": headlines,
        "positive_news": [item for item in headlines if item["sentiment"] == "positive"],
        "negative_news": [item for item in headlines if item["sentiment"] == "negative"],
        "neutral_news": [item for item in headlines if item["sentiment"] == "neutral"],
        "cached_at": now,
    }
    NEWS_CACHE[symbol] = result
    return result


def clean_rss_text(text: str) -> str:
    return " ".join(text.replace("&amp;", "&").split())


def classify_headline(title: str) -> str:
    lowered = title.lower()
    negative_words = [
        "falls",
        "fall",
        "drops",
        "drop",
        "slips",
        "loss",
        "probe",
        "fraud",
        "penalty",
        "downgrade",
        "weak",
        "miss",
        "decline",
        "cuts",
    ]
    positive_words = [
        "rises",
        "rise",
        "gains",
        "gain",
        "jumps",
        "surges",
        "beats",
        "upgrade",
        "profit",
        "growth",
        "wins",
        "deal",
        "record",
        "strong",
    ]
    if any(word in lowered for word in negative_words):
        return "negative"
    if any(word in lowered for word in positive_words):
        return "positive"
    return "neutral"


def unique_configured_symbols() -> list[str]:
    seen: set[str] = set()
    symbols: list[str] = []
    for category_symbols in load_seed_symbols().values():
        for symbol in category_symbols:
            if symbol not in seen:
                seen.add(symbol)
                symbols.append(symbol)
    for raw_line in (ROOT / "config" / "universe.yaml").read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("- "):
            symbol = stripped[2:]
            if symbol.isupper() and symbol not in seen:
                seen.add(symbol)
                symbols.append(symbol)
    return symbols


def market_session_status(now: datetime) -> dict[str, object]:
    market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    is_weekday = now.weekday() < 5
    is_open = is_weekday and market_open <= now <= market_close
    if not is_weekday:
        label = "closed_weekend"
        note = "NSE is normally closed on weekends. Treat this as planning data, not a live trade session."
    elif now < market_open:
        label = "pre_market"
        note = "Market has not opened yet. Use this as a watchlist plan."
    elif now > market_close:
        label = "post_market"
        note = "Market is closed for the day. Use this for review and next-session planning."
    else:
        label = "open"
        note = "Market session is open. Confirm price action manually before trading."
    return {
        "status": label,
        "is_open": is_open,
        "open_time": market_open.isoformat(),
        "close_time": market_close.isoformat(),
        "note": note,
    }


def alert_policy_status(now: datetime) -> dict[str, object]:
    prediction_start = now.replace(hour=9, minute=40, second=0, microsecond=0)
    primary_end = now.replace(hour=11, minute=30, second=0, microsecond=0)
    secondary_end = now.replace(hour=13, minute=30, second=0, microsecond=0)
    alert_cutoff = now.replace(hour=14, minute=45, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)

    if now.weekday() >= 5:
        return {
            "phase": "closed_weekend",
            "alerts_enabled": False,
            "min_confidence": None,
            "note": "No fresh buy alerts on weekends.",
        }
    if now < prediction_start:
        return {
            "phase": "pre_prediction",
            "alerts_enabled": False,
            "min_confidence": None,
            "note": "Prediction starts after 09:40 IST.",
        }
    if now <= primary_end:
        return {
            "phase": "primary_window",
            "alerts_enabled": True,
            "min_confidence": 0.65,
            "note": "Main alert window: 09:40-11:30 IST.",
        }
    if now <= secondary_end:
        return {
            "phase": "secondary_pullback_window",
            "alerts_enabled": True,
            "min_confidence": 0.70,
            "note": "Secondary window: stricter confidence after 11:30 IST.",
        }
    if now <= alert_cutoff:
        return {
            "phase": "late_high_confidence_window",
            "alerts_enabled": True,
            "min_confidence": 0.75,
            "note": "Late window: only high-confidence alerts until 14:45 IST.",
        }
    if now <= market_close:
        return {
            "phase": "fresh_alerts_closed",
            "alerts_enabled": False,
            "min_confidence": None,
            "note": "No fresh buy alerts after 14:45 IST.",
        }
    return {
        "phase": "post_market",
        "alerts_enabled": False,
        "min_confidence": None,
        "note": "Market closed; use the dashboard for review.",
    }


def predicted_low_time_window(now: datetime, snapshot: MarketSnapshot) -> str:
    if now.weekday() >= 5:
        return "Next market session, likely 09:45-11:15 IST if weakness appears after open"
    minutes_from_open = (now.hour * 60 + now.minute) - (9 * 60 + 15)
    if minutes_from_open < 0:
        return "09:45-11:15 IST"
    if minutes_from_open <= 45:
        return "09:45-10:30 IST"
    if snapshot.last_price <= snapshot.day_low * 1.004:
        return "Now / next 15-30 minutes"
    if minutes_from_open <= 180:
        return "11:30-13:30 IST pullback window"
    if minutes_from_open <= 360:
        return "14:15-15:00 IST late pullback window"
    return "Market closed; review for next session"


def trade_score(row: dict[str, object]) -> float:
    confidence = float(row.get("confidence") or 0)
    decision_bonus = 0.2 if row.get("decision") == "alert" else 0
    target = row.get("target_1")
    stop = row.get("stop_loss")
    last = float(row.get("last_price") or 0)
    reward_risk = 0.0
    if target and stop and last:
        reward = abs(float(target) - last)
        risk = abs(last - float(stop)) or 1
        reward_risk = min(reward / risk, 3) / 10
    return round(confidence + decision_bonus + reward_risk, 4)


def rank_trade_candidates(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    ranked = sorted(rows, key=trade_score, reverse=True)
    for index, row in enumerate(ranked, start=1):
        row["rank"] = index
        row["trade_score"] = trade_score(row)
        row["suggestion"] = (
            "Watch for manual entry in low zone"
            if row.get("decision") == "alert"
            else "Wait; no manual entry yet"
        )
    return ranked


def load_daily_ohlc_history() -> dict[str, object]:
    global DAILY_OHLC_CACHE
    if DAILY_OHLC_CACHE:
        return DAILY_OHLC_CACHE

    bucket = os.environ.get("STATE_BUCKET", "").strip()
    key = os.environ.get("DAILY_OHLC_S3_KEY", "").strip()
    if not bucket or not key:
        DAILY_OHLC_CACHE = {
            "status": "error",
            "source": "s3",
            "error": "STATE_BUCKET and DAILY_OHLC_S3_KEY are required. Daily OHLC must be loaded from S3.",
            "rows": [],
            "by_symbol": {},
        }
        return DAILY_OHLC_CACHE

    source = f"s3://{bucket}/{key}"
    try:
        import boto3

        response = boto3.client("s3").get_object(Bucket=bucket, Key=key)
        raw = response["Body"].read().decode("utf-8")
        rows = list(csv.DictReader(StringIO(raw)))
    except Exception as exc:
        DAILY_OHLC_CACHE = {
            "status": "error",
            "source": source,
            "error": str(exc),
            "rows": [],
            "by_symbol": {},
        }
        return DAILY_OHLC_CACHE

    by_symbol: dict[str, list[dict[str, object]]] = {}
    cleaned_rows = []
    for row in rows:
        try:
            cleaned = {
                "symbol": str(row["symbol"]).upper(),
                "trade_date": str(row["trade_date"]),
                "day_open": float(row["day_open"]),
                "day_high": float(row["day_high"]),
                "day_low": float(row["day_low"]),
                "day_close": float(row["day_close"]),
                "day_volume": int(float(row.get("day_volume") or 0)),
                "range_pct": float(row.get("range_pct") or 0),
                "close_from_low_pct": float(row.get("close_from_low_pct") or 0),
                "close_from_high_pct": float(row.get("close_from_high_pct") or 0),
            }
        except (KeyError, TypeError, ValueError):
            continue
        cleaned_rows.append(cleaned)
        by_symbol.setdefault(str(cleaned["symbol"]), []).append(cleaned)

    for symbol_rows in by_symbol.values():
        symbol_rows.sort(key=lambda item: str(item["trade_date"]))

    DAILY_OHLC_CACHE = {
        "status": "connected" if cleaned_rows else "empty",
        "source": source,
        "error": None if cleaned_rows else "Daily OHLC file has no usable rows.",
        "rows": cleaned_rows,
        "by_symbol": by_symbol,
        "row_count": len(cleaned_rows),
        "symbols": sorted(by_symbol),
    }
    return DAILY_OHLC_CACHE


def daily_range_prediction(symbol: str, snapshot: MarketSnapshot, trade_date: str) -> dict[str, object]:
    history = load_daily_ohlc_history()
    by_symbol = history.get("by_symbol", {})
    symbol_rows = by_symbol.get(symbol, []) if isinstance(by_symbol, dict) else []
    past_rows = [
        row
        for row in symbol_rows
        if isinstance(row, dict) and str(row.get("trade_date")) < trade_date and float(row.get("day_open") or 0) > 0
    ][-250:]
    if len(past_rows) < 30:
        return {
            "status": "insufficient_history",
            "message": f"Only {len(past_rows)} daily rows available for {symbol}; at least 30 are required.",
        }

    low_from_open = [
        (float(row["day_low"]) - float(row["day_open"])) / float(row["day_open"]) * 100
        for row in past_rows
    ]
    high_from_low = [
        (float(row["day_high"]) - float(row["day_low"])) / float(row["day_low"]) * 100
        for row in past_rows
        if float(row["day_low"]) > 0
    ]
    close_from_low = [float(row.get("close_from_low_pct") or 0) for row in past_rows]
    p25_low = percentile(low_from_open, 25)
    p75_low = percentile(low_from_open, 75)
    median_low = percentile(low_from_open, 50)
    median_high_from_low = percentile(high_from_low, 50)
    target_from_low_rate = sum(1 for value in high_from_low if value >= 1.0) / len(high_from_low)
    close_from_low_rate = sum(1 for value in close_from_low if value >= 1.0) / len(close_from_low)
    confidence = round((target_from_low_rate * 0.35) + (close_from_low_rate * 0.65), 2)

    low_a = snapshot.day_open * (1 + p25_low / 100)
    low_b = snapshot.day_open * (1 + p75_low / 100)
    low_min = round(min(low_a, low_b), 2)
    low_max = round(max(low_a, low_b), 2)
    expected_low_mid = snapshot.day_open * (1 + median_low / 100)
    expected_high = round(expected_low_mid * (1 + median_high_from_low / 100), 2)
    one_pct_target = round(snapshot.last_price * 1.01, 2)
    target_has_room = expected_high >= one_pct_target
    if not target_has_room:
        confidence = min(confidence, 0.49)

    return {
        "status": "ready",
        "history_days": len(past_rows),
        "low_from_open_p25": round(p25_low, 4),
        "low_from_open_p50": round(median_low, 4),
        "low_from_open_p75": round(p75_low, 4),
        "high_from_low_p50": round(median_high_from_low, 4),
        "close_from_low_hit_rate": round(close_from_low_rate, 4),
        "range_target_rate": round(target_from_low_rate, 4),
        "confidence": confidence,
        "predicted_low_min": low_min,
        "predicted_low_max": low_max,
        "expected_high": expected_high,
        "target_has_room": target_has_room,
        "data_source": history.get("source"),
    }


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct / 100
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[int(rank)]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (rank - lower)


def analyze_universe() -> dict[str, object]:
    global LAST_ANALYSIS
    now = market_now()
    rows = []
    symbols = unique_configured_symbols()
    market_session = market_session_status(now)
    alert_policy = alert_policy_status(now)
    if alert_policy["phase"] == "pre_prediction":
        analysis = {
            "generated_at": now,
            "trade_date": now.date().isoformat(),
            "market_timezone": "Asia/Kolkata",
            "mode": "waiting_for_prediction_window",
            "data_source": "not_started",
            "upstox_status": "not_requested",
            "upstox_error": None,
            "market_session": market_session,
            "alert_policy": alert_policy,
            "best_candidate": None,
            "llm_used": False,
            "llm_status": llm_status(),
            "note": alert_policy["note"],
            "predictions": [],
        }
        LAST_ANALYSIS = analysis
        return analysis

    min_confidence = float(alert_policy["min_confidence"] or 1.0)
    strategy = LowZoneStrategy(min_confidence=min_confidence)
    live_snapshots, upstox_error = load_upstox_snapshots(symbols)
    use_live = bool(live_snapshots) and upstox_error is None
    daily_history = load_daily_ohlc_history()
    if not use_live:
        analysis = {
            "generated_at": now,
            "trade_date": now.date().isoformat(),
            "market_timezone": "Asia/Kolkata",
            "mode": "upstox_required",
            "data_source": "unavailable",
            "upstox_status": "error",
            "upstox_error": upstox_error or "Upstox did not return live snapshots.",
            "daily_ohlc_status": daily_history.get("status"),
            "daily_ohlc_source": daily_history.get("source"),
            "daily_ohlc_error": daily_history.get("error"),
            "market_session": market_session,
            "alert_policy": alert_policy,
            "best_candidate": None,
            "llm_used": False,
            "llm_status": llm_status(),
            "note": "Live Upstox data is required. Deterministic simulation is disabled.",
            "predictions": [],
        }
        LAST_ANALYSIS = analysis
        return analysis

    if daily_history.get("status") != "connected":
        analysis = {
            "generated_at": now,
            "trade_date": now.date().isoformat(),
            "market_timezone": "Asia/Kolkata",
            "mode": "daily_ohlc_required",
            "data_source": "unavailable",
            "upstox_status": "connected",
            "upstox_error": upstox_error,
            "daily_ohlc_status": daily_history.get("status"),
            "daily_ohlc_source": daily_history.get("source"),
            "daily_ohlc_error": daily_history.get("error"),
            "market_session": market_session,
            "alert_policy": alert_policy,
            "best_candidate": None,
            "llm_used": False,
            "llm_status": llm_status(),
            "note": "Daily OHLC history is required for historical range prediction.",
            "predictions": [],
        }
        LAST_ANALYSIS = analysis
        return analysis

    for symbol in symbols:
        snapshot = live_snapshots[symbol]
        historical_prediction = daily_range_prediction(symbol, snapshot, now.date().isoformat())
        if historical_prediction.get("status") != "ready":
            low_min = round(snapshot.day_low, 2)
            low_max = round(max(snapshot.day_low * 1.004, snapshot.day_low + 0.05), 2)
            confidence = 0.0
            model_version = "daily-ohlc-history-unavailable"
            reason = str(historical_prediction.get("message") or "Daily OHLC history was not ready for this symbol.")
        else:
            low_min = float(historical_prediction["predicted_low_min"])
            low_max = float(historical_prediction["predicted_low_max"])
            confidence = float(historical_prediction["confidence"])
            model_version = "daily-ohlc-range-v1"
            reason = (
                f"Historical daily OHLC range model using {historical_prediction['history_days']} past sessions. "
                f"Expected high {historical_prediction['expected_high']}; "
                f"target room {'yes' if historical_prediction['target_has_room'] else 'no'}."
            )
        current_price = snapshot.last_price
        prediction = LowPrediction(
            symbol=symbol,
            predicted_low_min=low_min,
            predicted_low_max=low_max,
            target_pct=1.0,
            stretch_target_pct=2.0,
            stop_loss_pct=0.6,
            confidence=confidence,
            model_version=model_version,
            generated_at=now,
            reason=reason,
        )
        signal = strategy.evaluate(prediction, snapshot)
        if not alert_policy["alerts_enabled"] and signal.decision == "alert":
            signal = Signal(
                decision=SignalDecision.WAIT,
                symbol=symbol,
                message=f"{symbol} is inside the low zone, but fresh buy alerts are disabled: {alert_policy['note']}",
            )
        low_time_window = predicted_low_time_window(now, snapshot)
        entry_min = prediction.predicted_low_min
        entry_max = prediction.predicted_low_max
        display_stop = round(current_price * (1 - prediction.stop_loss_pct / 100), 2)
        display_target_1 = round(current_price * 1.01, 2)
        display_target_2 = round(current_price * 1.02, 2)
        rows.append(
            {
                "symbol": symbol,
                "last_price": snapshot.last_price,
                "day_open": snapshot.day_open,
                "day_high": snapshot.day_high,
                "day_low": snapshot.day_low,
                "volume": snapshot.volume,
                "quote_timestamp": snapshot.timestamp,
                "predicted_low_zone": [prediction.predicted_low_min, prediction.predicted_low_max],
                "predicted_low_time_window": low_time_window,
                "manual_entry_range": [entry_min, entry_max],
                "confidence": prediction.confidence,
                "decision": signal.decision,
                "message": signal.message,
                "stop_loss": signal.stop_loss or display_stop,
                "target_1": signal.target_1 or display_target_1,
                "target_2": signal.target_2 or display_target_2,
                "model": prediction.model_version,
                "data_source": "upstox_live_plus_daily_ohlc",
                "historical_prediction": historical_prediction,
            }
        )
    rows = rank_trade_candidates(rows)
    best_candidate = rows[0] if rows else None
    analysis = {
        "generated_at": now,
        "trade_date": now.date().isoformat(),
        "market_timezone": "Asia/Kolkata",
        "mode": "daily_ohlc_range_live",
        "data_source": "upstox_live_plus_daily_ohlc",
        "upstox_status": "connected",
        "upstox_error": upstox_error,
        "daily_ohlc_status": daily_history.get("status"),
        "daily_ohlc_source": daily_history.get("source"),
        "daily_ohlc_error": daily_history.get("error"),
        "market_session": market_session,
        "alert_policy": alert_policy,
        "best_candidate": best_candidate,
        "llm_used": bool(LAST_LLM_REVIEW and LAST_LLM_REVIEW.get("trade_date") == now.date().isoformat()),
        "llm_status": llm_status(),
        "note": (
            "Live Upstox quote snapshots are connected. Prediction uses historical daily OHLC range behavior from S3."
        ),
        "predictions": rows,
    }
    LAST_ANALYSIS = analysis
    return analysis


def llm_status() -> dict[str, object]:
    configured = bool(os.environ.get("OPENAI_API_KEY"))
    model = os.environ.get("OPENAI_MODEL", "gpt-5")
    return {
        "configured": configured,
        "provider": "openai" if configured else "not_configured",
        "model": model if configured else "not_configured",
        "model_role": "news, explanation, failure review, and strategy notes",
        "prediction_role": "numeric low-zone prediction remains model/backtest driven",
    }


def stock_detail(symbol: str) -> dict[str, object]:
    symbol = symbol.upper()
    analysis = analyze_universe()
    rows = analysis.get("predictions", [])
    if not isinstance(rows, list):
        raise ValueError("No analysis rows are available.")
    row = next((item for item in rows if isinstance(item, dict) and item.get("symbol") == symbol), None)
    if row is None:
        raise ValueError(f"{symbol} is not in the configured universe.")
    low_zone = row.get("predicted_low_zone") or [None, None]
    news = fetch_stock_news(symbol)
    detail = {
        "trade_date": analysis.get("trade_date"),
        "symbol": symbol,
        "data_source": row.get("data_source"),
        "last_price": row.get("last_price"),
        "day_open": row.get("day_open"),
        "day_high": row.get("day_high"),
        "day_low": row.get("day_low"),
        "volume": row.get("volume"),
        "low_zone": low_zone,
        "predicted_low_time_window": row.get("predicted_low_time_window"),
        "manual_entry_range": row.get("manual_entry_range"),
        "confidence": row.get("confidence"),
        "decision": row.get("decision"),
        "rank": row.get("rank"),
        "trade_score": row.get("trade_score"),
        "suggestion": row.get("suggestion"),
        "target_1": row.get("target_1"),
        "target_2": row.get("target_2"),
        "stop_loss": row.get("stop_loss"),
        "quote_timestamp": row.get("quote_timestamp"),
        "reason": row.get("message"),
        "positive_factors": [
            "Price is near the intraday low zone." if row.get("decision") == "alert" else "No alert yet; waiting can reduce false entries.",
            "Live Upstox quote snapshot is connected.",
        ],
        "negative_factors": [
            "Confidence is moderate, not high.",
            "A break below the low zone weakens the setup.",
            "Headline sentiment is early-stage and should be verified before acting.",
        ],
        "news_sentiment": news,
    }
    return detail


def openai_review(symbol: str | None = None) -> dict[str, object]:
    global LAST_LLM_REVIEW
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("OPENAI_API_KEY is not configured.")

    current_trade_date = market_now().date().isoformat()
    if not LAST_ANALYSIS or LAST_ANALYSIS.get("trade_date") != current_trade_date:
        analysis = analyze_universe()
    else:
        analysis = LAST_ANALYSIS
    predictions = analysis.get("predictions", [])
    if not isinstance(predictions, list) or not predictions:
        raise ValueError("No analysis is available for LLM review.")

    if symbol:
        wanted = symbol.upper()
        focus_rows = [row for row in predictions if isinstance(row, dict) and row.get("symbol") == wanted]
        if not focus_rows:
            raise ValueError(f"{wanted} is not in the configured universe.")
    else:
        alert_rows = [row for row in predictions if isinstance(row, dict) and row.get("decision") == "alert"]
        focus_rows = alert_rows or [predictions[0]]
    compact_rows = [
        {
            "symbol": row.get("symbol"),
            "last_price": row.get("last_price"),
            "day_low": row.get("day_low"),
            "low_zone": row.get("predicted_low_zone"),
            "confidence": row.get("confidence"),
            "decision": row.get("decision"),
            "target_1": row.get("target_1"),
            "target_2": row.get("target_2"),
            "stop_loss": row.get("stop_loss"),
            "predicted_low_time_window": row.get("predicted_low_time_window"),
            "suggestion": row.get("suggestion"),
            "rank": row.get("rank"),
            "source": row.get("data_source"),
            "note": "No news feed is connected. Do not invent positive or negative news.",
        }
        for row in focus_rows
        if isinstance(row, dict)
    ]
    news_context = {
        row["symbol"]: fetch_stock_news(str(row["symbol"]))
        for row in compact_rows
        if row.get("symbol")
    }
    prompt = (
        "You are a cautious Indian equity trading assistant. Explain the current dashboard signal "
        "for a manual paper-trading user. Do not claim certainty and do not give financial advice. "
        "Use simple language. Cover: what the signal means, reasons, positive factors, negative factors, "
        "news/sentiment status, likely low-time window, manual entry range, risk, 1%-2% sell target discipline, and what to record after the trade. "
        "Use only the supplied headlines for news. Do not invent news. Keep it under 230 words.\n\n"
        f"Trade date: {analysis.get('trade_date')}\n"
        f"Data source: {analysis.get('data_source')}\n"
        f"Rows to review: {json.dumps(compact_rows, default=json_default)}\n"
        f"News context: {json.dumps(news_context, default=json_default)}"
    )
    payload = {
        "model": os.environ.get("OPENAI_MODEL", "gpt-5"),
        "input": prompt,
    }
    request = Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "lowday-lab/0.1 (+local-research-app)",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ValueError(f"OpenAI HTTP {exc.code}: {detail[:500]}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"OpenAI request failed: {exc}") from exc

    add_token_usage(result.get("usage"))
    review = {
        "generated_at": market_now(),
        "trade_date": analysis.get("trade_date"),
        "model": result.get("model") or payload["model"],
        "llm_used": True,
        "review": extract_openai_text(result),
        "usage": result.get("usage"),
        "reviewed_symbols": [row.get("symbol") for row in compact_rows],
    }
    LAST_LLM_REVIEW = review
    return review


def email_status() -> dict[str, object]:
    required = ["SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "ALERT_EMAIL_TO"]
    missing = [name for name in required if not os.environ.get(name)]
    return {
        "configured": not missing,
        "missing": missing,
        "host_configured": bool(os.environ.get("SMTP_HOST")),
        "port": os.environ.get("SMTP_PORT") or "465",
        "username_configured": bool(os.environ.get("SMTP_USERNAME")),
        "recipient_configured": bool(os.environ.get("ALERT_EMAIL_TO")),
    }


def send_test_email() -> dict[str, object]:
    status = email_status()
    if not status["configured"]:
        raise ValueError(f"Email is not configured. Missing: {', '.join(status['missing'])}")

    message = EmailMessage()
    message["Subject"] = f"Lowday Lab test email - {market_now().date().isoformat()}"
    message["From"] = os.environ["SMTP_USERNAME"]
    message["To"] = os.environ["ALERT_EMAIL_TO"]
    message.set_content(
        "Lowday Lab email test succeeded.\n\n"
        "This confirms SMTP credentials can send alerts from the local app.\n"
        f"Sent at: {market_now().isoformat()}\n"
    )

    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT") or "465")
    try:
        with smtplib.SMTP_SSL(host, port, timeout=30) as smtp:
            smtp.login(os.environ["SMTP_USERNAME"], os.environ["SMTP_PASSWORD"])
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise ValueError(f"SMTP test failed: {exc}") from exc

    return {
        "sent": True,
        "trade_date": market_now().date().isoformat(),
        "host": host,
        "recipient_configured": True,
    }


def extract_openai_text(result: dict[str, object]) -> str:
    output_text = result.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()
    chunks: list[str] = []
    output = result.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if isinstance(part, dict):
                    text = part.get("text")
                    if isinstance(text, str):
                        chunks.append(text)
    return "\n".join(chunks).strip() or "No review text was returned."


def manual_status() -> dict[str, object]:
    return {
        "trade_date": market_now().date().isoformat(),
        "execution": "manual",
        "practice_platform": "neostox_or_any_manual_broker",
        "recorded_trade_count": len(MANUAL_TRADES),
        "auto_orders_enabled": False,
        "message": "Order automation is parked. Use dashboard alerts, place trades manually, then record the trade here for learning.",
    }


def record_manual_trade(symbol: str, quantity: int = 1) -> dict[str, object]:
    symbol = symbol.upper()
    analysis = analyze_universe()
    row = next((item for item in analysis["predictions"] if item["symbol"] == symbol), None)
    if row is None:
        raise ValueError(f"{symbol} is not in the configured universe.")
    if row["decision"] != "alert":
        raise ValueError(f"{symbol} is not alert-ready: {row['message']}")
    trade = {
        "manual_trade_id": f"MANUAL-{market_now().strftime('%Y%m%d%H%M%S')}-{symbol}",
        "trade_date": analysis["trade_date"],
        "symbol": symbol,
        "quantity": quantity,
        "side": "BUY",
        "suggested_entry": row["last_price"],
        "suggested_stop_loss": row["stop_loss"],
        "suggested_target_1": row["target_1"],
        "suggested_target_2": row["target_2"],
        "status": "manual_trade_recorded",
        "created_at": market_now(),
        "execution": "manual",
        "note": "User should place and redeem the trade manually outside this app.",
    }
    MANUAL_TRADES.append(trade)
    return trade


def _symbol_score(symbol: str) -> int:
    return sum(ord(char) for char in symbol)


def json_default(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self._html(index_html())
        elif path == "/api/universe":
            self._json(load_seed_symbols())
        elif path == "/api/analyze":
            self._json(analyze_universe())
        elif path == "/api/manual/status":
            self._json(manual_status())
        elif path == "/api/manual/trades":
            self._json({"trades": MANUAL_TRADES})
        elif path == "/api/llm/status":
            self._json(llm_status())
        elif path == "/api/usage":
            self._json(token_usage())
        elif path == "/api/llm/review":
            self._json(LAST_LLM_REVIEW or {"review": "No AI review has been generated yet."})
        elif path == "/api/stock":
            query = parse_qs(urlparse(self.path).query)
            symbol = query.get("symbol", [""])[0]
            try:
                self._json(stock_detail(symbol))
            except ValueError as exc:
                self._json({"error": str(exc), "trade_date": market_now().date().isoformat()}, status=400)
        elif path == "/api/email/status":
            self._json(email_status())
        elif path == "/api/news":
            query = parse_qs(urlparse(self.path).query)
            symbol = query.get("symbol", [""])[0]
            if not symbol:
                self._json({"error": "symbol is required", "trade_date": market_now().date().isoformat()}, status=400)
            else:
                self._json(fetch_stock_news(symbol))
        elif path == "/health":
            self._json({"status": "ok", "date": market_now().date().isoformat()})
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/manual/trades":
            query = parse_qs(parsed.query)
            symbol = query.get("symbol", ["ICICIBANK"])[0]
            quantity = int(query.get("quantity", ["1"])[0])
            try:
                self._json(record_manual_trade(symbol, quantity))
            except ValueError as exc:
                self._json({"error": str(exc), "trade_date": market_now().date().isoformat()}, status=400)
        elif parsed.path == "/api/llm/review":
            query = parse_qs(parsed.query)
            symbol = query.get("symbol", [None])[0]
            try:
                self._json(openai_review(symbol))
            except ValueError as exc:
                self._json({"error": str(exc), "trade_date": market_now().date().isoformat()}, status=400)
        elif parsed.path == "/api/stock/review":
            query = parse_qs(parsed.query)
            symbol = query.get("symbol", [""])[0]
            try:
                self._json(openai_review(symbol))
            except ValueError as exc:
                self._json({"error": str(exc), "trade_date": market_now().date().isoformat()}, status=400)
        elif parsed.path == "/api/email/test":
            try:
                self._json(send_test_email())
            except ValueError as exc:
                self._json({"error": str(exc), "trade_date": market_now().date().isoformat()}, status=400)
        else:
            self.send_error(404)

    def log_message(self, format: str, *args: object) -> None:
        print(f"[local-app] {self.address_string()} {format % args}")

    def _json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload, default=json_default, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def index_html() -> str:
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Lowday Lab</title>
  <style>
    :root {
      color-scheme: light;
      font-family: Inter, Segoe UI, Arial, sans-serif;
      --ink: #112238;
      --muted: #5e6c7d;
      --line: #d7e5f5;
      --blue: #2d7be0;
      --teal: #21967f;
      --orange: #edae32;
      --purple: #7657d6;
      --soft-blue: #f2f7ff;
      --soft-teal: #f0fbf8;
      --soft-orange: #fff8e9;
      --soft-purple: #f7f3ff;
    }
    * { box-sizing: border-box; }
    body { margin: 0; background: #ffffff; color: var(--ink); }
    main { max-width: 1180px; margin: 0 auto; padding: 18px 28px 28px; display: grid; gap: 16px; }
    header { max-width: 1180px; margin: 0 auto; padding: 22px 28px 8px; }
    .eyebrow { color: var(--blue); font-size: 11px; font-weight: 800; text-transform: uppercase; }
    h1 { margin: 14px 0 8px; font-size: 30px; line-height: 1.12; letter-spacing: 0; }
    .subtitle { color: var(--muted); font-size: 14px; }
    #trade-date { margin-top: 10px; color: var(--muted); font-size: 13px; }
    .header-grid { display: grid; grid-template-columns: 1fr 190px; gap: 18px; align-items: start; }
    .usage-card { border: 1.5px solid var(--purple); border-left: 7px solid var(--purple); border-radius: 8px; padding: 12px; background: var(--soft-purple); text-align: right; position: sticky; top: 12px; z-index: 5; }
    .usage-total { margin-top: 4px; color: var(--ink); font-size: 26px; font-weight: 900; }
    .usage-meta { margin-top: 4px; color: var(--muted); font-size: 11px; line-height: 1.35; }
    section { border: 1px solid var(--line); border-radius: 8px; padding: 16px; background: #fff; }
    h2 { margin: 0 0 12px; font-size: 16px; }
    .section-label { color: var(--blue); font-size: 10px; font-weight: 800; text-transform: uppercase; margin-bottom: 8px; }
    .flow { border: 0; padding: 0; }
    .flow-grid { display: grid; grid-template-columns: repeat(5, minmax(150px, 1fr)); gap: 18px; align-items: stretch; }
    .flow-card {
      min-height: 112px;
      border: 1.5px solid currentColor;
      border-left-width: 7px;
      border-radius: 8px;
      padding: 14px 14px 12px;
      position: relative;
      display: grid;
      gap: 8px;
      background: #fff;
    }
    .flow-card::after {
      content: "->";
      position: absolute;
      right: -18px;
      top: 42px;
      color: var(--blue);
      font-weight: 800;
    }
    .flow-card:last-child::after { content: ""; }
    .blue { color: var(--blue); background: var(--soft-blue); }
    .teal { color: var(--teal); background: var(--soft-teal); }
    .orange { color: var(--orange); background: var(--soft-orange); }
    .purple { color: var(--purple); background: var(--soft-purple); }
    .flow-top { display: flex; align-items: center; gap: 10px; }
    .step {
      width: 30px;
      height: 30px;
      border-radius: 999px;
      display: inline-grid;
      place-items: center;
      color: #fff;
      background: currentColor;
      flex: 0 0 auto;
      font-size: 13px;
      font-weight: 800;
    }
    .step span { color: #fff; }
    .flow-title { color: var(--ink); font-size: 15px; font-weight: 800; line-height: 1.15; }
    .flow-copy { color: var(--muted); font-size: 11px; line-height: 1.35; }
    .cadence { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-top: 14px; }
    .cadence-item { border: 1px solid currentColor; border-radius: 7px; padding: 9px 12px; font-size: 11px; display: flex; justify-content: space-between; gap: 10px; }
    .layout { display: grid; grid-template-columns: 1.1fr 0.9fr; gap: 16px; align-items: start; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }
    .universe-card { border: 1px solid var(--line); border-left: 6px solid var(--blue); border-radius: 8px; padding: 12px; }
    .universe-card h3 { margin: 0 0 8px; font-size: 14px; text-transform: uppercase; }
    .symbol { display: inline-block; margin: 4px 5px 4px 0; padding: 6px 8px; border-radius: 999px; background: #eef5ff; color: var(--ink); font-size: 12px; font-weight: 700; }
    .signal { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 10px; }
    .metric { border: 1px solid var(--line); border-left: 5px solid var(--teal); border-radius: 8px; padding: 10px; background: #fff; min-height: 70px; }
    .label { font-size: 10px; color: var(--muted); text-transform: uppercase; font-weight: 800; }
    .value { margin-top: 6px; font-size: 16px; font-weight: 800; overflow-wrap: anywhere; }
    .actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 12px; }
    button { border: 0; background: var(--blue); color: white; border-radius: 7px; padding: 9px 12px; cursor: pointer; font-weight: 800; }
    button.secondary { background: var(--teal); }
    button.ai { background: var(--purple); }
    button.row-detail { padding: 6px 8px; font-size: 12px; background: var(--soft-blue); color: var(--blue); border: 1px solid var(--blue); }
    .summary-strip { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 14px; }
    .summary-card { border: 1px solid var(--line); border-left: 5px solid var(--blue); border-radius: 8px; padding: 11px; background: #fff; }
    .summary-card.good { border-left-color: var(--teal); }
    .summary-card.warn { border-left-color: var(--orange); }
    .summary-card.ai { border-left-color: var(--purple); }
    .summary-number { font-size: 22px; font-weight: 900; }
    .summary-text { margin-top: 3px; color: var(--muted); font-size: 12px; line-height: 1.35; }
    .plain-note { color: var(--muted); font-size: 12px; line-height: 1.45; margin: 8px 0 12px; }
    .review-box { border: 1px solid var(--purple); border-left: 7px solid var(--purple); border-radius: 8px; padding: 12px; background: var(--soft-purple); color: var(--ink); font-size: 13px; line-height: 1.5; white-space: pre-wrap; }
    .details-box { border: 1px solid var(--line); border-left: 7px solid var(--blue); border-radius: 8px; padding: 12px; background: var(--soft-blue); font-size: 13px; line-height: 1.5; }
    .details-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 8px; margin-bottom: 10px; }
    .mini { background: #fff; border: 1px solid var(--line); border-radius: 7px; padding: 8px; }
    .factor-list { margin: 8px 0 0; padding-left: 18px; }
    .news-list { margin: 8px 0 0; padding-left: 18px; }
    .news-list a { color: var(--blue); text-decoration: none; font-weight: 700; }
    .sentiment { display: inline-block; margin-right: 6px; padding: 2px 6px; border-radius: 999px; font-size: 10px; font-weight: 800; text-transform: uppercase; }
    .sentiment.positive { color: var(--teal); background: var(--soft-teal); }
    .sentiment.negative { color: #a33b3b; background: #fff1f1; }
    .sentiment.neutral { color: var(--muted); background: #eef3f7; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid #e2eaf4; }
    th { color: var(--blue); font-size: 10px; text-transform: uppercase; }
    tbody tr { cursor: pointer; }
    tbody tr:hover { background: #f7fbff; }
    tr.selected-row { background: #edf6ff; }
    .alert { color: var(--teal); font-weight: 800; }
    .wait { color: #9a6b08; font-weight: 800; }
    .reject { color: #a33b3b; font-weight: 800; }
    pre { max-height: 280px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: #f7fbff; color: var(--ink); border: 1px solid var(--line); padding: 12px; border-radius: 7px; font-size: 12px; }
    @media (max-width: 860px) {
      main, header { padding-left: 16px; padding-right: 16px; }
      .flow-grid, .layout, .cadence, .header-grid { grid-template-columns: 1fr; }
      .usage-card { text-align: left; }
      .flow-card::after { display: none; }
    }
  </style>
</head>
<body>
  <header>
    <div class="header-grid">
      <div>
        <div class="eyebrow">Nifty intelligence research platform</div>
        <h1>Lowday Lab</h1>
        <div class="subtitle">Market source to prepared prediction, manual trade decision, and explainable review.</div>
        <div id="trade-date"></div>
      </div>
      <div class="usage-card">
        <div class="label">Token Usage Today</div>
        <div class="usage-total" id="usage-total">0</div>
        <div class="usage-meta" id="usage-meta">OPENAI_API_KEY not set</div>
      </div>
    </div>
  </header>
  <main>
    <section class="flow">
      <div class="section-label">Functional Data Flow</div>
      <div class="flow-grid">
        <div class="flow-card blue">
          <div class="flow-top"><div class="step"><span>1</span></div><div class="flow-title">Upstox APIs</div></div>
          <div class="flow-copy">Candles, quote snapshots, volume, and activity data.</div>
        </div>
        <div class="flow-card orange">
          <div class="flow-top"><div class="step"><span>2</span></div><div class="flow-title">Feature Engine</div></div>
          <div class="flow-copy">VWAP, gap, ATR, trend, range, and liquidity features.</div>
        </div>
        <div class="flow-card purple">
          <div class="flow-top"><div class="step"><span>3</span></div><div class="flow-title">Prediction Store</div></div>
          <div class="flow-copy">Prepared predictions, confidence, alerts, and outcomes.</div>
        </div>
        <div class="flow-card teal">
          <div class="flow-top"><div class="step"><span>4</span></div><div class="flow-title">OpenAI Review</div></div>
          <div class="flow-copy">News, explanation, failure review, and strategy notes.</div>
        </div>
        <div class="flow-card blue">
          <div class="flow-top"><div class="step"><span>5</span></div><div class="flow-title">Dashboard</div></div>
          <div class="flow-copy">Low zone, confidence, stop, target, and manual trade log.</div>
        </div>
      </div>
      <div class="cadence">
        <div class="cadence-item blue"><strong>Every 5 min</strong><span>market candles</span></div>
        <div class="cadence-item teal"><strong>10-15 min</strong><span>news + AI review</span></div>
        <div class="cadence-item orange"><strong>Daily</strong><span>outcome refresh</span></div>
        <div class="cadence-item purple"><strong>Every 5 min</strong><span>dashboard reload</span></div>
      </div>
    </section>
    <section>
      <div class="section-label">Selected Universe</div>
      <div id="universe" class="grid"></div>
    </section>
    <div class="layout">
      <section>
        <div class="section-label">Prediction Snapshot</div>
        <div id="plain-summary" class="summary-strip"></div>
        <p class="plain-note">Read this as a decision assistant: alerts mean price is inside the model's low zone, not a guarantee. You place and exit trades manually.</p>
        <div class="actions"><button id="refresh">Refresh live predictions</button></div>
        <div id="analysis"></div>
      </section>
      <section>
        <div class="section-label">Signal Details</div>
        <div id="signal" class="signal"></div>
        <div class="actions">
          <button id="stock-refresh">Refresh selected stock</button>
          <button class="ai" id="ai-review">Review selected stock with AI</button>
        </div>
        <div id="stock-detail" class="details-box">Click a stock row to see details, reasons, and news status.</div>
        <div id="ai-review-output" class="review-box">AI review will appear here after you click the button.</div>
      </section>
    </div>
    <div class="layout">
      <section>
        <div class="section-label">Manual Execution Log</div>
        <div id="manual-status" class="signal"></div>
        <div class="actions"><button class="secondary" id="manual-trade">Record manual trade for selected alert</button></div>
        <pre id="trades"></pre>
      </section>
      <section>
        <div class="section-label">Email Alerts</div>
        <div id="email-status" class="signal"></div>
        <div class="actions"><button id="email-test">Send test email</button></div>
        <pre id="email-result"></pre>
      </section>
    </div>
    <div class="layout">
      <section>
        <div class="section-label">API Payload</div>
        <pre id="raw"></pre>
      </section>
    </div>
  </main>
  <script>
    async function loadUniverse() {
      const data = await fetch('/api/universe').then(r => r.json());
      document.getElementById('universe').innerHTML = Object.entries(data).map(([name, symbols]) => `
        <div class="universe-card">
          <h3>${name}</h3>
          ${symbols.map(symbol => `<span class="symbol">${symbol}</span>`).join('')}
        </div>
      `).join('');
    }
    async function loadAnalysis() {
      const data = await fetch('/api/analyze?t=' + Date.now()).then(r => r.json());
      window.latestAnalysis = data;
      document.getElementById('trade-date').textContent = `Trade date: ${data.trade_date} (${data.market_timezone})`;
      if (!Array.isArray(data.predictions) || data.predictions.length === 0) {
        document.getElementById('plain-summary').innerHTML = [
          ['Live Source', data.upstox_status || 'error', 'warn', data.upstox_error || data.note || 'Live market data is unavailable'],
          ['Alerts', 0, 'warn', 'No alerts are generated without live Upstox data'],
          ['Market', data.market_session?.status || 'unknown', data.market_session?.is_open ? 'good' : 'warn', data.market_session?.note || 'Market status unavailable'],
          ['Best Stock', '-', 'warn', 'Prediction disabled until live data is connected']
        ].map(([label, value, tone, text]) => `
          <div class="summary-card ${tone}">
            <div class="label">${label}</div>
            <div class="summary-number">${value}</div>
            <div class="summary-text">${text}</div>
          </div>
        `).join('');
        document.getElementById('analysis').innerHTML = `
          <div class="details-box">
            <strong>Unable to analyze live market data</strong><br>
            ${data.upstox_error || data.note || 'Upstox is not connected.'}
          </div>
        `;
        document.getElementById('signal').innerHTML = [
          ['Trade Date', data.trade_date],
          ['Mode', data.mode],
          ['Data Source', data.data_source],
          ['Upstox', data.upstox_status],
          ['Reason', data.upstox_error || data.note]
        ].map(([label, value]) => `<div class="metric"><div class="label">${label}</div><div class="value">${value || '-'}</div></div>`).join('');
        document.getElementById('stock-detail').textContent = data.note || 'Live Upstox data is required before stock details are available.';
        document.getElementById('raw').textContent = JSON.stringify(data, null, 2);
        window.selectedAlert = null;
        window.selectedSymbol = null;
        return;
      }
      const alertCount = data.predictions.filter(row => row.decision === 'alert').length;
      const waitCount = data.predictions.filter(row => row.decision === 'wait').length;
      const firstAlert = data.best_candidate || data.predictions.find(row => row.decision === 'alert') || data.predictions[0];
      document.getElementById('plain-summary').innerHTML = [
        ['Live Source', data.upstox_status, data.data_source === 'upstox_live_plus_daily_ohlc' ? 'good' : 'warn', 'Data feed used for this refresh'],
        ['Alerts', alertCount, alertCount > 0 ? 'good' : 'warn', 'Stocks inside the current low-zone gate'],
        ['Market', data.market_session.status, data.market_session.is_open ? 'good' : 'warn', data.market_session.note],
        ['Policy', data.alert_policy?.phase || 'unknown', data.alert_policy?.alerts_enabled ? 'good' : 'warn', data.alert_policy?.note || 'Alert policy unavailable']
      ].map(([label, value, tone, text]) => `
        <div class="summary-card ${tone}">
          <div class="label">${label}</div>
          <div class="summary-number">${value}</div>
          <div class="summary-text">${text}</div>
        </div>
      `).join('');
      document.getElementById('analysis').innerHTML = `
        <table>
          <thead>
            <tr>
              <th>Rank</th><th>Symbol</th><th>Source</th><th>LTP</th><th>Low Zone</th><th>Low Time</th><th>Entry</th><th>Confidence</th><th>Decision</th><th>Sell 1%</th><th>Sell 2%</th><th>Stop</th><th>Details</th>
            </tr>
          </thead>
          <tbody>
            ${data.predictions.map(row => `
              <tr data-symbol="${row.symbol}" class="${window.selectedSymbol === row.symbol ? 'selected-row' : ''}">
                <td>${row.rank}</td>
                <td><strong>${row.symbol}</strong></td>
                <td>${row.data_source}</td>
                <td>${Number(row.last_price).toFixed(2)}</td>
                <td>${row.predicted_low_zone[0]} - ${row.predicted_low_zone[1]}</td>
                <td>${row.predicted_low_time_window}</td>
                <td>${row.manual_entry_range[0]} - ${row.manual_entry_range[1]}</td>
                <td>${Math.round(row.confidence * 100)}%</td>
                <td class="${row.decision}">${row.decision}</td>
                <td>${row.target_1 ? Number(row.target_1).toFixed(2) : '-'}</td>
                <td>${row.target_2 ? Number(row.target_2).toFixed(2) : '-'}</td>
                <td>${row.stop_loss ? Number(row.stop_loss).toFixed(2) : '-'}</td>
                <td><button class="row-detail" data-symbol="${row.symbol}">Details</button></td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      `;
      window.selectedAlert = firstAlert;
      window.selectedSymbol = window.selectedSymbol || firstAlert.symbol;
      document.querySelectorAll('tr[data-symbol], button.row-detail').forEach(row => {
        row.addEventListener('click', async (event) => {
          event.stopPropagation();
          window.selectedSymbol = row.getAttribute('data-symbol');
          document.querySelectorAll('tr[data-symbol]').forEach(item => item.classList.remove('selected-row'));
          document.querySelector(`tr[data-symbol="${window.selectedSymbol}"]`)?.classList.add('selected-row');
          await loadStockDetail(window.selectedSymbol);
        });
      });
      document.getElementById('signal').innerHTML = [
        ['Trade Date', data.trade_date],
        ['Mode', data.mode],
        ['Data Source', data.data_source],
        ['Upstox', data.upstox_status],
        ['Alert Policy', data.alert_policy?.phase || '-'],
        ['Min Confidence', data.alert_policy?.min_confidence ? `${Math.round(data.alert_policy.min_confidence * 100)}%` : '-'],
        ['LLM Used', data.llm_used ? 'Yes' : 'No'],
        ['LLM Ready', data.llm_status.configured ? 'Yes' : 'No'],
        ['Symbol', firstAlert.symbol],
        ['Rank', firstAlert.rank],
        ['Decision', firstAlert.decision],
        ['Low Zone', `${firstAlert.predicted_low_zone[0]} - ${firstAlert.predicted_low_zone[1]}`],
        ['Low Time', firstAlert.predicted_low_time_window],
        ['Sell 1%', firstAlert.target_1 ? Number(firstAlert.target_1).toFixed(2) : '-'],
        ['Sell 2%', firstAlert.target_2 ? Number(firstAlert.target_2).toFixed(2) : '-'],
        ['Confidence', `${Math.round(firstAlert.confidence * 100)}%`]
      ].map(([label, value]) => `<div class="metric"><div class="label">${label}</div><div class="value">${value}</div></div>`).join('');
      document.getElementById('raw').textContent = JSON.stringify(data, null, 2);
      await loadStockDetail(window.selectedSymbol);
    }
    async function loadStockDetail(symbol) {
      if (!symbol) return;
      const detail = await fetch(`/api/stock?symbol=${encodeURIComponent(symbol)}&t=${Date.now()}`).then(r => r.json());
      if (detail.error) {
        document.getElementById('stock-detail').textContent = detail.error;
        return;
      }
      document.getElementById('stock-detail').innerHTML = `
        <div class="details-grid">
          ${[
            ['Symbol', detail.symbol],
            ['Rank', detail.rank],
            ['Decision', detail.decision],
            ['LTP', Number(detail.last_price).toFixed(2)],
            ['Low Time', detail.predicted_low_time_window],
            ['Stop', detail.stop_loss ? Number(detail.stop_loss).toFixed(2) : '-'],
            ['Target 1', detail.target_1 ? Number(detail.target_1).toFixed(2) : '-']
          ].map(([label, value]) => `<div class="mini"><div class="label">${label}</div><div class="value">${value}</div></div>`).join('')}
        </div>
        <strong>Manual suggestion</strong><br>${detail.suggestion}. Entry range: ${detail.manual_entry_range[0]} - ${detail.manual_entry_range[1]}; sell targets: ${Number(detail.target_1).toFixed(2)} / ${Number(detail.target_2).toFixed(2)}.
        <br><br>
        <strong>Reason</strong><br>${detail.reason}
        <br><br><strong>Positive factors</strong>
        <ul class="factor-list">${detail.positive_factors.map(item => `<li>${item}</li>`).join('')}</ul>
        <strong>Negative factors</strong>
        <ul class="factor-list">${detail.negative_factors.map(item => `<li>${item}</li>`).join('')}</ul>
        <strong>News sentiment</strong><br>${detail.news_sentiment.note}
        <br><span class="label">Source: ${detail.news_sentiment.source || 'not configured'} | Status: ${detail.news_sentiment.status}</span>
        <ul class="news-list">
          ${(detail.news_sentiment.headlines || []).map(item => `
            <li>
              <span class="sentiment ${item.sentiment}">${item.sentiment}</span>
              <a href="${item.link}" target="_blank" rel="noopener noreferrer">${item.title}</a>
            </li>
          `).join('') || '<li>No recent headlines returned.</li>'}
        </ul>
      `;
    }
    async function loadManualStatus() {
      const status = await fetch('/api/manual/status?t=' + Date.now()).then(r => r.json());
      document.getElementById('manual-status').innerHTML = [
        ['Trade Date', status.trade_date],
        ['Execution', status.execution],
        ['Platform', status.practice_platform],
        ['Trades', status.recorded_trade_count],
        ['Auto Orders', status.auto_orders_enabled ? 'Enabled' : 'Parked']
      ].map(([label, value]) => `<div class="metric"><div class="label">${label}</div><div class="value">${value}</div></div>`).join('');
    }
    async function loadTrades() {
      const data = await fetch('/api/manual/trades?t=' + Date.now()).then(r => r.json());
      document.getElementById('trades').textContent = JSON.stringify(data, null, 2);
    }
    async function loadUsage() {
      const usage = await fetch('/api/usage?t=' + Date.now()).then(r => r.json());
      document.getElementById('usage-total').textContent = Number(usage.total_tokens).toLocaleString('en-IN');
      document.getElementById('usage-meta').textContent = usage.llm_configured
        ? `${usage.llm_calls} calls | In ${usage.input_tokens} / Out ${usage.output_tokens}`
        : 'OPENAI_API_KEY not set';
    }
    async function loadEmailStatus() {
      const status = await fetch('/api/email/status?t=' + Date.now()).then(r => r.json());
      document.getElementById('email-status').innerHTML = [
        ['Configured', status.configured ? 'Yes' : 'No'],
        ['Host', status.host_configured ? 'Set' : 'Missing'],
        ['Port', status.port],
        ['User', status.username_configured ? 'Set' : 'Missing'],
        ['Recipient', status.recipient_configured ? 'Set' : 'Missing']
      ].map(([label, value]) => `<div class="metric"><div class="label">${label}</div><div class="value">${value}</div></div>`).join('');
      if (!status.configured) {
        document.getElementById('email-result').textContent = `Missing: ${status.missing.join(', ')}`;
      }
    }
    async function sendTestEmail() {
      document.getElementById('email-result').textContent = 'Sending test email...';
      const response = await fetch('/api/email/test', { method: 'POST' });
      const data = await response.json();
      document.getElementById('email-result').textContent = JSON.stringify(data, null, 2);
      await loadEmailStatus();
    }
    async function loadLatestAiReview() {
      const data = await fetch('/api/llm/review?t=' + Date.now()).then(r => r.json());
      if (data.review && data.review !== 'No AI review has been generated yet.') {
        document.getElementById('ai-review-output').textContent = data.review;
      }
    }
    async function loadAiReview() {
      const symbol = window.selectedSymbol || window.selectedAlert?.symbol || 'INFY';
      document.getElementById('ai-review-output').textContent = 'Reviewing current alert with OpenAI...';
      const response = await fetch(`/api/stock/review?symbol=${encodeURIComponent(symbol)}`, { method: 'POST' });
      const data = await response.json();
      document.getElementById('ai-review-output').textContent = data.review || data.error || 'No review returned.';
      await loadUsage();
      await loadAnalysis();
    }
    async function refreshSelectedStock() {
      const symbol = window.selectedSymbol || window.selectedAlert?.symbol || 'INFY';
      await loadAnalysis();
      await loadStockDetail(symbol);
    }
    async function recordManualTrade() {
      const symbol = window.selectedAlert?.symbol || 'ICICIBANK';
      const response = await fetch(`/api/manual/trades?symbol=${encodeURIComponent(symbol)}&quantity=1`, { method: 'POST' });
      const data = await response.json();
      document.getElementById('trades').textContent = JSON.stringify(data, null, 2);
      await loadManualStatus();
      await loadUsage();
    }
    document.getElementById('refresh').addEventListener('click', async () => {
      await loadAnalysis();
      await loadUsage();
    });
    document.getElementById('manual-trade').addEventListener('click', recordManualTrade);
    document.getElementById('ai-review').addEventListener('click', loadAiReview);
    document.getElementById('stock-refresh').addEventListener('click', refreshSelectedStock);
    document.getElementById('email-test').addEventListener('click', sendTestEmail);
    loadUniverse();
    loadAnalysis();
    loadManualStatus();
    loadTrades();
    loadUsage();
    loadLatestAiReview();
    loadEmailStatus();
  </script>
</body>
</html>"""


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Lowday Lab running at http://127.0.0.1:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
