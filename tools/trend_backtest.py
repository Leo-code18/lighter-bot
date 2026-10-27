"""Backtest of the lbot trend port (lbot/trend.py) on the research's own data, the parity check against the research
code, and the expected band the weekly paper report compares against.

    .venv\\Scripts\\python.exe tools\\trend_backtest.py               # tables + backtest-data/trend/expected-bands.json
    python tools\\trend_backtest.py --parity                         # needs pandas+numpy (global Python): port vs research

Data: research/data/candles (gitignored caches written by tools/research_systematic_data.py): Binance 1d and 1h (-> 4h)
klines + 8-hourly funding for BTC/ETH/SOL, Lighter 1d candles + hourly funding. Fee 0 (Lighter Standard), the research's
slippage estimates (BTC/ETH 1.0, SOL 1.5 bps), k = 1, long-flat menu, one sub-book per variant (= mean of the variants'
equity curves; the research's "menu average" averages their returns instead, which rebalances between variants daily:
both are printed).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot import trend as T  # noqa: E402

D = ROOT / "research" / "data" / "candles"
OUT = ROOT / "backtest-data" / "trend"
DAY = 86_400_000
H4 = DAY // 6
H1 = DAY // 24
OOS_START = "2022-01-01"
HORIZONS_W = list(range(1, 13))
NAN = float("nan")


def ms(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def day_of(t_ms: int) -> str:
    return datetime.fromtimestamp(t_ms / 1000, timezone.utc).strftime("%Y-%m-%d")


# ---- data (pure-Python versions of research_systematic_lib.load_ohlc / load_funding / bn_panel / resample_panel) ----------
def read_ohlc(path: Path) -> dict[int, tuple[float, float, float, float]]:
    out = {}
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            out[int(r["t"])] = (float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"]))
    return out


def read_funding(path: Path) -> list[tuple[int, float]]:
    if not path.exists():
        return []
    with open(path, newline="") as fh:
        return [(int(r["t"]), float(r["rate"])) for r in csv.DictReader(fh) if r["rate"] not in ("", None)]


def funding_per_bar(events: list[tuple[int, float]], bar_ms: int, index: list[int]) -> list[float]:
    """Sum of rates of events in (bar open, bar close]; NaN for bars with none (the simulator treats NaN as 0)."""
    acc: dict[int, float] = {}
    for t, r in events:
        b = ((t - 1) // bar_ms) * bar_ms
        acc[b] = acc.get(b, 0.0) + r
    return [acc.get(t, NAN) for t in index]


def resample(rows: dict[int, tuple], bar_ms: int) -> dict[int, tuple]:
    """1h -> 4h like pandas resample('4h'): bins aligned to midnight UTC, first/max/min/last of the non-missing rows."""
    out: dict[int, list] = {}
    for t in sorted(rows):
        b = (t // bar_ms) * bar_ms
        o, h, lo, c = rows[t]
        if b not in out:
            out[b] = [o, h, lo, c]
        else:
            x = out[b]
            x[1], x[2], x[3] = max(x[1], h), min(x[2], lo), c
    return {b: tuple(v) for b, v in out.items()}


def panel_from(rows_by_asset: dict[str, dict[int, tuple]], fund_by_asset: dict[str, list], bar_ms: int,
               full_grid: bool = False) -> tuple[list[int], dict, dict]:
    keys = sorted(set().union(*[set(r) for r in rows_by_asset.values()]))
    index = list(range(keys[0], keys[-1] + 1, bar_ms)) if full_grid else keys
    panel, fund = {}, {}
    for a, rows in rows_by_asset.items():
        cols = {"o": [], "h": [], "l": [], "c": []}
        for t in index:
            v = rows.get(t)
            for j, key in enumerate("ohlc"):
                cols[key].append(v[j] if v else NAN)
        panel[a] = cols
        fund[a] = funding_per_bar(fund_by_asset.get(a, []), bar_ms, index)
    return index, panel, fund


def binance_panel(kind: str):
    rows, fund = {}, {}
    for a in T.ASSETS:
        if kind == "1d":
            rows[a] = read_ohlc(D / "binance" / "1d" / f"{a}USDT.csv")
        else:
            rows[a] = resample(read_ohlc(D / "binance" / "1h" / f"{a}USDT.csv"), H4)
        fp = D / "binance" / "funding" / f"{a}USDT.csv"
        fund[a] = read_funding(fp if fp.exists() else D / "binance" / "funding_new" / f"{a}USDT.csv")
    return panel_from(rows, fund, DAY if kind == "1d" else H4, full_grid=(kind == "4h"))


def lighter_panel():
    rows = {a: read_ohlc(D / "lighter" / "1d" / f"{a}.csv") for a in T.ASSETS}
    fund = {a: read_funding(D / "lighter" / "funding" / f"{a}.csv") for a in T.ASSETS}
    return panel_from(rows, fund, DAY)


# ---- runs ----------------------------------------------------------------------------------------------------------------
def run_menu(menu: str, index, panel, fund, E0: float = 2000.0, slip: dict | None = None) -> dict:
    m = T.MENUS[menu]
    per = {}
    for kind, p in m["grid"]:
        W = T.weights(panel, kind, p, 1.0, m["bars_per_year"], m["span"])
        per[T.variant_name(kind, p)] = T.simulate(panel, W, 0.0, slip, E0=E0, funding=fund)
    n = len(per)
    book = [sum(r["equity"][i] for r in per.values()) / n for i in range(len(index))]
    rets = {v: T.bar_returns(r["equity"], E0) for v, r in per.items()}
    avg_ret = [sum(rets[v][i] for v in rets) / n for i in range(len(index))]
    traded = [sum(r["traded"][i] for r in per.values()) / n for i in range(len(index))]
    return {"index": index, "per": per, "book": book, "avg_ret": avg_ret, "traded": traded, "E0": E0}


def window(index: list[int], series: list[float], start: str | None, end: str | None = None):
    lo = ms(start) if start else -1
    hi = ms(end) if end else 1 << 62
    return [(t, v) for t, v in zip(index, series) if lo <= t < hi]


def daily_from_returns(pairs: list[tuple[int, float]]) -> list[tuple[str, float]]:
    out: dict[str, float] = {}
    for t, r in pairs:
        d = day_of(t)
        out[d] = out.get(d, 1.0) * (1.0 + r)
    return [(d, v - 1.0) for d, v in out.items()]


def metrics_from_returns(pairs: list[tuple[int, float]], E0: float = 2000.0) -> dict:
    """research_systematic_lib.metrics (no cost split): monthly mean / geometric, Sharpe (daily, 365), MDD on daily closes."""
    dr = daily_from_returns(pairs)
    if len(dr) < 30:
        return {"n_days": 0}
    months: dict[str, float] = {}
    for d, r in dr:
        months[d[:7]] = months.get(d[:7], 1.0) * (1.0 + r)
    mr = [v - 1.0 for v in months.values()]
    x = [r for _, r in dr]
    nd = len(x)
    mean = sum(x) / nd
    sd = math.sqrt(sum((v - mean) ** 2 for v in x) / (nd - 1))
    eq, e = [], 1.0
    for v in x:
        e *= 1.0 + v
        eq.append(e)
    tot = eq[-1]
    return {"n_days": nd, "first_day": dr[0][0], "last_day": dr[-1][0], "months": round(nd / 30.4, 1),
            "ret_month_mean_pct": 100 * sum(mr) / len(mr), "ret_month_geo_pct": 100 * (tot ** (30.4 / nd) - 1.0),
            "usd_month_on_2k": E0 * sum(mr) / len(mr), "sharpe": mean / sd * math.sqrt(365) if sd > 0 else NAN,
            "mdd_pct": 100 * T.max_drawdown(eq), "worst_month_pct": 100 * min(mr), "best_month_pct": 100 * max(mr),
            "total_ret_pct": 100 * (tot - 1.0)}


def daily_equity(index: list[int], equity: list[float], start: str | None) -> list[tuple[str, float]]:
    """Equity at each UTC day's last bar close (from `start`)."""
    out: dict[str, float] = {}
    lo = ms(start) if start else -1
    for t, e in zip(index, equity):
        if t >= lo:
            out[day_of(t)] = e
    return list(out.items())


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    if not s:
        return NAN
    k = (len(s) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return s[f] + (s[c] - s[f]) * (k - f)


def bands(deq: list[tuple[str, float]]) -> dict:
    """For each horizon of h weeks: percentiles of the return from a start day to h weeks later, and of the worst
    drawdown inside that window (from its own running peak, starting at the start day)."""
    e = [v for _, v in deq]
    out = {}
    for h in HORIZONS_W:
        n = 7 * h
        rets, dds = [], []
        for s in range(0, len(e) - n):
            seg = e[s:s + n + 1]
            rets.append(seg[-1] / seg[0] - 1.0)
            dds.append(T.max_drawdown(seg))
        if not rets:
            continue
        out[str(h)] = {"n": len(rets),
                       "ret_pct": {q: round(100 * pct(rets, q / 100), 3) for q in (5, 25, 50, 75, 95)},
                       "mdd_pct": {q: round(100 * pct(dds, q / 100), 3) for q in (5, 50, 95)}}
    return out


def summarize(tag: str, res: dict, start: str) -> dict:
    idx = res["index"]
    book_ret = T.bar_returns(res["book"], res["E0"])
    m_book = metrics_from_returns(window(idx, book_ret, start))
    m_avg = metrics_from_returns(window(idx, res["avg_ret"], start))
    per = {v: metrics_from_returns(window(idx, T.bar_returns(r["equity"], res["E0"]), start)) for v, r in res["per"].items()}
    deq = daily_equity(idx, res["book"], start)
    lo = ms(start)
    eq0 = [e for t, e in zip(idx, res["book"]) if t < lo]
    e_start = eq0[-1] if eq0 else res["E0"]
    traded = sum(tr for t, tr in zip(idx, res["traded"]) if t >= lo)
    months = max(m_book.get("n_days", 0) / 30.4, 1e-9)
    return {"tag": tag, "start": start, "book": m_book, "menu_avg_returns": m_avg, "per_variant": per,
            "turnover_x_per_month": traded / ((e_start + deq[-1][1]) / 2) / months if deq else NAN,
            "bands": bands(deq)}


def last24(res: dict) -> dict:
    end = res["index"][-1]
    start = day_of(end - 730 * DAY)
    return metrics_from_returns(window(res["index"], T.bar_returns(res["book"], res["E0"]), start))


# ---- parity against the pandas original -------------------------------------------------------------------------------------
def parity() -> int:
    import pandas as pd  # noqa: F401 - global Python only
    sys.path.insert(0, str(ROOT / "tools"))
    import research_systematic_lib as L
    import research_systematic_trend as R
    worst = 0.0
    rows = []
    for menu in ("1d", "4h"):
        m = T.MENUS[menu]
        if menu == "1d":
            P = L.bn_panel(list(T.ASSETS))
        else:
            P = L.resample_panel(L.bn_panel(list(T.ASSETS), kind="1h"), "4h")
        index, panel, fund = binance_panel(menu)
        for kind, p in m["grid"]:
            sg = R.raw_signal(P, kind, p)
            W = R.weights(P, sg, True, 1, m["bars_per_year"], m["span"])
            ref = L.simulate(P, W, 0.0, bars_per_year=m["bars_per_year"])["equity"]
            Wp = T.weights(panel, kind, p, 1.0, m["bars_per_year"], m["span"])
            mine = T.simulate(panel, Wp, 0.0, E0=2000.0, funding=fund)["equity"]
            ref_by_t = dict(zip(L.to_ms(ref.index).tolist(), ref.values.tolist()))
            common = [i for i, t in enumerate(index) if t in ref_by_t]
            diff = max(abs(mine[i] / ref_by_t[index[i]] - 1.0) if ref_by_t[index[i]] > 0 else abs(mine[i]) for i in common)
            Wr = W.reindex(pd.to_datetime(index, unit="ms")).fillna(0.0)  # every bar, every asset
            wdiff = max(abs(Wp[a][i] - float(Wr[a].iloc[i])) for a in T.ASSETS for i in common)
            worst = max(worst, diff)
            rows.append((menu, T.variant_name(kind, p), len(common), len(ref), diff, wdiff, mine[-1], float(ref.iloc[-1])))
    print("| menu | variant | bars compared | research bars | max rel. equity diff | max weight diff | port final $ | research final $ |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]:.2e} | {r[5]:.2e} | {r[6]:,.2f} | {r[7]:,.2f} |")
    ok = worst < 1e-6
    print(f"\nparity {'OK' if ok else 'FAILED'}: worst relative equity difference {worst:.2e}")
    return 0 if ok else 1


def f(x, n=2):
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{n}f}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parity", action="store_true")
    ap.add_argument("--out", default=str(OUT / "expected-bands.json"))
    a = ap.parse_args()
    if a.parity:
        return parity()
    res = {}
    for menu in ("1d", "4h"):
        idx, panel, fund = binance_panel(menu)
        r = run_menu(menu, idx, panel, fund)
        res[f"binance_{menu}"] = summarize(f"Binance {menu}", r, OOS_START)
        res[f"binance_{menu}"]["last24"] = last24(r)
    idx, panel, fund = lighter_panel()
    r = run_menu("1d", idx, panel, fund)
    lt_start = day_of(idx[0] + 250 * DAY)
    res["lighter_1d"] = summarize("Lighter 1d", r, lt_start)
    print("| data | window | months | net %/mo (mean) | geo %/mo | $/mo on $2k | Sharpe | MDD % | worst month % | "
          "menu-avg-of-returns %/mo | turnover x/mo |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for key, s in res.items():
        b, m = s["book"], s["menu_avg_returns"]
        print(f"| {s['tag']} | {b.get('first_day')} to {b.get('last_day')} | {b.get('months')} | {f(b.get('ret_month_mean_pct'))} | "
              f"{f(b.get('ret_month_geo_pct'))} | {f(b.get('usd_month_on_2k'), 0)} | {f(b.get('sharpe'))} | {f(b.get('mdd_pct'), 1)} | "
              f"{f(b.get('worst_month_pct'), 1)} | {f(m.get('ret_month_mean_pct'))} | {f(s['turnover_x_per_month'], 1)} |")
    for key in ("binance_1d", "binance_4h"):
        l24 = res[key]["last24"]
        print(f"{key} last 24 months: {f(l24.get('ret_month_mean_pct'))} %/mo, Sharpe {f(l24.get('sharpe'))}, MDD {f(l24.get('mdd_pct'), 1)} %")
    print("\nexpected band (Binance, from 2022-01): return over h weeks, 5/50/95th pct; worst drawdown inside, 50/95th (5% = worst)")
    print("| h weeks | 1d ret p5 | p50 | p95 | 1d MDD p50 | p5 | 4h ret p5 | p50 | p95 | 4h MDD p50 | p5 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for h in ("1", "2", "4", "8", "12"):
        b1, b4 = res["binance_1d"]["bands"][h], res["binance_4h"]["bands"][h]
        print(f"| {h} | {b1['ret_pct'][5]} | {b1['ret_pct'][50]} | {b1['ret_pct'][95]} | {b1['mdd_pct'][50]} | {b1['mdd_pct'][5]} | "
              f"{b4['ret_pct'][5]} | {b4['ret_pct'][50]} | {b4['ret_pct'][95]} | {b4['mdd_pct'][50]} | {b4['mdd_pct'][5]} |")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    slim = {k: {kk: vv for kk, vv in v.items() if kk != "per_variant"} | {"per_variant_ret_month_mean_pct":
            {n: round(m.get("ret_month_mean_pct", NAN), 3) for n, m in v["per_variant"].items()}} for k, v in res.items()}
    slim["_meta"] = {"made_by": "tools/trend_backtest.py", "fee_bps": 0.0, "slip_bps": T.RESEARCH_SLIP_BPS, "k": 1,
                     "E0": 2000.0, "oos_start": OOS_START, "horizons_weeks": HORIZONS_W,
                     "note": "book = one sub-book per long-flat variant (capital/N each); bands from daily book equity"}
    out.write_text(json.dumps(slim, indent=1, default=str))
    print("\nwrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
