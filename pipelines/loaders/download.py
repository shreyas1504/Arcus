"""Download the raw snapshot with scenario.data, recording every series' outcome.

    python -m pipelines.loaders.download                   # 1998-12-01 to today -> pipelines/.data/raw
    python -m pipelines.loaders.download --end 2026-11-20

The download itself is scenario.data.download_all, unchanged: the same sources,
retries (scenario.data.RETRIES with backoff), timeouts and coverage checks the
library was first built with. This wrapper adds two things:

- It downloads into `<raw>.incoming/` and only swaps it in for `<raw>/` when every
  series succeeded, so a failed run never leaves a half-new snapshot behind and the
  last good snapshot stays usable for debugging.
- It writes reports/download_report.json naming each series as ok or failed with
  the reason. Every series is required by the build (SPY, the ETFs, the FRED
  factors, GPR, EPU): one failure fails the step, nothing is dropped silently (E2).
  A series that keeps timing out is retried, then reported and fails red (E5).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path

from pipelines import config
from scenario import data


def _failures_from(message: str) -> dict[str, str]:
    """scenario.data lists failures one per line as '  NAME: reason'."""
    names = {s.name for s in data.specs(data.START, date.today())}
    failed = {}
    for line in message.splitlines()[1:]:
        name, _, reason = line.strip().partition(": ")
        if name in names:
            failed[name] = reason
    return failed


def run_download(
    raw_dir: Path = config.RAW_DIR,
    *,
    start: date = data.START,
    end: date | None = None,
    report_path: Path | None = None,
    fetch: Callable[[data.Spec, date, date], bytes] = data.fetch_raw,
) -> dict:
    """Download every series. Returns the report; report["ok"] is False on any failure."""
    end = end or date.today()
    raw_dir = config.guard_output(raw_dir)
    report_path = config.guard_output(report_path or config.REPORTS_DIR / "download_report.json")
    incoming = raw_dir.with_name(raw_dir.name + ".incoming")
    if incoming.exists():
        shutil.rmtree(incoming)
    specs = data.specs(start, end)
    wanted = [s.name for s in specs]

    report: dict = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "finished_at": None,
        "ok": False,
        "series": {},
        "required_missing": [],
    }
    try:
        manifest = data.download_all(start, end, incoming, fetch=fetch)
    except data.DownloadError as exc:
        failed = _failures_from(str(exc))
        for name in wanted:
            report["series"][name] = {"status": "failed", "reason": failed[name]} if name in failed else {"status": "ok"}
        # A series that is neither listed nor written is still missing: never assume success.
        for spec in specs:
            if spec.name not in failed and not (incoming / data.file_name(spec, start, end)).is_file():
                report["series"][spec.name] = {"status": "failed", "reason": "not written"}
        report["required_missing"] = sorted(n for n, s in report["series"].items() if s["status"] == "failed")
        report["error"] = str(exc).splitlines()[0]
        shutil.rmtree(incoming, ignore_errors=True)
    else:
        for name in wanted:
            entry = manifest["series"][name]
            report["series"][name] = {"status": "ok", "rows": entry["rows"], "first": entry["first"], "last": entry["last"]}
        if raw_dir.exists():
            shutil.rmtree(raw_dir)
        incoming.replace(raw_dir)
        report["ok"] = True
    report["finished_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", type=Path, default=config.RAW_DIR)
    parser.add_argument("--end", type=date.fromisoformat, default=None)
    args = parser.parse_args(argv)
    report = run_download(args.raw_dir, end=args.end)
    if not report["ok"]:
        print(f"download failed; required series missing: {', '.join(report['required_missing'])}", file=sys.stderr)
        return 1
    print(f"downloaded {len(report['series'])} series to {args.raw_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
