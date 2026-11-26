"""Scenario Lab rebuild: download -> checksum -> staging -> dbt -> build_library -> pack.

One BashOperator per step of pipelines.run.STEPS, each running
`python -m pipelines.run step <name>`: exactly what GitHub Actions and a laptop run.
Airflow adds scheduling, retries, timeouts and the UI; it holds no pipeline logic.

Params (Trigger DAG w/ config):
    {"source": "fixture"}   offline synthetic snapshot, about 15 s (the default, for demos)
    {"source": "live"}      real download from Yahoo/FRED/GPR/EPU, ONNX embedder

Every task uses the default trigger rule (all_success): a failed dbt test leaves
build_library, pack and the publish decision un-run (E13). Airflow never publishes; the
last task only prints the decision. Releases and pin PRs are made by the GitHub Actions
workflow .github/workflows/scenario-assets-rebuild.yml, behind PUBLISH=true.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.models.param import Param
from airflow.operators.bash import BashOperator

from pipelines.run import STEPS

# Retries are per step: downloads get retried by Airflow too (on top of scenario.data's
# own per-request retries, E5); a failed data test is deterministic and is not retried.
RETRIES = {"acquire": 2}
TIMEOUT_MINUTES = {"acquire": 30, "build_library": 20, "compare": 10}

with DAG(
    dag_id="scenario_rebuild",
    description="Rebuild the Scenario Lab event library behind dbt data tests",
    doc_md=__doc__,
    start_date=datetime(2026, 11, 1),
    schedule="@weekly",
    catchup=False,
    max_active_runs=1,
    params={"source": Param("fixture", enum=["fixture", "live"])},
    default_args={"owner": "arcus", "retries": 0, "retry_delay": timedelta(minutes=2)},
    tags=["scenario-lab", "dbt", "postgres"],
) as dag:
    previous = None
    for name in STEPS:
        source = " --source {{ params.source }}" if name == "acquire" else ""
        task = BashOperator(
            task_id=name,
            bash_command=f"cd \"$ARCUS_ROOT\" && python -m pipelines.run step {name}{source}",
            retries=RETRIES.get(name, 0),
            execution_timeout=timedelta(minutes=TIMEOUT_MINUTES.get(name, 10)),
        )
        if previous is not None:
            previous >> task
        previous = task

    decision = BashOperator(
        task_id="publish_decision",
        bash_command='cd "$ARCUS_ROOT" && PUBLISH=false python -m pipelines.publish decide',
    )
    previous >> decision
