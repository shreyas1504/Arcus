{{ config(indexes=[{'columns': ['event_id', 'factor', 't'], 'unique': true}]) }}

-- Cumulative factor paths per event: library.npz["factor_paths"] in long form.
-- t = 0 is the close on day -1 (value 0), t = k the k-th trading day from day 0, up to
-- recovery_days. Days not yet observed have no row (the library stores NaN there).
-- build_library.event_paths: level / base - 1, or level - base for DGS10_CHG.
with events as (
    select event_id, start_pos from {{ ref('dim_events') }} where start_pos >= 0
),

levels as (
    select * from {{ ref('int_factor_levels') }}
)

select
    e.event_id,
    l.factor,
    l.ordinal,
    (l.pos - e.start_pos) as t,
    l.cal_date,
    case when l.change = 'diff' then l.level - base.level else l.level / base.level - 1 end as value
from events as e
join levels as base on base.pos = e.start_pos
join levels as l
    on l.factor = base.factor
   and l.pos between e.start_pos and e.start_pos + {{ var('recovery_days') }}
