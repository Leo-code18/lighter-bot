"""Orchestrates the walk-forward study: IS ranking -> coin selection -> engine grid on the out-of-sample window.

    python tools/research_funding_run.py persist                      # does the in-sample ranking predict out-of-sample carry?
    python tools/research_funding_run.py select --is-days 90          # IS-only selection of pair-coins per venue pair and rule
    python tools/research_funding_run.py grid --workers 8 --levs 3    # engine runs: IS (reference) and OOS (the honest number)

Walk-forward: the rule parameters and the coin universe are chosen on the first --is-days of the 180-day window only;
the last 90 days are then traded with those choices (OOS). Full-window numbers are labelled in-sample.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_analyze import pair_table, simulate_level  # noqa: E402
from research_funding_backtest import Cfg, load_maxlev, run  # noqa: E402
from research_funding_common import DATA  # noqa: E402
from research_funding_lib import load_grid, load_slippage, round_trip_cost, slip_bps  # noqa: E402

RES = DATA / "results"
RES.mkdir(parents=True, exist_ok=True)
TRADABLE = ["hl", "lighter", "dydx", "extended", "aster", "backpack", "pacifica", "grvt"]
# rule families: 'cost' = payback-horizon rule on cost; 'level' = low-churn structural-level rule (annualised spread threshold)
PARAMS = {
    "cost168": dict(mode="cost", w=168, href=720, k_in=1.0, k_out=0.25),
    "lvl168_20": dict(mode="level", w=168, T_apr=20.0, exit_frac=0.5),
    "lvl336_40": dict(mode="level", w=336, T_apr=40.0, exit_frac=0.5),
    "lvl336_80": dict(mode="level", w=336, T_apr=80.0, exit_frac=0.5),
}
_G: dict = {}


def _init(venues, coins, days):
    H, acc, pay, _ = load_grid(venues, days, coins=coins)
    _G.update(H=H, acc=acc, pay=pay, slip=load_slippage(), maxlev=load_maxlev())


def _task(spec):
    cfgd = dict(spec)
    i0, i1, label, tag = cfgd.pop("i0"), cfgd.pop("i1"), cfgd.pop("label"), cfgd.pop("tag")
    cfg = Cfg(**cfgd)
    cfg.i_start, cfg.i_end = i0, i1
    out, trades, _ = run(cfg, _G["H"], _G["acc"], _G["pay"], _G["slip"], _G["maxlev"])
    out["label"], out["tag"], out["i0"], out["i1"] = label, tag, i0, i1
    out["trade_list"] = [(t["c"], t["d"], t["e"], t["x"], round(t["N"], 0), round(t["funding"], 2), round(t["cost"], 2),
                          round(t["net"], 2), t["reason"]) for t in trades]
    return out


def pair_cost(a, b, c, slip, maker_wide=False, notional=2000.0, spread_min=6.0, extra_bps=2.0):
    """Round-trip cost fraction for the pair; with maker_wide the wider-spread venue is entered/exited with a post-only order."""
    mk = None
    if maker_wide and slip:
        sa = (slip.get((a, c)) or {}).get("spread") or 0.0
        sb = (slip.get((b, c)) or {}).get("spread") or 0.0
        w_, sp = (a, sa) if sa >= sb else (b, sb)
        mk = w_ if sp >= spread_min else None
    return round_trip_cost(a, b, c, slip if slip else None, notional, maker_a=(mk == a), maker_b=(mk == b)) + extra_bps / 1e4


def _rank(x):
    return np.argsort(np.argsort(x)).astype(float)


def _multi(acc):
    by: dict[str, list[str]] = {}
    for (v, c) in acc:
        by.setdefault(c, []).append(v)
    return {c: vs for c, vs in by.items() if len(vs) >= 2}


def cmd_persist(a) -> None:
    """Does the in-sample ranking of pair-coins predict out-of-sample net carry? (rank correlation + top-N hit rate)"""
    H, acc, pay, _ = load_grid(TRADABLE, a.days)
    slip = load_slippage()
    multi = _multi(acc)
    N = len(H)
    cut = a.is_days * 24
    res = {}
    for pname in ("cost168",):
        p = PARAMS[pname]
        r_is = {(r["coin"], r["a"], r["b"]): r for r in pair_table(H, acc, pay, slip, multi, 0, cut, a.min_days, p["k_in"], p["k_out"], p["w"], p["href"])}
        r_oos = {(r["coin"], r["a"], r["b"]): r for r in pair_table(H, acc, pay, slip, multi, cut, N, a.min_days, p["k_in"], p["k_out"], p["w"], p["href"])}
        keys = sorted(set(r_is) & set(r_oos))
        x = np.array([float(r_is[k]["net_pct_per_month"]) for k in keys])
        y = np.array([float(r_oos[k]["net_pct_per_month"]) for k in keys])
        line = dict(rule=pname, n_pairs=len(keys), spearman=round(float(np.corrcoef(_rank(x), _rank(y))[0, 1]), 3))
        order = np.argsort(-x)
        for top in (20, 50, 100):
            idx = order[:top]
            line[f"top{top}_IS"] = round(float(x[idx].mean()), 2)
            line[f"top{top}_OOS"] = round(float(y[idx].mean()), 2)
            line[f"top{top}_OOS_pos"] = round(float((y[idx] > 0).mean()), 2)
        sx = np.array([float(r_is[k]["mean_spread_apr_pct"]) for k in keys])
        sy = np.array([float(r_oos[k]["mean_spread_apr_pct"]) for k in keys])
        for thr in (20, 40, 80):
            big = np.abs(sx) > thr
            line[f"sign_persist_|IS|>{thr}"] = round(float((np.sign(sx[big]) == np.sign(sy[big])).mean()), 2) if big.any() else None
            line[f"n_|IS|>{thr}"] = int(big.sum())
            line[f"OOS_mean_spread_in_IS_direction_|IS|>{thr}"] = round(float(np.mean(np.sign(sx[big]) * sy[big])), 1) if big.any() else None
        res[pname] = line
        print(json.dumps(line), flush=True)
    # level rules: IS-selected (net>0.2%/mo) pair-coins, traded OOS (no engine: spread-only, costs from books)
    slipd = slip
    lvl = {}
    for pname, p in PARAMS.items():
        if p["mode"] != "level":
            continue
        rows = []
        for c, vs in multi.items():
            for a_, b_ in itertools.combinations(sorted(vs), 2):
                s = acc[(a_, c)] - acc[(b_, c)]
                if np.isfinite(s).sum() < 24 * a.min_days:
                    continue
                cost = round_trip_cost(a_, b_, c, slipd if slipd else None, 2000.0) + 0.0002
                pn = np.nan_to_num(pay[(a_, c)]) - np.nan_to_num(pay[(b_, c)])
                out = []
                for lo, hi in ((0, cut), (cut, N)):
                    tr = simulate_level(s[lo:hi], pn[lo:hi], cost, p["w"], p["T_apr"], p["exit_frac"])
                    months = (hi - lo) / 24 / 30.4
                    out.append((sum(t[4] for t in tr) * 100 / months, sum(t[1] - t[0] for t in tr) / (hi - lo), len(tr)))
                rows.append((c, a_, b_, out[0], out[1]))
        sel = [r for r in rows if r[3][0] > 0.2]
        oos = np.array([r[4][0] for r in sel])
        lvl[pname] = dict(n_all=len(rows), n_sel=len(sel), IS_mean=round(float(np.mean([r[3][0] for r in sel])), 2) if sel else None,
                          OOS_mean=round(float(oos.mean()), 2) if len(oos) else None, OOS_pos_share=round(float((oos > 0).mean()), 2) if len(oos) else None,
                          OOS_active_share=round(float(np.mean([r[4][2] > 0 for r in sel])), 2) if sel else None,
                          OOS_mean_when_active=round(float(np.mean([r[4][0] for r in sel if r[4][2] > 0])), 2) if any(r[4][2] > 0 for r in sel) else None,
                          OOS_time_in_mkt=round(float(np.mean([r[4][1] for r in sel])), 3) if sel else None,
                          all_pairs_OOS_mean=round(float(np.mean([r[4][0] for r in rows])), 2))
        print(pname, json.dumps(lvl[pname]), flush=True)
    res["level"] = lvl
    json.dump(res, open(RES / "persistence.json", "w"), indent=1)


def cmd_rank(a) -> None:
    """Task 2: per pair-coin spread statistics and a coin ranking (IS and OOS shown side by side)."""
    H, acc, pay, _ = load_grid(TRADABLE, a.days)
    slip = load_slippage()
    multi = _multi(acc)
    N = len(H)
    cut = a.is_days * 24
    rows_full = {(r["coin"], r["a"], r["b"]): r for r in pair_table(H, acc, pay, slip, multi, 0, N, a.min_days, 1.0, 0.25, 168, 720)}
    out = []
    p = PARAMS[a.rule]
    for (c, a_, b_), r in rows_full.items():
        s = acc[(a_, c)] - acc[(b_, c)]
        pn = np.nan_to_num(pay[(a_, c)]) - np.nan_to_num(pay[(b_, c)])
        meas = bool(slip and slip_bps(slip, a_, c, 1500.0) is not None and slip_bps(slip, b_, c, 1500.0) is not None)
        res = {}
        for mw in (False, True):
            cost = pair_cost(a_, b_, c, slip, mw)
            for nm, (lo, hi) in (("IS", (0, cut)), ("OOS", (cut, N)), ("FULL", (0, N))):
                tr = simulate_level(s[lo:hi], pn[lo:hi], cost, p["w"], p["T_apr"], p["exit_frac"])
                months = (hi - lo) / 24 / 30.4
                res[(mw, nm)] = (sum(t[4] for t in tr) * 100 / months, sum(t[1] - t[0] for t in tr) / (hi - lo), len(tr))
        # capacity: largest notional (500..5000) with one-way slippage <= 5 bps on BOTH venues
        cap, cap15 = 0, 0
        for n_ in (500, 1000, 2000, 3000, 5000):
            x, y = slip_bps(slip, a_, c, n_), slip_bps(slip, b_, c, n_)
            if x is not None and y is not None and x <= 5 and y <= 5:
                cap = n_
            if x is not None and y is not None and x <= 15 and y <= 15:
                cap15 = n_
        sa = (slip.get((a_, c)) or {}).get("spread")
        sb = (slip.get((b_, c)) or {}).get("spread")
        out.append(dict(coin=c, a=a_, b=b_, measured=meas, valid_days=r["valid_days"], mean_spread_apr=r["mean_spread_apr_pct"],
                        abs_mean_spread_apr=r["abs_mean_spread_apr_pct"], cost_taker_bps=round(pair_cost(a_, b_, c, slip, False) * 1e4, 1),
                        cost_makerwide_bps=round(pair_cost(a_, b_, c, slip, True) * 1e4, 1), spread_a_bps=sa, spread_b_bps=sb,
                        capacity_usd_5bps=cap, capacity_usd_15bps=cap15, slip1k_a=slip_bps(slip, a_, c, 1000.0), slip1k_b=slip_bps(slip, b_, c, 1000.0), halflife_h=r["halflife_h"], pct_hours_beats_cost_168h=r["pct_hours_beats_cost_168h"],
                        median_run_h=r["median_run_h"], max_run_h=r["max_run_h"], persist_72h=r["persist_72h"],
                        **{f"{a.rule}_{'mw' if mw else 'tk'}_{nm}_pm": round(v[0], 3) for (mw, nm), v in res.items()},
                        **{f"{a.rule}_{'mw' if mw else 'tk'}_{nm}_tim": round(v[1], 3) for (mw, nm), v in res.items()}))
    path = RES / "pair_coin_ranking.csv"
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    print(len(out), "pair-coin rows ->", path)


def cmd_select(a) -> None:
    H, acc, pay, _ = load_grid(TRADABLE, a.days)
    slip = load_slippage()
    multi = _multi(acc)
    cut = a.is_days * 24
    sel: dict = {}
    union = set()
    for pname, p in PARAMS.items():
        per_pair: dict[str, dict[str, float]] = {}
        for c, vs in multi.items():
            for a_, b_ in itertools.combinations(sorted(vs), 2):
                if slip and (slip_bps(slip, a_, c, 1500.0) is None or slip_bps(slip, b_, c, 1500.0) is None):
                    continue  # no measured book (or too thin at $1.5k) on one side: not tradeable at this size
                s = acc[(a_, c)][:cut] - acc[(b_, c)][:cut]
                if np.isfinite(s).sum() < 24 * a.min_days:
                    continue
                cost = pair_cost(a_, b_, c, slip, a.maker_wide)
                pn = np.nan_to_num(pay[(a_, c)][:cut]) - np.nan_to_num(pay[(b_, c)][:cut])
                if p["mode"] == "level":
                    tr = simulate_level(s, pn, cost, p["w"], p["T_apr"], p["exit_frac"])
                    months = cut / 24 / 30.4
                    net = sum(t[4] for t in tr) * 100 / months
                else:
                    rows = pair_table(H, {(a_, c): acc[(a_, c)], (b_, c): acc[(b_, c)]}, {(a_, c): pay[(a_, c)], (b_, c): pay[(b_, c)]},
                                      slip, {c: [a_, b_]}, 0, cut, a.min_days, p["k_in"], p["k_out"], p["w"], p["href"])
                    net = float(rows[0]["net_pct_per_month"]) if rows else -9
                per_pair.setdefault(f"{a_}+{b_}", {})[c] = net
        sel[pname] = {pk: [c for c, v in sorted(d.items(), key=lambda t: -t[1]) if v > a.min_net][: a.top] for pk, d in per_pair.items()}
        for lst in sel[pname].values():
            union.update(lst)
        print(pname, "pairs with a selection:", sum(1 for v in sel[pname].values() if v), "coins:", len({c for v in sel[pname].values() for c in v}), flush=True)
    json.dump(sel, open(RES / a.sel_file, "w"))
    have_book = {c for (_v, c) in slip}
    have_price = {p.stem[:-3] for p in (DATA / "prices").glob("*_1m.npz")}
    print(f"{len(union)} coins selected on IS only; missing books {len(union - have_book)}; missing prices {len(union - have_price)}")
    json.dump(sorted(union - have_price), open(RES / "need_prices.json", "w"))
    json.dump(sorted(union - have_book), open(RES / "need_books.json", "w"))
    json.dump(sorted(union), open(RES / "selected_union.json", "w"))


def cmd_grid(a) -> None:
    sel = json.load(open(RES / a.sel_file))
    levs = [float(x) for x in a.levs.split(",")]
    only = {tuple(sorted(p.split(","))) for p in a.pairs.split(";")} if a.pairs else None
    names = [n for n in PARAMS if (not a.rules or n in a.rules.split(","))]
    have_price = {p.stem[:-3] for p in (DATA / "prices").glob("*_1m.npz")}
    specs, venues, coins_all = [], set(), set()
    N = a.days * 24 + 1
    is_end = a.is_days * 24
    for pname in names:
        for pk, coins in sel[pname].items():
            pv = tuple(pk.split("+"))
            if only and tuple(sorted(pv)) not in only:
                continue
            coins = tuple(c for c in coins if c in have_price)
            if not coins:
                continue
            venues.update(pv)
            coins_all.update(coins)
            for lev in levs:
                base = dict(venues=pv, coins=coins, lev=lev, xfer_delay_min=a.delay, xfer_fee=a.fee, extra_bps_rt=a.extra,
                            slip_mult=a.slip_mult, maker_wide=a.maker_wide, policy=a.policy, max_pos=a.max_pos, name=f"{pk}:{pname}", tag=f"lev{lev:g}|d{a.delay}|f{a.fee:g}|x{a.extra:g}|s{a.slip_mult:g}|mw{int(a.maker_wide)}", **PARAMS[pname])
                base.pop("k_in", None) if PARAMS[pname]["mode"] == "level" else None
                specs.append({**base, "i0": is_end, "i1": N - 2, "label": f"OOS|{pname}"})
                if a.is_too:
                    specs.append({**base, "i0": 24, "i1": is_end, "label": f"IS|{pname}"})
    print(len(specs), "engine runs", flush=True)
    outs = []
    with ProcessPoolExecutor(max_workers=a.workers, initializer=_init, initargs=(sorted(venues), coins_all, a.days)) as ex:
        for i, r in enumerate(ex.map(_task, specs, chunksize=1)):
            outs.append(r)
            if i % 10 == 0:
                print(i, r["name"], r["label"], r["ret_pct_per_month"], flush=True)
    path = RES / a.out
    keys = [k for k in outs[0] if k != "trade_list"]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(outs)
    json.dump({f"{o['name']}|{o['label']}|{o['tag']}": o["trade_list"] for o in outs}, open(RES / (a.out + ".trades.json"), "w"))
    print("saved", path)


def cmd_sens(a) -> None:
    """One-factor-at-a-time sensitivities for chosen (pair, rule) combos on the OOS window (and IS if --is-too)."""
    sel_t = json.load(open(RES / "is_selected_coins.json"))
    sel_m = json.load(open(RES / "is_selected_coins_mw.json"))
    have_price = {p.stem[:-3] for p in (DATA / "prices").glob("*_1m.npz")}
    N = a.days * 24 + 1
    is_end = a.is_days * 24
    base = dict(lev=3.0, xfer_delay_min=45, xfer_fee=1.0, extra_bps_rt=2.0, slip_mult=1.0, policy="transfer", max_pos=3, max_pos_usd=1500.0)
    variants = [("base", {}), ("lev2", dict(lev=2.0)), ("lev5", dict(lev=5.0)), ("lev10", dict(lev=10.0)),
                ("delay15", dict(xfer_delay_min=15)), ("delay180", dict(xfer_delay_min=180)), ("delay720", dict(xfer_delay_min=720)),
                ("xfer_fee0.5", dict(xfer_fee=0.5)), ("xfer_fee5", dict(xfer_fee=5.0)),
                ("extra0", dict(extra_bps_rt=0.0)), ("extra6", dict(extra_bps_rt=6.0)), ("extra15", dict(extra_bps_rt=15.0)),
                ("slip0.5x", dict(slip_mult=0.5)), ("slip2x", dict(slip_mult=2.0)), ("slip4x", dict(slip_mult=4.0)),
                ("close_policy", dict(policy="close")), ("max_pos1", dict(max_pos=1)), ("max_pos5", dict(max_pos=5)),
                ("size750", dict(max_pos_usd=750.0)), ("size3000", dict(max_pos_usd=3000.0))]
    specs, venues, coins_all = [], set(), set()
    for pr in a.pair_rules.split(";"):
        pk, rule = pr.split(":")
        for mw in (0, 1):
            sel = (sel_m if mw else sel_t)[rule].get(pk, [])
            coins = tuple(c for c in sel if c in have_price)
            if not coins:
                continue
            pv = tuple(pk.split("+"))
            venues.update(pv)
            coins_all.update(coins)
            for vn, vd in variants:
                cfgd = dict(venues=pv, coins=coins, maker_wide=bool(mw), name=f"{pk}:{rule}", tag=f"{vn}|mw{mw}", **{**base, **vd}, **PARAMS[rule])
                specs.append({**cfgd, "i0": is_end, "i1": N - 2, "label": f"OOS|{rule}"})
                if a.is_too:
                    specs.append({**cfgd, "i0": 24, "i1": is_end, "label": f"IS|{rule}"})
    print(len(specs), "sensitivity runs", flush=True)
    outs = []
    with ProcessPoolExecutor(max_workers=a.workers, initializer=_init, initargs=(sorted(venues), coins_all, a.days)) as ex:
        for i, r in enumerate(ex.map(_task, specs, chunksize=1)):
            outs.append(r)
    path = RES / a.out
    keys = [k for k in outs[0] if k != "trade_list"]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(outs)
    json.dump({f"{o['name']}|{o['label']}|{o['tag']}": o["trade_list"] for o in outs}, open(RES / (a.out + ".trades.json"), "w"))
    print("saved", path)


def cmd_pool(a) -> None:
    """Capital pooled over 3+ venues (equal split): every pair inside the pool is a candidate each hour; transfers go between any two."""
    have_price = {p.stem[:-3] for p in (DATA / "prices").glob("*_1m.npz")}
    N = a.days * 24 + 1
    is_end = a.is_days * 24
    specs, coins_all, venues = [], set(), set()
    for pool in a.pools.split(";"):
        pv = tuple(sorted(pool.split(",")))
        venues.update(pv)
        for mw in (0, 1):
            sel = json.load(open(RES / ("is_selected_coins_mw.json" if mw else "is_selected_coins.json")))
            for rule in names_of(a):
                coins = []
                for x, y in itertools.combinations(pv, 2):
                    coins += sel[rule].get(f"{x}+{y}", [])
                coins = tuple(dict.fromkeys(c for c in coins if c in have_price))
                if not coins:
                    continue
                coins_all.update(coins)
                for lab, (i0, i1) in (("OOS", (is_end, N - 2)), ("IS", (24, is_end))):
                    specs.append(dict(venues=pv, coins=coins, equity0=2000.0 / len(pv), lev=a.lev, maker_wide=bool(mw), xfer_delay_min=a.delay, xfer_fee=a.fee,
                                      extra_bps_rt=a.extra, max_pos=a.max_pos, name=f"POOL[{'+'.join(pv)}]:{rule}", tag=f"mw{mw}", i0=i0, i1=i1,
                                      label=f"{lab}|{rule}", **PARAMS[rule]))
    outs = []
    with ProcessPoolExecutor(max_workers=a.workers, initializer=_init, initargs=(sorted(venues), coins_all, a.days)) as ex:
        for r in ex.map(_task, specs, chunksize=1):
            outs.append(r)
    path = RES / a.out
    keys = [k for k in outs[0] if k != "trade_list"]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(outs)
    print("saved", path)


def names_of(a):
    return [n for n in PARAMS if (not a.rules or n in a.rules.split(","))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["persist", "select", "grid", "rank", "sens", "pool"])
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--is-days", type=int, default=90)
    ap.add_argument("--min-days", type=int, default=21)
    ap.add_argument("--min-net", type=float, default=0.2)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--levs", default="3")
    ap.add_argument("--pairs", default="")
    ap.add_argument("--rules", default="")
    ap.add_argument("--out", default="grid.csv")
    ap.add_argument("--is-too", action="store_true")
    ap.add_argument("--delay", type=int, default=45)
    ap.add_argument("--fee", type=float, default=1.0)
    ap.add_argument("--extra", type=float, default=2.0)
    ap.add_argument("--slip-mult", type=float, default=1.0)
    ap.add_argument("--policy", default="transfer")
    ap.add_argument("--max-pos", type=int, default=3)
    ap.add_argument("--rule", default="lvl168_20")
    ap.add_argument("--pair-rules", default="")
    ap.add_argument("--pools", default="dydx,hl,lighter")
    ap.add_argument("--lev", type=float, default=3.0)
    ap.add_argument("--maker-wide", action="store_true")
    ap.add_argument("--sel-file", default="is_selected_coins.json")
    a = ap.parse_args()
    {"persist": cmd_persist, "select": cmd_select, "grid": cmd_grid, "rank": cmd_rank, "sens": cmd_sens, "pool": cmd_pool}[a.mode](a)


if __name__ == "__main__":
    main()
