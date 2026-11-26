{{ config(indexes=[{'columns': ['factor', 'pos'], 'unique': true}]) }}

-- Daily factor returns: the rows of factor_history.npz. Simple returns, except DGS10_CHG,
-- the change in percentage points. NULL when either day is NULL (pct_change(fill_method=None)).
-- The first calendar day has no return and is left out (build_library: returns.iloc[1:]).
with levels as (
    select
        cal_date, pos, factor, ordinal, change, level, source_date,
        lag(level) over (partition by factor order by pos) as previous
    from {{ ref('int_factor_levels') }}
)

select
    cal_date,
    pos,
    factor,
    ordinal,
    case when change = 'diff' then level - previous else level / previous - 1 end as daily_return,
    source_date,
    cal_date - source_date as source_age_days
from levels
where pos >= 1
