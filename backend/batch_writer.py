"""Asynchronous batch writer for search-count updates.

The goal (assignment section 8) is to NOT hit the primary data store on every
search. Instead:

  * `submit()` is called on the hot path. It only appends to a write-ahead log
    and bumps an in-memory aggregation buffer (query -> pending delta). Repeated
    searches for the same query collapse into a single +N before any DB write.
  * A background thread flushes the buffer to the store in ONE transaction
    either every `flush_interval` seconds or as soon as the buffer reaches
    `batch_size` distinct queries.

Write reduction = (searches received) / (DB row writes). Many searches of the
same query in one window become a single row write.

Failure trade-off: anything still in the buffer when the process crashes is not
yet in SQLite. To bound that loss we append each submission to a WAL file and
replay it on startup, then truncate it on every successful flush. The remaining
window of loss is just whatever was written to the WAL but not yet flushed if
the OS itself dies; this trade is documented in the README.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Callable, Dict


class BatchWriter:
    def __init__(
        self,
        on_flush: Callable[[Dict[str, int], float], None],
        batch_size: int,
        flush_interval: float,
        wal_path: str | None = None,
    ):
        self._on_flush = on_flush
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.wal_path = wal_path

        self._buffer: Dict[str, int] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()      # signalled when size threshold hit
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._wal = None

        # metrics
        self.searches_received = 0
        self.flush_count = 0
        self.rows_written = 0
        self.max_buffer_seen = 0

    # --- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self.wal_path:
            self._recover_wal()
            self._wal = open(self.wal_path, "a", encoding="utf-8")
        self._thread = threading.Thread(
            target=self._run, name="batch-writer", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.flush()  # final drain so we don't lose buffered work on shutdown
        if self._wal:
            self._wal.close()
            self._wal = None

    # --- hot path ----------------------------------------------------------
    def submit(self, query: str, weight: int = 1) -> None:
        if self._wal is not None:
            # durability first: record intent before acknowledging.
            self._wal.write(f"{query}\t{weight}\n")
            self._wal.flush()
        with self._lock:
            self.searches_received += weight
            self._buffer[query] = self._buffer.get(query, 0) + weight
            size = len(self._buffer)
            if size > self.max_buffer_seen:
                self.max_buffer_seen = size
            if size >= self.batch_size:
                self._wake.set()

    # --- flushing ----------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            # wake on either the interval or a size-threshold signal
            self._wake.wait(timeout=self.flush_interval)
            self._wake.clear()
            self.flush()

    def flush(self) -> None:
        with self._lock:
            if not self._buffer:
                return
            deltas = self._buffer
            self._buffer = {}
        now = time.time()
        self._on_flush(deltas, now)
        self.flush_count += 1
        self.rows_written += len(deltas)
        self._truncate_wal()

    # --- WAL ---------------------------------------------------------------
    def _truncate_wal(self) -> None:
        if not self.wal_path or self._wal is None:
            return
        # Buffer is already persisted to the store; the WAL can be reset.
        self._wal.seek(0)
        self._wal.truncate()
        self._wal.flush()

    def _recover_wal(self) -> None:
        if not self.wal_path or not os.path.exists(self.wal_path):
            return
        recovered: Dict[str, int] = {}
        with open(self.wal_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                query, _, w = line.partition("\t")
                try:
                    weight = int(w) if w else 1
                except ValueError:
                    weight = 1
                recovered[query] = recovered.get(query, 0) + weight
        if recovered:
            now = time.time()
            self._on_flush(recovered, now)
            self.searches_received += sum(recovered.values())
            self.flush_count += 1
            self.rows_written += len(recovered)
        # clear the recovered log
        open(self.wal_path, "w", encoding="utf-8").close()

    # --- metrics -----------------------------------------------------------
    def stats(self) -> dict:
        with self._lock:
            pending = len(self._buffer)
        reduction = (
            round(self.searches_received / self.rows_written, 2)
            if self.rows_written
            else None
        )
        return {
            "searches_received": self.searches_received,
            "db_row_writes": self.rows_written,
            "flush_count": self.flush_count,
            "pending_in_buffer": pending,
            "max_buffer_seen": self.max_buffer_seen,
            "write_reduction_factor": reduction,
            "batch_size": self.batch_size,
            "flush_interval_s": self.flush_interval,
        }
