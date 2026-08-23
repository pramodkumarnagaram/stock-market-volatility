from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import pandas as pd
import yaml

from lowday_lab.models import MarketSnapshot
from lowday_lab.providers import MarketDataProvider

JsonTransport = Callable[[str, dict[str, str], dict[str, str] | None], dict[str, Any]]


class UpstoxError(RuntimeError):
    pass


class MissingInstrumentKeyError(KeyError):
    pass


def load_upstox_instruments(path: str | Path) -> dict[str, str]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    symbols = raw.get("symbols", {})
    return {str(symbol).upper(): str(key) for symbol, key in symbols.items()}


def urllib_json_transport(url: str, headers: dict[str, str], params: dict[str, str] | None = None) -> dict[str, Any]:
    if params:
        url = f"{url}?{urlencode(params)}"
    request = Request(url, headers=headers, method="GET")
    with urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


class UpstoxMarketDataProvider(MarketDataProvider):
    base_url = "https://api.upstox.com"

    def __init__(
        self,
        access_token: str,
        instrument_keys: dict[str, str],
        transport: JsonTransport = urllib_json_transport,
    ):
        self.access_token = access_token
        self.instrument_keys = {symbol.upper(): key for symbol, key in instrument_keys.items()}
        self.transport = transport

    def latest_snapshots(self, symbols: Iterable[str]) -> dict[str, MarketSnapshot]:
        requested_symbols = [symbol.upper() for symbol in symbols]
        keys = [self._instrument_key(symbol) for symbol in requested_symbols]
        payload = self._get_json(
            "/v3/market-quote/ohlc",
            params={
                "instrument_key": ",".join(keys),
                "interval": "1d",
            },
        )
        data = self._expect_success(payload)
        snapshots: dict[str, MarketSnapshot] = {}
        for symbol, instrument_key in zip(requested_symbols, keys, strict=True):
            quote_data = self._find_quote_payload(data, instrument_key)
            snapshots[symbol] = self._to_snapshot(symbol, quote_data)
        return snapshots

    def historical_minutes(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        instrument_key = self._instrument_key(symbol.upper())
        encoded_key = quote(instrument_key, safe="")
        payload = self._get_json(
            f"/v3/historical-candle/{encoded_key}/minutes/1/{end.isoformat()}/{start.isoformat()}"
        )
        data = self._expect_success(payload)
        candles = data.get("candles", [])
        frame = pd.DataFrame(
            candles,
            columns=["timestamp", "open", "high", "low", "close", "volume", "open_interest"],
        )
        if frame.empty:
            return frame
        frame["timestamp"] = pd.to_datetime(frame["timestamp"])
        frame["symbol"] = symbol.upper()
        return frame.sort_values("timestamp").reset_index(drop=True)

    def _get_json(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        return self.transport(
            f"{self.base_url}{path}",
            {
                "Accept": "application/json",
                "Authorization": f"Bearer {self.access_token}",
            },
            params,
        )

    def _instrument_key(self, symbol: str) -> str:
        try:
            return self.instrument_keys[symbol]
        except KeyError as exc:
            raise MissingInstrumentKeyError(f"Missing Upstox instrument_key for {symbol}") from exc

    @staticmethod
    def _expect_success(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("status") != "success":
            raise UpstoxError(f"Upstox request failed: {payload}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise UpstoxError(f"Upstox response has no data object: {payload}")
        return data

    @staticmethod
    def _find_quote_payload(data: dict[str, Any], instrument_key: str) -> dict[str, Any]:
        if instrument_key in data:
            return data[instrument_key]
        for quote_data in data.values():
            if quote_data.get("instrument_token") == instrument_key:
                return quote_data
        raise UpstoxError(f"Upstox response did not include {instrument_key}")

    @staticmethod
    def _to_snapshot(symbol: str, quote_data: dict[str, Any]) -> MarketSnapshot:
        ohlc = quote_data.get("live_ohlc") or quote_data.get("ohlc") or {}
        timestamp = ohlc.get("ts") or quote_data.get("timestamp") or quote_data.get("last_trade_time")
        return MarketSnapshot(
            symbol=symbol,
            last_price=float(quote_data["last_price"]),
            day_open=float(ohlc["open"]),
            day_high=float(ohlc["high"]),
            day_low=float(ohlc["low"]),
            volume=int(ohlc.get("volume") or quote_data.get("volume") or 0),
            timestamp=_parse_timestamp(timestamp),
        )


def _parse_timestamp(value: Any) -> datetime:
    if value is None:
        return datetime.now()
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds)
    text = str(value)
    if text.isdigit():
        return _parse_timestamp(int(text))
    return datetime.fromisoformat(text.replace("Z", "+00:00"))
