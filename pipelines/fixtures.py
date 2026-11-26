"""A synthetic, clearly fake raw snapshot for offline tests, CI and the Airflow demo.

    python -m pipelines.fixtures --out pipelines/.data/raw            # 1998-12-01 to today
    python -m pipelines.fixtures --out DIR --end 2026-06-30

The bytes go through scenario.data.download_all with a fake `fetch`, so the files,
names, SHA256 manifest and coverage checks are exactly what a real download produces.
The manifest is then marked `"fixture": true`. The publish gate refuses any build
whose manifest carries that mark, so fixture numbers can never reach the live app.

Shapes the edge-case tests depend on (all deterministic, seed SEED):
- SPY and the ETFs trade on NYSE days only (scenario/nyse_holidays.json): no weekend
  or holiday bars (E6).
- The Select Sector SPDRs start 1998-12-22 and SOXX on 2001-07-13, as on Yahoo (E7).
- FRED series print on weekdays, with "." on some holidays, and Brent has a
  BRENT_GAP of more than 5 calendar days with no print, so the as-of rule must give
  NULL there rather than carry an old price forward (E6).
"""

from __future__ import annotations

import argparse
import io
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from scenario import data, trading_calendar

SEED = 20261125
# Brent has no print from the 2nd to the 13th: 12 calendar days, beyond the 5-day rule.
BRENT_GAP = (date(2003, 6, 2), date(2003, 6, 13))
# DGS10 misses one week (Mon-Fri) here: the following Monday is 7 days after the last print.
RATES_GAP = (date(2010, 3, 8), date(2010, 3, 12))
LATE_FIXTURE_START = {**data.LATE_START}


def nyse_days(start: date, end: date) -> pd.DatetimeIndex:
    first, last = trading_calendar.coverage()
    closed = trading_calendar.closed_days()
    days = [d.date() for d in pd.bdate_range(start, end)]
    keep = [d for d in days if not (first <= d <= last) or d not in closed]
    keep = [d for d in keep if d != date(1998, 12, 25)]  # before the holiday file starts
    return pd.DatetimeIndex(keep)


def _walk(name: str, n: int, start_level: float, vol: float) -> np.ndarray:
    seed = SEED + sum(ord(c) * (i + 1) for i, c in enumerate(name))
    rng = np.random.default_rng(seed)
    steps = rng.normal(0.0002, vol, n)
    return start_level * np.exp(np.cumsum(steps))


def synthetic_bytes(spec: data.Spec, start: date, end: date) -> bytes:
    """Raw bytes in each source's own format, as scenario.data would download them."""
    if spec.source == "yfinance":
        first = max(start, LATE_FIXTURE_START.get(spec.name, start))
        days = nyse_days(first, end)
        adj = _walk(spec.name, len(days), 100.0, 0.012)
        frame = pd.DataFrame(
            {"Open": adj, "High": adj * 1.01, "Low": adj * 0.99, "Close": adj * 1.02, "Adj Close": adj, "Volume": 1_000_000},
            index=pd.Index(days, name="Date"),
        )
        return frame.to_csv(date_format="%Y-%m-%d", float_format="%.10g").encode()

    if spec.source == "fred":
        days = pd.bdate_range(start, end)
        if spec.name == "DCOILBRENTEU":
            days = days[(days < pd.Timestamp(BRENT_GAP[0])) | (days > pd.Timestamp(BRENT_GAP[1]))]
            values = _walk(spec.name, len(days), 25.0, 0.02)
        elif spec.name == "DGS10":
            days = days[(days < pd.Timestamp(RATES_GAP[0])) | (days > pd.Timestamp(RATES_GAP[1]))]
            values = 4.5 + np.cumsum(np.random.default_rng(SEED).normal(0, 0.04, len(days)))
            values = np.clip(values, 0.3, 9.0)
        else:
            values = _walk(spec.name, len(days), 20.0, 0.03)
        text = [f"{v:.4f}" for v in values]
        # FRED prints "." on bond-market holidays: keep the row, leave the value missing.
        for i, d in enumerate(days):
            if (d.month, d.day) in ((1, 1), (12, 25), (7, 4)):
                text[i] = "."
        frame = pd.DataFrame({"observation_date": days.strftime("%Y-%m-%d"), spec.name: text})
        return frame.to_csv(index=False).encode()

    if spec.source == "gpr":
        days = pd.date_range(start, end, freq="D")
        frame = pd.DataFrame({"DAY": days.strftime("%Y%m%d").astype(int), "GPRD": _walk("GPR", len(days), 100.0, 0.05)})
        buffer = io.BytesIO()
        frame.to_stata(buffer, write_index=False)
        return buffer.getvalue()

    if spec.source == "epu":
        days = pd.date_range(start, end, freq="D")
        frame = pd.DataFrame(
            {"day": days.day, "month": days.month, "year": days.year,
             "daily_policy_index": np.round(_walk("EPU", len(days), 100.0, 0.05), 2)}
        )
        return frame.to_csv(index=False).encode()

    raise ValueError(spec.source)


def make_snapshot(out: Path, *, start: date = data.START, end: date | None = None) -> dict:
    """Write a fixture snapshot to `out` and return its manifest."""
    end = end or date.today()
    out = Path(out)
    data.download_all(start, end, out, fetch=lambda spec, s, e: synthetic_bytes(spec, s, e))
    manifest_path = out / data.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text())
    manifest["fixture"] = True
    manifest["downloaded_at"] = f"{end.isoformat()}T00:00:00+00:00"  # deterministic for a given end
    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--end", type=date.fromisoformat, default=None)
    args = parser.parse_args(argv)
    manifest = make_snapshot(args.out, end=args.end)
    print(f"fixture snapshot: {len(manifest['series'])} series, {manifest['start']} to {manifest['end']} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
