create table if not exists public.daily_ohlc (
    symbol text not null,
    instrument_key text not null,
    trade_date date not null,
    day_open numeric not null,
    day_high numeric not null,
    day_low numeric not null,
    day_close numeric not null,
    day_volume bigint not null,
    open_interest bigint not null default 0,
    range_pct numeric not null,
    close_from_low_pct numeric not null,
    close_from_high_pct numeric not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (symbol, trade_date)
);

create index if not exists idx_daily_ohlc_trade_date
    on public.daily_ohlc (trade_date);

create index if not exists idx_daily_ohlc_instrument_key
    on public.daily_ohlc (instrument_key);
