"""Performance harness for the search typeahead system.

Measures the three numbers the assignment asks for (section 10 + submission):
  1. Suggestion latency  -> p50/p95/p99 (cold cache vs warm cache)
  2. Cache hit rate
  3. Write reduction from batching (searches received vs DB row writes)

Run the server first:  uvicorn backend.app:app
Then:                   python scripts/benchmark.py

Uses only the standard library (urllib) so there are no extra dependencies.
"""
from __future__ import annotations

import argparse
import json
import random
import time
import urllib.request

PREFIXES = ["i", "ip", "iph", "iphone", "sa", "sam", "lap", "lapt", "head",
            "wir", "java", "py", "best", "how", "ssd", "key", "mou", "gam",
            "blu", "char", "moni", "rou", "tab", "cam"]


def _get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as r:
        return json.loads(r.read())


def _post(base, path, body):
    data = json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def percentiles(samples):
    s = sorted(samples)
    n = len(s)
    def p(q):
        return round(s[min(n - 1, int(q / 100 * n))] * 1000, 3)  # ms
    return {"p50": p(50), "p95": p(95), "p99": p(99),
            "max": round(s[-1] * 1000, 3), "mean": round(sum(s) / n * 1000, 3)}


def bench_suggest(base, n, label):
    lat = []
    for _ in range(n):
        p = random.choice(PREFIXES)
        t0 = time.perf_counter()
        _get(base, f"/suggest?q={p}&mode=basic")
        lat.append(time.perf_counter() - t0)
    print(f"\n[{label}] {n} /suggest requests (ms):")
    for k, v in percentiles(lat).items():
        print(f"    {k:<5} {v}")


def bench_writes(base, n):
    print(f"\n[writes] submitting {n} searches (heavy repetition to show aggregation)...")
    pool = ["iphone 15", "macbook pro", "gaming laptop", "wireless earbuds",
            "java tutorial", "system design", "ssd", "smart watch"]
    for _ in range(n):
        _post(base, "/search", {"query": random.choice(pool)})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--suggest", type=int, default=3000)
    ap.add_argument("--writes", type=int, default=2000)
    args = ap.parse_args()

    print(f"Target: {args.base}")
    print("Health:", _get(args.base, "/health"))

    # Cold then warm to show the cache effect.
    bench_suggest(args.base, args.suggest, "cold")
    bench_suggest(args.base, args.suggest, "warm")

    bench_writes(args.base, args.writes)
    time.sleep(3)  # allow the batch writer to flush

    stats = _get(args.base, "/stats")
    print("\n=== cache ===")
    print(f"    hit_rate: {stats['cache']['hit_rate'] * 100:.1f}%  "
          f"({stats['cache']['total_hits']} hits / {stats['cache']['total_lookups']} lookups)")
    for node in stats["cache"]["nodes"]:
        print(f"    {node['name']}: size={node['size']} hits={node['hits']} misses={node['misses']}")
    print("\n=== batch / write reduction ===")
    b = stats["batch"]
    print(f"    searches_received: {b['searches_received']}")
    print(f"    db_row_writes:     {b['db_row_writes']}")
    print(f"    flush_count:       {b['flush_count']}")
    print(f"    write_reduction:   {b['write_reduction_factor']}x")
    print("\n=== server-side suggest latency (µs) ===")
    print("   ", stats.get("suggest_latency_us"))
    print("\n=== consistent-hash ring ===")
    print("    nodes:", stats["ring_nodes"])
    for p in ["iphone", "java", "laptop", "samsung"]:
        d = _get(args.base, f"/cache/debug?prefix={p}")
        print(f"    prefix '{p}' -> {d['owner_node']} ({d['status']})")


if __name__ == "__main__":
    main()
