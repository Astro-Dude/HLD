"""Typeahead engine — wires the data store, trie, distributed cache, trending
tracker and batch writer into the two operations the API exposes: `suggest`
and `search`.

Read path  (suggest):  cache --hit--> return
                              --miss--> trie candidates --> (rank) --> cache.set
Write path (search):    record recency (live) + enqueue batched count update +
                        invalidate the cached prefixes the query can affect.
"""
from __future__ import annotations

import math
import re
import time
from typing import List

from . import config
from .batch_writer import BatchWriter
from .cache import DistributedCache
from .store import QueryStore
from .trending import TrendingTracker
from .trie import Trie

_WS = re.compile(r"\s+")

# Longest prefix length we proactively invalidate on a write. Beyond this the
# TTL handles freshness; bounding it keeps the write path cheap.
MAX_INVALIDATION_PREFIX = 24


def normalize(text: str) -> str:
    if not text:
        return ""
    return _WS.sub(" ", text).strip().lower()


class TypeaheadEngine:
    def __init__(self):
        self.store = QueryStore(config.DB_PATH)
        self.trie = Trie(config.CANDIDATES_PER_NODE)
        self.cache = DistributedCache(
            n_nodes=config.CACHE_NODES,
            vnodes=config.CACHE_VNODES,
            ttl=config.CACHE_TTL_SECONDS,
            capacity=config.CACHE_NODE_CAPACITY,
        )
        self.trending = TrendingTracker(config.RECENCY_HALF_LIFE)
        self.batch = BatchWriter(
            on_flush=self._apply_flush,
            batch_size=config.BATCH_SIZE,
            flush_interval=config.BATCH_FLUSH_INTERVAL,
            wal_path=config.WAL_PATH if config.BATCH_WAL_ENABLED else None,
        )
        # In-memory mirror of authoritative base counts for O(1) scoring.
        self.counts: dict[str, int] = {}
        self._loaded = False

    # --- startup -----------------------------------------------------------
    def load_from_store(self) -> None:
        rows = self.store.all_rows()
        self.counts = {q: c for q, c in rows}
        self.trie.bulk_load(rows)
        self._loaded = True

    def start(self) -> None:
        self.batch.start()

    def shutdown(self) -> None:
        self.batch.stop()

    # --- read path ---------------------------------------------------------
    def suggest(self, prefix: str, mode: str = "basic") -> dict:
        norm = normalize(prefix)
        if not norm:
            return {"prefix": prefix, "mode": mode, "cache": "skip",
                    "suggestions": []}

        key = f"{mode}:{norm}"
        hit, cached = self.cache.get(key)
        if hit:
            return {"prefix": prefix, "mode": mode, "cache": "hit",
                    "suggestions": cached}

        if mode == "enhanced":
            suggestions = self._rank_enhanced(norm)
        else:
            suggestions = self._rank_basic(norm)

        self.cache.set(key, suggestions)
        return {"prefix": prefix, "mode": mode, "cache": "miss",
                "suggestions": suggestions}

    def _rank_basic(self, prefix: str) -> List[dict]:
        cands = self.trie.candidates(prefix)[: config.MAX_SUGGESTIONS]
        return [{"query": q, "count": c} for q, c in cands]

    def _rank_enhanced(self, prefix: str) -> List[dict]:
        now = time.time()
        pool: dict[str, int] = {q: c for q, c in self.trie.candidates(prefix)}
        # Fold in globally-trending queries that match this prefix but might
        # have a low all-time count (freshly hot queries).
        for q, _score in self.trending.top(config.CANDIDATES_PER_NODE, now):
            if q.startswith(prefix) and q not in pool:
                pool[q] = self.counts.get(q, 0)

        recents = self.trending.scores_for(pool.keys(), now)
        scored = []
        for q, base in pool.items():
            recent = recents.get(q, 0.0)
            score = (config.WEIGHT_BASE * math.log1p(base)
                     + config.WEIGHT_RECENT * recent)
            scored.append((score, q, base, recent))
        scored.sort(key=lambda x: -x[0])
        out = []
        for score, q, base, recent in scored[: config.MAX_SUGGESTIONS]:
            out.append({
                "query": q,
                "count": base,
                "recent_score": round(recent, 3),
                "rank_score": round(score, 3),
            })
        return out

    # --- write path --------------------------------------------------------
    def search(self, raw_query: str) -> dict:
        query = normalize(raw_query)
        if not query:
            return {"message": "Searched", "query": "", "ignored": True}
        now = time.time()
        self.trending.record(query, now)        # live recency update
        self.batch.submit(query)                # batched durable count update
        self._invalidate_prefixes(query)        # rankings for these may change
        return {"message": "Searched", "query": query}

    def _apply_flush(self, deltas: dict, now: float) -> None:
        """Called by the batch writer thread: persist + refresh index + cache."""
        rows = self.store.apply_batch(deltas, now)
        for q, c in rows:
            self.counts[q] = c
            self.trie.set_count(q, c)
            self._invalidate_prefixes(q)

    def _invalidate_prefixes(self, query: str) -> None:
        upto = min(len(query), MAX_INVALIDATION_PREFIX)
        for i in range(1, upto + 1):
            p = query[:i]
            self.cache.delete(f"basic:{p}")
            self.cache.delete(f"enhanced:{p}")

    # --- trending ----------------------------------------------------------
    def trending_now(self, n: int | None = None) -> List[dict]:
        n = n or config.TRENDING_SIZE
        now = time.time()
        out = []
        for q, score in self.trending.top(n, now):
            out.append({
                "query": q,
                "recent_score": round(score, 3),
                "count": self.counts.get(q, 0),
            })
        return out

    # --- introspection -----------------------------------------------------
    def cache_debug(self, prefix: str, mode: str = "basic") -> dict:
        key = f"{mode}:{normalize(prefix)}"
        info = self.cache.debug(key)
        info["mode"] = mode
        return info

    def stats(self) -> dict:
        return {
            "dataset_size": len(self.counts),
            "trie_words": self.trie.size,
            "trending_tracked": self.trending.tracked_count(),
            "cache": self.cache.stats(),
            "store": self.store.stats(),
            "batch": self.batch.stats(),
            "ring_nodes": self.cache.ring.nodes,
        }
