-- t = 0 is the day -1 close itself: 0 wherever the factor had a level that day.
select event_id, factor, value
from {{ ref('fct_event_factor_paths') }}
where t = 0 and value is not null and value <> 0
