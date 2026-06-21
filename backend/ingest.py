"""Dataset ingestion: CSV -> SQLite primary store.

Run automatically on first startup, or manually:  python -m backend.ingest
"""
from __future__ import annotations

import csv
import os
import subprocess
import sys

from . import config
from .store import QueryStore


def ensure_csv() -> None:
    if os.path.exists(config.DATASET_CSV):
        return
    print("[ingest] dataset CSV missing -> generating synthetic dataset...")
    script = os.path.join(config.DATA_DIR, "generate_dataset.py")
    subprocess.run([sys.executable, script], check=True)


def load_csv_rows(path: str):
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            q = (row.get("query") or "").strip().lower()
            if not q:
                continue
            try:
                c = int(row["count"])
            except (KeyError, ValueError):
                continue
            yield q, c


def ingest(force: bool = False) -> int:
    ensure_csv()
    store = QueryStore(config.DB_PATH)
    if not force and not store.is_empty():
        n = store.count_rows()
        print(f"[ingest] store already populated with {n:,} rows (skipping).")
        return n
    print(f"[ingest] loading {config.DATASET_CSV} into {config.DB_PATH} ...")
    n = store.bulk_insert(load_csv_rows(config.DATASET_CSV))
    print(f"[ingest] inserted {n:,} rows.")
    return n


if __name__ == "__main__":
    force = "--force" in sys.argv
    ingest(force=force)
