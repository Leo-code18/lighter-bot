"""XMR premium trade backtest: short XMR on dYdX v4, long XMR on Lighter (market 77) or Hyperliquid, delta-neutral.

Research only: public data, no accounts, keys or orders. Plain Python (no numpy).

    python -B tools/xmr_backtest.py fetch        # = xmr_data.py fetch (funding + candles)
    python -B tools/xmr_backtest.py check        # overlap check of the fetched funding vs research/data/funding/*.csv
    python -B tools/xmr_backtest.py coverage     # data coverage + monthly premium + basis tables
    python -B tools/xmr_backtest.py hold         # parameter-free holds (30/60/90 d), liquidations with/without auto-deleverage
    python -B tools/xmr_backtest.py grid         # level-rule grid, both hedge venues
    python -B tools/xmr_backtest.py walk         # walk-forward (train 90 d, test 30 d, step 30 d)
    python -B tools/xmr_backtest.py stress       # stress table on the walk-forward rule and the 90-day hold
    python -B tools/xmr_backtest.py impact       # own-order impact on dYdX's impact-price premium (needs book samples)
    python -B tools/xmr_backtest.py report       # build results.md and README.md from the CSVs
    python -B tools/xmr_backtest.py all          # everything after fetch

Timeline convention (no look-ahead): tick k = hour stamp t_k. The funding rate stamped t_k is paid at t_k to a position held across it.
A decision at tick i uses only data stamped <= t_i and executes at the close of the 1-minute bar starting at t_i (1 minute later);
funding is credited from tick i+1. Exit at tick j: tick-j funding is received (held across it), exit executes on the same bar.

Tags: (M) = measured directly from fetched data; (E) = modelled / estimated (costs, fills, margin behaviour).
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import bisect
import csv
import json
import math
import time
from array import array
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xmr_data as XD  # noqa: E402

OUT = XD.OUT
CACHE = XD.CACHE
ROOT = XD.ROOT
HOUR = 3_600_000
MIN = 60_000
NAN = float("nan")
HPY = 8760.0

# ------------------------------------------------------------------ venue constants (task spec)
VEN = {
    "dydx": dict(fee=5.0e-4, slip=25.0e-4, mmf=0.10, imf=0.20),
    "lighter": dict(fee=0.0, slip=2.6e-4, mmf=0.06, imf=0.10),
    "hl": dict(fee=4.5e-4, slip=0.8e-4, mmf=0.10, imf=0.20),
}
BASIS_RT = 2.0e-4  # per round trip, on notional (taken on the dYdX leg: half at entry, half at exit)
LIQ_FEE = 0.01  # of the liquidated leg's notional (E)
LIQ_EXTRA = 5.0e-4  # extra cost on the surviving leg's forced close
COOL_H = 12
DONOR_KEEP = 0.50  # a donor venue keeps at least 50% of its initial cushion ratio (its own trigger is 40%): avoids ping-pong transfers
MIN_FRAC = 0.20  # ignore transfers smaller than 20% of the recipient's need
H_PAYBACK = 336
GRID_W = (72, 168, 336)
GRID_M = (0.0, 0.10, 0.20)
GRID_N = (12, 24, 48, 96)
TRAIN_DAYS = 90
TEST_DAYS = 30


def one_way(v: str, slip: float) -> float:
    return VEN[v]["fee"] + slip * VEN[v]["slip"]


def rt_cost_nominal(hedge: str) -> float:
    """Round-trip cost used by the rule's thresholds (base slippage; the rule is never re-tuned for stress)."""
    return 2 * (one_way("dydx", 1.0) + one_way(hedge, 1.0)) + BASIS_RT


@dataclass(frozen=True)
class Params:
    hedge: str = "lighter"
    N: float = 1000.0  # notional per leg
    lev: float = 2.0
    buf: float = 1.15
    slip: float = 1.0  # multiplier on the slippage / half-spread parts (fees unchanged)
    delay_min: int = 45  # collateral transfer delay
    xfer_fee: float = 1.0
    adl: bool = False
    entry_delay_h: int = 0
    topup: bool = True
    fdkey: str = "act"  # 'act' | 'med' (rolling 30-day median of dYdX funding)
    wick: float = 0.0  # extra adverse move applied to both legs' margin marks (venue wicks beyond the Binance reference)


# ------------------------------------------------------------------ small helpers
def pct(xs, p):
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return NAN
    i = (n - 1) * p / 100.0
    lo = int(math.floor(i))
    hi = min(lo + 1, n - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def fmt_ts(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def month_key(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m")


def md_table(head, rows) -> str:
    out = ["| " + " | ".join(str(h) for h in head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def f1(x, d=1):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "n/a"
    return f"{x:.{d}f}"


def write_csv(path: Path, head, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows)


def read_csv(path: Path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------ data
def read_funding(path: Path):
    d, ref = {}, {}
    with path.open(newline="") as f:
        for x in csv.DictReader(f):
            ts = int(x["ts_ms"])
            d[ts] = float(x["rate_1h"])
            if x.get("ref_price"):
                ref[ts] = float(x["ref_price"])
    return d, ref


def ffill(raw: dict, t0: int, n: int):
    """hourly list over [t0, t0+n*HOUR) with forward-fill; returns (list, n_missing_after_first_obs)."""
    out = [NAN] * n
    miss = 0
    last = NAN
    first = None
    for k in range(n):
        t = t0 + k * HOUR
        if t in raw:
            last = raw[t]
            if first is None:
                first = k
            out[k] = last
        elif first is not None:
            out[k] = last
            miss += 1
    return out, miss


class Data:
    """Master hourly grid starting at the first Lighter hour; minute arrays from Binance XMRUSDT 1m (the reference price)."""

    def __init__(self):
        fd_raw, fd_ref = read_funding(OUT / "funding_dydx_XMR.csv")
        fl_raw, _ = read_funding(OUT / "funding_lighter_XMR.csv")
        fh_raw, _ = read_funding(OUT / "funding_hl_XMR.csv")
        self.raw = {"dydx": fd_raw, "lighter": fl_raw, "hl": fh_raw}
        self.t0 = min(fl_raw)
        end_f = min(max(fd_raw), max(fl_raw), max(fh_raw))
        self._load_minutes()
        # tick k needs minute mk(k)+60 inside the arrays
        n_by_price = (self.BM0 + (self.nmin - 61) * MIN - self.t0) // HOUR
        self.n = int(min((end_f - self.t0) // HOUR + 1, n_by_price))
        n = self.n
        self.fdA = {}
        self.fdA["act"], self.miss_d = ffill(fd_raw, self.t0, n)
        self.fl, self.miss_l = ffill(fl_raw, self.t0, n)
        self.fh, self.miss_h = ffill(fh_raw, self.t0, n)
        self.fhA = {"lighter": self.fl, "hl": self.fh}
        self.valid_from = {"lighter": 0, "hl": next(k for k in range(n) if self.fh[k] == self.fh[k])}
        self.fdA["med"] = self._rolling_median(fd_raw)
        # block extremes HI/LO[k] over bars mk(k)+1 .. mk(k+1); RB[k] = bound on the trailing-1h range inside block k
        cl, hi, lo = self.cl, self.hi, self.lo
        self.HI, self.LO, self.RB = [], [], []
        for k in range(n - 1):
            a = self.mk(k) + 1
            b = self.mk(k + 1)
            h = max(hi[a : b + 1])
            low = min(lo[a : b + 1])
            self.HI.append(h)
            self.LO.append(low)
            a2 = max(0, a - 59)
            h2 = max(hi[a2 : b + 1])
            l2 = min(lo[a2 : b + 1])
            self.RB.append((h2 - l2) / l2)
        self.HI.append(self.HI[-1])
        self.LO.append(self.LO[-1])
        self.RB.append(self.RB[-1])

    def mk(self, k: int) -> int:
        return (self.t0 + k * HOUR - self.BM0) // MIN

    def _load_minutes(self):
        p = CACHE / "binance_XMRUSDT_1m.csv"
        ta, ha, la, ca = array("q"), array("d"), array("d"), array("d")
        with p.open(newline="") as f:
            r = csv.reader(f)
            next(r)
            for x in r:
                ta.append(int(x[0]))
                ha.append(float(x[2]))
                la.append(float(x[3]))
                ca.append(float(x[4]))
        self.BM0 = ta[0]
        nmin = (ta[-1] - self.BM0) // MIN + 1
        cl = array("d", [0.0]) * nmin
        hi = array("d", [0.0]) * nmin
        lo = array("d", [0.0]) * nmin
        seen = bytearray(nmin)
        for j in range(len(ta)):
            i = (ta[j] - self.BM0) // MIN
            cl[i], hi[i], lo[i] = ca[j], ha[j], la[j]
            seen[i] = 1
        self.gaps = 0
        last = ca[0]
        for i in range(nmin):
            if seen[i]:
                last = cl[i]
            else:
                cl[i] = hi[i] = lo[i] = last
                self.gaps += 1
        del ta, ha, la, ca
        self.cl, self.hi, self.lo, self.nmin = cl, hi, lo, nmin
        # rolling 60-bar high / low ending at minute i
        rmx = array("d", [0.0]) * nmin
        rmn = array("d", [0.0]) * nmin
        dq_h: deque = deque()
        dq_l: deque = deque()
        for i in range(nmin):
            while dq_h and hi[dq_h[-1]] <= hi[i]:
                dq_h.pop()
            dq_h.append(i)
            while dq_l and lo[dq_l[-1]] >= lo[i]:
                dq_l.pop()
            dq_l.append(i)
            if dq_h[0] <= i - 60:
                dq_h.popleft()
            if dq_l[0] <= i - 60:
                dq_l.popleft()
            rmx[i], rmn[i] = hi[dq_h[0]], lo[dq_l[0]]
        self.RMX, self.RMN = rmx, rmn

    def _rolling_median(self, fd_raw: dict):
        """trailing 720 h median of the dYdX funding (stamps <= k, no look-ahead), sliced to the master grid."""
        t_first, t_last = min(fd_raw), max(fd_raw)
        nh = (t_last - t_first) // HOUR + 1
        vals, _ = ffill(fd_raw, t_first, nh)
        win: list = []
        out = []
        for i, v in enumerate(vals):
            bisect.insort(win, v)
            if i >= 720:
                del win[bisect.bisect_left(win, vals[i - 720])]
            m = len(win)
            out.append(win[m // 2] if m % 2 else 0.5 * (win[m // 2 - 1] + win[m // 2]))
        off = (self.t0 - t_first) // HOUR
        return [out[off + k] for k in range(self.n)]

    def days(self, hedge: str) -> float:
        return (self.n - 1 - self.valid_from[hedge]) / 24.0


# ------------------------------------------------------------------ position simulator
class Pos:
    """One delta-neutral position: short dYdX, long the hedge venue. Margin checked every minute where the hourly screen flags risk."""

    __slots__ = ("D", "P", "q", "pe", "cash_d", "cash_h", "C0", "N0", "rcd", "rch", "pend", "n_topups", "n_trims", "fund", "costs",
                 "xfer_fees", "k_in", "k_out", "liq", "done", "net", "mmf_d", "mmf_h", "ow_d", "ow_h", "fdarr", "fharr", "wu", "wd")

    def __init__(self, D: Data, P: Params, k: int):
        self.D, self.P, self.k_in = D, P, k
        c = D.cl[D.mk(k)]
        N = P.N
        self.N0 = N
        self.q = N / c
        self.pe = c
        C = N / P.lev * P.buf
        self.C0 = 2 * C
        self.ow_d = one_way("dydx", P.slip)
        self.ow_h = one_way(P.hedge, P.slip)
        self.mmf_d = VEN["dydx"]["mmf"]
        self.mmf_h = VEN[P.hedge]["mmf"]
        ent_d = self.ow_d * N + BASIS_RT / 2 * N
        ent_h = self.ow_h * N
        self.cash_d = C - ent_d
        self.cash_h = C - ent_h
        self.rcd = (self.cash_d - self.mmf_d * N) / N
        self.rch = (self.cash_h - self.mmf_h * N) / N
        self.pend = []
        self.n_topups = self.n_trims = 0
        self.fund = 0.0
        self.costs = ent_d + ent_h
        self.xfer_fees = 0.0
        self.k_out = k
        self.liq = False
        self.done = False
        self.net = 0.0
        self.fdarr = D.fdA[P.fdkey]
        self.fharr = D.fhA[P.hedge]
        self.wu, self.wd = 1.0 + P.wick, 1.0 - P.wick

    # -- pending transfers
    def _arrive(self, m: int):
        keep = []
        for a in self.pend:
            if a[0] <= m:
                if a[1] == "d":
                    self.cash_d += a[2]
                else:
                    self.cash_h += a[2]
            else:
                keep.append(a)
        self.pend = keep

    def _pend_sum(self) -> float:
        return sum(a[2] for a in self.pend)

    # -- advance block k (bars mk(k)+1..mk(k+1)) and credit funding stamped t_{k+1}
    def advance(self, k: int):
        D, P = self.D, self.P
        m0 = D.mk(k) + 1
        m1 = D.mk(k + 1)
        q, pe = self.q, self.pe
        hi, lo = D.HI[k] * self.wu, D.LO[k] * self.wd
        mmf_d, mmf_h = self.mmf_d, self.mmf_h
        cd = self.cash_d + q * (pe - hi) - mmf_d * q * hi
        ch = self.cash_h + q * (lo - pe) - mmf_h * q * lo
        risk = cd < 0.4 * self.rcd * q * hi or ch < 0.4 * self.rch * q * lo
        if not risk and P.adl:
            xd = (self.cash_d + q * pe) / (q * (1 + mmf_d))
            xh = (q * pe - self.cash_h) / (q * (1 - mmf_h))
            dist = min((xd - hi) / hi, (lo - xh) / lo)
            if dist < 3.0 * max(D.RB[k], 0.015):
                risk = True
        if risk:
            st = self._drill(m0, m1, k)
            if st:
                return st
        elif self.pend:
            self._arrive(m1)
        px = D.cl[m1]
        q = self.q
        fd, fh = self.fdarr[k + 1], self.fharr[k + 1]
        self.cash_d += q * px * fd
        self.cash_h -= q * px * fh
        self.fund += q * px * (fd - fh)
        return None

    def _drill(self, m0: int, m1: int, k: int):
        D, P = self.D, self.P
        cl, hi_a, lo_a = D.cl, D.hi, D.lo
        mmf_d, mmf_h = self.mmf_d, self.mmf_h
        for m in range(m0, m1 + 1):
            if self.pend:
                self._arrive(m)
            q, pe = self.q, self.pe
            hi, lo, c = hi_a[m] * self.wu, lo_a[m] * self.wd, cl[m]
            ed = self.cash_d + q * (pe - hi)
            md = mmf_d * q * hi
            eh = self.cash_h + q * (lo - pe)
            mh = mmf_h * q * lo
            if ed < md or eh < mh:
                return self._liquidate(m, k + 1, ed < md, eh < mh)
            cd, ch = ed - md, eh - mh
            if P.topup:
                td, th = 0.4 * self.rcd * q * hi, 0.4 * self.rch * q * lo
                if cd < td and not any(a[1] == "d" for a in self.pend):
                    need = (ch * hi - cd * lo) / (hi + lo)  # equalise cushion / notional across the two venues
                    sur = ch - DONOR_KEEP * self.rch * q * lo - P.xfer_fee
                    amt = min(need, sur)
                    if amt >= max(5.0, MIN_FRAC * need):
                        self.cash_h -= amt + P.xfer_fee
                        self.xfer_fees += P.xfer_fee
                        self.pend.append([m + max(1, P.delay_min), "d", amt])
                        self.n_topups += 1
                elif ch < th and not any(a[1] == "h" for a in self.pend):
                    need = (cd * lo - ch * hi) / (hi + lo)
                    sur = cd - DONOR_KEEP * self.rcd * q * hi - P.xfer_fee
                    amt = min(need, sur)
                    if amt >= max(5.0, MIN_FRAC * need):
                        self.cash_d -= amt + P.xfer_fee
                        self.xfer_fees += P.xfer_fee
                        self.pend.append([m + max(1, P.delay_min), "h", amt])
                        self.n_topups += 1
            if P.adl:
                R = max((D.RMX[m] - D.RMN[m]) / c, 0.015)
                thr = 3.0 * R
                xd = (self.cash_d + q * pe) / (q * (1 + mmf_d))
                xh = (q * pe - self.cash_h) / (q * (1 - mmf_h))
                if min((xd - c) / c, (c - xh) / c) < thr:
                    tgt = 1.25 * thr
                    e_d = self.cash_d + q * (pe - c)
                    e_h = self.cash_h + q * (c - pe)
                    f_d = e_d / (q * c * ((1 + mmf_d) * (1 + tgt) - 1))
                    f_h = e_h / (q * c * (1 - (1 - mmf_h) * (1 - tgt)))
                    f = min(1.0, f_d, f_h)
                    f = max(f, 0.05)
                    if f < 0.999:
                        t = 1.0 - f
                        cost_d = t * q * c * self.ow_d
                        cost_h = t * q * c * self.ow_h
                        self.cash_d += t * q * (pe - c) - cost_d
                        self.cash_h += t * q * (c - pe) - cost_h
                        self.costs += cost_d + cost_h
                        self.q = q * f
                        self.n_trims += 1
        return None

    def _liquidate(self, m: int, k_out: int, d_hit: bool, h_hit: bool):
        D = self.D
        q, pe = self.q, self.pe
        c = D.cl[m]
        hi, lo = D.hi[m] * self.wu, D.lo[m] * self.wd
        fin_d = fin_h = 0.0
        if d_hit:
            fin_d = max(0.0, self.cash_d + q * (pe - hi) - LIQ_FEE * q * hi)
        else:
            cost = (self.ow_d + LIQ_EXTRA) * q * c
            fin_d = self.cash_d + q * (pe - c) - cost
            self.costs += cost
        if h_hit:
            fin_h = max(0.0, self.cash_h + q * (lo - pe) - LIQ_FEE * q * lo)
        else:
            cost = (self.ow_h + LIQ_EXTRA) * q * c
            fin_h = self.cash_h + q * (c - pe) - cost
            self.costs += cost
        self.net = fin_d + fin_h + self._pend_sum() - self.C0
        self.liq = True
        self.done = True
        self.k_out = k_out
        return "liq"

    def close(self, j: int):
        D = self.D
        c = D.cl[D.mk(j)]
        q, pe = self.q, self.pe
        cost_d = self.ow_d * q * c + BASIS_RT / 2 * q * c
        cost_h = self.ow_h * q * c
        fin_d = self.cash_d + q * (pe - c) - cost_d
        fin_h = self.cash_h + q * (c - pe) - cost_h
        self.costs += cost_d + cost_h
        self.net = fin_d + fin_h + self._pend_sum() - self.C0
        self.done = True
        self.k_out = j

    def cum(self) -> float:
        """realised-cash P&L so far (price P&L of the two legs cancels on one reference price)."""
        return self.cash_d + self.cash_h + self._pend_sum() - self.C0


def run_hold(D: Data, P: Params, k0: int, hold_h: int) -> Pos:
    pos = Pos(D, P, k0)
    for k in range(k0, k0 + hold_h):
        if pos.advance(k) == "liq":
            return pos
    pos.close(k0 + hold_h)
    return pos


# ------------------------------------------------------------------ level rule
class Env:
    """Spread series for one hedge venue / dYdX funding variant, with trailing means and below-level run lengths."""

    def __init__(self, D: Data, hedge: str, fdkey: str = "act"):
        self.D, self.hedge, self.fdkey = D, hedge, fdkey
        self.vf = D.valid_from[hedge]
        fd, fh = D.fdA[fdkey], D.fhA[hedge]
        n = D.n
        ps = [0.0] * (n + 1)
        for k in range(n):
            ps[k + 1] = ps[k] + ((fd[k] - fh[k]) if k >= self.vf else 0.0)
        self.ps = ps
        self.Lc = rt_cost_nominal(hedge) * HPY / H_PAYBACK  # fraction APR
        self._below = {}

    def mean(self, W: int, k: int) -> float:
        return (self.ps[k + 1] - self.ps[k + 1 - W]) / W * HPY

    def below(self, W: int):
        b = self._below.get(W)
        if b is None:
            b = [0] * self.D.n
            run = 0
            for k in range(self.vf + W - 1, self.D.n):
                run = run + 1 if self.mean(W, k) < self.Lc else 0
                b[k] = run
            self._below[W] = b
        return b


def run_rule(D: Data, env: Env, P: Params, segs, record_path: bool = False):
    """segs = [(ka, kb, (W, M, Nh) or None)]; position persists across segments (parameters switch); params None = flat window
    (open position closed at segment start). Last tick (kb-1 of the final segment) closes any open position."""
    trades = []
    pos = None
    cool = -10**9
    pend_entry = None
    realised = 0.0
    path = [] if record_path else None
    last_tick = segs[-1][1] - 1
    vf = env.vf
    delay = P.entry_delay_h
    for ka, kb, prm in segs:
        if prm is not None:
            W, Mm, Nh = prm
            below = env.below(W)
            thr = env.Lc + Mm
        for k in range(ka, kb):
            if pos is not None:
                if pos.advance(k - 1) == "liq":
                    trades.append((pos.k_in, pos.k_out, pos.net, True, pos.n_topups, pos.n_trims, pos.fund, pos.costs))
                    realised += pos.net
                    pos = None
                    cool = k + COOL_H
            if pos is not None:
                if k == last_tick or prm is None or below[k] >= Nh:
                    pos.close(k)
                    trades.append((pos.k_in, pos.k_out, pos.net, False, pos.n_topups, pos.n_trims, pos.fund, pos.costs))
                    realised += pos.net
                    pos = None
                    cool = k + COOL_H
            if pos is None and pend_entry == k:
                pend_entry = None
                if k < last_tick - 1 and prm is not None:
                    pos = Pos(D, P, k)
            if pos is None and pend_entry is None and prm is not None and k >= cool and k < last_tick - 1 and k - W + 1 >= vf:
                if env.mean(W, k) > thr:
                    if delay == 0:
                        pos = Pos(D, P, k)
                    else:
                        pend_entry = k + delay
            if path is not None:
                path.append(realised + (pos.cum() if pos is not None else 0.0))
    return trades, path


def max_drawdown(path) -> float:
    peak = 0.0
    dd = 0.0
    for v in path:
        if v > peak:
            peak = v
        if peak - v > dd:
            dd = peak - v
    return dd


def all_grid():
    return [(W, M, Nh) for W in GRID_W for M in GRID_M for Nh in GRID_N]


# ------------------------------------------------------------------ study functions
def hold_starts(D: Data, hedge: str, hold_h: int, shift_h: int = 0):
    out = []
    first = D.valid_from[hedge]
    for k in range(first, D.n - hold_h):
        if (D.t0 + k * HOUR) % 86_400_000 == shift_h * HOUR % 86_400_000:
            out.append(k)
    return out


def hold_study(D: Data, P: Params, hold_days: int, shift_h: int = 0):
    hold_h = hold_days * 24
    res = []
    for k0 in hold_starts(D, P.hedge, hold_h, shift_h):
        pos = run_hold(D, P, k0, hold_h)
        res.append((k0, pos.net, pos.fund, pos.liq, pos.n_topups, pos.n_trims, pos.costs))
    return res


def walk_windows(D: Data, hedge: str):
    ts = D.valid_from[hedge] + TRAIN_DAYS * 24
    wins = []
    while ts < D.n - 24 * 7:
        te = min(ts + TEST_DAYS * 24, D.n)
        wins.append((ts, te))
        ts = te
    return wins


def walk_forward(D: Data, P: Params, quiet: bool = True):
    env = Env(D, P.hedge, P.fdkey)
    grid = all_grid()
    wins = walk_windows(D, P.hedge)
    sched = []
    info = []
    for ts, te in wins:
        best, bestv = None, 0.0
        for prm in grid:
            tr, _ = run_rule(D, env, P, [(ts - TRAIN_DAYS * 24, ts, prm)])
            v = sum(t[2] for t in tr)
            if v > bestv + 1e-9:
                best, bestv = prm, v
        sched.append((ts, te, best))
        info.append((ts, te, best, bestv))
    trades, path = run_rule(D, env, P, sched, record_path=True)
    return info, trades, path


def study_summary(trades):
    nets = [t[2] for t in trades]
    return dict(n=len(nets), net=sum(nets), liq=sum(1 for t in trades if t[3]), topups=sum(t[4] for t in trades),
                top3=sum(sorted(nets, reverse=True)[:3]), win=(sum(1 for x in nets if x > 0) / len(nets)) if nets else NAN)


# ------------------------------------------------------------------ commands
def cmd_check():
    """overlap check: fetched hourly funding vs the cached research CSVs (24 Apr - 26 Oct 2026)."""
    rows_out = []
    for name, rfile in (("dydx", "dydx"), ("lighter", "lighter"), ("hl", "hl")):
        mine, _ = read_funding(OUT / f"funding_{name}_XMR.csv")
        old = {}
        with (ROOT / "research" / "data" / "funding" / f"{rfile}.csv").open(newline="") as f:
            for x in csv.DictReader(f):
                if x["coin"] == "XMR":
                    old[int(round(int(x["ts_ms"]) / HOUR)) * HOUR] = float(x["rate_1h"])
        common = [t for t in old if t in mine]
        mx = max((abs(mine[t] - old[t]) for t in common), default=NAN)
        ndiff = sum(1 for t in common if abs(mine[t] - old[t]) > 1e-9)
        rows_out.append((name, len(old), len(mine), len(common), ndiff, f"{mx:.2e}", fmt_ts(min(old)), fmt_ts(max(old))))
        print(name, "research rows", len(old), "mine", len(mine), "common", len(common), "differing", ndiff, "max abs diff", mx)
    write_csv(OUT / "check_overlap.csv", ["venue", "research_rows", "fetched_rows", "common_hours", "differing_hours(>1e-9)", "max_abs_diff", "research_first", "research_last"], rows_out)


def cmd_coverage():
    D = Data()
    cov = []
    for name in ("dydx", "lighter", "hl"):
        raw = D.raw[name]
        ts = sorted(raw)
        exp = (ts[-1] - ts[0]) // HOUR + 1
        cov.append((f"{name} funding (M)", fmt_ts(ts[0]), fmt_ts(ts[-1]), len(raw), exp, exp - len(raw)))
    cov.append(("Binance XMRUSDT 1m (M)", fmt_ts(D.BM0), fmt_ts(D.BM0 + (D.nmin - 1) * MIN), D.nmin - D.gaps, D.nmin, D.gaps))
    for fn, lab in ((CACHE / "dydx_XMR-USD_1HOUR.csv", "dYdX candles 1h (M)"), (CACHE / "dydx_XMR-USD_1MIN.csv", "dYdX candles 1m (M)"),
                    (CACHE / "hl_XMR_1h.csv", "HL candles 1h (M)"), (CACHE / "hl_XMR_15m.csv", "HL candles 15m (M)"),
                    (CACHE / "hl_XMR_5m.csv", "HL candles 5m (M)"), (CACHE / "hl_XMR_1m.csv", "HL candles 1m (M)")):
        if fn.exists():
            rows = read_csv(fn)
            t = [int(r["t_ms"]) for r in rows]
            step = {"1HOUR": HOUR, "1MIN": MIN, "1h": HOUR, "15m": 15 * MIN, "5m": 5 * MIN, "1m": MIN}[fn.stem.split("_")[-1]]
            exp = (t[-1] - t[0]) // step + 1
            cov.append((lab, fmt_ts(t[0]), fmt_ts(t[-1]), len(t), exp, exp - len(t)))
    write_csv(OUT / "coverage.csv", ["series", "first", "last", "rows", "expected_rows", "missing"], cov)
    # reference check: venue candles vs the Binance reference over the same bars (does the reference understate venue wicks?)
    ref = []

    def cmp(label, fn, step_min, filt=None):
        if not fn.exists():
            return
        dh, dl, dc = [], [], []
        for r in read_csv(fn):
            if filt and not filt(r):
                continue
            t = int(r["t_ms"])
            a = (t - D.BM0) // MIN
            b = a + step_min - 1
            if a < 0 or b >= D.nmin:
                continue
            dh.append(float(r["high"]) / max(D.hi[a : b + 1]) - 1)
            dl.append(float(r["low"]) / min(D.lo[a : b + 1]) - 1)
            dc.append(float(r["close"]) / D.cl[b] - 1)
        if not dh:
            return
        mu = sum(dc) / len(dc)
        sd = math.sqrt(sum((x - mu) ** 2 for x in dc) / max(1, len(dc) - 1))
        ref.append((label, len(dh), f"{sum(dh) / len(dh) * 1e4:.1f}", f"{pct([abs(x) for x in dh], 95) * 1e4:.1f}", f"{max(dh) * 1e4:.1f}",
                    f"{sum(dl) / len(dl) * 1e4:.1f}", f"{pct([abs(x) for x in dl], 95) * 1e4:.1f}", f"{min(dl) * 1e4:.1f}", f"{mu * 1e4:.1f}", f"{sd * 1e4:.1f}"))

    cmp("HL 1h vs Binance", CACHE / "hl_XMR_1h.csv", 60)
    cmp("HL 15m vs Binance", CACHE / "hl_XMR_15m.csv", 15)
    cmp("HL 5m vs Binance", CACHE / "hl_XMR_5m.csv", 5)
    cmp("HL 1m vs Binance", CACHE / "hl_XMR_1m.csv", 1)
    cmp("dYdX 1h (candles with trades) vs Binance", CACHE / "dydx_XMR-USD_1HOUR.csv", 60, filt=lambda r: int(r["trades"]) > 0)
    cmp("dYdX 1m (candles with trades) vs Binance", CACHE / "dydx_XMR-USD_1MIN.csv", 1, filt=lambda r: int(r["trades"]) > 0)
    write_csv(OUT / "refcheck.csv", ["comparison", "bars", "mean_high_diff_bps", "p95_abs_high_diff_bps", "max_high_diff_bps", "mean_low_diff_bps",
                                    "p95_abs_low_diff_bps", "min_low_diff_bps", "mean_close_diff_bps", "sd_close_diff_bps"], ref)
    # monthly premium (full history of each venue; mean/median of hourly values, annualised %APR)
    months = {}
    allts = set()
    for name in ("dydx", "lighter", "hl"):
        for t in D.raw[name]:
            allts.add(t)
    for t in sorted(allts):
        months.setdefault(month_key(t), []).append(t)
    prem = []
    for mo, ts in sorted(months.items()):
        def vals(name):
            return [D.raw[name][t] for t in ts if t in D.raw[name]]
        d, l, h = vals("dydx"), vals("lighter"), vals("hl")
        sp_l = [D.raw["dydx"][t] - D.raw["lighter"][t] for t in ts if t in D.raw["dydx"] and t in D.raw["lighter"]]
        sp_h = [D.raw["dydx"][t] - D.raw["hl"][t] for t in ts if t in D.raw["dydx"] and t in D.raw["hl"]]
        def mean_apr(x):
            return sum(x) / len(x) * HPY * 100 if x else NAN
        def med_apr(x):
            return pct(x, 50) * HPY * 100 if x else NAN
        prem.append((mo, len(d), mean_apr(d), med_apr(d), mean_apr(l), med_apr(l), mean_apr(h), med_apr(h), mean_apr(sp_l), mean_apr(sp_h),
                     (100.0 * sum(1 for x in sp_l if x > 0) / len(sp_l)) if sp_l else NAN,
                     (100.0 * sum(1 for x in d if x == 0) / len(d)) if d else NAN,
                     pct(d, 90) * HPY * 100 if d else NAN))
    write_csv(OUT / "premium_monthly.csv", ["month", "dydx_hours", "dydx_mean_apr", "dydx_median_apr", "lighter_mean_apr", "lighter_median_apr",
                                           "hl_mean_apr", "hl_median_apr", "spread_dydx_minus_lighter_apr", "spread_dydx_minus_hl_apr",
                                           "pct_hours_dydx_above_lighter", "pct_hours_dydx_zero", "dydx_p90_apr"],
              [[r[0], r[1]] + [f"{x:.2f}" if x == x else "" for x in r[2:]] for r in prem])
    # basis: dYdX 1h orderbook mid close vs Binance close at the same instant; HL 1h close vs Binance
    bas = []
    dy = {int(r["t_ms"]): r for r in read_csv(CACHE / "dydx_XMR-USD_1HOUR.csv")}
    hlc = {int(r["t_ms"]): r for r in read_csv(CACHE / "hl_XMR_1h.csv")}
    per = {}
    for t, r in dy.items():
        mid = r["mid_close"]
        if not mid or t < D.BM0:
            continue
        m = (t + HOUR - D.BM0) // MIN - 1
        if m >= D.nmin or m < 0:
            continue
        b = float(mid) / D.cl[m] - 1.0
        fk = D.raw["dydx"].get(t + HOUR)  # funding stamped at the end of the candle hour
        per.setdefault(month_key(t), []).append((b, fk))
    perh = {}
    for t, r in hlc.items():
        if t < D.BM0:
            continue
        m = (t + HOUR - D.BM0) // MIN - 1
        if m >= D.nmin or m < 0:
            continue
        perh.setdefault(month_key(t), []).append(float(r["close"]) / D.cl[m] - 1.0)
    for mo in sorted(set(per) | set(perh)):
        xs = [b for b, _ in per.get(mo, [])]
        hi_f = [b for b, f in per.get(mo, []) if f is not None and f > 1e-4]
        lo_f = [b for b, f in per.get(mo, []) if f is not None and f <= 1e-4]
        hs = perh.get(mo, [])
        def mean(x):
            return sum(x) / len(x) if x else NAN
        def sd(x):
            if len(x) < 2:
                return NAN
            m = mean(x)
            return math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))
        bas.append((mo, len(xs), mean(xs) * 1e4, sd(xs) * 1e4, mean(hi_f) * 1e4, mean(lo_f) * 1e4, len(hs), mean(hs) * 1e4, sd(hs) * 1e4))
    write_csv(OUT / "basis_monthly.csv", ["month", "dydx_hours", "dydx_mid_minus_binance_mean_bps", "dydx_sd_bps", "mean_bps_when_dydx_funding_gt_1e-4",
                                         "mean_bps_when_funding_le_1e-4", "hl_hours", "hl_close_minus_binance_mean_bps", "hl_sd_bps"],
              [[r[0], r[1]] + [f"{x:.1f}" if x == x else "" for x in r[2:6]] + [r[6]] + [f"{x:.1f}" if x == x else "" for x in r[7:]] for r in bas])
    # how concentrated is the carry? (spread = dYdX - hedge, hourly, whole overlap)
    conc = []
    for name in ("lighter", "hl"):
        o = D.raw[name]
        ks = [t for t in sorted(D.raw["dydx"]) if t in o and t >= min(o)]
        sp = [D.raw["dydx"][t] - o[t] for t in ks]
        tot = sum(sp)
        n = len(sp)
        srt = sorted(sp, reverse=True)
        row = [name, n, f"{tot / n * HPY * 100:.1f}", f"{pct(sp, 50) * HPY * 100:.1f}"]
        for q in (0.05, 0.10, 0.25):
            row.append(f"{100 * sum(srt[: int(n * q)]) / tot:.0f}")
        for days in (90, 30):
            seg = sp[-24 * days :]
            row += [f"{sum(seg) / len(seg) * HPY * 100:.1f}", f"{pct(seg, 50) * HPY * 100:.1f}"]
        row.append(f"{100.0 * sum(1 for x in sp[-24 * 90 :] if x < 0) / len(sp[-24 * 90 :]):.0f}")
        conc.append(row)
    write_csv(OUT / "spike_concentration.csv", ["hedge", "hours", "mean_spread_apr", "median_spread_apr", "top5pct_hours_share_of_carry_pct", "top10pct_hours_share_pct",
                                               "top25pct_hours_share_pct", "last90d_mean_apr", "last90d_median_apr", "last30d_mean_apr", "last30d_median_apr", "last90d_pct_hours_negative"], conc)
    print("coverage, premium_monthly, basis_monthly written; funding gaps (ffilled) dydx/lighter/hl:", D.miss_d, D.miss_l, D.miss_h, "binance minute gaps", D.gaps)
    print("grid:", fmt_ts(D.t0), "ticks", D.n, "valid_from hl", fmt_ts(D.t0 + D.valid_from["hl"] * HOUR))


def dydx_basis_series(D: Data):
    """basis at tick k = dYdX hourly-candle orderbook mid close (candle ending at t_k) / Binance close at t_k - 1; NaN if missing."""
    dy = {int(r["t_ms"]): r["mid_close"] for r in read_csv(CACHE / "dydx_XMR-USD_1HOUR.csv")}
    out = [NAN] * D.n
    for k in range(D.n):
        mid = dy.get(D.t0 + (k - 1) * HOUR)
        if mid:
            m = D.mk(k) - 1
            out[k] = float(mid) / D.cl[m] - 1.0
    return out


HOLD_CFG = [(h, lev, N) for h in ("lighter", "hl") for lev in (1.5, 2.0, 3.0) for N in (1000.0, 1500.0)]


def cmd_hold():
    D = Data()
    bas = dydx_basis_series(D)
    rows, liq_rows, bas_rows, mon_rows = [], [], [], []
    for hedge, lev, N in HOLD_CFG:
        P = Params(hedge=hedge, N=N, lev=lev)
        Pa = replace(P, adl=True)
        for hd in (30, 60, 90):
            res = hold_study(D, P, hd)
            resa = hold_study(D, Pa, hd)
            if not res:
                continue
            nets = [r[1] for r in res]
            coll = 2 * N / lev * P.buf
            months = hd / 30.4375
            rows.append((hedge, N, lev, hd, len(nets), f"{pct(nets, 10):.1f}", f"{pct(nets, 50):.1f}", f"{pct(nets, 90):.1f}", f"{sum(nets) / len(nets):.1f}",
                         f"{100.0 * sum(1 for x in nets if x > 0) / len(nets):.0f}", f"{pct(nets, 50) / months:.1f}", f"{pct(nets, 50) / months / coll * 100:.2f}",
                         f"{pct([r[2] for r in res], 50):.1f}", f"{pct([r[6] for r in res], 50):.1f}",
                         sum(1 for r in res if r[3]), sum(1 for r in resa if r[3]), f"{sum(r[4] for r in res) / len(res):.1f} / {max(r[4] for r in res)}",
                         f"{sum(r[5] for r in resa) / len(resa):.2f}", f"{pct([r[1] for r in resa], 50):.1f}"))
            liq_rows.append((hedge, N, lev, hd, len(res), sum(1 for r in res if r[3]), sum(1 for r in resa if r[3]),
                             sum(1 for r in res if r[4] > 0), f"{pct([r[1] for r in res if r[3]], 50) if any(r[3] for r in res) else float('nan'):.0f}"))
            if lev == 2.0 and N == 1000.0:
                # realised dYdX basis P&L if fills were at the book mid (E: replaces the 2 bps allowance); on the same start dates
                bp = []
                for k0, net, *_ in res:
                    b0, b1 = bas[k0], bas[k0 + hd * 24]
                    if b0 == b0 and b1 == b1:
                        bp.append(N * (b0 - b1))
                if bp:
                    mu = sum(bp) / len(bp)
                    sd = math.sqrt(sum((x - mu) ** 2 for x in bp) / max(1, len(bp) - 1))
                    bas_rows.append((hedge, hd, len(bp), f"{pct(bp, 10):.1f}", f"{pct(bp, 50):.1f}", f"{pct(bp, 90):.1f}", f"{mu:.1f}", f"{sd:.1f}",
                                     f"{pct(nets, 50):.1f}"))
                # by start month (regime dependence)
                bym = {}
                for k0, net, *_ in (res if hd in (30, 90) else []):
                    bym.setdefault(month_key(D.t0 + k0 * HOUR), []).append(net)
                for mo, xs in sorted(bym.items()):
                    mon_rows.append((hedge, hd, mo, len(xs), f"{pct(xs, 50):.1f}", f"{min(xs):.1f}", f"{max(xs):.1f}", f"{100.0 * sum(1 for x in xs if x > 0) / len(xs):.0f}"))
        print("hold", hedge, N, lev, "done", flush=True)
    write_csv(OUT / "hold_results.csv",
              ["hedge", "notional_per_leg", "leverage", "hold_days", "n_starts", "net_p10", "net_p50", "net_p90", "net_mean", "pct_positive",
               "p50_usd_per_month", "p50_pct_per_month_on_collateral", "p50_gross_funding_carry_usd", "p50_costs_usd", "liq_starts",
               "liq_starts_with_adl", "topups_mean_max", "mean_adl_trims", "p50_net_with_adl"], rows)
    write_csv(OUT / "liquidations.csv", ["hedge", "notional_per_leg", "leverage", "hold_days", "n_starts", "liq_no_adl", "liq_with_adl",
                                          "starts_needing_topup", "median_net_of_liquidated"], liq_rows)
    write_csv(OUT / "basis_pnl_holds.csv", ["hedge", "hold_days", "n_starts", "p10", "p50", "p90", "mean", "sd", "p50_net_model"], bas_rows)
    write_csv(OUT / "hold_by_start_month.csv", ["hedge", "hold_days", "start_month", "n_starts", "net_p50", "net_min", "net_max", "pct_positive"], mon_rows)


def cmd_grid():
    D = Data()
    for hedge in ("lighter", "hl"):
        env = Env(D, hedge)
        months = D.days(hedge) / 30.4375
        rows = []
        P2 = Params(hedge=hedge, lev=2.0, N=1000.0)
        P3 = replace(P2, lev=3.0)
        for prm in all_grid():
            tr, path = run_rule(D, env, P2, [(env.vf, D.n, prm)], record_path=True)
            tr3, _ = run_rule(D, env, P3, [(env.vf, D.n, prm)])
            s, s3 = study_summary(tr), study_summary(tr3)
            W, M, Nh = prm
            rows.append((hedge, W, int(M * 100), Nh, f"{s['net'] / months:.2f}", f"{s['net']:.1f}", s["n"], f"{max_drawdown(path):.1f}", s["liq"], s3["liq"],
                         f"{s3['net'] / months:.2f}", f"{s['top3']:.1f}", f"{100 * s['win']:.0f}" if s["n"] else "", f"{sum(t[1] - t[0] for t in tr) / max(1, s['n']):.0f}"))
        write_csv(OUT / f"grid_{hedge}.csv", ["hedge", "W_h", "M_apr_pct", "N_h", "net_usd_per_month_2x", "net_usd_total_2x", "trades", "max_drawdown_usd",
                                              "liq_2x", "liq_3x", "net_usd_per_month_3x", "top3_trades_usd", "win_pct", "avg_hold_h"], rows)
        print("grid", hedge, "done; months", f"{months:.2f}", "Lc", f"{env.Lc * 100:.1f}%APR", flush=True)


def cmd_walk():
    D = Data()
    rows, wrows = [], []
    for hedge in ("lighter", "hl"):
        for lev, N in ((2.0, 1000.0), (1.5, 1000.0), (3.0, 1000.0), (2.0, 1500.0)):
            P = Params(hedge=hedge, lev=lev, N=N)
            info, trades, path = walk_forward(D, P)
            tot = sum(t[2] for t in trades)
            first, last = info[0][0], D.n - 1
            months = (last - first) / 24 / 30.4375
            per = {}
            for tr in trades:
                for i, (ts, te, prm, bv) in enumerate(info):
                    if ts <= tr[1] < te or (i == len(info) - 1 and tr[1] >= te):
                        per[i] = per.get(i, 0.0) + tr[2]
                        break
            s = study_summary(trades)
            wrows_h = []
            for i, (ts, te, prm, bv) in enumerate(info):
                wrows_h.append((hedge, N, lev, fmt_ts(D.t0 + ts * HOUR), fmt_ts(D.t0 + (te - 1) * HOUR), "flat" if prm is None else f"W{prm[0]}/M{int(prm[1] * 100)}/N{prm[2]}",
                                f"{bv:.1f}", f"{per.get(i, 0.0):.1f}"))
            if (lev, N) == (2.0, 1000.0):
                wrows.extend(wrows_h)
            rows.append((hedge, N, lev, len(info), sum(1 for x in info if x[2] is None), s["n"], f"{tot:.1f}", f"{tot / months:.2f}", f"{max_drawdown(path):.1f}",
                         s["liq"], s["topups"], f"{s['top3']:.1f}", f"{tot - s['top3']:.1f}", f"{sum(1 for i in per if per[i] > 0)}", fmt_ts(D.t0 + first * HOUR)))
            print("walk", hedge, lev, N, f"net {tot:.1f} trades {s['n']}", flush=True)
    write_csv(OUT / "walkforward_summary.csv", ["hedge", "notional_per_leg", "leverage", "windows", "flat_windows", "trades", "oos_net_usd", "oos_usd_per_month",
                                                 "max_drawdown_usd", "liquidations", "topups", "top3_usd", "net_without_top3_usd", "positive_windows", "oos_start"], rows)
    write_csv(OUT / "walkforward_windows.csv", ["hedge", "notional_per_leg", "leverage", "test_start", "test_end", "chosen_W/M/N", "train_net_usd", "oos_window_net_usd"], wrows)


def cmd_stress():
    D = Data()
    base = {h: Params(hedge=h, lev=2.0, N=1000.0) for h in ("lighter", "hl")}
    variants = [
        ("base (2x, $1,000, slippage x1, 45-min transfer)", {}),
        ("slippage x2", dict(slip=2.0)),
        ("slippage x4", dict(slip=4.0)),
        ("entry delayed 1 h", dict(entry_delay_h=1)),
        ("entry delayed 6 h", dict(entry_delay_h=6)),
        ("entry delayed 24 h", dict(entry_delay_h=24)),
        ("transfer delay 12 h (wick marking)", dict(delay_min=720)),
        ("no top-ups at all", dict(topup=False)),
        ("leverage 1.5x", dict(lev=1.5)),
        ("leverage 3x", dict(lev=3.0)),
        ("auto-deleverage on", dict(adl=True)),
        ("venue wick add-on 1.5% on both legs", dict(wick=0.015)),
        ("venue wick add-on 3% on both legs", dict(wick=0.03)),
        ("dYdX funding = rolling 30-day median", dict(fdkey="med")),
        ("notional $1,500 per leg", dict(N=1500.0)),
    ]
    rows = []
    for label, kw in variants:
        row = [label]
        for hedge in ("lighter", "hl"):
            P = replace(base[hedge], **kw)
            info, trades, path = walk_forward(D, P)
            s = study_summary(trades)
            months = (D.n - 1 - info[0][0]) / 24 / 30.4375
            hs = hold_study(D, P, 90, shift_h=P.entry_delay_h)
            nets = [r[1] for r in hs]
            row += [f"{s['net']:.0f}", f"{s['net'] / months:.1f}", f"{s['net'] - s['top3']:.0f}", s["n"], s["liq"],
                    f"{pct(nets, 50):.0f}", f"{pct(nets, 10):.0f}", f"{100.0 * sum(1 for x in nets if x > 0) / len(nets):.0f}", sum(1 for r in hs if r[3])]
        rows.append(row)
        print("stress", label, "->", row[1:], flush=True)
    head = ["variant"]
    for h in ("lighter", "hl"):
        head += [f"{h}: WF OOS net $", f"{h}: WF $/month", f"{h}: WF net w/o top-3 $", f"{h}: WF trades", f"{h}: WF liq",
                 f"{h}: hold-90 p50 $", f"{h}: hold-90 p10 $", f"{h}: hold-90 %pos", f"{h}: hold-90 liq starts"]
    write_csv(OUT / "stress.csv", head, rows)


def impact_price(levels, side_notional: float):
    """volume-weighted fill price for selling/buying side_notional USD walking `levels` (list of (price,size) best first); None if too shallow."""
    need = side_notional
    cost = 0.0
    base = 0.0
    for p, s in levels:
        v = p * s
        if v >= need:
            base += need / p
            cost += need
            need = 0.0
            break
        base += s
        cost += v
        need -= v
    if need > 1e-9:
        return None
    return cost / base


def remove_notional(levels, usd: float):
    out = []
    left = usd
    for p, s in levels:
        v = p * s
        if left <= 0:
            out.append((p, s))
        elif v <= left:
            left -= v
        else:
            out.append((p, s - left / p))
            left = 0.0
    return out


def premium(bids, asks, index, impact_usd):
    ib, ia = impact_price(bids, impact_usd), impact_price(asks, impact_usd)
    up = max(0.0, ib - index) if ib is not None else 0.0
    dn = max(0.0, index - ia) if ia is not None else 0.0
    return (up - dn) / index, ib, ia


def cmd_impact():
    p = CACHE / "dydx_books_XMR.jsonl"
    samples = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    rows = []
    for s in samples:
        bids = sorted(((float(b["price"]), float(b["size"])) for b in s["bids"]), reverse=True)
        asks = sorted((float(a["price"]), float(a["size"])) for a in s["asks"])
        idx = float(s["oracle"])
        imf = float(s["imf"])
        usd = 500.0 / imf
        pr0, ib0, ia0 = premium(bids, asks, idx, usd)
        top_bid_usd = bids[0][0] * bids[0][1] if bids else 0
        depth_b = sum(a * b for a, b in bids if a >= idx * 0.995)  # resting USD within 50 bps below the oracle (and anything above it)
        depth_a = sum(a * b for a, b in asks if a <= idx * 1.005)
        row = [s["utc"][:19], f"{idx:.2f}", f"{(bids[0][0] / idx - 1) * 1e4:.1f}", f"{(asks[0][0] / idx - 1) * 1e4:.1f}", f"{top_bid_usd:.0f}", f"{depth_b:.0f}", f"{depth_a:.0f}",
               f"{pr0 / 8 * HPY * 100:.1f}"]
        for rem in (1000.0, 1500.0):
            b2 = remove_notional(bids, rem)
            pr1, _, _ = premium(b2, asks, idx, usd)
            row += [f"{pr1 / 8 * HPY * 100:.1f}", f"{(1 - pr1 / pr0) * 100:.0f}" if pr0 > 1e-12 else "n/a"]
        nf = s.get("next_funding")
        row.append(f"{float(nf) * HPY * 100:.1f}" if nf else "")
        rows.append(row)
    if rows:
        def col(i):
            return [float(r[i]) for r in rows]
        m0, m1, m2 = sum(col(7)) / len(rows), sum(col(8)) / len(rows), sum(col(10)) / len(rows)
        rows.append(["mean of samples", "", "", "", "", "", "", f"{m0:.1f}", f"{m1:.1f}", f"{(1 - m1 / m0) * 100:.0f}" if m0 > 0 else "n/a", f"{m2:.1f}",
                     f"{(1 - m2 / m0) * 100:.0f}" if m0 > 0 else "n/a", f"{sum(col(12)) / len(rows):.1f}"])
    write_csv(OUT / "impact_own_order.csv", ["utc", "oracle", "best_bid_vs_oracle_bps", "best_ask_vs_oracle_bps", "top_bid_level_usd", "bid_usd_within_50bps", "ask_usd_within_50bps",
                                              "premium_apr_pct_now", "after_removing_1000_apr_pct", "pct_premium_removed_1000", "after_removing_1500_apr_pct",
                                              "pct_premium_removed_1500", "dydx_nextFundingRate_apr_pct"], rows)
    for r in rows:
        print(r)


# ------------------------------------------------------------------ exit-timing variants (follow-up, 27 Oct)
EXIT_M = 0.10  # entry margin, fraction APR (10 %APR)
EXIT_NGRID = (12, 24, 48, 96)


def sma_series(env: Env, W: int):
    ps, vf, n = env.ps, env.vf, env.D.n
    out = [None] * n
    for k in range(vf + W - 1, n):
        out[k] = (ps[k + 1] - ps[k + 1 - W]) / W * HPY
    return out


def ema_series(env: Env, tau: float, warm: int = 168):
    """time-weighted EMA of the hourly spread, alpha = 1 - exp(-1/tau); seeded with the SMA of the first `warm` hours."""
    ps, vf, n = env.ps, env.vf, env.D.n
    fd, fh = env.D.fdA[env.fdkey], env.D.fhA[env.hedge]
    a = 1.0 - math.exp(-1.0 / tau)
    out = [None] * n
    k0 = vf + warm - 1
    e = (ps[k0 + 1] - ps[k0 + 1 - warm]) / warm
    out[k0] = e * HPY
    for k in range(k0 + 1, n):
        e += a * ((fd[k] - fh[k]) - e)
        out[k] = e * HPY
    return out


# (label, entry series, exit series, budget multiple of B1 [0 = none])
EXIT_VARIANTS = [
    ("1 base: SMA168 entry + exit, N=48", ("sma", 168), ("sma", 168), 0),
    ("2 EMA tau 84 h entry + exit, N=48", ("ema", 84), ("ema", 84), 0),
    ("3a entry SMA168, exit SMA24, N=48", ("sma", 168), ("sma", 24), 0),
    ("3b entry SMA168, exit SMA72, N=48", ("sma", 168), ("sma", 72), 0),
    ("4a variant 1 + shortfall budget B=0.096%", ("sma", 168), ("sma", 168), 1),
    ("4b variant 1 + shortfall budget B=0.192%", ("sma", 168), ("sma", 168), 2),
    ("4c variant 3a (24 h) + budget B=0.096%", ("sma", 168), ("sma", 24), 1),
    ("4d variant 3a (24 h) + budget B=0.192%", ("sma", 168), ("sma", 24), 2),
]


def make_spec(env: Env, v, cache: dict):
    def get(kind):
        if kind not in cache:
            cache[kind] = sma_series(env, kind[1]) if kind[0] == "sma" else ema_series(env, kind[1])
        return cache[kind]
    b1 = env.Lc / HPY * 100.0 * 48  # level x 48 h, in % of notional (0.096 %)
    return dict(ent=get(v[1]), exit=get(v[2]), M=EXIT_M, B=(b1 * v[3] if v[3] else 0.0))


def run_rule2(D: Data, env: Env, P: Params, segs, spec, record_path: bool = False, open_at: int | None = None):
    """Like run_rule, but entry and exit use separate series. The exit counts consecutive hours below the cost level (from entry) and,
    if spec['B'] > 0, also exits once the summed shortfall (level - exit mean, in % of notional per hour, over the current run below) reaches B."""
    ent, ex, B = spec["ent"], spec["exit"], spec["B"]
    Lc = env.Lc
    thr = Lc + spec["M"]
    trades, pos = [], None
    cool, pend_entry, realised = -10**9, None, 0.0
    path = [] if record_path else None
    last_tick = segs[-1][1] - 1
    delay = P.entry_delay_h
    below_n, short = 0, 0.0
    for ka, kb, Nh in segs:
        for k in range(ka, kb):
            if pos is not None:
                if pos.advance(k - 1) == "liq":
                    trades.append((pos.k_in, pos.k_out, pos.net, True, pos.n_topups, pos.n_trims, pos.fund, pos.costs))
                    realised += pos.net
                    pos = None
                    cool = k + COOL_H
            if pos is not None:
                m = ex[k]
                if m is not None and m < Lc:
                    below_n += 1
                    short += (Lc - m) / HPY * 100.0
                else:
                    below_n, short = 0, 0.0
                if k == last_tick or Nh is None or below_n >= Nh or (B and short >= B):
                    pos.close(k)
                    trades.append((pos.k_in, pos.k_out, pos.net, False, pos.n_topups, pos.n_trims, pos.fund, pos.costs))
                    realised += pos.net
                    pos = None
                    cool = k + COOL_H
            if pos is None and open_at is not None and k == open_at:
                pos = Pos(D, P, k)
                below_n, short = 0, 0.0
            if pos is None and pend_entry == k:
                pend_entry = None
                if k < last_tick - 1 and Nh is not None:
                    pos = Pos(D, P, k)
                    below_n, short = 0, 0.0
            if pos is None and pend_entry is None and Nh is not None and k >= cool and k < last_tick - 1:
                e = ent[k]
                if e is not None and e > thr:
                    if delay == 0:
                        pos = Pos(D, P, k)
                        below_n, short = 0, 0.0
                    else:
                        pend_entry = k + delay
            if path is not None:
                path.append(realised + (pos.cum() if pos is not None else 0.0))
    return trades, path


def wf2(D: Data, P: Params, env: Env, spec, fixed_n: int | None):
    wins = walk_windows(D, P.hedge)
    chosen = []
    if fixed_n is not None:
        trades, _ = run_rule2(D, env, P, [(wins[0][0], D.n, fixed_n)], spec)
    else:
        sched = []
        for ts, te in wins:
            best, bv = None, 0.0
            for nh in EXIT_NGRID:
                tr, _ = run_rule2(D, env, P, [(ts - TRAIN_DAYS * 24, ts, nh)], spec)
                v = sum(t[2] for t in tr)
                if v > bv + 1e-9:
                    best, bv = nh, v
            sched.append((ts, te, best))
            chosen.append(best)
        trades, _ = run_rule2(D, env, P, sched, spec)
    months = (D.n - 1 - wins[0][0]) / 24 / 30.4375
    return sum(t[2] for t in trades), months, chosen, trades


def cmd_exit():
    D = Data()
    hedge = "lighter"
    rows = []
    for lev in (2.0, 1.5):
        P = Params(hedge=hedge, lev=lev, N=1000.0)
        env = Env(D, hedge, "act")
        cache: dict = {}
        months = D.days(hedge) / 30.4375
        for v in EXIT_VARIANTS:
            spec = make_spec(env, v, cache)
            tr, path = run_rule2(D, env, P, [(env.vf, D.n, 48)], spec, record_path=True)
            s = study_summary(tr)
            net_f, mo_w, chosen, _ = wf2(D, P, env, spec, None)
            net_x, mo_x, _, _ = wf2(D, P, env, spec, 48)
            hold = sum(t[1] - t[0] for t in tr) / max(1, len(tr))
            rows.append((v[0], lev, f"{s['net'] / months:.2f}", f"{s['net']:.1f}", f"{net_f / mo_w:.2f}", "/".join(str(c) if c else "flat" for c in chosen),
                         f"{net_x / mo_x:.2f}", f"{(s['net'] - s['top3']) / months:.2f}", s["n"], f"{max_drawdown(path):.1f}", f"{hold:.0f}", s["liq"]))
            print("exit", lev, v[0], rows[-1][2:], flush=True)
    write_csv(OUT / "exit_variants.csv", ["variant", "leverage", "full_history_net_usd_per_month", "full_history_net_usd_total", "wf_oos_usd_per_month_N_rechosen",
                                        "wf_chosen_N_per_window", "oos_period_usd_per_month_N48_fixed", "full_history_ex_top3_usd_per_month", "trades", "max_drawdown_usd",
                                        "avg_hold_h", "liquidations"], rows)
    # ---- 5. synthetic collapse injected at 20 random dates when the base rule is holding
    P = Params(hedge=hedge, lev=2.0, N=1000.0)
    env0 = Env(D, hedge, "act")
    spec0 = make_spec(env0, EXIT_VARIANTS[0], {})
    tr0, _ = run_rule2(D, env0, P, [(env0.vf, D.n, 48)], spec0)
    import random
    rnd = random.Random(20261027)
    elig = [k for t in tr0 for k in range(t[0] + 24, t[1] - 24) if k + 721 < D.n - 1]
    dates = sorted(rnd.sample(elig, 20))
    base_fd = D.fdA["act"]
    fl = D.fhA[hedge]
    collapses = [("a: dYdX funding = Lighter's, 10 d", None), ("b: dYdX funding -0.01 %/h, 10 d", -1.0e-4), ("c: dYdX funding -0.03 %/h, 10 d", -3.0e-4)]
    res = {}  # (variant label, collapse label) -> list of (hours to exit, funding P&L until exit, cost vs no collapse over 30 d)
    base_net = {}
    base_cache = {}
    for clab, val in collapses:
        for t in dates:
            mod = list(base_fd)
            for k in range(t, min(D.n, t + 240)):
                mod[k] = fl[k] if val is None else val
            D.fdA["inj"] = mod
            envi = Env(D, hedge, "inj")
            Pi = replace(P, fdkey="inj")
            cache_i: dict = {}
            for v in EXIT_VARIANTS:
                spec_i = make_spec(envi, v, cache_i)
                tri, _ = run_rule2(D, envi, Pi, [(t, t + 720, 48)], spec_i, open_at=t)
                key = (v[0], t)
                if key not in base_net:
                    spec_b = make_spec(env0, v, base_cache.setdefault(v[0], {}))
                    trb, _ = run_rule2(D, env0, P, [(t, t + 720, 48)], spec_b, open_at=t)
                    base_net[key] = sum(x[2] for x in trb)
                first = tri[0]
                res.setdefault((v[0], clab), []).append((first[1] - t, first[6], base_net[key] - sum(x[2] for x in tri)))
        print("collapse", clab, "done", flush=True)
    crow = []
    for (vl, cl), lst in res.items():
        hrs = [x[0] for x in lst]
        paid = [max(0.0, -x[1]) for x in lst]
        crow.append((vl, cl, len(lst), f"{sum(hrs) / len(hrs):.0f}", f"{pct(hrs, 50):.0f}", f"{max(hrs)}", sum(1 for h in hrs if h <= 240),
                     f"{sum(paid) / len(paid):.2f}", f"{sum(x[2] - p_ for x, p_ in zip(lst, paid)) / len(lst):.2f}", f"{sum(x[2] for x in lst) / len(lst):.2f}",
                     f"{max(x[2] for x in lst):.2f}"))
    crow.sort(key=lambda r: (r[1], r[0]))
    write_csv(OUT / "exit_collapse.csv", ["variant", "collapse", "n_dates", "hours_to_exit_mean", "hours_to_exit_median", "hours_to_exit_max", "exited_within_10d",
                                         "paid_funding_bleed_until_exit_usd_mean", "forgone_and_fees_usd_mean", "total_cost_vs_no_collapse_30d_usd_mean",
                                         "total_cost_vs_no_collapse_30d_usd_max"], crow)
    (CACHE / "exit_dates.txt").write_text(", ".join(fmt_ts(D.t0 + k * HOUR) for k in dates), encoding="utf-8")
    print("injection dates:", ", ".join(fmt_ts(D.t0 + k * HOUR) for k in dates))


# ------------------------------------------------------------------ report
def table_from_csv(name: str, cols=None, head=None, fmt=None):
    rows = read_csv(OUT / name)
    if not rows:
        return "(no data)"
    keys = cols or list(rows[0].keys())
    return md_table(head or keys, [["-" if r[k] == "nan" else r[k] for k in keys] for r in rows])


def cmd_report():
    parts = []
    A = parts.append
    A("## 1. Data coverage (M)\n")
    A(table_from_csv("coverage.csv", head=["series", "first hour (UTC)", "last hour (UTC)", "rows", "expected", "missing"]))
    A("\nFunding rows are hourly, `rate_1h` = fraction per hour, positive = longs pay. Missing hours inside a venue's range are forward-filled in the simulation (count above). "
      "Fetched series equal the cached research series on the overlap:\n")
    if (OUT / "check_overlap.csv").exists():
        A(table_from_csv("check_overlap.csv", head=["venue", "research rows (XMR)", "fetched rows", "common hours", "differing (>1e-9)", "max abs diff", "research first", "research last"]))
    A("\n## 2. Premium by month, %APR (M)\n")
    A("Mean / median of the hourly funding annualised (hourly x 8760). Spread = dYdX minus the hedge venue, same hours. "
      "dYdX has the longest history; Lighter (market 77) starts 8 Sep 2025; Hyperliquid 15 Jan 2026; dYdX 4 Jul 2024.\n")
    A(table_from_csv("premium_monthly.csv", head=["month", "dYdX hours", "dYdX mean", "dYdX median", "Lighter mean", "Lighter median", "HL mean", "HL median",
                                                 "spread vs Lighter", "spread vs HL", "% hrs dYdX > Lighter", "% hrs dYdX = 0", "dYdX p90"]))
    A("\nBasis, dYdX order-book mid at the hour close minus Binance XMRUSDT at the same instant, and Hyperliquid 1h close minus Binance (bps, M):\n")
    A(table_from_csv("basis_monthly.csv", head=["month", "dYdX hrs", "dYdX mean bps", "dYdX sd bps", "mean when dYdX funding > 1e-4/h", "mean when <= 1e-4/h", "HL hrs", "HL mean bps", "HL sd bps"]))
    if (OUT / "spike_concentration.csv").exists():
        A("\nHow concentrated the carry is (spread = dYdX - hedge, hourly, whole overlap; %APR; M):\n")
        A(table_from_csv("spike_concentration.csv", head=["hedge", "hours", "mean spread", "median spread", "top 5% of hours = % of carry", "top 10% hours", "top 25% hours",
                                                          "last 90 d mean", "last 90 d median", "last 30 d mean", "last 30 d median", "% hours negative, last 90 d"]))
    if (OUT / "refcheck.csv").exists():
        A("\nWick reference check: venue candle extremes versus the Binance XMRUSDT reference over the same bars, bps (M). Positive high diff = the venue printed a higher high than Binance; "
          "negative low diff = a lower low:\n")
        A(table_from_csv("refcheck.csv", head=["comparison", "bars", "mean high diff", "p95 abs high diff", "max high diff", "mean low diff", "p95 abs low diff", "min low diff", "mean close diff", "sd close diff"]))
    if (OUT / "hold_results.csv").exists():
        A("\n## 3. Parameter-free hold: open at every daily start, hold 30/60/90 days, one round trip, taker fills (E)\n")
        A("Net $ after funding, modelled costs (dYdX 5 bps + 25 bps half-spread; Lighter 2.6 bps; HL 4.5 + 0.8 bps; 2 bps basis), top-ups and liquidations. Starts overlap, so "
          "% positive is over overlapping windows (effective independent samples = days of history / hold). Capital = 2 x notional / leverage x 1.15.\n")
        A(table_from_csv("hold_results.csv", cols=["hedge", "notional_per_leg", "leverage", "hold_days", "n_starts", "net_p10", "net_p50", "net_p90", "pct_positive",
                                                   "p50_usd_per_month", "p50_pct_per_month_on_collateral", "p50_gross_funding_carry_usd", "p50_costs_usd", "liq_starts", "liq_starts_with_adl", "topups_mean_max", "p50_net_with_adl"],
                         head=["hedge", "$/leg", "lev", "hold d", "starts", "p10 $", "p50 $", "p90 $", "% pos", "p50 $/mo", "p50 %/mo on collateral", "p50 gross carry $ (M)", "p50 cost $", "liq starts", "liq starts + ADL", "top-ups mean / max", "p50 net with ADL $"]))
        if (OUT / "hold_by_start_month.csv").exists():
            A("\nHold P&L by start month (2x, $1,000/leg; regime dependence; E):\n")
            A(table_from_csv("hold_by_start_month.csv", head=["hedge", "hold d", "start month", "starts", "p50 net $", "min $", "max $", "% pos"]))
        if (OUT / "basis_pnl_holds.csv").exists():
            A("\nRealised dYdX basis P&L over the same holds if fills were at the book mid ($, 2x, $1,000; replaces the 2 bps allowance; M for the basis path, E as P&L):\n")
            A(table_from_csv("basis_pnl_holds.csv", cols=["hedge", "hold_days", "n_starts", "p10", "p50", "p90", "mean", "sd"],
                             head=["hedge", "hold d", "starts", "p10", "p50", "p90", "mean", "sd"]))
    for hedge in ("lighter", "hl"):
        fn = f"grid_{hedge}.csv"
        if (OUT / fn).exists():
            A(f"\n## 4{'a' if hedge == 'lighter' else 'b'}. Level-rule grid, hedge = {'Lighter' if hedge == 'lighter' else 'Hyperliquid'}, full history, 2x, $1,000/leg (E)\n")
            A("Enter when the trailing-W mean spread (dYdX - hedge, annualised) > round-trip cost x 8760/336 + M; exit when it has stayed below the cost level for N hours; 12 h cooldown. "
              "Net $/month over the whole valid history; max drawdown on the hourly cumulative P&L.\n")
            A(table_from_csv(fn, cols=["W_h", "M_apr_pct", "N_h", "net_usd_per_month_2x", "trades", "max_drawdown_usd", "liq_2x", "liq_3x", "net_usd_per_month_3x", "top3_trades_usd", "win_pct", "avg_hold_h"],
                             head=["W h", "M %APR", "N h", "net $/mo (2x)", "trades", "max DD $", "liq 2x", "liq 3x", "net $/mo (3x)", "top-3 trades $", "win %", "avg hold h"]))
    if (OUT / "walkforward_summary.csv").exists():
        A("\n## 5. Walk-forward, stitched out-of-sample (train 90 d, choose W/M/N on net $, apply to next 30 d, step 30 d; flat if no combination made money in train) (E)\n")
        A(table_from_csv("walkforward_summary.csv", cols=["hedge", "notional_per_leg", "leverage", "oos_start", "windows", "flat_windows", "trades", "oos_net_usd", "oos_usd_per_month",
                                                           "max_drawdown_usd", "liquidations", "topups", "top3_usd", "net_without_top3_usd", "positive_windows"],
                         head=["hedge", "$/leg", "lev", "OOS start", "windows", "flat", "trades", "OOS net $", "$/mo", "max DD $", "liq", "top-ups", "top-3 $", "net w/o top-3 $", "pos windows"]))
        A("\nPer-window detail at 2x, $1,000/leg:\n")
        A(table_from_csv("walkforward_windows.csv", cols=["hedge", "test_start", "test_end", "chosen_W/M/N", "train_net_usd", "oos_window_net_usd"],
                         head=["hedge", "test start", "test end", "chosen W/M/N", "train net $", "OOS window net $"]))
    if (OUT / "stress.csv").exists():
        A("\n## 6. Stress (walk-forward rule and 90-day hold; 2x, $1,000/leg unless stated) (E)\n")
        rows = read_csv(OUT / "stress.csv")
        keys = list(rows[0].keys())
        A(md_table(keys, [[r[k] for k in keys] for r in rows]))
    if (OUT / "exit_variants.csv").exists():
        A("\n## 6b. Exit timing (follow-up, 27 Oct 2026; later section numbers unchanged) (E)\n")
        nf = CACHE / "exit_note.md"
        if nf.exists():
            A(nf.read_text(encoding="utf-8"))
        rows = read_csv(OUT / "exit_variants.csv")
        A("\nExit variants, entry W168 / M10, Lighter hedge, $1,000/leg:\n")
        A(md_table(["variant", "lev", "full-history net $/mo", "WF OOS $/mo (N re-chosen)", "OOS period $/mo (N=48 fixed)", "full-history ex-top-3 $/mo", "trades", "max DD $", "avg hold h", "liq"],
                   [[r["variant"], r["leverage"], r["full_history_net_usd_per_month"], r["wf_oos_usd_per_month_N_rechosen"], r["oos_period_usd_per_month_N48_fixed"],
                     r["full_history_ex_top3_usd_per_month"], r["trades"], r["max_drawdown_usd"], r["avg_hold_h"], r["liquidations"]] for r in rows]))
        if (OUT / "exit_collapse.csv").exists():
            crows = read_csv(OUT / "exit_collapse.csv")
            A("\nSynthetic collapse injected at 20 random held dates, 2x, $1,000/leg (hours from injection to exit; $ per $1,000 leg, mean of 20; E):\n")
            A(md_table(["collapse", "variant", "hours to exit mean / median / max", "exited within 10 d", "paid (bleed) $", "forgone + fees $", "total cost $ (mean / max)"],
                       [[r["collapse"], r["variant"], f"{r['hours_to_exit_mean']} / {r['hours_to_exit_median']} / {r['hours_to_exit_max']}", r["exited_within_10d"],
                         r["paid_funding_bleed_until_exit_usd_mean"], r["forgone_and_fees_usd_mean"],
                         f"{r['total_cost_vs_no_collapse_30d_usd_mean']} / {r['total_cost_vs_no_collapse_30d_usd_max']}"] for r in crows]))
    if (OUT / "liquidations.csv").exists():
        A("\n## 7. Liquidations on the 90-day and shorter holds, with and without auto-deleverage (E)\n")
        A(table_from_csv("liquidations.csv", head=["hedge", "$/leg", "lev", "hold d", "starts", "liq, no ADL", "liq, with ADL", "starts needing a top-up", "median net of liquidated $"]))
    if (OUT / "impact_own_order.csv").exists():
        A("\n## 8. Own-order impact on the dYdX impact-price premium (M)\n")
        A("Impact notional = 500 / IMF = $2,500; premium = (max(0, impact bid - oracle) - max(0, oracle - impact ask)) / oracle, funding = premium / 8 per hour. Our short market sell consumes the top bids.\n")
        A(table_from_csv("impact_own_order.csv", head=["UTC", "oracle", "best bid vs oracle bps", "best ask vs oracle bps", "top bid level $", "bid $ within 50 bps", "ask $ within 50 bps", "premium %APR now",
                                                      "after -$1,000 bids", "% removed", "after -$1,500 bids", "% removed", "dYdX nextFundingRate %APR"]))
    body = "\n".join(parts)
    (OUT / "results.md").write_text("# XMR premium backtest: result tables\n\n" + body + "\n", encoding="utf-8")
    head = CACHE / "readme_head.md"
    tail = CACHE / "conclusions.md"
    h = head.read_text(encoding="utf-8") if head.exists() else "# XMR premium trade backtest\n"
    t = tail.read_text(encoding="utf-8") if tail.exists() else ""
    (OUT / "README.md").write_text(h + "\n" + body + "\n\n" + t + "\n", encoding="utf-8")
    print("results.md, README.md written")


def cmd_selftest():
    """accounting identity on real data: net = funding - costs - transfer fees (price P&L of the two legs cancels on one reference price),
    unless a leg is liquidated; plus a flat-price sanity run."""
    D = Data()
    import random
    rnd = random.Random(7)
    bad = 0
    nliq = 0
    for hedge in ("lighter", "hl"):
        for lev in (1.5, 3.0, 5.0):
            for adl in (False, True):
                P = Params(hedge=hedge, lev=lev, adl=adl)
                for _ in range(25):
                    k0 = rnd.randint(D.valid_from[hedge], D.n - 24 * 40)
                    pos = run_hold(D, P, k0, 24 * 30)
                    if pos.liq:
                        nliq += 1
                        continue
                    err = pos.net - (pos.fund - pos.costs - pos.xfer_fees)
                    if abs(err) > 1e-6:
                        bad += 1
                        print("IDENTITY BREAK", hedge, lev, adl, k0, err)
    print("identity breaks:", bad, "liquidated runs skipped:", nliq)
    # hand check: spread * notional * hours - costs on a 7-day hold at 1.5x
    P = Params(hedge="lighter", lev=1.5)
    k0 = D.valid_from["lighter"] + 24 * 10
    pos = run_hold(D, P, k0, 24 * 7)
    gross = sum(D.cl[D.mk(k)] / D.cl[D.mk(k0)] * 1000.0 * (D.fdA["act"][k] - D.fl[k]) for k in range(k0 + 1, k0 + 24 * 7 + 1))
    cost = 2 * (one_way("dydx", 1) + one_way("lighter", 1)) * 1000.0 + BASIS_RT * 1000.0
    print(f"hand check 7 d hold: engine net {pos.net:.4f}, engine fund {pos.fund:.4f}, hand fund {gross:.4f}, hand net ~{gross - cost:.2f}, engine costs {pos.costs:.3f}, nominal cost {cost:.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "check", "coverage", "hold", "grid", "walk", "stress", "impact", "report", "selftest", "exit", "all"])
    a = ap.parse_args()
    t = time.time()
    if a.cmd == "fetch":
        XD.run_funding()
        XD.run_binance_1m()
        XD.run_dydx_candles("1HOUR", None)
        XD.run_dydx_candles("1MIN", 4 * 86400 * 1000)
        XD.run_hl_candles()
    elif a.cmd == "all":
        for f in (cmd_check, cmd_coverage, cmd_hold, cmd_grid, cmd_walk, cmd_stress, cmd_impact, cmd_report):
            f()
    else:
        {"exit": cmd_exit, "selftest": cmd_selftest, "check": cmd_check, "coverage": cmd_coverage, "hold": cmd_hold, "grid": cmd_grid, "walk": cmd_walk, "stress": cmd_stress,
         "impact": cmd_impact, "report": cmd_report}[a.cmd]()
    print(f"done in {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
