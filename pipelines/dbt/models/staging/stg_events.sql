-- The curated events exactly as committed. Duplicates are kept so dim_events' unique test sees them (E9).
select
    event_id, event_date, name, category, nature, split, onset, sectors, verified_by,
    source_file, line_no
from {{ source('raw', 'raw_events') }}
