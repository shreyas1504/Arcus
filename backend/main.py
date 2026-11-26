# ── backend/main.py ────────────────────────────────────────────────────────
# FastAPI entry point for the Arcus backend.
#
#   uvicorn backend.main:app --reload --port 8000

import logging
import os
import threading
logging.basicConfig(level=logging.INFO)


def _cap_malloc_arenas() -> None:
    """Limit glibc to two malloc arenas, before any worker thread allocates.

    glibc gives threads their own arenas (up to 8 per core) and rarely returns their
    freed memory to the system. With the request threadpool and the download threads
    that cost about 60 MB on the 512 MB Render instance: measured peak private memory
    443 MB without the cap, 385 MB with it. Same effect as MALLOC_ARENA_MAX=2, which
    wins if it is set. Does nothing where glibc is not the allocator (macOS, musl).
    """
    if os.environ.get("MALLOC_ARENA_MAX"):
        return
    try:
        import ctypes

        M_ARENA_MAX = -8
        ctypes.CDLL("libc.so.6").mallopt(M_ARENA_MAX, 2)
    except Exception:  # noqa: BLE001 - not glibc: nothing to tune
        pass


_cap_malloc_arenas()

from fastapi import FastAPI  # type: ignore
from fastapi.concurrency import run_in_threadpool  # type: ignore
from fastapi.middleware.cors import CORSMiddleware  # type: ignore

from backend.routers import portfolio, chat, news, adapter, research, scenario  # type: ignore

app = FastAPI(
    title="Arcus API",
    description="Institutional-grade portfolio risk analytics — REST API",
    version="2.0.0",
)

# CORS — allow dev servers + production deployments.
# Every origin the app is actually served from must be listed here, or the
# browser blocks the API call even when the backend is healthy.
ALLOWED_ORIGINS = [
    "http://localhost:8080",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:8080",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
    "https://shreyas1504.github.io",   # GitHub Pages
    "https://arcus-insights.com",      # custom domain (Vercel)
    "https://www.arcus-insights.com",
]

# Vercel preview deployments get a generated *.vercel.app hostname.
ALLOWED_ORIGIN_REGEX = r"https://.*\.vercel\.app"

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(portfolio.router)
app.include_router(chat.router)
app.include_router(news.router)
app.include_router(adapter.router)
app.include_router(research.router)
app.include_router(scenario.router)


@app.on_event("startup")
async def warm_research_index():
    """Load BGE and the Chroma collection before the first enabled request."""
    if research.research_enabled():
        ready = await run_in_threadpool(research.get_qa_service().ready)
        if not ready:
            logging.getLogger(__name__).warning(
                "Arcus Research is enabled but its Chroma index is unavailable"
            )


def _warm_request_path() -> None:
    """Pay the one-time import cost before the first visitor does: yfinance and scipy
    take several seconds each to import on a 0.1 CPU instance."""
    try:
        import scipy.optimize  # noqa: F401
        import yfinance  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - warming is best effort
        logging.getLogger(__name__).warning("warm-up imports failed: %s", exc)


@app.on_event("startup")
async def warm_request_path():
    # In a background thread, so the server starts answering /health straight away.
    threading.Thread(target=_warm_request_path, name="warm-request-path", daemon=True).start()


@app.get("/")
async def root():
    return {"name": "Arcus API", "version": "2.0.0", "status": "running"}


@app.get("/health")
async def health():
    return {"status": "ok"}
