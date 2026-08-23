from __future__ import annotations

import argparse
import os

import psycopg


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect a PostgreSQL candle table.")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--table", default=os.environ.get("CANDLE_TABLE", "public.candles_5m"))
    args = parser.parse_args()

    if not args.database_url:
        raise SystemExit("DATABASE_URL is required, or pass --database-url.")

    schema, table = split_table_name(args.table)
    with psycopg.connect(args.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                select column_name, data_type, is_nullable
                from information_schema.columns
                where table_schema = %s and table_name = %s
                order by ordinal_position
                """,
                (schema, table),
            )
            print("COLUMNS")
            for row in cur.fetchall():
                print(row)

            cur.execute(f"select count(*) from {schema}.{table}")
            print("COUNT", cur.fetchone()[0])

            cur.execute(f"select min(timestamp), max(timestamp) from {schema}.{table}")
            print("RANGE", cur.fetchone())

            cur.execute(
                f"""
                select symbol, count(*), min(timestamp), max(timestamp)
                from {schema}.{table}
                group by symbol
                order by symbol
                limit 50
                """
            )
            print("SYMBOLS")
            for row in cur.fetchall():
                print(row)

            cur.execute(f"select * from {schema}.{table} limit 5")
            print("SAMPLE_COLUMNS", [desc.name for desc in cur.description])
            for row in cur.fetchall():
                print(row)


def split_table_name(value: str) -> tuple[str, str]:
    if "." in value:
        schema, table = value.split(".", 1)
        return schema, table
    return "public", value


if __name__ == "__main__":
    main()
