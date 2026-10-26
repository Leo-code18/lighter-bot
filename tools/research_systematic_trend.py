"""Strategy 1: time-series trend following, volatility-targeted, perps. Backtest + walk-forward.

    python tools/research_systematic_trend.py            # writes research/results/systematic-trend.json and prints tables

Menu (fixed BEFORE looking at results, all evaluated and counted): 3 MA crosses x 3 Donchian breakouts x 3 trailing-return signs,
each long-short and long-flat = 18 signal variants, on two universes (core BTC/ETH/SOL; basket of 10 majors) = 36 configurations
(daily bars) + 12 variants on 4-hour bars for the core (6 signals x long-short/long-flat) = 48. Fee, slippage and leverage multiple are cost/size SENSITIVITY runs of the
same 48 configurations, not new variants. Sizing: w_i = s_i * k * min(1.5, 40% / EWMA_vol_i) / N_active  (k = nominal leverage 1/2/3).
Pre-registered canonical variants (named before any run): MA 20/100 long-short and Donchian 55 long-short.
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from research_systematic_lib import (D, TRIALS, bn_panel, boot_ci, count_trial, daily_returns, deflated_sharpe, ewma_vol, hl_panel,  # noqa: E402
                                     lt_panel, metrics, per_year, resample_panel, save_json, simulate, walk_forward)

CORE = ["BTC", "ETH", "SOL"]
BASKET = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC"]
SIGMA0 = 0.40
FEES = [0.0, 1.5, 4.5]
KS = [1, 2, 3]
GRID_D = [("ma", (10, 50)), ("ma", (20, 100)), ("ma", (50, 200)), ("dc", 20), ("dc", 55), ("dc", 100), ("mom", 30), ("mom", 90), ("mom", 180)]
GRID_4H = [("ma", (6, 30)), ("ma", (30, 150)), ("dc", 60), ("dc", 180), ("mom", 60), ("mom", 360)]  # bars: 1d/5d, 5d/25d, 10d/30d, 10d, 60d
CANON = ["ma(20, 100)|LS", "dc(55)|LS"]


def raw_signal(P: dict, kind: str, p) -> pd.DataFrame:
    C, H, L = P["C"], P["H"], P["L"]
    if kind == "ma":
        a, b = p
        s = np.sign(C.rolling(a).mean() - C.rolling(b).mean())
        s[C.rolling(b).mean().isna()] = np.nan
        return s
    if kind == "mom":
        s = np.sign(C / C.shift(p) - 1.0)
        return s
    # Donchian: +1 on a close above the prior N-bar high, -1 on a close below the prior N-bar low, else keep the state
    hh, ll = H.rolling(p).max().shift(1), L.rolling(p).min().shift(1)
    up, dn = (C > hh).values, (C < ll).values
    ok = hh.notna().values
    out = np.full(C.shape, np.nan)
    st = np.zeros(C.shape[1])
    started = np.zeros(C.shape[1], dtype=bool)
    for t in range(C.shape[0]):
        for j in range(C.shape[1]):
            if not ok[t, j]:
                continue
            started[j] = True
            if up[t, j]:
                st[j] = 1.0
            elif dn[t, j]:
                st[j] = -1.0
            out[t, j] = st[j]
    return pd.DataFrame(out, index=C.index, columns=C.columns)


def weights(P: dict, sig: pd.DataFrame, long_only: bool, k: float, bars_per_year: int, span: int) -> pd.DataFrame:
    s = sig.clip(lower=0.0) if long_only else sig
    vol = ewma_vol(P["C"], span=span, bars_per_year=bars_per_year)
    scale = (SIGMA0 / vol).clip(upper=1.5)
    n_act = sig.notna().sum(axis=1).clip(lower=1)
    w = s.mul(scale).mul(k).div(n_act, axis=0)
    w = w.where(sig.notna() & vol.notna(), 0.0).fillna(0.0)
    return w.shift(1).fillna(0.0)  # decided at close t-1, held through bar t


def run_universe(P: dict, grid, bars_per_year: int, span: int, tag: str, want_k=KS, want_fee=FEES):
    """Returns {(variant, k, fee): result dict} for every combination."""
    out = {}
    sigs = {}
    for kind, p in grid:
        sigs[(kind, p)] = raw_signal(P, kind, p)
    for (kind, p), sg in sigs.items():
        for lo in (False, True):
            name = f"{kind}({p if not isinstance(p, tuple) else ', '.join(map(str, p))})|{'LF' if lo else 'LS'}"
            count_trial(f"trend-{tag}")
            for k in want_k:
                W = weights(P, sg, lo, k, bars_per_year, span)
                for fee in want_fee:
                    out[(name, k, fee)] = simulate(P, W, fee, bars_per_year=bars_per_year)
    return out


def table_rows(runs, k, fee, start=None, end=None):
    rows = []
    for (name, kk, ff), r in runs.items():
        if kk == k and ff == fee:
            m = metrics(r, start, end)
            if m.get("n_days"):
                rows.append((name, m))
    return rows


def summarize_universe(tag: str, runs: dict, first_test: str) -> dict:
    res = {"tag": tag}
    names = sorted({n for n, _, _ in runs})
    # (a) full-sample, every variant, k=1 (so the leverage multiple does not change the ranking), fee 0 and 4.5
    full = {}
    for fee in (0.0, 4.5):
        full[fee] = {n: metrics(runs[(n, 1, fee)]) for n in names}
    res["full_k1"] = full
    # (b) walk-forward pick, per (k, fee)
    wf = {}
    for k in KS:
        for fee in FEES:
            rets = {n: runs[(n, k, fee)]["ret"] for n in names}
            w = walk_forward(rets, first_test, step_months=6)
            m = metrics(w["oos"])
            ci = boot_ci(w["oos"])
            wf[(k, fee)] = {"metrics": m, "ci": ci, "picks": w["picks"], "per_year": per_year(w["oos"])}
    res["wf"] = wf
    # (c) no-selection average of all variants (equal-weight portfolio of the menu), per (k, fee)
    avg = {}
    for k in KS:
        for fee in FEES:
            rets = pd.concat([runs[(n, k, fee)]["ret"] for n in names], axis=1)
            r = rets.mean(axis=1)
            r = r[r.index >= pd.Timestamp(first_test)]
            avg[(k, fee)] = {"metrics": metrics(r), "ci": boot_ci(r)}
    res["avg_menu"] = avg
    # (d) canonical, pre-registered
    can = {}
    for c in CANON:
        for k in KS:
            for fee in FEES:
                if (c, k, fee) in runs:
                    can[(c, k, fee)] = {"all": metrics(runs[(c, k, fee)]), "oos": metrics(runs[(c, k, fee)], start=first_test),
                                        "years": per_year(runs[(c, k, fee)]["ret"])}
    res["canon"] = can
    return res


def venue_check(runs_by_venue: dict, names):
    """Same menu, same window, equal-weight over the 18 daily variants, k=1 and 2, fee 0 and 4.5, on each venue's own prices + funding."""
    out = {}
    for venue, (P, start) in runs_by_venue.items():
        W = {}
        for kind, p in GRID_D:
            sg = raw_signal(P, kind, p)
            for lo in (False, True):
                nm = f"{kind}({p if not isinstance(p, tuple) else ', '.join(map(str, p))})|{'LF' if lo else 'LS'}"
                W[nm] = weights(P, sg, lo, 1, 365, 40)
        for fee in (0.0, 4.5):
            for k in (1, 2):
                rets = []
                gross_f = []
                for nm, w in W.items():
                    res = simulate(P, w * k, fee)
                    rets.append(res["ret"])
                    gross_f.append(metrics(res, start)["funding_pct_month"])
                r = pd.concat(rets, axis=1).mean(axis=1)
                m = metrics(r, start)
                m["funding_pct_month_avg_variant"] = float(np.mean(gross_f))
                out[(venue, k, fee)] = m
    return out


def main():
    t0 = time.time()
    results = {}
    P_core = bn_panel(CORE)
    P_bask = bn_panel(BASKET)
    print("data", P_core["C"].index[0].date(), "->", P_core["C"].index[-1].date(), "bars", len(P_core["C"]), "funding cov", P_core["F"].notna().mean().round(2).to_dict(), flush=True)
    runs_core = run_universe(P_core, GRID_D, 365, 40, "core-1d")
    runs_bask = run_universe(P_bask, GRID_D, 365, 40, "basket-1d")
    print("daily done", round(time.time() - t0), "s", flush=True)
    results["core_1d"] = summarize_universe("core_1d", runs_core, "2022-01-01")
    results["basket_1d"] = summarize_universe("basket_1d", runs_bask, "2022-01-01")
    # 4h core from the 1h files (BTC ETH SOL have 1h from 2019/2020)
    P1h = bn_panel(CORE, kind="1h")
    P4 = resample_panel(P1h, "4h")
    runs_4h = run_universe(P4, GRID_4H, 2190, 240, "core-4h", want_k=KS, want_fee=FEES)
    results["core_4h"] = summarize_universe("core_4h", runs_4h, "2022-01-01")
    print("4h done", round(time.time() - t0), "s", flush=True)
    # venue check on the last ~2 years (HL funding starts ~Aug 2024; Lighter since Jan 2025)
    Phl, Plt = hl_panel(CORE), lt_panel(CORE)
    start = max(Phl["F"].dropna(how="all").index[0], pd.Timestamp("2024-10-27"))
    ven = {"Binance prices+funding": (P_core, start), "Hyperliquid prices+funding": (Phl, start)}
    if len(Plt["C"]):
        ven["Lighter prices+funding"] = (Plt, max(start, Plt["C"].index[0] + pd.Timedelta(days=250)))
    results["venue"] = venue_check(ven, None)
    results["trials"] = dict(TRIALS)
    results["n_sims"] = len(runs_core) + len(runs_bask) + len(runs_4h)
    # deflated Sharpe of the WF-selected OOS series (k=1, fee 4.5 and 0) given the menu size
    for key in ("core_1d", "basket_1d", "core_4h"):
        for fee in (0.0, 4.5):
            m = results[key]["wf"][(1, fee)]["metrics"]
            ntr = {"core_1d": 18, "basket_1d": 18, "core_4h": 12}[key]
            m["deflated_sharpe_prob"] = deflated_sharpe(m["sharpe"], m["n_days"], ntr)
    save_json("systematic-trend.json", {k: v for k, v in _jsonable(results).items()})
    print("saved; total", round(time.time() - t0), "s")
    print_tables(results)


def _jsonable(o):
    if isinstance(o, dict):
        return {(" | ".join(map(str, k)) if isinstance(k, tuple) else str(k)): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(x) for x in o]
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    return o


def f(x, n=1):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.{n}f}"


def print_tables(R):
    for key in ("core_1d", "basket_1d", "core_4h"):
        r = R[key]
        print(f"\n=== {key}: walk-forward OOS (first test 2022-01, 6-month steps), best-Sharpe-in-sample pick")
        print("| k | fee/side | OOS months | net %/mo (mean) | geo %/mo | $/mo on $2k | Sharpe | Sharpe 90% CI | MDD % | worst month % | turnover x/mo | funding %/mo | P(mean<=0) |")
        for fee in FEES:
            for k in KS:
                w = r["wf"][(k, fee)]
                m, ci = w["metrics"], w["ci"]
                print(f"| {k} | {fee} | {m['months']} | {f(m['ret_month_mean_pct'],2)} | {f(m['ret_month_geo_pct'],2)} | {f(m['usd_month_on_2k'],0)} | {f(m['sharpe'],2)} | "
                      f"[{f(ci['sharpe_ci90'][0],2)}, {f(ci['sharpe_ci90'][1],2)}] | {f(m['mdd_pct'],0)} | {f(m['worst_month_pct'],0)} | n/a | n/a | {f(ci['p_mean_le_0'],2)} |")
        print(f"-- no-selection average of the menu, OOS window")
        for fee in FEES:
            for k in KS:
                m = r["avg_menu"][(k, fee)]["metrics"]
                print(f"   k={k} fee={fee}: net {f(m['ret_month_mean_pct'],2)} %/mo, Sharpe {f(m['sharpe'],2)}, MDD {f(m['mdd_pct'],0)}, worst {f(m['worst_month_pct'],0)}, turnover {f(m.get('turnover_x_per_month'),1)}x/mo")
    print("\n=== venue check (equal-weight menu, window from", "see json", ")")
    for k, v in R["venue"].items():
        print(k, {a: round(b, 2) for a, b in v.items() if isinstance(b, float)})
    print("\ntrials:", R["trials"], "sims:", R["n_sims"])


if __name__ == "__main__":
    main()
