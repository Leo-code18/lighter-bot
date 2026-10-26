"""Is TxFlow really about a second behind Binance / Lighter-RH, or is that an artefact of its polled book snapshots?

Uses TxFlow TRADE prints only: each carries the matching engine's own timestamp, so the series does not depend on
how stale a REST l2Book snapshot was. Last-trade price on a 1 s grid (server time mapped to the local clock with the
offset the venues with reliable stamps give), cross-correlated with the Binance mid return, at several lags and for
several offsets (a wrong offset shifts the peak, so the spread shows how much to trust it).

  .venv\\Scripts\\python.exe tools\\orderflow_txcheck.py <recording-dir> <out.json>
"""
from __future__ import annotations

import json
import sys
from bisect import bisect_right
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orderflow_data as D          # noqa: E402
import orderflow_stats as S         # noqa: E402

NAN = float("nan")


def main(rec: Path, outp: Path):
    meta = D.load_meta(rec)
    syms = [s for s in meta["tx"]]
    bn_syms = meta["binance"]
    trades = {s: [] for s in syms}                     # (srv_s, price)
    for r in D.read_lines(rec / "tx.jsonl.gz"):
        m = r["m"]
        if m.get("k") == "tr" and m["s"] in trades:
            for tid, px, sz, is_buy, srv in m["d"]:
                trades[m["s"]].append((srv / 1000.0, px))
    bn = {s: ([], []) for s in bn_syms}                # (t, mid)
    t_first = t_last = None
    for r in _bn_lines(rec):
        if r[1] == "b":
            s = bn_syms[r[2]]
            bn[s][0].append(r[0])
            bn[s][1].append((r[3] + r[5]) / 2)
            t_first = r[0] if t_first is None else t_first
            t_last = r[0]
    offs = D.clock_offsets(rec)
    base = sorted(v["median_s"] for k, v in offs.items() if k in ("rh", "bn"))
    off0 = (base[0] + base[-1]) / 2                   # local = srv + off0
    res = {"offset_s": off0, "markets": {}}
    for s in syms:
        tr = sorted(trades[s])
        if len(tr) < 500 or s not in bn:
            continue
        ts = [t for t, _ in tr]
        px = [p for _, p in tr]
        bt, bm = bn[s]
        out = {"n_trades": len(tr)}
        for off in (off0 - 0.5, off0 - 0.25, off0, off0 + 0.25, off0 + 0.5):
            grid = [t_first + 60 + i for i in range(int(t_last - t_first - 120))]
            tx_series, bn_series = [], []
            for g in grid:
                j = bisect_right(ts, g - off) - 1            # trades with server time <= g in local terms
                k = bisect_right(bt, g) - 1
                tx_series.append(px[j] if j >= 0 and (g - off) - ts[j] < 2.0 else NAN)   # a stale last trade would fake a lag
                bn_series.append(bm[k] if k >= 0 else NAN)

            def ret(x, k):
                return [NAN] * k + [((x[i] / x[i - k] - 1) * 1e4 if (x[i] == x[i] and x[i - k] == x[i - k]) else NAN)
                                    for i in range(k, len(x))]
            k = 5                                           # 5 s returns: trade prints are sparse
            a, b = ret(bn_series, k), ret(tx_series, k)
            a, b = a[::k], b[::k]
            cc = {}
            for L in range(-4, 5):                          # L > 0: Binance leads TxFlow by L x 5 s
                xs, ys = [], []
                for i in range(max(0, -L), min(len(a), len(a) - L)):
                    u, v = a[i], b[i + L]
                    if u == u and v == v:
                        xs.append(u)
                        ys.append(v)
                cc[L * k] = S.pearson(xs, ys) if len(xs) > 200 else NAN
            out[f"offset_{off - off0:+.2f}"] = cc
        res["markets"][s] = out
    # internal consistency: do the polled book snapshots (stamped with the server's time) line up with the trade
    # prints (stamped by the matching engine)? Mean |trade price - snapshot mid| against a shift of the snapshot clock
    snaps = {s: [] for s in syms}
    for r in D.read_lines(rec / "tx.jsonl.gz"):
        m = r["m"]
        if m.get("k") == "l2" and m["s"] in snaps and m.get("srv") and m["d"][0] and m["d"][1]:
            snaps[m["s"]].append((m["srv"] / 1000.0, (m["d"][0][0][0] + m["d"][1][0][0]) / 2))
    res["alignment"] = {}
    for s in syms:
        sn = sorted(snaps[s])
        tr = sorted(trades[s])
        if len(sn) < 500 or len(tr) < 200:
            continue
        st_ = [t for t, _ in sn]
        row = {"n_trades": len(tr)}
        for d in (-3.0, -2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0, 3.0):
            tot = n = 0
            for t, p in tr:
                i = bisect_right(st_, t + d) - 1             # snapshot as it looked at (trade time + d)
                if 0 <= i < len(sn) - 1:
                    tot += abs(p / sn[i][1] - 1) * 1e4
                    n += 1
            row[f"{d:+.1f}"] = tot / n if n else NAN
        res["alignment"][s] = row
    outp.write_text(json.dumps(res, indent=1, default=lambda o: None))
    for s, row in res["alignment"].items():
        print("ALIGN", s, {k: round(v, 2) for k, v in row.items() if k != "n_trades"}, "n", row["n_trades"])
    for s, o in res["markets"].items():
        for key, cc in o.items():
            if key.startswith("offset") and any(v == v for v in cc.values()):
                pk = max((v, k) for k, v in cc.items() if v == v)
                print(s, key, "peak lag", pk[1], "s corr", round(pk[0], 3), {k: round(v, 2) for k, v in cc.items() if v == v})


def _bn_lines(rec):
    yield from D.read_lines(Path(rec) / "bn.jsonl.gz")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
