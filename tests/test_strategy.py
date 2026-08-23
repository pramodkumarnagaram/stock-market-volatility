from datetime import datetime

from lowday_lab.models import LowPrediction, MarketSnapshot, SignalDecision
from lowday_lab.strategy import LowZoneStrategy


def prediction(**overrides):
    data = {
        "symbol": "INFY",
        "predicted_low_min": 1110.0,
        "predicted_low_max": 1120.0,
        "target_pct": 1.0,
        "stretch_target_pct": 2.0,
        "stop_loss_pct": 0.6,
        "confidence": 0.7,
        "model_version": "baseline-test",
        "generated_at": datetime(2026, 8, 22, 9, 45),
        "reason": "test",
    }
    data.update(overrides)
    return LowPrediction(**data)


def snapshot(**overrides):
    data = {
        "symbol": "INFY",
        "last_price": 1115.0,
        "day_open": 1130.0,
        "day_high": 1135.0,
        "day_low": 1114.0,
        "volume": 1000000,
        "timestamp": datetime(2026, 8, 22, 10, 15),
    }
    data.update(overrides)
    return MarketSnapshot(**data)


def test_alert_when_price_enters_low_zone():
    signal = LowZoneStrategy().evaluate(prediction(), snapshot())

    assert signal.decision == SignalDecision.ALERT
    assert signal.stop_loss == 1108.31
    assert signal.target_1 == 1126.15


def test_wait_when_confidence_is_low():
    signal = LowZoneStrategy().evaluate(prediction(confidence=0.4), snapshot())

    assert signal.decision == SignalDecision.WAIT


def test_reject_when_stop_is_too_wide():
    signal = LowZoneStrategy().evaluate(prediction(stop_loss_pct=1.5), snapshot())

    assert signal.decision == SignalDecision.REJECT
