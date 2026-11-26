{{ config(indexes=[{'columns': ['factor', 'pos'], 'unique': true}, {'columns': ['pos']}]) }}

-- Factor levels on SPY's calendar, long form, with the date each value was observed.
-- ETFs (alignment = reindex): that ticker's own bar on the same date, else NULL. A fund
--   not yet listed (SOXX before 2001-07) stays NULL: nothing is back-filled (E7).
-- Brent and the 10-year yield (alignment = asof): the latest non-NULL print at most
--   stale_days calendar days old, else NULL: build_library._asof, pandas merge_asof
--   backward with tolerance STALE_DAYS (E6).
with calendar as (
    select * from {{ ref('int_spy_calendar') }}
),

definitions as (
    select * from {{ ref('factor_definitions') }}
),

reindexed as (
    select
        c.cal_date, c.pos, d.factor, d.ordinal, d.alignment, d.change,
        p.adj_close as level,
        case when p.adj_close is not null then p.price_date end as source_date
    from calendar as c
    cross join definitions as d
    left join {{ ref('stg_prices') }} as p
        on p.ticker = d.series and p.price_date = c.cal_date
    where d.alignment = 'reindex'
),

as_of as (
    select
        c.cal_date, c.pos, d.factor, d.ordinal, d.alignment, d.change,
        latest.value as level,
        latest.obs_date as source_date
    from calendar as c
    cross join definitions as d
    left join lateral (
        select v.obs_date, v.value
        from {{ ref('stg_factor_series') }} as v
        where v.series = d.series
          and v.field = d.field
          and v.value is not null
          and v.obs_date <= c.cal_date
          and v.obs_date >= c.cal_date - {{ var('stale_days') }}
        order by v.obs_date desc
        limit 1
    ) as latest on true
    where d.alignment = 'asof'
)

select * from reindexed
union all
select * from as_of
