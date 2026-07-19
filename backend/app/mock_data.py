"""Synthetic, deterministic market and news features for local development only."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import random
from typing import Iterable


NIFTY_50 = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
    "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL",
    "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL",
    "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HEROMOTOCO",
    "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDUSINDBK", "INFY",
    "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI",
    "NESTLEIND", "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBIN",
    "SHRIRAMFIN", "SUNPHARMA", "TATACONSUM", "TATAMOTORS", "TATASTEEL",
    "TCS", "TECHM", "TITAN", "TRENT", "ULTRACEMCO", "WIPRO", "HINDUNILVR",
]

FEATURE_NAMES = [
    "return_5d", "volatility_20d", "relative_volume", "sentiment",
    "news_count", "event_severity", "india_vix_change",
]


@dataclass
class MarketDataset:
    x: list[list[float]]
    y: list[int]
    rows: list[dict]


def _seed(value: str) -> int:
    return int(hashlib.sha256(value.encode()).hexdigest()[:8], 16)


def _poisson(rng: random.Random, mean: float) -> int:
    threshold = math.exp(-mean)
    count, product = 0, 1.0
    while product > threshold:
        count += 1
        product *= rng.random()
    return count - 1


def _clip(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def generate_history(symbols: Iterable[str], days: int = 520) -> MarketDataset:
    """Create mock historical features and a synthetic next-session move label."""
    rows: list[dict] = []
    labels: list[int] = []
    features: list[list[float]] = []

    for symbol in symbols:
        rng = random.Random(_seed(symbol))
        for day in range(days):
            return_5d = rng.gauss(0, 0.035)
            volatility_20d = rng.uniform(0.008, 0.045)
            relative_volume = rng.lognormvariate(0, 0.40)
            sentiment = _clip(rng.gauss(0, 0.50), -1, 1)
            news_count = _poisson(rng, 1.1)
            event_severity = _clip(rng.betavariate(1.3, 5.5) + 0.10 * news_count, 0, 1)
            india_vix_change = rng.gauss(0, 0.035)

            # Synthetic truth for a learnable demo: positive news + positive momentum,
            # supported by abnormal volume and a material event, increase the chance
            # of a positive next-session move of at least 1%.
            logit = (
                -2.55
                + 15 * volatility_20d
                + 0.55 * (relative_volume - 1)
                + 0.90 * event_severity
                + 0.18 * news_count
                + 1.15 * sentiment
                + 4.0 * return_5d
                + 0.6 * india_vix_change
                + rng.gauss(0, 0.45)
            )
            probability = 1 / (1 + math.exp(-logit))
            positive_one_percent_move = int(rng.random() < probability)

            feature = [return_5d, volatility_20d, relative_volume, sentiment,
                       news_count, event_severity, india_vix_change]
            features.append(feature)
            labels.append(positive_one_percent_move)
            rows.append({"symbol": symbol, "day": day, **dict(zip(FEATURE_NAMES, feature))})

    return MarketDataset(features, labels, rows)


def latest_snapshot(symbols: Iterable[str]) -> list[dict]:
    """Generate today's mock snapshot consistently for each submitted symbol."""
    records = []
    for symbol in symbols:
        normalized = symbol.upper().strip()
        rng = random.Random(_seed(f"today-{normalized}"))
        feature = {
            "symbol": normalized,
            "return_5d": rng.gauss(0, 0.035),
            "volatility_20d": rng.uniform(0.008, 0.045),
            "relative_volume": rng.lognormvariate(0, 0.40),
            "sentiment": _clip(rng.gauss(0, 0.50), -1, 1),
            "news_count": _poisson(rng, 1.1),
            "event_severity": _clip(rng.betavariate(1.3, 5.5) + 0.10 * _poisson(rng, 1.1), 0, 1),
            "india_vix_change": rng.gauss(0, 0.035),
        }
        records.append(feature)
    return records
