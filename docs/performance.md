# Performance & Benchmark Report

This document covers how the system is measured, the methodology, the results,
and how to reproduce them. All numbers come from
[`scripts/benchmark.py`](../scripts/benchmark.py); the same metrics are available
live at `GET /stats`.

## 1. Methodology

The harness drives the running server over HTTP (stdlib `urllib`, no extra deps):

1. **Suggest latency — cold then warm.** It fires `N` `/suggest` requests over a
   pool of realistic prefixes (`i`, `ip`, `iphone`, `sam`, `lapt`, `java`, …),
   first against an empty cache (**cold**) and then again (**warm**), recording
   end-to-end client latency for each request and reporting p50/p95/p99/max/mean.
2. **Write reduction.** It submits `M` `/search` requests drawn from a small pool
   with heavy repetition (so aggregation is visible), waits for the batch writer
   to flush, then reads `/stats`.
3. **Cache + ring.** It reports the overall hit rate, per-node hit/miss/size, and
   queries `/cache/debug` for several prefixes to show consistent-hash ownership.

Two latencies are reported and should not be confused:

| Latency | What it includes |
|---|---|
| **End-to-end (ms)** | Full HTTP round trip on loopback: socket, HTTP parse, JSON encode/decode, plus the suggestion logic. |
| **Server-side compute (µs)** | Just the suggestion logic inside the handler (`engine.suggest`), sampled in-process and exposed via `/stats.suggest_latency_us`. |

## 2. Environment

| | |
|---|---|
| Dataset | 120,000 queries, Zipf-like counts (`data/generate_dataset.py`) |
| Primary store | SQLite (WAL journal mode) |
| Cache | 4 logical nodes, 150 virtual nodes/node, 30 s TTL, per-node LRU |
| Batch writer | flush every 2 s or 200 distinct queries; WAL enabled |
| Workload | 3,000 `/suggest` (cold) + 3,000 `/suggest` (warm) + 3,000 `/search` |

Run on a developer laptop over loopback. Absolute numbers vary by machine; the
*ratios* (warm vs cold, hit rate, write reduction) are the durable result.

## 3. Results

### 3.1 Suggestion latency

| Path | p50 | p95 | p99 | max |
|---|---|---|---|---|
| End-to-end HTTP — cold (ms) | 0.351 | 0.385 | 0.513 | 8.155 |
| End-to-end HTTP — warm (ms) | 0.349 | 0.370 | 0.405 | 10.257 |
| Server-side compute (µs) | 3.8 | 4.4 | 8.0 | 46.5 |

The suggestion logic itself runs in **single-digit microseconds** on the cache-hit
path; the millisecond figure is dominated by HTTP + JSON overhead, not the
algorithm. Cold and warm are close because even "cold" prefixes resolve from the
in-memory trie in microseconds — the cache mainly removes repeated ranking work
and protects the trie under load.

### 3.2 Cache effectiveness

| Metric | Value |
|---|---|
| Overall hit rate | **99.6%** (5,976 hits / 6,000 lookups) |
| Eviction policy | per-node LRU + 30 s TTL |
| Nodes on ring | 4 (`cache-node-0..3`) |

Per-node distribution from one run (load spreads across all nodes via the ring):

| Node | size | hits | misses |
|---|---|---|---|
| cache-node-0 | 3 | 2,115 | 9 |
| cache-node-1 | 5 | 1,254 | 5 |
| cache-node-2 | 2 | 759 | 3 |
| cache-node-3 | 6 | 1,848 | 7 |

### 3.3 Write reduction (batching)

| Metric | Value |
|---|---|
| Searches received | 3,000 |
| DB row writes | 16 |
| Flush transactions | 2 |
| **Write-reduction factor** | **187.5×** |

3,000 search submissions produced only **16** database row writes across **2**
flush transactions, because repeated queries are aggregated in the in-memory
buffer (and replay-safe WAL) before a single batched `UPSERT`. The factor scales
with repetition and flush interval: longer intervals / more repetition → higher
reduction, at the cost of a larger crash-loss window (bounded by the WAL).

### 3.4 Consistent-hash ownership

`GET /cache/debug?prefix=...` confirms each prefix maps to a stable owning node:

```
nodes: ['cache-node-0','cache-node-1','cache-node-2','cache-node-3']
prefix 'iphone'  -> cache-node-0
prefix 'java'    -> cache-node-0
prefix 'laptop'  -> cache-node-0
prefix 'samsung' -> cache-node-3
```

Across 20 varied prefixes the distribution was 7 / 6 / 4 / 3 — a reasonable spread
for so few distinct keys; virtual nodes keep it even at scale.

## 4. How to reproduce

```bash
# terminal 1 — start the server
uvicorn backend.app:app --port 8000        # or: docker compose up --build

# terminal 2 — run the benchmark
python scripts/benchmark.py                 # defaults: 3000 suggest + 3000 search
python scripts/benchmark.py --suggest 5000 --writes 5000 --base http://localhost:8000
```

Live metrics any time:

```bash
curl http://localhost:8000/stats | python -m json.tool
```

## 5. Interpreting the numbers (trade-offs)

- **Latency vs. freshness.** A longer cache TTL raises hit rate and lowers latency
  but serves staler rankings; we pair a 30 s TTL with explicit invalidation on
  writes so a just-searched query's new ranking shows immediately.
- **Throughput vs. durability.** Larger `BATCH_SIZE` / longer `BATCH_FLUSH_INTERVAL`
  increase write reduction but widen the crash-loss window; the WAL bounds the
  loss (replayed on restart).
- **Memory vs. query cost.** `CANDIDATES_PER_NODE` (top-K per trie node) trades
  memory for avoiding subtree scans; larger K gives the recency re-ranker a bigger
  pool at the cost of RAM.

See [architecture.md](architecture.md) for the full design discussion.
