"""Prefix trie with per-node top-K candidate lists.

This is the suggestion index. A trie gives O(len(prefix)) lookup to the node
representing a prefix; each node caches the top-K highest-count completions of
that prefix so we never scan the subtree at query time.

Build trick: we load the dataset in *descending count order*. Then filling a
node's candidate list is just "append until full" — the first K descendants we
see are already the K highest-count ones, so no per-node sorting is needed.
This makes building the 100k+ row index a single linear pass.

Runtime updates (from batched search submissions) call `set_count`, which keeps
each affected node's top-K correct by re-evaluating membership along the path.
We keep K (CANDIDATES_PER_NODE) larger than the 10 we ultimately return so the
recency-aware re-ranker has a candidate pool to reorder.
"""
from __future__ import annotations

import threading
from typing import List, Tuple


class TrieNode:
    __slots__ = ("children", "top", "is_word", "count")

    def __init__(self):
        self.children: dict[str, "TrieNode"] = {}
        self.top: List[list] = []   # list of [count, query], sorted desc
        self.is_word: bool = False
        self.count: int = 0


class Trie:
    def __init__(self, k: int):
        self.k = k
        self.root = TrieNode()
        self._words = 0
        self._lock = threading.RLock()

    @property
    def size(self) -> int:
        return self._words

    # --- build -------------------------------------------------------------
    def bulk_load(self, rows: List[Tuple[str, int]]) -> None:
        """Load (query, count) rows. Sorted desc internally for the O(1) fill."""
        rows = sorted(rows, key=lambda r: -r[1])
        k = self.k
        for query, count in rows:
            node = self.root
            for ch in query:
                child = node.children.get(ch)
                if child is None:
                    child = TrieNode()
                    node.children[ch] = child
                node = child
                if len(node.top) < k:
                    node.top.append([count, query])
            if not node.is_word:
                self._words += 1
            node.is_word = True
            node.count = count

    # --- runtime update ----------------------------------------------------
    def set_count(self, query: str, count: int) -> None:
        """Set the absolute count for `query`, refreshing top-K along its path.

        Creates the path if the query is new. Called from the batch flush, so
        it runs off the hot read path.
        """
        with self._lock:
            node = self.root
            for ch in query:
                child = node.children.get(ch)
                if child is None:
                    child = TrieNode()
                    node.children[ch] = child
                node = child
                self._refresh(node, query, count)
            if not node.is_word:
                self._words += 1
            node.is_word = True
            node.count = count

    def _refresh(self, node: TrieNode, query: str, count: int) -> None:
        top = node.top
        for entry in top:
            if entry[1] == query:        # already tracked -> update + reorder
                entry[0] = count
                top.sort(key=lambda e: -e[0])
                return
        if len(top) < self.k:            # room -> add
            top.append([count, query])
            top.sort(key=lambda e: -e[0])
        elif count > top[-1][0]:         # beats the weakest candidate -> replace
            top[-1] = [count, query]
            top.sort(key=lambda e: -e[0])
        # otherwise it does not qualify for this node's candidate list

    # --- query -------------------------------------------------------------
    def candidates(self, prefix: str) -> List[Tuple[str, int]]:
        """Return up to K (query, count) candidates for `prefix`, count desc."""
        node = self.root
        for ch in prefix:
            node = node.children.get(ch)
            if node is None:
                return []
        return [(q, c) for c, q in node.top]
