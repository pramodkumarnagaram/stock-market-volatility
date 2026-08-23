from __future__ import annotations

from lowday_lab.models import LowPrediction, MarketSnapshot, Signal, SignalDecision


class LowZoneStrategy:
    """Turns a low-zone prediction into a paper-trading alert decision."""

    def __init__(self, min_confidence: float = 0.62, max_stop_loss_pct: float = 0.7):
        self.min_confidence = min_confidence
        self.max_stop_loss_pct = max_stop_loss_pct

    def evaluate(self, prediction: LowPrediction, snapshot: MarketSnapshot) -> Signal:
        if prediction.symbol != snapshot.symbol:
            return Signal(
                decision=SignalDecision.REJECT,
                symbol=snapshot.symbol,
                message="Prediction and market snapshot symbols do not match.",
            )

        if prediction.confidence < self.min_confidence:
            return Signal(
                decision=SignalDecision.WAIT,
                symbol=snapshot.symbol,
                message="Confidence is below the alert threshold.",
            )

        if prediction.stop_loss_pct > self.max_stop_loss_pct:
            return Signal(
                decision=SignalDecision.REJECT,
                symbol=snapshot.symbol,
                message="Initial stop loss is wider than the risk limit.",
            )

        if not prediction.predicted_low_min <= snapshot.last_price <= prediction.predicted_low_max:
            return Signal(
                decision=SignalDecision.WAIT,
                symbol=snapshot.symbol,
                message="Price has not entered the predicted low zone.",
            )

        entry = snapshot.last_price
        stop_loss = entry * (1 - prediction.stop_loss_pct / 100)
        target_1 = entry * (1 + prediction.target_pct / 100)
        target_2 = entry * (1 + prediction.stretch_target_pct / 100)

        return Signal(
            decision=SignalDecision.ALERT,
            symbol=snapshot.symbol,
            message=(
                f"{snapshot.symbol} entered low zone "
                f"{prediction.predicted_low_min:.2f}-{prediction.predicted_low_max:.2f}. "
                f"Paper entry {entry:.2f}, stop {stop_loss:.2f}, "
                f"targets {target_1:.2f}/{target_2:.2f}."
            ),
            entry_min=prediction.predicted_low_min,
            entry_max=prediction.predicted_low_max,
            stop_loss=stop_loss,
            target_1=target_1,
            target_2=target_2,
        )
