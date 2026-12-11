r"""The paper matrix in one table: every run's ledger summed over the points epochs it crossed, plus its trims,
hedge delays, equity change and an estimate of TxFlow points (same model as tools/dn_points.py).

    .venv\Scripts\python.exe tools\dn_matrix.py logs\dn-paper-rh-5x logs\dn-paper-rh-10x logs\dn-paper-rh-20x
        logs\dn-paper-rh-10x-floor [--platform-vol 114e6 --platform-oi 85e6] [--until 2026-10-30T01:41:45+08:00]

A run the supervisor restarted (a paper restart starts flat, its ledger from 0) is summed segment by segment; --until
drops every record after that time (journals are cumulative, so the last ledger before it is the state then).

Costs here are what the run SPENT (fees + legging - funding; trims are inside fees + legging). Net P&L is the pair's
equity change, which also moves with the TxFlow/Lighter basis on open positions (a mark, not a cost: it comes back
when the basis returns to its average). Points are an estimate: TxFlow publishes no formula; Lighter-RH points are
not modelled at all.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

POOL = 1_250_000
SUM = ("tx_volume", "hl_volume", "tx_fees", "hl_fees", "funding_tx", "funding_hl", "legging_cost", "oi_usd_h",
       "hl_oi_usd_h", "hours", "hours_in_market", "forced_flattens", "maker_edge_usd", "taker_hedge_usd",
       "delever_events", "delever_taker_events", "delever_cost_usd", "delever_usd", "activity_trades", "tx_fills",
       "hl_fills")


def run_stats(folder: Path, until: float | None = None) -> dict:
    segs: list[dict[float, dict]] = [{}]                 # one ledger per process run: a restart starts from 0
    seg_eq: list[list[float]] = [[]]                     # pair equity at every ledger record (start + epoch P&L)
    start = None
    delays, naked = [], []
    kinds: dict[str, int] = {}
    max_inv = 0.0                                        # largest |TxFlow notional| after any fill
    for f in sorted(folder.glob("dn-*.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if until is not None and float(r.get("t") or 0.0) > until:
                continue
            k = r.get("kind")
            kinds[k] = kinds.get(k, 0) + 1
            per_epoch, eq_series = segs[-1], seg_eq[-1]
            if k == "start":
                if start is None:
                    start = r
                elif per_epoch and r.get("resumed") is not True:
                    # a resumed paper run (paper.resume: `start` with resumed true) carries its ledger on, so it
                    # is the same segment: counted as a new one, every restart added the whole week again
                    segs.append({})
                    seg_eq.append([])
            elif k in ("ledger", "epoch") and r.get("epoch") is not None:
                if k == "epoch" or per_epoch.get(r["epoch"], {}).get("kind") != "epoch":
                    per_epoch[r["epoch"]] = {**r, "kind": k}
                if r.get("start_equity") is not None:
                    eq_series.append(float(r["start_equity"]) + float(r.get("pnl_usd") or 0.0))
            elif k == "fill" and r.get("leg") == "txflow":
                max_inv = max(max_inv, abs(float(r.get("pos") or 0.0)) * float(r.get("px") or 0.0))
            elif k == "hedged":
                delays.append(float(r.get("after_s") or 0.0))
    eps = [e for per_epoch in segs for e in per_epoch.values()]
    tot = {key: sum(float(e.get(key) or 0.0) for e in eps) for key in SUM}
    worst = {leg: min((e[f"worst_liq_{leg}"] for e in eps if e.get(f"worst_liq_{leg}") is not None),
                      default=None) for leg in ("tx", "hl")}
    eq = None
    summ = folder / "summary.md"
    if summ.exists() and until is None:                  # the live summary is the last segment's state now
        m = re.search(r"Pair equity ([\d,.\-]+)", summ.read_text(encoding="utf-8"))
        eq = float(m.group(1).replace(",", "")) if m else None
    cap = (start or {}).get("capital_txflow", 0) + (start or {}).get("capital_hedge", 0)
    # one equity path: each segment restarts at the capital, so it is shifted by the P&L of the segments before it
    path, done = ([cap] if cap else []), 0.0
    for i, eq_series in enumerate(seg_eq):
        last = eq if (i == len(seg_eq) - 1 and eq is not None) else (eq_series[-1] if eq_series else cap)
        path += [e + done for e in eq_series] + [last + done]
        done += last - cap
    peak, dd = None, 0.0
    for e in path:
        peak = e if peak is None else max(peak, e)
        dd = min(dd, e - peak)
    equity = cap + done if (eq is not None or any(seg_eq)) else None
    return {"tot": tot, "worst": worst, "delays": sorted(delays), "kinds": kinds, "start": start or {},
            "equity": equity, "capital": cap, "max_inv": max_inv, "drawdown": dd,
            "segments": sum(1 for s in segs if s)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--platform-vol", type=float, default=None, help="TxFlow 24h perp volume, USD")
    ap.add_argument("--platform-oi", type=float, default=None, help="TxFlow open interest, USD")
    ap.add_argument("--platform-fee-bps", type=float, default=3.0)
    ap.add_argument("--until", default=None, help="ignore records after this time (ISO with offset, or epoch s)")
    a = ap.parse_args(argv)
    until = None
    if a.until:
        from datetime import datetime
        until = float(a.until) if a.until.replace(".", "", 1).isdigit() else datetime.fromisoformat(a.until).timestamp()
    if a.platform_vol and a.platform_oi:
        vol24, oi_plat = a.platform_vol, a.platform_oi
    else:
        from dn_costmodel import snapshot
        s = snapshot()
        vol24, oi_plat = s["tx_vol_24h"], s["tx_oi"]
    rows = []
    for fo in a.folders:
        st = run_stats(Path(fo), until)
        t = st["tot"]
        h = t["hours"] or 1e-9
        k = 168.0 / h                                    # to a week
        avg_oi, avg_hl_oi = t["oi_usd_h"] / h, t["hl_oi_usd_h"] / h
        cost = t["tx_fees"] + t["hl_fees"] + t["legging_cost"] - t["funding_tx"] - t["funding_hl"]
        wk_vol, wk_fees = t["tx_volume"] * k, t["tx_fees"] * k
        plat_vol = vol24 * 7
        pts = (POOL * wk_vol / plat_vol + POOL * avg_oi / oi_plat
               + POOL * wk_fees / (plat_vol * a.platform_fee_bps / 1e4)) / 3
        lev = st["start"].get("leverage") or {}
        d = st["delays"]
        rows.append({
            "run": Path(fo).name.replace("dn-paper-", "") + (f" ({st['segments']} runs)" if st["segments"] > 1
                                                               else ""), "hours": h, "lev": lev.get("txflow"),
            "oi": avg_oi, "hl_oi": avg_hl_oi, "oi_per_usd": avg_oi / st["capital"] if st["capital"] else 0.0,
            "vol": t["tx_volume"], "hl_vol": t["hl_volume"], "funding_day": (t["funding_tx"] + t["funding_hl"]) / h * 24,
            "costs_day": (t["tx_fees"] + t["hl_fees"] + t["legging_cost"]) / h * 24, "net_cost_day": cost / h * 24,
            "pnl": None if st["equity"] is None else st["equity"] - st["capital"],
            "trims": f"{int(t['delever_events'])} ({int(t['delever_taker_events'])} taker)",
            "trim_cost": t["delever_cost_usd"], "worst": st["worst"], "fills": int(t["tx_fills"]),
            "hedge_med": d[len(d) // 2] if d else None, "hedge_max": d[-1] if d else None,
            "flattens": int(t["forced_flattens"]), "activity": int(t["activity_trades"]),
            "short": st["kinds"].get("activity_short", 0), "pts_wk": pts, "cost_wk": cost * k,
            "fills_all": int(t["tx_fills"] + t["hl_fills"]), "vol_day": t["tx_volume"] / h * 24,
            "fees_day": (t["tx_fees"] + t["hl_fees"]) / h * 24, "max_inv": st["max_inv"], "dd": st["drawdown"],
            "pnl_day": None if st["equity"] is None else (st["equity"] - st["capital"]) / h * 24})
    f1 = lambda x: "-" if x is None else f"{x:.1f}"          # noqa: E731
    print(f"Platform: ${vol24 / 1e6:.0f}M/24h TxFlow volume, ${oi_plat / 1e6:.0f}M OI.\n")
    print("| Run | Hours | Avg notional per leg (TxFlow / Lighter) | OI per $ collateral | TxFlow volume | Funding $/day | "
          "Fees + legging $/day | Net cost $/day | Net P&L (equity) | Trims | Trim cost | Worst liq % (tx / hl) | "
          "Hedge delay med / max s | Forced flattens | Floor trades / shortfalls | TxFlow points/week (E) | $ per point (E) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        cpp = (f"${r['cost_wk'] / r['pts_wk']:.3f}" if r["pts_wk"] and r["cost_wk"] > 0 else
               ("free (carry > costs)" if r["pts_wk"] else "-"))
        print(f"| {r['run']} | {r['hours']:.1f} | ${r['oi']:,.0f} / ${r['hl_oi']:,.0f} | {r['oi_per_usd']:.2f} | "
              f"${r['vol']:,.0f} | {r['funding_day']:+.3f} | {r['costs_day']:.3f} | {r['net_cost_day']:+.3f} | "
              f"{'-' if r['pnl'] is None else format(r['pnl'], '+.2f')} | {r['trims']} | "
              f"${r['trim_cost']:.2f} | {f1(r['worst']['tx'])} / {f1(r['worst']['hl'])} | "
              f"{f1(r['hedge_med'])} / {f1(r['hedge_max'])} | {r['flattens']} | {r['activity']} / {r['short']} | "
              f"{r['pts_wk']:,.0f} | {cpp} |")
    print()
    print("| Run | Fills (both legs) | TxFlow $ volume/day | Fees $/day | Net P&L $/day | Max inventory (TxFlow $) | "
          "Worst drawdown $ | Worst liq % (tx / hl) | Net positive? |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        pos = "-" if r["pnl"] is None else ("yes" if r["pnl"] > 0 else "no")
        print(f"| {r['run']} | {r['fills_all']} | ${r['vol_day']:,.0f} | {r['fees_day']:.3f} | "
              f"{'-' if r['pnl_day'] is None else format(r['pnl_day'], '+.3f')} | ${r['max_inv']:,.0f} | "
              f"{r['dd']:+.2f} | {f1(r['worst']['tx'])} / {f1(r['worst']['hl'])} | {pos} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
