"""Shared fixtures. Everything is offline: synthetic snapshots, a local Postgres, no network.

Postgres tests use the database PIPELINES_PG_DB (default arcus_test, created if missing)
on PIPELINES_PG_HOST/PORT. When it is unreachable they skip, unless
PIPELINES_REQUIRE_PG=1 (CI), where a missing database is a failure.
"""

from __future__ import annotations

import os
import shutil
from datetime import date
from pathlib import Path

import pytest

os.environ.setdefault("PIPELINES_PG_DB", "arcus_test")

from pipelines import config, fixtures  # noqa: E402

FIXED_END = date(2026, 11, 20)


@pytest.fixture(scope="session")
def snapshot_template(tmp_path_factory) -> Path:
    """One fixture snapshot per session (1998-12-01 to FIXED_END); copy it before mutating."""
    out = tmp_path_factory.mktemp("snapshot") / "raw"
    fixtures.make_snapshot(out, end=FIXED_END)
    return out


@pytest.fixture
def snapshot(snapshot_template, tmp_path) -> Path:
    target = tmp_path / "raw"
    shutil.copytree(snapshot_template, target)
    return target


@pytest.fixture
def data_dir(tmp_path, monkeypatch) -> Path:
    """Point every pipelines.config output path at a temporary directory."""
    root = tmp_path / "data"
    for name, value in {
        "DATA_DIR": root,
        "RAW_DIR": root / "raw",
        "ASSETS_DIR": root / "assets",
        "REPORTS_DIR": root / "reports",
        "DIST_DIR": root / "dist",
        "STATUS_PATH": root / "reports" / "status.json",
    }.items():
        monkeypatch.setattr(config, name, value)
    return root


def _ensure_database() -> None:
    import psycopg

    settings = config.pg_settings()
    admin = {**settings, "dbname": "postgres"}
    with psycopg.connect(**admin, connect_timeout=3, autocommit=True) as conn:
        exists = conn.execute("select 1 from pg_database where datname = %s", (settings["dbname"],)).fetchone()
        if not exists:
            conn.execute(f'create database "{settings["dbname"]}"')


@pytest.fixture(scope="session")
def pg_available() -> bool:
    try:
        _ensure_database()
        with config.connect():
            return True
    except Exception as exc:  # noqa: BLE001
        if os.getenv("PIPELINES_REQUIRE_PG") == "1":
            pytest.fail(f"Postgres required (PIPELINES_REQUIRE_PG=1) but unreachable: {exc}")
        pytest.skip(f"Postgres not reachable ({exc}); start it with docker compose -f pipelines/docker-compose.yml up -d postgres")


@pytest.fixture
def pg(pg_available):
    with config.connect() as conn:
        yield conn
