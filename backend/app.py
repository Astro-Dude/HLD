"""FastAPI application — HTTP surface for the search typeahead system.

Endpoints (assignment section 5 + extras):
  GET  /suggest?q=<prefix>&mode=basic|enhanced   -> top-10 suggestions
  POST /search           {"query": "..."}          -> dummy "Searched" + update
  GET  /trending                                   -> recency-trending queries
  GET  /cache/debug?prefix=<p>&mode=...            -> owning node + hit/miss
  GET  /stats                                      -> latency/cache/db/batch stats
  GET  /health                                     -> readiness
  GET  /                                            -> frontend UI

Run:  uvicorn backend.app:app --reload
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .engine import TypeaheadEngine
from .ingest import ingest

engine = TypeaheadEngine()

# Rolling latency samples for the suggest endpoint (for p50/p95/p99 reporting).
_latencies_us: list[float] = []
_LAT_CAP = 20_000


def _record_latency(us: float) -> None:
    _latencies_us.append(us)
    if len(_latencies_us) > _LAT_CAP:
        del _latencies_us[: len(_latencies_us) - _LAT_CAP]


@asynccontextmanager
async def lifespan(app: FastAPI):
    ingest()                      # generate + load dataset if needed
    engine.load_from_store()      # build in-memory trie + counts
    engine.start()                # start batch-writer thread
    print(f"[startup] ready: {engine.trie.size:,} queries indexed, "
          f"{config.CACHE_NODES} cache nodes on the ring.")
    yield
    engine.shutdown()             # final flush + stop thread


app = FastAPI(title="Search Typeahead System", version="1.0", lifespan=lifespan)


class SearchBody(BaseModel):
    query: str


@app.get("/suggest")
def suggest(
    q: str = Query("", description="prefix the user has typed"),
    mode: str = Query("basic", pattern="^(basic|enhanced)$"),
):
    t0 = time.perf_counter()
    result = engine.suggest(q, mode=mode)
    elapsed_us = (time.perf_counter() - t0) * 1e6
    _record_latency(elapsed_us)
    result["latency_us"] = round(elapsed_us, 1)
    return result


@app.post("/search")
def search(body: SearchBody):
    return engine.search(body.query)


@app.get("/trending")
def trending(n: int = Query(config.TRENDING_SIZE, ge=1, le=50)):
    return {"trending": engine.trending_now(n)}


@app.get("/cache/debug")
def cache_debug(
    prefix: str = Query(..., description="prefix key to inspect"),
    mode: str = Query("basic", pattern="^(basic|enhanced)$"),
):
    return engine.cache_debug(prefix, mode=mode)


@app.get("/stats")
def stats():
    data = engine.stats()
    data["suggest_latency_us"] = _latency_summary()
    return data


def _latency_summary() -> dict:
    if not _latencies_us:
        return {"samples": 0}
    s = sorted(_latencies_us)
    n = len(s)

    def pct(p: float) -> float:
        idx = min(n - 1, int(p / 100 * n))
        return round(s[idx], 1)

    return {
        "samples": n,
        "p50": pct(50),
        "p95": pct(95),
        "p99": pct(99),
        "max": round(s[-1], 1),
        "mean": round(sum(s) / n, 1),
    }


@app.get("/health")
def health():
    return {"status": "ok", "indexed": engine.trie.size}


# --- frontend --------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(f"{config.FRONTEND_DIR}/index.html")


try:
    app.mount("/static", StaticFiles(directory=config.FRONTEND_DIR), name="static")
except Exception:  # frontend dir may not exist in pure-API deployments
    pass


@app.exception_handler(Exception)
async def _unhandled(_request, exc):  # defensive: never silently 500 blank
    return JSONResponse(status_code=500, content={"error": str(exc)})
