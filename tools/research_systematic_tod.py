"""Strategy 5: time-of-day and weekend effects. Descriptive stats with multiple-testing control, then a walk-forward by year.

    python tools/research_systematic_tod.py

Data: Binance USDT-perp 1-hour klines, BTC ETH SOL BNB XRP DOGE LINK AVAX, from listing to 26 Oct 2026, UTC. Hour h bar = [h:00, h+1:00).
Descriptive: mean bar return (bps) by UTC hour (24) and weekday (7), naive t, share of calendar years with the same sign, count of |t|>2 against the 5% expected.
Walk-forward (the only thing that counts): for each test year Y (2021..2026), pick from the years before Y the top-m hours (long) and, for the LS variants,
the bottom-m hours (short), trade that fixed schedule through Y at constant 1x exposure. Menu fixed in advance, per asset in {BTC, ETH, SOL}:
  H3-LF, H6-LF, H3-LS, H6-LS (hour sets chosen in-sample) and two no-fit weekend rules: WK-flat (long Mon-Fri, flat Sat-Sun), WK-only (long Sat-Sun only)  = 6 x 3 = 18 trials.
Costs: (fee + slippage) bps per side on every change of position, funding (8h, Binance) included; vectorised because weights are fixed fractions of equity.
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_systematic_lib import TRIALS, bn_panel, boot_ci, count_trial, daily_returns, mdd, metrics, save_json, slip_bps  # noqa: E402

ASSETS = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "LINK", "AVAX"]
TEST = ["BTC", "ETH", "SOL"]


def hourly_returns(P: dict, a: str) -> pd.DataFrame:
    O, C, F = P["O"][a], P["C"][a], P["F"][a].fillna(0.0)
    df = pd.DataFrame({"r": C / O - 1.0, "f": F}).dropna(subset=["r"])
    df["hour"] = df.index.hour
    df["dow"] = df.index.day_of_week
    df["year"] = df.index.year
    return df


def descriptive(df: pd.DataFrame) -> dict:
    out = {"hour": {}, "dow": {}}
    for key, n in (("hour", 24), ("dow", 7)):
        col = "hour" if key == "hour" else "dow"
        for g in range(n):
            x = df.loc[df[col] == g, "r"]
            yrs = df[df[col] == g].groupby("year")["r"].mean()
            allyrs = df.groupby("year")["r"].mean()
            m = float(x.mean())
            t = float(m / (x.std(ddof=1) / math.sqrt(len(x))))
            same = float((np.sign(yrs - allyrs.reindex(yrs.index)) == np.sign(m - df["r"].mean())).mean())
            out[key][g] = {"mean_bps": 1e4 * m, "t": t, "n": int(len(x)), "years_same_sign_pct": 100 * same}
    return out


def schedule_weights(df: pd.DataFrame, years_train, test_year: int, m: int, long_short: bool) -> pd.Series:
    tr = df[df["year"].isin(years_train)]
    by_h = tr.groupby("hour")["r"].mean().sort_values()
    longs = list(by_h.index[-m:])
    shorts = list(by_h.index[:m]) if long_short else []
    te = df[df["year"] == test_year]
    w = pd.Series(0.0, index=te.index)
    w[te["hour"].isin(longs)] = 1.0
    w[te["hour"].isin(shorts)] = -1.0
    return w


def net_returns(df: pd.DataFrame, w: pd.Series, fee_bps: float, slip: float) -> pd.Series:
    """Bar return of a fixed-weight schedule: w*r - w*funding - |dw|*cost (cost on both legs of every change)."""
    r = df.loc[w.index, "r"]
    f = df.loc[w.index, "f"]
    dw = w.diff().abs().fillna(w.abs())
    cost = dw * (fee_bps + slip) * 1e-4
    return w * r - w * f - cost


def main():
    P = bn_panel(ASSETS, kind="1h")
    desc, rows = {}, []
    for a in ASSETS:
        df = hourly_returns(P, a)
        d = descriptive(df)
        desc[a] = d
        n_sig = sum(abs(v["t"]) > 2 for v in d["hour"].values())
        n_bonf = sum(abs(v["t"]) > 3.5 for v in d["hour"].values())
        top = sorted(d["hour"].items(), key=lambda kv: -kv[1]["t"])[:3]
        bot = sorted(d["hour"].items(), key=lambda kv: kv[1]["t"])[:3]
        rows.append((a, len(df), n_sig, n_bonf, top, bot))
    print("=== descriptive: hours with |t|>2 (expect 1.2 of 24 by chance), |t|>3.5 (Bonferroni 24 x 8 assets)")
    for a, n, ns, nb, top, bot in rows:
        print(a, "n", n, "|t|>2:", ns, "|t|>3.5:", nb, "top", [(h, round(v["mean_bps"], 2), round(v["t"], 1), round(v["years_same_sign_pct"])) for h, v in top],
              "bottom", [(h, round(v["mean_bps"], 2), round(v["t"], 1), round(v["years_same_sign_pct"])) for h, v in bot])
    print("=== weekday (0=Mon) mean daily-bar bps / t, BTC ETH SOL")
    for a in TEST:
        print(a, {g: (round(v["mean_bps"] * 24, 1), round(v["t"], 1)) for g, v in desc[a]["dow"].items()})
    # weekend vs weekday daily return
    wk = {}
    for a in ASSETS:
        df = hourly_returns(P, a)
        d = (1 + df["r"]).groupby(df.index.floor("D")).prod() - 1.0
        we = d[d.index.day_of_week >= 5]
        wd = d[d.index.day_of_week < 5]
        t = (we.mean() - wd.mean()) / math.sqrt(we.var() / len(we) + wd.var() / len(wd))
        wk[a] = {"weekend_mean_bps_day": 1e4 * we.mean(), "weekday_mean_bps_day": 1e4 * wd.mean(), "t_diff": float(t), "vol_weekend_over_weekday": float(we.std() / wd.std())}
        print(a, {k: round(v, 2) for k, v in wk[a].items()})
    # walk-forward
    years = list(range(2021, 2027))
    res = {}
    for a in TEST:
        df = hourly_returns(P, a)
        start_year = df["year"].min()
        s = slip_bps(a)
        for fee in (0.0, 1.5, 4.5):
            parts = {}
            for name, (m, ls) in {"H3-LF": (3, False), "H6-LF": (6, False), "H3-LS": (3, True), "H6-LS": (6, True)}.items():
                segs = []
                for y in years:
                    if y - start_year < 1:
                        continue
                    tr_years = [yy for yy in range(start_year, y)]
                    w = schedule_weights(df, tr_years, y, m, ls)
                    segs.append(net_returns(df, w, fee, s))
                parts[name] = pd.concat(segs)
            for name, fn in {"WK-flat": lambda i: (i.day_of_week < 5).astype(float), "WK-only": lambda i: (i.day_of_week >= 5).astype(float)}.items():
                te = df[df["year"] >= 2021]
                w = pd.Series(fn(te.index), index=te.index)
                parts[name] = net_returns(df, w, fee, s)
            bh = df[df["year"] >= 2021]["r"] - df[df["year"] >= 2021]["f"]
            parts["buy&hold"] = bh
            for name, r in parts.items():
                res[(a, fee, name)] = {"metrics": metrics(r), "ci": boot_ci(r) if name != "buy&hold" else {}}
                if fee == 0.0 and name != "buy&hold":
                    count_trial("tod")
    save_json("systematic-tod.json", {"desc": desc, "weekend": wk, "wf": {" | ".join(map(str, k)): v for k, v in res.items()}, "trials": dict(TRIALS)})
    print("\n=== walk-forward OOS 2021-2026 (1x constant exposure)")
    print("| asset | fee | variant | net %/mo (mean) | Sharpe | MDD % | worst mo % | Sharpe CI90 |")
    for (a, fee, name), v in res.items():
        m, ci = v["metrics"], v["ci"]
        c = f"[{ci['sharpe_ci90'][0]:.2f}, {ci['sharpe_ci90'][1]:.2f}]" if ci else ""
        print(f"| {a} | {fee} | {name} | {m['ret_month_mean_pct']:.2f} | {m['sharpe']:.2f} | {m['mdd_pct']:.0f} | {m['worst_month_pct']:.0f} | {c} |")
    print("trials", TRIALS)


if __name__ == "__main__":
    main()
