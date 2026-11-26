"""Load a verified snapshot and the committed events into Postgres staging (schema `raw`).

    python -m pipelines.loaders.staging                 # pipelines/.data/raw -> raw.*

Tables
- raw_manifest       one row per series: file, source, url, sha256, rows, first/last date,
                     snapshot start/end, downloaded_at, is_fixture, manifest_sha256
- raw_prices         (ticker, date, adj_close, source_sha256): yfinance Adj Close, every row
- raw_factor_series  (series, field, date, value, source_sha256): FRED, GPR and EPU, long form,
                     every numeric column; a missing print ("." on FRED) is NULL
- raw_events         one row per line of scenario/events/*.jsonl, as committed. There is no
                     unique key on event_id on purpose: a duplicate must reach dbt and fail
                     its unique test (E9) rather than be silently collapsed here.
- raw_load_log       append-only audit row per load

Values are copied as they are. No row is dropped, added, filled or interpolated. A load
truncates and refills the four data tables in one transaction, so running it twice on
the same snapshot leaves byte-for-byte the same rows (E4) and a failed load leaves the
previous one in place.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from pipelines import config
from pipelines.loaders.verify import VerifiedSnapshot, verify_snapshot
from scenario import data
from scenario.schemas import Event

DDL = """
CREATE SCHEMA IF NOT EXISTS raw;
CREATE TABLE IF NOT EXISTS raw.raw_manifest (
    series text PRIMARY KEY,
    source text NOT NULL,
    file text NOT NULL,
    url text NOT NULL,
    sha256 text NOT NULL,
    bytes bigint NOT NULL,
    row_count integer NOT NULL,
    first_date date NOT NULL,
    last_date date NOT NULL,
    max_lag_days integer NOT NULL,
    snapshot_start date NOT NULL,
    snapshot_end date NOT NULL,
    downloaded_at timestamptz,
    is_fixture boolean NOT NULL,
    manifest_sha256 text NOT NULL,
    loaded_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS raw.raw_prices (
    ticker text NOT NULL,
    date date NOT NULL,
    adj_close double precision,
    source_sha256 text NOT NULL,
    PRIMARY KEY (ticker, date)
);
CREATE TABLE IF NOT EXISTS raw.raw_factor_series (
    series text NOT NULL,
    field text NOT NULL,
    date date NOT NULL,
    value double precision,
    source_sha256 text NOT NULL,
    PRIMARY KEY (series, field, date)
);
CREATE TABLE IF NOT EXISTS raw.raw_events (
    source_file text NOT NULL,
    line_no integer NOT NULL,
    event_id text NOT NULL,
    event_date date NOT NULL,
    name text NOT NULL,
    category text NOT NULL,
    nature text NOT NULL,
    split text NOT NULL,
    onset text NOT NULL,
    sectors text[] NOT NULL,
    verified_by text,
    payload jsonb NOT NULL,
    PRIMARY KEY (source_file, line_no)
);
CREATE TABLE IF NOT EXISTS raw.raw_load_log (
    load_id bigserial PRIMARY KEY,
    manifest_sha256 text NOT NULL,
    loaded_at timestamptz NOT NULL,
    row_counts jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS raw_factor_series_asof ON raw.raw_factor_series (series, field, date);
"""

DATA_TABLES = ("raw_manifest", "raw_prices", "raw_factor_series", "raw_events")


@dataclass(frozen=True)
class StagingRows:
    manifest: list[tuple]
    prices: list[tuple]
    factor_series: list[tuple]
    events: list[tuple]

    def counts(self) -> dict[str, int]:
        return {
            "raw_manifest": len(self.manifest),
            "raw_prices": len(self.prices),
            "raw_factor_series": len(self.factor_series),
            "raw_events": len(self.events),
        }


def _num(value) -> float | None:
    value = float(value)
    return None if math.isnan(value) else value


def event_rows(events_dir: Path | None = None) -> list[tuple]:
    rows = []
    for path in sorted(Path(events_dir or config.EVENTS_DIR).glob("*.jsonl")):
        for line_no, line in enumerate(path.read_text().splitlines(), start=1):
            if not line.strip():
                continue
            raw = json.loads(line)
            event = Event.model_validate(raw)  # schema errors stop the load
            rows.append((
                path.name, line_no, event.id, event.date, event.name, event.category.value,
                event.nature.value, event.split.value, event.onset.value,
                [s.value for s in event.sectors], raw.get("verified_by"), json.dumps(raw, sort_keys=True),
            ))
    return rows


def build_rows(snap: VerifiedSnapshot, events_dir: Path | None = None, *, loaded_at: datetime) -> StagingRows:
    """Pure: the exact rows a load writes. Same snapshot in, same rows out."""
    manifest = snap.manifest
    manifest_rows, prices, factors = [], [], []
    for name in sorted(snap.frames):
        entry = manifest["series"][name]
        sha = snap.file_sha256[name]
        manifest_rows.append((
            name, entry["source"], entry["file"], entry["url"], sha, entry["bytes"], entry["rows"],
            entry["first"], entry["last"], _max_lag(name, manifest), manifest["start"], manifest["end"],
            manifest.get("downloaded_at"), bool(manifest.get("fixture")), snap.manifest_sha256, loaded_at,
        ))
        frame = snap.frames[name]
        if entry["source"] == "yfinance":
            for day, value in frame["Adj Close"].items():
                prices.append((name, day.date(), _num(value), sha))
        else:
            numeric = frame.select_dtypes("number")
            for field in numeric.columns:
                for day, value in numeric[field].items():
                    factors.append((name, str(field), day.date(), _num(value), sha))
    return StagingRows(manifest_rows, prices, factors, event_rows(events_dir))


def _max_lag(name: str, manifest: dict) -> int:
    start = pd.Timestamp(manifest["start"]).date()
    end = pd.Timestamp(manifest["end"]).date()
    return {s.name: s.max_lag_days for s in data.specs(start, end)}[name]


def load(conn, rows: StagingRows, manifest_sha256: str, loaded_at: datetime) -> dict[str, int]:
    """Replace the staging tables with `rows` in one transaction."""
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(DDL)
            cur.execute("TRUNCATE " + ", ".join(f"raw.{t}" for t in DATA_TABLES))
            for table, columns, values in (
                ("raw_manifest", "series, source, file, url, sha256, bytes, row_count, first_date, last_date, "
                 "max_lag_days, snapshot_start, snapshot_end, downloaded_at, is_fixture, manifest_sha256, loaded_at",
                 rows.manifest),
                ("raw_prices", "ticker, date, adj_close, source_sha256", rows.prices),
                ("raw_factor_series", "series, field, date, value, source_sha256", rows.factor_series),
                ("raw_events", "source_file, line_no, event_id, event_date, name, category, nature, split, onset, "
                 "sectors, verified_by, payload", rows.events),
            ):
                with cur.copy(f"COPY raw.{table} ({columns}) FROM STDIN") as copy:
                    for row in values:
                        copy.write_row(row)
            counts = rows.counts()
            cur.execute(
                "INSERT INTO raw.raw_load_log (manifest_sha256, loaded_at, row_counts) VALUES (%s, %s, %s)",
                (manifest_sha256, loaded_at, json.dumps(counts)),
            )
    return counts


def run_load(raw_dir: Path | None = None, events_dir: Path | None = None) -> dict[str, int]:
    # Resolved at call time, so a changed pipelines.config (tests, other data dirs) is honoured.
    snap = verify_snapshot(raw_dir or config.RAW_DIR)
    loaded_at = datetime.now(timezone.utc).replace(microsecond=0)
    rows = build_rows(snap, events_dir, loaded_at=loaded_at)
    with config.connect() as conn:
        return load(conn, rows, snap.manifest_sha256, loaded_at)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", type=Path, default=config.RAW_DIR)
    args = parser.parse_args(argv)
    try:
        counts = run_load(args.raw_dir)
    except config.PipelineError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("loaded " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
