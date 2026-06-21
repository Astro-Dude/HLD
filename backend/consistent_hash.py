"""Consistent hashing ring.

Used to decide which logical cache node owns a given prefix key. Consistent
hashing means that adding or removing a node only remaps ~1/N of the keys
instead of reshuffling everything (which a plain `hash(key) % N` would do).

We place `vnodes` virtual points per physical node on a 2^32 ring to keep the
key distribution even. Lookups binary-search the ring for the first point
clockwise from the key's hash.
"""
from __future__ import annotations

import bisect
import hashlib
from typing import List, Optional


def _hash(key: str) -> int:
    """Stable 32-bit hash. md5 is fine here (distribution, not security)."""
    digest = hashlib.md5(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


class ConsistentHashRing:
    def __init__(self, nodes: Optional[List[str]] = None, vnodes: int = 150):
        self.vnodes = vnodes
        self._ring: dict[int, str] = {}      # hash point -> node name
        self._sorted_points: List[int] = []  # sorted ring positions
        self._nodes: set[str] = set()
        for node in nodes or []:
            self.add_node(node)

    def add_node(self, node: str) -> None:
        if node in self._nodes:
            return
        self._nodes.add(node)
        for i in range(self.vnodes):
            point = _hash(f"{node}#{i}")
            self._ring[point] = node
        self._sorted_points = sorted(self._ring)

    def remove_node(self, node: str) -> None:
        if node not in self._nodes:
            return
        self._nodes.discard(node)
        for i in range(self.vnodes):
            self._ring.pop(_hash(f"{node}#{i}"), None)
        self._sorted_points = sorted(self._ring)

    def get_node(self, key: str) -> str:
        """Return the node responsible for `key` (first point clockwise)."""
        if not self._sorted_points:
            raise RuntimeError("consistent hash ring is empty")
        h = _hash(key)
        idx = bisect.bisect(self._sorted_points, h)
        if idx == len(self._sorted_points):  # wrap around the ring
            idx = 0
        return self._ring[self._sorted_points[idx]]

    @property
    def nodes(self) -> List[str]:
        return sorted(self._nodes)
