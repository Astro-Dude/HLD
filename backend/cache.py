"""Distributed suggestion cache.

The cache is split across several *logical* cache nodes (simulating separate
cache servers/shards). A consistent-hash ring decides which node owns a given
prefix key, so the load is spread evenly and node membership changes only remap
a small fraction of keys.

Each node is an independent LRU map with per-entry TTL. This is where the
low-latency read path lives: a hit avoids touching the trie/data store.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Optional

from .consistent_hash import ConsistentHashRing


@dataclass
class CacheNode:
    name: str
    capacity: int
    ttl: float
    _store: "OrderedDict[str, tuple[float, Any]]" = field(default_factory=OrderedDict)
    hits: int = 0
    misses: int = 0
    evictions: int = 0
    expirations: int = 0

    def get(self, key: str) -> tuple[bool, Any]:
        entry = self._store.get(key)
        if entry is None:
            self.misses += 1
            return False, None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            del self._store[key]
            self.expirations += 1
            self.misses += 1
            return False, None
        self._store.move_to_end(key)  # mark most-recently-used
        self.hits += 1
        return True, value

    def set(self, key: str, value: Any) -> None:
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = (time.monotonic() + self.ttl, value)
        while len(self._store) > self.capacity:
            self._store.popitem(last=False)  # evict least-recently-used
            self.evictions += 1

    def delete(self, key: str) -> bool:
        return self._store.pop(key, None) is not None

    def has_live(self, key: str) -> bool:
        entry = self._store.get(key)
        return entry is not None and time.monotonic() <= entry[0]

    @property
    def size(self) -> int:
        return len(self._store)


class DistributedCache:
    def __init__(self, n_nodes: int, vnodes: int, ttl: float, capacity: int):
        self.ttl = ttl
        self._lock = threading.RLock()
        self._nodes: dict[str, CacheNode] = {}
        node_names = [f"cache-node-{i}" for i in range(n_nodes)]
        for name in node_names:
            self._nodes[name] = CacheNode(name=name, capacity=capacity, ttl=ttl)
        self.ring = ConsistentHashRing(node_names, vnodes=vnodes)

    def node_for(self, key: str) -> CacheNode:
        return self._nodes[self.ring.get_node(key)]

    def get(self, key: str) -> tuple[bool, Any]:
        with self._lock:
            return self.node_for(key).get(key)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self.node_for(key).set(key, value)

    def delete(self, key: str) -> bool:
        with self._lock:
            return self.node_for(key).delete(key)

    def debug(self, key: str) -> dict:
        """Inspect which node owns a key and whether it is a live hit."""
        with self._lock:
            node = self.node_for(key)
            return {
                "key": key,
                "owner_node": node.name,
                "status": "hit" if node.has_live(key) else "miss",
                "node_size": node.size,
                "node_capacity": node.capacity,
                "ttl_seconds": self.ttl,
            }

    def stats(self) -> dict:
        with self._lock:
            hits = sum(n.hits for n in self._nodes.values())
            misses = sum(n.misses for n in self._nodes.values())
            total = hits + misses
            return {
                "hit_rate": round(hits / total, 4) if total else 0.0,
                "total_hits": hits,
                "total_misses": misses,
                "total_lookups": total,
                "nodes": [
                    {
                        "name": n.name,
                        "size": n.size,
                        "hits": n.hits,
                        "misses": n.misses,
                        "evictions": n.evictions,
                        "expirations": n.expirations,
                    }
                    for n in self._nodes.values()
                ],
            }

    def reset_stats(self) -> None:
        with self._lock:
            for n in self._nodes.values():
                n.hits = n.misses = n.evictions = n.expirations = 0
