"""Which signals, seen at the moment of a fill, predict the fill's 5 s mark-out?

    .venv\\Scripts\\python.exe tools\\fill_diagnostics.py logs\\paper [engine ...]

Joins each `fill` event with its own `markout` events (same engine, symbol, nearest time) and buckets the
5 s mark-out by: reference move in the last 250 ms / 1 s in the fill's adverse direction, Lighter tape flow
in the last 1 s in the adverse direction, and top-3 book imbalance. Pure standard library.
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def load(folder: Path, engine: str) -> list[dict]:
    out = []
    for f in sorted(folder.glob(f"{engine}-*.jsonl")):
        for line in open(f, encoding="utf-8"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def join(ev: list[dict], h: int = 5) -> list[tuple[dict, float]]:
    fills = [e for e in ev if e["kind"] == "fill" and e.get("maker", True)]
    mos = defaultdict(list)
    for e in ev:
        if e["kind"] == "markout" and int(e["h"]) == h:
            mos[e["sym"]].append(e)
    out = []
    used = set()
    for f in fills:
        cands = [m for m in mos[f["sym"]] if id(m) not in used and 0 <= m["t"] - f["t"] - h <= 1.5]
        if cands:
            m = min(cands, key=lambda m: m["t"])
            used.add(id(m))
            out.append((f, m["bps"]))
    return out


def bucket(rows, key, edges):
    res = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        v = [mo for f, mo in rows if f.get(key) is not None and lo <= key_val(f, key) < hi]
        if v:
            res.append((lo, hi, len(v), statistics.fmean(v)))
    return res


def key_val(f, key):
    adverse = 1.0 if f["side"] == "sell" else -1.0           # a sell is hurt by prices rising
    if key in ("refmv250", "refmv1s"):
        return adverse * f[key]
    if key == "flow1s":
        return adverse * f[key]
    if key == "imb":
        return -adverse * f[key]                             # bids heavier = price likely up = bad for a sell
    return f[key]


def main(argv) -> int:
    folder = Path(argv[1]) if len(argv) > 1 else Path("logs/paper")
    engines = argv[2:] or sorted({p.name.rsplit("-", 1)[0] for p in folder.glob("*-????????.jsonl")} - {"app"})
    for eng in engines:
        rows = join(load(folder, eng))
        if len(rows) < 20:
            print(f"{eng}: {len(rows)} joined fills, too few")
            continue
        print(f"\n== {eng}: {len(rows)} fills, mean 5 s mark-out {statistics.fmean(m for _, m in rows):+.2f} bps")
        for key, edges in (("refmv250", [-99, -0.5, 0, 0.5, 1, 2, 99]), ("refmv1s", [-99, -1, 0, 1, 2, 4, 99]),
                           ("flow1s", [-1e9, -2000, 0, 2000, 10000, 1e9]), ("imb", [-1.01, -0.5, 0, 0.5, 1.01])):
            parts = "  ".join(f"[{lo:g},{hi:g}) n={n} {m:+.2f}" for lo, hi, n, m in bucket(rows, key, edges))
            print(f"  {key:9} (adverse +): {parts}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
