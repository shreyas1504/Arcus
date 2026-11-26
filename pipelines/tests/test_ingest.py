"""Ingest edge cases E1-E5: raw files -> verified snapshot -> Postgres staging."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone

import pytest
import requests

from pipelines import fixtures
from pipelines.loaders import download, staging
from pipelines.loaders.verify import LoaderError, verify_snapshot
from scenario import data

END = date(2026, 11, 20)


def _manifest(raw):
    return json.loads((raw / "manifest.json").read_text())


def _rewrite_manifest(raw, manifest):
    (raw / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")


def test_fixture_snapshot_verifies(snapshot):
    snap = verify_snapshot(snapshot)
    assert snap.is_fixture
    assert set(snap.frames) == {s.name for s in data.specs(data.START, END)}


# --------------------------------------------------------------------------- E1


def test_e01_wrong_sha256_is_refused(snapshot):
    manifest = _manifest(snapshot)
    spy = snapshot / manifest["series"]["SPY"]["file"]
    spy.write_bytes(spy.read_bytes().replace(b"\n2010-01-04,", b"\n2010-01-04,9", 1))  # one edited bar
    with pytest.raises(LoaderError, match="SPY: SHA256 mismatch"):
        verify_snapshot(snapshot)


@pytest.mark.parametrize("bad", [None, "", "abc123", "Z" * 64])
def test_e01_missing_or_malformed_sha256_is_refused(snapshot, bad):
    manifest = _manifest(snapshot)
    if bad is None:
        del manifest["series"]["DGS10"]["sha256"]
    else:
        manifest["series"]["DGS10"]["sha256"] = bad
    _rewrite_manifest(snapshot, manifest)
    with pytest.raises(LoaderError, match="DGS10: manifest has no valid SHA256"):
        verify_snapshot(snapshot)


def test_e01_missing_manifest_is_refused(snapshot):
    (snapshot / "manifest.json").unlink()
    with pytest.raises(LoaderError, match="no manifest"):
        verify_snapshot(snapshot)


# --------------------------------------------------------------------------- E2


def test_e02_partial_download_is_recorded_and_nothing_is_swapped_in(data_dir):
    raw = data_dir / "raw"
    fixtures.make_snapshot(raw, end=END)  # the last good snapshot
    before = (raw / "manifest.json").read_bytes()

    def flaky(spec, start, end):
        if spec.name in ("SPY", "DGS10"):
            raise data.DownloadError(f"{spec.name} unavailable")
        return fixtures.synthetic_bytes(spec, start, end)

    report = download.run_download(raw, end=END, fetch=flaky)
    assert report["ok"] is False
    assert report["required_missing"] == ["DGS10", "SPY"]
    assert report["series"]["SPY"] == {"status": "failed", "reason": "SPY unavailable"}
    assert report["series"]["XLK"]["status"] == "ok"
    saved = json.loads((data_dir / "reports" / "download_report.json").read_text())
    assert saved["required_missing"] == ["DGS10", "SPY"]
    # The previous snapshot is untouched and no half-new directory is left behind.
    assert (raw / "manifest.json").read_bytes() == before
    assert not raw.with_name("raw.incoming").exists()


def test_e02_required_series_missing_from_manifest_is_refused(snapshot):
    manifest = _manifest(snapshot)
    del manifest["series"]["SPY"]
    del manifest["series"]["DCOILBRENTEU"]
    _rewrite_manifest(snapshot, manifest)
    with pytest.raises(LoaderError, match="required series missing from manifest: DCOILBRENTEU, SPY"):
        verify_snapshot(snapshot)


def test_e02_successful_download_swaps_in_atomically(data_dir):
    raw = data_dir / "raw"
    report = download.run_download(raw, end=END, fetch=lambda s, a, b: fixtures.synthetic_bytes(s, a, b))
    assert report["ok"] and report["required_missing"] == []
    assert all(v["status"] == "ok" for v in report["series"].values())
    verify_snapshot(raw)


# --------------------------------------------------------------------------- E3


def test_e03_empty_file_is_refused(snapshot):
    manifest = _manifest(snapshot)
    entry = manifest["series"]["XLE"]
    (snapshot / entry["file"]).write_bytes(b"")
    entry["sha256"] = hashlib.sha256(b"").hexdigest()  # even with a matching hash
    _rewrite_manifest(snapshot, manifest)
    with pytest.raises(LoaderError, match="XLE: .* is empty"):
        verify_snapshot(snapshot)


def test_e03_truncated_file_is_refused_even_with_a_matching_hash(snapshot):
    manifest = _manifest(snapshot)
    entry = manifest["series"]["SPY"]
    path = snapshot / entry["file"]
    lines = path.read_bytes().splitlines(keepends=True)
    truncated = b"".join(lines[: len(lines) - 200])  # the last 200 bars cut off
    path.write_bytes(truncated)
    entry["sha256"] = hashlib.sha256(truncated).hexdigest()
    _rewrite_manifest(snapshot, manifest)
    with pytest.raises(LoaderError, match="SPY: "):
        verify_snapshot(snapshot)


def test_e03_cut_mid_line_is_refused(snapshot):
    manifest = _manifest(snapshot)
    entry = manifest["series"]["VIXCLS"]
    path = snapshot / entry["file"]
    raw = path.read_bytes()
    cut = raw[: len(raw) // 2 + 3]
    path.write_bytes(cut)
    entry["sha256"] = hashlib.sha256(cut).hexdigest()
    _rewrite_manifest(snapshot, manifest)
    with pytest.raises(LoaderError, match="VIXCLS"):
        verify_snapshot(snapshot)


# --------------------------------------------------------------------------- E4


def test_e04_staging_rows_are_deterministic(snapshot):
    snap = verify_snapshot(snapshot)
    at = datetime(2026, 11, 20, tzinfo=timezone.utc)
    first, second = staging.build_rows(snap, loaded_at=at), staging.build_rows(snap, loaded_at=at)
    assert first == second
    counts = first.counts()
    assert counts["raw_manifest"] == 17 and counts["raw_events"] >= 140
    # FRED's "." holiday prints are kept as NULL rows, not dropped or filled.
    assert any(r[0] == "DGS10" and r[3] is None for r in first.factor_series)


def _table_digest(conn) -> dict[str, tuple]:
    out = {}
    for table, order in (("raw_prices", "ticker, date"), ("raw_factor_series", "series, field, date"),
                         ("raw_events", "source_file, line_no"), ("raw_manifest", "series")):
        row = conn.execute(
            f"select count(*), md5(string_agg(t::text, '|' order by {order})) from raw.{table} t"
        ).fetchone()
        out[table] = row
    return out


def test_e04_loading_twice_leaves_identical_tables(snapshot, pg):
    snap = verify_snapshot(snapshot)
    at = datetime(2026, 11, 20, tzinfo=timezone.utc)
    rows = staging.build_rows(snap, loaded_at=at)
    staging.load(pg, rows, snap.manifest_sha256, at)
    first = _table_digest(pg)
    staging.load(pg, rows, snap.manifest_sha256, at)
    assert _table_digest(pg) == first
    assert first["raw_prices"][0] == len(rows.prices)
    logs = pg.execute("select count(*) from raw.raw_load_log where manifest_sha256 = %s", (snap.manifest_sha256,)).fetchone()[0]
    assert logs >= 2  # the audit log grows; the data does not


def test_e04_failed_load_keeps_the_previous_tables(snapshot, pg):
    snap = verify_snapshot(snapshot)
    at = datetime(2026, 11, 20, tzinfo=timezone.utc)
    rows = staging.build_rows(snap, loaded_at=at)
    staging.load(pg, rows, snap.manifest_sha256, at)
    before = _table_digest(pg)
    broken = staging.StagingRows(rows.manifest, rows.prices + [rows.prices[0]], rows.factor_series, rows.events)
    with pytest.raises(Exception, match="duplicate key"):
        staging.load(pg, broken, snap.manifest_sha256, at)
    pg.rollback()
    assert _table_digest(pg) == before


# --------------------------------------------------------------------------- E5


def test_e05_timeouts_are_retried_then_fail_red(data_dir, monkeypatch):
    calls = []
    monkeypatch.setattr(data.time, "sleep", lambda s: None)

    def timeout(url):
        calls.append(url)
        raise requests.Timeout("read timed out")

    monkeypatch.setattr(data, "_http_get", timeout)

    def fetch(spec, start, end):
        if spec.source == "yfinance":
            return fixtures.synthetic_bytes(spec, start, end)
        return data.fetch_raw(spec, start, end)  # the real retry path, network replaced

    report = download.run_download(data_dir / "raw", end=END, fetch=fetch)
    non_yahoo = [s for s in data.specs(data.START, END) if s.source != "yfinance"]
    assert len(calls) == data.RETRIES * len(non_yahoo)
    assert report["ok"] is False
    assert report["required_missing"] == sorted(s.name for s in non_yahoo)
    assert "read timed out" in report["series"]["DGS10"]["reason"]
    assert not (data_dir / "raw" / "manifest.json").exists()


def test_e05_download_cli_exits_non_zero(data_dir, monkeypatch):
    monkeypatch.setattr(download, "run_download", lambda *a, **k: {"ok": False, "required_missing": ["SPY"], "series": {}})
    assert download.main(["--raw-dir", str(data_dir / "raw")]) == 1
