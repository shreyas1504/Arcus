-- The trading calendar is SPY's own bar dates (scenario/ASSETS.md). pos is the row index
-- build_library uses; no weekend, holiday or other date is ever added (E6).
select
    price_date as cal_date,
    (row_number() over (order by price_date) - 1)::integer as pos
from {{ ref('stg_prices') }}
where ticker = 'SPY' and adj_close is not null
