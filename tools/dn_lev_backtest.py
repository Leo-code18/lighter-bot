"""Backtest of the delta-neutral AUTO-DELEVERAGE rule at 5x / 10x / 20x on real 1-minute klines.

Pair: long N on one venue, short N on the other, c = $250 collateral per venue (A = TxFlow, B = Lighter-RH).
Margin does not net across venues. Both orientations are simulated (long-A/short-B, short-A/long-B).
N0 = L*c*0.95. mmr: A 1.2% everywhere; B 1.2% BTC/ETH, 2.4% SOL.
Leg equity: eq_long = c_long + u*(P - pL), eq_short = c_short - u*(P - pS) (u = units, p = entry price).
Liquidation distance of a leg: D = (eq - mmr*n)/n*100, n = u*P.

RULE (mirrored):
  T(%) = clamp(3*R1h, 1.5, 25); R1h = (max high - min low)/mid*100 over the trailing 60 COMPLETED bars (bars i-60..i-1;
       1.0 for the first 15 minutes).
  Trigger: min(D_long at the bar low, D_short at the bar high) < T, and a trim finished >= 30 s ago (with 1-min bars
       at most one trim per bar, so the 30 s guard is always met by the next bar).
  Trim: r = min over legs of eq/(n*T' + mmr*n), T' = 1.25*T/100, then r = clamp(r, 0, 0.95); both legs scaled by r.
       Executed at the triggering leg's adverse extreme (conservative: bot reacts at the worst tick, no latency
       beyond the bar); both legs re-marked there, realised PnL carried into each venue's collateral.
  Cost: D/T >= 0.6 -> MAKER 2.5 bps of trimmed notional; else TAKER 7.0 bps (4.5 fee + 1.0 + 0.5 slip + 1.0 legging).
       Charged to venue A's equity. Trimmed notional = (1-r)*n of one leg.
  Liquidation: D <= 0 on a leg in a bar -> LIQ event for that leg; both legs closed at that bar's adverse price,
       equity floored at 0, pair flat until the next 00:00 UTC regrow.
  Regrow: at 00:00 UTC (priced at the bar open), if notional < 0.95 * min(L*eqA, L*eqB)*0.95 (more than 5% below the
       target), grow both legs toward target = min(L*eqA, L*eqB)*0.95 (maker, 2.5 bps of the added notional, charged
       to A), capped so that each leg ends with D >= 1.5*T (T of that bar).
  Rebalance: 'daily' = at 00:00 UTC, before the regrow, equalise equity of the two venues (free); 'never' = no transfers.
ASSUMPTIONS / SIMPLIFICATIONS: funding and the A/B basis ignored; no opening fee on the initial position; no
  liquidation penalty; no execution latency, partial fills or exchange-side margin quirks; the within-bar path is unknown,
  so only the adverse extremes (low for the long leg, high for the short leg) are tested, once per bar; the bar's
  other extreme is not re-tested after a trim. Data: first row is 25 Apr 14:43 UTC, so the first/last UTC days are partial.
"""
import argparse, csv, itertools
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KL = ROOT / "data" / "cache" / "klines"
DEF_OUT = Path(r"C:\Users\JENSON~1\AppData\Local\Temp\claude\C--Users-JensonRadjawali-Downloads\f5ff2fae-2752-453c-81e7-4b86830aef4b\scratchpad\levbt\levbt.md")
DAY_MS, C0, MMR_A = 86_400_000, 250.0, 0.012
MMR_B = {"BTC": 0.012, "ETH": 0.012, "SOL": 0.024, "LIT": 0.12}   # Lighter-RH maintenance (orderBookDetails)
MAKER, TAKER = 2.5e-4, 7.0e-4


def load(mkt, days):
    with open(KL / f"{mkt}USDT-1m.csv", newline="") as f:
        rows = list(csv.reader(f))
    if days:
        rows = rows[-int(days * 1440):]
    return ([int(r[0]) for r in rows], [float(r[1]) for r in rows], [float(r[2]) for r in rows],
            [float(r[3]) for r in rows], [float(r[4]) for r in rows])


def threshold(h, l):
    """T(%) per bar from the 60 completed bars before it (monotonic-deque rolling max/min)."""
    T, dh, dl = [], deque(), deque()
    for i in range(len(h)):
        while dh and dh[0][0] < i - 60: dh.popleft()
        while dl and dl[0][0] < i - 60: dl.popleft()
        r1h = 1.0 if i < 15 else (dh[0][1] - dl[0][1]) / ((dh[0][1] + dl[0][1]) / 2) * 100
        T.append(min(max(3 * r1h, 1.5), 25.0))
        while dh and dh[-1][1] <= h[i]: dh.pop()
        dh.append((i, h[i]))
        while dl and dl[-1][1] >= l[i]: dl.pop()
        dl.append((i, l[i]))
    return T


def simulate(mkt, data, T, L, rebal, long_on_A):
    ts, o, h, l, c = data
    mL, mS = (MMR_A, MMR_B[mkt]) if long_on_A else (MMR_B[mkt], MMR_A)
    cL = cS = C0
    u = L * C0 * 0.95 / o[0]
    pL = pS = o[0]
    st = dict(mk=0, tk=0, trimmed=0.0, cost=0.0, regrow_cost=0.0, minD=1e9, liq=0, notional=0.0, trim_days=set(), days=set())

    def charge(x):  # cost always hits venue A's equity
        nonlocal cL, cS
        if long_on_A: cL -= x
        else: cS -= x

    for i in range(len(ts)):
        P, Ti = o[i], T[i]
        day = ts[i] // DAY_MS
        st["days"].add(day)
        if i and ts[i] % DAY_MS == 0:  # 00:00 UTC: re-mark, rebalance, regrow
            cL += u * (P - pL); cS -= u * (P - pS); pL = pS = P
            if rebal == "daily": cL = cS = (cL + cS) / 2
            target = 0.95 * min(L * cL, L * cS)
            if u * P < 0.95 * target:
                k = 1.5 * Ti / 100
                u_new = min(target / P, cL / (P * (k + mL)), cS / (P * (k + mS)))
                if u_new > u:
                    cost = MAKER * (u_new - u) * P
                    charge(cost); st["regrow_cost"] += cost; u = u_new
        if u > 0:
            hi, lo = h[i], l[i]
            nL, nS = u * lo, u * hi
            DL = (cL + u * (lo - pL) - mL * nL) / nL * 100
            DS = (cS - u * (hi - pS) - mS * nS) / nS * 100
            D = min(DL, DS)
            st["minD"] = min(st["minD"], D)
            px = lo if DL <= DS else hi  # adverse price of the worse leg
            if D <= 0:  # liquidation: close both legs at px, floor equity at 0, flat until next regrow
                st["liq"] += (DL <= 0) + (DS <= 0)
                cL = max(cL + u * (px - pL), 0.0); cS = max(cS - u * (px - pS), 0.0)
                u = 0.0; pL = pS = px
            elif D < Ti:
                cL += u * (px - pL); cS -= u * (px - pS); pL = pS = px  # re-mark both legs at the execution price
                n, Tp = u * px, 1.25 * Ti / 100
                r = max(0.0, min(0.95, cL / (n * (Tp + mL)), cS / (n * (Tp + mS))))
                trimmed = (1 - r) * n
                maker = D / Ti >= 0.6
                cost = (MAKER if maker else TAKER) * trimmed
                charge(cost)
                u *= r
                st["mk" if maker else "tk"] += 1
                st["trimmed"] += trimmed; st["cost"] += cost; st["trim_days"].add(day)
        st["notional"] += u * c[i]
    return st


def worse(a, b):
    """Per-metric worst of the two orientations: higher trims/cost/liq/days, lower OI and distance."""
    return dict(oi=min(a["oi"], b["oi"]), mk=max(a["mk"], b["mk"]), tk=max(a["tk"], b["tk"]),
                trimmed=max(a["trimmed"], b["trimmed"]), cost=max(a["cost"], b["cost"]),
                regrow=max(a["regrow"], b["regrow"]), minD=min(a["minD"], b["minD"]),
                liq=max(a["liq"], b["liq"]), tdays=max(a["tdays"], b["tdays"]), days=a["days"])


def fin(st, nbars):
    nd = nbars / 1440
    return dict(oi=st["notional"] / nbars / (2 * C0), mk=st["mk"] / nd, tk=st["tk"] / nd, trimmed=st["trimmed"] / nd,
                cost=st["cost"] / nd, regrow=st["regrow_cost"] / nd, minD=st["minD"], liq=st["liq"],
                tdays=len(st["trim_days"]), days=len(st["days"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=float, default=0, help="use only the LAST N days (default: all 183)")
    ap.add_argument("--markets", default="BTC,ETH,SOL")
    ap.add_argument("--out", default=str(DEF_OUT))
    ap.add_argument("--levs", default="5,10,20", help="leverages, e.g. 2,3,5 for LIT (Lighter-RH max 5x)")
    a = ap.parse_args()
    LEVS = tuple(int(x) for x in a.levs.split(","))
    mkts = [m.strip().upper() for m in a.markets.split(",")]
    data = {m: load(m, a.days) for m in mkts}
    Ts = {m: threshold(data[m][2], data[m][3]) for m in mkts}
    nb = len(data[mkts[0]][0])
    res, orient = {}, {}
    for L, rebal, m in itertools.product(LEVS, ("daily", "never"), mkts):
        two = [fin(simulate(m, data[m], Ts[m], L, rebal, la), nb) for la in (True, False)]
        orient[L, rebal, m] = two
        res[L, rebal, m] = worse(*two)
    out = [f"# DN auto-deleverage backtest (bars: {nb} = {nb / 1440:.1f} days per market, c = $250 per venue)\n",
           "Funding and basis ignored. Per row = worse of the two orientations, taken per metric "
           "(max trims/cost/liq/days, min OI and distance). OI/$ = avg notional per leg / $500 total collateral. "
           "Cost = deleverage-trim cost per day; regrow cost shown separately. Trims/day shown maker/taker.\n"]
    for L in LEVS:
        out += [f"## {L}x per market\n",
                "| rebal | mkt | OI/$ | trims/day mk/tk | trimmed $/day | delev cost $/day | regrow cost $/day | worst D % | liqs | days w/ trim |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        for rebal, m in itertools.product(("daily", "never"), mkts):
            r = res[L, rebal, m]
            out.append(f"| {rebal} | {m} | {r['oi']:.2f} | {r['mk']:.2f}/{r['tk']:.2f} | {r['trimmed']:,.0f} | {r['cost']:.3f} | "
                       f"{r['regrow']:.3f} | {r['minD']:.2f} | {r['liq']} | {r['tdays']}/{r['days']} |")
        out.append("")
    out += ["## Summary per leverage (sum / mean / min-max over the markets run)\n",
            "| lev | rebal | mean OI/$ | trims/day mk/tk (sum) | trimmed $/day (sum) | delev cost $/day (sum) | regrow $/day (sum) "
            "| total cost (delev+regrow) % of collateral / 30d | total cost bps of avg notional / day | worst D % min..max | liqs (sum) |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for L, rebal in itertools.product(LEVS, ("daily", "never")):
        rs = [res[L, rebal, m] for m in mkts]
        cost = sum(r["cost"] + r["regrow"] for r in rs)
        out.append(f"| {L}x | {rebal} | {sum(r['oi'] for r in rs) / len(rs):.2f} | {sum(r['mk'] for r in rs):.2f}/{sum(r['tk'] for r in rs):.2f} "
                   f"| {sum(r['trimmed'] for r in rs):,.0f} | {sum(r['cost'] for r in rs):.3f} | {sum(r['regrow'] for r in rs):.3f} "
                   f"| {cost * 30 / (500 * len(rs)) * 100:.2f}% | {cost / (sum(r['oi'] for r in rs) * 500) * 1e4:.2f} | {min(r['minD'] for r in rs):.2f}..{max(r['minD'] for r in rs):.2f} "
                   f"| {sum(r['liq'] for r in rs)} |")
    out += ["", "## Orientation detail (delev cost $/day | trims/day mk+tk | worst D %)\n",
            "| lev | rebal | mkt | long-A/short-B | short-A/long-B |", "|---|---|---|---|---|"]
    for (L, rebal, m), (x, y) in orient.items():
        f = lambda r: f"{r['cost']:.3f} \\| {r['mk'] + r['tk']:.2f} \\| {r['minD']:.2f}"
        out.append(f"| {L}x | {rebal} | {m} | {f(x)} | {f(y)} |")
    txt = "\n".join(out)
    print(txt)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(txt + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
