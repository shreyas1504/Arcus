-- build_library refuses non-positive Brent prices; the warehouse refuses them first.
select date, value from {{ source('raw', 'raw_factor_series') }}
where series = 'DCOILBRENTEU' and value <= 0
