-- One row per curated event, placed on SPY's calendar.
-- day0_pos NULL means the event date is not an SPY trading day; build_library refuses
-- that too, and the not_null test below stops the run before it gets there.
with events as (
    select * from {{ ref('stg_events') }}
),

calendar as (
    select * from {{ ref('int_spy_calendar') }}
),

placed as (
    select
        e.*,
        c.pos as day0_pos,
        c.pos - 1 as start_pos
    from events as e
    left join calendar as c on c.cal_date = e.event_date
)

select
    p.event_id, p.event_date, p.name, p.category, p.nature, p.split, p.onset, p.sectors,
    p.verified_by, p.source_file, p.line_no, p.day0_pos, p.start_pos,
    prev.cal_date as day_minus1_date,
    -- SOXX not yet listed on day -1: XLK stands in for semiconductors (build_library flag).
    (soxx.level is null) as semis_proxy
from placed as p
left join calendar as prev on prev.pos = p.start_pos
left join {{ ref('int_factor_levels') }} as soxx
    on soxx.factor = 'SOXX' and soxx.pos = p.start_pos
