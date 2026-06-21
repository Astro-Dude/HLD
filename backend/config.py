"""Central configuration for the search typeahead system.

Every tunable knob lives here so design choices are easy to find and explain
during the viva. Values can be overridden with environment variables.
"""
import os


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


# --- Paths -----------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DATASET_CSV = os.path.join(DATA_DIR, "queries.csv")
DB_PATH = os.path.join(DATA_DIR, "queries.db")
WAL_PATH = os.path.join(DATA_DIR, "batch.wal")
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")

# --- Suggestions -----------------------------------------------------------
MAX_SUGGESTIONS = _int("MAX_SUGGESTIONS", 10)
# How many candidates each trie node keeps. Larger than MAX_SUGGESTIONS so the
# recency-aware re-ranker has room to reorder without re-scanning the subtree.
CANDIDATES_PER_NODE = _int("CANDIDATES_PER_NODE", 50)

# --- Distributed cache -----------------------------------------------------
CACHE_NODES = _int("CACHE_NODES", 4)            # number of logical cache nodes
CACHE_VNODES = _int("CACHE_VNODES", 150)        # virtual nodes per physical node
CACHE_TTL_SECONDS = _float("CACHE_TTL_SECONDS", 30.0)
CACHE_NODE_CAPACITY = _int("CACHE_NODE_CAPACITY", 5000)  # per-node LRU capacity

# --- Batch writes ----------------------------------------------------------
BATCH_SIZE = _int("BATCH_SIZE", 200)            # flush when buffer reaches this
BATCH_FLUSH_INTERVAL = _float("BATCH_FLUSH_INTERVAL", 2.0)  # seconds
BATCH_WAL_ENABLED = os.getenv("BATCH_WAL_ENABLED", "1") == "1"

# --- Trending / recency ----------------------------------------------------
# Half-life (seconds) for the exponentially-decayed recency counter. After this
# many seconds a query's recent score halves -> short-lived spikes fade out.
RECENCY_HALF_LIFE = _float("RECENCY_HALF_LIFE", 300.0)
# Weights for the enhanced (recency-aware) ranking score.
WEIGHT_BASE = _float("WEIGHT_BASE", 1.0)        # all-time popularity weight
WEIGHT_RECENT = _float("WEIGHT_RECENT", 3.0)    # recent-activity weight
TRENDING_SIZE = _int("TRENDING_SIZE", 10)

# --- Misc ------------------------------------------------------------------
NEW_QUERY_INITIAL_COUNT = _int("NEW_QUERY_INITIAL_COUNT", 1)
