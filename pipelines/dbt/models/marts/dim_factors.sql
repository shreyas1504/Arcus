-- The 13 factors in FACTOR_NAMES order (scenario/enums.py) and where each comes from.
select factor, ordinal, series, field, alignment, change
from {{ ref('factor_definitions') }}
