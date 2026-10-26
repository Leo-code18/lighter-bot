"""LIT paper backtest report: market maker on Lighter LIT perp / LIT-USDC spot / Lighter-RH LIT, with the
Liquidity Partner Program (LPP) estimate for LIT/USDC, next to the earlier BTC/ETH run.

    .venv\\Scripts\\python.exe tools\\lit_report.py [--lpp-pool 814.81] [--runs name=folder,...]

LPP (docs.lighter.xyz/programs/liquidity-partner-program, 26 Oct 2026): reward per random ~1-minute snapshot =
eligible liquidity x exponential distance-from-touch multiplier x volatility multiplier; half to bids, half to
asks; the weekly LIT pool for LIT/USDC is its weight share (20 / 540 of 22,000 LIT = 814.81 LIT). Lighter does
not publish the decay constant or the eligibility caps, so the share is computed for several decay constants
k (multiplier = exp(-k x distance from the touch in bps)). The volatility multiplier is the same for everyone in
a period and cancels out of the share. Our paper orders are added to the real book at each snapshot; every
real resting order is treated as a competing LPP participant (non-participants would only raise our share).

Spot cannot go short: the paper engine's position is relative, so a spot run needs a starting LIT holding at
least as large as its most negative position. That holding's price change over the run is reported apart.
"""
from __future__ import annotations

import argparse
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot.report import _events, engines_in, summarize  # noqa: E402

KS = (0.02, 0.05, 0.1, 0.2)
LIT = ROOT / "backtest-data" / "lit-2026-10-26"
DEFAULT_RUNS = [("Lighter LIT perp", LIT / "lighter-litperp"),
                ("Lighter LIT/USDC spot (Premium)", LIT / "lighter-litspot"),
                ("Lighter-RH LIT perp", LIT / "rh-litperp")]
BASELINE = ("Lighter-RH BTC/ETH/SOL (25 Oct)", ROOT / "backtest-data" / "lighter-rh-2026-10-25",
            ["w3", "w5", "w5_all_g1", "w8_all_g1"])


def run_events(folder: Path, eng: str) -> list[dict]:
    ev = _events(folder, eng)
    starts = [e for e in ev if e["kind"] == "start"]
    return [e for e in ev if e["t"] >= starts[-1]["t"]] if starts else ev


def lpp_shares(ev: list[dict]) -> dict:
    """Mean per-snapshot share of distance-weighted liquidity, per side and k; plus uptime and distance."""
    snaps = [e for e in ev if e["kind"] == "lpp_snap"]
    out = {"n": len(snaps), "up_bid": 0, "up_ask": 0, "dist": [], "share": {k: [0.0, 0.0] for k in KS}}
    for s in snaps:
        for side, levels, is_ask in (("bid", s["bids"], False), ("ask", s["asks"], True)):
            ours = [(p, q) for a, p, q in s["ours"] if a == is_ask]
            if not levels:
                continue
            touch = levels[0][0]
            if ours:
                touch = max([touch] + [p for p, _ in ours]) if not is_ask else min([touch] + [p for p, _ in ours])
                out["up_ask" if is_ask else "up_bid"] += 1
                out["dist"] += [abs(p - touch) / touch * 1e4 for p, _ in ours]
            for k in KS:
                w = lambda p, q: p * q * math.exp(-k * abs(p - touch) / touch * 1e4)  # noqa: E731
                wo = sum(w(p, q) for p, q in ours)
                wb = sum(w(p, q) for p, q in levels)
                out["share"][k][1 if is_ask else 0] += wo / (wo + wb) if wo + wb > 0 else 0.0
    n = max(1, len(snaps))
    out["share"] = {k: (b / n, a / n) for k, (b, a) in out["share"].items()}
    out["up_bid"], out["up_ask"] = out["up_bid"] / n, out["up_ask"] / n
    out["dist_med"] = statistics.median(out["dist"]) if out["dist"] else None
    return out


def spot_holding(ev: list[dict]) -> dict | None:
    """Starting LIT needed (most negative relative position) and its price change over the run."""
    fills = [e for e in ev if e["kind"] == "fill"]
    fair = [e.get("fair") or e["px"] for e in fills]
    if not fills:
        return None
    pos_min = min(0.0, min(e.get("pos", 0.0) for e in fills))
    status = [e for e in ev if e["kind"] in ("status", "stop")]
    p0, p1 = fair[0], fair[-1]
    need = -pos_min
    return {"need_lit": need, "need_usd": need * p0, "holding_pnl": need * (p1 - p0), "p0": p0, "p1": p1,
            "hours": None if not status else (status[-1]["t"] - status[0]["t"]) / 3600}


def metrics(folder: Path, eng: str) -> dict:
    ev = run_events(folder, eng)
    s = summarize(ev)
    if not s:
        return {}
    fills = [e for e in ev if e["kind"] == "fill"]
    day = 24 / max(s["hours"], 1e-9)
    fees = sum(e.get("fee") or 0.0 for e in fills)
    mx = max((max(abs(v["min"]), abs(v["max"])) for v in s["inv"].values()), default=0.0)
    mo5 = s["markout_bps"].get(5, (None, 0))[0]
    px = (fills[-1].get("fair") or fills[-1]["px"]) if fills else None
    snaps = [e for e in ev if e["kind"] == "lpp_snap" and e["bids"] and e["asks"]]
    if snaps:                                           # LIT price for the LPP $ value: the book's last mid
        px = (snaps[-1]["bids"][0][0] + snaps[-1]["asks"][0][0]) / 2
    return {"hours": s["hours"], "fills": s["fills"], "vol_day": s["volume_per_day"], "fees_day": fees * day,
            "pnl_day": s["pnl_per_day"], "max_inv": mx, "mdd": s["max_drawdown"], "mo5": mo5, "ev": ev,
            "px": px, "gaps": s["gaps_min"]}


def f(x, nd=2):
    return "-" if x is None else f"{x:,.{nd}f}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lpp-pool", type=float, default=814.81, help="LIT per week for LIT/USDC (weight share)")
    ap.add_argument("--k", type=float, default=0.05, help="decay constant used for the headline LPP column")
    ap.add_argument("--runs", default=None, help="name=folder,... (default: the three LIT runs)")
    x = ap.parse_args(argv)
    runs = DEFAULT_RUNS if not x.runs else [tuple(r.split("=")) for r in x.runs.split(",")]
    rows, lpp_rows, spot_rows = [], [], []
    for name, folder in runs:
        folder = Path(folder)
        if not folder.exists():
            print(f"(missing {folder})")
            continue
        for eng in engines_in(folder):
            m = metrics(folder, eng)
            if not m:
                continue
            lpp_day = None
            if any(e["kind"] == "lpp_snap" for e in m["ev"]):
                sh = lpp_shares(m["ev"])
                lit_week = {k: x.lpp_pool * 0.5 * (b + a) for k, (b, a) in sh["share"].items()}
                lpp_day = lit_week[x.k] * (m["px"] or 0.0) / 7
                lpp_rows.append((name, eng, sh, lit_week, m["px"]))
                hold = spot_holding(m["ev"])
                if hold:
                    spot_rows.append((name, eng, hold, m))
            rows.append((name, eng, m, lpp_day))
    print(f"### LIT runs (P&L marked to mid, fees included; LPP at k = {x.k} per bps, pool {x.lpp_pool:,.2f} LIT/week)\n")
    print("| run | variant | active h | fills | $ volume/day | fees $/day | P&L/day $ before LPP | LPP $/day | P&L/day $ after LPP | max inventory $ | worst drawdown $ | mark-out 5 s bps |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    best = None
    for name, eng, m, lpp in rows:
        after = m["pnl_day"] + (lpp or 0.0)
        if best is None or after > best[2]:
            best = (name, eng, after)
        print(f"| {name} | {eng} | {f(m['hours'])} | {m['fills']} | {f(m['vol_day'], 0)} | {f(m['fees_day'])} | "
              f"{f(m['pnl_day'])} | {f(lpp)} | {f(after)} | {f(m['max_inv'], 0)} | {f(m['mdd'])} | {f(m['mo5'])} |")
    if lpp_rows:
        print("\n### LPP estimate for LIT/USDC (share of distance-weighted resting liquidity at each snapshot)\n")
        print("| variant | snapshots | bid up % | ask up % | median distance from touch bps | share k=" +
              " / ".join(str(k) for k in KS) + " (bid+ask)/2 | LIT/week k=" + " / ".join(str(k) for k in KS) +
              " | $/day k=" + " / ".join(str(k) for k in KS) + " |")
        print("|---|---|---|---|---|---|---|---|")
        for name, eng, sh, lw, px in lpp_rows:
            shares = " / ".join(f"{100 * (b + a) / 2:.2f}%" for b, a in sh["share"].values())
            print(f"| {eng} | {sh['n']} | {100 * sh['up_bid']:.0f} | {100 * sh['up_ask']:.0f} | {f(sh['dist_med'], 1)} | "
                  f"{shares} | " + " / ".join(f"{v:.1f}" for v in lw.values()) + " | "
                  + " / ".join(f"{v * (px or 0) / 7:.2f}" for v in lw.values()) + " |")
    if spot_rows:
        print("\n### Spot inventory (spot cannot go short: the run needs a starting LIT holding)\n")
        print("| variant | starting LIT needed | worth $ at start | LIT price start -> end | holding P&L over the run $ |")
        print("|---|---|---|---|---|")
        for name, eng, h, m in spot_rows:
            print(f"| {eng} | {f(h['need_lit'], 1)} | {f(h['need_usd'], 0)} | {h['p0']:.4f} -> {h['p1']:.4f} | {f(h['holding_pnl'])} |")
    name, folder, engs = BASELINE
    if folder.exists():
        print(f"\n### Earlier result for comparison: {name}\n")
        print("| variant | active h | fills | $ volume/day | fees $/day | P&L/day $ | max inventory $ | worst drawdown $ | mark-out 5 s bps |")
        print("|---|---|---|---|---|---|---|---|---|")
        for eng in engs:
            m = metrics(folder, eng)
            if m:
                print(f"| {eng} | {f(m['hours'])} | {m['fills']} | {f(m['vol_day'], 0)} | {f(m['fees_day'])} | {f(m['pnl_day'])} | "
                      f"{f(m['max_inv'], 0)} | {f(m['mdd'])} | {f(m['mo5'])} |")
    if best:
        print(f"\nBest LIT config by P&L/day after LPP: {best[0]} / {best[1]}: {best[2]:+.2f} $/day "
              f"({'NET POSITIVE' if best[2] > 0 else 'not net positive'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
