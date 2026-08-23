from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import date

import pandas as pd

from lowday_lab.models import MarketSnapshot


class MarketDataProvider(ABC):
    """Interface for Upstox, Zerodha, DhanHQ, or exchange-authorized data feeds."""

    @abstractmethod
    def latest_snapshots(self, symbols: Iterable[str]) -> dict[str, MarketSnapshot]:
        raise NotImplementedError

    @abstractmethod
    def historical_minutes(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        raise NotImplementedError


class BrokerExecutionProvider(ABC):
    """Execution remains separate from signal generation and is disabled in paper mode."""

    @abstractmethod
    def place_bracket_order(self, symbol: str, quantity: int, entry: float, stop: float, target: float) -> str:
        raise NotImplementedError
