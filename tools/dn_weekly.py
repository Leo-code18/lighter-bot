r"""Loop 2 of the self-improving design: weekly cost per point, with a human in the loop.

After each Tuesday points credit, Jenson reads the points from TxFlow's Points dashboard and records them:

    .venv\Scripts\python.exe tools\dn_weekly.py --channel dn-live --points 412 [--epoch 2026-10-26]

It takes that epoch's ledger (the weekly scorecard: net P&L, funding, maker edge, fees, legging) from the bot's journal (the `epoch` record written when the week rolled over; the
latest `ledger` record for the running week), computes cost per point, appends a row to
logs/dn-points-history.csv, and prints the history. The Opus orchestrator reads that table and PROPOSES a
config diff (holding time, rebalance cadence, OI/volume mix); Jenson approves. Nothing here changes config:
with about 20 weekly samples left in Season 1, there is too little data to learn from automatically.

    .venv\Scripts\python.exe tools\dn_weekly.py --channel dn-live            (print the history only)
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HIST = ROOT / "logs" / "dn-points-history.csv"
FIELDS = ["epoch", "channel", "points", "pnl_usd", "funding", "maker_edge_usd", "tx_fees", "hl_fees", "legging_cost",
          "cost_usd", "usd_per_point", "tx_volume", "avg_oi_usd", "taker_hedge_usd", "hours", "turnover",
          "recorded_utc"]


def epoch_records(channel: str) -> dict[str, dict]:
    """epoch start (YYYY-MM-DD, a Monday) -> its last ledger record."""
    out: dict[str, dict] = {}
    for f in sorted((ROOT / "logs" / channel).glob("dn-*.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") in ("ledger", "epoch") and r.get("epoch"):
                day = datetime.fromtimestamp(r["epoch"], timezone.utc).strftime("%Y-%m-%d")
                if r["kind"] == "epoch" or out.get(day, {}).get("kind") != "epoch":
                    out[day] = r
    return out


def turnover_of(channel: str) -> str:
    for f in sorted((ROOT / "logs" / channel).glob("dn-*.jsonl"), reverse=True):
        for line in reversed(f.read_text(encoding="utf-8", errors="replace").splitlines()):
            if '"kind": "start"' in line:
                try:
                    return json.loads(line).get("turnover", "?")
                except ValueError:
                    return "?"
    return "?"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", default="dn-live")
    ap.add_argument("--points", type=float, default=None, help="points TxFlow credited for the epoch")
    ap.add_argument("--epoch", default=None, help="Monday the epoch started, YYYY-MM-DD (default: the last complete one)")
    a = ap.parse_args(argv)
    if a.points is not None:
        recs = epoch_records(a.channel)
        done = sorted(d for d, r in recs.items() if r["kind"] == "epoch")
        day = a.epoch or (done[-1] if done else None)
        if day is None or day not in recs:
            print(f"no ledger for epoch {day!r} in logs/{a.channel} (have {sorted(recs)})", file=sys.stderr)
            return 1
        r = recs[day]
        funding = r.get("funding_tx", 0.0) + r.get("funding_hl", 0.0)
        # cost per point: what the week cost net of funding; if the week made money, the points were free
        row = {"epoch": day, "channel": a.channel, "points": a.points, "pnl_usd": r.get("pnl_usd"),
               "funding": round(funding, 4), "maker_edge_usd": r.get("maker_edge_usd"), "tx_fees": r.get("tx_fees"),
               "hl_fees": r.get("hl_fees"), "legging_cost": r.get("legging_cost"), "cost_usd": r.get("cost_usd"),
               "usd_per_point": (round(max(-r["pnl_usd"], 0.0) / a.points, 4)
                                 if a.points and r.get("pnl_usd") is not None else None),   # no P&L: unknown
               "tx_volume": r.get("tx_volume"), "avg_oi_usd": r.get("avg_oi_usd"),
               "taker_hedge_usd": r.get("taker_hedge_usd"),
               "hours": r.get("hours"), "turnover": turnover_of(a.channel),
               "recorded_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")}
        old = list(csv.DictReader(open(HIST, encoding="utf-8"))) if HIST.exists() else []
        keep = [x for x in old if (x.get("epoch"), x.get("channel")) != (day, a.channel)]   # re-runs replace
        HIST.parent.mkdir(parents=True, exist_ok=True)
        with open(HIST, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()                                  # always the current header (old files migrate)
            for x in keep:
                w.writerow({k: x.get(k) for k in FIELDS})
            w.writerow(row)
    if not HIST.exists():
        print("no weekly rows yet: run with --points after a Tuesday credit")
        return 0
    rows = list(csv.DictReader(open(HIST, encoding="utf-8")))
    f = lambda r, k: float(r.get(k) or 0)                    # noqa: E731
    print("| Epoch | Points | Net P&L | Funding | Maker edge | Fees | Legging | $ / point | Volume | Avg OI | Turnover |\n"
          "|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['epoch']} | {f(r, 'points'):,.0f} | ${f(r, 'pnl_usd'):+.2f} | ${f(r, 'funding'):+.2f} | "
              f"${f(r, 'maker_edge_usd'):+.2f} | ${f(r, 'tx_fees') + f(r, 'hl_fees'):.2f} | ${f(r, 'legging_cost'):.2f} | "
              f"{r.get('usd_per_point') or '-'} | ${f(r, 'tx_volume'):,.0f} | ${f(r, 'avg_oi_usd'):,.0f} | "
              f"{r.get('turnover')} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
