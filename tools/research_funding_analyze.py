"""Cross-venue funding-spread study: for every coin on 2+ venues compute the spread time series, how often/how long
it beats round-trip costs, its persistence/half-life, and a no-lookahead rule-based per-pair net return (no price path;
the full backtest with leverage and liquidation is research_funding_backtest.py).

    python tools/research_funding_analyze.py --days 180 --venues hl,lighter,dydx,aster,backpack,extended,grvt,pacifica,paradex,orderly,aevo
Outputs (research/data/results/): pair_stats.csv, venue_offsets.csv, and a printed ranking.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_common import DATA, DEX_VENUES, CEX_VENUES  # noqa: E402
from research_funding_lib import FEES, load_grid, load_slippage, round_trip_cost  # noqa: E402

RES = DATA / "results"
RES.mkdir(parents=True, exist_ok=True)


def trailing_mean(x: np.ndarray, w: int, min_valid: int) -> np.ndarray:
    """Mean of the last w hours INCLUDING the current one (information known at hour t); NaN if too few valid."""
    ok = np.isfinite(x)
    v = np.where(ok, x, 0.0)
    cs = np.concatenate([[0.0], np.cumsum(v)])
    cn = np.concatenate([[0], np.cumsum(ok.astype(np.int64))])
    n = len(x)
    idx = np.arange(n)
    lo = np.maximum(idx + 1 - w, 0)
    s = cs[idx + 1] - cs[lo]
    k = cn[idx + 1] - cn[lo]
    out = np.where(k >= min_valid, s / np.maximum(k, 1), np.nan)
    return out


def runs(mask: np.ndarray) -> list[int]:
    out, c = [], 0
    for m in mask:
        if m:
            c += 1
        elif c:
            out.append(c)
            c = 0
    if c:
        out.append(c)
    return out


def ar1_halflife(s: np.ndarray) -> tuple[float, float]:
    x = s[np.isfinite(s)]
    if len(x) < 200:
        return float("nan"), float("nan")
    x = x - x.mean()
    d = float(np.dot(x[:-1], x[:-1]))
    if d <= 0:
        return float("nan"), float("nan")
    phi = float(np.dot(x[:-1], x[1:]) / d)
    if phi <= 0:
        return phi, 0.0
    if phi >= 0.9995:
        return phi, float("inf")
    return phi, math.log(0.5) / math.log(phi)


def simulate_pair(sa: np.ndarray, sb: np.ndarray, pa: np.ndarray, pb: np.ndarray, cost: float,
                  k_in: float = 1.0, k_out: float = 0.25, href: int = 168, min_hold: int = 6, w: int = 24):
    """No-lookahead rule on the per-hour spread s = acc_a - acc_b (d=+1: short a / long b).
    Enter when the trailing-24h mean spread x 168h >= k_in x cost (and the 3h mean agrees); exit when the trailing-12h
    mean spread (in position direction) x 168h < k_out x cost. Payments use the lumpy settlement arrays.
    Returns list of (entry_idx, exit_idx, d, gross_carry, net) in fractions of one leg's notional."""
    s = sa - sb
    wo, ws = max(12, w // 2), max(3, w // 8)
    m24 = trailing_mean(s, w, int(0.75 * w))
    m12 = trailing_mean(s, wo, int(0.75 * wo))
    m3 = trailing_mean(s, ws, max(2, int(0.66 * ws)))
    n = len(s)
    thr_in = k_in * cost / href
    thr_out = k_out * cost / href
    pay = np.nan_to_num(pa, nan=0.0) - np.nan_to_num(pb, nan=0.0)  # per-hour payment to a SHORT-a/LONG-b position
    cp = np.concatenate([[0.0], np.cumsum(pay)])
    valid = np.isfinite(s)
    trades = []
    i = 0
    while i < n - 2:
        # find next entry hour
        cand = np.flatnonzero((np.abs(m24[i:]) >= thr_in) & (np.sign(m3[i:]) == np.sign(m24[i:])) & valid[i:])
        if len(cand) == 0:
            break
        e = i + int(cand[0])
        d = 1 if m24[e] > 0 else -1
        # exit: first hour >= e+min_hold where d*m12 < thr_out (or no data)
        j0 = e + min_hold
        if j0 >= n:
            break
        seg = d * m12[j0:]
        ex = np.flatnonzero(~(seg >= thr_out))  # includes NaN -> exit
        x = j0 + int(ex[0]) if len(ex) else n - 1
        gross = d * (cp[x + 1] - cp[e + 1])  # payments in hours e+1..x
        trades.append((e, x, d, gross, gross - cost))
        i = x + 1
    return trades


def simulate_level(s: np.ndarray, pay_net: np.ndarray, cost: float, w: int, T_apr: float,
                   exit_frac: float = 0.5, min_hold: int = 24, step: int = 24):
    """Low-churn 'structural level' rule. Enter when the trailing-w mean spread (in the direction of its sign) is at least
    T_apr (annualised); exit when it falls below exit_frac x T_apr. Decisions are taken every `step` hours (daily),
    nothing is looked at before it is known. Returns [(entry_idx, exit_idx, d, gross, net)] as fractions of one leg's notional.
    pay_net = lumpy settlement payment to a SHORT-a/LONG-b position (pay_a - pay_b)."""
    n = len(s)
    T = T_apr / 100.0 / 8760.0
    m = trailing_mean(s, w, int(0.75 * w))
    cp = np.concatenate([[0.0], np.cumsum(pay_net)])
    trades = []
    i = w
    while i < n - 2:
        idx = np.arange(i, n - 1, step)
        ok = np.isfinite(m[idx]) & (np.abs(m[idx]) >= T)
        if not ok.any():
            break
        e = int(idx[np.argmax(ok)])
        d = 1 if m[e] > 0 else -1
        j = np.arange(e + min_hold, n - 1, step)
        if len(j) == 0:
            x = n - 1
        else:
            bad = ~(d * m[j] >= exit_frac * T)
            x = int(j[np.argmax(bad)]) if bad.any() else n - 1
        g = d * (cp[x + 1] - cp[e + 1])
        trades.append((e, x, d, g, g - cost))
        i = x + 1
    return trades


def pair_table(H, acc, pay, slip, multi, i0, i1, min_days, k_in, k_out, w=24, href=168, notional=2000.0):
    """Per (coin, venue pair) statistics over hours [i0, i1). `multi` = {coin: [venues]}."""
    rows = []
    for c, vs in sorted(multi.items()):
        for va, vb in itertools.combinations(sorted(vs), 2):
            sa, sb = acc[(va, c)][i0:i1], acc[(vb, c)][i0:i1]
            s = sa - sb
            nvalid = int(np.isfinite(s).sum())
            if nvalid < min_days * 24:
                continue
            cost = round_trip_cost(va, vb, c, slip if slip else None, notional)
            phi, hl = ar1_halflife(s)
            m24 = trailing_mean(s, 24, 18)
            hot_168 = np.isfinite(m24) & (np.abs(m24) * 168 >= cost)
            hot_24 = np.isfinite(m24) & (np.abs(m24) * 24 >= cost)
            rr = runs(hot_168)
            # persistence: given a "hot" hour, how much of the trailing-24h spread shows up over the NEXT 72h (same direction)
            n_s = len(s)
            cs = np.concatenate([[0.0], np.cumsum(np.nan_to_num(s, nan=0.0))])
            fwd = np.full(n_s, np.nan)
            if n_s > 80:
                idx_ = np.arange(n_s - 73)
                fwd[idx_] = (cs[idx_ + 73] - cs[idx_ + 1]) / 72.0
            hot_idx = np.flatnonzero(hot_168 & np.isfinite(fwd))
            persist = float(np.mean(np.sign(m24[hot_idx]) * fwd[hot_idx]) / np.mean(np.abs(m24[hot_idx]))) if len(hot_idx) > 24 else float("nan")
            tr = simulate_pair(sa, sb, pay[(va, c)][i0:i1], pay[(vb, c)][i0:i1], cost, k_in, k_out, href, 6, w)
            months = nvalid / 24 / 30.4
            net_tot = sum(t[4] for t in tr)
            gross_tot = sum(t[3] for t in tr)
            held = sum(t[1] - t[0] for t in tr)
            nets = sorted((t[4] for t in tr), reverse=True)
            top1 = nets[0] if nets else 0.0
            share_top = (top1 / net_tot) if net_tot > 1e-9 and nets else float("nan")
            rows.append(dict(
                coin=c, a=va, b=vb, valid_days=round(nvalid / 24, 1),
                mean_spread_apr_pct=round(float(np.nanmean(s)) * 8760 * 100, 2),
                abs_mean_spread_apr_pct=round(float(np.nanmean(np.abs(s))) * 8760 * 100, 2),
                p90_abs_spread_apr_pct=round(float(np.nanpercentile(np.abs(s), 90)) * 8760 * 100, 1),
                cost_rt_bps=round(cost * 1e4, 1),
                ar1=round(phi, 3) if phi == phi else "", halflife_h=("inf" if hl == float("inf") else round(hl, 1) if hl == hl else ""),
                pct_hours_beats_cost_168h=round(100 * hot_168.sum() / max(1, np.isfinite(m24).sum()), 1),
                pct_hours_beats_cost_24h=round(100 * hot_24.sum() / max(1, np.isfinite(m24).sum()), 1),
                median_run_h=int(np.median(rr)) if rr else 0, max_run_h=max(rr) if rr else 0,
                persist_72h=round(persist, 2) if persist == persist else "",
                trades=len(tr), pct_time_in_mkt=round(100 * held / max(1, nvalid), 1),
                avg_hold_h=round(held / len(tr), 1) if tr else 0,
                gross_pct=round(100 * gross_tot, 3), net_pct=round(100 * net_tot, 3),
                net_pct_per_month=round(100 * net_tot / months, 3),
                net_apr_on_inmarket_pct=round(100 * net_tot / (held / 8760), 2) if held else "",
                top_trade_share_of_net=round(share_top, 2) if share_top == share_top else "",
            ))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--venues", default=",".join(DEX_VENUES))
    ap.add_argument("--min-days", type=int, default=21)
    ap.add_argument("--k-in", type=float, default=1.0)
    ap.add_argument("--k-out", type=float, default=0.25)
    ap.add_argument("--w", type=int, default=24)
    ap.add_argument("--href", type=int, default=168)
    ap.add_argument("--out", default="pair_stats.csv")
    a = ap.parse_args()
    venues = a.venues.split(",")
    H, acc, pay, ivs = load_grid(venues, a.days)
    N = len(H)
    slip = load_slippage()
    print(f"grid {N} hours, {len(acc)} venue-coin series", flush=True)

    by_coin: dict[str, list[str]] = {}
    for (v, c) in acc:
        by_coin.setdefault(c, []).append(v)
    multi = {c: vs for c, vs in by_coin.items() if len(vs) >= 2}
    print(f"{len(multi)} coins on 2+ of {venues}", flush=True)

    rows = pair_table(H, acc, pay, slip, multi, 0, N, a.min_days, a.k_in, a.k_out, a.w, a.href)
    path = RES / a.out
    if rows:
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    print(f"{len(rows)} pair-coin rows -> {path}", flush=True)

    # venue offsets: mean funding per venue vs the cross-venue median, over majors present everywhere
    offs = []
    for v in venues:
        vals = []
        for c in ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "AVAX", "LINK"):
            x = acc.get((v, c))
            if x is not None and np.isfinite(x).sum() > 24 * 30:
                vals.append(np.nanmean(x))
        if vals:
            offs.append((v, float(np.mean(vals)) * 8760 * 100, len(vals)))
    with (RES / "venue_offsets.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["venue", "mean_funding_apr_pct_on_majors", "n_majors"])
        w.writerows(offs)
    print("venue mean funding APR% on majors (BTC ETH SOL XRP DOGE BNB AVAX LINK):")
    for v, m, n in sorted(offs, key=lambda t: -t[1]):
        print(f"  {v:9s} {m:6.1f}  n={n}")

    rows.sort(key=lambda r: -r["net_pct_per_month"])
    print("\nTOP 40 by net %/month on one leg's notional (while trading under the no-lookahead rule, fees+default slippage):")
    hdr = ["coin", "a", "b", "valid_days", "mean_spread_apr_pct", "cost_rt_bps", "halflife_h", "pct_hours_beats_cost_168h",
           "trades", "pct_time_in_mkt", "net_pct_per_month", "net_apr_on_inmarket_pct", "top_trade_share_of_net"]
    print(" | ".join(hdr))
    for r in rows[:40]:
        print(" | ".join(str(r[h]) for h in hdr))


if __name__ == "__main__":
    main()
