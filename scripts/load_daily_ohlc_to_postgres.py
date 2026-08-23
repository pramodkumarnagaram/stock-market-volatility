from __future__ import annotations

import argparse
import os
from pathlib import Path

import pandas as pd
import psycopg


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Load daily OHLC CSV into PostgreSQL.")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--file", default="data/daily_ohlc/daily_ohlc.csv")
    parser.add_argument("--schema-sql", default="sql/create_daily_ohlc.sql")
    args = parser.parse_args()

    if not args.database_url:
        raise SystemExit("DATABASE_URL is required, or pass --database-url.")

    csv_path = ROOT / args.file
    if not csv_path.exists():
        raise SystemExit(f"Daily OHLC CSV does not exist: {csv_path}")

    frame = pd.read_csv(csv_path)
    required = {
        "symbol",
        "instrument_key",
        "trade_date",
        "day_open",
        "day_high",
        "day_low",
        "day_close",
        "day_volume",
        "open_interest",
        "range_pct",
        "close_from_low_pct",
        "close_from_high_pct",
    }
    missing = required - set(frame.columns)
    if missing:
        raise SystemExit(f"Missing CSV columns: {', '.join(sorted(missing))}")

    with psycopg.connect(args.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute((ROOT / args.schema_sql).read_text(encoding="utf-8"))
            columns = [
                "symbol",
                "instrument_key",
                "trade_date",
                "day_open",
                "day_high",
                "day_low",
                "day_close",
                "day_volume",
                "open_interest",
                "range_pct",
                "close_from_low_pct",
                "close_from_high_pct",
            ]
            rows = frame[columns].to_dict("records")
            cur.executemany(
                """
                insert into public.daily_ohlc (
                    symbol,
                    instrument_key,
                    trade_date,
                    day_open,
                    day_high,
                    day_low,
                    day_close,
                    day_volume,
                    open_interest,
                    range_pct,
                    close_from_low_pct,
                    close_from_high_pct,
                    updated_at
                )
                values (
                    %(symbol)s,
                    %(instrument_key)s,
                    %(trade_date)s,
                    %(day_open)s,
                    %(day_high)s,
                    %(day_low)s,
                    %(day_close)s,
                    %(day_volume)s,
                    %(open_interest)s,
                    %(range_pct)s,
                    %(close_from_low_pct)s,
                    %(close_from_high_pct)s,
                    now()
                )
                on conflict (symbol, trade_date) do update set
                    instrument_key = excluded.instrument_key,
                    day_open = excluded.day_open,
                    day_high = excluded.day_high,
                    day_low = excluded.day_low,
                    day_close = excluded.day_close,
                    day_volume = excluded.day_volume,
                    open_interest = excluded.open_interest,
                    range_pct = excluded.range_pct,
                    close_from_low_pct = excluded.close_from_low_pct,
                    close_from_high_pct = excluded.close_from_high_pct,
                    updated_at = now()
                """,
                rows,
            )
        conn.commit()
    print(f"Loaded {len(frame)} rows into public.daily_ohlc")


if __name__ == "__main__":
    main()
