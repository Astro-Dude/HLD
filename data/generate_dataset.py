"""Generate a realistic search-query dataset (>= 100k rows) with counts.

Why synthetic? It is fully self-contained (no network/licensing), reproducible
(fixed seed), and produces a realistic *prefix distribution* + Zipfian counts,
which is exactly what stresses a typeahead system. To use a real open-source
dataset instead (e.g. AOL query logs, Wikipedia page titles, Amazon product
titles), produce a CSV with the same `query,count` header and point the loader
at it. See data/README.md.

Counts follow a Zipf-like law (a few head queries are searched a lot, a long
tail is searched rarely) which mirrors real search traffic.
"""
import csv
import os
import random

SEED = 42
TARGET_ROWS = 120_000
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "queries.csv")

BRANDS = [
    "apple", "samsung", "sony", "dell", "hp", "lenovo", "asus", "acer", "lg",
    "nike", "adidas", "puma", "bosch", "philips", "canon", "nikon", "xiaomi",
    "oneplus", "google", "microsoft", "logitech", "jbl", "boat", "realme",
    "intel", "amd", "nvidia", "corsair", "razer", "anker", "amazon",
]
PRODUCTS = [
    "iphone", "iphone 15", "iphone 15 pro", "galaxy s24", "macbook air",
    "macbook pro", "laptop", "gaming laptop", "headphones", "earbuds",
    "wireless earbuds", "bluetooth speaker", "smart watch", "fitness band",
    "monitor", "4k monitor", "keyboard", "mechanical keyboard", "mouse",
    "gaming mouse", "charger", "usb c charger", "power bank", "router",
    "webcam", "microphone", "ssd", "external ssd", "hard drive", "graphics card",
    "processor", "ram", "tablet", "ipad", "kindle", "tv", "smart tv", "soundbar",
    "camera", "dslr camera", "drone", "printer", "office chair", "standing desk",
]
CATEGORIES = [
    "electronics", "computers", "accessories", "audio", "wearables", "home",
    "kitchen", "gaming", "photography", "networking", "storage", "mobile",
]
MODIFIERS = [
    "", "review", "price", "best", "cheap", "buy", "online", "2024", "2025",
    "deals", "near me", "vs", "specs", "for students", "pro", "max", "plus",
    "with warranty", "refurbished", "wireless", "portable", "compact",
]
ATTRS = [
    "", "black", "white", "silver", "blue", "red", "green", "rose gold",
    "64gb", "128gb", "256gb", "512gb", "1tb", "2tb", "16gb", "32gb",
    "mini", "pro", "max", "pro max", "lite", "ultra", "2nd gen", "3rd gen",
    "13 inch", "15 inch", "27 inch", "wireless", "rgb", "bluetooth",
]
HOWTO = [
    "how to reset", "how to setup", "how to connect", "how to fix",
    "best way to clean", "what is the best", "where to buy", "is it worth",
]
TUTORIALS = [
    "java tutorial", "python tutorial", "javascript tutorial", "sql tutorial",
    "react tutorial", "docker tutorial", "kubernetes basics", "git commands",
    "system design", "data structures", "machine learning", "rest api design",
    "consistent hashing", "load balancing", "caching strategies",
]


def zipf_count(rank: int) -> int:
    """Higher rank (less popular) -> lower count, with some noise."""
    base = 200_000 / (rank ** 0.85)
    noise = random.uniform(0.6, 1.4)
    return max(1, int(base * noise))


def main() -> None:
    random.seed(SEED)
    seen: set[str] = set()
    queries: list[str] = []

    def add(q: str) -> None:
        q = " ".join(q.split()).strip().lower()
        if q and q not in seen:
            seen.add(q)
            queries.append(q)

    # Seed the obvious head queries from the assignment example first.
    for q in ["iphone", "iphone 15", "iphone charger", "java tutorial"]:
        add(q)

    for p in PRODUCTS:
        for m in MODIFIERS:
            add(f"{p} {m}")
            add(f"{m} {p}" if m else p)
    for b in BRANDS:
        for p in PRODUCTS:
            add(f"{b} {p}")
        for c in CATEGORIES:
            add(f"{b} {c}")
    for h in HOWTO:
        for p in PRODUCTS:
            add(f"{h} {p}")
    for t in TUTORIALS:
        add(t)
        for m in ["", "for beginners", "advanced", "pdf", "free", "course",
                  "interview questions", "examples", "cheat sheet", "2025"]:
            add(f"{t} {m}")

    # brand + product + attribute (3-token) combos.
    for b in BRANDS:
        for p in PRODUCTS:
            for a in random.sample(ATTRS, 8):
                add(f"{b} {p} {a}")

    # Fill the long tail with brand+product+attr+modifier combos until target.
    tries = 0
    while len(queries) < TARGET_ROWS and tries < TARGET_ROWS * 40:
        tries += 1
        b = random.choice(BRANDS)
        p = random.choice(PRODUCTS)
        a = random.choice(ATTRS)
        m = random.choice(MODIFIERS)
        add(f"{b} {p} {a} {m}")

    random.shuffle(queries)  # so rank/count is not correlated with build order
    rows = [(q, zipf_count(i + 1)) for i, q in enumerate(queries[:TARGET_ROWS])]

    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["query", "count"])
        w.writerows(rows)

    total = sum(c for _, c in rows)
    print(f"Wrote {len(rows):,} queries to {OUT}")
    print(f"Total search volume: {total:,}")
    print("Sample head queries:")
    for q, c in sorted(rows, key=lambda r: -r[1])[:5]:
        print(f"  {q:<30} {c:,}")


if __name__ == "__main__":
    main()
