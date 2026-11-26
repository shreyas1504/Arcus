"""The Airflow DAGs: importable, and the rebuild DAG runs pipelines.run.STEPS in order.

Without Airflow installed the structure is checked from the source; with it (the CI
airflow-dags job, PIPELINES_REQUIRE_AIRFLOW=1) the DagBag must import with no errors.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from pipelines.run import STEPS

DAGS = Path(__file__).resolve().parents[1] / "airflow" / "dags"


def _airflow():
    try:
        import airflow  # noqa: F401
        from airflow.models import DagBag
    except ImportError:
        if os.getenv("PIPELINES_REQUIRE_AIRFLOW") == "1":
            pytest.fail("Airflow required (PIPELINES_REQUIRE_AIRFLOW=1) but not installed")
        pytest.skip("Airflow not installed; the CI airflow-dags job runs this")
    return DagBag(dag_folder=str(DAGS), include_examples=False)


def test_dag_files_parse():
    for path in DAGS.glob("*.py"):
        ast.parse(path.read_text(), filename=str(path))


def test_dagbag_imports_without_errors():
    bag = _airflow()
    assert bag.import_errors == {}
    assert {"scenario_rebuild", "research_sec_rebuild"} <= set(bag.dag_ids)


def test_e13_rebuild_dag_is_a_straight_chain_of_the_pipeline_steps():
    dag = _airflow().dags["scenario_rebuild"]  # parsed DAG; get_dag() would query the metadata DB
    order = [*STEPS, "publish_decision"]
    assert [t.task_id for t in dag.topological_sort()] == order
    for upstream, downstream in zip(order, order[1:]):
        task = dag.get_task(downstream)
        assert task.upstream_task_ids == {upstream}
        assert task.trigger_rule == "all_success"  # a red step stops everything after it
    assert dag.max_active_runs == 1 and dag.catchup is False
    assert dag.params["source"] == "fixture"


def test_e14_airflow_never_publishes():
    tree = ast.parse((DAGS / "scenario_rebuild_dag.py").read_text())
    docstring = tree.body[0].value.value  # the raw module docstring literal
    # Every string literal in the code (the docstring may describe the workflow that does publish).
    code = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value != docstring]
    commands = " ".join(code)
    assert "PUBLISH=false python -m pipelines.publish decide" in commands
    for forbidden in ("gh release", "gh pr", "publish pin", "write_pin", "git push"):
        assert forbidden not in commands, forbidden


def test_research_dag_is_a_phase_2_placeholder():
    source = (DAGS / "research_sec_dag.py").read_text()
    assert "EmptyOperator" in source and "schedule=None" in source
