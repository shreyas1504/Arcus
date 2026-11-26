"""Decide whether a rebuilt library may be proposed, and write the pin change for its PR.

    python -m pipelines.publish decide          # reads reports/status.json and $PUBLISH
    python -m pipelines.publish pin --version 2 --sha256 <hex>

`decide` never publishes anything itself. It prints (and writes to $GITHUB_OUTPUT when
set) `publish=true|false` plus the reason. It says true only when ALL of these hold:
- PUBLISH is exactly "true" (the workflow input or repo variable; default false) (E14)
- every step in pipelines.run.STEPS recorded ok in this run, in this run's status (E13)
- the snapshot was a live download, not a fixture, and the embedder was ONNX BGE
- dbt source freshness passed, so the data is current (E8)
- the packed members differ from the pinned live release (an unchanged rebuild is not
  worth a release; E12 means unchanged inputs give unchanged members)

`pin` edits only the two defaults in scenario/fetch_assets.py (ASSET_URL, ASSET_SHA256).
The workflow commits that on a new branch and opens a pull request. The live app keeps
using the old pin until a person merges it: nothing flips silently.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from pipelines import config

FETCH_ASSETS = config.ROOT / "scenario" / "fetch_assets.py"
REPO_URL = "https://github.com/shreyas1504/Arcus"
URL_RE = re.compile(
    r'(ASSET_URL = os\.getenv\(\s*"SCENARIO_ASSET_URL",\s*")'
    r"(https://github\.com/[^\"]+/releases/download/scenario-assets-v(\d+)/arcus-scenario-assets-v(\d+)\.tar\.gz)"
    r'(",\s*\))'
)
SHA_RE = re.compile(r'(ASSET_SHA256 = os\.getenv\(\s*"SCENARIO_ASSET_SHA256",\s*")([0-9a-f]{64})(",\s*\))')


def release_url(version: int) -> str:
    return f"{REPO_URL}/releases/download/scenario-assets-v{version}/arcus-scenario-assets-v{version}.tar.gz"


def current_pin(source: Path = FETCH_ASSETS) -> dict:
    """The committed default pin (ignores SCENARIO_ASSET_* overrides in the environment)."""
    text = Path(source).read_text()
    url, sha = URL_RE.search(text), SHA_RE.search(text)
    if not url or not sha or url.group(3) != url.group(4):
        raise config.PipelineError(f"cannot find a well-formed ASSET_URL / ASSET_SHA256 pin in {source}")
    return {"url": url.group(2), "version": int(url.group(3)), "sha256": sha.group(2)}


def write_pin(version: int, sha256: str, target: Path = FETCH_ASSETS) -> dict:
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise config.PipelineError(f"not a SHA256: {sha256!r}")
    text = Path(target).read_text()
    before = current_pin(target)
    if version <= before["version"]:
        raise config.PipelineError(f"version {version} is not newer than the pinned v{before['version']}")
    text = URL_RE.sub(lambda m: m.group(1) + release_url(version) + m.group(5), text, count=1)
    text = SHA_RE.sub(lambda m: m.group(1) + sha256 + m.group(3), text, count=1)
    Path(target).write_text(text)
    return {"before": before, "after": current_pin(target)}


def decide(status: dict, publish_flag: str | None) -> dict:
    from pipelines.run import STEPS

    steps = status.get("steps", {})
    pack = steps.get("pack", {}).get("detail", {})
    decision = {
        "publish": False,
        "artifact_only": True,
        "reason": "",
        "version": pack.get("version"),
        "tag": f"scenario-assets-v{pack['version']}" if pack.get("version") else None,
        "archive": pack.get("archive"),
        "sha256": pack.get("sha256"),
    }

    failed = [name for name in STEPS if not steps.get(name, {}).get("ok")]
    if failed:
        decision["reason"] = f"gates not green: {', '.join(failed)}"
    elif status.get("source") != "live" or steps["verify"]["detail"].get("fixture"):
        decision["reason"] = "fixture snapshot: CI artifact only, never published"
    elif not str(steps["build_library"]["detail"].get("embedder", "")).startswith("onnx:"):
        decision["reason"] = "library not embedded with the ONNX BGE model"
    elif not steps["compare"]["detail"].get("changed"):
        decision["reason"] = "rebuilt members are identical to the pinned release: nothing to publish"
    elif (publish_flag or "").strip().lower() != "true":
        decision["reason"] = "PUBLISH is not true: CI artifact only, live pin unchanged"
    else:
        decision.update(publish=True, artifact_only=False, reason="all gates green and PUBLISH=true")
    return decision


def _github_output(values: dict) -> None:
    path = os.getenv("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a") as handle:
        for key, value in values.items():
            text = json.dumps(value) if isinstance(value, (dict, list)) else ("" if value is None else str(value).lower() if isinstance(value, bool) else str(value))
            handle.write(f"{key}={text}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("decide")
    pin = sub.add_parser("pin")
    pin.add_argument("--version", type=int, required=True)
    pin.add_argument("--sha256", required=True)
    sub.add_parser("current")
    args = parser.parse_args(argv)

    if args.command == "current":
        print(json.dumps(current_pin()))
        return 0
    if args.command == "pin":
        print(json.dumps(write_pin(args.version, args.sha256), indent=1))
        return 0
    from pipelines.run import read_status

    decision = decide(read_status(), os.getenv("PUBLISH"))
    _github_output(decision)
    print(json.dumps(decision, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
