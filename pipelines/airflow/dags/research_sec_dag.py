"""Arcus Research SEC corpus rebuild (phase 2, not wired yet).

Planned in the same layout as scenario_rebuild: research/ingest.py (SEC EDGAR) ->
raw_filings in Postgres -> dbt tests -> chunk + embed -> pack with
`python -m research.fetch_assets --pack` -> the same gated publish.

Edge cases this phase must cover with tests before it is wired: E18 a missing
SEC_USER_AGENT fails fast, E19 a foreign 20-F filer is skipped and reported, E20 an
incomplete research pack is refused.

Until then every task is a placeholder, the DAG has no schedule, and nothing runs.
"""

from __future__ import annotations

from datetime import datetime

from airflow import DAG
from airflow.operators.empty import EmptyOperator

PLANNED = ("check_sec_user_agent", "ingest_filings", "load_staging", "dbt_build", "chunk_and_embed", "pack", "publish_decision")

with DAG(
    dag_id="research_sec_rebuild",
    description="Phase 2 placeholder: Arcus Research SEC corpus rebuild",
    doc_md=__doc__,
    start_date=datetime(2026, 11, 1),
    schedule=None,
    catchup=False,
    tags=["research", "phase-2"],
) as dag:
    previous = None
    for name in PLANNED:
        task = EmptyOperator(task_id=name)
        if previous is not None:
            previous >> task
        previous = task
