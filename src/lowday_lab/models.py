from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class SignalDecision(StrEnum):
    ALERT = "alert"
    WAIT = "wait"
    REJECT = "reject"


@dataclass(frozen=True)
class LowPrediction:
    symbol: str
    predicted_low_min: float
    predicted_low_max: float
    target_pct: float
    stretch_target_pct: float
    stop_loss_pct: float
    confidence: float
    model_version: str
    generated_at: datetime
    reason: str


@dataclass(frozen=True)
class MarketSnapshot:
    symbol: str
    last_price: float
    day_open: float
    day_high: float
    day_low: float
    volume: int
    timestamp: datetime


@dataclass(frozen=True)
class Signal:
    decision: SignalDecision
    symbol: str
    message: str
    entry_min: float | None = None
    entry_max: float | None = None
    stop_loss: float | None = None
    target_1: float | None = None
    target_2: float | None = None
