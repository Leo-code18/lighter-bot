"""Venue-native check of the cross-sectional strategy: Lighter prices, Lighter volume ranking and Lighter's own hourly funding, every Lighter crypto perp
(also listed on HL/Binance or hand-listed; equities/FX/commodities excluded). Same 16-variant menu, no selection (equal-weight average).

    python tools/research_systematic_xs_lighter.py

History is short (Lighter launched Jan 2025), so this is a sanity check on tradability and funding, not a replacement for the Binance study.
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_systematic_xs as X  # noqa: E402
from research_systematic_lib import D, bn_panel, boot_ci, lt_panel, metrics, save_json, simulate  # noqa: E402


def mask_for(P: dict, n_uni: int, min_hist: int = 60) -> pd.DataFrame:
    q = P["Q"].rolling(30, min_periods=20).mean()
    hist = P["C"].notna().rolling(min_hist, min_periods=min_hist).sum() >= min_hist
    q = q.where(hist)
    return (q.rank(axis=1, ascending=False) <= n_uni) & q.notna()


def run(P, n_uni, n_leg, G, fee, slip, start):
    sc = X.scores(P)
    mask = mask_for(P, n_uni)
    rets, parts = [], {"price_pct_month": [], "funding_pct_month": [], "turnover_x_per_month": []}
    wsum = None
    for name, s in sc.items():
        for rebal in (1, 7):
            W = X.xs_weights(s, mask, G, rebal, n_leg)
            res = simulate(P, W, fee, slip_scale=slip, band=0.02 * G)
            rets.append(res["ret"])
            m = metrics(res, start)
            for k in parts:
                parts[k].append(m[k])
            wsum = W if wsum is None else wsum + W
    a = pd.concat(rets, axis=1).mean(axis=1)
    m = metrics(a, start)
    m.update({k: float(np.mean(v)) for k, v in parts.items()})
    return a, m, wsum / (2 * len(sc))


def main():
    names = sorted(p.stem for p in (D / "lighter" / "1d").glob("*.csv") if (D / "lighter" / "funding" / f"{p.stem}.csv").exists())
    P = lt_panel(names)
    print("lighter coins", len(names), "bars", len(P["C"]), P["C"].index[0].date(), "->", P["C"].index[-1].date(), flush=True)
    mask = mask_for(P, 15)
    n = mask.sum(axis=1)
    start = str(n[n >= 12].index[0].date())
    print("PIT universe >=12 coins from", start, "median size", int(n[n >= 12].median()), flush=True)
    out = {"n_coins": len(names), "start": start, "window_end": str(P["C"].index[-1].date())}
    rows = {}
    for (n_uni, n_leg) in ((15, 4), (10, 3)):
        for G in (1, 2):
            for fee in (0.0, 4.5):
                for slip in (1.0, 2.0):
                    a, m, w = run(P, n_uni, n_leg, G, fee, slip, start)
                    rows[f"top{n_uni}/legs{n_leg} G{G} fee{fee} slip x{slip}"] = {k: m[k] for k in ("months", "ret_month_mean_pct", "ret_month_geo_pct", "usd_month_on_2k", "sharpe", "mdd_pct", "worst_month_pct", "price_pct_month", "funding_pct_month", "turnover_x_per_month")}
                    print(f"top{n_uni}/legs{n_leg} G{G} fee{fee} slip x{slip}", {k: round(v, 2) for k, v in rows[f'top{n_uni}/legs{n_leg} G{G} fee{fee} slip x{slip}'].items()}, flush=True)
    out["rows"] = rows
    # concentration on the headline config
    a, m, w = run(P, 15, 4, 1, 4.5, 1.0, start)
    O, C, F = P["O"][w.columns], P["C"][w.columns], P["F"][w.columns].fillna(0.0)
    contrib = (w * (C / O - 1.0 - F)).fillna(0.0)
    post = contrib[contrib.index >= start].sum().sort_values(ascending=False)
    out["concentration"] = {"top8": {k: float(100 * v) for k, v in post.head(8).items()}, "bottom5": {k: float(100 * v) for k, v in post.tail(5).items()},
                            "total_pct": float(100 * post.sum()), "top3_share_pct": float(100 * post.head(3).sum() / post.sum()) if post.sum() else None}
    print("concentration", out["concentration"], flush=True)
    # funding actually paid on Lighter: average annualised funding of coins vs Binance for the overlap
    f_l = P["F"].mean() * 365 * 100
    out["lighter_funding_apr_pct_median_coin"] = float(f_l.median())
    out["lighter_funding_apr_pct_p10_p90"] = [float(f_l.quantile(0.1)), float(f_l.quantile(0.9))]

    # headline config: bootstrap CI + per-variant table (G1, fee 0, Lighter-native)
    a, m, w = run(P, 15, 4, 1, 0.0, 1.0, start)
    out["headline_G1_fee0_ci"] = boot_ci(a[a.index >= start])
    out["headline_G1_fee0"] = {k: m[k] for k in ("ret_month_mean_pct", "sharpe", "mdd_pct", "price_pct_month", "funding_pct_month")}
    sc = X.scores(P)
    mask = mask_for(P, 15)
    per = {}
    for name, sg in sc.items():
        for r in (1, 7):
            res = simulate(P, X.xs_weights(sg, mask, 1, r, 4), 0.0, band=0.02)
            mm = metrics(res, start)
            per[f"{name}|R{r}"] = {k: mm[k] for k in ("ret_month_mean_pct", "sharpe", "price_pct_month", "funding_pct_month", "turnover_x_per_month")}
    out["per_variant_G1_fee0"] = per
    # same signals and universe (Lighter-listed coins ranked by Binance volume), different P&L data
    pool = X.pool()
    PB = bn_panel(pool)
    common = [c for c in names if c in PB["C"].columns and not c.startswith("1000")]
    PBc = {k: v[common] for k, v in PB.items()}
    PLc = {k: v[common].reindex(PBc["C"].index) for k, v in P.items()}
    scb = X.scores(PBc)
    mb = X.universe_mask(PBc, 15)
    variants = {"Binance prices + Binance funding": PBc, "Lighter prices + Lighter funding": PLc,
                "Lighter prices + Binance funding": {k: (v if k != "F" else PBc["F"]) for k, v in PLc.items()},
                "Binance prices + Lighter funding": {k: (v if k != "F" else PLc["F"]) for k, v in PBc.items()}}
    dec = {}
    for lab, Pe in variants.items():
        rets, pr, fu = [], [], []
        for nm, sg in scb.items():
            for r in (1, 7):
                res = simulate(Pe, X.xs_weights(sg, mb, 1, r, 4), 0.0, band=0.02)
                rets.append(res["ret"])
                mm = metrics(res, start)
                pr.append(mm["price_pct_month"])
                fu.append(mm["funding_pct_month"])
        aa = pd.concat(rets, axis=1).mean(axis=1)
        mm = metrics(aa, start)
        dec[lab] = {"ret_month_mean_pct": mm["ret_month_mean_pct"], "sharpe": mm["sharpe"], "mdd_pct": mm["mdd_pct"], "price_pct_month": float(np.mean(pr)), "funding_pct_month": float(np.mean(fu))}
        print("decomposition", lab, {k: round(v, 2) for k, v in dec[lab].items()}, flush=True)
    out["same_signals_different_execution_data"] = {"n_coins": len(common), **dec}
    save_json("systematic-xs-lighter.json", out)


if __name__ == "__main__":
    main()
