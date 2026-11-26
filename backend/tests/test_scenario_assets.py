"""Scenario Lab deploy assets (PLAN Step 7, C6): what Render downloads at build time."""

from __future__ import annotations

import hashlib
import os
import re
import tarfile
from pathlib import Path

import pytest

from scenario import engine, fetch_assets

ROOT = Path(__file__).resolve().parents[2]
# The archive the pin was taken from, when it is on disk: named after the pinned URL, or
# SCENARIO_LOCAL_ARCHIVE (the rebuild workflow points it at the archive it just built).
LOCAL_ARCHIVE = Path(
    os.getenv("SCENARIO_LOCAL_ARCHIVE", str(ROOT / "scenario/raw/release" / fetch_assets.ASSET_URL.rsplit("/", 1)[-1]))
)


def test_archive_members_are_what_the_engine_loads():
    assert set(fetch_assets.MEMBERS) == {"library.npz", "library.json", "factor_history.npz", "calibration.json"}
    # The engine reads calibration.json from its assets folder first.
    assert "calibration.json" in engine._calibration_path.__code__.co_consts


def test_render_points_the_engine_where_the_fetcher_unpacks():
    render = (ROOT / "render.yaml").read_text()
    match = re.search(r"key: SCENARIO_ASSETS_DIR\s+value: (\S+)", render)
    assert match and Path(match.group(1)) == Path("scenario/assets")
    assert "SCENARIO_DATA_DIR" not in render  # so the fetcher keeps its default, scenario/assets


def test_release_url_is_the_pinned_release():
    # scenario-assets-vN/arcus-scenario-assets-vN.tar.gz, the same N twice; v1 was the first.
    match = re.fullmatch(
        r"https://github\.com/shreyas1504/Arcus/releases/download/scenario-assets-v(\d+)/arcus-scenario-assets-v(\d+)\.tar\.gz",
        fetch_assets.ASSET_URL,
    )
    assert match and match.group(1) == match.group(2) and int(match.group(1)) >= 1


def test_render_build_fetches_scenario_assets_and_keeps_the_feature_on():
    render = (ROOT / "render.yaml").read_text()
    assert "python -m scenario.fetch_assets" in render
    assert re.search(r'key: SCENARIO_ENABLED\s+value: "true"', render)


def test_sha256_is_pinned_and_matches_the_built_archive():
    if not fetch_assets.ASSET_SHA256:
        pytest.skip("SHA256 is pinned when scenario-assets-v1 is published (C6, needs the user's OK)")
    assert re.fullmatch(r"[0-9a-f]{64}", fetch_assets.ASSET_SHA256)
    if LOCAL_ARCHIVE.exists():
        assert hashlib.sha256(LOCAL_ARCHIVE.read_bytes()).hexdigest() == fetch_assets.ASSET_SHA256


def test_local_archive_contains_exactly_the_members():
    if not LOCAL_ARCHIVE.exists():
        pytest.skip("no locally built archive (CI)")
    with tarfile.open(LOCAL_ARCHIVE) as archive:
        assert sorted(archive.getnames()) == sorted(fetch_assets.MEMBERS)
