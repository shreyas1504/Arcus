select
    series, source, file, sha256, row_count, first_date, last_date, max_lag_days,
    snapshot_start, snapshot_end, downloaded_at, is_fixture, manifest_sha256, loaded_at
from {{ source('raw', 'raw_manifest') }}
