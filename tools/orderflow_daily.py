"""One recorded day: replay the quote-skew variants through the bot's own Engine with YESTERDAY's alpha model,
and collect today's training rows for tomorrow's model. Memory-light (a few hundred MB at most, no grid), so it can
run next to the live bot: single pass, bounded trade-flow windows, compact float arrays.

  fit    <rec-dir> <model.json> [--max-min N]
         replay only; fit the alpha (ridge on 8 order-flow features -> Lighter mid return over the next 5 s) on the
         recording and write the model. Used once, to bootstrap day 1 from an earlier recording.
  day    <rec-dir> <out.json> --model <model.json> --next-model <model.json> [--max-min N]
         replay the variants through the day with that model (which was fitted on EARLIER data only, so every
         number is out of sample), score the model's predictive power on today's rows, write the day's result and
         the model fitted on today for tomorrow.

PUBLIC DATA, offline. Nothing is sent anywhere.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import orderflow_data as D          # noqa: E402
import orderflow_mmsim as M         # noqa: E402
import orderflow_stats as S         # noqa: E402
from lbot import engine as engmod   # noqa: E402

DT_SAMPLE = 0.5                     # alpha training / scoring rows every 0.5 s
H_STEPS = 10                        # 5 s ahead = 10 rows
DAILY_BASES = {"w2_all_g1": M.BASES["w2_all_g1"]}          # the w3 variants (exploratory) are not run daily: CPU
DAILY_TAGS = {"w2_all_g1": ("shift1", "pull95", "shift1_pull95")}


class Rows:
    """Training rows of one market: time, 8 features, Lighter mid."""

    def __init__(self):
        self.t = array("d")
        self.x = array("f")
        self.mid = array("d")

    def add(self, t, x, mid):
        self.t.append(t)
        self.x.extend(x)
        self.mid.append(mid)

    def __len__(self):
        return len(self.t)

    def targets(self):
        """5 s forward mid return in bps for each row (NaN where the row 10 steps later is not ~5 s later)."""
        n = len(self.t)
        y = [float("nan")] * n
        for i in range(n - H_STEPS):
            dt = self.t[i + H_STEPS] - self.t[i]
            if 4.0 <= dt <= 6.5:
                y[i] = (self.mid[i + H_STEPS] / self.mid[i] - 1.0) * 1e4
        return y

    def row(self, i):
        k = len(M.CORE)
        return list(self.x[i * k:(i + 1) * k])


def fit_rows(rows: Rows, ridge: float = 0.05) -> dict | None:
    y = rows.targets()
    k = len(M.CORE)
    xs, ys = [], []
    for i, yy in enumerate(y):
        if yy == yy:
            xs.append(rows.row(i))
            ys.append(yy)
    if len(xs) < 3000:
        return None
    mu = [S.mean([r[j] for r in xs]) for j in range(k)]
    sd = [S.stdev([r[j] for r in xs]) or 1.0 for j in range(k)]
    Z = [[(r[j] - mu[j]) / sd[j] for j in range(k)] for r in xs]
    ym = S.mean(ys)
    beta = S.ols(Z, [v - ym for v in ys], ridge=ridge)
    pred = [sum(b * z for b, z in zip(beta, zr)) for zr in Z]
    ab = sorted(abs(p) for p in pred)
    return {"mu": mu, "sd": sd, "beta": beta, "ym": ym, "n": len(xs), "train_ic": S.spearman(pred, ys),
            "q90": S.quantile(ab, 0.90), "q95": S.quantile(ab, 0.95), "q99": S.quantile(ab, 0.99),
            "pred_sd": S.stdev(pred)}


def score_rows(model: dict, rows: Rows) -> dict | None:
    """Out-of-sample predictive power of a model on a day's rows."""
    y = rows.targets()
    xs, ys, bl = [], [], []
    for i, yy in enumerate(y):
        if yy == yy:
            r = rows.row(i)
            xs.append(sum(b * (v - mu) / sd for b, v, mu, sd in zip(model["beta"], r, model["mu"], model["sd"])))
            ys.append(yy)
            bl.append(int(rows.t[i] // 600))
    if len(xs) < 3000:
        return None
    ic, lo, hi, n, nb = S.ic_with_ci(xs, ys, bl, reps=200)
    idx = sorted(range(len(xs)), key=xs.__getitem__)
    k = max(1, len(idx) // 10)
    edge = (S.mean([ys[i] for i in idx[-k:]]) - S.mean([ys[i] for i in idx[:k]])) / 2.0
    return {"ic": ic, "lo": lo, "hi": hi, "n": n, "decile_edge_bps": edge}


class Throttle:
    """Cap this process at `duty` of one core: sleep when it has used more CPU than duty x wall time. The machine is
    shared with a live bot, so the job is polite instead of relying on a low priority (which starves it entirely)."""

    def __init__(self, duty: float):
        self.duty = duty
        self.w0 = time.perf_counter()
        self.c0 = time.process_time()

    def __call__(self):
        if self.duty >= 1.0:
            return
        wall = time.perf_counter() - self.w0
        cpu = time.process_time() - self.c0
        over = cpu / self.duty - wall
        if over > 0.05:
            time.sleep(min(over, 0.5))


class Sampler:
    def __init__(self, alpha: M.AlphaProvider, markets, throttle: Throttle | None = None):
        self.alpha, self.markets = alpha, markets
        self.rows = {m: Rows() for m in markets}
        self.last_k = None
        self.throttle = throttle

    def __call__(self, tt):
        if self.throttle is not None:
            self.throttle()
        k = int(tt / DT_SAMPLE)
        if k == self.last_k:
            return
        self.last_k = k
        for sym in self.markets:
            x = self.alpha.feats(sym)
            if x is not None and sym in self.alpha.last_mid:
                self.rows[sym].add(tt, x, self.alpha.last_mid[sym])


def replay_day(rec: Path, model: dict | None, max_min: float | None, with_engines: bool, duty: float = 1.0):
    t0 = time.time()
    rp = D.Replay(rec, trim_flows=True)
    M.MARKETS[:] = ["BTC", "ETH", "SOL"]
    ref = M.FastReference(["binance"], 3.0, 12.0, 120.0, 60.0, warm_s=20.0, clock=lambda: rp.t, mode="first")
    rp.on_bn.append(lambda s: ref.update("binance", s, (rp.bn[s]["bid"] + rp.bn[s]["ask"]) / 2, rp.t))
    models = {s: model[s] for s in M.MARKETS} if model else {s: None for s in M.MARKETS}
    for s in M.MARKETS:                                    # a missing model = zero alpha (baseline only)
        if models[s] is None:
            models[s] = {"mu": [0.0] * len(M.CORE), "sd": [1.0] * len(M.CORE), "beta": [0.0] * len(M.CORE),
                         "ym": 0.0, "q90": 1e9, "q95": 1e9, "q99": 1e9, "pred_sd": 0.0, "n": 0, "train_ic": float("nan")}
    alpha = M.AlphaProvider(rp, models, models, float("inf"))
    sampler = Sampler(alpha, M.MARKETS, Throttle(duty))
    folds, variants = [], []
    tmp = tempfile.mkdtemp(prefix="ofday-")
    if with_engines:
        M.VARIANT_TAGS.update(DAILY_TAGS)
        variants = M.variant_defs(DAILY_BASES)
        cfg = M.make_cfg(variants)
        folds.append(M.FoldSet(rp, ref, variants, cfg, "D", -float("inf"), float("inf"), models, alpha.last, tmp))
        tick_s = cfg["tick_ms"] / 1000.0
    else:
        tick_s = 0.2
    orig = M.install_wrapper(alpha) if with_engines else None
    drv = M.Driver(rp, folds, tick_s, None, alpha)
    drv.hook = sampler
    if not with_engines:                                   # fit-only pass: a fold-less driver still needs the tick loop
        class _F:
            t_lo, t_hi, tag, engines, journals, eq_series = -float("inf"), float("inf"), "D", {}, {}, {}
        drv.folds = [_F()]
    meta = D.load_meta(rec)
    t_end = (meta["started"] + max_min * 60) if max_min else None
    try:
        rp.run(drv, t_end=t_end)
    finally:
        if orig is not None:
            engmod.compute_quotes = orig
    span = (sampler.rows[M.MARKETS[0]].t[-1] - sampler.rows[M.MARKETS[0]].t[0]) if len(sampler.rows[M.MARKETS[0]]) > 1 else 0.0
    return rp, drv, folds, variants, sampler, span, time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("fit", "day"))
    ap.add_argument("rec")
    ap.add_argument("out")
    ap.add_argument("--model")
    ap.add_argument("--next-model")
    ap.add_argument("--max-min", type=float, default=None)
    ap.add_argument("--duty", type=float, default=0.5, help="CPU cap as a share of one core (1 = uncapped)")
    a = ap.parse_args()
    rec, out = Path(a.rec), Path(a.out)
    if a.mode == "fit":
        rp, drv, folds, variants, sampler, span, el = replay_day(rec, None, a.max_min, False, a.duty)
        model = {s: fit_rows(sampler.rows[s]) for s in M.MARKETS}
        out.write_text(json.dumps({"source": str(rec), "span_s": span, **model}, default=lambda o: None))
        print("model", {s: (round(m["train_ic"], 3), m["n"]) if m else None for s, m in model.items()}, f"{el:.0f} s")
        return
    model = json.loads(Path(a.model).read_text())
    rp, drv, folds, variants, sampler, span, el = replay_day(rec, model, a.max_min, True, a.duty)
    hours = span / 3600.0
    fs = folds[0]
    res = {"recording": str(rec), "hours": hours, "model_from": model.get("source"), "gaps": drv.gaps,
           "variants": M.summarize([fs], variants, max(span, 1.0)), "ticks": drv.n_ticks, "elapsed_s": el,
           "oos_alpha": {s: score_rows(model[s], sampler.rows[s]) for s in M.MARKETS if model.get(s)},
           "n_rows": {s: len(sampler.rows[s]) for s in M.MARKETS}}
    nxt = {s: fit_rows(sampler.rows[s]) for s in M.MARKETS}
    Path(a.next_model).write_text(json.dumps({"source": str(rec), "span_s": span, **nxt}, default=lambda o: None))
    out.write_text(json.dumps(res, default=lambda o: None))
    print("day", rec.name, f"{hours:.2f} h", "gaps", drv.gaps, f"{el:.0f} s",
          {n: (v["fills"], round(v["pnl_usd"], 2)) for n, v in res["variants"].items()})


if __name__ == "__main__":
    main()
