"""Paths, connection settings and the output guard shared by every pipeline step.

Every output lives under PIPELINES_DATA_DIR (default pipelines/.data, gitignored).
`guard_output` refuses any path inside a directory the app serves from or that is
committed, so a pipeline run can never change what Render, Pages or CI sees.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PIPELINES_DIR = ROOT / "pipelines"
DBT_DIR = PIPELINES_DIR / "dbt"
EVENTS_DIR = ROOT / "scenario" / "events"
CALIBRATION = ROOT / "scenario" / "eval" / "calibration.json"

DATA_DIR = Path(os.getenv("PIPELINES_DATA_DIR", str(PIPELINES_DIR / ".data"))).resolve()
RAW_DIR = DATA_DIR / "raw"
ASSETS_DIR = DATA_DIR / "assets"
REPORTS_DIR = DATA_DIR / "reports"
DIST_DIR = DATA_DIR / "dist"
STATUS_PATH = REPORTS_DIR / "status.json"

# Directories the app serves from or that are committed: never a pipeline output.
PROTECTED = tuple(
    (ROOT / p).resolve()
    for p in (
        "scenario/assets",
        "scenario/raw",
        "scenario/eval",
        "scenario/events",
        "research/data",
        "research/eval",
        "backend",
        "frontend",
    )
)

# Every series scenario.data downloads is required by the build. None may go missing.
REQUIRED_PRICE_TICKERS = ("SPY", "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "SOXX")
REQUIRED_FACTOR_SERIES = ("DGS10", "DCOILBRENTEU", "VIXCLS", "BAA10Y", "GPR_DAILY", "EPU_DAILY")


class PipelineError(RuntimeError):
    """A gate failed. The message says which, and nothing downstream may run."""


def guard_output(path: Path) -> Path:
    """Return `path` resolved, or stop if it is inside a served or committed directory."""
    resolved = Path(path).resolve()
    for protected in PROTECTED:
        if resolved == protected or protected in resolved.parents:
            raise PipelineError(f"refusing to write to {resolved}: pipeline outputs go under {DATA_DIR}")
    return resolved


def pg_settings() -> dict[str, str]:
    return {
        "host": os.getenv("PIPELINES_PG_HOST", "localhost"),
        "port": os.getenv("PIPELINES_PG_PORT", "5435"),
        "user": os.getenv("PIPELINES_PG_USER", "arcus"),
        "password": os.getenv("PIPELINES_PG_PASSWORD", "pipelines-demo"),
        "dbname": os.getenv("PIPELINES_PG_DB", "arcus"),
    }


def connect():
    import psycopg

    return psycopg.connect(**pg_settings(), connect_timeout=5)
