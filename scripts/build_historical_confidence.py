from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lowday_lab.historical import (
    backtest_low_zone_confidence,
    load_symbol_instrument_map,
    read_candles_from_postgres,
    write_stats,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build historical confidence from 5-minute PostgreSQL candles.")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--table", default=os.environ.get("CANDLE_TABLE", "public.candles_5m"))
    parser.add_argument("--instrument-map", default="config/upstox_instruments.yaml")
    parser.add_argument("--output", default="data/model_artifacts/historical_confidence.json")
    parser.add_argument("--target-pct", type=float, default=1.0)
    parser.add_argument("--stop-loss-pct", type=float, default=0.6)
    parser.add_argument("--zone-width-pct", type=float, default=0.4)
    args = parser.parse_args()

    if not args.database_url:
        raise SystemExit("DATABASE_URL is required, or pass --database-url.")

    symbol_instruments = load_symbol_instrument_map(ROOT / args.instrument_map)
    candles = read_candles_from_postgres(
        args.database_url,
        table=args.table,
        symbol_instruments=symbol_instruments,
    )
    stats = backtest_low_zone_confidence(
        candles,
        target_pct=args.target_pct,
        stop_loss_pct=args.stop_loss_pct,
        zone_width_pct=args.zone_width_pct,
    )
    write_stats(stats, ROOT / args.output)
    print(f"Wrote {args.output} for {len(stats)} symbols")
    for item in stats:
        print(
            f"{item.symbol}: confidence={item.confidence:.1%}, "
            f"candidates={item.candidate_count}, target={item.target_hits}, "
            f"stop={item.stop_hits}, no_result={item.no_result}"
        )


if __name__ == "__main__":
    main()
