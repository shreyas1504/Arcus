"""Contracts between the pipeline and the rest of the repo, and E16/E17.

- dbt's constants, seeds and accepted_values match the Python they mirror.
- The pipeline is additive: ci.yml, render.yaml and the API never depend on it (E16).
- The rebuild workflow can publish only behind PUBLISH and only through a PR (E14).
- The README documents the Render warming path vs the data-engineering path (E17).
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import yaml

from pipelines import config
from scenario import build_library, data
from scenario.enums import FACTOR_NAMES, FACTOR_OIL, FACTOR_RATES, RECOVERY_DAYS, Category, Nature, Onset, Split

ROOT = config.ROOT
DBT = config.DBT_DIR
WORKFLOWS = ROOT / ".github" / "workflows"


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _accepted(model: str, column: str) -> list:
    schema = _yaml(DBT / "models" / "schema.yml")
    (m,) = [m for m in schema["models"] if m["name"] == model]
    (c,) = [c for c in m["columns"] if c["name"] == column]
    (test,) = [t["accepted_values"] for t in c["data_tests"] if isinstance(t, dict) and "accepted_values" in t]
    return test["arguments"]["values"]


# --------------------------------------------------------------------------- dbt <-> Python


def test_dbt_vars_match_build_constants():
    project = _yaml(DBT / "dbt_project.yml")
    assert project["vars"]["stale_days"] == build_library.STALE_DAYS
    assert project["vars"]["recovery_days"] == RECOVERY_DAYS


def test_factor_seed_matches_factor_names_and_sources():
    rows = list(csv.DictReader((DBT / "seeds" / "factor_definitions.csv").open()))
    assert tuple(r["factor"] for r in sorted(rows, key=lambda r: int(r["ordinal"]))) == FACTOR_NAMES
    by = {r["factor"]: r for r in rows}
    assert by[FACTOR_RATES] == {"factor": FACTOR_RATES, "ordinal": "11", "series": "DGS10", "field": "DGS10",
                                "alignment": "asof", "change": "diff"}
    assert by[FACTOR_OIL]["series"] == "DCOILBRENTEU" and by[FACTOR_OIL]["alignment"] == "asof"
    assert all(by[n]["alignment"] == "reindex" and by[n]["series"] == n for n in build_library.ETF_NAMES)


def test_required_series_seed_is_every_downloaded_series():
    rows = list(csv.DictReader((DBT / "seeds" / "required_series.csv").open()))
    specs = data.specs(data.START, data.START.replace(year=2026))
    assert {(r["series"], r["source"]) for r in rows} == {(s.name, s.source) for s in specs}
    assert set(config.REQUIRED_PRICE_TICKERS) | set(config.REQUIRED_FACTOR_SERIES) == {s.name for s in specs}


def test_accepted_values_match_the_enums():
    assert _accepted("dim_events", "category") == [c.value for c in Category]
    assert _accepted("dim_events", "nature") == [n.value for n in Nature]
    assert _accepted("dim_events", "split") == [s.value for s in Split]
    assert _accepted("dim_events", "onset") == [o.value for o in Onset]


def test_dbt_project_has_the_required_kinds_of_tests():
    text = (DBT / "models" / "schema.yml").read_text() + (DBT / "models" / "sources.yml").read_text()
    for kind in ("unique", "not_null", "relationships", "accepted_values", "freshness"):
        assert kind in text, kind
    marts = {p.stem for p in (DBT / "models" / "marts").glob("*.sql")}
    assert {"dim_events", "fct_factor_returns", "fct_event_factor_paths", "dim_data_freshness"} <= marts


# --------------------------------------------------------------------------- E16


def test_e16_app_ci_does_not_depend_on_pipelines():
    ci = (WORKFLOWS / "ci.yml").read_text()
    assert "pipelines" not in ci and "dbt" not in ci and "airflow" not in ci.lower()
    local_ci = (ROOT / "scripts" / "local_ci.sh").read_text()
    assert "pipelines" not in local_ci


def test_e16_render_build_never_installs_or_runs_the_pipeline():
    render = (ROOT / "render.yaml").read_text()
    for word in ("pipelines", "dbt", "psycopg", "airflow", "postgres"):
        assert word not in render.lower(), word
    assert "python -m scenario.fetch_assets" in render  # the live path stays the pinned release
    serving = (ROOT / "backend" / "requirements-research.txt").read_text() + (ROOT / "requirements.txt").read_text()
    assert "dbt" not in serving and "psycopg" not in serving and "airflow" not in serving


def test_e16_no_app_code_imports_pipelines():
    offenders = []
    for folder in ("backend", "scenario", "research", "api"):
        for path in (ROOT / folder).rglob("*.py"):
            if re.search(r"^\s*(from|import)\s+pipelines\b", path.read_text(errors="ignore"), re.M):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_e16_pipelines_workflow_runs_on_every_push_and_deploys_nothing():
    wf = _yaml(WORKFLOWS / "pipelines.yml")
    triggers = wf[True]  # PyYAML reads the `on:` key as True
    assert triggers["push"]["branches"] == ["**"] and "pull_request" in triggers
    assert wf["permissions"] == {"contents": "read"}
    # Code only: comments may say "deploys nothing".
    text = "\n".join(l for l in (WORKFLOWS / "pipelines.yml").read_text().splitlines() if not l.lstrip().startswith("#"))
    for word in ("deploy-pages", "upload-pages-artifact", "gh release", "gh pr", "git push", "contents: write"):
        assert word not in text, word


# --------------------------------------------------------------------------- E14 in the workflow


def test_e14_rebuild_workflow_is_schedule_and_dispatch_only():
    wf = _yaml(WORKFLOWS / "scenario-assets-rebuild.yml")
    assert set(wf[True]) == {"schedule", "workflow_dispatch"}
    assert wf[True]["workflow_dispatch"]["inputs"]["publish"]["default"] is False
    assert wf["permissions"] == {"contents": "read"}


def test_e14_publishing_steps_only_run_behind_the_decision():
    wf = _yaml(WORKFLOWS / "scenario-assets-rebuild.yml")
    rebuild, publish = wf["jobs"]["rebuild"], wf["jobs"]["publish"]
    rebuild_text = yaml.safe_dump(rebuild)
    assert "gh release" not in rebuild_text and "gh pr" not in rebuild_text and "contents: write" not in rebuild_text
    assert publish["if"] == "needs.rebuild.outputs.publish == 'true'"
    assert publish["permissions"] == {"contents": "write", "pull-requests": "write"}
    text = "\n".join(l for l in (WORKFLOWS / "scenario-assets-rebuild.yml").read_text().splitlines()
                     if not l.lstrip().startswith("#"))
    assert "gh pr create --base main" in text
    for forbidden in ("gh pr merge", "--auto", "push --force", "push -f", "git push origin main", "git push origin HEAD:main"):
        assert forbidden not in text, forbidden
    decide = next(s for s in rebuild["steps"] if s.get("id") == "decide")
    assert "'false'" in decide["env"]["PUBLISH"]  # unset means false


# --------------------------------------------------------------------------- E17


def test_e17_readme_documents_render_warming_vs_the_pipeline():
    readme = (config.PIPELINES_DIR / "README.md").read_text()
    for phrase in ("keep-backend-warm", "python -m scenario.fetch_assets", "Render", "PUBLISH",
                   "docker compose -f pipelines/docker-compose.yml", "E1", "E17"):
        assert phrase in readme, phrase
    assert (WORKFLOWS / "keep-backend-warm.yml").exists()
