"""Checksum and coverage gate for a raw snapshot, before anything reaches Postgres.

    python -m pipelines.loaders.verify                 # pipelines/.data/raw

Refuses the snapshot, listing every problem, when:
- manifest.json is missing, or a required series is missing from it (E2);
- an entry has no SHA256 or a malformed one, or the file's bytes do not hash to it (E1);
- a file is empty, unparseable, or no longer matches the rows / first / last the
  manifest recorded at download time: a truncated file (E3).
scenario.data.check_series is re-run on every file, so the same minimum-rows,
first-row and staleness rules hold at load time as at download time.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from pipelines import config
from scenario import data

SHA_RE = re.compile(r"[0-9a-f]{64}")


class LoaderError(config.PipelineError):
    pass


@dataclass(frozen=True)
class VerifiedSnapshot:
    raw_dir: Path
    manifest: dict
    manifest_sha256: str
    frames: dict[str, pd.DataFrame]
    file_sha256: dict[str, str]

    @property
    def is_fixture(self) -> bool:
        return bool(self.manifest.get("fixture"))


def verify_snapshot(raw_dir: Path = config.RAW_DIR) -> VerifiedSnapshot:
    raw_dir = Path(raw_dir)
    manifest_path = raw_dir / data.MANIFEST_NAME
    if not manifest_path.is_file():
        raise LoaderError(f"{manifest_path}: no manifest; the download did not finish")
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    start, end = date.fromisoformat(manifest["start"]), date.fromisoformat(manifest["end"])
    specs = {s.name: s for s in data.specs(start, end)}
    entries = manifest.get("series", {})

    problems: list[str] = []
    missing = sorted(set(specs) - set(entries))
    if missing:
        problems.append(f"required series missing from manifest: {', '.join(missing)}")

    frames: dict[str, pd.DataFrame] = {}
    hashes: dict[str, str] = {}
    for name in sorted(set(specs) & set(entries)):
        entry, spec = entries[name], specs[name]
        expected = entry.get("sha256")
        if not isinstance(expected, str) or not SHA_RE.fullmatch(expected):
            problems.append(f"{name}: manifest has no valid SHA256 ({expected!r})")
            continue
        path = raw_dir / entry["file"]
        if not path.is_file():
            problems.append(f"{name}: {entry['file']} is missing")
            continue
        raw = path.read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected:
            problems.append(f"{name}: SHA256 mismatch (manifest {expected[:12]}…, file {actual[:12]}…)")
            continue
        if not raw.strip():
            problems.append(f"{name}: {entry['file']} is empty")
            continue
        try:
            frame = data.read_series(spec, raw)
            coverage = data.check_series(spec, frame, start, end)
        except Exception as exc:  # noqa: BLE001 - every parse/coverage failure is reported
            problems.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        recorded = {k: entry.get(k) for k in ("rows", "first", "last")}
        if coverage != recorded:
            problems.append(f"{name}: file covers {coverage}, manifest recorded {recorded} (truncated?)")
            continue
        frames[name] = frame
        hashes[name] = actual

    if problems:
        raise LoaderError(f"snapshot {raw_dir} refused:\n  " + "\n  ".join(problems))
    return VerifiedSnapshot(
        raw_dir=raw_dir,
        manifest=manifest,
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        frames=frames,
        file_sha256=hashes,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", type=Path, default=config.RAW_DIR)
    args = parser.parse_args(argv)
    try:
        snap = verify_snapshot(args.raw_dir)
    except config.PipelineError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"verified {len(snap.frames)} series, manifest {snap.manifest_sha256[:12]}…, fixture={snap.is_fixture}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
