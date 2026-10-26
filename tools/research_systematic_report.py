"""Turns research/results/systematic-*.json into the markdown tables used in research/setup-systematic.md.

    python tools/research_systematic_report.py > research/results/systematic-tables.md
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RES = Path(__file__).resolve().parent.parent / "research" / "results"


def J(n):
    return json.loads((RES / n).read_text())


def f(x, n=1):
    return "n/a" if x is None or (isinstance(x, float) and x != x) else f"{x:.{n}f}"


def be(net0, net45, fee=4.5):
    """Break-even fee per side (bps) assuming net return is linear in the fee."""
    slope = (net0 - net45) / fee
    return net0 / slope if slope > 1e-9 and net0 > 0 else float("nan")


def main():
    T, E, X, XR, XL, FU, NL, TD = (J(n) for n in ("systematic-trend.json", "systematic-trend-extras.json", "systematic-xs.json", "systematic-xs-robust.json",
                                                    "systematic-xs-lighter.json", "systematic-funding.json", "systematic-newlist.json", "systematic-tod.json"))
    out = []
    p = out.append
    # ---------------- trend
    p("### T1 trend: walk-forward OOS 2022-01 to 2026-10 (best in-sample Sharpe picked every 6 months), fee 4.5 bps/side")
    p("| Universe / bars | k | net %/mo | $/mo on $2k | Sharpe [90% CI] | MDD | worst month | P(mean<=0) |")
    p("|---|---|---|---|---|---|---|---|")
    for key, lab in (("core_1d", "BTC/ETH/SOL, 1d"), ("basket_1d", "10 majors, 1d"), ("core_4h", "BTC/ETH/SOL, 4h")):
        for k in (1, 2, 3):
            w = T[key]["wf"][f"{k} | 4.5"]
            m, ci = w["metrics"], w["ci"]
            p(f"| {lab} | {k} | {f(m['ret_month_mean_pct'],2)} | {f(m['usd_month_on_2k'],0)} | {f(m['sharpe'],2)} [{f(ci['sharpe_ci90'][0],2)}, {f(ci['sharpe_ci90'][1],2)}] | {f(m['mdd_pct'],0)}% | {f(m['worst_month_pct'],0)}% | {f(ci['p_mean_le_0'],2)} |")
    p("")
    p("### T2 trend: no-selection average of the whole menu (equal weight), same window, k=1")
    p("| Universe / bars | fee 0: net %/mo, Sharpe | fee 4.5: net %/mo, Sharpe [CI] | MDD (4.5) | worst month | turnover x equity/mo | break-even fee bps/side | slippage x2 at fee 4.5 |")
    p("|---|---|---|---|---|---|---|---|")
    for key, lab in (("core_1d", "BTC/ETH/SOL, 1d"), ("basket_1d", "10 majors, 1d"), ("core_4h", "BTC/ETH/SOL, 4h")):
        a0, a45 = T[key]["avg_menu"]["1 | 0.0"], T[key]["avg_menu"]["1 | 4.5"]
        g = E[key]["fee_slip_grid_menu_k1_2022on"]
        p(f"| {lab} | {f(a0['metrics']['ret_month_mean_pct'],2)}, {f(a0['metrics']['sharpe'],2)} | {f(a45['metrics']['ret_month_mean_pct'],2)}, {f(a45['metrics']['sharpe'],2)} [{f(a45['ci']['sharpe_ci90'][0],2)}, {f(a45['ci']['sharpe_ci90'][1],2)}] | "
          f"{f(a45['metrics']['mdd_pct'],0)}% | {f(a45['metrics']['worst_month_pct'],0)}% | {f(E[key]['turnover_menu_x_per_month_2022on'],1)} | {f(be(a0['metrics']['ret_month_mean_pct'], a45['metrics']['ret_month_mean_pct']),0)} | {f(g['fee4.5|slip x2.0']['ret_month_mean_pct'],2)} |")
    p("")
    p("### T3 trend: calendar-year return, menu average vs always-long with identical sizing (k=1, fee 4.5)")
    p("| Year | Core 1d trend | Core 1d always-long | Basket 1d trend | Core 4h trend | Core 4h always-long |")
    p("|---|---|---|---|---|---|")
    for y in ("2020", "2021", "2022", "2023", "2024", "2025", "2026"):
        p(f"| {y}{' (to 26 Oct)' if y == '2026' else ''} | {E['core_1d']['per_year_menu'][y]['ret_pct']}% | {E['core_1d']['per_year_always_long'][y]['ret_pct']}% | {E['basket_1d']['per_year_menu'][y]['ret_pct']}% | {E['core_4h']['per_year_menu'][y]['ret_pct']}% | {E['core_4h']['per_year_always_long'][y]['ret_pct']}% |")
    p("")
    p("### T4 trend: last 24 months on each venue's own prices + funding (equal-weight menu, 18 daily variants)")
    p("| Venue (window) | k | fee | months | net %/mo | Sharpe | MDD | funding drag %/mo |")
    p("|---|---|---|---|---|---|---|---|")
    for k, v in T["venue"].items():
        venue, kk, fee = [x.strip() for x in k.split("|")]
        if fee in ("0.0", "4.5") and kk in ("1", "2"):
            p(f"| {venue} | {kk} | {fee} | {f(v['months'],0)} | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% | {f(v['funding_pct_month_avg_variant'],2)} |")
    p("")
    p("### T5 trend: leverage (menu average, fee 4.5, 2022-26)")
    p("| Universe | k | net %/mo | Sharpe | MDD | worst month | liquidations in 18 (12) variants, 2019-26 |")
    p("|---|---|---|---|---|---|---|")
    for key, lab in (("core_1d", "core 1d"), ("core_4h", "core 4h")):
        for k, m in E[key]["leverage_menu_fee4.5_2022on"].items():
            p(f"| {lab} | {k} | {f(m['ret_month_mean_pct'],2)} | {f(m['sharpe'],2)} | {f(m['mdd_pct'],0)}% | {f(m['worst_month_pct'],0)}% | {m['liquidations_sum_over_variants_full_sample']} |")
    p("")
    p("### T6 trend: canonical pre-registered variants, OOS 2022-26, k=1, fee 4.5 (core / basket)")
    p("| Variant | core net %/mo | core Sharpe | core MDD | basket net %/mo | basket Sharpe | basket MDD |")
    p("|---|---|---|---|---|---|---|")
    for c in ("ma(20, 100)|LS", "dc(55)|LS"):
        a, b = T["core_1d"]["canon"][f"{c} | 1 | 4.5"]["oos"], T["basket_1d"]["canon"][f"{c} | 1 | 4.5"]["oos"]
        p(f"| {c.replace('|', ' ')} | {f(a['ret_month_mean_pct'],2)} | {f(a['sharpe'],2)} | {f(a['mdd_pct'],0)}% | {f(b['ret_month_mean_pct'],2)} | {f(b['sharpe'],2)} | {f(b['mdd_pct'],0)}% |")
    p("")
    # ---------------- xs
    p("### X1 cross-sectional: walk-forward OOS 2022-01 to 2026-10, Binance prices + funding, point-in-time top-20 by volume")
    p("| G | fee | net %/mo | $/mo | Sharpe [90% CI] | MDD | worst month | P(mean<=0) |")
    p("|---|---|---|---|---|---|---|---|")
    for fee in ("0.0", "4.5"):
        for G in (1, 2, 3):
            w = X["wf"][f"{G} | {fee}"]
            m, ci = w["metrics"], w["ci"]
            p(f"| {G} | {fee} | {f(m['ret_month_mean_pct'],2)} | {f(m['usd_month_on_2k'],0)} | {f(m['sharpe'],2)} [{f(ci['sharpe_ci90'][0],2)}, {f(ci['sharpe_ci90'][1],2)}] | {f(m['mdd_pct'],0)}% | {f(m['worst_month_pct'],0)}% | {f(ci['p_mean_le_0'],2)} |")
    p("")
    p("### X2 cross-sectional: robustness of the no-selection menu average (G=1, fee 4.5, OOS window unless noted)")
    p("| Test | net %/mo | Sharpe | MDD |")
    p("|---|---|---|---|")
    b = XR["baseline_G1_fee4.5"]
    p(f"| Baseline (Binance, top-20, 5 legs) | {f(b['ret_month_mean_pct'],2)} | {f(b['sharpe'],2)} | {f(b['mdd_pct'],0)}% |")
    for k, v in XR["subperiods"].items():
        p(f"| Sub-period {k} | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% |")
    for k, v in XR["universe_size"].items():
        p(f"| Universe {k} | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% |")
    for k, v in XR["slippage"].items():
        p(f"| {k} (base 2.5 to 5 bps per side) | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% |")
    for k, v in XR["fee"].items():
        p(f"| {k} bps/side | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% |")
    v = XR["lighter_listed_only"]
    p(f"| Only coins Lighter lists today ({v['n_coins']} coins) | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% |")
    for lab in ("drop top-3 contributors", "drop top-10 contributors"):
        v = XR[lab]
        p(f"| {lab} | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% |")
    c = XR["concentration"]
    p("")
    p(f"Concentration: top-5 coins = {f(c['top5_share_of_total_pct'],0)}% of the summed P&L; top 10 (summed daily % of equity): " + ", ".join(f"{k} {f(v,0)}" for k, v in c["top10_coins"].items()) + ".")
    t, s = XR["tails"], XR["short_squeeze"]
    p(f"Tails: worst day {f(t['worst_day_pct'],1)}% of equity, best day +{f(t['best_day_pct'],0)}%; short-leg names with high/open above +50% on {s['days_gt_50pct']} of {s['n_short_days']} short-days, above +100% on {s['days_gt_100pct']}, max +{f(s['max_pct'],0)}%.")
    p("")
    p("### X3 cross-sectional on Lighter's own data (19 months, 16-variant average, top-15, 4 legs)")
    p("| G | fee | slippage | net %/mo | $/mo | Sharpe | MDD | price %/mo | funding %/mo |")
    p("|---|---|---|---|---|---|---|---|---|")
    for k, v in XL["rows"].items():
        if k.startswith("top15"):
            parts = k.split()
            p(f"| {parts[1][1:]} | {parts[2][3:]} | {parts[4]} | {f(v['ret_month_mean_pct'],2)} | {f(v['usd_month_on_2k'],0)} | {f(v['sharpe'],2)} | {f(v['mdd_pct'],0)}% | {f(v['price_pct_month'],2)} | {f(v['funding_pct_month'],2)} |")
    ci = XL["headline_G1_fee0_ci"]
    p("")
    p(f"Headline (G=1, fee 0): Sharpe 90% CI [{f(ci['sharpe_ci90'][0],2)}, {f(ci['sharpe_ci90'][1],2)}], P(mean<=0) = {f(ci['p_mean_le_0'],2)}.")
    p("")
    p("### X4 same signals, different P&L data (Lighter-listed coins ranked by Binance volume, top-15, 4 legs, G=1, fee 0, 2025-03 to 2026-10)")
    p("| P&L computed on | net %/mo | Sharpe | price %/mo | funding %/mo |")
    p("|---|---|---|---|---|")
    for k, v in XL["same_signals_different_execution_data"].items():
        if k != "n_coins":
            p(f"| {k} | {f(v['ret_month_mean_pct'],2)} | {f(v['sharpe'],2)} | {f(v['price_pct_month'],2)} | {f(v['funding_pct_month'],2)} |")
    p("")
    # ---------------- funding
    p("### F1 funding extremes: forward return by funding-percentile bucket (3-day mean funding, rolling 365d percentile), pooled over assets, bps (SE)")
    p("| Bucket | BTC/ETH/SOL 1d | 3d | 7d | 10 majors 1d | 3d | 7d |")
    p("|---|---|---|---|---|---|---|")
    for b in ("<=10%", "10-30%", "30-70%", "70-90%", ">=90%"):
        row = [f"{f(FU['event_study_core'][h][b]['mean_bps'],0)} ({f(FU['event_study_core'][h][b]['se_bps'],0)})" for h in ("1", "3", "7")]
        row += [f"{f(FU['event_study_basket'][h][b]['mean_bps'],0)} ({f(FU['event_study_basket'][h][b]['se_bps'],0)})" for h in ("1", "3", "7")]
        p(f"| {b} | " + " | ".join(row) + " |")
    p("")
    p("### F2 funding tilts: walk-forward OOS 2022-26, k=1")
    p("| Universe | fee | net %/mo | Sharpe [CI] | MDD | worst month | menu average net %/mo |")
    p("|---|---|---|---|---|---|---|")
    for key, lab in (("core", "BTC/ETH/SOL"), ("basket", "10 majors")):
        for fee in ("0.0", "4.5"):
            w, a = FU[key]["wf"][f"1 | {fee}"], FU[key]["avg"][f"1 | {fee}"]
            m, ci = w["metrics"], w["ci"]
            p(f"| {lab} | {fee} | {f(m['ret_month_mean_pct'],2)} | {f(m['sharpe'],2)} [{f(ci['sharpe_ci90'][0],2)}, {f(ci['sharpe_ci90'][1],2)}] | {f(m['mdd_pct'],0)}% | {f(m['worst_month_pct'],0)}% | {f(a['metrics']['ret_month_mean_pct'],2)} |")
    p("")
    p("Family means, core, k=1, fee 0, OOS (%/mo): contrarian A price " + f(FU["core"]["family_k1_fee0_oos"]["A("]["price_pct_month"], 2) + " / funding +" + f(FU["core"]["family_k1_fee0_oos"]["A("]["funding_pct_month"], 2)
      + "; short-only As " + f(FU["core"]["family_k1_fee0_oos"]["As("]["price_pct_month"], 2) + " / +" + f(FU["core"]["family_k1_fee0_oos"]["As("]["funding_pct_month"], 2)
      + "; collect-funding B " + f(FU["core"]["family_k1_fee0_oos"]["B("]["price_pct_month"], 2) + " / +" + f(FU["core"]["family_k1_fee0_oos"]["B("]["funding_pct_month"], 2) + ".")
    p("")
    p("| Year | BTC funding APR % | ETH | SOL |")
    p("|---|---|---|---|")
    for y, v in FU["mean_funding_apr_pct_by_year_binance"].items():
        p(f"| {y} | {f(v['BTC'],1)} | {f(v['ETH'],1)} | {f(v['SOL'],1)} |")
    p("")
    p("Venue check (equal-weight 12-variant menu, k=1; windows start where each venue has 200 days of funding):")
    for k, v in FU["venue_check"].items():
        venue, fee = [x.strip() for x in k.split("|")]
        p(f"- {venue}, fee {fee}: from {v['start']}, {f(v['months'],0)} months, net {f(v['ret_month_mean_pct'],2)} %/mo, Sharpe {f(v['sharpe'],2)}, MDD {f(v['mdd_pct'],0)}%")
    p("")
    # ---------------- new listings
    p("### N1 new listings: price path from the day-1 open (short-side view), share of listings that fell")
    p("| Venue | n | mean 7d | median 7d | down 7d | mean 14d | median 14d | median 30d | funding APR days 0-2, median |")
    p("|---|---|---|---|---|---|---|---|---|")
    for k, v in NL["path_from_day1_open"].items():
        if "7" in v:
            p(f"| {k} | {v['7']['n']} | {f(v['7']['mean_pct'],1)}% | {f(v['7']['median_pct'],1)}% | {f(v['7']['down_pct'],0)}% | {f(v['14']['mean_pct'],1)}% | {f(v['14']['median_pct'],1)}% | {f(v['30']['median_pct'],1)}% | {f(v['funding_apr_days0_2_median_pct'],0)}% |")
    p("")
    p("### N2 new listings: canonical rule = short at day-1 open, cover after 7 days, unfiltered (net per trade; fee 4.5 + slippage 30 bps/side)")
    p("| Venue | half | n | mean net | median net | win % | worst decile | squeeze > +30% | squeeze > +50% | t |")
    p("|---|---|---|---|---|---|---|---|---|---|")
    for k, v in NL["canon_short_d1_7d"].items():
        venue, fee, slip, lab = [x.strip() for x in k.split("|")]
        if fee == "4.5" and slip == "30.0":
            p(f"| {venue} | {lab} | {v['n']} | {f(v['mean_pct'],2)}% | {f(v['median_pct'],1)}% | {f(v['win_pct'],0)} | {f(v['p10_pct'],0)}% | {f(v['mae_gt30_pct'],0)}% | {f(v['mae_gt50_pct'],0)}% | {f(v['t'],2)} |")
    p("")
    p("### N3 new listings: variant picked on the first half of pooled crypto events, scored on the second half")
    p("| Cost scenario | cut | picked variant (entry day, hold, filter, hedged) | train mean net | test mean net | test n | test win % | test t |")
    p("|---|---|---|---|---|---|---|---|")
    for k, v in NL["oos"].items():
        fee_, slip_ = [x.strip() for x in k.split("|")]
        k = f"fee {fee_}, slippage {slip_} bps"
        p(f"| {k} | {v['cut']} | {v['pick']} | {f(v['train']['mean_pct'],2)}% (n={v['train']['n']}) | {f(v['test']['mean_pct'],2)}% | {v['test']['n']} | {f(v['test']['win_pct'],0)} | {f(v['test']['t'],2)} |")
    p("")
    # ---------------- tod
    p("### T-D time of day / weekend: walk-forward by year 2021-26 (1x, net %/mo; Sharpe) at fee 0 and 4.5; buy-and-hold for reference")
    p("| Asset | Buy&hold | H3-LF fee0 | H3-LF fee4.5 | H3-LS fee0 | WK-flat fee0 | WK-only fee0 | WK-only fee4.5 |")
    p("|---|---|---|---|---|---|---|---|")
    for a in ("BTC", "ETH", "SOL"):
        g = lambda fee, n: TD["wf"][f"{a} | {fee} | {n}"]["metrics"]
        def c(fee, n):
            m = g(fee, n)
            return f"{f(m['ret_month_mean_pct'],2)}; {f(m['sharpe'],2)}"
        p(f"| {a} | {c('0.0','buy&hold')} | {c('0.0','H3-LF')} | {c('4.5','H3-LF')} | {c('0.0','H3-LS')} | {c('0.0','WK-flat')} | {c('0.0','WK-only')} | {c('4.5','WK-only')} |")
    p("")
    p("### Z trials")
    p("Trials: " + json.dumps({"trend": T["trials"], "funding": FU["trials"], "newlist": NL["trials"], "tod": TD["trials"], "xs": X["trials"]}))
    print("\n".join(out))


if __name__ == "__main__":
    main()
