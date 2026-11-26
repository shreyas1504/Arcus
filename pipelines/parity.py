"""Prove the dbt marts equal what scenario/build_library.py wrote from the same snapshot.

    python -m pipelines.parity                 # marts vs pipelines/.data/assets

Two independent implementations of the ASSETS.md rules (pandas in build_library, SQL in
dbt) must agree on every value, cast to the float32 the library ships, with NULL == NaN:
- fct_factor_returns  vs factor_history.npz["returns"] (same dates, same 13 columns)
- fct_event_factor_paths vs library.npz["factor_paths"] (every event, t = 0..504)
- dim_events          vs library.json events (same ids, same order) and its semis_proxy flags
A disagreement means one side broke a data rule; the run stops before packing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from pipelines import config
from scenario.enums import FACTOR_NAMES, RECOVERY_DAYS


def _compare(name: str, sql: np.ndarray, built: np.ndarray, out: list[str]) -> None:
    if sql.shape != built.shape:
        out.append(f"{name}: shape {sql.shape} in the warehouse, {built.shape} in the library")
        return
    a, b = sql.astype(np.float32), built.astype(np.float32)
    nan_a, nan_b = np.isnan(a), np.isnan(b)
    where = np.argwhere((nan_a != nan_b) | (~nan_a & ~nan_b & (a != b)))
    for idx in where[:5]:
        out.append(f"{name}{tuple(int(i) for i in idx)}: warehouse {a[tuple(idx)]}, library {b[tuple(idx)]}")
    if len(where) > 5:
        out.append(f"{name}: {len(where) - 5} more mismatches")


def check(conn, assets_dir: Path) -> dict:
    assets_dir = Path(assets_dir)
    meta = json.loads((assets_dir / "library.json").read_text())
    ids = [e["id"] for e in meta["events"]]
    factor_index = {f: i for i, f in enumerate(FACTOR_NAMES)}
    mismatches: list[str] = []

    with np.load(assets_dir / "factor_history.npz", allow_pickle=False) as arrays:
        dates, returns = arrays["dates"], arrays["returns"]
    with np.load(assets_dir / "library.npz", allow_pickle=False) as arrays:
        paths = arrays["factor_paths"]

    with conn.cursor() as cur:
        cur.execute("select to_char(cal_date, 'YYYYMMDD')::int, pos, factor, daily_return from marts.fct_factor_returns")
        rows = cur.fetchall()
        sql_dates = np.asarray(sorted({r[0] for r in rows}), dtype=np.int32)
        position = {d: i for i, d in enumerate(sql_dates)}
        sql_returns = np.full((len(sql_dates), len(FACTOR_NAMES)), np.nan)
        for day, _, factor, value in rows:
            if value is not None:
                sql_returns[position[day], factor_index[factor]] = value
        if not np.array_equal(sql_dates, dates):
            mismatches.append(f"factor history dates: warehouse {len(sql_dates)} days, library {len(dates)}")
        else:
            _compare("returns", sql_returns, returns, mismatches)

        cur.execute("select event_id, semis_proxy from marts.dim_events order by event_date, event_id")
        events = cur.fetchall()
        if [e[0] for e in events] != ids:
            mismatches.append("dim_events ids or order differ from library.json")
        flags = meta.get("flags", {})
        for event_id, semis_proxy in events:
            if bool(semis_proxy) != ("semis_proxy" in flags.get(event_id, [])):
                mismatches.append(f"{event_id}: semis_proxy {semis_proxy} in the warehouse, not in library.json flags")

        cur.execute("select event_id, factor, t, value from marts.fct_event_factor_paths")
        sql_paths = np.full((len(ids), RECOVERY_DAYS + 1, len(FACTOR_NAMES)), np.nan)
        row_of = {e: i for i, e in enumerate(ids)}
        for event_id, factor, t, value in cur:
            if value is not None and event_id in row_of:
                sql_paths[row_of[event_id], t, factor_index[factor]] = value
        _compare("factor_paths", sql_paths, paths, mismatches)

    return {
        "days": int(len(dates)),
        "events": len(ids),
        "values_compared": int(returns.size + paths.size),
        "mismatches": mismatches,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--assets", type=Path, default=config.ASSETS_DIR)
    args = parser.parse_args(argv)
    with config.connect() as conn:
        result = check(conn, args.assets)
    print(json.dumps({k: v for k, v in result.items() if k != "mismatches"}))
    for line in result["mismatches"]:
        print(line, file=sys.stderr)
    return 1 if result["mismatches"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
