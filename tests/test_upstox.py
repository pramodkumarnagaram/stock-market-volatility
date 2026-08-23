from datetime import date

from lowday_lab.upstox import MissingInstrumentKeyError, UpstoxMarketDataProvider


def test_latest_snapshots_maps_upstox_ohlc_response():
    def transport(url, headers, params):
        assert url.endswith("/v3/market-quote/ohlc")
        assert headers["Authorization"] == "Bearer token"
        assert params["instrument_key"] == "NSE_EQ|INE009A01021"
        return {
            "status": "success",
            "data": {
                "NSE_EQ|INE009A01021": {
                    "last_price": 1121.5,
                    "instrument_token": "NSE_EQ|INE009A01021",
                    "live_ohlc": {
                        "open": 1130,
                        "high": 1134,
                        "low": 1118,
                        "close": 1121.5,
                        "volume": 123456,
                        "ts": "2026-08-22T10:15:00+05:30",
                    },
                }
            },
        }

    provider = UpstoxMarketDataProvider(
        access_token="token",
        instrument_keys={"INFY": "NSE_EQ|INE009A01021"},
        transport=transport,
    )

    snapshot = provider.latest_snapshots(["INFY"])["INFY"]

    assert snapshot.last_price == 1121.5
    assert snapshot.day_low == 1118
    assert snapshot.volume == 123456


def test_historical_minutes_maps_candle_response():
    def transport(url, headers, params):
        assert "/v3/historical-candle/NSE_EQ%7CINE009A01021/minutes/1/2026-08-22/2026-08-21" in url
        assert params is None
        return {
            "status": "success",
            "data": {
                "candles": [
                    ["2026-08-22T09:16:00+05:30", 1130, 1132, 1128, 1129, 1000, 0],
                    ["2026-08-22T09:15:00+05:30", 1128, 1131, 1127, 1130, 900, 0],
                ]
            },
        }

    provider = UpstoxMarketDataProvider(
        access_token="token",
        instrument_keys={"INFY": "NSE_EQ|INE009A01021"},
        transport=transport,
    )

    frame = provider.historical_minutes("INFY", date(2026, 8, 21), date(2026, 8, 22))

    assert list(frame["open"]) == [1128, 1130]
    assert list(frame["symbol"].unique()) == ["INFY"]


def test_missing_instrument_key_is_clear():
    provider = UpstoxMarketDataProvider(access_token="token", instrument_keys={})

    try:
        provider.latest_snapshots(["INFY"])
    except MissingInstrumentKeyError as exc:
        assert "INFY" in str(exc)
    else:
        raise AssertionError("expected MissingInstrumentKeyError")
