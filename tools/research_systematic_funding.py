"""Strategy 3: funding-rate extremes as a directional tilt ("pay to be short when funding is extreme" and its mirror).

    python tools/research_systematic_funding.py

Signal x_t = mean daily funding over the last L days (annualised, >0 = longs pay). Menu fixed in advance (12 variants):
  A  contrarian, rolling-365d percentile of x: short when pct >= q, long when pct <= 1-q, exit at the median (hysteresis);  L in {3,7}, q in {0.90,0.95}   (4)
  As short only version of A ("be paid to be short")                                                                                                  (4)
  B  collect-the-funding: position = -sign(x) when |x| > tau (annual), else flat;  L in {3,7}, tau in {20%, 50%}                                    (4)
Sizing as in the trend study (vol-targeted, k = nominal leverage). Universes: core (BTC ETH SOL) and basket (10 majors), Binance prices and funding,
daily bars from 2019/2020; then a venue check on Hyperliquid and Lighter prices + funding for the last ~2 years. Event study: forward returns by funding bucket.
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_systematic_lib import (TRIALS, bn_panel, boot_ci, count_trial, deflated_sharpe, ewma_vol, hl_panel, lt_panel, metrics,  # noqa: E402
                                     per_year, save_json, simulate, walk_forward)

CORE = ["BTC", "ETH", "SOL"]
BASKET = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC"]
SIGMA0 = 0.40
FEES, KS = [0.0, 1.5, 4.5], [1, 2, 3]


def funding_apr(P: dict, L: int) -> pd.DataFrame:
    F = P["F"]
    return F.rolling(L, min_periods=max(2, int(L * 0.6))).mean() * 365.0  # daily-summed rate -> annualised fraction


def rolling_pct(x: pd.DataFrame, win: int = 365, minp: int = 180) -> pd.DataFrame:
    out = pd.DataFrame(np.nan, index=x.index, columns=x.columns)
    for c in x.columns:
        v = x[c].values
        o = np.full(len(v), np.nan)
        for t in range(len(v)):
            if np.isnan(v[t]):
                continue
            w = v[max(0, t - win + 1): t + 1]
            w = w[~np.isnan(w)]
            if len(w) >= minp:
                o[t] = (w < v[t]).mean() + 0.5 * (w == v[t]).mean()
        out[c] = o
    return out


def sig_contrarian(x: pd.DataFrame, pct: pd.DataFrame, q: float, short_only: bool) -> pd.DataFrame:
    out = np.full(x.shape, np.nan)
    st = np.zeros(x.shape[1])
    pv = pct.values
    for t in range(x.shape[0]):
        for j in range(x.shape[1]):
            p = pv[t, j]
            if np.isnan(p):
                continue
            if p >= q:
                st[j] = -1.0
            elif p <= 1 - q and not short_only:
                st[j] = 1.0
            elif (st[j] < 0 and p <= 0.5) or (st[j] > 0 and p >= 0.5):
                st[j] = 0.0
            out[t, j] = st[j]
    return pd.DataFrame(out, index=x.index, columns=x.columns)


def sig_collect(x: pd.DataFrame, tau: float) -> pd.DataFrame:
    s = -np.sign(x).where(x.abs() > tau, 0.0)
    return s.where(x.notna())


def weights(P: dict, sig: pd.DataFrame, k: float) -> pd.DataFrame:
    vol = ewma_vol(P["C"], 40, 365)
    scale = (SIGMA0 / vol).clip(upper=1.5)
    n_act = sig.notna().sum(axis=1).clip(lower=1)
    w = sig.mul(scale).mul(k).div(n_act, axis=0).where(sig.notna() & vol.notna(), 0.0).fillna(0.0)
    return w.shift(1).fillna(0.0)


def build_signals(P: dict) -> dict[str, pd.DataFrame]:
    sigs = {}
    for L in (3, 7):
        x = funding_apr(P, L)
        pct = rolling_pct(x)
        for q in (0.90, 0.95):
            sigs[f"A(L{L},q{q})"] = sig_contrarian(x, pct, q, False)
            sigs[f"As(L{L},q{q})"] = sig_contrarian(x, pct, q, True)
        for tau in (0.20, 0.50):
            sigs[f"B(L{L},tau{int(tau*100)}%)"] = sig_collect(x, tau)
    return sigs


def event_study(P: dict, L: int = 3) -> dict:
    """Mean forward return and funding received by funding-percentile bucket, pooled equal-weight over assets (daily obs)."""
    x = funding_apr(P, L)
    pct = rolling_pct(x)
    C = P["C"]
    out = {}
    for h in (1, 3, 7):
        fwd = (C.shift(-h) / C - 1.0)  # close t -> close t+h (an order at the next open is about the same)
        rows = {}
        for name, lo, hi in (("<=10%", 0, 0.10), ("10-30%", 0.10, 0.30), ("30-70%", 0.30, 0.70), ("70-90%", 0.70, 0.90), (">=90%", 0.90, 1.01)):
            m = (pct >= lo) & (pct < hi) & fwd.notna()
            vals = fwd.where(m).stack().dropna()
            n = len(vals)
            # overlapping h-day windows: effective n ~ n / h
            se = vals.std(ddof=1) / np.sqrt(max(n / h, 1)) if n > 5 else np.nan
            rows[name] = {"n": int(n), "mean_bps": float(1e4 * vals.mean()) if n else np.nan, "se_bps": float(1e4 * se) if n > 5 else np.nan,
                          "median_bps": float(1e4 * vals.median()) if n else np.nan,
                          "funding_apr_mean_pct": float(100 * x.where(m).stack().dropna().mean()) if n else np.nan}
        out[h] = rows
    return out


def run_menu(P: dict, tag: str, first_test="2022-01-01"):
    sigs = build_signals(P)
    runs = {}
    for name, sg in sigs.items():
        count_trial(f"funding-{tag}")
        for k in KS:
            W = weights(P, sg, k)
            for fee in FEES:
                runs[(name, k, fee)] = simulate(P, W, fee)
    names = list(sigs)
    R = {"full_k1": {fee: {n: metrics(runs[(n, 1, fee)], start="2021-01-01") for n in names} for fee in (0.0, 4.5)}, "wf": {}, "avg": {}}
    for k in KS:
        for fee in FEES:
            rets = {n: runs[(n, k, fee)]["ret"] for n in names}
            w = walk_forward(rets, first_test, 6)
            R["wf"][(k, fee)] = {"metrics": metrics(w["oos"]), "ci": boot_ci(w["oos"]), "picks": w["picks"], "per_year": per_year(w["oos"])}
            r = pd.concat(list(rets.values()), axis=1).mean(axis=1)
            r = r[r.index >= pd.Timestamp(first_test)]
            R["avg"][(k, fee)] = {"metrics": metrics(r), "ci": boot_ci(r)}
    R["menu_names"] = names
    # per-family mean over variants, OOS window k=1: price vs funding contribution
    fam = {}
    for pref in ("A(", "As(", "B("):
        ms = [metrics(runs[(n, 1, 0.0)], start=first_test) for n in names if n.startswith(pref)]
        fam[pref] = {k: float(np.mean([m[k] for m in ms])) for k in ("ret_month_mean_pct", "price_pct_month", "funding_pct_month", "sharpe", "mdd_pct", "turnover_x_per_month")}
    R["family_k1_fee0_oos"] = fam
    return R, runs


def main():
    t0 = time.time()
    out = {}
    P_core, P_bask = bn_panel(CORE), bn_panel(BASKET)
    print("funding coverage core", P_core["F"].notna().mean().round(2).to_dict(), flush=True)
    stats = {}
    for yr, g in P_core["F"].groupby(P_core["F"].index.year):
        stats[int(yr)] = {c: round(float(100 * g[c].mean() * 365), 1) for c in CORE}
    out["mean_funding_apr_pct_by_year_binance"] = stats
    out["event_study_core"] = event_study(P_core)
    out["event_study_basket"] = event_study(P_bask)
    print("event study done", round(time.time() - t0), flush=True)
    out["core"], runs_core = run_menu(P_core, "core")
    out["basket"], runs_bask = run_menu(P_bask, "basket")
    print("menus done", round(time.time() - t0), flush=True)
    for key in ("core", "basket"):
        for fee in (0.0, 4.5):
            m = out[key]["wf"][(1, fee)]["metrics"]
            m["deflated_sharpe_prob"] = deflated_sharpe(m["sharpe"], m["n_days"], 12)
    # venue check
    Phl, Plt = hl_panel(CORE), lt_panel(CORE)
    ven = {}
    for venue, PP, start in (("Binance", P_core, None), ("Hyperliquid", Phl, None), ("Lighter", Plt, None)):
        if not len(PP["C"]):
            continue
        s0 = max(PP["F"].dropna(how="all").index[0] + pd.Timedelta(days=200), pd.Timestamp("2024-10-27")) if venue != "Binance" else pd.Timestamp("2024-10-27")
        sg = build_signals(PP)
        for fee in (0.0, 4.5):
            ms, rr = [], []
            for n, s in sg.items():
                res = simulate(PP, weights(PP, s, 1), fee)
                rr.append(res["ret"])
                ms.append(metrics(res, s0))
            avg = pd.concat(rr, axis=1).mean(axis=1)
            m = metrics(avg, s0)
            m["funding_pct_month_avg"] = float(np.mean([x["funding_pct_month"] for x in ms]))
            m["price_pct_month_avg"] = float(np.mean([x["price_pct_month"] for x in ms]))
            ven[(venue, fee)] = {"start": str(s0.date()), **m}
    out["venue_check"] = ven
    out["trials"] = dict(TRIALS)
    save_json("systematic-funding.json", _j(out))
    show(out)
    print("total", round(time.time() - t0), "s")


def _j(o):
    if isinstance(o, dict):
        return {(" | ".join(map(str, k)) if isinstance(k, tuple) else str(k)): _j(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_j(x) for x in o]
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.integer):
        return int(o)
    return o


def f(x, n=1):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.{n}f}"


def show(R):
    print("mean funding APR by year (Binance)", R["mean_funding_apr_pct_by_year_binance"])
    for key in ("event_study_core", "event_study_basket"):
        print("\n", key)
        for h, rows in R[key].items():
            print(" h=", h, {b: (v["n"], round(v["mean_bps"], 1), round(v["se_bps"], 1)) for b, v in rows.items()})
    for key in ("core", "basket"):
        print(f"\n=== {key}: WF OOS")
        for fee in FEES:
            for k in KS:
                w = R[key]["wf"][(k, fee)]
                m, ci = w["metrics"], w["ci"]
                print(f"k={k} fee={fee}: {f(m['ret_month_mean_pct'],2)} %/mo, Sharpe {f(m['sharpe'],2)} [{f(ci['sharpe_ci90'][0],2)},{f(ci['sharpe_ci90'][1],2)}], MDD {f(m['mdd_pct'],0)}, worst {f(m['worst_month_pct'],0)}")
        print("avg menu k=1:", {fee: (f(R[key]['avg'][(1, fee)]['metrics']['ret_month_mean_pct'], 2), f(R[key]['avg'][(1, fee)]['metrics']['sharpe'], 2)) for fee in FEES})
        print("families", R[key]["family_k1_fee0_oos"])
    print("\nvenue", {k: {a: round(b, 2) if isinstance(b, float) else b for a, b in v.items()} for k, v in R["venue_check"].items()})
    print("trials", R["trials"])


if __name__ == "__main__":
    main()
