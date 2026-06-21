"""Render the architecture diagram as a PNG (docs/images/architecture.png).

Drawn with matplotlib so it embeds cleanly in the .docx report and the README.
Style matches the app: indigo accent, soft surfaces, green for trending.

Usage:  python scripts/generate_diagram.py
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "docs", "images", "architecture.png")

INK = "#2C3138"
MUTED = "#5D646D"
ACCENT = "#4259D6"
GREEN = "#1F9D55"
ORANGE = "#E0701A"
GREY = "#9aa0a8"


def box(ax, x, y, w, h, title, sub="", face="#EEF1F8", edge=ACCENT, tcolor=INK):
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.3,rounding_size=1.4",
        linewidth=1.8, edgecolor=edge, facecolor=face, zorder=2,
        mutation_aspect=0.55,
    )
    ax.add_patch(patch)
    ty = y + h / 2 + (1.4 if sub else 0)
    ax.text(x + w / 2, ty, title, ha="center", va="center",
            fontsize=11.5, fontweight="bold", color=tcolor, zorder=3)
    if sub:
        ax.text(x + w / 2, y + h / 2 - 1.7, sub, ha="center", va="center",
                fontsize=8.2, color=MUTED, zorder=3)


def arrow(ax, p1, p2, text="", color=ACCENT, ls="-", rad=0.0, fs=8.3, lblbg="white"):
    ax.annotate(
        "", xy=p2, xytext=p1,
        arrowprops=dict(arrowstyle="-|>", lw=1.7, color=color,
                        linestyle=ls, shrinkA=2, shrinkB=2,
                        connectionstyle=f"arc3,rad={rad}"),
        zorder=1,
    )
    if text:
        mx, my = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
        ax.text(mx, my, text, fontsize=fs, color=color, ha="center", va="center",
                bbox=dict(boxstyle="round,pad=0.18", fc=lblbg, ec="none"), zorder=4)


def main():
    fig, ax = plt.subplots(figsize=(9.2, 11.4))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    # ── nodes ──────────────────────────────────────────────────────────
    box(ax, 20, 87, 60, 9, "Frontend",
        "debounced input · keyboard nav · trending panel",
        face="#FFFFFF", edge=GREY)
    box(ax, 14, 70, 72, 9, "FastAPI  (app.py)",
        "request routing · latency sampling",
        face="#E3E9FF", edge=ACCENT)

    # left = read path
    box(ax, 5, 52, 40, 11, "Distributed Cache",
        "consistent-hash ring · N nodes · LRU + TTL",
        face="#E3E9FF", edge=ACCENT)
    box(ax, 5, 33, 40, 11, "Prefix Trie",
        "top-K candidates per node",
        face="#EEF1F8", edge=ACCENT)
    box(ax, 5, 14, 40, 11, "Ranked result → cache.set(TTL)",
        "basic = count · enhanced = +recency",
        face="#EEF1F8", edge=ACCENT)

    # right = write path
    box(ax, 55, 52, 40, 11, "TrendingTracker (live)",
        "decayed recency scores",
        face="#DEF3E6", edge=GREEN)
    box(ax, 55, 33, 40, 11, "BatchWriter",
        "buffer → aggregate → flush + WAL",
        face="#FCEBD9", edge=ORANGE)
    box(ax, 55, 14, 40, 11, "SQLite primary store",
        "source of truth (batched UPSERT)",
        face="#ECECF4", edge=GREY)

    # ── flow arrows ────────────────────────────────────────────────────
    arrow(ax, (40, 87), (40, 79), "GET /suggest", color=ACCENT)
    arrow(ax, (60, 87), (60, 79), "POST /search", color=GREEN)

    arrow(ax, (32, 70), (25, 63), color=ACCENT, rad=0.15)
    arrow(ax, (68, 70), (75, 63), color=GREEN, rad=-0.15)

    # read path downward
    arrow(ax, (25, 52), (25, 44), "miss", color=ACCENT)
    arrow(ax, (25, 33), (25, 25), "rank top-10", color=ACCENT)
    # cache hit short-circuits back to the response
    ax.text(46.5, 57.5, "hit → return", fontsize=8.2, color=ACCENT,
            ha="left", va="center", style="italic")
    # response back to the user (far-left curve)
    arrow(ax, (5, 19.5), (20, 88), "response", color=GREY, rad=0.32, lblbg="white")

    # write path
    arrow(ax, (78, 70), (88, 44), "enqueue count", color=ORANGE, rad=-0.34)
    ax.text(75, 49, "record recency", fontsize=8.2, color=GREEN,
            ha="center", va="center", style="italic")
    arrow(ax, (75, 33), (75, 25), "flush (single txn)", color=ORANGE)

    # feedback: flush refreshes the trie and invalidates the cache
    arrow(ax, (55, 36), (45, 37.5), "refresh counts", color=GREY, ls=(0, (4, 3)), rad=0.0)
    arrow(ax, (60, 33), (44, 55), "invalidate prefixes", color=GREY,
          ls=(0, (4, 3)), rad=0.35, fs=8)

    # ── titles / band labels ───────────────────────────────────────────
    ax.text(25, 66.5, "READ PATH", fontsize=10, color=ACCENT,
            fontweight="bold", ha="center", alpha=0.8)
    ax.text(75, 66.5, "WRITE PATH", fontsize=10, color=GREEN,
            fontweight="bold", ha="center", alpha=0.85)

    fig.suptitle("Search Typeahead — System Architecture",
                 fontsize=15, fontweight="bold", color=INK, y=0.965)

    fig.savefig(OUT, dpi=170, bbox_inches="tight", facecolor="white", pad_inches=0.25)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
