-- FRED, GPR and EPU prints on their own calendars. NULL = no print that day (FRED ".").
select series, field, date as obs_date, value, source_sha256
from {{ source('raw', 'raw_factor_series') }}
