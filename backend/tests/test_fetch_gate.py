"""Yahoo downloads: in-process first, one clean subprocess at a time as the fallback.

(Memory and speed on the 0.1 CPU / 512 MB Render instance.)
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime

import pandas as pd
import pytest

from backend.data import fetcher, yf_fetch

PRICES = {"frames": {"AAA": [[1700000000000, 10.0], [1700086400000, 11.0]]}, "errors": {}}


@pytest.fixture(autouse=True)
def _clear_caches():
    for cache in (fetcher._price_cache, fetcher._benchmark_cache, fetcher._ohlcv_cache,
                  fetcher._earnings_cache, fetcher._earnings_ticker_cache):
        cache.clear()
    yield


def _no_subprocess(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("a subprocess was started")

    monkeypatch.setattr(fetcher.subprocess, "run", boom)


def test_download_runs_in_process_without_a_subprocess(monkeypatch):
    _no_subprocess(monkeypatch)
    monkeypatch.setattr(yf_fetch, "run", lambda kind, *args: PRICES)
    frame, errors = fetcher.download_prices(["AAA"], "2023-11-14", "2023-11-16")
    assert list(frame.columns) == ["AAA"] and frame["AAA"].tolist() == [10.0, 11.0] and errors == {}


@pytest.mark.parametrize("in_process", [{"frames": {}, "errors": {"AAA": "empty response"}}, RuntimeError("rate limited")])
def test_empty_or_failed_in_process_download_falls_back_to_a_clean_subprocess(monkeypatch, in_process):
    def run(kind, *args):
        if isinstance(in_process, Exception):
            raise in_process
        return in_process

    calls = []

    def fake_subprocess(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(PRICES), stderr="")

    monkeypatch.setattr(yf_fetch, "run", run)
    monkeypatch.setattr(fetcher.subprocess, "run", fake_subprocess)
    frame, _ = fetcher.download_prices(["AAA"], "2023-11-14", "2023-11-16")
    assert frame["AAA"].tolist() == [10.0, 11.0]
    (cmd,) = calls
    assert cmd[1:4] == ["-m", "backend.data.yf_fetch", "prices"]
    assert json.loads(cmd[4]) == [["AAA"], "2023-11-14", "2023-11-16"]


def test_nothing_is_substituted_when_both_paths_fail(monkeypatch):
    empty = {"frames": {}, "errors": {"AAA": "empty response"}}
    monkeypatch.setattr(yf_fetch, "run", lambda kind, *args: empty)
    monkeypatch.setattr(fetcher.subprocess, "run",
                        lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(empty), stderr=""))
    frame, errors = fetcher.download_prices(["AAA"], "2023-11-14", "2023-11-16")
    assert frame.empty and errors == {"AAA": "empty response"}


def test_fallback_subprocesses_never_overlap(monkeypatch):
    running, peak = 0, 0
    lock = threading.Lock()

    def fake_run(*args, **kwargs):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return subprocess.CompletedProcess(args, 0, stdout="{}", stderr="")

    monkeypatch.setattr(fetcher.subprocess, "run", fake_run)
    threads = [threading.Thread(target=fetcher._run_fetch_subprocess, args=(["x"],)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak == 1


def test_every_subprocess_goes_through_the_gate():
    source = open(fetcher.__file__).read()
    assert source.count("subprocess.run(") == 1  # only inside _run_fetch_subprocess


def test_earnings_dates_are_reused_per_ticker(monkeypatch):
    _no_subprocess(monkeypatch)
    asked = []

    def run(kind, tickers, limit):
        asked.append(list(tickers))
        return {"dates": {t: ["2026-10-15T08:00:00-04:00"] for t in tickers}, "errors": {}}

    monkeypatch.setattr(yf_fetch, "run", run)
    first, _ = fetcher.get_earnings_dates(["AAA", "BBB"], limit=12)
    second, _ = fetcher.get_earnings_dates(["CCC", "AAA"], limit=12)  # a different portfolio
    assert asked == [["AAA", "BBB"], ["CCC"]]  # AAA was not downloaded again
    assert list(second) == ["CCC", "AAA"] and second["AAA"] == first["AAA"]
    assert isinstance(second["AAA"][0], pd.Timestamp)


def test_yf_fetch_reports_a_failing_ticker_without_inventing_data(monkeypatch):
    import types

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, start, end):
            if self.symbol == "BAD":
                return pd.DataFrame()
            index = pd.DatetimeIndex([datetime(2026, 11, 24), datetime(2026, 11, 25)], tz="America/New_York")
            return pd.DataFrame({"Close": [1.5, 2.5], "Volume": [10, 20]}, index=index)

    monkeypatch.setitem(__import__("sys").modules, "yfinance", types.SimpleNamespace(Ticker=Ticker))
    out = yf_fetch.prices(["GOOD", "BAD"], "2026-11-24", "2026-11-26")
    assert out["errors"] == {"BAD": "empty response"} and list(out["frames"]) == ["GOOD"]
    assert [v for _, v in out["frames"]["GOOD"]] == [1.5, 2.5]
    assert out["frames"]["GOOD"][0][0] == int(pd.Timestamp("2026-11-24", tz="America/New_York").timestamp() * 1000)
    assert yf_fetch.usable("prices", out) and not yf_fetch.usable("prices", {"frames": {}, "errors": {}})
