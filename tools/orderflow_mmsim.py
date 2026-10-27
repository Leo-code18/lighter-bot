"""Market-making replay: the bot's OWN Engine and PaperExchange, driven by the raw recording on a virtual
clock, baseline against order-flow skew / pull variants on identical data.

Nothing is sent anywhere. The recording is public market data; fills come from the recorded Lighter-RH tape
through the same paper fill model as the live paper runs (queue position, 300 ms place / cancel delay, trade-
through fills), the quotes come from lbot.engine (unchanged), and the only addition is a wrapper around
lbot.engine.compute_quotes that reads an order-flow alpha (bps, + = expects a rise) and, per variant:
  shift   moves fair by k x alpha (both quotes follow the expected move: bid up / ask up when alpha > 0)
  widen   adds w x alpha_adverse bps to the side the move runs into
  pull    stops quoting the side the move runs into when |alpha| >= a threshold
The alpha is a ridge model of the 5 s forward return on top-of-book / multi-level imbalance, microprice,
trade-flow imbalance and Binance imbalance / microprice / 1 s return. It is fitted on one half of the recording
and the variants quote through the OTHER half (two folds, so every minute is scored out of sample).

  .venv\\Scripts\\python.exe tools\\orderflow_mmsim.py <recording-dir> <out.json> [--max-min N]
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import tempfile
import time
from bisect import bisect_left, bisect_right
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import orderflow_data as D          # noqa: E402
import orderflow_stats as S         # noqa: E402
import orderflow_study as ST        # noqa: E402
from lbot import config as cfgmod   # noqa: E402
from lbot import engine as engmod   # noqa: E402
from lbot.engine import Engine      # noqa: E402
from lbot.paper import PaperExchange  # noqa: E402
from lbot.ratelimit import SlidingWindow  # noqa: E402
from lbot.reference import Reference  # noqa: E402
from lbot.risk import RiskManager   # noqa: E402

CORE = ["rh_imb1", "rh_imb5", "rh_imb25", "rh_micro", "rh_tfi5", "bn_imb1", "bn_micro", "bn_ret1.0"]
MARKETS = ["BTC", "ETH", "SOL"]
ALL = {"fast_move_bps": 1.0, "flow_k": 3.0, "post_fill_bps": 3.0, "post_fill_s": 5.0}
LIM_G1 = {"min_batch_gap_s": 1.0}


# ------------------------------------------------------------------ replay-speed subclasses (same results)
class FastRisk(RiskManager):
    """RiskManager whose STOP-file check is skipped: in a replay there is no operator, and a stat() per tick
    per engine was 11% of the run. Every other check is the bot's own."""

    def stop_file(self) -> bool:
        return False


class FastReference(Reference):
    """Reference with an O(log n) move_bps: the original scans up to 30 s of Binance ticks per call."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._ts: dict = {}
        self._ms: dict = {}

    def update(self, src, sym, mid, t=None):
        t = self.clock() if t is None else t
        if not (mid > 0 and math.isfinite(mid)):
            return
        k = (src, sym)
        self.mid[k] = (mid, t)
        ts = self._ts.setdefault(k, [])
        ms = self._ms.setdefault(k, [])
        ts.append(t)
        ms.append(mid)
        if len(ts) > 6000:                       # trim to the last ~30 s
            cut = bisect_left(ts, t - 30.0)
            del ts[:cut]
            del ms[:cut]

    def move_bps(self, sym, window_s):
        now = self.clock()
        best = 0.0
        for src in self.sources:
            ts = self._ts.get((src, sym))
            if not ts or now - ts[-1] > self.max_age_s:
                continue
            i = bisect_left(ts, now - window_s)
            if i >= len(ts):
                continue
            past = self._ms[(src, sym)][i]
            mv = (self._ms[(src, sym)][-1] - past) / past * 1e4
            if self.mode == "first":
                return mv
            if abs(mv) > abs(best):
                best = mv
        return best


# ------------------------------------------------------------------ alpha
def fit_models(g, lo_i, hi_i, stride=5, h=5.0):
    """Per market ridge fit on grid indices [lo_i, hi_i). Returns {sym: model dict}."""
    models = {}
    for sym in MARKETS:
        idx, sig = ST.build_signals(g, sym, stride, None, 0.0)
        mid = g["rh"][sym]["mid"]
        y = ST.fwd_ret(mid, int(round(h / ST.DT)), idx)
        rows, ys = [], []
        for n, i in enumerate(idx):
            if lo_i <= i < hi_i and y[n] == y[n]:
                r = [sig[k][n] for k in CORE]
                if all(v == v for v in r):
                    rows.append(r)
                    ys.append(y[n])
        if len(rows) < 300:                                   # too little data to fit: a zero model (mechanics tests)
            models[sym] = {"mu": [0.0] * len(CORE), "sd": [1.0] * len(CORE), "beta": [0.0] * len(CORE), "ym": 0.0,
                           "n": len(rows), "train_ic": float("nan"), "q90": 1e9, "q95": 1e9, "q99": 1e9,
                           "pred_sd": 0.0}
            continue
        mu = [S.mean([r[j] for r in rows]) for j in range(len(CORE))]
        sd = [S.stdev([r[j] for r in rows]) or 1.0 for j in range(len(CORE))]
        Z = [[(r[j] - mu[j]) / sd[j] for j in range(len(CORE))] for r in rows]
        ym = S.mean(ys)
        beta = S.ols(Z, [v - ym for v in ys], ridge=0.05)
        pred = sorted(abs(sum(b * z for b, z in zip(beta, zr))) for zr in Z)
        ic = S.spearman([sum(b * z for b, z in zip(beta, zr)) for zr in Z], ys)
        models[sym] = {"mu": mu, "sd": sd, "beta": beta, "ym": ym, "n": len(rows), "train_ic": ic,
                       "q90": S.quantile(pred, 0.90), "q95": S.quantile(pred, 0.95), "q99": S.quantile(pred, 0.99),
                       "pred_sd": S.stdev([sum(b * z for b, z in zip(beta, zr)) for zr in Z])}
    return models


class AlphaProvider:
    """Live (replayed) alpha in bps per market, computed from the same state the engine sees."""

    def __init__(self, rp: D.Replay, models_a: dict, models_b: dict, t_mid: float):
        self.rp = rp
        self.models_a, self.models_b, self.t_mid = models_a, models_b, t_mid   # A quotes before t_mid, B after
        self.hist = {s: deque() for s in rp.bn_syms}
        self.cache: dict[str, tuple] = {}
        self.last: dict[str, tuple] = {}              # sym -> (time, alpha bps) of the latest computation
        self.last_mid: dict[str, float] = {}          # sym -> Lighter mid at the latest feats() call
        rp.on_bn.append(self._bn)

    def _bn(self, sym):
        st = self.rp.bn[sym]
        if st["bid"] == st["bid"] and st["ask"] == st["ask"]:
            h = self.hist[sym]
            h.append((self.rp.t, (st["bid"] + st["ask"]) / 2))
            while len(h) > 2 and h[1][0] < self.rp.t - 3.0:
                h.popleft()

    def feats(self, sym):
        rp = self.rp
        tb, ta = rp.top[sym]
        if not (tb.valid and ta.valid):
            return None
        f = D.feats_from_top(rp.rh_specs[sym], tb.top(25), ta.top(25))
        if f is None:
            return None
        self.last_mid[sym] = (f[0] + f[1]) / 2
        st = rp.bn.get(sym)
        if st is None or st["bid"] != st["bid"] or rp.t - st["t"] > 3.0:
            return None
        bq, aq, b, a = st["bq"], st["aq"], st["bid"], st["ask"]
        mid = (a + b) / 2
        micro = (a * bq + b * aq) / (bq + aq) if bq + aq else mid
        h = self.hist[sym]
        past = None
        for t, m in h:
            if t <= rp.t - 1.0:
                past = m
            else:
                break
        if past is None:
            return None
        fs, fa = rp.rh_flow[sym].window(rp.t, 5)
        return [f[4], f[6], f[8], f[9], (fs / fa if fa > 0 else 0.0), (bq - aq) / (bq + aq) if bq + aq else 0.0,
                (micro - mid) / mid * 1e4, (mid / past - 1) * 1e4]

    def model(self, sym):
        return (self.models_a if self.rp.t < self.t_mid else self.models_b).get(sym)

    def alpha_bps(self, sym) -> float:
        key = round(self.rp.t / 0.1)
        c = self.cache.get(sym)
        if c and c[0] == key:
            return c[1]
        m = self.model(sym)
        x = self.feats(sym) if m else None
        a = 0.0 if x is None else sum(b * (v - mu) / sd for b, v, mu, sd in zip(m["beta"], x, m["mu"], m["sd"]))
        self.cache[sym] = (key, a)
        self.last[sym] = (self.rp.t, a)
        return a


# ------------------------------------------------------------------ engines
class FakeJournal:
    """In-memory journal: counts, and (time, ...) rows for fills and mark-outs so CIs can use time blocks."""

    def __init__(self, clock, alpha_last=None):
        self.clock = clock
        self.alpha_last = alpha_last if alpha_last is not None else {}
        self.fills = []
        self.markouts = []
        self.counts = {}

    def write(self, kind, **d):
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if kind == "fill":
            t = self.clock()
            la = self.alpha_last.get(d.get("sym"))
            alpha = la[1] if la and t - la[0] < 1.0 else None
            self.fills.append((t, d.get("sym"), d.get("side"), d.get("px"), d.get("usd"),
                               d.get("edge_bps"), d.get("imb"), d.get("flow1s"), d.get("refmv250"), alpha))
        elif kind == "markout":
            self.markouts.append((self.clock(), d["sym"], d["h"], d["bps"]))


VARIANT_TAGS = {
    "w5_all_g1": ("shift05", "shift1", "shift2", "widen1", "pull95", "pull90", "shift1_pull95"),
    "w3_all_g1": ("shift1", "pull95", "shift1_pull95"),
    "w2_all_g1": ("shift1", "pull95", "shift1_pull95"),
}
TAG_DEFS = {"shift05": {"of_mode": "shift", "of_k": 0.5}, "shift1": {"of_mode": "shift", "of_k": 1.0},
            "shift2": {"of_mode": "shift", "of_k": 2.0}, "widen1": {"of_mode": "widen", "of_w": 1.0},
            "pull95": {"of_mode": "pull", "of_thr_key": "q95"}, "pull90": {"of_mode": "pull", "of_thr_key": "q90"},
            "shift1_pull95": {"of_mode": "shift_pull", "of_k": 1.0, "of_thr_key": "q95"}}


def variant_defs(bases):
    out = []
    for bname, bq in bases.items():
        out.append({"name": bname, "base": bname, "quote": dict(bq), "limits": dict(LIM_G1)})
        for tag in VARIANT_TAGS.get(bname, ()):
            out.append({"name": f"{bname}+{tag}", "base": bname, "quote": {**bq, **TAG_DEFS[tag]},
                        "limits": dict(LIM_G1)})
    return out


def make_cfg(variants):
    over = {"mode": "paper", "env": "rh", "markets": list(MARKETS),
            "paper": {"variants": [{"name": v["name"], "quote": v["quote"], "limits": v["limits"]}
                                   for v in variants]}}
    if MARKETS == ["LIT"]:        # as config.litrh-paper.yaml: LIT sits further from Binance and its book is quiet
        over["ref"] = {"max_div_bps": 30.0}
        over["risk"] = {"book_stale_s": 20.0}
    cfg = cfgmod._merge(cfgmod.DEFAULTS, over)
    cfg["_root"] = str(ROOT)
    cfgmod.validate(cfg)
    return cfg


def run_sync(coro):
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value
    raise RuntimeError("a tick awaited a real future")


class FoldSet:
    """One set of engines that quote during [t_lo, t_hi) with one alpha model set."""

    def __init__(self, rp, ref, variants, cfg, tag, t_lo, t_hi, models, alpha_last, tmpdir):
        self.tag, self.t_lo, self.t_hi = tag, t_lo, t_hi
        self.models = models
        self.engines = {}
        self.journals = {}
        self.eq_series = {}
        self.models_by_engine = {}
        vc = lambda: rp.t  # noqa: E731
        lat_p = lat_c = 0.3
        specs = {m: rp.rh_specs[m] for m in MARKETS}          # the recording has LIT too; quote only the chosen set
        for i, v in enumerate(variants):
            ex = PaperExchange(rp.rh, specs, cfg["capital_usd"], lat_p, lat_c, 0.0, clock=vc,
                               latency_taker_s=0.4, taker_fee_bps=0.0)
            risk = FastRisk(cfgmod.risk_params(cfg, v), cfg["capital_usd"], specs, Path(tmpdir), clock=vc)
            j = FakeJournal(vc, alpha_last)
            eng = Engine(name=f"{v['name']}@{tag}", cfg=cfg, mode="paper", specs=specs, feed=rp.rh, ref=ref,
                         exchange=ex, risk=risk, journal=j, limiter=SlidingWindow(60, clock=vc),
                         variant={"name": v["name"], "quote": v["quote"], "limits": v["limits"]}, clock=vc,
                         observe_ref=(i == 0))
            rp.rh.on_trades.append(ex.on_trades)
            rp.rh.on_book.append(ex.on_book)
            self.engines[v["name"]] = eng
            self.journals[v["name"]] = j
            self.eq_series[v["name"]] = []


class Driver:
    """Replay consumer: ticks every engine every tick_ms of virtual time inside each fold's window."""

    def __init__(self, rp, folds, tick_s, ref_obs, alpha=None):
        self.rp, self.folds, self.tick = rp, folds, tick_s
        self.alpha = alpha
        self.next_tick = None
        self.next_eq = {}
        self.ref_obs = ref_obs
        self.t_first = None
        self.n_ticks = 0
        self.prev_t = None
        self.hook = None                  # f(tick_time): called once per tick inside a fold window (e.g. a sampler)
        self.gaps = 0

    def before(self, t):
        rp = self.rp
        if self.next_tick is None:
            self.next_tick = (math.floor(t / self.tick) + 1) * self.tick
            self.prev_t = t
            return
        if t - self.prev_t > 30.0:        # recording gap (sleep, restart): there is nothing to replay across it
            self.gaps += 1
            self.next_tick = (math.floor(t / self.tick) + 1) * self.tick
        self.prev_t = t
        while self.next_tick < t:
            tt = self.next_tick
            rp.t = tt
            for fs in self.folds:
                if fs.t_lo <= tt < fs.t_hi:
                    if self.alpha is not None:
                        for sym in MARKETS:
                            self.alpha.alpha_bps(sym)
                    if self.hook is not None:
                        self.hook(tt)
                    for name, eng in fs.engines.items():
                        run_sync(eng.tick())
                        self.n_ticks += 1
                    k = int(tt // 60)
                    if self.next_eq.get(fs.tag) != k:
                        self.next_eq[fs.tag] = k
                        for name, eng in fs.engines.items():
                            eq = eng.ex.equity()
                            fs.eq_series[name].append((tt, eq))
            self.next_tick += self.tick

    def after(self, t, src, sym):
        pass


def install_wrapper(alpha: AlphaProvider):
    """Patch lbot.engine.compute_quotes once; per-variant behaviour comes from keys in the quote dict `q`."""
    orig = engmod.compute_quotes

    def wrapped(spec, fair, best_bid, best_ask, inv_usd, vol_bps, q, max_inv, soft, pull_bid=False, pull_ask=False,
                bid_extra_bps=0.0, ask_extra_bps=0.0, room_usd=None):
        mode = q.get("of_mode")
        if mode:
            a = alpha.alpha_bps(spec.symbol)
            m = alpha.model(spec.symbol)
            if mode in ("shift", "shift_pull"):
                fair = fair * (1.0 + q.get("of_k", 1.0) * a / 1e4)
            if mode == "widen":
                w = q.get("of_w", 1.0)
                if a > 0:
                    ask_extra_bps += w * a
                else:
                    bid_extra_bps += w * (-a)
            if mode in ("pull", "shift_pull") and m is not None:
                thr = m[q.get("of_thr_key", "q95")]
                if a >= thr:
                    pull_ask = True
                elif a <= -thr:
                    pull_bid = True
        return orig(spec, fair, best_bid, best_ask, inv_usd, vol_bps, q, max_inv, soft, pull_bid, pull_ask,
                    bid_extra_bps, ask_extra_bps, room_usd)
    engmod.compute_quotes = wrapped
    return orig


def join_fill_rows(j: "FakeJournal"):
    """[t, sym, side(+1 buy / -1 sell), usd, alpha_bps_before_fill, mo1, mo5, mo30] with the mark-outs matched to
    their fills: per (sym, horizon) they come out in fill order, a stalled one leaves a gap, so match on time."""
    by_sym = {}
    for fl in j.fills:
        by_sym.setdefault(fl[1], []).append(fl)
    mos = {}
    for t, sym, h, bps in j.markouts:
        mos.setdefault((sym, h), []).append((t, bps))
    rows = []
    for sym, fl in by_sym.items():
        fl.sort(key=lambda r: r[0])
        got = {1: {}, 5: {}, 30: {}}
        for h in (1, 5, 30):
            ml = sorted(mos.get((sym, h), []))
            k = 0
            for i, f in enumerate(fl):
                due = f[0] + h
                while k < len(ml) and ml[k][0] < due - 0.05:
                    k += 1
                if k < len(ml) and ml[k][0] - due < 1.5:
                    got[h][i] = ml[k][1]
                    k += 1
        for i, f in enumerate(fl):
            rows.append([round(f[0], 2), sym, 1 if f[2] == "buy" else -1, round(f[4] or 0.0, 2),
                         None if f[9] is None else round(f[9], 3), got[1].get(i), got[5].get(i), got[30].get(i)])
    rows.sort(key=lambda r: r[0])
    return rows


def summarize(fs_list, variants, t_len_s):
    out = {}
    for v in variants:
        name = v["name"]
        mos = {1: [], 5: [], 30: []}
        mo_blocks = {1: {}, 5: {}, 30: {}}
        fill_blocks = {}
        pnl = vol = 0.0
        nf = 0
        edge_sum = edge_n = 0
        max_inv = 0.0
        sent = {"place": 0, "modify": 0, "cancel": 0}
        pulls = {"slow": 0, "fast": 0, "flow": 0}
        eq_inc = []
        by_sym = {}
        rows = []
        for fs in fs_list:
            eng = fs.engines[name]
            j = fs.journals[name]
            marks = {s: b.mid for s, b in eng.feed.books.items() if b.mid}
            pnl += eng.ex.book.net_pnl({s: m for s, m in marks.items() if s in MARKETS})
            vol += eng.ex.book.volume()
            nf += eng.fills_n
            for t, sym, side, px, usd, edge, imb, flow, rm, alpha_f in j.fills:
                k = int(t // 600)
                b = fill_blocks.setdefault(k, [0, 0.0])
                b[0] += 1
                b[1] += usd or 0.0
                d = by_sym.setdefault(sym, [0, 0.0])
                d[0] += 1
                d[1] += usd or 0.0
            for t, sym, h, bps in j.markouts:
                if h in mos:
                    mos[h].append(bps)
                    b = mo_blocks[h].setdefault(int(t // 600), [0, 0.0])
                    b[0] += 1
                    b[1] += bps
            rows.extend(join_fill_rows(j))
            edge_sum += eng.edge_sum
            edge_n += eng.edge_n
            max_inv = max(max_inv, max(eng.max_abs_inv.values()))
            for k in sent:
                sent[k] += eng.sent[k]
            for k in pulls:
                pulls[k] += eng.pulls[k]
            ser = fs.eq_series[name]
            for (t0, e0), (t1, e1) in zip(ser, ser[1:]):
                if e0 is not None and e1 is not None:
                    eq_inc.append((int(t1 // 600), e1 - e0))
        out[name] = {"fills": nf, "volume_usd": vol, "pnl_usd": pnl, "pnl_per_day": pnl / t_len_s * 86400,
                     "pnl_bps_of_volume": (pnl / vol * 1e4) if vol else None,
                     "edge_bps": (edge_sum / edge_n) if edge_n else None,
                     "mo": {str(h): (S.mean(v) if v else None) for h, v in mos.items()},
                     "mo_n": {str(h): len(v) for h, v in mos.items()},
                     "mo_blocks": {str(h): [[k, n, sm] for k, (n, sm) in sorted(b.items())]
                                   for h, b in mo_blocks.items()},
                     "fill_blocks": [[k, n, u] for k, (n, u) in sorted(fill_blocks.items())],
                     "by_market": {s: {"fills": n, "volume_usd": u} for s, (n, u) in by_sym.items()},
                     "fill_rows": rows, "max_abs_inv": max_inv, "sent": sent, "pulls": pulls, "eq_inc": eq_inc,
                     "volume_per_day": vol / t_len_s * 86400}
    return out


def main(rec: Path, outp: Path, max_min: float | None, bases: dict, fold_sel: str = "AB"):
    t0 = time.time()
    meta = D.load_meta(rec)
    g = D.load_grid(rec, ST.DT) if D.have_grid(rec, ST.DT) else D.build_grid(rec, ST.DT, cache=True)
    times = g["times"]
    t_a, t_b = g["t0"] + 60.0, g["t1"]
    if max_min:
        t_b = min(t_b, meta["started"] + max_min * 60)
    t_mid = (t_a + t_b) / 2
    i_mid = bisect_right(list(times[::10]), t_mid) * 10
    print(f"folds: A {t_a:.0f}-{t_mid:.0f}  B {t_mid:.0f}-{t_b:.0f}  ({(t_b - t_a) / 3600:.2f} h)", flush=True)
    N = len(times)
    models_for_A = fit_models(g, i_mid, N)          # A is scored with a model fitted on B
    models_for_B = fit_models(g, 0, i_mid)          # B with a model fitted on A
    for fold, m in (("A", models_for_A), ("B", models_for_B)):
        print(fold, {s: round(v["train_ic"], 3) for s, v in m.items()}, flush=True)

    variants = variant_defs(bases)
    cfg = make_cfg(variants)
    rp = D.Replay(rec)
    ref = FastReference(["binance"], 3.0, 12.0, 120.0, 60.0, warm_s=20.0, clock=lambda: rp.t, mode="first")
    rp.on_bn.append(lambda s: ref.update("binance", s, (rp.bn[s]["bid"] + rp.bn[s]["ask"]) / 2, rp.t))
    alpha = AlphaProvider(rp, models_for_A, models_for_B, t_mid)
    tmp = tempfile.mkdtemp(prefix="ofmm-")
    folds = []
    for tag, lo, hi, models in (("A", t_a, t_mid, models_for_A), ("B", t_mid, t_b, models_for_B)):
        if tag in fold_sel:
            folds.append(FoldSet(rp, ref, variants, cfg, tag, lo, hi, models, alpha.last, tmp))
    orig = install_wrapper(alpha)
    drv = Driver(rp, folds, cfg["tick_ms"] / 1000.0, None, alpha)
    try:
        rp.run(drv, t_end=t_b)
    finally:
        engmod.compute_quotes = orig
    span = sum(fs.t_hi - fs.t_lo for fs in folds)
    res = {"folds": fold_sel, "recording": str(rec), "hours": span / 3600, "fold_split_t": t_mid,
           "alpha_models": {"A": models_for_A, "B": models_for_B}, "bases": bases,
           "variants": summarize(folds, variants, span), "ticks": drv.n_ticks, "elapsed_s": time.time() - t0}
    outp.write_text(json.dumps(res, indent=1, default=lambda o: None))
    print("wrote", outp, f"{res['elapsed_s']:.0f} s", flush=True)
    return res


BASES = {"w5_all_g1": {"half_spread_bps": 5.0, **ALL}, "w3_all_g1": {"half_spread_bps": 3.0, **ALL},
         "w2_all_g1": {"half_spread_bps": 2.0, "min_edge_bps": 1.0, **ALL}}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rec")
    ap.add_argument("out")
    ap.add_argument("--max-min", type=float, default=None)
    ap.add_argument("--folds", default="AB", help="A, B or AB: which half(s) the engines quote through")
    ap.add_argument("--markets", default="BTC,ETH,SOL", help="comma list; LIT alone uses the LIT paper settings")
    ap.add_argument("--base", default=None, help="only this base variant (w5_all_g1 or w3_all_g1)")
    a = ap.parse_args()
    MARKETS[:] = a.markets.split(",")
    bases = {k: v for k, v in BASES.items() if a.base in (None, k)}
    main(Path(a.rec), Path(a.out), a.max_min, bases, a.folds)
