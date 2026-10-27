r"""Basis timing for the pair: how the TxFlow-vs-hedge price gap behaves, and what timing entries on it is worth.

Reads the pair bots' 30 s status lines (`... | BTC tx .. carry +0.00063%/h basis -12.1 liq ..`): the basis is
TxFlow mid / hedge mid - 1 in bps, the carry the bot's funding EMA in %/h. Logs of one market group can be chained
(restarts of the same feeds), oldest first.

    .venv\Scripts\python.exe tools\dn_basis.py logs\archive\dn-paper-rh-10x-3025daf\bot-dn-paper-rh-10x.log
        logs\archive\dn-paper-rh-10x-1c67afa\bot-dn-paper-rh-10x.log logs\bot-dn-paper-rh-10x.log

1. Stats per market: mean, std, half-life of mean reversion (AR(1) on the 30 s series), and how often the basis
   sits further than the round-trip cost from its rolling mean (EMA, `--window-s`, the bot's basis_tau_s).
2. Backtest per market and k: direction = the side the carry pays (carry >= 0 in it). ENTER when flat, past the
   re-entry cooldown, and the deviation from the rolling mean is at least k rolling std in our favour (long TxFlow
   when TxFlow is cheap: dev <= -k sd). EXIT after the min hold when the basis has reverted to its mean (d x dev >= 0)
   or the carry in the held direction falls below -one_way / 24 h. P&L per $1,000 per leg: basis change in the
   held direction + carry - one-way cost at entry and exit (an open trade at the end is closed at the last point).
   Baseline row "carry": the bot's current rule (enter when the carry pays a round trip over 72 h and the basis is
   within 4 bps of its mean; exit only on carry).
Points: same blend model as tools/dn_points.py (TxFlow volume, OI and fee shares of the platform; E).
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from datetime import datetime
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ INFO lbot\.dn: dn-\w+(?: [\w+]+)? \| (.*?) \| eq ")
MKT = re.compile(r"(\w+) tx [^|]*?carry ([+-]?\d+\.\d+)%/h basis ([+-]?\d+\.\d+)")
POOL = 1_250_000


def series(logs: list[str]) -> dict[str, list[tuple[float, float, float]]]:
    out: dict[str, list[tuple[float, float, float]]] = {}
    for f in logs:
        for line in Path(f).read_text(encoding="utf-8", errors="replace").splitlines():
            m = LINE.match(line)
            if not m:
                continue
            t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
            for sym, c, b in MKT.findall(m.group(2)):
                out.setdefault(sym, []).append((t, float(b), float(c)))
    return {s: sorted(v) for s, v in out.items()}


def rolling(rows, window_s: float):
    """EMA mean and EMA std of the basis (time-weighted, like the bot's BasisEMA), per point."""
    m = v = None
    t0 = rows[0][0]
    out = []
    for t, b, c in rows:
        if m is None:
            m, v, last = b, 0.0, t
        else:
            a = 1.0 - math.exp(-max(0.0, t - last) / window_s)
            d = b - m
            m += a * d
            v = (1 - a) * (v + a * d * d)
            last = t
        out.append((t, b, c, m, math.sqrt(v), t - t0 >= window_s))
    return out


def stats(rows, window_s: float, rt_bps: float) -> dict:
    bs = [r[1] for r in rows]
    n = len(bs)
    mean = sum(bs) / n
    sd = math.sqrt(sum((b - mean) ** 2 for b in bs) / max(n - 1, 1))
    x = [b - mean for b in bs]
    num = sum(x[i] * x[i + 1] for i in range(n - 1))
    den = sum(x[i] * x[i] for i in range(n - 1))
    phi = num / den if den else 0.0
    step = (rows[-1][0] - rows[0][0]) / max(n - 1, 1)
    hl = (math.log(0.5) / math.log(phi) * step / 60.0) if 0 < phi < 1 else float("inf")
    roll = [r for r in rolling(rows, window_s) if r[5]]
    over = [abs(r[1] - r[3]) > rt_bps for r in roll]
    episodes = sum(1 for i, o in enumerate(over) if o and (i == 0 or not over[i - 1]))
    span_d = (rows[-1][0] - rows[0][0]) / 86400
    rsd = [r[4] for r in roll]
    return {"n": n, "hours": span_d * 24, "mean": mean, "sd": sd, "phi": phi, "half_life_min": hl,
            "roll_sd": sum(rsd) / len(rsd) if rsd else float("nan"),
            "over_share": sum(over) / len(over) if over else float("nan"),
            "episodes_day": episodes / span_d if span_d > 0 else float("nan")}


def backtest(rows, k: float | None, a, timed: bool = False) -> dict:
    """k None = the current carry-first rule (baseline). timed = carry-first entries and exits (the current rule),
    each waiting for the basis to be k sd in its favour (at most `--max-wait-min`), no exit on reversion."""
    roll = rolling(rows, a.window_s)
    one = a.one_way_bps
    exit_thr = -(one / 100.0) / 24.0                     # %/h: holding costs more than leaving within 24 h
    need = 2 * one / 100.0 / 72.0                        # %/h: the baseline's entry bar (round trip over 72 h)
    notional = 1000.0
    pos = 0                                              # 0 flat, +1 long TxFlow / short hedge, -1 the reverse
    b0 = t_in = 0.0
    last_exit = -1e18
    pnl = basis_pnl = carry_pnl = cost = 0.0
    held_s = 0.0
    trades = 0
    holds = []
    prev_t = None
    wait_from = None
    edge = []                                            # favourable deviation captured at each entry/exit, bps
    for t, b, c, m, sd, warm in roll:
        dt_h = 0.0 if prev_t is None else (t - prev_t) / 3600.0
        prev_t = t
        if pos:
            carry_pnl += pos * c / 100.0 * notional * dt_h
            held_s += dt_h * 3600.0
        if not warm:
            continue
        dev = b - m
        if pos:
            held = t - t_in >= a.min_hold_h * 3600.0
            reverted = k is not None and not timed and pos * dev >= 0
            carry_bad = c * pos < exit_thr
            if timed and held and carry_bad:             # a carry exit, timed: wait for the basis to favour it
                wait_from = t if wait_from is None else wait_from
                if pos * dev < k * sd and t - wait_from < a.max_wait_min * 60:
                    continue
            if held and (reverted or carry_bad):
                edge.append(pos * dev)
                wait_from = None
                basis_pnl += pos * (b - b0) / 1e4 * notional
                cost += one / 1e4 * notional
                holds.append((t - t_in) / 3600.0)
                pos, last_exit = 0, t
            continue
        if t - last_exit < a.reentry_h * 3600.0 or c == 0:
            continue
        d = 1 if c > 0 else -1
        if k is None:
            ok = abs(c) >= need and abs(dev) <= a.band_bps
        elif timed:
            ok = abs(c) >= need and (d * dev <= -k * sd or (wait_from is not None and t - wait_from >= a.max_wait_min * 60))
            if abs(c) >= need and not ok:
                wait_from = t if wait_from is None else wait_from
        else:
            ok = d * dev <= -k * sd
        if ok:
            edge.append(-d * dev)
            wait_from = None
            pos, b0, t_in = d, b, t
            cost += one / 1e4 * notional
            trades += 1
    if pos:                                              # close at the last point (exit cost included)
        t, b = roll[-1][0], roll[-1][1]
        basis_pnl += pos * (b - b0) / 1e4 * notional
        cost += one / 1e4 * notional
        holds.append((t - t_in) / 3600.0)
    span_h = (rows[-1][0] - rows[0][0]) / 3600.0
    pnl = basis_pnl + carry_pnl - cost
    days = span_h / 24.0
    k_wk = 168.0 / span_h
    vol_wk = trades * 2 * notional * k_wk
    avg_oi = notional * held_s / (span_h * 3600.0)
    plat_vol = a.platform_vol * 7
    pts = (POOL * vol_wk / plat_vol + POOL * avg_oi / a.platform_oi
           + POOL * vol_wk * 1.5e-4 / (plat_vol * 3e-4)) / 3
    loss_wk = max(-pnl, 0.0) * k_wk
    return {"trades": trades, "entries_wk": trades * k_wk, "in_market": held_s / (span_h * 3600.0),
            "avg_hold_h": sum(holds) / len(holds) if holds else 0.0, "basis": basis_pnl / days,
            "carry": carry_pnl / days, "cost": cost / days, "net": pnl / days, "pts_wk": pts,
            "cpp": (loss_wk / pts if pts else float("nan")) if pnl < 0 else 0.0,
            "edge": sum(edge) / len(edge) if edge else 0.0}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--window-s", type=float, default=3600.0, help="rolling mean/std window (the bot's basis_tau_s)")
    ap.add_argument("--one-way-bps", type=float, default=2.65, help="cost per $ one way, both legs")
    ap.add_argument("--min-hold-h", type=float, default=4.0)
    ap.add_argument("--reentry-h", type=float, default=12.0)
    ap.add_argument("--band-bps", type=float, default=4.0, help="baseline: the bot's basis_band_bps")
    ap.add_argument("--ks", default="0,0.5,1,1.5,2")
    ap.add_argument("--max-wait-min", type=float, default=60.0, help="timed rule: longest wait for a good basis")
    ap.add_argument("--platform-vol", type=float, default=125e6)
    ap.add_argument("--platform-oi", type=float, default=85e6)
    a = ap.parse_args(argv)
    data = series(a.logs)
    rt = 2 * a.one_way_bps
    print(f"### Basis, TxFlow vs hedge (bps), {len(a.logs)} log(s); rolling window {a.window_s / 60:.0f} min; "
          f"round trip {rt:.1f} bps\n")
    print("| Market | Hours | Samples | Mean | Std | Rolling std | AR(1) phi (30 s) | Half-life (min) | "
          "Time beyond the round trip from its rolling mean | Such episodes / day |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for s, rows in data.items():
        st = stats(rows, a.window_s, rt)
        print(f"| {s} | {st['hours']:.1f} | {st['n']} | {st['mean']:+.2f} | {st['sd']:.2f} | {st['roll_sd']:.2f} | "
              f"{st['phi']:.3f} | {st['half_life_min']:.1f} | {st['over_share']:.1%} | {st['episodes_day']:.1f} |")
    ks = [None] + [float(x) for x in a.ks.split(",")]
    print(f"\n### Backtest per $1,000 a leg: one way {a.one_way_bps} bps, min hold {a.min_hold_h:g} h, re-entry "
          f"cooldown {a.reentry_h:g} h\n")
    print("| Market | Rule | Entries | Entries / week | Time in market | Avg hold (h) | Edge at entry/exit (bps) | "
          "Basis $/day | Carry $/day | Cost $/day | **Net $/day** | Points/week (E) | $ per point (E) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s, rows in data.items():
        for k, timed in [(k, False) for k in ks] + [(k, True) for k in ks if k]:
            r = backtest(rows, k, a, timed)
            name = ("carry (current)" if k is None else
                    f"carry, timed k = {k:g}" if timed else f"k = {k:g}, exit on reversion")
            print(f"| {s} | {name} | {r['trades']} | {r['entries_wk']:.1f} | {r['in_market']:.0%} | "
                  f"{r['avg_hold_h']:.1f} | {r['edge']:+.2f} | "
                  f"{r['basis']:+.3f} | {r['carry']:+.3f} | {r['cost']:.3f} | "
                  f"**{r['net']:+.3f}** | {r['pts_wk']:.1f} | "
                  f"{'free' if r['cpp'] == 0 else format(r['cpp'], '.3f')} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
