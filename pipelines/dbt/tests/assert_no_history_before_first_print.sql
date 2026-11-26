-- E7: missing early history stays NULL (SOXX before 2001-07-13). Nothing interpolated.
with first_bar as (
    select ticker, min(price_date) as first_date
    from {{ ref('stg_prices') }}
    where adj_close is not null
    group by ticker
)
select r.factor, r.cal_date
from {{ ref('fct_factor_returns') }} as r
join first_bar as f on f.ticker = r.factor
where r.daily_return is not null and r.cal_date <= f.first_date
