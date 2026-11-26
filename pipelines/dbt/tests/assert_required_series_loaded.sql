-- E2: every series the build needs (SPY, the ETFs, the FRED factors, GPR, EPU) is in
-- the manifest and has values in staging. A partial download never gets this far, but
-- the warehouse checks it independently.
select r.series
from {{ ref('required_series') }} as r
left join {{ ref('dim_data_freshness') }} as f on f.series = r.series
where f.series is null or f.rows_loaded = 0
