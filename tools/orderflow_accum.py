"""Pool the daily out-of-sample replays and apply the pre-registered decision rule
(research/orderflow-skew-preregistration.md).

  .venv\\Scripts\\python.exe tools\\orderflow_accum.py [--final] [--out research/orderflow-skew-accum.md]

Reads research/daily/<YYYY-MM-DD>.json (one per recorded UTC day, written by orderflow_daily.py). The primary comparison is
w2_all_g1+shift1_pull95 against w2_all_g1: change in paper P&L ($/day, paired 10-minute blocks, block bootstrap), with the
change in 5 s mark-out as the second condition. Looks before day 7 use 99% intervals, the final look 95%.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orderflow_report as R  # noqa: E402
import orderflow_stats as S   # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PRIMARY, BASE = "w2_all_g1+shift1_pull95", "w2_all_g1"
SECONDARY = ("w2_all_g1+pull95", "w2_all_g1+shift1")
FULL_DAY_H = 18.0
TICK_S = 0.2                              # replay tick of the bot's Engine (tick_ms 200)
FINAL_HOURS = 150.0                       # about 7 days of data allowing for gaps


def variant_stats(m, hours, name, base, alpha):
    day = hours / 24.0
    v, b = m[name], m[base]
    d, lo, hi, n = R.boot_diff(v["inc"], b["inc"], alpha=alpha)
    per_day = 144.0                                       # 10-minute blocks per day
    a = {k: x[1] / x[0] for k, x in v["mo_blocks"]["5"].items() if x[0]}
    c = {k: x[1] / x[0] for k, x in b["mo_blocks"]["5"].items() if x[0]}
    d2, lo2, hi2, n2 = R.boot_diff(a, c, alpha=alpha)
    return {"dpnl": d * per_day, "dpnl_lo": lo * per_day, "dpnl_hi": hi * per_day, "blocks": n,
            "dmo5": d2, "dmo5_lo": lo2, "dmo5_hi": hi2,
            "pnl_day": v["pnl_usd"] / day if day else float("nan"), "base_pnl_day": b["pnl_usd"] / day if day else float("nan"),
            "fills": v["fills"], "base_fills": b["fills"], "volume_day": v["volume_usd"] / day if day else float("nan")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--daily", default=str(ROOT / "research" / "daily"))
    ap.add_argument("--out", default=str(ROOT / "research" / "orderflow-skew-accum.md"))
    ap.add_argument("--final", action="store_true", help="this is the last look (95% interval, kill if still includes 0)")
    a = ap.parse_args()
    files = sorted(Path(a.daily).glob("20*.json"))
    days = []
    for f in files:
        r = json.loads(f.read_text())
        # The day file's "hours" is the span from first to last sample, gaps included. Time actually replayed is the tick count
        # per engine times the 200 ms tick (28 Oct: span 24.0 h, replayed 20.6 h after a 3.3 h recorder outage).
        r["span_h"] = r["hours"]
        r["hours"] = r["ticks"] / max(1, len(r["variants"])) * TICK_S / 3600.0 if r.get("ticks") else r["hours"]
        days.append((f.stem, r))
    if not days:
        print("no daily results yet")
        return
    total_h = sum(r["hours"] for _, r in days)
    full = [(d, r) for d, r in days if r["hours"] >= FULL_DAY_H]
    final = a.final or total_h >= FINAL_HOURS
    alpha = 0.05 if final else 0.01
    use = [str(Path(a.daily) / f"{d}.json") for d, _ in days]
    m, _span_hours = R.merge_mm(use)
    hours = total_h
    lines = [f"# Quote-skew out-of-sample accumulation", "",
             f"Days analysed: {len(days)} ({len(full)} full, at least {FULL_DAY_H:g} h); hours replayed: {total_h:.1f}; "
             f"confidence level used for the decision: {100 * (1 - alpha):.0f}% ({'final look' if final else 'interim look'}).", ""]
    # per-day table
    lines += ["Hours = time actually replayed (recorder outages excluded; span incl. gaps in the day file is larger).", ""]
    lines += ["| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |",
              "|---|---|---|---|---|---|---|"]
    day_deltas = []
    for d, r in days:
        v = r["variants"]
        hrs = r["hours"]
        if BASE in v and PRIMARY in v and hrs > 0:
            dp = (v[PRIMARY]["pnl_usd"] - v[BASE]["pnl_usd"]) / hrs * 24
            day_deltas.append(dp)
            bf, bp = v[BASE]["fills"], v[BASE]["pnl_usd"] / hrs * 24
        else:
            dp, bf, bp = float("nan"), 0, float("nan")
        ic = " / ".join(f"{r['oos_alpha'][s]['ic']:+.2f}" if r.get("oos_alpha", {}).get(s) else "n/a" for s in ("BTC", "ETH", "SOL"))
        lines.append(f"| {d} | {hrs:.1f} | {r.get('gaps', 0)} | {bf} | {bp:+.1f} | {dp:+.1f} | {ic} |")
    lines.append("")
    # pooled
    st = {}
    lines += ["| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |", "|---|---|---|---|---|"]
    for name in (PRIMARY,) + SECONDARY:
        if name not in m:
            continue
        st[name] = variant_stats(m, hours, name, BASE, alpha)
        s = st[name]
        lines.append(f"| {name}{' (PRIMARY)' if name == PRIMARY else ''} | {s['dpnl']:+.2f} [{s['dpnl_lo']:+.2f}, {s['dpnl_hi']:+.2f}] | "
                     f"{s['dmo5']:+.2f} [{s['dmo5_lo']:+.2f}, {s['dmo5_hi']:+.2f}] | {s['fills']} vs {s['base_fills']} | {s['volume_day']:,.0f} |")
    lines.append("")
    pos_days = sum(1 for x in day_deltas if x > 0)
    lines.append(f"Days with a positive primary change: {pos_days} of {len(day_deltas)}.")
    # fill-level
    try:
        lines += ["", "Fill-level check on the baseline fills (alpha taken before each fill):", "",
                  R.table_fill_alpha(use, ("w2_all_g1",))]
    except Exception as e:  # noqa: BLE001
        lines.append(f"(fill-level table unavailable: {e})")
    # decision
    p = st.get(PRIMARY)
    decision = "CONTINUE"
    why = ""
    if p is not None and len(full) >= 3:
        ok_pnl = p["dpnl_lo"] > 0
        ok_mo = p["dmo5_lo"] > 0
        if ok_pnl and ok_mo:
            decision, why = "PROVED", "primary P&L change and 5 s mark-out change both have CI lower bounds above 0"
        elif not final and p["dpnl_hi"] < 0:
            decision, why = "KILLED", "primary P&L change 99% CI upper bound is below 0 after at least 3 full days"
    if final and decision == "CONTINUE":
        decision, why = "KILLED", "final look: the primary CI still includes 0 (or is below it) after 7 days of data"
    if decision == "CONTINUE":
        need = max(0, 3 - len(full))
        why = (f"fewer than 3 full days yet ({need} more needed)" if need else
               "the primary CI still includes 0; keep collecting until day 7")
    lines += ["", f"**Decision status: {decision}.** {why}."]
    Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    (Path(a.out).with_suffix(".json")).write_text(json.dumps(
        {"days": [d for d, _ in days], "hours": total_h, "full_days": len(full), "level": 1 - alpha, "decision": decision,
         "why": why, "stats": st, "day_deltas": day_deltas}, indent=1, default=lambda o: None))


if __name__ == "__main__":
    main()
