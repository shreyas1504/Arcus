"""Scenario Lab price cache (one full history per ticker per day) and its warm-up."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from backend.routers import scenario as router
from scenario import engine as E

TODAY = date(2026, 11, 25)


def _history(ticker: str, start: date, end: date) -> pd.Series | None:
    if ticker == "NONE":
        return None
    index = pd.bdate_range(start, end)
    return pd.Series(range(len(index)), index=index, dtype=float)


@pytest.fixture
def downloads(monkeypatch):
    calls: list[tuple[str, date, date]] = []

    def fake(ticker, start, end):
        calls.append((ticker, start, end))
        return _history(ticker, start, end)

    monkeypatch.setattr(E, "_download_adjusted_close", fake)
    monkeypatch.setattr(E, "_lookup_sector", lambda ticker: None)
    monkeypatch.setattr(E, "_price_cache", {})
    monkeypatch.setattr(E, "_sector_cache", {})
    return calls


def test_a_different_start_date_reuses_the_cached_history(downloads):
    first = E.yahoo_adjusted_closes(["AAA", "BBB"], date(2000, 3, 1), TODAY)
    second = E.yahoo_adjusted_closes(["AAA", "BBB"], date(1999, 4, 1), TODAY)  # an earlier event
    assert [c[0] for c in downloads] == ["AAA", "BBB"]  # one download each, not two
    assert first.index[0] >= pd.Timestamp(2000, 3, 1) and second.index[0] >= pd.Timestamp(1999, 4, 1)
    assert second.index[0] < first.index[0]
    # The later-start frame is exactly the earlier one cut at its start date.
    pd.testing.assert_frame_equal(first, second[second.index >= first.index[0]])
    assert all(start == E.HISTORY_START for _, start, _ in downloads)


def test_sliced_history_equals_a_direct_download_from_that_start(downloads):
    start = date(2015, 6, 1)
    got = E.yahoo_adjusted_closes(["AAA"], start, TODAY)["AAA"]
    full = _history("AAA", E.HISTORY_START, TODAY)
    pd.testing.assert_series_equal(got, full[full.index >= pd.Timestamp(start)], check_names=False)


def test_unavailable_ticker_is_omitted_and_retried_not_filled(downloads):
    frame = E.yahoo_adjusted_closes(["AAA", "NONE"], date(2020, 1, 1), TODAY)
    assert list(frame.columns) == ["AAA"]
    E.yahoo_adjusted_closes(["AAA", "NONE"], date(2020, 1, 1), TODAY)
    assert [c[0] for c in downloads] == ["AAA", "NONE", "NONE"]


def test_yesterdays_histories_are_dropped(downloads):
    E.yahoo_adjusted_closes(["AAA"], date(2020, 1, 1), date(2026, 11, 24))
    E.yahoo_adjusted_closes(["AAA"], date(2020, 1, 1), TODAY)
    assert set(E._price_cache) == {("AAA", TODAY)}


def test_prefetch_fills_the_cache_the_engine_reads(downloads):
    assert E.prefetch_holdings(["aaa", " brk.b ", "AAA", "NONE"], as_of=TODAY) == ["AAA", "BRK-B"]
    before = len(downloads)
    frame = E.yahoo_adjusted_closes(["AAA", "BRK-B"], date(2001, 1, 1), TODAY)
    assert list(frame.columns) == ["AAA", "BRK-B"]
    assert [c[0] for c in downloads[before:]] == []  # nothing downloaded again


def test_prefetch_never_raises(monkeypatch):
    monkeypatch.setattr(E, "_histories", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("yahoo down")))
    assert E.prefetch_holdings(["AAA"]) == []


def test_background_prefetch_only_when_enabled_and_once_per_portfolio(monkeypatch):
    ran: list[list[str]] = []
    monkeypatch.setattr(E, "prefetch_holdings", lambda tickers, as_of=None: ran.append(list(tickers)) or [])
    monkeypatch.setattr(router, "_prefetching", set())

    monkeypatch.setenv("SCENARIO_ENABLED", "false")
    assert router.prefetch_in_background(["AAA"], delay=0) is False

    monkeypatch.setenv("SCENARIO_ENABLED", "true")
    assert router.prefetch_in_background([], delay=0) is False
    assert router.prefetch_in_background(["bbb", "AAA"], delay=30) is True
    assert router.prefetch_in_background(["AAA", "BBB"], delay=30) is False  # already scheduled
    monkeypatch.setattr(router, "_prefetching", set())
    assert router.prefetch_in_background(["bbb", "AAA"], delay=0) is True
    for _ in range(100):
        if ran:
            break
        __import__("time").sleep(0.01)
    assert ran == [["AAA", "BBB"]]
