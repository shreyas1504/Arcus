# ── backend/data/fetcher.py ────────────────────────────────────────────────
# All yfinance I/O. Ported from src/data/fetcher.py.
# Downloads run inside the server process (backend/data/yf_fetch.py); a fresh
# subprocess is only the fallback when an in-process download returns nothing.
# Includes in-memory cache to avoid repeated API calls.

import os
import time
import json
import logging
import tempfile
import hashlib
import subprocess
import sys
import threading
from datetime import datetime

import pandas as pd

logger = logging.getLogger("pulse.fetcher")


# ── In-process first, clean subprocess as the fallback ───────────────────────
# Downloads used to start a child Python process each time. On the 0.1 CPU /
# 512 MB Render instance that cost seconds of interpreter start-up per download
# and about 66 MB per child while it ran; two at once on top of a warm Research
# index ran the instance out of memory.
#
# Now the download runs in this process (yfinance is already used in-process by
# get_latest_prices and the Scenario Lab engine). If it returns nothing at all,
# for example because this process's Yahoo session is rate-limited, the same code
# is retried once in a fresh subprocess with a clean session, one at a time.
_fetch_gate = threading.Semaphore(1)
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _run_fetch_subprocess(*args, **kwargs) -> subprocess.CompletedProcess:
    with _fetch_gate:
        return subprocess.run(*args, **kwargs)


def _fetch_payload(kind: str, args: list, timeout: int) -> dict:
    """The yf_fetch payload for `kind`: in-process, else from a clean subprocess."""
    from backend.data import yf_fetch

    try:
        payload = yf_fetch.run(kind, *args)
        if yf_fetch.usable(kind, payload):
            return payload
        logger.warning(f"  {kind}: in-process download returned no data, retrying in a clean subprocess")
    except Exception as exc:
        logger.warning(f"  {kind}: in-process download failed ({exc}), retrying in a clean subprocess")

    proc = _run_fetch_subprocess(
        [sys.executable, "-m", "backend.data.yf_fetch", kind, json.dumps(args)],
        capture_output=True, text=True, timeout=timeout, cwd=_REPO_ROOT,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"subprocess error: {proc.stderr[:300]}")
    return json.loads(proc.stdout)


# ── In-memory price cache ────────────────────────────────────────────────────

_price_cache: dict[str, tuple[datetime, pd.DataFrame, dict]] = {}
_CACHE_TTL_SECONDS = 300  # 5 minutes

# Lock management for price downloads (double-checked locking)
_price_locks: dict[str, threading.Lock] = {}
_price_locks_mutex = threading.Lock()

def _get_price_lock(key: str) -> threading.Lock:
    with _price_locks_mutex:
        if key not in _price_locks:
            _price_locks[key] = threading.Lock()
        return _price_locks[key]


# ── Benchmark cache ──────────────────────────────────────────────────────────

_benchmark_cache: dict[str, tuple[datetime, pd.Series]] = {}
_BENCHMARK_CACHE_TTL = 600  # 10 minutes

_benchmark_locks: dict[str, threading.Lock] = {}
_benchmark_locks_mutex = threading.Lock()

def _get_benchmark_lock(key: str) -> threading.Lock:
    with _benchmark_locks_mutex:
        if key not in _benchmark_locks:
            _benchmark_locks[key] = threading.Lock()
        return _benchmark_locks[key]


# ── Live prices cache ────────────────────────────────────────────────────────

_latest_prices_cache: dict[str, tuple[datetime, dict]] = {}
_LATEST_PRICES_CACHE_TTL = 300  # 5 minutes
_latest_prices_lock = threading.Lock()


# ── Sector cache ─────────────────────────────────────────────────────────────

_sector_cache: dict[str, str] = {}
_sector_lock = threading.Lock()

try:
    from backend.data.common_tickers import COMMON_TICKER_INFO
    for _t, _info in COMMON_TICKER_INFO.items():
        _sector_cache[_t.upper()] = _info["sector"]
except Exception as _e:
    logger.error(f"Failed to pre-populate sector cache: {_e}")


def _cache_key(tickers: list[str], start, end) -> str:
    raw = f"{sorted(tickers)}-{start}-{end}"
    return hashlib.md5(raw.encode()).hexdigest()


# ── Price history ────────────────────────────────────────────────────────────

def download_prices(tickers: list[str], start, end) -> tuple[pd.DataFrame, dict]:
    """Download price data using a subprocess to avoid rate-limit issues.

    yfinance rate limits accumulate in long-running processes. Running
    the fetch in a fresh subprocess ensures a clean session each time.
    Results are cached for 5 minutes to minimize API calls.
    """
    # Check cache first
    key = _cache_key(tickers, start, end)
    if key in _price_cache:
        cached_time, cached_df, cached_errors = _price_cache[key]
        age = (datetime.now() - cached_time).total_seconds()
        if age < _CACHE_TTL_SECONDS:
            logger.info(f"download_prices: cache hit (age={age:.0f}s)")
            return cached_df.copy(), cached_errors.copy()

    # Lock acquisition and double-checked caching
    lock = _get_price_lock(key)
    with lock:
        if key in _price_cache:
            cached_time, cached_df, cached_errors = _price_cache[key]
            age = (datetime.now() - cached_time).total_seconds()
            if age < _CACHE_TTL_SECONDS:
                logger.info(f"download_prices: cache hit after lock wait (age={age:.0f}s)")
                return cached_df.copy(), cached_errors.copy()
            else:
                del _price_cache[key]

        logger.info(f"download_prices: cache miss, downloading. tickers={tickers}, start={start}, end={end}")

        try:
            data = _fetch_payload("prices", [list(tickers), str(start), str(end)], timeout=120)
            frames_raw = data.get("frames", {})
            errors = data.get("errors", {})

            if not frames_raw:
                logger.warning(f"  No frames returned. Errors: {errors}")
                return pd.DataFrame(), errors

            # Reconstruct DataFrame from JSON
            frames: dict[str, pd.Series] = {}
            for ticker, pairs in frames_raw.items():
                dates = [pd.Timestamp(ts, unit="ms") for ts, _ in pairs]
                values = [v for _, v in pairs]
                frames[ticker] = pd.Series(values, index=dates, name=ticker)

            df = pd.DataFrame(frames)
            if df.index.tz is not None:
                df.index = df.index.tz_convert(None)
            df.index = pd.DatetimeIndex(df.index).normalize()
            result = df.dropna(how="all").dropna()

            # Cache the result
            _price_cache[key] = (datetime.now(), result.copy(), errors.copy())
            logger.info(f"  Success: {result.shape[0]} rows, tickers={list(result.columns)}")

            return result, errors

        except subprocess.TimeoutExpired:
            logger.error("  Subprocess timed out")
            return pd.DataFrame(), {t: "timeout" for t in tickers}
        except Exception as exc:
            logger.error(f"  Unexpected error: {exc}")
            return pd.DataFrame(), {t: str(exc) for t in tickers}


_benchmark_cache: dict[str, tuple[datetime, pd.Series]] = {}
_BENCHMARK_CACHE_TTL = 600  # 10 minutes


def download_benchmark(ticker: str, start, end) -> pd.Series:
    """Download benchmark (e.g. ^GSPC) price data via subprocess.

    Returns the Close price as a pd.Series (tz-naive, normalized index),
    or an empty Series if the download fails.
    """
    key = f"{ticker}-{start}-{end}"
    if key in _benchmark_cache:
        cached_time, cached_series = _benchmark_cache[key]
        if (datetime.now() - cached_time).total_seconds() < _BENCHMARK_CACHE_TTL:
            logger.info(f"download_benchmark: cache hit for {ticker}")
            return cached_series.copy()

    lock = _get_benchmark_lock(key)
    with lock:
        if key in _benchmark_cache:
            cached_time, cached_series = _benchmark_cache[key]
            if (datetime.now() - cached_time).total_seconds() < _BENCHMARK_CACHE_TTL:
                logger.info(f"download_benchmark: cache hit after lock wait for {ticker}")
                return cached_series.copy()
            else:
                del _benchmark_cache[key]

        logger.info(f"download_benchmark: cache miss, downloading {ticker}, {start} to {end}")

        try:
            result = _fetch_payload("benchmark", [ticker, str(start), str(end)], timeout=60)
            if result.get("data"):
                pairs = result["data"]
                dates = [pd.Timestamp(ts, unit="ms") for ts, _ in pairs]
                values = [v for _, v in pairs]
                series = pd.Series(values, index=dates, name=ticker)
                if series.index.tz is not None:
                    series.index = series.index.tz_convert(None)
                series.index = pd.DatetimeIndex(series.index).normalize()
                _benchmark_cache[key] = (datetime.now(), series.copy())
                logger.info(f"  Benchmark success: {len(series)} rows")
                return series
            logger.warning(f"  Benchmark error: {result.get('error', 'unknown')}")
        except Exception as exc:
            logger.error(f"  Benchmark download error: {exc}")

        return pd.Series(dtype=float)


def calculate_returns(prices: pd.DataFrame) -> pd.DataFrame:
    return prices.pct_change().dropna()


def get_latest_prices(tickers: list[str]) -> dict:
    """Get latest prices concurrently (with 5-minute cache)."""
    key = "-".join(sorted(t.upper() for t in tickers))
    now = datetime.now()

    # Check cache first
    if key in _latest_prices_cache:
        cached_time, cached_data = _latest_prices_cache[key]
        if (now - cached_time).total_seconds() < _LATEST_PRICES_CACHE_TTL:
            logger.info("get_latest_prices: cache hit")
            return cached_data.copy()

    with _latest_prices_lock:
        # Double check cache
        if key in _latest_prices_cache:
            cached_time, cached_data = _latest_prices_cache[key]
            if (now - cached_time).total_seconds() < _LATEST_PRICES_CACHE_TTL:
                logger.info("get_latest_prices: cache hit after lock wait")
                return cached_data.copy()

        logger.info(f"get_latest_prices: cache miss, fetching concurrently. tickers={tickers}")

        def fetch_ticker_price(t: str) -> float | None:
            try:
                import yfinance as yf
                h = yf.Ticker(t).history(period="5d")
                if not h.empty and "Close" in h.columns:
                    return round(float(h["Close"].iloc[-1]), 2)
            except Exception:
                pass
            return None

        result = {}
        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=min(len(tickers), 10)) as executor:
            future_to_ticker = {executor.submit(fetch_ticker_price, t): t for t in tickers}
            for future in as_completed(future_to_ticker):
                t = future_to_ticker[future]
                try:
                    price = future.result()
                except Exception:
                    price = None
                result[t] = price

        _latest_prices_cache[key] = (now, result)
        return result


def get_sector_map(tickers: list[str]) -> dict:
    """Get sector map (cached in memory with concurrent fallback)."""
    result = {}
    missing = []

    # Check cache first
    for t in tickers:
        t_upper = t.upper()
        if t_upper in _sector_cache:
            result[t] = _sector_cache[t_upper]
        else:
            missing.append(t_upper)

    if not missing:
        return result

    with _sector_lock:
        # Double check cache
        still_missing = []
        for t in missing:
            if t in _sector_cache:
                result[t] = _sector_cache[t]
            else:
                still_missing.append(t)

        if not still_missing:
            # Reconstruct original case keys for result
            return {t: _sector_cache[t.upper()] for t in tickers}

        logger.info(f"get_sector_map: cache miss for tickers={still_missing}, fetching concurrently")

        def fetch_sector_online(t: str) -> str:
            try:
                import yfinance as yf
                info = yf.Ticker(t).info or {}
                return info.get("sector", "Unknown")
            except Exception:
                return "Unknown"

        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=min(len(still_missing), 10)) as executor:
            future_to_ticker = {executor.submit(fetch_sector_online, t): t for t in still_missing}
            for future in as_completed(future_to_ticker):
                t = future_to_ticker[future]
                try:
                    sector = future.result()
                except Exception:
                    sector = "Unknown"
                _sector_cache[t] = sector

        # Reconstruct original case keys for result
        return {t: _sector_cache[t.upper()] for t in tickers}


def sector_weights(tickers: list[str], weights, sector_map: dict) -> dict:
    aggregated: dict[str, float] = {}
    for ticker, w in zip(tickers, weights):
        sector = sector_map.get(ticker, "Unknown")
        aggregated[sector] = aggregated.get(sector, 0.0) + w
    return aggregated


# ── OHLCV + earnings dates (event study) ─────────────────────────────────────
# Same subprocess isolation as download_prices, but keeps Volume as well as
# Close, and exposes the reported earnings dates behind the same cache.

_ohlcv_cache: dict[str, tuple[datetime, dict, dict]] = {}
_OHLCV_CACHE_TTL = 21600  # 6 hours — matches the event-study cache

_earnings_cache: dict[str, tuple[datetime, dict, dict]] = {}
_earnings_ticker_cache: dict[tuple[str, int], tuple[datetime, list]] = {}
_EARNINGS_CACHE_TTL = 21600  # 6 hours

def download_ohlcv(tickers: list[str], start, end) -> tuple[dict[str, pd.DataFrame], dict]:
    """Download daily Close + Volume per ticker.

    Returns ({ticker: DataFrame[close, volume]}, {ticker: error}). Tickers that
    fail are absent from the first dict and present in the second — callers are
    expected to skip them rather than substitute anything.
    """
    key = _cache_key(tickers, start, end)
    if key in _ohlcv_cache:
        cached_time, cached_frames, cached_errors = _ohlcv_cache[key]
        if (datetime.now() - cached_time).total_seconds() < _OHLCV_CACHE_TTL:
            logger.info("download_ohlcv: cache hit")
            return {t: df.copy() for t, df in cached_frames.items()}, dict(cached_errors)

    lock = _get_price_lock(f"ohlcv-{key}")
    with lock:
        if key in _ohlcv_cache:
            cached_time, cached_frames, cached_errors = _ohlcv_cache[key]
            if (datetime.now() - cached_time).total_seconds() < _OHLCV_CACHE_TTL:
                return {t: df.copy() for t, df in cached_frames.items()}, dict(cached_errors)
            del _ohlcv_cache[key]

        logger.info(f"download_ohlcv: downloading {tickers} {start}..{end}")
        try:
            payload = _fetch_payload("ohlcv", [list(tickers), str(start), str(end)], timeout=180)
            errors = payload.get("errors", {})
            frames: dict[str, pd.DataFrame] = {}
            for ticker, rows in payload.get("frames", {}).items():
                index = pd.DatetimeIndex([pd.Timestamp(ts, unit="ms") for ts, _, _ in rows])
                if index.tz is not None:
                    index = index.tz_convert(None)
                frames[ticker] = pd.DataFrame(
                    {"close": [c for _, c, _ in rows], "volume": [v for _, _, v in rows]},
                    index=index.normalize(),
                )

            _ohlcv_cache[key] = (datetime.now(), {t: df.copy() for t, df in frames.items()}, dict(errors))
            return frames, errors

        except subprocess.TimeoutExpired:
            logger.error("  OHLCV subprocess timed out")
            return {}, {t: "timeout" for t in tickers}
        except Exception as exc:
            logger.error(f"  OHLCV unexpected error: {exc}")
            return {}, {t: str(exc) for t in tickers}


def get_earnings_dates(tickers: list[str], limit: int = 12) -> tuple[dict[str, list], dict]:
    """Reported earnings announcement timestamps per ticker, newest first.

    Returns ({ticker: [pd.Timestamp, ...]}, {ticker: error}). Timestamps keep
    their exchange timezone so callers can tell a pre-open announcement from an
    after-close one.
    """
    key = f"earnings-{'-'.join(sorted(tickers))}-{limit}"
    if key in _earnings_cache:
        cached_time, cached_dates, cached_errors = _earnings_cache[key]
        if (datetime.now() - cached_time).total_seconds() < _EARNINGS_CACHE_TTL:
            logger.info("get_earnings_dates: cache hit")
            return {t: list(v) for t, v in cached_dates.items()}, dict(cached_errors)

    lock = _get_price_lock(key)
    with lock:
        if key in _earnings_cache:
            cached_time, cached_dates, cached_errors = _earnings_cache[key]
            if (datetime.now() - cached_time).total_seconds() < _EARNINGS_CACHE_TTL:
                return {t: list(v) for t, v in cached_dates.items()}, dict(cached_errors)
            del _earnings_cache[key]

        logger.info(f"get_earnings_dates: downloading {tickers} (limit={limit})")
        try:
            # Reuse tickers fetched for another portfolio; download only the rest.
            now = datetime.now()
            dates: dict[str, list] = {}
            for ticker in tickers:
                hit = _earnings_ticker_cache.get((ticker, int(limit)))
                if hit and (now - hit[0]).total_seconds() < _EARNINGS_CACHE_TTL:
                    dates[ticker] = list(hit[1])
            missing = [ticker for ticker in tickers if ticker not in dates]
            errors: dict = {}
            if missing:
                payload = _fetch_payload("earnings", [missing, int(limit)], timeout=180)
                errors = payload.get("errors", {})
                for ticker, values in payload.get("dates", {}).items():
                    dates[ticker] = [pd.Timestamp(v) for v in values]
                    _earnings_ticker_cache[(ticker, int(limit))] = (now, list(dates[ticker]))
            dates = {ticker: dates[ticker] for ticker in tickers if ticker in dates}  # the request's order
            _earnings_cache[key] = (datetime.now(), {t: list(v) for t, v in dates.items()}, dict(errors))
            return dates, errors

        except subprocess.TimeoutExpired:
            logger.error("  Earnings subprocess timed out")
            return {}, {t: "timeout" for t in tickers}
        except Exception as exc:
            logger.error(f"  Earnings unexpected error: {exc}")
            return {}, {t: str(exc) for t in tickers}
