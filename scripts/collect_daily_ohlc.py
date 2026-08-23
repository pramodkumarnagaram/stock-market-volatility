from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sys
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lowday_lab.historical import load_symbol_instrument_map


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect daily OHLC high/low data from Upstox.")
    parser.add_argument("--access-token", default=os.environ.get("UPSTOX_ACCESS_TOKEN"))
    parser.add_argument("--instrument-map", default="config/upstox_instruments.yaml")
    parser.add_argument("--from-date", default=(date.today() - timedelta(days=365)).isoformat())
    parser.add_argument("--to-date", default=date.today().isoformat())
    parser.add_argument("--output", default="data/daily_ohlc/daily_ohlc.csv")
    args = parser.parse_args()

    if not args.access_token:
        raise SystemExit("UPSTOX_ACCESS_TOKEN is required, or pass --access-token.")

    symbol_instruments = load_symbol_instrument_map(ROOT / args.instrument_map)
    frames = []
    for symbol, instrument_key in symbol_instruments.items():
        candles = fetch_daily_candles(
            access_token=args.access_token,
            instrument_key=instrument_key,
            from_date=args.from_date,
            to_date=args.to_date,
        )
        if candles.empty:
            print(f"{symbol}: no rows returned")
            continue
        candles.insert(0, "symbol", symbol)
        candles.insert(1, "instrument_key", instrument_key)
        frames.append(candles)
        print(f"{symbol}: {len(candles)} daily rows")

    if not frames:
        raise SystemExit("No daily candles were returned.")

    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    frame = pd.concat(frames, ignore_index=True).sort_values(["symbol", "trade_date"])
    frame.to_csv(output, index=False)
    print(f"Wrote {output}")


def fetch_daily_candles(access_token: str, instrument_key: str, from_date: str, to_date: str) -> pd.DataFrame:
    encoded_key = quote(instrument_key, safe="")
    url = f"https://api.upstox.com/v3/historical-candle/{encoded_key}/days/1/{to_date}/{from_date}"
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "lowday-lab/0.1 (+daily-ohlc-collector)",
        },
        method="GET",
    )
    with urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if payload.get("status") != "success":
        raise RuntimeError(f"Upstox request failed for {instrument_key}: {payload}")

    rows = payload.get("data", {}).get("candles", [])
    frame = pd.DataFrame(rows, columns=["trade_date", "day_open", "day_high", "day_low", "day_close", "day_volume", "open_interest"])
    if frame.empty:
        return frame
    frame["trade_date"] = pd.to_datetime(frame["trade_date"]).dt.date
    numeric_columns = ["day_open", "day_high", "day_low", "day_close", "day_volume", "open_interest"]
    for column in numeric_columns:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["range_pct"] = ((frame["day_high"] - frame["day_low"]) / frame["day_open"] * 100).round(4)
    frame["close_from_low_pct"] = ((frame["day_close"] - frame["day_low"]) / frame["day_low"] * 100).round(4)
    frame["close_from_high_pct"] = ((frame["day_close"] - frame["day_high"]) / frame["day_high"] * 100).round(4)
    return frame


if __name__ == "__main__":
    main()
