-- E6/E7: an ETF level must be that ETF's own bar on that exact date. No forward fill
-- across a holiday, no back-fill before the fund listed.
select l.factor, l.cal_date
from {{ ref('int_factor_levels') }} as l
left join {{ ref('stg_prices') }} as p
    on p.ticker = l.factor and p.price_date = l.cal_date and p.adj_close is not null
where l.alignment = 'reindex'
  and l.level is not null
  and (p.ticker is null or p.adj_close <> l.level)
