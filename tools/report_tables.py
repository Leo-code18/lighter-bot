"""Markdown tables for docs/report.md from one or more paper-run folders.

    .venv\\Scripts\\python.exe tools\\report_tables.py logs\\paper logs\\paper-testnet
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lbot.report import _events, engines_in, summarize  # noqa: E402


def f(x, nd=2):
    return "-" if x is None else f"{x:,.{nd}f}"


def main(argv) -> int:
    for folder in map(Path, argv[1:] or ["logs/paper"]):
        rows = []
        for eng in engines_in(folder):
            s = summarize(_events(folder, eng))
            if s:
                rows.append((eng, s))
        print(f"\n#### {folder}\n")
        print("| variant | hours | fills | fills/h | volume/day $ | P&L $ | P&L/day $ | P&L per $1M vol | edge bps | "
              "mark-out 1 s / 5 s / 30 s bps | max abs inv $ | both sides quoted % | batches/min |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for eng, s in rows:
            mo = s["markout_bps"]
            mos = " / ".join(f(mo[h][0]) if h in mo else "-" for h in (1, 5, 30))
            mx = max((max(abs(v["min"]), abs(v["max"])) for v in s["inv"].values()), default=0.0)
            up = s["up_pct"] or {}
            upm = sum(up.values()) / len(up) if up else None
            bpm = (s["sent"] or {}).get("batches", 0) / max(1e-9, s["hours"] * 60)
            per_m = None if s["pnl_bps_of_volume"] is None else s["pnl_bps_of_volume"] * 100
            print(f"| {eng} | {f(s['hours'])} | {s['fills']} | {f(s['fills_per_hour'], 0)} | "
                  f"{f(s['volume_per_day'], 0)} | {f(s['pnl_net'])} | {f(s['pnl_per_day'])} | {f(per_m, 0)} | "
                  f"{f(s['edge_bps_mean'])} | {mos} | {f(mx, 0)} | {f(upm, 0)} | {f(bpm, 1)} |")
        print("\nInventory range per market (USD, min / max):\n")
        print("| variant | " + " | ".join(["BTC", "ETH", "SOL"]) + " |")
        print("|---|---|---|---|")
        for eng, s in rows:
            cells = []
            for m in ("BTC", "ETH", "SOL"):
                v = s["inv"].get(m)
                cells.append("-" if not v else f"{v['min']:+.0f} / {v['max']:+.0f}")
            print(f"| {eng} | " + " | ".join(cells) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
