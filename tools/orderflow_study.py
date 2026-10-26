"""Order-flow signals on Lighter-RH, TxFlow and Binance: predictive power and net edge after costs.

Reads the grid built by orderflow_data.py from a raw recording (orderflow_record.py). PUBLIC DATA, no orders.

Sections of the output JSON:
  coverage     hours, samples, spread and touch size per market (what a taker pays and can trade)
  ic           signal x market x horizon: Spearman IC (block-bootstrap 95% CI), hit rate, top-minus-bottom decile
  leadlag      cross-correlation of returns, Lighter-RH vs Binance (100 ms) and Lighter-RH vs TxFlow (1 s)
  taker_rh     signal-triggered taking on Lighter-RH: 0 fee, entry/exit delayed 300 ms, crossing the spread
  taker_tx     the same signals executed on TxFlow at 4.5 bps a side
  alpha        ridge combination of the signals, fitted on one half and scored on the other

  .venv\\Scripts\\python.exe tools\\orderflow_study.py <recording-dir> <out.json> [--stride 5] [--rebuild]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from bisect import bisect_right
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orderflow_data as D          # noqa: E402
import orderflow_stats as S         # noqa: E402

NAN = float("nan")
DT = 0.1
HORIZONS = (0.5, 1.0, 5.0, 30.0, 60.0)              # seconds
DELAY_S = 0.3                                       # Lighter Standard taker / cancel delay
TX_FEE_BPS = 4.5
STRIDE_DEFAULT = 5                                  # decisions every 0.5 s (the 60 requests/min budget allows no more)
FLOW_W = (1, 5, 30)
BN_RET_W = (0.3, 1.0, 5.0)
OWN_RET_W = (0.5, 1.0, 5.0)


def isn(x):
    return x != x


# ------------------------------------------------------------------ signals
def fwd_ret(mid, k, idx):
    """Forward mid return in bps over k grid steps at each index in idx (NaN when either end is missing)."""
    out = []
    n = len(mid)
    for i in idx:
        j = i + k
        if j >= n:
            out.append(NAN)
            continue
        a, b = mid[i], mid[j]
        out.append((b / a - 1.0) * 1e4 if (a == a and b == b) else NAN)
    return out


def past_ret(mid, k, idx):
    out = []
    for i in idx:
        j = i - k
        if j < 0:
            out.append(NAN)
            continue
        a, b = mid[j], mid[i]
        out.append((b / a - 1.0) * 1e4 if (a == a and b == b) else NAN)
    return out


def tfi(fs, fa, idx):
    return [(fs[i] / fa[i]) if (fa[i] == fa[i] and fa[i] > 0) else (0.0 if fa[i] == fa[i] else NAN) for i in idx]


def asof_index(times, t):
    """Index of the last element <= t (or -1)."""
    return bisect_right(times, t) - 1


class TxView:
    """TxFlow snapshots of one market, ready for as-of lookups.
    `t` is the local receive time of each poll; `ta` the snapshot's own server time mapped onto the local clock
    (what the book looked like physically). A causal consumer can only use a snapshot from its `t`."""

    def __init__(self, cols, offset_s):
        self.t = list(cols["t"])
        self.ta = [s + offset_s if s else t for s, t in zip(cols["srv"], self.t)]
        self.c = {k: list(v) for k, v in cols.items()}
        # the aligned series must be monotonic for bisect; polls can in rare cases return an older snapshot
        m = -1e18
        for i, v in enumerate(self.ta):
            m = max(m, v)
            self.ta[i] = m

    def at(self, g, causal=True):
        times = self.t if causal else self.ta
        return asof_index(times, g)


def build_signals(g, sym, stride, tx: TxView | None, tx_off):
    """Signals on the stride grid for one Lighter-RH market. Positive = predicts an UP move.
    Returns (idx, {name: list}, {"rh": ..., "bn": ...})."""
    cols = g["rh"][sym]
    N = len(g["times"])
    mid = cols["mid"]
    idx = list(range(max(int(60 / DT) + 1, 0), N - int(60 / DT) - 1, stride))
    sig = {}
    for k in ("imb1", "imb3", "imb5", "imb10", "imb25", "micro"):
        c = cols[k]
        sig[f"rh_{k}"] = [c[i] for i in idx]
    for w in FLOW_W:
        sig[f"rh_tfi{w}"] = tfi(cols[f"fs{w}"], cols[f"fa{w}"], idx)
        sig[f"rh_cvd{w}"] = [cols[f"fs{w}"][i] for i in idx]
    for w in OWN_RET_W:
        sig[f"rh_mret{w}"] = past_ret(mid, int(w / DT), idx)
    bn = g["bn"].get(sym)
    if bn is not None:
        bmid = bn["mid"]
        sig["bn_imb1"] = [bn["imb1"][i] for i in idx]
        sig["bn_micro"] = [bn["micro"][i] for i in idx]
        for w in FLOW_W:
            sig[f"bn_tfi{w}"] = tfi(bn[f"fs{w}"], bn[f"fa{w}"], idx)
            sig[f"bn_cvd{w}"] = [bn[f"fs{w}"][i] for i in idx]
        for w in BN_RET_W:
            sig[f"bn_ret{w}"] = past_ret(bmid, int(round(w / DT)), idx)
        # basis-adjusted premium: Binance mid scaled by a slow EMA of rh_mid / bn_mid (tau 120 s), minus rh mid
        prem_full = [NAN] * N
        basis = None
        a = 1.0 - math.exp(-DT / 120.0)
        for i in range(N):
            r, b = mid[i], bmid[i]
            if r == r and b == b:
                x = r / b
                basis = x if basis is None else basis + a * (x - basis)
                prem_full[i] = (b * basis / r - 1.0) * 1e4
        sig["bn_prem"] = [prem_full[i] for i in idx]
    if tx is not None:
        tm = tx.c["mid"]
        for name, col in (("tx_imb1", "imb1"), ("tx_imb3", "imb3"), ("tx_imb10", "imb10"), ("tx_micro", "micro")):
            sig[name] = [NAN] * len(idx)
        for w in (5, 30):
            sig[f"tx_tfi{w}"] = [NAN] * len(idx)
        for w in (5.0, 30.0):
            sig[f"tx_ret{w}_causal"] = [NAN] * len(idx)
        sig["tx_ret5.0_aligned"] = [NAN] * len(idx)
        sig["tx_prem_causal"] = [NAN] * len(idx)
        sig["tx_prem_aligned"] = [NAN] * len(idx)
        times = g["times"]
        tb = None
        ab = 1.0 - math.exp(-1.0 / 120.0)
        for n, i in enumerate(idx):
            gt = times[i]
            ic = tx.at(gt, True)
            if ic < 0 or gt - tx.t[ic] > 4.0:
                continue
            for name, col in (("tx_imb1", "imb1"), ("tx_imb3", "imb3"), ("tx_imb10", "imb10"), ("tx_micro", "micro")):
                sig[name][n] = tx.c[col][ic]
            for w in (5, 30):
                fa = tx.c[f"fa{w}"][ic]
                sig[f"tx_tfi{w}"][n] = tx.c[f"fs{w}"][ic] / fa if fa > 0 else 0.0
            m_now = tm[ic]
            for w in (5.0, 30.0):
                jb = tx.at(gt - w, True)
                if jb >= 0 and tm[jb] == tm[jb] and m_now == m_now:
                    sig[f"tx_ret{w}_causal"][n] = (m_now / tm[jb] - 1) * 1e4
            ia = tx.at(gt, False)
            jb = tx.at(gt - 5.0, False)
            if ia >= 0 and jb >= 0 and tm[ia] == tm[ia] and tm[jb] == tm[jb] and gt - tx.ta[ia] < 4.0:
                sig["tx_ret5.0_aligned"][n] = (tm[ia] / tm[jb] - 1) * 1e4
            r = mid[i]
            if r == r and m_now == m_now:
                # basis between the venues varies slowly: remove it with a running EMA over the stride samples
                x = r / m_now
                tb = x if tb is None else tb + (1 - math.exp(-stride * DT / 120.0)) * (x - tb)
                sig["tx_prem_causal"][n] = (m_now * tb / r - 1) * 1e4
            if ia >= 0 and tm[ia] == tm[ia] and r == r and tb is not None:
                sig["tx_prem_aligned"][n] = (tm[ia] * tb / r - 1) * 1e4
    return idx, sig


# ------------------------------------------------------------------ IC tables
def decile_spread(x, y, q=0.1):
    """Mean forward return of the top q of the signal minus the bottom q, halved: bps per side of a long/short."""
    idx = sorted(range(len(x)), key=x.__getitem__)
    n = len(idx)
    k = max(1, int(n * q))
    lo = [y[i] for i in idx[:k]]
    hi = [y[i] for i in idx[-k:]]
    return (S.mean(hi) - S.mean(lo)) / 2.0, S.mean(hi), S.mean(lo)


def ic_table(times, idx, sig, rets, blocks, extra=None):
    """rets: {h: list}. Returns {signal: {h: {...}}} on the samples where both are finite."""
    out = {}
    for name, x in sig.items():
        out[name] = {}
        for h, y in rets.items():
            xs, ys, bl = [], [], []
            for a, b, k in zip(x, y, blocks):
                if a == a and b == b:
                    xs.append(a)
                    ys.append(b)
                    bl.append(k)
            if len(xs) < 500:
                continue
            ic, lo, hi, n, nb = S.ic_with_ci(xs, ys, bl, reps=200)
            hit, used, nz = S.hit_rate(xs, ys)
            ds, top, bot = decile_spread(xs, ys)
            out[name][str(h)] = {"ic": ic, "lo": lo, "hi": hi, "n": n, "blocks": nb, "hit": hit, "hit_n": used,
                                 "ret_nonzero": nz, "decile_edge_bps": ds, "top10_ret": top, "bot10_ret": bot}
    return out


# ------------------------------------------------------------------ lead-lag
def xcorr(a, b, lags):
    """corr(a[i], b[i+lag]) for each lag, on finite pairs. Positive lag: a leads b."""
    out = {}
    n = len(a)
    for L in lags:
        xs, ys = [], []
        for i in range(max(0, -L), min(n, n - L)):
            u, v = a[i], b[i + L]
            if u == u and v == v:
                xs.append(u)
                ys.append(v)
        out[L] = S.pearson(xs, ys) if len(xs) > 500 else NAN
    return out


def ret_series(mid, k, step=1):
    out = [NAN] * len(mid)
    for i in range(k, len(mid), step):
        a, b = mid[i - k], mid[i]
        if a == a and b == b:
            out[i] = (b / a - 1) * 1e4
    return out


# ------------------------------------------------------------------ taker simulation (Lighter-RH)
def taker_rh(g, sym, idx, sig_name, sig, ret_idx_ok, hold_s, thr_abs, sign_mult, lo_i, hi_i, delay_s=DELAY_S,
             min_usd=100.0, fee_bps=0.0, k_conf=None):
    """Signal-triggered round trips on Lighter-RH. Decision at grid index i when |signal| >= thr; direction =
    sign(signal) * sign_mult. The entry order arrives `delay_s` later and takes the touch; the exit order is sent
    `hold_s` after the decision and arrives `delay_s` later (so the position lives hold_s). One position at a
    time. Returns list of (t, net_bps, gross_mid_bps, spread_paid_bps)."""
    cols = g["rh"][sym]
    bid, ask, mid = cols["bid"], cols["ask"], cols["mid"]
    bq, aq = cols["bq_usd"], cols["aq_usd"]
    times = g["times"]
    d = int(round(delay_s / DT))
    H = int(round(hold_s / DT))
    out = []
    free_until = -1
    N = len(times)
    for n, i in enumerate(idx):
        if i < lo_i or i >= hi_i or i < free_until:
            continue
        x = sig[n]
        if x != x or abs(x) < thr_abs:
            continue
        side = (1 if x > 0 else -1) * sign_mult
        e, xi = i + d, i + H + d
        if xi >= N:
            break
        if side > 0:
            pe, size_e = ask[e], aq[e]
            px, size_x = bid[xi], bq[xi]
        else:
            pe, size_e = bid[e], bq[e]
            px, size_x = ask[xi], aq[xi]
        if pe != pe or px != px or size_e < min_usd or size_x < min_usd:
            continue
        net = side * (px - pe) / pe * 1e4 - 2 * fee_bps
        gm = side * (mid[xi] / mid[e] - 1) * 1e4 if (mid[e] == mid[e] and mid[xi] == mid[xi]) else NAN
        out.append((times[i], net, gm))
        free_until = i + H + d
    return out


def summarize_trades(trs, block_s=300):
    if not trs:
        return {"n": 0}
    nets = [t[1] for t in trs]
    gms = [t[2] for t in trs if t[2] == t[2]]
    bl = [int(t[0] // block_s) for t in trs]
    m, lo, hi, n, nb = S.mean_ci(nets, bl)
    return {"n": n, "net_bps": m, "lo": lo, "hi": hi, "win": sum(1 for v in nets if v > 0) / n,
            "gross_mid_bps": S.mean(gms) if gms else NAN}


# ------------------------------------------------------------------ TxFlow taker (signals from Lighter/Binance)
def taker_tx(g, sym, tx: TxView, idx, sig, hold_s, thr_abs, sign_mult, lo_i, hi_i, delay_s=DELAY_S,
             fee_bps=TX_FEE_BPS, aligned=True):
    """Same trigger, executed on TxFlow: entry at TxFlow's mid `delay_s` after the decision, exit `hold_s` later,
    each side paying fee_bps plus half the TxFlow spread. `aligned` uses the snapshots' own server time (the
    physical price path); the REST poll lags that by about a second, so a poll-fed bot would do worse."""
    times = g["times"]
    tm = tx.c["mid"]
    ts = tx.c["spread"]
    out = []
    free_until = -1
    for n, i in enumerate(idx):
        if i < lo_i or i >= hi_i or i < free_until:
            continue
        x = sig[n]
        if x != x or abs(x) < thr_abs:
            continue
        side = (1 if x > 0 else -1) * sign_mult
        te = times[i] + delay_s
        tx_ = times[i] + hold_s + delay_s
        ie, ix = tx.at(te, not aligned), tx.at(tx_, not aligned)
        if ie < 0 or ix < 0 or ix >= len(tm) - 1:
            continue
        a, b = tm[ie], tm[ix]
        if a != a or b != b:
            continue
        gross = side * (b / a - 1) * 1e4
        spr = (ts[ie] + ts[ix]) / 2 if (ts[ie] == ts[ie] and ts[ix] == ts[ix]) else 0.0
        out.append((times[i], gross - 2 * fee_bps - spr, gross))
        free_until = i + int(round((hold_s + delay_s) / DT))
    return out


# ------------------------------------------------------------------ main study
def study(rec: Path, stride: int, rebuild: bool, t_end: float | None = None) -> dict:
    t0 = time.time()
    if D.have_grid(rec, DT) and not rebuild and t_end is None:
        g = D.load_grid(rec, DT)
    else:
        g = D.build_grid(rec, DT, t_end=t_end, cache=(t_end is None))
    print(f"grid ready ({len(g['times'])} samples, {time.time() - t0:.0f} s)", flush=True)
    times = g["times"]
    N = len(times)
    res = {"recording": str(rec), "t0": g["t0"], "t1": g["t1"], "hours": (g["t1"] - g["t0"]) / 3600,
           "samples": N, "ok_share": sum(g["ok"]) / N, "stride": stride, "dt": DT, "delay_s": DELAY_S,
           "resyncs": g.get("resyncs"), "coverage": {}, "ic": {}, "leadlag": {}, "taker_rh": {}, "taker_tx": {},
           "alpha": {}}
    # clock offset: local minus true time, from the venues that send reliable server stamps
    offs = D.clock_offsets(rec)
    res["clock_offsets"] = offs
    base = sorted(v["median_s"] for k, v in offs.items() if k in ("rh", "bn"))
    tx_off = (base[0] + base[-1]) / 2 if base else 0.0           # recv - srv for a venue with no network delay
    res["tx_srv_to_local_s"] = tx_off
    mid_t = (g["t0"] + g["t1"]) / 2

    for sym in g["rh"]:
        cols = g["rh"][sym]
        valid = [v for v in cols["spread"] if v == v]
        if not valid:
            continue
        sp = sorted(valid)
        res["coverage"][sym] = {
            "valid_samples": len(valid), "spread_med": sp[len(sp) // 2], "spread_p90": sp[int(.9 * len(sp))],
            "touch_usd_med": S.quantile(sorted(v for v in cols["bq_usd"] if v == v), .5),
            "touch_usd_p10": S.quantile(sorted(v for v in cols["bq_usd"] if v == v), .1),
            "bn_valid": sum(1 for v in g["bn"][sym]["mid"] if v == v) if sym in g["bn"] else 0}
    for sym in g["tx"]:
        sp = sorted(v for v in g["tx"][sym]["spread"] if v == v)
        if sp:
            res["coverage"]["TX:" + sym] = {"polls": len(g["tx"][sym]["t"]), "spread_med": sp[len(sp) // 2],
                                            "spread_p90": sp[int(.9 * len(sp))]}

    mid_i = bisect_right(list(times[::100]), mid_t) * 100         # split index for the 2-fold design
    for sym in g["rh"]:
        if sym not in res["coverage"]:
            continue
        print(f"-- {sym}", flush=True)
        tx = TxView(g["tx"][sym], tx_off) if sym in g["tx"] and len(g["tx"][sym]["t"]) > 100 else None
        idx, sig = build_signals(g, sym, stride, tx, tx_off)
        blocks = [int(times[i] // 120) for i in idx]
        mid = g["rh"][sym]["mid"]
        rets = {h: fwd_ret(mid, int(round(h / DT)), idx) for h in HORIZONS}
        res["ic"][sym] = ic_table(times, idx, sig, rets, blocks)
        print(f"   IC table: {len(sig)} signals", flush=True)

        # -------- incremental value: IC after removing what the Binance lead (which the bot already prices in) explains
        ctrl = [k for k in ("bn_ret0.3", "bn_ret1.0", "bn_ret5.0", "bn_prem") if k in sig]
        res.setdefault("ic_resid", {})[sym] = {}
        if ctrl:
            resid = {}
            for h in (1.0, 5.0):
                y = rets[h]
                rows, ys, ids = [], [], []
                for n in range(len(idx)):
                    r = [sig[k][n] for k in ctrl]
                    if y[n] == y[n] and all(v == v for v in r):
                        rows.append(r)
                        ys.append(y[n])
                        ids.append(n)
                if len(rows) < 2000:
                    continue
                mu = [S.mean([r[j] for r in rows]) for j in range(len(ctrl))]
                sd = [S.stdev([r[j] for r in rows]) or 1.0 for j in range(len(ctrl))]
                Z = [[(r[j] - mu[j]) / sd[j] for j in range(len(ctrl))] for r in rows]
                ym = S.mean(ys)
                beta = S.ols(Z, [v - ym for v in ys], ridge=0.01)
                yr = [NAN] * len(idx)
                for n, zr, yv in zip(ids, Z, ys):
                    yr[n] = yv - ym - sum(b * z for b, z in zip(beta, zr))
                resid[h] = yr
            own = {k: sig[k] for k in ("rh_imb1", "rh_imb5", "rh_imb25", "rh_micro", "rh_tfi5", "rh_tfi30", "rh_cvd30",
                                       "rh_mret1.0") if k in sig}
            res["ic_resid"][sym] = ic_table(times, idx, own, resid, blocks)

        # -------- alpha: ridge on one half, scored on the other (both directions)
        core = [k for k in ("rh_imb1", "rh_imb5", "rh_imb25", "rh_micro", "rh_tfi5", "rh_tfi30", "bn_imb1",
                            "bn_micro", "bn_ret1.0", "bn_prem", "rh_mret1.0") if k in sig]
        half = [n for n, i in enumerate(idx) if i < mid_i]
        half2 = [n for n, i in enumerate(idx) if i >= mid_i]
        res["alpha"][sym] = {"features": core}
        alpha_full = {}
        for h in (1.0, 5.0, 30.0):
            y = rets[h]
            for tag, (tr, te) in (("A->B", (half, half2)), ("B->A", (half2, half))):
                rows, ys = [], []
                for n in tr:
                    r = [sig[k][n] for k in core]
                    if y[n] == y[n] and all(v == v for v in r):
                        rows.append(r)
                        ys.append(y[n])
                if len(rows) < 2000:
                    continue
                mu = [S.mean([r[j] for r in rows]) for j in range(len(core))]
                sd = [S.stdev([r[j] for r in rows]) or 1.0 for j in range(len(core))]
                Z = [[(r[j] - mu[j]) / sd[j] for j in range(len(core))] for r in rows]
                ym = S.mean(ys)
                beta = S.ols(Z, [v - ym for v in ys], ridge=0.05)
                pred, act, bl = [], [], []
                for n in te:
                    r = [sig[k][n] for k in core]
                    if y[n] == y[n] and all(v == v for v in r):
                        pred.append(sum(beta[j] * (r[j] - mu[j]) / sd[j] for j in range(len(core))))
                        act.append(y[n])
                        bl.append(int(times[idx[n]] // 120))
                ic, lo, hi, nn, nb = S.ic_with_ci(pred, act, bl, reps=200)
                hit, used, nz = S.hit_rate(pred, act)
                ds, top, bot = decile_spread(pred, act)
                res["alpha"][sym][f"{h}|{tag}"] = {"ic": ic, "lo": lo, "hi": hi, "n": nn, "hit": hit,
                                                   "decile_edge_bps": ds, "beta": dict(zip(core, beta)),
                                                   "pred_sd_bps": S.stdev(pred)}
                for n, p in zip([n for n in te if y[n] == y[n] and all(sig[k][n] == sig[k][n] for k in core)], pred):
                    alpha_full[(h, n)] = p
        # -------- lead-lag (Lighter-RH vs Binance at 100 ms; RH vs TxFlow at 1 s)
        ll = {}
        if sym in g["bn"]:
            rr = ret_series(mid, 1)
            br = ret_series(g["bn"][sym]["mid"], 1)
            lags = [-20, -10, -5, -3, -2, -1, 0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30]
            xc = xcorr(br, rr, lags)                              # positive lag: Binance leads Lighter
            ll["bn_leads_rh_100ms"] = {str(L * DT): v for L, v in xc.items()}
            r5 = ret_series(mid, 5, 5)
            b5 = ret_series(g["bn"][sym]["mid"], 5, 5)
            r5 = r5[::5]
            b5 = b5[::5]
            xc5 = xcorr(b5, r5, [-10, -6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6, 10])
            ll["bn_leads_rh_500ms"] = {str(L * 0.5): v for L, v in xc5.items()}
        if tx is not None:
            # 1-s grid of Lighter mid and TxFlow aligned mid
            sec_idx = list(range(0, N, 10))
            rh1 = [mid[i] for i in sec_idx]
            tx1 = []
            for i in sec_idx:
                j = tx.at(times[i], False)
                tx1.append(tx.c["mid"][j] if j >= 0 and times[i] - tx.ta[j] < 4 else NAN)
            tx1c = []
            for i in sec_idx:
                j = tx.at(times[i], True)
                tx1c.append(tx.c["mid"][j] if j >= 0 and times[i] - tx.t[j] < 4 else NAN)

            def r1(m, k=1):
                return [NAN] * k + [((m[i] / m[i - k] - 1) * 1e4 if (m[i] == m[i] and m[i - k] == m[i - k]) else NAN)
                                    for i in range(k, len(m))]
            lagsx = [-10, -6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6, 10]
            for k in (1, 5):
                rrk, trk, tck = r1(rh1, k), r1(tx1, k), r1(tx1c, k)
                step = k
                ll[f"tx_aligned_leads_rh_{k}s"] = {str(L * k): v for L, v in
                                                    xcorr(trk[::step], rrk[::step], lagsx).items()}
                ll[f"tx_causal_leads_rh_{k}s"] = {str(L * k): v for L, v in
                                                   xcorr(tck[::step], rrk[::step], lagsx).items()}
        res["leadlag"][sym] = ll
        print("   lead-lag done", flush=True)

        # -------- tradability: 2-fold, choose best config on one half, score on the other
        best = {}
        tradable_sigs = [k for k in sig if k in (
            "rh_imb1", "rh_imb3", "rh_imb5", "rh_imb10", "rh_imb25", "rh_micro", "rh_tfi1", "rh_tfi5", "rh_tfi30",
            "rh_cvd5", "rh_mret1.0", "bn_imb1", "bn_micro", "bn_tfi5", "bn_ret0.3", "bn_ret1.0", "bn_ret5.0",
            "bn_prem", "tx_prem_aligned", "tx_prem_causal", "tx_ret5.0_aligned", "tx_ret5.0_causal")]
        holds = (1.0, 5.0, 30.0)
        quants = (0.05, 0.01)
        table = []
        for name in tradable_sigs:
            x = sig[name]
            if sum(1 for v in x if v == v) < 2000:
                continue
            absx = sorted(abs(v) for v in x if v == v)
            # thresholds from each fold's own history only
            for hold in holds:
                for q in quants:
                    for sm in (1, -1):
                        cell = {"signal": name, "hold_s": hold, "top_pct": q * 100, "sign": sm}
                        for tag, (lo_i, hi_i, tr_lo, tr_hi) in (("A", (0, mid_i, mid_i, N)), ("B", (mid_i, N, 0, mid_i))):
                            # threshold = quantile of |signal| on the OTHER fold (so the test fold never sets it)
                            ref = sorted(abs(x[n]) for n, i in enumerate(idx)
                                         if tr_lo <= i < tr_hi and x[n] == x[n])
                            if len(ref) < 500:
                                continue
                            thr = S.quantile(ref, 1 - q)
                            trs = taker_rh(g, sym, idx, name, x, None, hold, thr, sm, lo_i, hi_i)
                            cell[tag] = summarize_trades(trs)
                            cell[tag]["thr"] = thr
                        table.append(cell)
        res["taker_rh"][sym] = table
        print(f"   taker_rh: {len(table)} configs", flush=True)

        # TxFlow execution of Lighter/Binance-triggered trades (4.5 bps a side)
        if tx is not None:
            ttab = []
            for name in ("rh_imb5", "rh_micro", "rh_tfi5", "bn_ret1.0", "bn_prem", "bn_tfi5", "bn_micro"):
                if name not in sig:
                    continue
                x = sig[name]
                for hold in (5.0, 30.0, 60.0):
                    for q in (0.05, 0.01):
                        ref = sorted(abs(v) for v in x if v == v)
                        thr = S.quantile(ref, 1 - q)
                        for sm in (1, -1):
                            trs = taker_tx(g, sym, tx, idx, x, hold, thr, sm, 0, N)
                            s = summarize_trades(trs)
                            s.update({"signal": name, "hold_s": hold, "top_pct": q * 100, "sign": sm})
                            ttab.append(s)
            res["taker_tx"][sym] = ttab
            print(f"   taker_tx: {len(ttab)} configs", flush=True)
    # -------- TxFlow own-venue signals vs TxFlow forward returns (1 Hz resolution)
    res["ic_tx_own"] = {}
    for sym, cols in g["tx"].items():
        tx = TxView(cols, tx_off)
        n = len(tx.t)
        if n < 500:
            continue
        mid = tx.c["mid"]
        pick = list(range(0, n))
        sigs = {k: [tx.c[k][i] for i in pick] for k in ("imb1", "imb3", "imb5", "imb10", "imb25", "micro")}
        for w in D.TX_WIN:
            sigs[f"tfi{w}"] = [(tx.c[f"fs{w}"][i] / tx.c[f"fa{w}"][i]) if tx.c[f"fa{w}"][i] > 0 else 0.0 for i in pick]
        rets = {}
        for h in (1.0, 5.0, 30.0, 60.0):
            y = []
            for i in pick:
                j = tx.at(tx.ta[i] + h, False)
                y.append((mid[j] / mid[i] - 1) * 1e4 if (j > i and mid[j] == mid[j] and mid[i] == mid[i]
                                                         and tx.ta[j] - tx.ta[i] > h * 0.5) else NAN)
            rets[h] = y
        # does Lighter-RH (or Binance) lead TxFlow? past returns of those venues, measured at the snapshot's own
        # (server-aligned) time, against TxFlow's forward return from that same instant
        g0 = times[0]
        for vname, mids in (("rh", g["rh"][sym]["mid"] if sym in g["rh"] else None),
                            ("bn", g["bn"][sym]["mid"] if sym in g["bn"] else None)):
            if mids is None:
                continue
            for w in (1.0, 5.0):
                k = int(round(w / DT))
                col = []
                for i in pick:
                    j = int(round((tx.ta[i] - g0) / DT))
                    if j - k < 0 or j >= len(mids):
                        col.append(NAN)
                        continue
                    a, b = mids[j - k], mids[j]
                    col.append((b / a - 1) * 1e4 if (a == a and b == b) else NAN)
                sigs[f"{vname}_ret{w}_vs_tx"] = col
        blocks = [int(tx.t[i] // 120) for i in pick]
        res["ic_tx_own"][sym] = ic_table(None, pick, sigs, rets, blocks)
    res["elapsed_s"] = time.time() - t0
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rec")
    ap.add_argument("out")
    ap.add_argument("--stride", type=int, default=STRIDE_DEFAULT)
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--max-min", type=float, default=None, help="use only the first N minutes (testing)")
    a = ap.parse_args()
    t_end = None
    if a.max_min:
        m = D.load_meta(Path(a.rec))
        t_end = m["started"] + a.max_min * 60
    r = study(Path(a.rec), a.stride, a.rebuild, t_end)
    Path(a.out).write_text(json.dumps(r, indent=1, default=lambda o: None))
    print("wrote", a.out, f"{r['elapsed_s']:.0f} s")
