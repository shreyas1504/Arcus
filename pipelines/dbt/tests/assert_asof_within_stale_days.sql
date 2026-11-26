-- E6: an as-of value (Brent, the 10-year) must come from a print on or before the date
-- and at most stale_days calendar days old. Older than that is NULL, never carried.
select factor, cal_date, source_date
from {{ ref('int_factor_levels') }}
where alignment = 'asof'
  and level is not null
  and (source_date > cal_date or cal_date - source_date > {{ var('stale_days') }})
