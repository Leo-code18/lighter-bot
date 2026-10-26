"""Strategy 4: new-listing perp dislocations. Event study + simple trade rules on Binance, Hyperliquid and Lighter listings.

    python tools/research_systematic_newlist.py

Events (day 0 = UTC day of the first trade, partial):
  Binance  USDT perps onboarded 2021-01 .. 2026-09 (COIN underlyings), daily klines + 8h funding from listing;
  HL       perps whose first traded daily candle is on/after 2023-10-01 (the launch batch is excluded), daily candles + hourly funding (first ~20 d);
  Lighter  perps created after 1 Feb 2025, daily candles (60 d) + hourly funding (30 d). 'crypto' = also on HL/Binance or hand-listed; the rest (equities, FX,
           commodities, pre-IPO) is reported separately.
Trade rules (menu fixed in advance, 12 + 6 = 18): SHORT at the open of day e in {1, 3}, cover at the open of day e+N, N in {3, 7, 14};
  filter none | "funding-high" (mean funding over days 0..e-1 > 25% annualised); plus the 6 unfiltered ones hedged with an equal long in BTC.
Costs: (fee 0 or 4.5 bps) + slippage 10 or 30 bps per side on the alt (thin new books), 1 bp on the BTC hedge. Funding received/paid is from the data.
Out-of-sample: chronological halves of the pooled events; the variant picked on the first half is scored on the second.
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_systematic_lib import D, DAY, TRIALS, bn_universe, count_trial, from_ms, save_json  # noqa: E402

LT_CRYPTO_EXTRA = {"1000NOT", "1000TOSHI", "ANSEM", "CRO", "DATA", "DRV", "VARIATIONAL", "WEN", "XTEN", "RAIL", "STABLECOINX", "H100", "BOT", "BOTZ"}


def daily_funding(rows: np.ndarray, day_starts: np.ndarray) -> np.ndarray:
    """rows: [[t_ms, rate]]; returns sum of rates per day with day_starts, NaN where no event falls in the day."""
    out = np.full(len(day_starts), np.nan)
    if len(rows) == 0:
        return out
    t, r = rows[:, 0].astype("int64"), rows[:, 1].astype(float)
    bs = ((t - 1) // DAY) * DAY
    s = pd.Series(r).groupby(bs).sum()
    cnt = pd.Series(r).groupby(bs).count()
    for i, d in enumerate(day_starts):
        if d in s.index and cnt[d] >= 3:
            out[i] = s[d]
    return out


def mk_event(venue, sym, cat, df: pd.DataFrame, frows: np.ndarray, maxd: int = 45):
    df = df.assign(t=df["t"].astype("int64")).sort_values("t").reset_index(drop=True)
    day0 = int(df["t"].iloc[0] // DAY * DAY)
    days = day0 + np.arange(maxd) * DAY
    idx = df.set_index("t")
    def col(c):
        return np.array([idx[c].get(d, np.nan) for d in days], dtype=float)
    return {"venue": venue, "sym": sym, "cat": cat, "day0": day0, "O": col("o"), "H": col("h"), "L": col("l"), "C": col("c"),
            "F": daily_funding(frows, days), "date": pd.Timestamp(day0, unit="ms")}


def load_events() -> list[dict]:
    ev = []
    u = bn_universe()
    u = u[(u["onboard"] >= "2021-01-01") & (u["onboard"] < "2026-10-01") & (u["underlying"].isin(["COIN", None]))]
    for sym, row in u.iterrows():
        p = D / "binance" / "1d" / f"{sym}.csv"
        if not p.exists():
            continue
        df = pd.read_csv(p)
        if len(df) < 25:
            continue
        fp = D / "binance" / "funding" / f"{sym}.csv"
        if not fp.exists():
            fp = D / "binance" / "funding_new" / f"{sym}.csv"
        fr = pd.read_csv(fp)[["t", "rate"]].values if fp.exists() else np.zeros((0, 2))
        ev.append(mk_event("Binance", row["base"], "crypto", df, fr))
    for p in sorted((D / "hl" / "1d").glob("*.csv")):
        df = pd.read_csv(p)
        df = df[df["n"] > 0]
        if len(df) < 25 or pd.Timestamp(df["t"].iloc[0], unit="ms") < pd.Timestamp("2023-10-01"):
            continue
        sym = p.stem
        fp = D / "hl" / "funding_new" / f"{sym}.csv"
        fr = pd.read_csv(fp)[["t", "rate"]].values if fp.exists() else np.zeros((0, 2))
        ev.append(mk_event("HL", sym, "crypto", df[["t", "o", "h", "l", "c"]].astype(float), fr))
    hl_names = {u_["name"] for u_ in json.loads((D / "hl" / "universe.json").read_text())}
    bn_bases = set(bn_universe()["base"])
    for p in sorted((D / "lighter" / "new").glob("*.json")):
        j = json.loads(p.read_text())
        if len(j["d1"]) < 20:
            continue
        df = pd.DataFrame(j["d1"], columns=["t", "o", "h", "l", "c", "v"])
        fr = np.array(j["fund"], dtype=float) if j["fund"] else np.zeros((0, 2))
        sym = j["symbol"]
        cat = "crypto" if (sym in hl_names or sym in bn_bases or "1000" + sym in bn_bases or sym in LT_CRYPTO_EXTRA) else "other"
        ev.append(mk_event("Lighter", sym, cat, df[["t", "o", "h", "l", "c"]], fr))
    return ev


def trade(e: dict, entry_day: int, hold: int, filt: str, fee: float, slip: float, hedge: dict | None = None):
    """Short at open of day `entry_day`, cover at open of day entry_day+hold. Returns net return fraction or None."""
    a, b = entry_day, entry_day + hold
    if b >= len(e["O"]) or np.isnan(e["O"][a]) or np.isnan(e["O"][b]):
        return None
    if filt == "fund_hi":
        f0 = np.nanmean(e["F"][:a]) if np.any(~np.isnan(e["F"][:a])) else np.nan
        if np.isnan(f0) or f0 * 365 <= 0.25:
            return None
    entry, exit_ = e["O"][a], e["O"][b]
    gross = -(exit_ / entry - 1.0)
    fsum = np.nansum(e["F"][a:b])  # funding events in (open a, open b]; short receives positive funding
    fund = fsum if np.any(~np.isnan(e["F"][a:b])) else 0.0
    mae = np.nanmax(e["H"][a:b]) / entry - 1.0  # worst squeeze against the short
    cost = 2 * (fee + slip) * 1e-4
    net = gross + fund - cost
    if hedge is not None:
        h = hedge
        i0, i1 = e["day0"] + a * DAY, e["day0"] + b * DAY
        if i0 not in h["O"].index or i1 not in h["O"].index:
            return None
        rb = h["O"][i1] / h["O"][i0] - 1.0
        fb = float(h["F"].reindex(range(i0 + DAY, i1 + DAY, DAY)).fillna(0.0).sum())
        net += rb - fb - 2 * (fee + 1.0) * 1e-4  # long BTC: gains rb, pays funding fb
    return {"net": net, "gross": gross, "fund": fund, "mae": mae}


def btc_hedge():
    p = D / "binance" / "1d" / "BTCUSDT.csv"
    df = pd.read_csv(p)
    O = pd.Series(df["o"].values, index=df["t"].astype("int64").values)
    fr = pd.read_csv(D / "binance" / "funding" / "BTCUSDT.csv")
    bs = ((fr["t"].astype("int64") - 1) // DAY) * DAY
    F = fr["rate"].groupby(bs.values).sum()
    return {"O": O, "F": F}


def stats(rs: list[dict]) -> dict:
    if not rs:
        return {"n": 0}
    net = np.array([r["net"] for r in rs])
    mae = np.array([r["mae"] for r in rs])
    n = len(net)
    se = net.std(ddof=1) / math.sqrt(n) if n > 2 else np.nan
    return {"n": n, "mean_pct": 100 * net.mean(), "median_pct": 100 * float(np.median(net)), "win_pct": 100 * float((net > 0).mean()),
            "p10_pct": 100 * float(np.percentile(net, 10)), "t": float(net.mean() / se) if se and se > 0 else np.nan,
            "gross_pct": 100 * float(np.mean([r["gross"] for r in rs])), "fund_pct": 100 * float(np.mean([r["fund"] for r in rs])),
            "mae_gt30_pct": 100 * float((mae > 0.30).mean()), "mae_gt50_pct": 100 * float((mae > 0.50).mean()), "mean_mae_pct": 100 * float(mae.mean())}


def main():
    ev = load_events()
    hedge = btc_hedge()
    by = pd.Series([f"{e['venue']}/{e['cat']}" for e in ev]).value_counts()
    print("events:", dict(by))
    out = {"events": dict(by)}
    # --- descriptive: median path of cumulative return from the open of day 1 (after the first partial day)
    path = {}
    for key in ("Binance/crypto", "HL/crypto", "Lighter/crypto", "Lighter/other"):
        sel = [e for e in ev if f"{e['venue']}/{e['cat']}" == key]
        rows = {}
        for k in (3, 7, 14, 30):
            r = np.array([e["O"][1 + k] / e["O"][1] - 1.0 for e in sel if not np.isnan(e["O"][1]) and 1 + k < len(e["O"]) and not np.isnan(e["O"][1 + k])])
            if len(r):
                rows[k] = {"n": len(r), "mean_pct": 100 * r.mean(), "median_pct": 100 * float(np.median(r)), "down_pct": 100 * float((r < 0).mean())}
        fr = [np.nanmean(e["F"][:3]) * 365 for e in sel if np.any(~np.isnan(e["F"][:3]))]
        rows["funding_apr_days0_2_mean_pct"] = 100 * float(np.mean(fr)) if fr else None
        rows["funding_apr_days0_2_median_pct"] = 100 * float(np.median(fr)) if fr else None
        rows["share_funding_gt25apr_pct"] = 100 * float(np.mean(np.array(fr) > 0.25)) if fr else None
        path[key] = rows
    out["path_from_day1_open"] = path
    # --- trade menu
    variants = []
    for e_ in (1, 3):
        for n_ in (3, 7, 14):
            for flt in ("none", "fund_hi"):
                variants.append((e_, n_, flt, False))
    for e_ in (1, 3):
        for n_ in (3, 7, 14):
            variants.append((e_, n_, "none", True))
    count_trial("newlist", len(variants))
    scen = [(0.0, 10.0), (0.0, 30.0), (4.5, 10.0), (4.5, 30.0)]
    res = {}
    for vn in ("Binance/crypto", "HL/crypto", "Lighter/crypto", "Lighter/other", "ALL-crypto"):
        sel = [e for e in ev if (f"{e['venue']}/{e['cat']}" == vn) or (vn == "ALL-crypto" and e["cat"] == "crypto")]
        for (e_, n_, flt, hg) in variants:
            for fee, slip in scen:
                rs = []
                for e in sel:
                    r = trade(e, e_, n_, flt, fee, slip, hedge if hg else None)
                    if r:
                        r["date"] = e["date"]
                        rs.append(r)
                res[(vn, e_, n_, flt, hg, fee, slip)] = {"stats": stats(rs), "rs": rs}
    # --- out-of-sample: pooled crypto events, first half by date -> pick best (fee 4.5, slip 30), score second half
    allc = sorted([e for e in ev if e["cat"] == "crypto"], key=lambda e: e["date"])
    cut = allc[len(allc) // 2]["date"]
    oos = {}
    for fee, slip in scen:
        best, best_m = None, -1e9
        for (e_, n_, flt, hg) in variants:
            rs = [trade(e, e_, n_, flt, fee, slip, hedge if hg else None) for e in allc if e["date"] < cut]
            rs = [r for r in rs if r]
            if len(rs) >= 15:
                m = np.mean([r["net"] for r in rs])
                if m > best_m:
                    best, best_m = (e_, n_, flt, hg), m
        e_, n_, flt, hg = best
        te = [trade(e, e_, n_, flt, fee, slip, hedge if hg else None) for e in allc if e["date"] >= cut]
        te = [r for r in te if r]
        trn = [trade(e, e_, n_, flt, fee, slip, hedge if hg else None) for e in allc if e["date"] < cut]
        trn = [r for r in trn if r]
        oos[(fee, slip)] = {"pick": best, "cut": str(cut.date()), "train": stats(trn), "test": stats(te)}
    out["oos"] = oos
    # the unfiltered baseline, fixed in advance as the single canonical rule: short at day-1 open, 7 days; per-venue and per-half
    canon = {}
    for vn in ("Binance/crypto", "HL/crypto", "Lighter/crypto"):
        sel = sorted([e for e in ev if f"{e['venue']}/{e['cat']}" == vn], key=lambda e: e["date"])
        half = sel[len(sel) // 2]["date"]
        for fee, slip in scen:
            for lab, sub in (("all", sel), ("1st half", [e for e in sel if e["date"] < half]), ("2nd half", [e for e in sel if e["date"] >= half])):
                rs = [trade(e, 1, 7, "none", fee, slip) for e in sub]
                canon[(vn, fee, slip, lab)] = stats([r for r in rs if r])
    out["canon_short_d1_7d"] = canon
    out["res"] = {k: v["stats"] for k, v in res.items()}
    out["trials"] = dict(TRIALS)
    save_json("systematic-newlist.json", _j(out))
    show(out, res)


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


def show(out, res):
    print("\n=== median/mean path (short-side view: positive = price fell) from the day-1 open")
    for k, v in out["path_from_day1_open"].items():
        print(k, {a: (b if not isinstance(b, dict) else {x: round(y, 1) for x, y in b.items()}) for a, b in v.items()})
    print("\n=== canonical short d1 7d (unfiltered), by venue, scenario and half")
    for k, v in out["canon_short_d1_7d"].items():
        print(k, {a: round(b, 2) if isinstance(b, float) else b for a, b in v.items()})
    print("\n=== OOS pick")
    for k, v in out["oos"].items():
        print(k, v["pick"], "cut", v["cut"], "train", {a: round(b, 2) for a, b in v["train"].items()}, "TEST", {a: round(b, 2) for a, b in v["test"].items()})
    print("\n=== ALL-crypto, fee0/slip10 and fee4.5/slip30, all variants")
    for (vn, e_, n_, flt, hg, fee, slip), v in res.items():
        if vn == "ALL-crypto" and (fee, slip) in ((0.0, 10.0), (4.5, 30.0)):
            s = v["stats"]
            if s["n"]:
                print(vn, f"e{e_} N{n_} {flt} hedged={hg} fee{fee} slip{slip}", {a: round(b, 2) for a, b in s.items()})
    print("trials", TRIALS)


if __name__ == "__main__":
    main()
