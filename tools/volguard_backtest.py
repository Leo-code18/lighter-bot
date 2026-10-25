"""Replay the paper journals in backtest-data/ with and without each volatility-guard mode (docs/volatility.md).

    .venv\\Scripts\\python.exe tools\\volguard_backtest.py
    .venv\\Scripts\\python.exe tools\\volguard_backtest.py --ab logs\\paper --base vg_off     # the 3-10 Nov A/B

How a mode is applied: the guard pulls quotes and refuses new risk while it is blocked, so a replayed run simply
loses the fills that happened while it would have been blocked (first order: the inventory path after a
removed fill is not re-simulated). Each fill is valued at its own 30 s mark-out on the venue (from the journal),
minus its fee: "mark-out P&L". That isolates what the guard is for, adverse selection, from inventory drift.

Live filter: per 1-minute Binance candle of the run (tools/fetch_klines.py); a minute whose range or move exceeds
the threshold blocks from the END of that minute (the live guard sees it during the minute: the replay gives it
no credit for that minute) until `calm` minutes after the last such minute.
Scheduled modes use data/events.yaml and the worst hour-of-day windows from tools/vol_history.py.
Decision rule (Jenson's brief): keep a mode ON only if cost per $ volume improves AND at least `--keep` (75%) of
the volume remains (the points programs' weekly activity floors are not published).
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot.report import _events, engines_in  # noqa: E402
from lbot.volguard import VolGuard, load_calendar, parse_windows  # noqa: E402

CACHE = ROOT / "data" / "cache" / "klines"
RUNS = [("Lighter-RH", ROOT / "backtest-data" / "lighter-rh-2026-10-25"),
        ("TxFlow", ROOT / "backtest-data" / "txflow-2026-10-25")]
HIST_WINDOWS = [{"name": "us-open", "tz": "America/New_York", "days": "mon-fri", "start": "09:30", "end": "10:30"},
                {"name": "us-data", "tz": "America/New_York", "days": "mon-fri", "start": "08:25", "end": "09:00"}]


def run_fills(folder: Path, eng: str) -> tuple[list[dict], float]:
    """Fills with their own 30 s (else 5 s) mark-out attached; returns (fills, active hours)."""
    ev = _events(folder, eng)
    starts = [e for e in ev if e["kind"] == "start"]
    t0 = starts[-1]["t"]
    ev = [e for e in ev if e["t"] >= t0]
    fills = [dict(e) for e in ev if e["kind"] == "fill"]
    st = sorted(e["t"] for e in ev if e["kind"] in ("start", "status", "stop"))
    hours = sum(b - a for a, b in zip(st, st[1:]) if b - a <= 120) / 3600
    by_sym = defaultdict(list)
    for i, f in enumerate(fills):
        by_sym[f["sym"]].append(i)
    for e in ev:
        if e["kind"] != "markout":
            continue
        idx = by_sym[e["sym"]]
        ts = [fills[i]["t"] for i in idx]
        due = e["t"] - e["h"]
        j = bisect.bisect_right(ts, due + 1e-6) - 1
        while j >= 0 and f"mo{e['h']}" in fills[idx[j]]:
            j -= 1                                    # same-time fills: take the latest one not yet matched
        if j >= 0 and due - ts[j] <= 6.0:
            fills[idx[j]][f"mo{e['h']}"] = e["bps"]
    return fills, hours


def candles(sym: str, a: float, b: float) -> dict[int, tuple[float, float, float]]:
    """minute start (s) -> (range bps, |move| bps, close)"""
    out, prev = {}, None
    with (CACHE / f"{sym}USDT-1m.csv").open(newline="") as f:
        for r in csv.reader(f):
            t = int(r[0]) // 1000
            if t < a - 120 or t > b + 600:
                prev = float(r[4])
                continue
            h, lo, c = float(r[2]), float(r[3]), float(r[4])
            if prev:
                out[t] = ((h - lo) / c * 1e4, abs(c / prev - 1) * 1e4, c)
            prev = c
    return out


def attach_mo300(fills, cds) -> None:
    """A 5-minute mark-out that includes inventory drift: the fill against its fair price moved on by Binance
    over the next 5 minutes (fair = Binance x a slow basis, so the basis is taken as constant)."""
    for fl in fills:
        cd = cds[fl["sym"]]
        m0 = int(fl["t"]) // 60 * 60
        a_, b_ = cd.get(m0 - 60), cd.get(m0 + 240)
        if a_ and b_ and fl.get("fair"):
            side = 1 if fl["side"] == "buy" else -1
            fair5 = fl["fair"] * b_[2] / a_[2]
            fl["mo300"] = side * (fair5 - fl["px"]) / fl["px"] * 1e4


def live_blocks(cd: dict, max_range: float, max_move: float, calm_min: float,
                at_start: bool = False) -> list[tuple[float, float]]:
    """Blocked spans from 1-minute candles. at_start=False (pessimistic for the guard): from the END of a minute
    that exceeded; True (optimistic): from its START, as if the live guard caught the move at once."""
    spans = []
    for t in sorted(cd):
        rng, mv = cd[t][0], cd[t][1]
        if rng > max_range or mv > max_move:
            a, b = (t if at_start else t + 60), t + 60 + calm_min * 60
            if spans and a <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(spans[-1][1], b))
            else:
                spans.append((a, b))
    return spans


def blocked(t: float, spans) -> bool:
    i = bisect.bisect_right([s[0] for s in spans], t) - 1
    return i >= 0 and t < spans[i][1]


def score(fills, hours) -> dict:
    vol = sum(f["usd"] for f in fills)
    fees = sum(f.get("fee") or 0.0 for f in fills)
    mo = [(f.get("mo30", f.get("mo5")), f["usd"]) for f in fills if f.get("mo30", f.get("mo5")) is not None]
    mo_pnl = sum(b / 1e4 * u for b, u in mo) - fees
    m5 = sum(f["mo300"] / 1e4 * f["usd"] for f in fills if f.get("mo300") is not None) - fees
    day = 24 / max(hours, 1e-9)
    return {"fills": len(fills), "vol_day": vol * day, "fees_day": fees * day, "mo_pnl_day": mo_pnl * day,
            "cost_per_1m": (-mo_pnl / vol * 1e6) if vol else None,
            "cost5_per_1m": (-m5 / vol * 1e6) if vol else None,
            "mo5": statistics.fmean(f["mo5"] for f in fills if "mo5" in f) if any("mo5" in f for f in fills) else None,
            "mo30": statistics.fmean(f["mo30"] for f in fills if "mo30" in f) if any("mo30" in f for f in fills) else None,
            "matched": len(mo)}


def _cost(fills) -> tuple[float, float]:
    """(mark-out cost $, volume $) of a fill list, 30 s mark-outs minus fees."""
    c = 0.0
    for fl in fills:
        b = fl.get("mo30", fl.get("mo5"))
        c += (fl.get("fee") or 0.0) - (b / 1e4 * fl["usd"] if b is not None else 0.0)
    return c, sum(fl["usd"] for fl in fills)


def cost5(runs) -> tuple[float, float]:
    out = []
    for which in (0, 1):
        c = v = 0.0
        for run in runs:
            for fl in run[which]:
                if fl.get("mo300") is not None:
                    c += (fl.get("fee") or 0.0) - fl["mo300"] / 1e4 * fl["usd"]
                    v += fl["usd"]
        out.append(c / v * 1e6 if v else float("nan"))
    return out[0], out[1]


def bootstrap(runs, n: int = 1000, block_s: int = 300, seed: int = 7) -> tuple[float, float]:
    """95% interval of (mode cost per $1M - baseline cost per $1M), resampling 5-minute blocks of time (all
    variants of a venue share one feed, so their fills are not independent)."""
    import random
    rnd = random.Random(seed)
    blocks: dict[int, list] = defaultdict(lambda: [[], []])
    for all_f, kept in runs:
        kept_ids = {id(k) for k in kept}
        for fl in all_f:
            b = blocks[int(fl["t"]) // block_s]
            b[0].append(fl)
            if id(fl) in kept_ids:
                b[1].append(fl)
    keys = list(blocks)
    if not keys:
        return 0.0, 0.0
    diffs = []
    for _ in range(n):
        c0 = v0 = c1 = v1 = 0.0
        for k in (rnd.choice(keys) for _ in keys):
            a_, va = _cost(blocks[k][0])
            b_, vb = _cost(blocks[k][1])
            c0, v0, c1, v1 = c0 + a_, v0 + va, c1 + b_, v1 + vb
        if v0 and v1:
            diffs.append(c1 / v1 * 1e6 - c0 / v0 * 1e6)
    diffs.sort()
    return diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs)) - 1]


def ab_report(folder: Path, base: str, keep: float) -> int:
    """The pre-registered A/B rule (docs/volatility.md section 3): a variant's guard mode is kept only if its 5-minute
    cost per $1M volume is below the baseline's, the 5-minute-block bootstrap interval of the difference excludes 0,
    and it keeps >= `keep` of the baseline's volume."""
    import random
    runs = {}
    for eng in engines_in(folder):
        fills, hours = run_fills(folder, eng)
        if fills:
            a, b = min(fl["t"] for fl in fills), max(fl["t"] for fl in fills)
            attach_mo300(fills, {s_: candles(s_, a - 3600, b + 600) for s_ in ("BTC", "ETH", "SOL")})
        runs[eng] = (fills, hours)
    if base not in runs:
        raise SystemExit(f"no baseline variant {base!r} in {folder}")

    def c5(fl):
        u = [x for x in fl if x.get("mo300") is not None]
        v = sum(x["usd"] for x in u)
        return (sum((x.get("fee") or 0.0) - x["mo300"] / 1e4 * x["usd"] for x in u), v)
    bf, bh = runs[base]
    print(f"A/B against {base} ({folder}); rule: lower 5-min cost per $1M, bootstrap interval excludes 0, volume kept >= {keep:.0%}\n")
    print("| variant | fills | $ volume/day | volume kept | 5-min cost per $1M (base -> variant) | change, 95% interval | verdict |")
    print("|---|---|---|---|---|---|---|")
    for eng, (vf, vh) in runs.items():
        if eng == base:
            continue
        blocks: dict[int, list] = defaultdict(lambda: [[], []])
        for x in bf:
            blocks[int(x["t"]) // 300][0].append(x)
        for x in vf:
            blocks[int(x["t"]) // 300][1].append(x)
        keys, rnd, diffs = list(blocks), random.Random(7), []
        for _ in range(1000):
            c0 = v0 = c1 = v1 = 0.0
            for k in (rnd.choice(keys) for _ in keys):
                a_, va = c5(blocks[k][0])
                b_, vb = c5(blocks[k][1])
                c0, v0, c1, v1 = c0 + a_, v0 + va, c1 + b_, v1 + vb
            if v0 and v1:
                diffs.append(c1 / v1 * 1e6 - c0 / v0 * 1e6)
        diffs.sort()
        lo, hi = (diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs)) - 1]) if diffs else (0.0, 0.0)
        cb, vb_ = c5(bf)
        cv, vv = c5(vf)
        vol_b = sum(x["usd"] for x in bf) / max(bh, 1e-9) * 24
        vol_v = sum(x["usd"] for x in vf) / max(vh, 1e-9) * 24
        kept = vol_v / vol_b if vol_b else 0.0
        cpm_b, cpm_v = (cb / vb_ * 1e6 if vb_ else float("nan")), (cv / vv * 1e6 if vv else float("nan"))
        verdict = "KEEP (turn ON)" if cpm_v < cpm_b and hi < 0 and kept >= keep else "stays OFF"
        print(f"| {eng} | {len(vf)} | {vol_v:,.0f} | {kept:.0%} | {cpm_b:,.0f} -> {cpm_v:,.0f} | [{lo:+,.0f}, {hi:+,.0f}] | {verdict} |")
    return 0


def f(x, nd=2):
    return "-" if x is None else f"{x:,.{nd}f}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=float, default=0.75)
    ap.add_argument("--ab", default=None, help="paper folder of the volguard A/B (config.volguard-ab.example.yaml)")
    ap.add_argument("--base", default="vg_off")
    x = ap.parse_args(argv)
    if x.ab:
        return ab_report(Path(x.ab), x.base, x.keep)
    prof = json.loads((ROOT / "data" / "vol_profile.json").read_text(encoding="utf-8"))["coins"]
    events = load_calendar(ROOT / "data" / "events.yaml")
    sched = VolGuard({"events": {"enabled": True}, "windows": {"enabled": True, "list": HIST_WINDOWS}}, events)
    modes = [("none", None)]
    for q, calm, st in (("0.99", 2, False), ("0.99", 5, False), ("0.99", 10, False), ("0.99", 5, True),
                        ("0.999", 5, False), ("0.999", 5, True)):
        modes.append((f"live p{float(q) * 100:g} calm {calm}m" + (" from minute start" if st else ""), (q, calm, st)))
    modes.append(("scheduled (events + US open/data windows)", "sched"))
    rows, buckets, pooled = [], defaultdict(lambda: [0, 0.0, 0.0]), defaultdict(list)
    for venue, folder in RUNS:
        for eng in engines_in(folder):
            fills, hours = run_fills(folder, eng)
            if not fills:
                continue
            a, b = min(fl["t"] for fl in fills), max(fl["t"] for fl in fills)
            cds = {s: candles(s, a - 3600, b + 600) for s in ("BTC", "ETH", "SOL")}
            attach_mo300(fills, cds)
            for fl in fills:                                       # vol bucket at fill time (previous minute)
                m = int(fl["t"]) // 60 * 60 - 60
                rng = cds[fl["sym"]].get(m, (None,))[0]
                p = prof[fl["sym"]]["range_1m_bps_pct"]
                if rng is not None and fl.get("mo30") is not None:
                    k = "< p50" if rng < p["0.5"] else "p50-p90" if rng < p["0.9"] else "p90-p99" if rng < p["0.99"] else "> p99"
                    bk = buckets[(venue, k)]
                    bk[0] += 1
                    bk[1] += fl["mo30"]
                    bk[2] += fl["usd"]
            base = score(fills, hours)
            for name, m in modes:
                if m is None:
                    kept = fills
                elif m == "sched":
                    kept = [fl for fl in fills if sched.scheduled(fl["t"]) is None]
                else:
                    q, calm, st = m
                    spans = {s: live_blocks(cds[s], prof[s]["range_1m_bps_pct"][q], prof[s]["move_1m_bps_pct"][q], calm, st)
                             for s in cds}
                    kept = [fl for fl in fills if not blocked(fl["t"], spans[fl["sym"]])]
                s = score(kept, hours)
                s["vol_kept"] = s["vol_day"] / base["vol_day"] if base["vol_day"] else None
                rows.append((venue, eng, name, s, base))
                pooled[(venue, name)].append((fills, kept))
    print("Per run and mode (mark-out P&L = each fill at its 30 s venue mark-out, minus fees):\n")
    print("| venue | variant | mode | fills | $ volume/day | volume kept | fees $/day | mark-out P&L $/day | cost per $1M (30 s) | cost per $1M (5 min) | mean 30 s mark-out bps |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for venue, eng, name, s, base in rows:
        print(f"| {venue} | {eng} | {name} | {s['fills']} | {f(s['vol_day'], 0)} | {f(100 * s['vol_kept'], 0) if s['vol_kept'] is not None else '-'}% | "
              f"{f(s['fees_day'])} | {f(s['mo_pnl_day'])} | {f(s['cost_per_1m'], 0)} | {f(s['cost5_per_1m'], 0)} | {f(s['mo30'])} |")
    print("\nTotals over all variants of a venue, per mode (decision rule: keep if cost per $ volume improves and volume kept >= "
          f"{x.keep:.0%}):\n")
    print("| venue | mode | fills | volume kept | cost per $1M, 30 s (none -> mode) | change, 95% interval (5-min block bootstrap) | cost per $1M, 5 min (none -> mode) | verdict |")
    print("|---|---|---|---|---|---|---|---|")
    agg = defaultdict(lambda: [0, 0.0, 0.0, 0.0])
    for venue, eng, name, s, base in rows:
        a_ = agg[(venue, name)]
        a_[0] += s["fills"]
        a_[1] += s["vol_day"]
        a_[2] += -s["mo_pnl_day"]
    for venue in dict.fromkeys(r[0] for r in rows):
        nv, nc = agg[(venue, "none")][1], agg[(venue, "none")][2]
        for name, _ in modes:
            v, c = agg[(venue, name)][1], agg[(venue, name)][2]
            kept = v / nv if nv else 0
            cpm0, cpm = nc / nv * 1e6, (c / v * 1e6 if v else float("nan"))
            lo, hi = bootstrap(pooled[(venue, name)])
            c5_0, c5 = cost5(pooled[(venue, name)])
            sig = lo > 0 or hi < 0
            verdict = ("baseline" if name == "none" else "no effect" if abs(kept - 1) < 1e-9 else
                       "KEEP" if cpm < cpm0 - 1e-9 and kept >= x.keep and sig else
                       "no evidence either way" if not sig else "drop")
            print(f"| {venue} | {name} | {agg[(venue, name)][0]} | {kept:.0%} | {cpm0:,.0f} -> {cpm:,.0f} | "
                  f"[{lo:+,.0f}, {hi:+,.0f}] | {c5_0:,.0f} -> {c5:,.0f} | {verdict} |")
    print("\nAdverse selection by market volatility at fill time (1-min range of the previous minute vs that coin's"
          " 6-month percentiles), all variants:\n")
    print("| venue | 1-min range bucket | fills | mean 30 s mark-out bps | $ volume |")
    print("|---|---|---|---|---|")
    for venue in ("Lighter-RH", "TxFlow"):
        for k in ("< p50", "p50-p90", "p90-p99", "> p99"):
            n, s_, u = buckets[(venue, k)]
            print(f"| {venue} | {k} | {n} | {f(s_ / n) if n else '-'} | {f(u, 0)} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
