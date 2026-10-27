"""Turn the study / replay / journal JSON into the markdown tables of research/orderflow-report.md.

  .venv\\Scripts\\python.exe tools\\orderflow_report.py --study s.json --mm mmA.json mmB.json --journal j.json --out tables.md

Only formatting and the honest-selection step live here; every number comes from the JSON files.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orderflow_stats as S  # noqa: E402

SYMS = ("BTC", "ETH", "SOL", "LIT")
HORIZ = ("0.5", "1.0", "5.0", "30.0", "60.0")
KEY_SIGNALS = (
    ("rh_imb1", "top-of-book imbalance (Lighter)"), ("rh_imb5", "5-level imbalance"),
    ("rh_imb25", "25-level imbalance"), ("rh_micro", "microprice - mid"),
    ("rh_tfi5", "trade-flow imbalance 5 s"), ("rh_tfi30", "trade-flow imbalance 30 s"),
    ("rh_cvd5", "CVD 5 s"), ("rh_cvd30", "CVD 30 s"), ("rh_mret1.0", "own 1 s momentum"),
    ("bn_imb1", "Binance top imbalance"), ("bn_micro", "Binance microprice - mid"),
    ("bn_tfi5", "Binance flow imbalance 5 s"), ("bn_ret0.3", "Binance 0.3 s return"),
    ("bn_ret1.0", "Binance 1 s return"), ("bn_prem", "Binance premium (basis-adjusted)"),
    ("tx_ret5.0_aligned", "TxFlow 5 s return (server time)"), ("tx_prem_aligned", "TxFlow premium (server time)"),
    ("tx_prem_causal", "TxFlow premium (as polled)"),
)


def f(x, d=2, plus=False):
    if x is None or (isinstance(x, float) and x != x):
        return "n/a"
    return f"{x:+.{d}f}" if plus else f"{x:.{d}f}"


def sig_flag(c):
    if not c or c["lo"] != c["lo"]:
        return ""
    return "*" if (c["lo"] > 0 or c["hi"] < 0) else ""


def table_coverage(st):
    out = ["| market | valid samples | spread med / p90 (bps) | touch size med / p10 (USD) |", "|---|---|---|---|"]
    for sym in SYMS:
        c = st["coverage"].get(sym)
        if c:
            out.append(f"| RH {sym} | {c['valid_samples']:,} | {f(c['spread_med'])} / {f(c['spread_p90'])} | "
                       f"{c['touch_usd_med']:,.0f} / {c['touch_usd_p10']:,.0f} |")
    for sym in ("BTC", "ETH", "SOL"):
        c = st["coverage"].get("TX:" + sym)
        if c:
            out.append(f"| TxFlow {sym} | {c['polls']:,} polls | {f(c['spread_med'], 3)} / {f(c['spread_p90'], 3)} | n/a |")
    return "\n".join(out)


def table_ic(st, h):
    out = [f"| signal | " + " | ".join(SYMS) + " |", "|---|" + "---|" * len(SYMS)]
    for key, label in KEY_SIGNALS:
        cells = []
        any_ = False
        for sym in SYMS:
            c = st["ic"].get(sym, {}).get(key, {}).get(h)
            if c:
                any_ = True
                cells.append(f"{c['ic']:+.3f}{sig_flag(c)} / {c['hit']:.2f}")
            else:
                cells.append("-")
        if any_:
            out.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def table_resid(st, h="1.0"):
    """IC of own-venue order-flow signals against the forward return left after the Binance lead is regressed out."""
    out = [f"| signal | " + " | ".join(SYMS) + " |", "|---|" + "---|" * len(SYMS)]
    names = ("rh_imb1", "rh_imb5", "rh_imb25", "rh_micro", "rh_tfi5", "rh_tfi30", "rh_cvd30", "rh_mret1.0")
    for key in names:
        cells = []
        for sym in SYMS:
            c = st.get("ic_resid", {}).get(sym, {}).get(key, {}).get(h)
            cells.append(f"{c['ic']:+.3f}{sig_flag(c)}" if c else "-")
        out.append(f"| {key} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def table_edge(st, sigs, hs=("1.0", "5.0", "30.0")):
    """Half of (top decile - bottom decile) forward return, in bps: what a long/short on that signal earns per
    trade BEFORE any cost, next to the cost a taker pays."""
    out = ["| signal | market | " + " | ".join(f"{h} s" for h in hs) + " | median spread (bps) |",
           "|---|---|" + "---|" * len(hs) + "---|"]
    for key in sigs:
        for sym in SYMS:
            row = st["ic"].get(sym, {}).get(key)
            if not row:
                continue
            cells = [f(row.get(h, {}).get("decile_edge_bps"), 2) for h in hs]
            out.append(f"| {key} | {sym} | " + " | ".join(cells) + f" | {f(st['coverage'][sym]['spread_med'])} |")
    return "\n".join(out)


def table_leadlag(st):
    out = ["| market | pair | peak lag (s) | corr at peak | corr at lag 0 |", "|---|---|---|---|---|"]
    for sym in SYMS:
        ll = st["leadlag"].get(sym, {})
        for key, label in (("bn_leads_rh_100ms", "Binance -> Lighter, 100 ms returns"),
                           ("tx_aligned_leads_rh_1s", "TxFlow -> Lighter, 1 s (server time)"),
                           ("tx_causal_leads_rh_1s", "TxFlow -> Lighter, 1 s (as polled)")):
            d = ll.get(key)
            if not d:
                continue
            pts = {float(k): v for k, v in d.items() if v == v}
            if not pts:
                continue
            k = max(pts, key=lambda x: pts[x])
            out.append(f"| {sym} | {label} | {k:+.1f} | {pts[k]:.2f} | {f(pts.get(0.0))} |")
    return "\n".join(out)


def oos_select(cells, min_n=30):
    """Pick the best config on one fold, report it on the other (and vice versa). cells: taker_rh table."""
    res = []
    for sel, rep in (("A", "B"), ("B", "A")):
        cand = [c for c in cells if c.get(sel, {}).get("n", 0) >= min_n and c.get(rep, {}).get("n", 0) >= min_n]
        if not cand:
            continue
        best = max(cand, key=lambda c: c[sel]["net_bps"])
        res.append({"selected_on": sel, "signal": best["signal"], "hold_s": best["hold_s"], "top_pct": best["top_pct"],
                    "sign": best["sign"], "train_net": best[sel]["net_bps"], "train_n": best[sel]["n"],
                    "test": best[rep]})
    return res


def table_taker(st):
    out = ["| market | configs tried | share with test net > 0 | median test net (bps) | best config chosen on one half -> other half (net bps, 95% CI, n) |",
           "|---|---|---|---|---|"]
    for sym in SYMS:
        cells = st["taker_rh"].get(sym)
        if not cells:
            continue
        vals = [c[t]["net_bps"] for c in cells for t in ("A", "B") if c.get(t, {}).get("n", 0) >= 30]
        sel = oos_select(cells)
        txt = "; ".join(f"`{s['signal']}` hold {s['hold_s']:g}s top{s['top_pct']:g}% sign{s['sign']:+d}: "
                        f"{f(s['test']['net_bps'], 2, True)} [{f(s['test']['lo'], 2)}, {f(s['test']['hi'], 2)}] n={s['test']['n']}"
                        for s in sel) or "n/a"
        pos = sum(1 for v in vals if v > 0) / len(vals) if vals else float("nan")
        med = sorted(vals)[len(vals) // 2] if vals else float("nan")
        out.append(f"| {sym} | {len(vals)} | {pos:.0%} | {f(med, 2, True)} | {txt} |")
    return "\n".join(out)


def table_taker_tx(st):
    out = ["| market | configs | best net (bps/trade) | its gross move (bps) | hurdle (2 x 4.5 + spread) |", "|---|---|---|---|---|"]
    for sym, cells in st.get("taker_tx", {}).items():
        ok = [c for c in cells if c.get("n", 0) >= 20]
        if not ok:
            continue
        b = max(ok, key=lambda c: c["net_bps"])
        out.append(f"| {sym} | {len(ok)} | {f(b['net_bps'], 2, True)} (`{b['signal']}`, hold {b['hold_s']:g}s, top{b['top_pct']:g}%, n={b['n']}) | "
                   f"{f(b['gross_mid_bps'], 2, True) if 'gross_mid_bps' in b else ''} | 9.0+ |")
    return "\n".join(out)


def merge_mm(files):
    """Sum runs over disjoint folds/processes into one record per variant."""
    out = {}
    hours = 0.0
    for fpath in files:
        r = json.loads(Path(fpath).read_text())
        hours += r["hours"]
        for name, v in r["variants"].items():
            m = out.setdefault(name, {"fills": 0, "volume_usd": 0.0, "pnl_usd": 0.0, "edge_w": 0.0, "mo_sum": {},
                                      "mo_n": {}, "inc": {}, "mo_blocks": {"1": {}, "5": {}, "30": {}},
                                      "pulls": {"slow": 0, "fast": 0, "flow": 0}, "sent": {"place": 0, "modify": 0, "cancel": 0},
                                      "by_market": {}})
            m["fills"] += v["fills"]
            m["volume_usd"] += v["volume_usd"]
            m["pnl_usd"] += v["pnl_usd"]
            if v["edge_bps"] is not None:
                m["edge_w"] += v["edge_bps"] * v["fills"]
            for h, x in v["mo"].items():
                n = v["mo_n"][h]
                if x is not None:
                    m["mo_sum"][h] = m["mo_sum"].get(h, 0.0) + x * n
                    m["mo_n"][h] = m["mo_n"].get(h, 0) + n
            for k, d in v["eq_inc"]:
                m["inc"][k] = m["inc"].get(k, 0.0) + d
            for h, rows in v["mo_blocks"].items():
                for k, n, sm in rows:
                    b = m["mo_blocks"][h].setdefault(k, [0, 0.0])
                    b[0] += n
                    b[1] += sm
            for k in m["pulls"]:
                m["pulls"][k] += v["pulls"][k]
            for k in m["sent"]:
                m["sent"][k] += v["sent"][k]
            for s, d in v.get("by_market", {}).items():
                x = m["by_market"].setdefault(s, {"fills": 0, "volume_usd": 0.0})
                x["fills"] += d["fills"]
                x["volume_usd"] += d["volume_usd"]
    return out, hours


def boot_diff(a, b, reps=2000, seed=3, alpha=0.05):
    """Mean of per-block (a - b) with a bootstrap CI over blocks; a, b: {block: value}."""
    ks = sorted(set(a) & set(b))
    d = [a[k] - b[k] for k in ks]
    if len(d) < 6:
        return float("nan"), float("nan"), float("nan"), len(d)
    rng = random.Random(seed)
    est = []
    for _ in range(reps):
        est.append(sum(d[rng.randrange(len(d))] for _ in range(len(d))) / len(d))
    est.sort()
    return sum(d) / len(d), est[int(alpha / 2 * reps)], est[int((1 - alpha / 2) * reps) - 1], len(d)


def table_mm(files):
    m, hours = merge_mm(files)
    out = [f"Replay hours scored: {hours:.2f}.", "",
           "| variant | fills | volume ($/day) | P&L ($/day) | P&L per $1M | mark-out 1 s | 5 s | 30 s (bps) | Δ P&L vs base ($/day) [95% CI] | Δ 5 s mark-out [95% CI] |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for name, v in m.items():
        base = name.split("+")[0]
        day = hours / 24.0
        mo = {h: (v["mo_sum"].get(h, 0) / v["mo_n"][h] if v["mo_n"].get(h) else float("nan")) for h in ("1", "5", "30")}
        cells = ["", ""]
        if name != base and base in m:
            d, lo, hi, n = boot_diff(v["inc"], m[base]["inc"])
            cells[0] = f"{d * 6 * 24 * 1:+.2f} [{lo * 6 * 24:+.2f}, {hi * 6 * 24:+.2f}]" if d == d else "n/a"
            # mark-out difference: block means weighted by n, bootstrap over blocks
            a = {k: (b[1] / b[0]) for k, b in v["mo_blocks"]["5"].items() if b[0]}
            c = {k: (b[1] / b[0]) for k, b in m[base]["mo_blocks"]["5"].items() if b[0]}
            d2, lo2, hi2, n2 = boot_diff(a, c)
            cells[1] = f"{d2:+.2f} [{lo2:+.2f}, {hi2:+.2f}]" if d2 == d2 else "n/a"
        pnl_day = v["pnl_usd"] / day if day else float("nan")
        pm = v["pnl_usd"] / v["volume_usd"] * 1e6 if v["volume_usd"] else float("nan")
        out.append(f"| {name} | {v['fills']} | {v['volume_usd'] / day:,.0f} | {pnl_day:+.2f} | {pm:+,.0f} | "
                   f"{f(mo['1'], 2, True)} | {f(mo['5'], 2, True)} | {f(mo['30'], 2, True)} | {cells[0]} | {cells[1]} |")
    return "\n".join(out)


def fill_rows(files, bases=("w2_all_g1", "w3_all_g1", "w5_all_g1")):
    rows, hours = [], 0.0
    for fpath in files:
        r = json.loads(Path(fpath).read_text())
        hours += r["hours"]
        for b in bases:
            v = r["variants"].get(b)
            if v:
                rows += [dict(zip(("t", "sym", "side", "usd", "alpha", "mo1", "mo5", "mo30"), x), base=b)
                         for x in v.get("fill_rows", []) if x[4] is not None]
    return rows, hours


def table_fill_alpha(files, bases=("w2_all_g1", "w3_all_g1", "w5_all_g1")):
    """Baseline fills only (no alpha used in the quoting): does the alpha computed BEFORE the fill, signed to our side,
    tell good fills from toxic ones, out of sample? Then: what if the worst q of fills had not happened."""
    rows, hours = fill_rows(files, bases)
    if len(rows) < 30:
        return "(no per-fill alpha in these runs)"
    out = []
    for h in ("5", "30"):
        xs = [r["side"] * r["alpha"] for r in rows if r.get("mo" + h) is not None]
        ys = [r["mo" + h] for r in rows if r.get("mo" + h) is not None]
        bl = [int(r["t"] // 600) for r in rows if r.get("mo" + h) is not None]
        ic, lo, hi, n, nb = S.ic_with_ci(xs, ys, bl, reps=400)
        out.append(f"IC(side x alpha, {h} s mark-out) = {ic:+.3f} [{lo:+.3f}, {hi:+.3f}], n = {n} fills over {nb} ten-minute blocks")
    out += ["", "| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |",
            "|---|---|---|---|---|---|"]
    ok = [r for r in rows if r.get("mo30") is not None and r.get("mo5") is not None]
    sig = sorted(r["side"] * r["alpha"] for r in ok)
    day = hours / 24.0
    tot_usd = sum(r["usd"] for r in ok)
    for q in (0.05, 0.10, 0.20, 0.30):
        thr = S.quantile(sig, q)
        cut = [r for r in ok if r["side"] * r["alpha"] <= thr]
        kept = [r for r in ok if r["side"] * r["alpha"] > thr]
        pn = {}
        for r in cut:
            k = int(r["t"] // 600)
            pn[k] = pn.get(k, 0.0) + r["mo30"] * r["usd"] / 1e4
        allk = sorted({int(r["t"] // 600) for r in ok})
        vals = [pn.get(k, 0.0) for k in allk]
        rng = random.Random(5)
        est = sorted(sum(vals[rng.randrange(len(vals))] for _ in vals) for _ in range(1000)) if vals else [float("nan")] * 1000
        tot = sum(vals)
        out.append(f"| {q:.0%} | {len(cut)} of {len(ok)} | {S.mean([r['mo5'] for r in cut]):+.2f} / {S.mean([r['mo5'] for r in kept]):+.2f} | "
                   f"{S.mean([r['mo30'] for r in cut]):+.2f} / {S.mean([r['mo30'] for r in kept]):+.2f} | "
                   f"{tot / day:+.2f} [{est[25] / day:+.2f}, {est[974] / day:+.2f}] | {sum(r['usd'] for r in cut) / tot_usd:.0%} |")
    return "\n".join(out)


def table_journal(path):
    res = json.loads(Path(path).read_text())
    out = ["| journal set | fills | IC at fill vs 1 s mark-out: imb / flow1s / refmv250 / refmv1s | vs 30 s mark-out |", "|---|---|---|---|"]
    for r in res:
        def row(h):
            return " / ".join(f"{r['ic'][f'{s}|{h}']['ic']:+.2f}{sig_flag(r['ic'][f'{s}|{h}'])}"
                              for s in ("imb", "flow1s", "refmv250", "refmv1s"))
        out.append(f"| {r['label']} | {r['n_fills']} | {row(1)} | {row(30)} |")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--study")
    ap.add_argument("--mm", nargs="*", default=[])
    ap.add_argument("--journal")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    parts = []
    if a.study:
        st = json.loads(Path(a.study).read_text())
        parts += ["## coverage", table_coverage(st), "## ic 1s", table_ic(st, "1.0"), "## ic 5s", table_ic(st, "5.0"),
                  "## ic 30s", table_ic(st, "30.0"), "## residual ic 1s", table_resid(st, "1.0"), "## residual ic 5s", table_resid(st, "5.0"),
                  "## leadlag", table_leadlag(st), "## taker", table_taker(st),
                  "## taker tx", table_taker_tx(st)]
    if a.mm:
        parts += ["## mm", table_mm(a.mm), "## fill-level alpha, pooled (summed over the engines)", table_fill_alpha(a.mm),
                  "## fill-level alpha, w2 only", table_fill_alpha(a.mm, ("w2_all_g1",)),
                  "## fill-level alpha, w3 only", table_fill_alpha(a.mm, ("w3_all_g1",))]
    if a.journal:
        parts += ["## journal", table_journal(a.journal)]
    Path(a.out).write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    print("wrote", a.out)


if __name__ == "__main__":
    main()
