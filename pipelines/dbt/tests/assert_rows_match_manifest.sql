-- E3: staging holds what the manifest recorded at download time. Prices: every bar.
-- Other sources: the newest print matches and nothing beyond the manifest's count.
select series, source, rows_in_manifest, rows_loaded, last_date, last_loaded
from {{ ref('dim_data_freshness') }}
where (source = 'yfinance' and (rows_loaded <> rows_in_manifest or first_loaded <> first_date or last_loaded <> last_date))
   or (source <> 'yfinance' and (rows_loaded > rows_in_manifest or last_loaded <> last_date))
