"""The Yahoo Finance downloads behind backend.data.fetcher, as plain functions.

fetcher runs these inside the server process: no interpreter start-up and no second
copy of pandas in memory, which on a 0.1 CPU / 512 MB instance was most of the wait
and most of the memory spike. Tickers are fetched concurrently (network-bound work).

The same functions are also a command, used by fetcher as a fallback when an
in-process download returns nothing (a fresh process has a clean Yahoo session):

    python -m backend.data.yf_fetch prices '[["AAPL","MSFT"], "2024-01-01", "2025-01-01"]'

Every function returns a JSON-serialisable payload. A ticker that fails is listed
under "errors" and never given a substituted value.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor

MAX_WORKERS = 6


def _ms(index) -> list[int]:
    """Epoch milliseconds for a (possibly tz-aware) DatetimeIndex."""
    return [int(v) for v in index.as_unit("ms").asi8]


def _each(tickers: list[str], fn) -> list[tuple[str, object]]:
    """fn(ticker) for every ticker, concurrently, results in the tickers' order."""
    if not tickers:
        return []

    def safe(ticker: str):
        try:
            return ticker, fn(ticker)
        except Exception as exc:  # noqa: BLE001 - reported per ticker
            return ticker, exc

    with ThreadPoolExecutor(max_workers=min(len(tickers), MAX_WORKERS)) as pool:
        return list(pool.map(safe, tickers))


def prices(tickers: list[str], start: str, end: str) -> dict:
    import yfinance as yf

    def one(ticker: str):
        hist = yf.Ticker(ticker).history(start=start, end=end)
        if hist.empty:
            raise ValueError("empty response")
        if "Close" not in hist.columns:
            raise ValueError(f"unexpected columns: {list(hist.columns)}")
        return [[ts, float(v)] for ts, v in zip(_ms(hist.index), hist["Close"].tolist())]

    result: dict = {"frames": {}, "errors": {}}
    for ticker, value in _each(tickers, one):
        if isinstance(value, Exception):
            result["errors"][ticker] = str(value)
        else:
            result["frames"][ticker] = value
    return result


def benchmark(ticker: str, start: str, end: str) -> dict:
    import yfinance as yf

    try:
        hist = yf.Ticker(ticker).history(start=start, end=end)
        if hist.empty or "Close" not in hist.columns:
            return {"error": "empty or no Close"}
        return {"data": [[ts, float(v)] for ts, v in zip(_ms(hist.index), hist["Close"].tolist())]}
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def ohlcv(tickers: list[str], start: str, end: str) -> dict:
    import yfinance as yf

    def one(ticker: str):
        hist = yf.Ticker(ticker).history(start=start, end=end)
        if hist.empty or "Close" not in hist.columns or "Volume" not in hist.columns:
            raise ValueError("empty response")
        return [
            [ts, float(c), float(v)]
            for ts, c, v in zip(_ms(hist.index), hist["Close"].tolist(), hist["Volume"].tolist())
        ]

    result: dict = {"frames": {}, "errors": {}}
    for ticker, value in _each(tickers, one):
        if isinstance(value, Exception):
            result["errors"][ticker] = str(value)
        else:
            result["frames"][ticker] = value
    return result


def earnings(tickers: list[str], limit: int) -> dict:
    import yfinance as yf

    def one(ticker: str):
        frame = yf.Ticker(ticker).get_earnings_dates(limit=int(limit))
        if frame is None or frame.empty:
            raise ValueError("no earnings dates")
        return [idx.isoformat() for idx in frame.index]

    result: dict = {"dates": {}, "errors": {}}
    for ticker, value in _each(tickers, one):
        if isinstance(value, Exception):
            result["errors"][ticker] = str(value)
        else:
            result["dates"][ticker] = value
    return result


KINDS = {"prices": prices, "benchmark": benchmark, "ohlcv": ohlcv, "earnings": earnings}
# The key that holds the data in each payload: empty means the download got nothing.
DATA_KEY = {"prices": "frames", "benchmark": "data", "ohlcv": "frames", "earnings": "dates"}


def run(kind: str, *args) -> dict:
    return KINDS[kind](*args)


def usable(kind: str, payload: dict) -> bool:
    return bool(payload.get(DATA_KEY[kind]))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    kind, args = argv[0], json.loads(argv[1])
    print(json.dumps(run(kind, *args)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
