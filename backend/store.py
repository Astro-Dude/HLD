"""Primary data store for query-count data (SQLite).

SQLite is chosen because it needs zero external services ("easy to run") while
still being a real, durable, on-disk relational store with proper UPSERT and
transactions. It plays the role of the "primary data store" in the design: the
source of truth that the cache sits in front of and that the batch writer
flushes into.

All writes go through `apply_batch` (a single transaction per flush) — the app
never writes per-search. Read/write counters are tracked so we can report the
write-reduction that batching buys us.
"""
from __future__ import annotations

import sqlite3
import threading
from typing import Iterable


class QueryStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._local = threading.local()
        self.db_reads = 0
        self.db_writes = 0          # number of row writes persisted
        self.batch_flushes = 0      # number of flush transactions
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        # One connection per thread (SQLite connections are not thread-safe).
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    def _init_schema(self) -> None:
        conn = self._conn()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS queries (
                query TEXT PRIMARY KEY,
                count INTEGER NOT NULL,
                last_searched REAL
            )
            """
        )
        conn.commit()

    # --- bulk load (dataset ingestion) -------------------------------------
    def bulk_insert(self, rows: Iterable[tuple[str, int]], batch: int = 5000) -> int:
        conn = self._conn()
        n = 0
        buf: list[tuple[str, int]] = []
        for q, c in rows:
            buf.append((q, c))
            if len(buf) >= batch:
                conn.executemany(
                    "INSERT OR REPLACE INTO queries(query, count, last_searched) "
                    "VALUES (?, ?, NULL)",
                    buf,
                )
                n += len(buf)
                buf.clear()
        if buf:
            conn.executemany(
                "INSERT OR REPLACE INTO queries(query, count, last_searched) "
                "VALUES (?, ?, NULL)",
                buf,
            )
            n += len(buf)
        conn.commit()
        self.db_writes += n
        return n

    def count_rows(self) -> int:
        conn = self._conn()
        self.db_reads += 1
        return conn.execute("SELECT COUNT(*) FROM queries").fetchone()[0]

    def is_empty(self) -> bool:
        conn = self._conn()
        row = conn.execute("SELECT 1 FROM queries LIMIT 1").fetchone()
        return row is None

    def all_rows(self) -> list[tuple[str, int]]:
        """Load every (query, count) — used to build the in-memory trie."""
        conn = self._conn()
        self.db_reads += 1
        return conn.execute("SELECT query, count FROM queries").fetchall()

    def get(self, query: str) -> int | None:
        conn = self._conn()
        self.db_reads += 1
        row = conn.execute(
            "SELECT count FROM queries WHERE query = ?", (query,)
        ).fetchone()
        return row[0] if row else None

    # --- batched writes ----------------------------------------------------
    def apply_batch(self, deltas: dict[str, int], now: float) -> list[tuple[str, int]]:
        """Apply aggregated count deltas in a single transaction (UPSERT).

        Returns the new (query, count) for each affected query so the caller can
        refresh the in-memory index. This is the ONLY count-write path.
        """
        if not deltas:
            return []
        conn = self._conn()
        items = list(deltas.items())
        conn.executemany(
            """
            INSERT INTO queries(query, count, last_searched)
            VALUES (?, ?, ?)
            ON CONFLICT(query) DO UPDATE SET
                count = count + excluded.count,
                last_searched = excluded.last_searched
            """,
            [(q, d, now) for q, d in items],
        )
        conn.commit()
        self.db_writes += len(items)
        self.batch_flushes += 1

        # Read back the authoritative counts for the affected queries.
        placeholders = ",".join("?" * len(items))
        self.db_reads += 1
        rows = conn.execute(
            f"SELECT query, count FROM queries WHERE query IN ({placeholders})",
            [q for q, _ in items],
        ).fetchall()
        return rows

    def stats(self) -> dict:
        return {
            "db_reads": self.db_reads,
            "db_writes": self.db_writes,
            "batch_flushes": self.batch_flushes,
        }
