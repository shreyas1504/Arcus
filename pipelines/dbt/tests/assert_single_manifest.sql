-- One snapshot per load: every series row carries the same manifest SHA256.
select count(distinct manifest_sha256) as manifests
from {{ ref('stg_manifest') }}
having count(distinct manifest_sha256) <> 1
