-- yfinance Adj Close (total return), one row per bar as downloaded.
select ticker, date as price_date, adj_close, source_sha256
from {{ source('raw', 'raw_prices') }}
