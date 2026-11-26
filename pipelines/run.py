"""The Scenario Lab rebuild, one step at a time. Airflow, GitHub Actions and a laptop all
run these same steps; nothing is defined twice.

    python -m pipelines.run all --source fixture     # offline: synthetic snapshot, stub embedder
    python -m pipelines.run all --source live        # real download, ONNX embedder
    python -m pipelines.run step dbt_build           # one step (what each Airflow task runs)
    python -m pipelines.run list

Steps, in order (STEPS). `all` stops at the first failure, so a red dbt test means no
library build, no pack and nothing to publish (E13).

  acquire          live: scenario.data download (pipelines.loaders.download); fixture: pipelines.fixtures
  verify           SHA256 + coverage of every file against manifest.json (E1, E3)
  events_gate      backend/tests/test_scenario_events.py, unchanged (E10)
  load             Postgres staging, one transaction (E4)
  dbt_build        dbt seed + run + test: marts and every data test (E6-E9)
  dbt_freshness    dbt source freshness on the snapshot end date (E8)
  build_library    python -m scenario.build_library, unchanged (fixture: same functions, stub embedder)
  parity           marts == the arrays build_library wrote (float32, NaN == NULL)
  calibration_gate the frozen scenario/eval/calibration.json still applies (same holdout ids)
  pack             python -m scenario.fetch_assets --pack, unchanged (E11)
  compare          member SHA256s vs the pinned live release (live only)

Every step records its result in pipelines/.data/reports/status.json, which
pipelines.publish reads to decide whether a release may be proposed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

from pipelines import config

STEPS = (
    "acquire",
    "verify",
    "events_gate",
    "load",
    "dbt_build",
    "dbt_freshness",
    "build_library",
    "parity",
    "calibration_gate",
    "pack",
    "compare",
)
SOURCES = ("fixture", "live")
MEMBERS = ("library.npz", "library.json", "factor_history.npz", "calibration.json")


class StepFailed(config.PipelineError):
    pass


# --------------------------------------------------------------------------- status


def read_status() -> dict:
    if config.STATUS_PATH.is_file():
        return json.loads(config.STATUS_PATH.read_text())
    return {"steps": {}}


def write_status(status: dict) -> None:
    path = config.guard_output(config.STATUS_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(status, indent=1, sort_keys=True) + "\n")
    tmp.replace(path)


def _source() -> str:
    source = read_status().get("source")
    if source not in SOURCES:
        raise StepFailed("no source recorded; run the acquire step first")
    return source


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _run(cmd: list[str], **kwargs) -> None:
    print("+ " + " ".join(cmd), flush=True)
    env = {**os.environ, "PYTHONPATH": str(config.ROOT), **kwargs.pop("env", {})}
    result = subprocess.run(cmd, cwd=config.ROOT, env=env, **kwargs)
    if result.returncode != 0:
        raise StepFailed(f"{Path(cmd[0]).name} {' '.join(cmd[1:3])} exited {result.returncode}")


def dbt_executable() -> str:
    explicit = os.getenv("DBT_BIN")
    if explicit:
        return explicit
    beside = Path(sys.executable).with_name("dbt")
    if beside.exists():
        return str(beside)
    found = shutil.which("dbt")
    if not found:
        raise StepFailed("dbt not found: install pipelines/requirements.txt or set DBT_BIN")
    return found


def dbt_env() -> dict[str, str]:
    """dbt writes its target/, logs/ and partial-parse state under pipelines/.data, never the repo."""
    base = config.DATA_DIR / "dbt"
    return {"DBT_TARGET_PATH": str(base / "target"), "DBT_LOG_PATH": str(base / "logs"),
            "DBT_PACKAGES_INSTALL_PATH": str(base / "packages")}


def _dbt(*args: str) -> None:
    _run([dbt_executable(), *args, "--project-dir", str(config.DBT_DIR), "--profiles-dir", str(config.DBT_DIR)],
         env=dbt_env())


# --------------------------------------------------------------------------- steps


def step_acquire(source: str, end: date | None = None) -> dict:
    raw = config.guard_output(config.RAW_DIR)
    if source == "fixture":
        from pipelines import fixtures

        if raw.exists():
            shutil.rmtree(raw)
        manifest = fixtures.make_snapshot(raw, end=end)
        return {"series": len(manifest["series"]), "end": manifest["end"], "fixture": True}
    from pipelines.loaders.download import run_download

    report = run_download(raw, end=end)
    if not report["ok"]:
        raise StepFailed(f"download failed; required series missing: {', '.join(report['required_missing'])}")
    return {"series": len(report["series"]), "end": report["end"], "fixture": False}


def step_verify() -> dict:
    from pipelines.loaders.verify import verify_snapshot

    snap = verify_snapshot(config.RAW_DIR)
    if snap.is_fixture != (_source() == "fixture"):
        raise StepFailed(f"snapshot fixture={snap.is_fixture} does not match source {_source()}")
    return {"manifest_sha256": snap.manifest_sha256, "series": len(snap.frames), "fixture": snap.is_fixture}


def step_events_gate() -> dict:
    _run(
        [sys.executable, "-m", "pytest", "backend/tests/test_scenario_events.py", "-q", "-p", "no:cacheprovider"],
        env={"SCENARIO_REQUIRE_VERIFIED": "1"},
    )
    return {"test": "backend/tests/test_scenario_events.py"}


def step_load() -> dict:
    from pipelines.loaders.staging import run_load

    return {"rows": run_load(config.RAW_DIR)}


def step_dbt_build() -> dict:
    _dbt("build", "--fail-fast")
    # Keep the build's results: `dbt source freshness` overwrites run_results.json next.
    target = config.DATA_DIR / "dbt" / "target"
    results = json.loads((target / "run_results.json").read_text())
    shutil.copyfile(target / "run_results.json", target / "dbt_build_results.json")
    counts: dict[str, int] = {}
    for r in results["results"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"command": "dbt build", "nodes": len(results["results"]), "status_counts": counts}


def step_dbt_freshness() -> dict:
    _dbt("source", "freshness")
    return {"command": "dbt source freshness"}


def _hash_embedder(texts: list[str]):
    """Fixture runs only: a deterministic stand-in for BGE. Never publishable."""
    import numpy as np

    out = []
    for text in texts:
        seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "little")
        out.append(np.random.default_rng(seed).normal(size=384))
    return np.asarray(out, dtype=np.float32)


def ensure_embedder() -> Path:
    """The BGE ONNX model the API uses: RESEARCH_EMBEDDER_DIR / research/data if present,
    else the model member of the pinned research release, fetched into pipelines/.data."""
    from research import embedder

    model_dir = Path(os.getenv("RESEARCH_EMBEDDER_DIR", str(embedder.DEFAULT_MODEL_DIR)))
    if (model_dir / "model.onnx").is_file():
        return model_dir.resolve()
    from research import fetch_assets as research_assets

    target = config.guard_output(config.DATA_DIR / "research")
    research_assets.fetch(target, members=("bge-small-en-v1.5-onnx",))
    return target / "bge-small-en-v1.5-onnx"


def step_build_library() -> dict:
    from scenario import build_library, data

    assets = config.guard_output(config.ASSETS_DIR)
    report = config.guard_output(config.REPORTS_DIR / "build_report.md")
    if assets.exists():
        shutil.rmtree(assets)
    if _source() == "live":
        _run([sys.executable, "-m", "scenario.build_library",
              "--raw", str(config.RAW_DIR), "--out", str(assets), "--report", str(report)],
             env={"RESEARCH_EMBEDDER_DIR": str(ensure_embedder())})
        embedder = "onnx:" + build_library.EMBEDDING_MODEL
    else:
        _, frames = data.load_snapshot(config.RAW_DIR)
        manifest_sha = _sha(config.RAW_DIR / data.MANIFEST_NAME)
        library = build_library.build(frames, build_library.load_events(config.EVENTS_DIR), _hash_embedder)
        hashes = build_library.write(library, assets, manifest_sha256=manifest_sha)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(build_library.report(library, hashes))
        embedder = "fixture-hash"
    meta = json.loads((assets / "library.json").read_text())
    return {
        "embedder": embedder,
        "events": len(meta["events"]),
        "built_from_manifest_sha256": meta["built_from_manifest_sha256"],
        "files": {name: _sha(assets / name) for name in ("library.npz", "factor_history.npz", "library.json")},
    }


def step_parity() -> dict:
    from pipelines import parity

    with config.connect() as conn:
        result = parity.check(conn, config.ASSETS_DIR)
    if result["mismatches"]:
        raise StepFailed("warehouse and library disagree:\n  " + "\n  ".join(result["mismatches"][:20]))
    status = read_status()
    built = status["steps"].get("build_library", {}).get("detail", {})
    verified = status["steps"].get("verify", {}).get("detail", {})
    if built.get("built_from_manifest_sha256") != verified.get("manifest_sha256"):
        raise StepFailed("library was built from a different snapshot than the one loaded and tested")
    return result


def holdout_ids_sha256(library_json: Path) -> str:
    """scenario.backtest.holdout_ids_hash, read from library.json instead of engine.Library."""
    events = json.loads(Path(library_json).read_text())["events"]
    ids = sorted(e["id"] for e in events if e["split"] == "holdout")
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def step_calibration_gate() -> dict:
    from scenario import build_library, engine

    calibration = json.loads(config.CALIBRATION.read_text())
    built = holdout_ids_sha256(config.ASSETS_DIR / "library.json")
    if built != calibration["holdout_ids_sha256"]:
        raise StepFailed(
            "the rebuilt library's holdout events differ from the ones scenario/eval/calibration.json "
            "was measured on; the frozen calibration does not apply (re-run the backtest by hand)"
        )
    target = config.guard_output(config.ASSETS_DIR / "calibration.json")
    shutil.copyfile(config.CALIBRATION, target)
    engine.load_calibration(target)  # the engine's own validation
    library = build_library.load_library(config.ASSETS_DIR)  # the engine's own loader
    return {"holdout_ids_sha256": built, "calibration_stage": calibration.get("stage"),
            "calibration_version": calibration.get("version"), "events_loaded": len(library.events)}


def next_version() -> int:
    from pipelines.publish import current_pin

    return current_pin()["version"] + 1


def step_pack() -> dict:
    version = next_version()
    dist = config.guard_output(config.DIST_DIR)
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir(parents=True)
    archive = dist / f"arcus-scenario-assets-v{version}.tar.gz"
    _run([sys.executable, "-m", "scenario.fetch_assets", "--data-dir", str(config.ASSETS_DIR), "--pack", str(archive)])
    members = {name: _sha(config.ASSETS_DIR / name) for name in MEMBERS}
    return {"version": version, "archive": str(archive), "sha256": _sha(archive), "members": members}


def step_compare() -> dict:
    if _source() != "live":
        return {"skipped": "fixture build: never compared, never published", "changed": None}
    from scenario import fetch_assets

    with tempfile.TemporaryDirectory() as tmp:
        fetch_assets.fetch(Path(tmp), fetch_assets.ASSET_URL, fetch_assets.ASSET_SHA256)
        live = {name: _sha(Path(tmp) / name) for name in MEMBERS}
    built = read_status()["steps"]["pack"]["detail"]["members"]
    changed = sorted(name for name in MEMBERS if live[name] != built[name])
    return {"live_url": fetch_assets.ASSET_URL, "live_members": live, "changed_members": changed, "changed": bool(changed)}


# --------------------------------------------------------------------------- driver


def run_step(name: str, *, source: str | None = None, end: date | None = None) -> dict:
    if name not in STEPS:
        raise SystemExit(f"unknown step {name!r}; steps: {', '.join(STEPS)}")
    if name == "acquire":
        if source not in SOURCES:
            raise SystemExit(f"acquire needs --source {'|'.join(SOURCES)}")
        # A new run: earlier results must not leak into this run's publish decision.
        write_status({"source": source, "started_at": _now(), "steps": {}})
    status = read_status()
    started = time.monotonic()
    try:
        detail = step_acquire(source, end) if name == "acquire" else globals()[f"step_{name}"]()
    except Exception as exc:
        status = read_status()
        status["steps"][name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "seconds": round(time.monotonic() - started, 1)}
        write_status(status)
        raise
    status = read_status()
    status["steps"][name] = {"ok": True, "detail": detail, "seconds": round(time.monotonic() - started, 1)}
    write_status(status)
    print(f"ok {name} ({status['steps'][name]['seconds']}s)", flush=True)
    return detail


def run_all(source: str, end: date | None = None, *, steps: tuple[str, ...] = STEPS) -> bool:
    for name in steps:
        try:
            run_step(name, source=source, end=end)
        except Exception as exc:  # noqa: BLE001 - reported, and nothing after it runs
            print(f"FAILED {name}: {exc}", file=sys.stderr, flush=True)
            skipped = list(steps[steps.index(name) + 1 :])
            if skipped:
                print(f"not run: {', '.join(skipped)}", file=sys.stderr)
            return False
    return True


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    every = sub.add_parser("all")
    every.add_argument("--source", choices=SOURCES, required=True)
    every.add_argument("--end", type=date.fromisoformat, default=None)
    one = sub.add_parser("step")
    one.add_argument("name", choices=STEPS)
    one.add_argument("--source", choices=SOURCES, default=None)
    one.add_argument("--end", type=date.fromisoformat, default=None)
    sub.add_parser("list")
    args = parser.parse_args(argv)
    if args.command == "list":
        print("\n".join(STEPS))
        return 0
    if args.command == "all":
        return 0 if run_all(args.source, args.end) else 1
    try:
        run_step(args.name, source=args.source, end=args.end)
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED {args.name}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
