# Architecture & Design

This document explains how the search typeahead system is built and *why* each
choice was made — the design decisions you should be ready to defend in a viva.

## 1. High-level data flow

```
                    ┌─────────────────────────────────────────────┐
                    │                 Frontend                    │
                    │  debounced input · keyboard nav · trending  │
                    └───────────────┬───────────────┬─────────────┘
                       GET /suggest │               │ POST /search
                                    ▼               ▼
        ┌───────────────────────────────────────────────────────────────┐
        │                        FastAPI (app.py)                        │
        └───────────────┬───────────────────────────────┬───────────────┘
                        │                                │
              READ PATH │                                │ WRITE PATH
                        ▼                                ▼
            ┌───────────────────────┐         ┌──────────────────────────┐
            │  Distributed Cache    │         │  TrendingTracker (live)  │
            │  consistent-hash ring │         │  decayed recency scores  │
            │  N nodes · LRU · TTL  │         └──────────────┬───────────┘
            └───────────┬───────────┘                        │
                  miss  │  hit → return                       ▼
                        ▼                          ┌──────────────────────┐
            ┌───────────────────────┐              │     BatchWriter      │
            │   Prefix Trie         │              │  buffer → aggregate  │
            │   top-K per node      │              │  → flush (timer/size)│
            └───────────┬───────────┘              │  + WAL for recovery  │
                        │ rank (basic/enhanced)    └──────────┬───────────┘
                        ▼                                     │ single txn
            ┌───────────────────────┐                        ▼
            │  cache.set(TTL)        │              ┌──────────────────────┐
            └───────────────────────┘              │  SQLite primary store│
                        ▲                           │  (source of truth)   │
                        └─────── invalidate ────────┤  refresh trie counts │
                                 affected prefixes  └──────────────────────┘
```

## 2. Components

### 2.1 Prefix Trie — the suggestion index (`trie.py`)
- A trie gives **O(len(prefix))** navigation to the node representing a prefix.
- Each node caches its **top-K completions** (`CANDIDATES_PER_NODE`, default 50),
  so a lookup is "walk to the node, read its cached list" — we never scan the
  whole subtree at query time. This is the key to sub-millisecond suggestions.
- **Build trick:** the dataset is loaded in *descending count order*, so filling
  each node's candidate list is "append until full" — the first K descendants
  seen are already the K highest-count ones. No per-node sorting at build time,
  so the 120k-row index builds in a single linear pass (~1 s).
- K is kept larger than the 10 we return so the recency re-ranker has a candidate
  pool to reorder without re-scanning.

*Alternative considered:* a sorted map / `(prefix → sorted list)` per prefix. It
duplicates a lot of data and is awkward to update. The trie shares prefixes and
updates cleanly along a single path.

### 2.2 Distributed cache + consistent hashing (`cache.py`, `consistent_hash.py`)
- The cache is split across **N logical nodes** (`CACHE_NODES`, default 4),
  simulating separate cache servers/shards. Each node is an independent
  **LRU map with per-entry TTL** (`CACHE_TTL_SECONDS`, default 30 s).
- A **consistent-hash ring** with **virtual nodes** (150/node) decides which node
  owns a prefix key. Consistent hashing means adding/removing a node remaps only
  ~1/N of keys instead of the full reshuffle that `hash(key) % N` would cause.
  Virtual nodes keep the key distribution even.
- `GET /cache/debug?prefix=...` reports the owning node and whether the key is a
  live hit — direct evidence of the ring at work.

*Why a TTL **and** invalidation?* TTL bounds staleness even if we miss an
invalidation; explicit invalidation makes a just-searched query's new ranking
visible immediately instead of waiting for the TTL.

### 2.3 Primary data store (`store.py`)
- **SQLite**: a real, durable, transactional store that needs zero external
  services ("easy to run"). Schema: `queries(query PRIMARY KEY, count, last_searched)`.
- The **only** count-write path is `apply_batch()`, a single transaction per
  flush using `INSERT ... ON CONFLICT DO UPDATE` (UPSERT). The app never writes
  per-search. Read/write counters are tracked to quantify write reduction.

### 2.4 Trending — recency-aware ranking (`trending.py`)
Each query keeps a single **exponentially-decayed score** instead of a list of
events:

```
score(now) = score(t_last) * 0.5 ** ((now - t_last) / HALF_LIFE)   # decay
score      = score + 1                                              # on a search
```

This is an O(1)-per-event exponential moving average. It directly answers the
four required explanations:

1. **How recent searches are tracked** — one decayed score + timestamp per query.
2. **How recency affects ranking** — the enhanced score blends popularity and
   recency: `WEIGHT_BASE·log1p(count) + WEIGHT_RECENT·recent_score`. The base
   uses `log1p` so all-time counts (up to ~10^5) don't dwarf recent bursts; a
   handful of recent searches can lift a mid-popularity query above a historic
   giant. (Defaults: `WEIGHT_BASE=1`, `WEIGHT_RECENT=3`, `HALF_LIFE=300 s`.)
3. **Avoiding permanent over-ranking** — the decay means a query that spiked once
   and went quiet loses its recent score automatically (halves every half-life),
   so a short-lived fad cannot dominate forever. Only sustained activity stays hot.
4. **Cache update on rank change** — every `POST /search` invalidates the cached
   prefixes the query can affect, so the next `/suggest` recomputes with the new
   ranking; the TTL is the backstop.

The **enhanced** path also folds in globally-trending queries that match the
prefix, so a freshly-hot query with a low all-time count can still surface.

*Demonstration:* basic mode ranks `prefix "mac"` by count (`macbook air 2025`
first). After 8 quick searches of `macbook air deals` (count 164), enhanced mode
ranks it **above** `macbook air 2025` (count 729). See the README screenshot /
`/trending`.

### 2.5 Batch writer (`batch_writer.py`)
- `submit()` is the hot path: append to a **write-ahead log**, then bump an
  in-memory aggregation buffer `query → pending_delta`. Repeated searches of the
  same query collapse into one `+N` before any DB write.
- A background thread **flushes** the buffer to SQLite in a single transaction
  either every `BATCH_FLUSH_INTERVAL` (default 2 s) or when the buffer reaches
  `BATCH_SIZE` distinct queries (default 200), whichever comes first.
- **Write reduction** = searches received ÷ DB row writes. In the benchmark,
  ~3,000 searches become ~18 row writes (~167×).

**Failure trade-off (asked explicitly):** anything still in the in-memory buffer
when the process crashes is not yet in SQLite. To bound that loss, every
submission is appended to a WAL file *before* it is acknowledged, and the WAL is
replayed on startup (then truncated on each successful flush). So a clean process
crash loses nothing — the WAL is replayed. The residual risk is an OS-level crash
between the WAL `write()`+`flush()` and the fsync of the underlying file, or a
corrupt trailing line; for an assignment-scale system this is an acceptable trade
between durability and the throughput win of batching. A production system would
push the buffer to a durable queue/log (Kafka, Redis Streams) instead of an
in-process buffer. Setting `BATCH_WAL_ENABLED=0` disables the WAL to show the
"buffer-only, lose-on-crash" baseline.

### 2.6 Engine (`engine.py`)
Ties it together. Holds an in-memory mirror `counts: dict[query → count]` so
ranking and existence checks are O(1) without touching SQLite on the hot path.

## 3. Concurrency & threading
- The batch writer runs on a daemon thread; the buffer and SQLite are guarded by
  locks. SQLite uses one connection per thread (connections aren't thread-safe)
  in WAL journal mode for concurrent reads during a write.
- Cache operations are guarded by a single re-entrant lock — fine at this scale;
  a production system would shard the lock per node.

## 4. Trade-offs summary

| Decision | Win | Cost / risk |
|---|---|---|
| In-memory trie | sub-ms suggestions | rebuilt from SQLite on startup (~1 s for 120k) |
| top-K per node | no subtree scans | candidate pool may miss a low-count query that suddenly trends → mitigated by folding in global trending |
| Distributed cache + consistent hashing | even load, cheap rescaling | added lookup indirection (negligible) |
| Async batch writes | ~150× fewer DB writes | buffered data lost on crash → mitigated by WAL |
| Decayed recency score | O(1)/event, self-expiring fads | a single global half-life isn't tuned per query |
| SQLite | zero-ops, durable, transactional | single-node; not horizontally scalable |

## 5. What a production version would change
- Replace logical cache nodes with real Redis/Memcached behind the same ring.
- Replace the in-process buffer with Kafka / Redis Streams + a consumer that does
  the batched UPSERTs (durable, survives app crashes, scales horizontally).
- Move the primary store to a horizontally-scalable DB; keep the trie as a
  rebuildable read-model (CQRS) fed from the write log.
- Per-shard locks and multiple worker processes behind a load balancer.
