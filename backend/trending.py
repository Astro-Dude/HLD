"""Recency-aware trending tracker (exponentially-decayed counters).

This module answers the "+20% trending" part of the assignment. Instead of
storing every search event, each query keeps a single decayed score:

    score(now) = score(t_last) * 0.5 ** ((now - t_last) / HALF_LIFE)

On each new search we first decay the old score to *now*, then add 1. This is
an O(1)-per-event exponential moving average. Properties that map directly to
the assignment's required explanations:

  1. How recent searches are tracked  -> per-query decayed score + timestamp.
  2. How recency affects ranking       -> enhanced score blends base popularity
                                           with this recent score (see score()).
  3. Avoiding permanent over-ranking    -> the decay means a query that spiked
                                           once and went quiet loses its recent
                                           score automatically (half-life decay),
                                           so it cannot dominate forever.
  4. Cache invalidation on rank change  -> handled by the engine, which drops
                                           cached prefixes touched by a search.

A min-heap-free approach: we keep a dict and sort on demand for trending(); for
suggestion re-ranking we only score a small candidate set, so it stays cheap.
"""
from __future__ import annotations

import math
import threading


class TrendingTracker:
    def __init__(self, half_life: float):
        self.half_life = half_life
        self._lock = threading.Lock()
        # query -> (decayed_score, last_update_ts)
        self._scores: dict[str, tuple[float, float]] = {}
        self._decay_per_sec = math.log(2) / half_life

    def _decay(self, score: float, last_ts: float, now: float) -> float:
        dt = max(0.0, now - last_ts)
        return score * math.exp(-self._decay_per_sec * dt)

    def record(self, query: str, now: float, weight: float = 1.0) -> float:
        """Register `weight` searches of `query` at time `now`. Returns score."""
        with self._lock:
            prev = self._scores.get(query)
            decayed = self._decay(prev[0], prev[1], now) if prev else 0.0
            new_score = decayed + weight
            self._scores[query] = (new_score, now)
            return new_score

    def score_of(self, query: str, now: float) -> float:
        prev = self._scores.get(query)
        if not prev:
            return 0.0
        return self._decay(prev[0], prev[1], now)

    def scores_for(self, queries, now: float) -> dict[str, float]:
        """Batch lookup of decayed scores for a candidate set."""
        with self._lock:
            out = {}
            for q in queries:
                prev = self._scores.get(q)
                out[q] = self._decay(prev[0], prev[1], now) if prev else 0.0
            return out

    def top(self, n: int, now: float) -> list[tuple[str, float]]:
        """Return the top-n trending queries by current decayed score."""
        with self._lock:
            scored = [
                (q, self._decay(s, t, now)) for q, (s, t) in self._scores.items()
            ]
        scored = [x for x in scored if x[1] > 1e-9]
        scored.sort(key=lambda x: -x[1])
        return scored[:n]

    def tracked_count(self) -> int:
        return len(self._scores)
