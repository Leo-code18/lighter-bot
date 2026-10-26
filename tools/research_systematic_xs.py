"""Strategy 2: cross-sectional momentum / carry / reversal across a perp universe, dollar-neutral. Backtest + walk-forward.

    python tools/research_systematic_xs.py

Universe: point-in-time top-20 USDT perps by trailing-30-day quote volume (Binance), needing >= 90 days of history, from the pool of every
symbol that was ever in the top 40 (survivorship caveat: Binance only lists contracts that still exist). Long the top 5 by score, short the
bottom 5, equal weight, dollar-neutral, gross exposure G x equity (G = nominal leverage 1/2/3).

Menu fixed in advance: 8 scores (mom 7/14/30/60 days, carry 7/30 days = long LOW trailing funding / short HIGH, combo = mean rank of mom30 and carry30,
rev3 = 3-day reversal) x rebalance every 1 or 7 days = 16 variants. Score uses data to the close of t-1, trades at the open of t.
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
from research_systematic_lib import (D, TRIALS, bn_panel, bn_universe, boot_ci, count_trial, deflated_sharpe, hl_panel, metrics, per_year,  # noqa: E402
                                     save_json, simulate, walk_forward)

N_UNI, N_LEG = 20, 5
FEES = [0.0, 1.5, 4.5]
GS = [1, 2, 3]
BAD = {"USDC", "BUSD", "TUSD", "FDUSD", "USDP", "EUR", "BTCDOM", "DEFI"}


def pool() -> list[str]:
    u = bn_universe()
    ok = u[(u["underlying"].isin(["COIN", None])) & (~u["base"].isin(BAD))]
    have = {p.stem.replace("USDT", "") for p in (D / "binance" / "funding").glob("*.csv")}
    return sorted(set(ok["base"]) & have)


def scores(P: dict) -> dict[str, pd.DataFrame]:
    C = P["C"]
    F = P["F"]
    lr = np.log(C)
    s = {}
    for n in (7, 14, 30, 60):
        s[f"mom{n}"] = lr - lr.shift(n)
    for n in (7, 30):
        cov = F.notna().rolling(n).mean()
        s[f"carry{n}"] = -(F.rolling(n, min_periods=int(n * 0.6)).mean()).where(cov >= 0.6)
    r30, c30 = s["mom30"].rank(axis=1, pct=True), s["carry30"].rank(axis=1, pct=True)
    s["combo"] = (r30 + c30) / 2.0
    s["rev3"] = -(lr - lr.shift(3))
    return s


def universe_mask(P: dict, n_uni: int | None = None) -> pd.DataFrame:
    q = P["Q"].rolling(30, min_periods=20).mean()
    hist = P["C"].notna().rolling(90, min_periods=90).sum() >= 90
    q = q.where(hist)
    rk = q.rank(axis=1, ascending=False)
    return (rk <= (n_uni or N_UNI)) & q.notna()


def xs_weights(score: pd.DataFrame, mask: pd.DataFrame, G: float, rebal: int, n_leg: int | None = None) -> pd.DataFrame:
    N_LEG = n_leg or globals()["N_LEG"]
    sc = score.where(mask)
    n = len(sc)
    W = np.zeros(sc.shape)
    cur = np.zeros(sc.shape[1])
    v = sc.values
    for t in range(n):
        if t % rebal == 0:
            row = v[t]
            ok = ~np.isnan(row)
            if ok.sum() >= 2 * N_LEG + 2:
                order = np.argsort(np.where(ok, row, np.nan))  # NaN last
                valid = order[: ok.sum()]
                cur = np.zeros(sc.shape[1])
                cur[valid[-N_LEG:]] = (G / 2.0) / N_LEG
                cur[valid[:N_LEG]] = -(G / 2.0) / N_LEG
            else:
                cur = np.zeros(sc.shape[1])
        W[t] = cur
    return pd.DataFrame(W, index=sc.index, columns=sc.columns).shift(1).fillna(0.0)


def run_all(P: dict, tag: str, first: str):
    sc = scores(P)
    mask = universe_mask(P)
    runs = {}
    for name, s in sc.items():
        for rebal in (1, 7):
            count_trial(f"xs-{tag}")
            for G in GS:
                W = xs_weights(s, mask, G, rebal)
                for fee in FEES:
                    runs[(f"{name}|R{rebal}", G, fee)] = simulate(P, W, fee, band=0.02 * G)
    return runs


def main():
    t0 = time.time()
    bases = pool()
    print("pool", len(bases), flush=True)
    P = bn_panel(bases)
    mask = universe_mask(P)
    print("universe size over time (median/min/max):", int(mask.sum(axis=1).median()), int(mask.sum(axis=1)[mask.sum(axis=1) > 0].min()), int(mask.sum(axis=1).max()), "first full:", mask.sum(axis=1).ge(15).idxmax().date(), flush=True)
    first_test = "2022-01-01"
    runs = run_all(P, "binance", first_test)
    names = sorted({n for n, _, _ in runs})
    print("sims", len(runs), round(time.time() - t0), "s", flush=True)
    R = {"names": names, "full_G1": {}, "wf": {}, "avg": {}, "n_universe": int(mask.sum(axis=1).median())}
    for fee in (0.0, 4.5):
        R["full_G1"][fee] = {n: metrics(runs[(n, 1, fee)], start="2021-01-01") for n in names}
    for G in GS:
        for fee in FEES:
            rets = {n: runs[(n, G, fee)]["ret"] for n in names}
            w = walk_forward(rets, first_test, step_months=6)
            R["wf"][(G, fee)] = {"metrics": metrics(w["oos"]), "ci": boot_ci(w["oos"]), "picks": w["picks"], "per_year": per_year(w["oos"])}
            r = pd.concat(list(rets.values()), axis=1).mean(axis=1)
            r = r[r.index >= pd.Timestamp(first_test)]
            R["avg"][(G, fee)] = {"metrics": metrics(r), "ci": boot_ci(r)}
    # component split for the walk-forward variants' average (price vs funding), G=2, fee 4.5 and 0, OOS window
    comp = {}
    for fee in (0.0, 4.5):
        ms = [metrics(runs[(n, 2, fee)], start=first_test) for n in names]
        comp[fee] = {k: float(np.mean([m[k] for m in ms])) for k in ("price_pct_month", "funding_pct_month", "fee_pct_month", "slip_pct_month", "turnover_x_per_month")}
    R["components_G2_avg_menu_oos"] = comp
    for fee in (0.0, 4.5):
        m = R["wf"][(1, fee)]["metrics"]
        m["deflated_sharpe_prob"] = deflated_sharpe(m["sharpe"], m["n_days"], 16)
    # venue check: the 18 HL core coins, HL prices + HL funding vs the same coins on Binance prices + funding, same window
    core = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "AVAX", "LINK", "ARB", "OP", "SUI", "APT", "NEAR", "AAVE", "LTC", "HYPE", "ADA"]
    Phl = hl_panel(core)
    Pbn = bn_panel(core)
    start = max(Phl["F"].dropna(how="all").index[0], pd.Timestamp("2024-10-27"))
    chk = {}
    for venue, PP in (("Binance", Pbn), ("Hyperliquid", Phl)):
        s2 = scores(PP)
        n_leg_saved = globals()["N_LEG"]
        mk = PP["C"].notna() & (PP["C"].notna().rolling(90, min_periods=90).sum() >= 90)
        globals()["N_LEG"] = 4
        for fee in (0.0, 4.5):
            rr = []
            for name, s in s2.items():
                for rebal in (1, 7):
                    W = xs_weights(s, mk, 2.0, rebal)
                    rr.append(simulate(PP, W, fee, band=0.04))
            ms = [metrics(r, start) for r in rr]
            chk[(venue, fee)] = {k: float(np.nanmean([m[k] for m in ms])) for k in ("ret_month_mean_pct", "sharpe", "mdd_pct", "price_pct_month", "funding_pct_month", "turnover_x_per_month")}
        globals()["N_LEG"] = n_leg_saved
    R["venue_check_17coins_G2_avg_menu"] = chk
    R["venue_check_start"] = str(start.date())
    R["trials"] = dict(TRIALS)
    save_json("systematic-xs.json", _j(R))
    print_tables(R)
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


def print_tables(R):
    print("\n=== XS walk-forward OOS (from 2022-01)")
    print("| G | fee | months | net %/mo mean | geo | $/mo $2k | Sharpe | CI90 | MDD | worst mo | P(mean<=0) |")
    for fee in FEES:
        for G in GS:
            w = R["wf"][(G, fee)]
            m, ci = w["metrics"], w["ci"]
            print(f"| {G} | {fee} | {m['months']} | {f(m['ret_month_mean_pct'],2)} | {f(m['ret_month_geo_pct'],2)} | {f(m['usd_month_on_2k'],0)} | {f(m['sharpe'],2)} | [{f(ci['sharpe_ci90'][0],2)}, {f(ci['sharpe_ci90'][1],2)}] | {f(m['mdd_pct'],0)} | {f(m['worst_month_pct'],0)} | {f(ci['p_mean_le_0'],2)} |")
    print("-- average of menu (no selection)")
    for fee in FEES:
        for G in GS:
            m = R["avg"][(G, fee)]["metrics"]
            print(f"   G={G} fee={fee}: {f(m['ret_month_mean_pct'],2)} %/mo Sharpe {f(m['sharpe'],2)} MDD {f(m['mdd_pct'],0)} worst {f(m['worst_month_pct'],0)}")
    print("components", R["components_G2_avg_menu_oos"])
    print("venue", R["venue_check_17coins_G2_avg_menu"], R["venue_check_start"])


if __name__ == "__main__":
    main()
