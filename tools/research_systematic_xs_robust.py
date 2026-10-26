"""Robustness of the cross-sectional strategy (research/setup-systematic.md section 2). Not new variants: the same 16-variant menu, no selection
(equal-weight average of the menu), re-run under universe size, slippage, tradability, concentration and sub-period stress.

    python tools/research_systematic_xs_robust.py
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_systematic_xs as X  # noqa: E402
from research_systematic_lib import D, bn_panel, daily_returns, metrics, save_json, simulate  # noqa: E402

START = "2022-01-01"


def avg_menu(P, sc, mask, n_leg, G=1, fee=4.5, slip=1.0, keep=None):
    rets, weights = [], []
    for name, s in sc.items():
        for rebal in (1, 7):
            W = X.xs_weights(s, mask, G, rebal, n_leg)
            if keep is not None:
                W = W.where(W.columns.isin(keep), 0.0)
            res = simulate(P, W, fee, slip_scale=slip, band=0.02 * G)
            rets.append(res["ret"])
            weights.append(W)
    a = pd.concat(rets, axis=1).mean(axis=1)
    return a, sum(weights) / len(weights)


def summ(a, start=START, end=None):
    m = metrics(a, start, end)
    return {k: m[k] for k in ("months", "ret_month_mean_pct", "ret_month_geo_pct", "sharpe", "mdd_pct", "worst_month_pct", "pos_months_pct")}


def main():
    bases = X.pool()
    P = bn_panel(bases)
    sc = X.scores(P)
    out = {}
    base_mask = X.universe_mask(P, 20)
    a0, w0 = avg_menu(P, sc, base_mask, 5)
    out["baseline_G1_fee4.5"] = summ(a0)
    print("baseline", out["baseline_G1_fee4.5"], flush=True)
    # sub-periods
    out["subperiods"] = {f"{s}..{e}": summ(a0, s, e) for s, e in (("2020-06-01", "2022-01-01"), ("2022-01-01", "2024-01-01"), ("2024-01-01", "2025-01-01"), ("2025-01-01", "2026-01-01"), ("2026-01-01", "2026-11-01"), ("2024-10-27", "2026-11-01"))}
    print("sub", out["subperiods"], flush=True)
    # universe size
    us = {}
    for n_uni, n_leg in ((10, 3), (20, 5), (40, 10)):
        a, _ = avg_menu(P, sc, X.universe_mask(P, n_uni), n_leg)
        us[f"top{n_uni}/legs{n_leg}"] = summ(a)
    out["universe_size"] = us
    print("universe", us, flush=True)
    # slippage stress (baseline slippage is 2.5 bps for tier-2 names and 5 bps otherwise)
    sl = {}
    for ss in (1.0, 2.0, 4.0):
        a, _ = avg_menu(P, sc, base_mask, 5, slip=ss)
        sl[f"slip x{ss}"] = summ(a)
    out["slippage"] = sl
    print("slip", sl, flush=True)
    # fee sensitivity
    fs = {}
    for fee in (0.0, 1.5, 4.5, 9.0):
        a, _ = avg_menu(P, sc, base_mask, 5, fee=fee)
        fs[f"fee {fee}"] = summ(a)
    out["fee"] = fs
    # tradability: only coins that Lighter lists today (ranked within that set)
    mk = json.loads((D / "lighter" / "markets.json").read_text())
    lt = {m["symbol"] for m in mk if m["market_type"] == "perp"}
    lt_bases = {c for c in P["C"].columns if c in lt or c.removeprefix("1000") in lt or ("1000" + c) in lt}
    cols = [c for c in P["C"].columns if c in lt_bases]
    P2 = {k: v[cols] for k, v in P.items()}
    sc2 = X.scores(P2)
    a, _ = avg_menu(P2, sc2, X.universe_mask(P2, 20), 5)
    out["lighter_listed_only"] = {"n_coins": len(cols), **summ(a)}
    print("lighter-listed", out["lighter_listed_only"], flush=True)
    # concentration: approximate attribution from average weights (held weights x (open->close - funding)); costs ignored
    O, C, F = P["O"][w0.columns], P["C"][w0.columns], P["F"][w0.columns].fillna(0.0)
    contrib = (w0 * (C / O - 1.0 - F)).where(lambda x: x.notna(), 0.0)
    post = contrib[contrib.index >= START].sum().sort_values(ascending=False)
    tot = post.sum()
    out["concentration"] = {"total_approx_pct_of_equity_summed_daily": float(100 * tot), "top10_coins": {k: float(100 * v) for k, v in post.head(10).items()},
                            "bottom5_coins": {k: float(100 * v) for k, v in post.tail(5).items()}, "top5_share_of_total_pct": float(100 * post.head(5).sum() / tot) if tot else None,
                            "n_coins_traded": int((contrib.abs().sum() > 0).sum())}
    print("concentration", out["concentration"], flush=True)
    keep3 = [c for c in P["C"].columns if c not in post.head(3).index]
    keep10 = [c for c in P["C"].columns if c not in post.head(10).index]
    for lab, keep in (("drop top-3 contributors", keep3), ("drop top-10 contributors", keep10)):
        cols = keep
        P3 = {k: v[cols] for k, v in P.items()}
        sc3 = X.scores(P3)
        a, _ = avg_menu(P3, sc3, X.universe_mask(P3, 20), 5)
        out[lab] = summ(a)
        print(lab, out[lab], flush=True)
    # tail diagnostics for the baseline average, G=1
    dr = daily_returns(a0[a0.index >= START])
    out["tails"] = {"worst_day_pct": float(100 * dr.min()), "worst_5_days_pct": [float(100 * x) for x in dr.nsmallest(5)], "best_day_pct": float(100 * dr.max()),
                    "days_below_-10pct": int((dr < -0.10).sum())}
    # single-name squeeze: worst one-day high/open for a coin in the traded set (what a short at 10% weight takes)
    H, Oo = P["H"], P["O"]
    sq = (H / Oo - 1.0).where(w0.reindex(H.index).reindex(columns=H.columns).lt(0)).stack().dropna()
    sq = sq[sq.index.get_level_values(0) >= START]
    out["short_squeeze"] = {"n_short_days": int(len(sq)), "p99_high_over_open_pct": float(100 * sq.quantile(0.99)), "max_pct": float(100 * sq.max()), "days_gt_50pct": int((sq > 0.5).sum()), "days_gt_100pct": int((sq > 1.0).sum())}
    print("tails", out["tails"], out["short_squeeze"], flush=True)
    save_json("systematic-xs-robust.json", out)


if __name__ == "__main__":
    main()
