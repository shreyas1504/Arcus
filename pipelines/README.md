# Arcus data pipelines

[![Pipelines](https://github.com/shreyas1504/Arcus/actions/workflows/pipelines.yml/badge.svg)](https://github.com/shreyas1504/Arcus/actions/workflows/pipelines.yml)

A data pipeline that rebuilds the **Scenario Lab** event library from fresh market data.
Every step is gated by tests. The live app only picks up a new build after a person
reviews and merges a pull request.

**Stack:** Postgres 16 (the warehouse), dbt (models and data tests), Airflow 2.10
(orchestration, run locally in Docker), GitHub Actions (CI on every push, plus a weekly
gated rebuild).

## Two separate paths: live serving and rebuilding

```
LIVE PATH (unchanged by this folder)                 PIPELINE PATH (this folder, never on Render)
------------------------------------                 ------------------------------------------
Render build:                                        weekly schedule / manual dispatch / Airflow
  pip install -r backend/requirements-research.txt     acquire  -> verify -> events_gate -> load (Postgres)
  python -m research.fetch_assets                      -> dbt build (marts + tests) -> dbt source freshness
  python -m scenario.fetch_assets   <- pinned URL      -> build_library -> parity -> calibration_gate
                                       + SHA256        -> pack -> compare with the live release
Render start: uvicorn backend.main:app                 -> publish decision
keep-backend-warm.yml pings /health so the free          PUBLISH=false: Actions artifact only
  instance stays awake (it only keeps a server           PUBLISH=true:  GitHub release vN + pin PR
  running; it never rebuilds data)                       -> a person merges -> next Render deploy
```

- **The live app never calls Postgres, dbt or Airflow.** Render installs only
  `backend/requirements-research.txt` and downloads one SHA256-pinned archive with
  `python -m scenario.fetch_assets`. `test_contracts.py` checks this.
- **`keep-backend-warm.yml` isn't part of this pipeline.** It pings the Render free
  instance so it doesn't sleep. It doesn't touch data. The pipeline produces the
  *archive* that Render downloads at its next deploy.
- **Nothing goes live without a human merge.** A rebuild at most creates the release
  `scenario-assets-vN` and opens a PR that changes `ASSET_URL`/`ASSET_SHA256` in
  `scenario/fetch_assets.py`. Until that PR is merged, Render keeps serving the old pin.

## Layout

```
pipelines/
  docker-compose.yml              Postgres 16 + Airflow 2.10 (LocalExecutor)
  airflow/Dockerfile              Airflow image; dbt in its own virtualenv
  airflow/dags/scenario_rebuild_dag.py   one task per pipeline step
  airflow/dags/research_sec_dag.py       placeholder only (empty tasks); SEC is not on Airflow yet
  run.py                          the steps (Airflow, Actions and a laptop all run these)
  loaders/download.py             scenario.data download -> per-series report (E2, E5)
  loaders/verify.py               SHA256 + coverage check vs manifest.json (E1, E3)
  loaders/staging.py              raw_* tables in Postgres, one transaction (E4)
  dbt/                            staging -> intermediate -> marts, with data tests
  parity.py                       SQL marts must equal build_library's arrays exactly
  publish.py                      publish decision + pin rewrite
  fixtures.py                     synthetic snapshot for tests, CI and offline demos
  tests/                          pytest, one or more test per edge case
```

The pipeline doesn't rewrite the Scenario Lab engine. It runs `scenario.data`
(download), `python -m scenario.build_library` (embeddings and paths) and
`python -m scenario.fetch_assets --pack` as they are. dbt checks the data and
recomputes it independently in SQL. It doesn't replace the Python.

## Data model (Postgres)

| Layer | Table | Grain | Notes |
|---|---|---|---|
| raw | `raw_manifest` | series | file, source, sha256, rows, first/last date, snapshot end, is_fixture |
| raw | `raw_prices` | ticker × date | yfinance Adj Close + `source_sha256` |
| raw | `raw_factor_series` | series × field × date | FRED, GPR, EPU; FRED `"."` stays NULL |
| raw | `raw_events` | file × line | `scenario/events/*.jsonl` as committed; no unique key on purpose (E9) |
| intermediate | `int_spy_calendar` | trading day | SPY's own bar dates, `pos` = row index |
| intermediate | `int_factor_levels` | factor × day | ETFs: same-day bar only. Brent/10y: as-of print at most 5 days old |
| marts | `dim_factors` | factor | 13 factors in `FACTOR_NAMES` order (seed) |
| marts | `dim_events` | event | calendar position, day −1 date, `semis_proxy` |
| marts | `fct_factor_returns` | factor × day | = `factor_history.npz` |
| marts | `fct_event_factor_paths` | event × factor × t | t = 0..504, = `library.npz["factor_paths"]` |
| marts | `dim_data_freshness` | series | lag against the snapshot end and its limit; `is_stale` must be false |

dbt tests: `unique`, `not_null`, `relationships`, `accepted_values` (they match
`scenario/enums.py`, checked by `test_contracts.py`), range and combination tests, 10
custom SQL tests, and `dbt source freshness` on the snapshot end date.

## Gates, in order

| Step | Fails when |
|---|---|
| acquire | any series fails after retries (all 17 are required) |
| verify | a missing or wrong SHA256, an empty or truncated file, a series missing from the manifest |
| events_gate | `backend/tests/test_scenario_events.py` fails (the existing curated-event checks) |
| load | Postgres refuses the rows (the whole load is rolled back) |
| dbt_build | any model or data test fails (`--fail-fast`) |
| dbt_freshness | the snapshot end date is more than 8 days old |
| build_library | `scenario.build_library` raises (event not on a trading day, size budget, …) |
| parity | any value from SQL ≠ the library array (float32, NULL = NaN) |
| calibration_gate | the holdout events differ from the ones `calibration.json` was measured on |
| pack | a member is missing (`fetch_assets.pack` refuses) |
| compare | the pinned live release can't be downloaded or checked |

The publish decision also refuses fixture snapshots, the stub embedder, and rebuilds
whose members are byte-identical to the live release.

## Edge cases

Each ID has at least one test named `test_eNN_…`. `test_edge_case_coverage.py` fails if
one goes missing.

| ID | Case | What happens | Test |
|---|---|---|---|
| E1 | Wrong or missing SHA256 | verify refuses and names the series | `test_ingest.py::test_e01_*` |
| E2 | Partial download | recorded in `download_report.json`; nothing is swapped in, the old snapshot is kept; dbt checks the required series again | `test_ingest.py::test_e02_*` |
| E3 | Empty or truncated CSV | refused even when the hash was recomputed (rows/first/last vs the manifest) | `test_ingest.py::test_e03_*` |
| E4 | Re-run | truncate and reload in one transaction: identical tables; a failed load keeps the previous one | `test_ingest.py::test_e04_*` |
| E5 | Timeout | `scenario.data` retries 3 times with backoff, then the step fails; Airflow retries the task twice more | `test_ingest.py::test_e05_*` |
| E6 | Holiday or weekend | no fabricated bars; as-of prints at most 5 days old, otherwise NULL | `test_warehouse.py::test_e06_*` |
| E7 | Missing early history | SOXX before 2001-07-13 stays NULL and is flagged `semis_proxy`; nothing interpolated | `test_warehouse.py::test_e07_*` |
| E8 | Stale data | `is_stale` test and `dbt source freshness` fail; publishing is blocked | `test_warehouse.py`, `test_publish.py::test_e08_*` |
| E9 | Duplicate `event_id` | dbt `unique` fails (and `build_library` refuses too) | `test_warehouse.py::test_e09_*` |
| E10 | Curated-event gate | the existing `test_scenario_events.py` runs unchanged before loading | `test_library.py::test_e10_*` |
| E11 | Incomplete pack | `fetch_assets.pack` refuses; no archive is written | `test_library.py::test_e11_*` |
| E12 | Byte-identical rebuild | same inputs → same `library.npz`, `factor_history.npz`, `library.json` bytes (CPU ONNX, 1 thread) | `test_library.py::test_e12_*` |
| E13 | dbt fails | every later step is skipped (runner, Airflow `all_success`, Actions) | `test_library.py`, `test_warehouse.py`, `test_dag.py::test_e13_*` |
| E14 | `PUBLISH=false` | artifact only; no release or PR; Airflow never publishes | `test_publish.py`, `test_contracts.py`, `test_dag.py::test_e14_*` |
| E15 | Pin ≠ archive | `backend/tests/test_scenario_assets.py` fails; the publish job runs it before opening the PR | `test_publish.py::test_e15_*` |
| E16 | App CI unaffected | `ci.yml`, `local_ci.sh`, `render.yaml` and app imports never touch `pipelines/` | `test_contracts.py::test_e16_*` |
| E17 | Render warming vs pipeline | documented above | `test_contracts.py::test_e17_*` |
| E18 | Research: no `SEC_USER_AGENT` | phase 2, not built yet | — |
| E19 | Research: foreign 20-F filer | phase 2, not built yet | — |
| E20 | Research: incomplete pack | phase 2, not built yet | — |

## Proof on real data

[`runs/2026-11-26-live.md`](runs/2026-11-26-live.md) is the record of a live run, written by
`python -m pipelines.report` from the run's own files: 17 series downloaded, 74 dbt nodes green,
1,036,867 values matched between the SQL marts and the Python library build, 0 mismatches.

## Running it

> **Local demo credentials only.** `pipelines-demo` (Postgres) and `admin` / `admin` (Airflow) exist only in the local Docker Compose stack and the throwaway CI service containers. No deployed service uses them, and Postgres binds to `127.0.0.1` only.

```bash
# one-time setup
python3.11 -m venv .venv-pipeline && .venv-pipeline/bin/pip install -r pipelines/requirements.txt
docker compose -f pipelines/docker-compose.yml up -d postgres          # Postgres on localhost:5435

# tests (Postgres-backed tests skip if it isn't running)
.venv-pipeline/bin/python -m pytest pipelines/tests -q

# the whole rebuild
.venv-pipeline/bin/python -m pipelines.run all --source fixture        # offline, ~10 s
.venv-pipeline/bin/python -m pipelines.run all --source live           # real data, a few minutes
PUBLISH=false .venv-pipeline/bin/python -m pipelines.publish decide

# Airflow
docker compose -f pipelines/docker-compose.yml up --build -d           # first build ~5 min
open http://localhost:8080                                             # admin / admin
```

Outputs go to `pipelines/.data/` (gitignored). `config.guard_output` refuses to write
into `scenario/assets`, `scenario/eval`, `scenario/events`, `research/data` and the app
folders.

On a Mac, `--source live` needs `SSL_CERT_FILE=$(python -c "import certifi;print(certifi.where())")`
for the FRED, GPR and EPU downloads.

## Interview demo (about 8 minutes)

1. **The problem (1 min).** The Scenario Lab answers "what happens to my portfolio if X
   happens?" from 144 hand-verified historical shocks. Its library is a 13-factor,
   505-day path per event, built from Yahoo, FRED and two academic indices. The library
   is a build artifact, so the question is how to refresh it without ever shipping bad
   data to a live financial app. Show the diagram above.
2. **The stack (1 min).** `docker compose -f pipelines/docker-compose.yml up -d`. Open
   Airflow, then `scenario_rebuild`: one task per step, a straight chain. Point out that
   each task is just `python -m pipelines.run step <name>`, the same command Actions
   runs, so there is one definition of the pipeline and Airflow only orchestrates it.
3. **Run it (2 min).** Trigger with config `{"source": "fixture"}`. While it runs, open
   `dbt/models/intermediate/int_factor_levels.sql`: the as-of rule (latest print at
   most 5 days old, else NULL) as a `LATERAL` join. Then `dbt/tests/`: each SQL file
   is one rule from `scenario/ASSETS.md`.
4. **The warehouse (1 min).** `psql -h localhost -p 5435 -U arcus arcus` (password `pipelines-demo`, a local demo value):
   ```sql
   select * from marts.dim_data_freshness order by lag_days desc limit 5;
   select factor, count(*) filter (where daily_return is null) from marts.fct_factor_returns group by 1;
   select event_id, semis_proxy from marts.dim_events order by event_date limit 5;
   ```
5. **The best gate: parity (1 min).** `pipelines/parity.py`. The SQL marts and the
   pandas build are two independent implementations of the same rules. The run stops
   unless they agree on every one of ~945k values in float32. Show it catching a
   tampered value: `pytest pipelines/tests/test_warehouse.py -k tampered`.
6. **Failure modes (1 min).** Run `pytest pipelines/tests -k "e09 or e13" -v`: a
   duplicate event fails dbt's `unique` test, and nothing after it runs (no build, no
   pack). Then show the edge-case table above.
7. **Shipping safely (1 min).** `.github/workflows/scenario-assets-rebuild.yml`:
   weekly plus manual, `PUBLISH` defaults to false. When it's true, the workflow
   creates a release and opens a pin PR; a person merges it. Also mention the
   calibration gate: the model's uncertainty band was calibrated once on a frozen
   holdout, so a rebuild that changes the holdout events refuses to ship with the old
   calibration.

Likely questions:

- **Why Postgres and not Snowflake?** About 1M rows. One Postgres covers the
  warehouse and Airflow's metadata, runs in CI as a service container, and costs nothing.
- **Why not put Postgres behind the API?** The app needs one 5–15 MB read-only file at
  start-up. A database on the request path would add latency, cost and a failure mode
  for no gain.
- **Why does the publish decision compare member hashes and not the archive hash?**
  tar.gz stores file mtimes, so the archive bytes change on every pack. The members are
  deterministic (E12).

## Operating notes

- **Allowing PRs from Actions.** For the pin PR, the repo setting *Actions → General →
  Allow GitHub Actions to create and approve pull requests* must be on. PRs opened with
  `GITHUB_TOKEN` don't trigger other workflows, so close and reopen the PR (or push an
  empty commit) to run CI on it before merging.
- **Approval for publishing.** For a second approval, add required reviewers to the
  `scenario-assets-publish` environment.
- **Failed pin PR.** If the release was created but the PR step failed, the next run
  refuses because `scenario-assets-vN` already exists. Delete that release or open the
  PR by hand.
- **Scheduled runs.** These publish only if the repo variable `SCENARIO_AUTO_PUBLISH`
  is `true`. If it's unset, they produce an artifact only.

## Phase 2: Research SEC (not built yet)

Airflow does **not** run the SEC pipeline today. The Research corpus is still built by hand
with `python -m research.ingest`. `airflow/dags/research_sec_dag.py` is a placeholder made of empty tasks,
with no schedule, that only names the planned steps. It will
follow the same steps: `research/ingest.py` → `raw_filings` → dbt tests → chunk and
embed → `python -m research.fetch_assets --pack` → the same gated publish. E18–E20
will get tests first.
