"""Order-flow signals vs mark-outs, read from the paper journals (fills carry the signals logged at fill time).

What the journals hold: every simulated maker fill with `imb` (top-3 book imbalance on the venue), `flow1s`
(signed taker USD on the venue's tape over 1 s, INCLUDING the trade that filled us), `refmv250` / `refmv1s`
(Binance move over 250 ms / 1 s), and a mark-out at 1/5/30 s. They hold NO raw books or trades, so this answers
only one question: do these signals tell good fills from toxic ones? (The raw-data study is orderflow_study.py.)

Signs are put in OUR direction: + means the signal says the price is moving the way our fill wants
(buy fill: more bids, sellers' flow already spent, Binance up; sell fill: the mirror). A signal that helps
a market maker avoid toxic fills has IC > 0 against the mark-out.

  .venv\\Scripts\\python.exe tools\\orderflow_journal.py <out.json> <label=dir> [<label=dir> ...]
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orderflow_stats as S  # noqa: E402

SIGNALS = ("imb", "flow1s", "refmv250", "refmv1s")
HORIZONS = (1, 5, 30)


def load_journal(path: Path):
    fills, mos = [], defaultdict(list)
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            k = d.get("kind")
            if k == "fill" and d.get("maker"):
                fills.append(d)
            elif k == "markout":
                mos[(d["sym"], d["h"])].append(d)
    return fills, mos


def join_markouts(fills, mos):
    """Attach mark-outs to fills. Per (sym, h) the mark-outs come out in fill order (due = fill time + h);
    a skipped one (stall) leaves a gap, so match on time with a forward-only pointer."""
    by_sym = defaultdict(list)
    for f in fills:
        by_sym[f["sym"]].append(f)
    for sym, fl in by_sym.items():
        fl.sort(key=lambda d: d["t"])
        for h in HORIZONS:
            ml = sorted(mos.get((sym, h), []), key=lambda d: d["t"])
            j = 0
            for f in fl:
                due = f["t"] + h
                while j < len(ml) and ml[j]["t"] < due - 0.05:
                    j += 1
                if j < len(ml) and ml[j]["t"] - due < 1.5:
                    f[f"mo{h}"] = ml[j]["bps"]
                    j += 1
    return fills


def side_signed(f, sig):
    v = f.get(sig)
    if v is None:
        return None
    return v * (1 if f["side"] == "buy" else -1)


def analyse(label: str, fills):
    out = {"label": label, "n_fills": len(fills), "by_market": {}, "ic": {}, "toxic_filter": {}}
    # mean mark-outs and edge
    for h in HORIZONS:
        vals = [f[f"mo{h}"] for f in fills if f"mo{h}" in f]
        out[f"mo{h}_mean"] = S.mean(vals) if vals else None
        out[f"mo{h}_n"] = len(vals)
    for sym in sorted({f["sym"] for f in fills}):
        out["by_market"][sym] = len([f for f in fills if f["sym"] == sym])
    # demean the mark-out inside (engine, market): variants differ in width, which shifts the level
    grp = defaultdict(list)
    for f in fills:
        grp[(f["engine"], f["sym"])].append(f)
    for fl in grp.values():
        for h in HORIZONS:
            vals = [f[f"mo{h}"] for f in fl if f"mo{h}" in f]
            if vals:
                m = S.mean(vals)
                for f in fl:
                    if f"mo{h}" in f:
                        f[f"mo{h}_dm"] = f[f"mo{h}"] - m
    for sig in SIGNALS:
        for h in HORIZONS:
            xs, ys, bl = [], [], []
            for f in fills:
                x = side_signed(f, sig)
                y = f.get(f"mo{h}_dm")
                if x is None or y is None:
                    continue
                xs.append(x)
                ys.append(y)
                bl.append(int(f["t"] // 120))
            ic, lo, hi, n, nb = S.ic_with_ci(xs, ys, bl)
            out["ic"][f"{sig}|{h}"] = {"ic": ic, "lo": lo, "hi": hi, "n": n, "blocks": nb}
    # what would skipping the worst fills have done? remove fills whose side-signed signal is in the worst q
    for sig in SIGNALS:
        rows = [(side_signed(f, sig), f) for f in fills if side_signed(f, sig) is not None and "mo30" in f]
        if len(rows) < 40:
            continue
        vals = sorted(r[0] for r in rows)
        res = {}
        for q in (0.10, 0.20):
            thr = S.quantile(vals, q)
            kept = [f for x, f in rows if x > thr]
            cut = [f for x, f in rows if x <= thr]
            usd = lambda fl: sum(f["usd"] for f in fl)             # noqa: E731
            pnl = lambda fl, h: sum(f[f"mo{h}"] * f["usd"] / 1e4 for f in fl if f"mo{h}" in f)  # noqa: E731
            res[f"worst{int(q * 100)}%"] = {
                "threshold": thr, "n_cut": len(cut),
                "mo30_cut_mean": S.mean([f["mo30"] for f in cut]), "mo30_kept_mean": S.mean([f["mo30"] for f in kept]),
                "pnl30_cut_usd": pnl(cut, 30), "pnl30_kept_usd": pnl(kept, 30), "pnl30_all_usd": pnl(fills, 30),
                "volume_cut_pct": 100 * usd(cut) / max(1e-9, usd([f for _, f in rows]))}
        out["toxic_filter"][sig] = res
    return out


def main(argv):
    outp = Path(argv[1])
    res = []
    for spec in argv[2:]:
        label, d = spec.split("=", 1)
        fills = []
        for p in sorted(Path(d).glob("*.jsonl")):
            fl, mos = load_journal(p)
            fills += join_markouts(fl, mos)
        res.append(analyse(label, fills))
        print(label, len(fills), "fills")
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(res, indent=1, default=lambda o: None))
    for r in res:
        print(f"\n== {r['label']}  fills={r['n_fills']}  markets={r['by_market']}")
        print("  mean mark-out bps: " + "  ".join(f"{h}s={r[f'mo{h}_mean']:.2f}(n={r[f'mo{h}_n']})"
                                                   for h in HORIZONS if r[f'mo{h}_mean'] is not None))
        for sig in SIGNALS:
            line = [f"{sig:9s}"]
            for h in HORIZONS:
                c = r["ic"][f"{sig}|{h}"]
                line.append(f"{h}s IC {c['ic']:+.3f} [{c['lo']:+.3f},{c['hi']:+.3f}]")
            print("  " + "   ".join(line))


if __name__ == "__main__":
    main(sys.argv)
