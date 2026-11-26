-- How current each series is against the snapshot's end date, with the same per-series
-- limit scenario.data applied at download (yfinance 7 days, FRED 21, GPR/EPU 45).
-- A stale series fails the accepted_values test on is_stale and blocks publishing (E8).
with manifest as (
    select * from {{ ref('stg_manifest') }}
),

loaded as (
    select ticker as series, count(adj_close) as values_loaded, min(price_date) filter (where adj_close is not null) as first_loaded,
           max(price_date) filter (where adj_close is not null) as last_loaded
    from {{ ref('stg_prices') }}
    group by ticker
    union all
    select series, count(distinct obs_date) filter (where value is not null),
           min(obs_date) filter (where value is not null), max(obs_date) filter (where value is not null)
    from {{ ref('stg_factor_series') }}
    group by series
)

select
    m.series,
    m.source,
    m.first_date,
    m.last_date,
    m.snapshot_end,
    (m.snapshot_end - m.last_date) as lag_days,
    m.max_lag_days,
    (m.snapshot_end - m.last_date) > m.max_lag_days as is_stale,
    m.row_count as rows_in_manifest,
    coalesce(l.values_loaded, 0) as rows_loaded,
    l.first_loaded,
    l.last_loaded,
    m.is_fixture,
    m.manifest_sha256,
    m.loaded_at
from manifest as m
left join loaded as l on l.series = m.series
