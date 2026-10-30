r"""XMR premium: does timing the taker entry and exit on the basis pay? (Jenson, 30 Oct: test dn.entry.basis_k = 1 on
the backtest before touching the paper run.)

    .venv\Scripts\python.exe -B tools\xmr_basis_timing.py [--random 300] [--ks 0.5,1,1.5,2]

Events: every entry (sell dYdX) and exit (buy it back) of the bot's rule over the full history (tools/xmr_backtest.py
run_rule2: 84 h EMA entry and exit, N = 48, shortfall budget 0.096 %, Lighter hedge, 1.5x, $1,000 a leg), plus
--random hours (seed 20261030) taken both as an entry and as an exit.
Basis per minute, bps = dYdX order-book mid close (indexer 1-minute candles, cached in data/cache/xmr) / Binance
XMRUSDT close - 1. The bot compares dYdX with Lighter; Lighter's perp tracks the index, so the noisy side is dYdX's
thin book (M for the dYdX path; Binance standing in for Lighter is E). The paper bot's own 30 s dYdX/Lighter basis is
checked the same way at the end.
Rule, the bot's own (BasisEMA + basis_blockers): EMA tau 3600 s with the same variance recursion, 3 h of warm-up; from
the decision minute, fill at the first minute where dev is >= k sd in the order's favour (selling dYdX: dev >= +k sd;
buying it back: dev <= -k sd), else after basis_max_wait_min (60). The XMR band (500 bps) never binds.
Gain per event = basis at the timed fill - basis at the immediate fill (signed for the side), in bps of one leg's
notional, minus one hour of carry when the wait reaches the next hourly funding stamp (an entry misses it; an exit
holds across it). Both fills cross the same half-spread, so it cancels; the mid is not the touch (E).
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import bisect
import json
import math
import random
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xmr_backtest as XB  # noqa: E402

MIN, HOUR = 60_000, 3_600_000
TAU_S, WAIT_MIN, WARM_MIN = 3600.0, 60, 180
GUARD_BPS = 60.0          # config.dn-xmr.example.yaml: no entry while the dYdX book is wider (exits are not guarded)
CACHE = XB.CACHE / "timing_windows.jsonl"
URL = "https://indexer.dydx.trade/v4/candles/perpetualMarkets/XMR-USD"
ROOT = Path(__file__).resolve().parent.parent


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def ms_of(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)


def load_cache() -> dict[int, dict[int, float]]:
    out: dict[int, dict[int, float]] = {}
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            out[int(r["t"])] = {int(k): float(v) for k, v in r["mids"].items()}
    return out


def fetch_window(t: int) -> dict[int, float]:
    """dYdX 1-minute order-book mid closes for [t - 180 min, t + 61 min], newest first in pages of 100."""
    a, to, mids = t - WARM_MIN * MIN, t + (WAIT_MIN + 1) * MIN, {}
    while to >= a:
        q = f"{URL}?resolution=1MIN&limit=100&fromISO={iso(a)}&toISO={iso(to)}"
        for i in range(4):
            try:
                with urllib.request.urlopen(q, timeout=20) as r:
                    cs = json.load(r)["candles"]
                break
            except Exception:  # noqa: BLE001 - public indexer: back off and retry
                time.sleep(2.0 * (i + 1))
        else:
            raise RuntimeError(f"dYdX candles failed for {iso(t)}")
        time.sleep(0.25)
        if not cs:
            break
        for c in cs:
            m = c.get("orderbookMidPriceClose")
            if m not in (None, ""):
                mids[ms_of(c["startedAt"])] = float(m)
        to = min(ms_of(c["startedAt"]) for c in cs) - MIN
    return mids


def simulate(series: list[tuple[float, float]], t_dec: float, side: int, k: float, wait_s: float = WAIT_MIN * 60):
    """series: [(time s, basis bps)] in time order, covering warm-up before t_dec. side +1 = sell dYdX (an entry),
    -1 = buy it back (an exit). Returns (gain bps at the timed fill vs the immediate one, waited s) or None."""
    ema = var = None
    t_prev = None
    b0 = None
    for t, b in series:
        if ema is None:
            ema, var, t_prev = b, 0.0, t
        else:
            a = 1.0 - math.exp(-max(0.0, t - t_prev) / TAU_S)
            d = b - ema
            ema += a * d
            var = (1 - a) * (var + a * d * d)
            t_prev = t
        if t < t_dec:
            continue
        if b0 is None:
            b0 = b
        dev, sd = b - ema, math.sqrt(max(var, 0.0))
        if side * dev >= k * sd or t - t_dec >= wait_s:
            return side * (b - b0), t - t_dec
    return None


def fill_index(series: list[tuple[float, float]], t_dec: float, side: int, k: float, wait_s: float = WAIT_MIN * 60):
    """simulate(), returning (index of the immediate fill, index of the timed fill) instead of the gain."""
    ema = var = t_prev = i0 = None
    for i, (t, b) in enumerate(series):
        if ema is None:
            ema, var, t_prev = b, 0.0, t
        else:
            a = 1.0 - math.exp(-max(0.0, t - t_prev) / TAU_S)
            d = b - ema
            ema += a * d
            var = (1 - a) * (var + a * d * d)
            t_prev = t
        if t < t_dec:
            continue
        if i0 is None:
            i0 = i
        if side * (b - ema) >= k * math.sqrt(max(var, 0.0)) or t - t_dec >= wait_s:
            return i0, i
    return None


def touch_replay(path: Path, ks: list[float]) -> list[str]:
    """The rule triggered on the mid basis (as the bot does), scored at the prices a taker slice gets: an entry sells
    dYdX into its bids and buys Lighter's asks, an exit the reverse (both walked for the recorded slice size). Entries
    are also scored under the bot's spread guard: both fills move to the first second dYdX is at most GUARD_BPS wide."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        x = line.split(",")
        if len(x) < 9 or "" in x[1:9]:
            continue
        t, db, da, lb, la, ds, dbuy, ls, lbuy = (float(v) for v in x[:9])
        rows.append((t, ((db + da) / (lb + la) - 1) * 1e4, (ds / lbuy - 1) * 1e4, (dbuy / ls - 1) * 1e4,
                     (da - db) / (da + db) * 2e4))
    if len(rows) < 2 * 3600:
        return [f"\n{path.name}: only {len(rows)} rows, need 2 h"]
    mid = [(r[0], r[1]) for r in rows]
    ts = [r[0] for r in rows]
    spread = sorted(r[4] for r in rows)

    def guarded(i):
        while i < len(rows) and rows[i][4] > GUARD_BPS:
            i += 1
        return i if i < len(rows) else None

    out = [f"\n## Replay at executable prices: {path.name}\n",
           f"{len(rows)} one-second rows, {(ts[-1] - ts[0]) / 3600:.1f} h; dYdX spread median {spread[len(spread) // 2]:.1f} "
           f"bps, p90 {spread[int(len(spread) * 0.9)]:.1f}; mid basis mean {sum(r[1] for r in rows) / len(rows):+.1f} bps. "
           "A decision every 60 s after 1 h of warm-up.\n",
           "| Side | k | n | Gain at the mid (bps) | Gain at executable prices (bps) | 95% CI (exec) | Better / worse (exec) "
           f"| Exec under the {GUARD_BPS:g} bps entry guard (bps) | dYdX spread at the fill, immediate / timed (bps) | Mean wait (min) |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for side, name, col in ((+1, "entry (sell dYdX, buy Lighter)", 2), (-1, "exit (buy dYdX, sell Lighter)", 3)):
        for kk in ks:
            gm, ge, gg, w, sp = [], [], [], [], []
            t = ts[0] + 3600
            while t + WAIT_MIN * 60 <= ts[-1]:
                i0s = bisect.bisect_left(ts, t - 3 * 3600)
                i1s = bisect.bisect_right(ts, t + WAIT_MIN * 60 + 1)
                r = fill_index(mid[i0s:i1s], t, side, kk)
                if r is not None:
                    a, b = r[0] + i0s, r[1] + i0s
                    gm.append(side * (rows[b][1] - rows[a][1]))
                    ge.append(side * (rows[b][col] - rows[a][col]))
                    w.append(ts[b] - ts[a])
                    sp.append((rows[a][4], rows[b][4]))
                    ga, gb = guarded(a), guarded(b)
                    if side > 0 and ga is not None and gb is not None:
                        gg.append(rows[gb][col] - rows[ga][col])
                t += 60
            if ge:
                s = summarize(list(zip(ge, w)))
                g = summarize([(x, 0.0) for x in gg]) if gg else {"n": 0}
                gtxt = f"{g['mean']:+.2f} +-{g['ci']:.2f}" if g["n"] else "n/a (exits are not guarded)"
                out.append(f"| {name} | {kk:g} | {s['n']} | {sum(gm) / len(gm):+.2f} | {s['mean']:+.2f} | +-{s['ci']:.2f} | "
                           f"{s['better'] * 100:.0f}% / {s['worse'] * 100:.0f}% | {gtxt} | "
                           f"{sum(x for x, _ in sp) / len(sp):.1f} / {sum(y for _, y in sp) / len(sp):.1f} | {s['wait']:.1f} |")
    return out


def basis_series(mids: dict[int, float], D, t: int) -> list[tuple[float, float]]:
    out = []
    for m in sorted(mids):
        i = (m - D.BM0) // MIN
        if 0 <= i < len(D.cl) and D.cl[i] > 0:
            out.append((m / 1000.0, (mids[m] / D.cl[i] - 1.0) * 1e4))
    return out


def paper_log_series(path: Path) -> list[list[tuple[float, float]]]:
    """The paper bot's 30 s status lines: dYdX mid / Lighter mid - 1 (bps), split at gaps over 5 minutes."""
    pat = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ INFO lbot\.dn: dn-paper .*?XMR tx .*?basis ([+\-]?\d+\.\d+)")
    segs, cur, last = [], [], None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = pat.match(line)
        if not m:
            continue
        t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        if last is not None and t - last > 300:
            segs.append(cur)
            cur = []
        cur.append((t, float(m.group(2))))
        last = t
    segs.append(cur)
    return [s for s in segs if s]


def summarize(rows: list[tuple[float, float]]) -> dict:
    g = [r[0] for r in rows]
    n = len(g)
    if not n:
        return {"n": 0}
    mean = sum(g) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in g) / (n - 1)) if n > 1 else 0.0
    return {"n": n, "mean": mean, "ci": 1.96 * sd / math.sqrt(n) if n > 1 else float("nan"),
            "med": sorted(g)[n // 2], "better": sum(1 for x in g if x > 1e-9) / n,
            "worse": sum(1 for x in g if x < -1e-9) / n, "wait": sum(r[1] for r in rows) / n / 60.0,
            "full": sum(1 for r in rows if r[1] >= WAIT_MIN * 60) / n}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--random", type=int, default=300)
    ap.add_argument("--ks", default="0.5,1,1.5,2")
    ap.add_argument("--paper-log", default=str(ROOT / "logs" / "bot-dn-paper-xmr.log"))
    ap.add_argument("--touch", default=None, help="replay a tools/xmr_touch_record.py CSV at executable prices only")
    a = ap.parse_args(argv)
    ks = [float(x) for x in a.ks.split(",")]
    if a.touch:
        text = "\n".join(touch_replay(Path(a.touch), ks)) + "\n"
        (XB.OUT / "basis_timing_touch.md").write_text(text, encoding="utf-8")
        print(text)
        return 0

    D = XB.Data()
    env = XB.Env(D, "lighter", "act")
    P = XB.Params(hedge="lighter", lev=1.5, N=1000.0)
    spec = XB.make_spec(env, ("bot", ("ema", 84), ("ema", 84), 1), {})
    trades, _ = XB.run_rule2(D, env, P, [(env.vf, D.n, 48)], spec)
    carry = [(D.fdA["act"][k] - D.fl[k]) * 1e4 for k in range(D.n)]       # bps per hour, short dYdX / long Lighter
    months = D.days("lighter") / 30.4375
    events = []                                                            # (label, tick, side)
    for tr in trades:
        events.append(("rule entry", tr[0], +1))
        if tr[1] is not None and tr[1] < D.n:
            events.append(("rule exit", tr[1], -1))
    rng = random.Random(20261030)
    lo = env.vf + WARM_MIN // 60 + 1
    for k in sorted(rng.sample(range(lo, D.n - 2), a.random)):
        events.append(("random entry", k, +1))
        events.append(("random exit", k, -1))

    cache = load_cache()
    need = sorted({D.t0 + k * HOUR for _, k, _ in events} - set(cache))
    print(f"{len(trades)} rule trades, {len(events)} events, {len(need)} dYdX windows to fetch", flush=True)
    with CACHE.open("a", encoding="utf-8") as f:
        for i, t in enumerate(need):
            cache[t] = fetch_window(t)
            f.write(json.dumps({"t": t, "mids": cache[t]}) + "\n")
            f.flush()
            if i % 25 == 0:
                print(f"  fetched {i + 1}/{len(need)} ({iso(t)[:16]})", flush=True)

    res: dict[tuple[str, float], list[tuple[float, float]]] = {}
    skipped = 0
    for label, k, side in events:
        t = D.t0 + k * HOUR
        s = basis_series(cache.get(t, {}), D, t)
        if len([x for x in s if x[0] < t / 1000]) < 60 or not any(x[0] == t / 1000 for x in s):
            skipped += 1
            continue
        for kk in ks:
            r = simulate(s, t / 1000.0, side, kk)
            if r is None:
                continue
            g, w = r
            if w >= WAIT_MIN * 60:                                          # crossed the next funding stamp
                g += -carry[k] if side > 0 else carry[k]
            res.setdefault((label, kk), []).append((g, w))

    out = [f"# XMR basis timing (dn.entry.basis_k) on the full history\n",
           f"{len(trades)} trades of the bot's rule over {months:.1f} months (1.5x, $1,000 a leg); {a.random} random "
           f"hours; {skipped} event(s) skipped for missing minutes. Gain = "
           "timed fill vs immediate fill, bps of one leg (positive = timing helped), after the carry a full wait "
           "costs.\n",
           "| Events | k | n | Mean gain (bps) | 95% CI | Median | Better / worse | Mean wait (min) | Waited the full 60 min |",
           "|---|---|---|---|---|---|---|---|---|"]
    for label in ("rule entry", "rule exit", "random entry", "random exit"):
        for kk in ks:
            s = summarize(res.get((label, kk), []))
            if not s["n"]:
                continue
            out.append(f"| {label} | {kk:g} | {s['n']} | {s['mean']:+.2f} | +-{s['ci']:.2f} | {s['med']:+.2f} | "
                       f"{s['better'] * 100:.0f}% / {s['worse'] * 100:.0f}% | {s['wait']:.1f} | {s['full'] * 100:.0f}% |")
    for kk in ks:
        rule = res.get(("rule entry", kk), []) + res.get(("rule exit", kk), [])
        usd = sum(g for g, _ in rule) / 1e4 * P.N
        out.append(f"\nk = {kk:g}: the rule's {len(rule)} entries and exits together gain ${usd:+.2f} over "
                   f"{months:.1f} months = ${usd / months:+.2f} a month at $1,000 a leg")

    lp = Path(a.paper_log)
    if lp.exists():
        segs = paper_log_series(lp)
        out += ["\n## The same rule on the paper bot's own basis (dYdX mid / Lighter mid, 30 s status lines)\n",
                f"{sum(len(s) for s in segs)} samples in {len(segs)} segment(s), "
                f"{datetime.fromtimestamp(segs[0][0][0]).strftime('%d %b %H:%M')} to "
                f"{datetime.fromtimestamp(segs[-1][-1][0]).strftime('%d %b %H:%M')} SGT; a decision every 10 min after "
                "3 h of warm-up, as an entry and as an exit (no carry adjustment).\n",
                "| Side | k | n | Mean gain (bps) | 95% CI | Better / worse | Mean wait (min) |", "|---|---|---|---|---|---|---|"]
        for side, name in ((+1, "entry (sell dYdX)"), (-1, "exit (buy dYdX)")):
            for kk in ks:
                rows = []
                for s in segs:
                    ts = [x[0] for x in s]
                    t = ts[0] + WARM_MIN * 60
                    while t + WAIT_MIN * 60 <= ts[-1]:
                        i0 = bisect.bisect_left(ts, t - WARM_MIN * 60)
                        i1 = bisect.bisect_right(ts, t + WAIT_MIN * 60 + 31)
                        r = simulate(s[i0:i1], t, side, kk)
                        if r is not None:
                            rows.append(r)
                        t += 600
                sm = summarize(rows)
                if sm["n"]:
                    out.append(f"| {name} | {kk:g} | {sm['n']} | {sm['mean']:+.2f} | +-{sm['ci']:.2f} | "
                               f"{sm['better'] * 100:.0f}% / {sm['worse'] * 100:.0f}% | {sm['wait']:.1f} |")
    text = "\n".join(out) + "\n"
    (XB.OUT / "basis_timing.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
