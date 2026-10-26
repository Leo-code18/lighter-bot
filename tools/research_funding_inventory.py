"""Data inventory for the report: per venue, markets, rows, history span, native interval. Prints a markdown table.

    python tools/research_funding_inventory.py
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_common import ALL_VENUES, FUND  # noqa: E402


def main() -> None:
    print("| Venue | Markets (coins) | Rows | History start (UTC) | End (UTC) | Native interval | Size MB |")
    print("|---|---|---|---|---|---|---|")
    tot_rows = 0
    for v in ALL_VENUES:
        p = FUND / f"{v}.csv"
        if not p.exists():
            print(f"| {v} | - | - | - | - | - | - |")
            continue
        coins, syms, n, lo, hi, ivs = set(), set(), 0, 1 << 62, 0, {}
        with p.open(newline="") as f:
            for r in csv.DictReader(f):
                coins.add(r["coin"])
                syms.add(r["sym"])
                n += 1
                t = int(r["ts_ms"])
                lo, hi = min(lo, t), max(hi, t)
                ivs[r["interval_h"]] = ivs.get(r["interval_h"], 0) + 1
        tot_rows += n
        iv = "/".join(f"{k}h" for k, _ in sorted(ivs.items(), key=lambda kv: -kv[1])[:3])
        fmt = lambda t: datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%Y-%m-%d")  # noqa: E731
        print(f"| {v} | {len(syms)} ({len(coins)}) | {n:,} | {fmt(lo)} | {fmt(hi)} | {iv} | {p.stat().st_size / 1e6:.1f} |")
    print(f"\nTotal rows: {tot_rows:,}")


if __name__ == "__main__":
    main()
