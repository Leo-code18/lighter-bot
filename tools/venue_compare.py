"""Paper comparison of two venues over the SAME wall-clock window (the overlap of both runs), variant by
variant: fills, maker share, $ volume/day, fees paid/day (a TxFlow points input), P&L after fees, and
order traffic. P&L is the change of the engine's marked-to-mid net P&L (fees included) inside the window.

    .venv\\Scripts\\python.exe tools\\venue_compare.py logs\\paper logs\\paper-txflow ^
        --pairs w3=tx_w3,w5=tx_w5,w3_all_g1=tx_w3_all_g1,w5_all_g1=tx_w5_all_g1,w8_all_g1=tx_w8_all_g1
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lbot.report import _events  # noqa: E402


def _run(ev: list[dict]) -> list[dict]:
    starts = [e for e in ev if e["kind"] == "start"]
    t0 = starts[-1]["t"] if starts else ev[0]["t"]
    return [e for e in ev if e["t"] >= t0]


def _span(ev):
    st = [e["t"] for e in ev if e["kind"] in ("status", "stop")]
    return (min(st), max(st)) if st else (None, None)


def window_stats(ev: list[dict], a: float, b: float) -> dict:
    st = [e for e in ev if e["kind"] in ("status", "stop") and "pnl_net" in e and a <= e["t"] <= b]
    if len(st) < 2:
        return {}
    s0, s1 = st[0], st[-1]
    stamps = [e["t"] for e in st]
    active = sum(y - x for x, y in zip(stamps, stamps[1:]) if y - x <= 120)
    hours = max(1e-9, active / 3600)
    fills = [e for e in ev if e["kind"] == "fill" and s0["t"] < e["t"] <= s1["t"]]
    per = defaultdict(lambda: {"fills": 0, "usd": 0.0, "fees": 0.0, "cash": 0.0})
    for f in fills:
        d = per[f["sym"]]
        d["fills"] += 1
        d["usd"] += f["usd"]
        d["fees"] += f.get("fee") or 0.0
        d["cash"] += f["usd"] if f["side"] == "sell" else -f["usd"]
    inv0, inv1 = s0.get("inv_usd") or {}, s1.get("inv_usd") or {}
    for sym in set(inv0) | set(inv1) | set(per):
        d = per[sym]
        d["pnl"] = d["cash"] - d["fees"] + inv1.get(sym, 0.0) - inv0.get(sym, 0.0)
    sent0, sent1 = s0.get("sent") or {}, s1.get("sent") or {}
    dsent = {k: sent1.get(k, 0) - sent0.get(k, 0) for k in sent1}
    vol = sum(f["usd"] for f in fills)
    fees = sum(f.get("fee") or 0.0 for f in fills)
    day = 24 / hours
    mo = defaultdict(list)
    for e in ev:
        if e["kind"] == "markout" and s0["t"] < e["t"] <= s1["t"]:
            mo[int(e["h"])].append(e["bps"])
    return {
        "hours": hours, "fills": len(fills), "maker_pct": 100 * sum(1 for f in fills if f.get("maker", True))
        / max(1, len(fills)), "vol_day": vol * day, "fees_day": fees * day, "fees": fees,
        "pnl": s1["pnl_net"] - s0["pnl_net"], "pnl_day": (s1["pnl_net"] - s0["pnl_net"]) * day,
        "pnl_gross_day": (s1["pnl_net"] - s0["pnl_net"] + fees) * day,
        "mod_min": dsent.get("modify", 0) / (hours * 60), "req_min": sum(dsent.get(k, 0) for k in
                                                                          ("place", "modify", "cancel")) / (hours * 60),
        "mo5": (sum(mo[5]) / len(mo[5])) if mo.get(5) else None,
        "per": {s: dict(d, vol_day=d["usd"] * day, fees_day=d["fees"] * day, pnl_day=d["pnl"] * day)
                for s, d in per.items()},
    }


def f(x, nd=2):
    return "-" if x is None else f"{x:,.{nd}f}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--pairs", required=True, help="engineA=engineB,...")
    ap.add_argument("--names", default="Lighter-RH,TxFlow")
    x = ap.parse_args(argv)
    na, nb = x.names.split(",")
    pairs = [p.split("=") for p in x.pairs.split(",")]
    runs = {}
    for ea, eb in pairs:
        runs[(na, ea)] = _run(_events(Path(x.a), ea))
        runs[(nb, eb)] = _run(_events(Path(x.b), eb))
    spans = [_span(ev) for ev in runs.values()]
    a = max(s[0] for s in spans if s[0])
    b = min(s[1] for s in spans if s[1])
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")  # noqa: E731
    print(f"Window (overlap of all runs): {iso(a)} to {iso(b)} ({(b - a) / 3600:.2f} h)\n")
    print("| variant | venue | active h | fills | maker % | $ volume/day | fees $/day | P&L after fees $/day | "
          "P&L before fees $/day | mark-out 5 s bps | modifies/min | orders+modifies+cancels/min |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    stats = {}
    for ea, eb in pairs:
        for venue, eng in ((na, ea), (nb, eb)):
            s = window_stats(runs[(venue, eng)], a, b)
            stats[(venue, eng)] = s
            if not s:
                print(f"| {ea} | {venue} | no data | | | | | | | | | |")
                continue
            print(f"| {ea} | {venue} | {f(s['hours'])} | {s['fills']} | {f(s['maker_pct'], 0)} | {f(s['vol_day'], 0)} | "
                  f"{f(s['fees_day'])} | {f(s['pnl_day'])} | {f(s['pnl_gross_day'])} | {f(s['mo5'])} | "
                  f"{f(s['mod_min'], 1)} | {f(s['req_min'], 1)} |")
    print("\nPer market (same window):\n")
    print("| variant | market | venue | fills | $ volume/day | fees $/day | P&L after fees $/day |")
    print("|---|---|---|---|---|---|---|")
    for ea, eb in pairs:
        for sym in ("BTC", "ETH", "SOL"):
            for venue, eng in ((na, ea), (nb, eb)):
                d = (stats.get((venue, eng)) or {}).get("per", {}).get(sym)
                if d is None:
                    print(f"| {ea} | {sym} | {venue} | 0 | 0 | 0.00 | 0.00 |")
                    continue
                print(f"| {ea} | {sym} | {venue} | {d['fills']} | {f(d['vol_day'], 0)} | {f(d['fees_day'])} | "
                      f"{f(d['pnl_day'])} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
