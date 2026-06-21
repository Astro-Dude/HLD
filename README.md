# Search Typeahead System

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.138-009688?logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-primary%20store-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/verified-end--to--end-brightgreen)

A backend-focused **search typeahead (autocomplete) system**: it suggests popular
search terms as the user types, records search submissions, ranks suggestions by
popularity *and* recency, serves reads from a **distributed cache with consistent
hashing**, and persists query counts via **asynchronous batched writes**.

Built with **Python + FastAPI** (backend) and **vanilla HTML/CSS/JS** (frontend) —
no build step, no external services. SQLite is the primary data store.

![Typeahead UI](docs/images/typeahead-demo.png)

---

## Contents

- [Run with Docker (recommended)](#run-with-docker-recommended)
- [Run locally (Python)](#run-locally-python)
- [Features](#features)
- [Assignment mapping](#assignment-mapping)
- [API](#api)
- [Architecture](#architecture)
- [Performance](#performance)
- [Configuration](#configuration)
- [Documentation & deliverables](#documentation--deliverables)
- [Project layout](#project-layout)

---

## Run with Docker (recommended)

```bash
docker compose up --build
# open http://localhost:8000   (API docs at /docs)
```

That's it — the container generates the 120,000-query dataset and builds the
index on first boot, then serves the API + UI. The dataset and SQLite DB live in
a named volume (`typeahead-data`) so they persist across restarts.

If host port 8000 is busy, pick another:

```bash
PORT=8080 docker compose up --build      # then open http://localhost:8080
```

Plain `docker` (no compose):

```bash
docker build -t search-typeahead .
docker run -p 8000:8000 -v typeahead-data:/app/data search-typeahead
```

Tune behaviour without rebuilding via env vars (see [`backend/config.py`](backend/config.py)),
e.g. `docker run -e CACHE_NODES=8 -e BATCH_FLUSH_INTERVAL=1.0 ...`. The image is
~184 MB, runs as a non-root user, and ships a `HEALTHCHECK` on `/health`.

## Run locally (Python)

```bash
# 1. create the environment
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. run the server (first run auto-generates the dataset + builds the index)
uvicorn backend.app:app --host 127.0.0.1 --port 8000

# 3. open the UI
open http://127.0.0.1:8000
```

The first start generates `data/queries.csv` (120,000 queries) and loads it into
`data/queries.db`. Subsequent starts reuse the DB and are near-instant.
Interactive API docs are at **http://127.0.0.1:8000/docs** (FastAPI/Swagger).

To benchmark (server must be running):

```bash
python scripts/benchmark.py
```

---

## Features

- **Prefix typeahead** — top-10 suggestions in O(len(prefix)); each trie node
  caches its best completions so query time never scans the subtree.
- **Two ranking modes** — `basic` (all-time count) and `enhanced` (recency-aware);
  toggle live in the UI.
- **Distributed cache + consistent hashing** — suggestions served from N logical
  cache nodes addressed by a virtual-node hash ring; per-node LRU + TTL.
- **Recency-aware trending** — O(1)-per-event exponentially-decayed scores; short
  spikes fade automatically so nothing over-ranks forever.
- **Asynchronous batched writes** — searches are buffered, aggregated and flushed
  to SQLite in one transaction; a write-ahead log replays on crash.
- **Polished UI** — debounced input, keyboard navigation, mode toggle, trending
  panel, loading/error states, live stats (neumorphic theme).
- **Observability** — `/stats` exposes cache hit rate, DB read/write counts, batch
  write-reduction, and p50/p95/p99 latency; `/cache/debug` shows ring ownership.
- **Easy to run** — single Docker image or a venv; dataset auto-generated; zero
  external services.

---

## Assignment mapping

| Requirement | Where |
|---|---|
| Typeahead: top-10 prefix matches sorted by count | [`backend/trie.py`](backend/trie.py), `engine._rank_basic` |
| UI with suggestions dropdown + debounce + keyboard nav | [`frontend/`](frontend/) |
| Dummy `POST /search` returning `{"message":"Searched"}` | [`backend/app.py`](backend/app.py), `engine.search` |
| Query-count data store + low-latency cached reads | [`backend/store.py`](backend/store.py), [`backend/cache.py`](backend/cache.py) |
| **Distributed cache via consistent hashing** | [`backend/consistent_hash.py`](backend/consistent_hash.py), [`backend/cache.py`](backend/cache.py) |
| `GET /cache/debug` showing owning node + hit/miss | `engine.cache_debug` |
| **Trending searches (recency-aware ranking, +20%)** | [`backend/trending.py`](backend/trending.py), `engine._rank_enhanced` |
| **Batch writes with aggregation + flush + WAL (+20%)** | [`backend/batch_writer.py`](backend/batch_writer.py) |
| Dataset ≥ 100k queries with counts | [`data/generate_dataset.py`](data/generate_dataset.py) (120k) |
| Performance report (p95 latency, hit rate, write reduction) | [`scripts/benchmark.py`](scripts/benchmark.py), `GET /stats` |

---

## API

| Method & Path | Purpose | Behavior |
|---|---|---|
| `GET /suggest?q=<prefix>&mode=basic\|enhanced` | Fetch suggestions | Up to 10 prefix matches. `basic` = by all-time count; `enhanced` = recency-aware. Returns `cache: hit\|miss` + `latency_us`. |
| `POST /search` `{"query": "..."}` | Submit a search | Returns `{"message":"Searched","query":"..."}`, records the query (recency live, count batched). |
| `GET /trending?n=10` | Trending queries | Top queries by time-decayed recent activity. |
| `GET /cache/debug?prefix=<p>&mode=...` | Inspect cache | Which cache node owns the key, and hit/miss. |
| `GET /stats` | Metrics | Cache hit rate, DB read/write counts, batch write-reduction, p50/p95/p99 latency. |
| `GET /health` | Readiness | `{"status":"ok","indexed":N}`. |

Example:

```bash
curl 'http://127.0.0.1:8000/suggest?q=iphone'
curl -X POST localhost:8000/search -H 'Content-Type: application/json' -d '{"query":"iphone 15 pro"}'
curl 'http://127.0.0.1:8000/suggest?q=iphone&mode=enhanced'
curl 'http://127.0.0.1:8000/cache/debug?prefix=iphone'
curl 'http://127.0.0.1:8000/stats'
```

---

## Architecture

![Architecture diagram](docs/images/architecture.png)

A request to `GET /suggest` first hits the **distributed cache**. The cache is split
across N logical nodes; a **consistent-hash ring** maps the prefix key to its owning
node, so adding/removing a node only remaps ~1/N of keys. On a **miss**, the
**prefix trie** returns the top-K candidates for that prefix (each trie node caches
its best completions, so we never scan the subtree), they are ranked, and the result
is cached with a TTL. `POST /search` does **not** write to the database synchronously:
it updates a live **recency tracker** (for trending) and pushes the query into the
**batch writer**, which aggregates repeated queries and flushes them to **SQLite** in
a single transaction on a timer or size threshold. On flush, affected trie counts are
refreshed and impacted cache prefixes are invalidated. See
[docs/architecture.md](docs/architecture.md) for the full design, component diagram,
and trade-off discussion.

---

## Performance

Measured locally with [`scripts/benchmark.py`](scripts/benchmark.py) against the
120,000-query dataset (3,000 `/suggest` + 3,000 `/search` requests):

| Metric | Result |
|---|---|
| `/suggest` latency p95 (end-to-end HTTP) | **~0.37 ms** |
| `/suggest` server-side compute p95 | **~4–5 µs** (cache-hit path) |
| Cache hit rate | **~99.6%** |
| Write reduction (searches ÷ DB row writes) | **~187×** (3,000 → 16 writes, 2 flushes) |

Numbers vary by machine; re-run the benchmark to reproduce. `GET /stats` returns
the same metrics live. The full write-up — methodology, cold/warm latency tables,
per-node cache stats, write-reduction, and consistent-hash distribution — is in
**[docs/performance.md](docs/performance.md)** (and the
[PDF](docs/Search_Typeahead_Report.pdf) / [DOCX](docs/Search_Typeahead_Report.docx) report).

---

## Configuration

All knobs live in [backend/config.py](backend/config.py) and can be overridden via
environment variables, e.g.:

```bash
CACHE_NODES=8 BATCH_FLUSH_INTERVAL=1.0 RECENCY_HALF_LIFE=120 uvicorn backend.app:app
```

Key settings: `CACHE_NODES`, `CACHE_TTL_SECONDS`, `BATCH_SIZE`,
`BATCH_FLUSH_INTERVAL`, `RECENCY_HALF_LIFE`, `WEIGHT_BASE`, `WEIGHT_RECENT`.

---

## Documentation & deliverables

| Deliverable | File |
|---|---|
| **Full report (PDF)** | [docs/Search_Typeahead_Report.pdf](docs/Search_Typeahead_Report.pdf) |
| **Full report (DOCX)** | [docs/Search_Typeahead_Report.docx](docs/Search_Typeahead_Report.docx) |
| **Performance & benchmark report** | [docs/performance.md](docs/performance.md) |
| Architecture deep-dive + trade-offs | [docs/architecture.md](docs/architecture.md) |
| Architecture diagram (PNG) | [docs/images/architecture.png](docs/images/architecture.png) |
| Dataset source + loading + how to swap a real dataset | [data/README.md](data/README.md) |
| API docs (interactive) | `http://localhost:8000/docs` |

The report (PDF + DOCX) covers all five required sections: architecture, dataset
source/loading, API documentation, design choices & trade-offs, and performance.

Regenerate the docs (optional tooling — not needed to run the app):

```bash
pip install -r requirements-docs.txt
python scripts/generate_diagram.py      # -> docs/images/architecture.png
python scripts/generate_report.py       # -> docs/Search_Typeahead_Report.docx
python scripts/generate_pdf_report.py   # -> docs/Search_Typeahead_Report.pdf
```

---

## Project layout

```
backend/
  config.py           # all tunables (env-overridable)
  consistent_hash.py  # consistent-hash ring (virtual nodes)
  cache.py            # distributed cache: N logical nodes, per-node LRU + TTL
  trie.py             # prefix trie with per-node top-K candidate lists
  store.py            # SQLite primary store (batched UPSERT)
  trending.py         # exponentially-decayed recency scores
  batch_writer.py     # buffer -> aggregate -> flush, with WAL recovery
  engine.py           # orchestrates the read/write paths
  ingest.py           # CSV -> SQLite loader
  app.py              # FastAPI endpoints + latency tracking
frontend/             # index.html, style.css, app.js (debounce, keyboard nav)
data/
  generate_dataset.py # builds a 120k-query Zipfian dataset
  README.md           # dataset notes + how to swap in a real dataset
scripts/
  benchmark.py          # latency / hit-rate / write-reduction harness
  generate_report.py    # builds the .docx report
  generate_pdf_report.py# builds the .pdf report
  generate_diagram.py   # renders the architecture diagram PNG
docs/
  architecture.md             # full design + trade-offs
  performance.md              # benchmark methodology + results
  Search_Typeahead_Report.docx
  Search_Typeahead_Report.pdf
  images/                     # UI screenshot + architecture diagram
Dockerfile            # lean runtime image (non-root, healthcheck)
docker-compose.yml    # one-command run + persistent data volume
.dockerignore
requirements.txt      # runtime deps (FastAPI + uvicorn)
requirements-docs.txt # optional: python-docx + matplotlib (report/diagram only)
```

See [data/README.md](data/README.md) for dataset details and how to substitute a
real open-source dataset.
