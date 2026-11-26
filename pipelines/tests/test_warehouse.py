"""Warehouse edge cases E6-E9 and E13 on a real Postgres with real dbt (fixture data).

The module loads one fixture snapshot through the pipeline's own steps (acquire ->
verify -> load -> dbt build -> build_library), then checks the marts. Tests that break
the warehouse on purpose put it back before they finish.
"""

from __future__ import annotations

import json
import shutil
from datetime import date, timedelta

import pandas as pd
import pytest

from pipelines import config, fixtures, parity, run
from scenario import trading_calendar

from .conftest import FIXED_END


@pytest.fixture(scope="module")
def warehouse(pg_available, tmp_path_factory):
    """A fully built warehouse + library from a fixture snapshot ending FIXED_END."""
    root = tmp_path_factory.mktemp("warehouse")
    mp = pytest.MonkeyPatch()
    for name, value in {
        "DATA_DIR": root, "RAW_DIR": root / "raw", "ASSETS_DIR": root / "assets",
        "REPORTS_DIR": root / "reports", "DIST_DIR": root / "dist", "STATUS_PATH": root / "reports" / "status.json",
    }.items():
        mp.setattr(config, name, value)
    for step in ("acquire", "verify", "load", "dbt_build", "build_library"):
        run.run_step(step, source="fixture", end=FIXED_END)
    # Autocommit: a read must never hold a lock that dbt's DROP/CREATE then waits on forever.
    with config.connect() as conn:
        conn.autocommit = True
        yield {"root": root, "conn": conn}
    mp.undo()


def _rebuild():
    run.run_step("load")
    run.run_step("dbt_build")


def _dbt_failures(root) -> set[str]:
    """Run every dbt node (no --fail-fast) and return the names of failing tests."""
    try:
        run._dbt("build")
    except run.StepFailed:
        pass
    results = json.loads((root / "dbt" / "target" / "run_results.json").read_text())
    return {r["unique_id"].split(".")[2] for r in results["results"] if r["status"] in ("fail", "error")}


def _q(conn, sql, *params):
    return conn.execute(sql, params).fetchall()


def test_dbt_build_is_green_on_the_fixture(warehouse):
    status = run.read_status()
    assert status["steps"]["dbt_build"]["ok"]
    counts = dict(_q(warehouse["conn"], "select 'events', count(*) from marts.dim_events union all "
                                        "select 'factors', count(*) from marts.dim_factors"))
    assert counts["factors"] == 13 and counts["events"] >= 140


def test_parity_between_dbt_and_build_library(warehouse):
    result = parity.check(warehouse["conn"], config.ASSETS_DIR)
    assert result["mismatches"] == []
    assert result["events"] >= 140 and result["values_compared"] > 900_000


# --------------------------------------------------------------------------- E6


def test_e06_calendar_is_spy_bars_only_no_weekends_or_holidays(warehouse):
    conn = warehouse["conn"]
    days = [r[0] for r in _q(conn, "select cal_date from intermediate.int_spy_calendar order by cal_date")]
    spy = [r[0] for r in _q(conn, "select date from raw.raw_prices where ticker = 'SPY' and adj_close is not null order by date")]
    assert days == spy
    assert not [d for d in days if d.weekday() >= 5]
    first, last = trading_calendar.coverage()
    closed = trading_calendar.closed_days()
    assert not [d for d in days if first <= d <= last and d in closed]
    # Factor rows exist only on those dates: 13 per calendar day, nothing else.
    assert _q(conn, "select count(*) from intermediate.int_factor_levels")[0][0] == 13 * len(days)


def test_e06_asof_uses_prints_at_most_5_days_old_else_null(warehouse):
    conn = warehouse["conn"]
    gap_start, gap_end = fixtures.BRENT_GAP
    rows = _q(conn, "select cal_date, level, source_date from intermediate.int_factor_levels "
                    "where factor = 'BRENT' and cal_date between %s and %s order by cal_date",
              gap_start - timedelta(days=7), gap_end + timedelta(days=3))
    prints = sorted(r[0] for r in _q(conn, "select date from raw.raw_factor_series where series = 'DCOILBRENTEU' "
                                           "and value is not null and date between %s and %s",
                                     gap_start - timedelta(days=20), gap_end + timedelta(days=5)))
    saw_null = saw_carried = False
    for cal_date, level, source_date in rows:
        latest = max(p for p in prints if p <= cal_date)
        if (cal_date - latest).days > 5:
            assert level is None and source_date is None, cal_date
            saw_null = True
        else:
            assert source_date == latest, cal_date
            saw_carried = saw_carried or latest != cal_date
    assert saw_null and saw_carried  # the fixture exercises both sides of the rule


def test_e06_failing_asof_rule_is_caught_by_dbt(warehouse):
    conn = warehouse["conn"]
    conn.execute("update intermediate.int_factor_levels set source_date = cal_date - 9 "
                 "where factor = 'DGS10_CHG' and pos = 500")
    conn.commit()
    try:
        failures = _dbt_tests_only(warehouse["root"], "assert_asof_within_stale_days")
        assert "assert_asof_within_stale_days" in failures
    finally:
        _rebuild()


def _dbt_tests_only(root, select: str) -> set[str]:
    try:
        run._dbt("test", "--select", select)
    except run.StepFailed:
        pass
    results = json.loads((root / "dbt" / "target" / "run_results.json").read_text())
    return {r["unique_id"].split(".")[2] for r in results["results"] if r["status"] in ("fail", "error")}


# --------------------------------------------------------------------------- E7


def test_e07_missing_early_history_stays_null_and_flags_semis_proxy(warehouse):
    conn = warehouse["conn"]
    soxx_first = fixtures.LATE_FIXTURE_START["SOXX"]
    early = _q(conn, "select count(*) filter (where daily_return is not null), count(*) "
                     "from marts.fct_factor_returns where factor = 'SOXX' and cal_date <= %s", soxx_first)[0]
    assert early[0] == 0 and early[1] > 600  # ~2.5 years of NULL, nothing interpolated
    levels = _q(conn, "select count(level) from intermediate.int_factor_levels where factor = 'SOXX'")[0][0]
    bars = _q(conn, "select count(*) from raw.raw_prices where ticker = 'SOXX' and adj_close is not null")[0][0]
    assert levels == bars
    flags = _q(conn, "select day_minus1_date, semis_proxy from marts.dim_events")
    assert all(proxy == (day < soxx_first) for day, proxy in flags)
    assert any(proxy for _, proxy in flags) and not all(proxy for _, proxy in flags)


def test_e07_paths_before_listing_are_missing_not_zero(warehouse):
    conn = warehouse["conn"]
    rows = _q(conn, "select p.value from marts.fct_event_factor_paths p join marts.dim_events e using (event_id) "
                    "where e.semis_proxy and p.factor = 'SOXX' and p.cal_date < %s", fixtures.LATE_FIXTURE_START["SOXX"])
    assert rows and all(v is None for (v,) in rows)


# --------------------------------------------------------------------------- E8


def test_e08_stale_series_fails_dbt(warehouse):
    conn = warehouse["conn"]
    conn.execute("update raw.raw_manifest set snapshot_end = snapshot_end + 60")  # every series now 60 days behind
    conn.commit()
    try:
        failures = _dbt_failures(warehouse["root"])
        assert any(f.startswith("accepted_values_dim_data_freshness_is_stale") for f in failures), failures
    finally:
        _rebuild()


def test_e08_old_snapshot_fails_source_freshness(warehouse):
    conn = warehouse["conn"]
    conn.execute("update raw.raw_manifest set snapshot_end = current_date - 30")
    conn.commit()
    try:
        with pytest.raises(run.StepFailed, match="freshness"):
            run.run_step("dbt_freshness")
        assert run.read_status()["steps"]["dbt_freshness"]["ok"] is False
    finally:
        conn.execute("update raw.raw_manifest set snapshot_end = current_date")
        conn.commit()
    run.run_step("dbt_freshness")  # a current snapshot passes
    _rebuild()


# --------------------------------------------------------------------------- E9


def test_e09_duplicate_event_id_fails_dbt(warehouse):
    conn = warehouse["conn"]
    conn.execute("insert into raw.raw_events select source_file, line_no + 10000, event_id, event_date, name, category, "
                 "nature, split, onset, sectors, verified_by, payload from raw.raw_events order by line_no limit 1")
    conn.commit()
    try:
        failures = _dbt_failures(warehouse["root"])
        assert "unique_dim_events_event_id" in failures
    finally:
        _rebuild()


def test_e09_build_library_also_refuses_duplicates(tmp_path):
    from scenario import build_library

    src = sorted(config.EVENTS_DIR.glob("*.jsonl"))[0]
    line = src.read_text().splitlines()[0]
    (tmp_path / "a.jsonl").write_text(line + "\n" + line + "\n")
    with pytest.raises(build_library.BuildError, match="duplicate event ids"):
        build_library.load_events(tmp_path)


# --------------------------------------------------------------------------- E13 (integration)


def test_e13_dbt_failure_stops_the_run_before_pack(pg_available, data_dir, tmp_path, monkeypatch):
    # Its own database, so the shared warehouse the other tests read stays as built.
    from .conftest import _ensure_database

    monkeypatch.setenv("PIPELINES_PG_DB", config.pg_settings()["dbname"] + "_e13")
    _ensure_database()
    events = tmp_path / "events"
    shutil.copytree(config.EVENTS_DIR, events)
    first = sorted(events.glob("*.jsonl"))[0]
    first.write_text(first.read_text() + first.read_text().splitlines()[0] + "\n")  # a duplicate id
    monkeypatch.setattr(config, "EVENTS_DIR", events)

    assert run.run_all("fixture") is False
    steps = run.read_status()["steps"]
    assert steps["load"]["ok"] and steps["dbt_build"]["ok"] is False
    assert not {"build_library", "pack", "compare"} & set(steps)
    assert not (data_dir / "dist").exists() and not (data_dir / "assets").exists()


def test_parity_catches_a_tampered_mart(warehouse):
    conn = warehouse["conn"]
    conn.execute("update marts.fct_factor_returns set daily_return = daily_return + 1e-4 where factor = 'XLE' and pos = 1000")
    conn.commit()
    try:
        result = parity.check(conn, config.ASSETS_DIR)
        assert any(m.startswith("returns(") for m in result["mismatches"])
    finally:
        _rebuild()
    assert parity.check(conn, config.ASSETS_DIR)["mismatches"] == []


def test_fixture_end_date_is_a_weekday_snapshot():
    assert pd.Timestamp(FIXED_END).dayofweek < 5 and FIXED_END < date.today() + timedelta(days=1)
