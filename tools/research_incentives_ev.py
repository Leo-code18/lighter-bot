r"""Expected value per week at US$2,000 for each incentive setup: low / base / high.

Reads the files written by tools/research_incentives_{data,lpp,polymarket}.py and the paper-matrix numbers quoted in
docs/delta-neutral-report.md (24.5 h of live-data paper). Every assumption is in ASSUMPTIONS below, with its reason.
This is a scenario model, not a forecast: the point-value inputs are the part nobody can know yet.

    C:\Users\JensonRadjawali\AppData\Local\Programs\Python\Python312\python.exe tools\research_incentives_ev.py

EV/week = gross reward $ x P(token or payout exists) x retention (share of points that survive anti-sybil/farming
review) x sale-price factor - cost $.  "low" stacks every bad assumption, "high" stacks every good one, "base" is the
middle; low and high are stress cases, not confidence bounds.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "research" / "results"
OUT = RES / "incentives-ev.json"
CAPITAL = 2000.0
POOL_TX = 1_250_000          # TxFlow trader points per week (docs.txflow.com/points/how-points-work)
POINTS_PER_WEEK_ALL = 1_250_000 + 152_000 + 488_000 / 4.33   # trader + referral cap + growth reserve, per week

A = {  # all assumptions, low / base / high, with the reason
    # --- A. TxFlow points via the hedged pair (TxFlow + Lighter-RH), $1,000 per venue
    "tx_oi_mult_fdv":   (0.3, 1.0, 4.0),     # FDV / platform OI at TGE: Paradex 0.3, Lighter 3.9, HYPE 4.1 (airdrops table). TxFlow OI is only $87M
    "tx_alloc":         (0.05, 0.10, 0.20),  # share of supply paid to season-1 points; 25-31% for whole first programs (HL, Lighter, Paradex, edgeX)
    "tx_weeks":         (24, 20, 16),        # season 1 ends "no later than Q1 2027"; fewer weeks = fewer points = more per point
    "tx_pts_wk":        (22, 50, 80),        # pair at 10x, $1k per venue: steady-state blend / OI-only / first-day matrix scaled x4 (below)
    "tx_p_conv":        (0.3, 0.6, 0.85),    # P(season-1 points are ever converted); terms 6.1 only say "may be one of the factors"
    "tx_retention":     (0.4, 0.75, 1.0),    # share of points surviving farming review ("including retroactively", terms 3.4); a two-venue hedge pair is exactly what Aster's CEO called opportunistic
    "tx_sale_factor":   (0.4, 1.0, 1.6),     # sale price vs d0 close: 9 airdrops, d30/d0 quartiles 0.59 / 1.62; low uses 0.4
    "tx_cost_wk":       (33.0, 12.0, 4.0),   # paper 10x pair, $250/venue: $1.19/day in the first 24.5 h x4 = $33/wk (churning); base = hold + weekly rebalance + a $5-9/wk activity floor; high case = pure hold
    # --- B. Lighter-RH points (the other leg of the pair; no published emission, so scenario on a LIT allocation)
    "rh_alloc":         (0.005, 0.02, 0.05), # share of LIT supply spent on RH points; 25% of supply is "reserved for future points, seasons, partnerships and growth incentives"
    "rh_weeks":         (52, 39, 26),
    "rh_boost":         (1.0, 1.5, 2.0),     # hedge boost is 2.5x on weekly points only (RH terms); partial credit
    "rh_p_conv":        (0.2, 0.5, 0.8),     # the RH terms never mention a token
    "rh_retention":     (0.4, 0.75, 1.0),
    # --- C. Lighter LPP quoting (LIT/USDC spot or SOL perp)
    "lpp_fill_vol_wk":  (100_000, 35_000, 10_000),  # our fill volume per week at $2k: low = heavy fills at the touch
    "mm_bleed_per_1m":  (146.0, 146.0, 67.0),       # docs/report.md: chosen variant -146 $/1M, 2-5 bps variants -67..-134
    "lpp_fee_bps":      (0.4, 0.4, 0.4),            # Premium maker fee
    # --- D. Polymarket maker rebate + liquidity rewards
    "pm_fill_vol_wk":   (2000.0, 6000.0, 15000.0),
    "pm_adverse_pct":   (-0.6, -0.1, 0.1),          # maker mark-out as % of notional: sports 30 min -0.29c/share (~-0.6%), long-dated +0.11c (+0.2%); sampled below
    "pm_reward_haircut": (0.5, 0.5, 0.5),           # competition arrives; one-snapshot shares are optimistic
}


def lh(key, i):
    return A[key][i]


def load(name):
    return json.loads((RES / name).read_text(encoding="utf-8"))


def live_inputs(data) -> dict:
    """Pool, platform size and cost per point for the points programs that are live today."""
    tx, pac, par = data["txflow"], data["pacifica"], data["paradex"]
    rh = data["lighter_rh_metrics"]
    rh_wk = sum(v for t, v in rh["volume"][-7:])
    rh_oi = data["oi"]["lighter-robinhood-perps"][-1][1]
    rows = [  # name, weekly pool (points), weekly volume $, OI $, cost per $1M volume low/high $ (assumption), source of cost
        ("TxFlow S1 (trader pool)", 1_250_000, tx["vol24"] * 7, tx["oi"], 265, 440, "pair paper: 2.65 bps modelled, ~4.4 bps realised"),
        ("Pacifica points", 10_000_000, pac["vol24"] * 7, pac["oi"], 150, 400, "fee schedule: maker 1.5 bps, taker 4.0 bps (fees only)"),
        ("Paradex XP S3", 4_000_000, (par["perp_vol24"] + par["other_vol24"]) * 7, par["perp_oi"], 100, 200, "retail fee 0; 1-2 bps spread/slippage assumed, not measured"),
    ]
    out = {}
    print("\n## Live points programs: pool vs platform size")
    print("| Program | Weekly pool | Platform weekly volume | OI | Points per $1M volume | Points per $1k OI-week | Cost per $1M volume | Cost per point (volume basis) |")
    print("|---|---|---|---|---|---|---|---|")
    for nm, pool, vol, oi, c_lo, c_hi, _ in rows:
        ppm = pool / (vol / 1e6)
        print(f"| {nm} | {pool / 1e6:.2f}M | ${vol / 1e9:.2f}B | ${oi / 1e6:.0f}M | {ppm:,.0f} | {pool / (oi / 1e3):,.1f} | ${c_lo}-{c_hi} | ${c_lo / ppm:.3f}-{c_hi / ppm:.3f} |")
        out[nm] = dict(pool=pool, vol_wk=vol, oi=oi, pts_per_1m_vol=ppm, cost_pt=(c_lo / ppm, c_hi / ppm))
    print(f"| Lighter-RH points | not published | ${rh_wk / 1e9:.2f}B | ${rh_oi / 1e6:.0f}M | n/a | n/a | $10-50 slippage, fee 0 | n/a |")
    m = data["lighter_main_metrics"]
    print(f"\nLighter mainnet today: volume ${m['volume'][-1][1] / 1e9:.2f}B/day, OI ${data['oi']['lighter-perps'][-1][1] / 1e6:.0f}M, "
          f"active accounts {m['active_account_count'][-1][1]:,.0f}/day; RH: ${rh['volume'][-1][1] / 1e9:.2f}B/day, active accounts "
          f"{rh['active_account_count'][-1][1]:,.0f}/day. Lighter-RH weekly volume went from $0.09B to $1.96B in the week points started.")
    hl = data["hyperliquid"]
    print(f"Hyperliquid maker rebate (-0.001% needs >0.5% of 14d maker volume): HL 24h volume ${hl['vol24'] / 1e9:.1f}B, "
          f"so 0.5% of an assumed 50% maker share = ${0.005 * 0.5 * hl['vol24'] / 1e6:.1f}M of maker volume per day for a rebate worth "
          f"${0.005 * 0.5 * hl['vol24'] * 1e-5:,.0f}/day.")
    return out


def main() -> int:
    data = load("incentives-data.json")
    lpp = load("incentives-lpp.json")
    pm = load("incentives-polymarket.json")["rows"]
    tx = data["txflow"]
    plat_vol_wk = tx["vol24"] * 7
    plat_oi = tx["oi"]
    fee_wk = sum(v for t, v in data["fees"]["txflow-perps"][-14:]) / 14 * 7
    lit_px = data["prices"]["LIT"][-1][1]
    rh_oi = data["oi"]["lighter-robinhood-perps"][-1][1]
    res = {"inputs": {"txflow_vol_wk": plat_vol_wk, "txflow_oi": plat_oi, "txflow_fees_wk": fee_wk, "lit_px": lit_px, "rh_oi": rh_oi}}

    print(f"TxFlow platform: weekly volume ${plat_vol_wk / 1e9:.2f}B, OI ${plat_oi / 1e6:.0f}M (DefiLlama shows about half), "
          f"fees ${fee_wk / 1e3:.0f}k/week (= {fee_wk / plat_vol_wk * 1e4:.1f} bps)")

    # ---------------- A. TxFlow pair ----------------
    print("\n## A. TxFlow points: hedged pair, $1,000 per venue")
    print("| Leverage | Notional per leg | OI-only pts/wk | volume-only pts/wk (2 x notional/wk) | fee-only pts/wk | blend | first-day matrix x4 |")
    print("|---|---|---|---|---|---|---|")
    matrix = {5: (525, 5), 10: (922, 20), 20: (1377, 37)}  # avg notional per leg at $250/venue, points/wk (24.5 h paper)
    ptsA = {}
    for lev, (n250, m_pts) in matrix.items():
        N = n250 * 4
        oi_pts = POOL_TX * N / plat_oi
        vol = 2 * N
        v_pts = POOL_TX * vol / plat_vol_wk
        f_pts = POOL_TX * (vol * 1.5e-4) / fee_wk
        blend = (oi_pts + v_pts + f_pts) / 3
        ptsA[lev] = dict(N=N, oi=oi_pts, vol=v_pts, fee=f_pts, blend=blend, matrix=m_pts * 4)
        print(f"| {lev}x | ${N:,.0f} | {oi_pts:.0f} | {v_pts:.0f} | {f_pts:.0f} | {blend:.0f} | {m_pts * 4} |")
    res["A_points"] = ptsA

    print("\n$ per TxFlow point from FDV scenarios (FDV = k x platform OI; allocation a of supply; points = weeks x "
          f"{POINTS_PER_WEEK_ALL / 1e6:.2f}M/wk):")
    vals = []
    for i, nm in enumerate(("low", "base", "high")):
        fdv = lh("tx_oi_mult_fdv", i) * plat_oi
        tot = lh("tx_weeks", i) * POINTS_PER_WEEK_ALL
        vpp = lh("tx_alloc", i) * fdv / tot
        s1_vol = lh("tx_weeks", i) * plat_vol_wk
        vals.append(vpp)
        print(f"  {nm}: FDV ${fdv / 1e6:,.0f}M, allocation {lh('tx_alloc', i):.0%} = ${lh('tx_alloc', i) * fdv / 1e6:,.1f}M over "
              f"{tot / 1e6:.1f}M points = ${vpp:.3f}/pt  (= ${lh('tx_alloc', i) * fdv / s1_vol * 1e6:,.0f} per $1M of platform volume)")
    res["A_usd_per_point"] = vals

    evA = []
    for i, nm in enumerate(("low", "base", "high")):
        gross = lh("tx_pts_wk", i) * vals[i]
        net_gross = gross * lh("tx_p_conv", i) * lh("tx_retention", i) * lh("tx_sale_factor", i)
        ev = net_gross - lh("tx_cost_wk", i)
        evA.append(dict(case=nm, pts=lh("tx_pts_wk", i), usd_pt=vals[i], gross=gross, risked=net_gross, cost=lh("tx_cost_wk", i), ev=ev))
    be = lh("tx_cost_wk", 1) / (lh("tx_pts_wk", 1) * lh("tx_p_conv", 1) * lh("tx_retention", 1) * lh("tx_sale_factor", 1))
    res["A_ev"], res["A_breakeven_usd_per_point_base"] = evA, be
    print(f"\n  break-even $/point at base probabilities and cost: ${be:.2f}")

    # ---------------- B. Lighter RH ----------------
    print("\n## B. Lighter-RH points (same pair, RH leg), scenario on LIT allocation")
    NRH = ptsA[10]["N"]
    evB = []
    for i, nm in enumerate(("low", "base", "high")):
        value = lh("rh_alloc", i) * 1e9 * lit_px * lh("tx_sale_factor", i)
        wk_pool = value / lh("rh_weeks", i)
        share = NRH / rh_oi
        gross = wk_pool * share * lh("rh_boost", i)
        risked = gross * lh("rh_p_conv", i) * lh("rh_retention", i)
        wk_vol = data["lighter_rh_metrics"]["volume"][-7:]
        evB.append(dict(case=nm, alloc=lh("rh_alloc", i), pool_wk=wk_pool, share=share, gross=gross, risked=risked))
        print(f"  {nm}: {lh('rh_alloc', i):.1%} of LIT supply = ${value / 1e6:,.0f}M over {lh('rh_weeks', i)} wk = ${wk_pool / 1e6:.2f}M/wk; "
              f"our OI share {share:.2e}; gross ${gross:,.1f}/wk; risked ${risked:,.1f}/wk")
    rh_week_vol = sum(v for t, v in data["lighter_rh_metrics"]["volume"][-7:])
    base_pool = evB[1]["pool_wk"]
    print(f"  base pool per $1M of RH volume: ${base_pool / (rh_week_vol / 1e6):,.0f} "
          f"(RH weekly volume ${rh_week_vol / 1e9:.1f}B; Lighter S1+S2 paid about $521 per $1M at TGE)")
    res["B_ev"] = evB

    # ---------------- C. LPP ----------------
    print("\n## C. Lighter LPP quoting at $2k")
    wk = [w for w in lpp if w.get("paid")]
    med = statistics.median(w["paid"]["median"] for w in wk[:4])
    p25 = statistics.median(w["paid"]["p25"] for w in wk[:4])
    mn = statistics.median(w["paid"]["min"] for w in wk[:4])
    print(f"  last 4 paid weeks: median wallet {med:.1f} LIT, p25 wallet {p25:.1f} LIT, smallest {mn:.1f} LIT; LIT ${lit_px:.2f}")
    gross_lit = (mn * 1.5, p25, med)
    evC = []
    for i, nm in enumerate(("low", "base", "high")):
        gross = gross_lit[i] * lit_px
        cost = lh("lpp_fill_vol_wk", i) * (lh("mm_bleed_per_1m", i) + lh("lpp_fee_bps", i) * 100) / 1e6
        evC.append(dict(case=nm, lit=gross_lit[i], gross=gross, cost=cost, ev=gross - cost))
        print(f"  {nm}: {gross_lit[i]:.1f} LIT = ${gross:.1f}; MM bleed + fee on ${lh('lpp_fill_vol_wk', i):,.0f} fills = ${cost:.1f}; net ${gross - cost:+.1f}")
    res["C_ev"] = evC

    # ---------------- D. Polymarket ----------------
    print("\n## D. Polymarket maker rebate + liquidity rewards at $2k (rebate and reward numbers are from one day of public data)")
    notional = sum(r["notional"] for r in pm)
    reb_pct = sum((r["rebate_pct_notional"] or 0) * r["notional"] for r in pm) / notional  # in %
    est = sorted(r["est_reward_day_2k"] for r in pm if r.get("est_reward_day_2k") is not None and r["est_reward_day_2k"] < 1000)
    q = lambda v, p: v[int((len(v) - 1) * p)]  # noqa: E731
    rew_day = (q(est, 0.25), q(est, 0.5), q(est, 0.75))
    print(f"  rebate {reb_pct:.2f}% of filled notional (share-weighted over {len(pm)} markets); reward $/day per market for $2k two-sided "
          f"(excluding the two $22k/day esports pools): p25 {rew_day[0]:.2f}, p50 {rew_day[1]:.2f}, p75 {rew_day[2]:.2f}; "
          f"{sum(1 for r in pm if r.get('est_reward_day_2k') is not None)}/{len(pm)} sampled markets had a pool")
    evD = []
    for i, nm in enumerate(("low", "base", "high")):
        rebate = lh("pm_fill_vol_wk", i) * reb_pct / 100
        adverse = lh("pm_fill_vol_wk", i) * lh("pm_adverse_pct", i) / 100
        reward = rew_day[i] * 7 * lh("pm_reward_haircut", i)
        evD.append(dict(case=nm, rebate=rebate, adverse=adverse, reward=reward, ev=rebate + adverse + reward))
        print(f"  {nm}: rebate ${rebate:.1f} + adverse selection ${adverse:+.1f} + rewards ${reward:.1f} (after {lh('pm_reward_haircut', i):.0%} haircut) = ${rebate + adverse + reward:+.1f}/wk")
    res["D_reb_pct"], res["D_ev"] = reb_pct, evD

    res["live_inputs"] = live_inputs(data)
    print("\n## Summary: expected net $ per week at $2,000 (weekly, risked)")
    print("| Setup | Low | Base | High | Base as % of capital per year |")
    print("|---|---|---|---|---|")
    rows = [("A. TxFlow pair (TxFlow leg only)", [e["ev"] for e in evA]),
            ("A+B. pair incl. RH points", [evA[i]["ev"] + evB[i]["risked"] for i in range(3)]),
            ("C. Lighter LPP quoting", [e["ev"] for e in evC]),
            ("D. Polymarket rebate + rewards", [e["ev"] for e in evD])]
    for nm, v in rows:
        print(f"| {nm} | {v[0]:+.1f} | {v[1]:+.1f} | {v[2]:+.1f} | {v[1] * 52 / CAPITAL:+.0%} |")
    res["summary"] = {nm: v for nm, v in rows}
    OUT.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
