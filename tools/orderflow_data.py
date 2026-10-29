"""Replay of the raw recording (orderflow_record.py) and the feature grid built from it.

`Replay` merges the three streams (Lighter-RH, TxFlow polls, Binance) by local receive time and applies them
to the SAME book code the bot uses (lbot.markets.Book through lbot.marketdata.LighterFeed), so nothing here
re-implements the venue's message semantics. A consumer gets `before(t)` ahead of every event (to sample the
state as of a grid time) and `after(t, src, sym)` once it is applied.

`build_grid` samples Lighter-RH and Binance every `dt` seconds and TxFlow at each of its polls, and stores the
features the study needs as plain arrays. Missing or untrustworthy samples are NaN (book not ready after a
resync, or a feed silent for several seconds), so analyses drop them instead of trading through an outage.

PUBLIC DATA ONLY: reads files the recorder wrote; sends nothing.
"""
from __future__ import annotations

import gzip
import heapq
import json
import math
import pickle
import sys
import zlib
from array import array
from bisect import bisect_left, bisect_right, insort
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lbot.envs import ENVS                              # noqa: E402
from lbot.marketdata import LighterFeed, Trade          # noqa: E402
from lbot.markets import Book, MarketSpec               # noqa: E402

NAN = float("nan")
WIN = (1, 2, 5, 10, 30, 60)             # trade-flow windows, seconds
TX_WIN = (5, 10, 30, 60)                # TxFlow trades arrive in 2 s polls: windows below 5 s mean nothing
LEVELS = (1, 3, 5, 10, 25)


# ------------------------------------------------------------------ reading
# The recorder appends a gzip member per run. A run that was killed leaves a member without its trailer, and
# gzip.open then stops (or fails) at that point and never sees the members appended after it (28 Oct 2026: a kill
# at 19:15 SGT hid the following 9.4 h from the replay). So members are located by their header and read one at a
# time; a cut member just ends early, its last partial line is dropped, and the next member starts clean.
# Python's gzip writer (compresslevel 5) emits 1f 8b 08 <flags 00|08> <mtime 4> 00 ff (then the file name if flags = 08).
def _member_starts(path: Path) -> list[int]:
    starts, off, tail = [], 0, b""
    with open(path, "rb") as f:
        while True:
            block = f.read(1 << 22)
            if not block:
                break
            buf = tail + block
            base = off - len(tail)
            i = buf.find(b"\x1f\x8b\x08")
            while i != -1:
                if i + 10 <= len(buf):
                    if buf[i + 3] in (0, 8) and buf[i + 8] == 0 and buf[i + 9] == 0xFF:   # flags (FNAME when named), xfl, os
                        starts.append(base + i)
                    i = buf.find(b"\x1f\x8b\x08", i + 1)
                else:
                    break
            tail = buf[-9:]                       # a header split across two blocks is found on the next pass
            off += len(block)
    return sorted(set(starts))


def _member_text(f, start: int, end: int):
    """Yield complete lines of one gzip member in [start, end); a cut member ends quietly."""
    f.seek(start)
    d = zlib.decompressobj(31)
    left, carry = end - start, b""
    while left > 0 and not d.eof:
        raw = f.read(min(1 << 20, left))
        if not raw:
            break
        left -= len(raw)
        try:
            data = d.decompress(raw)
        except zlib.error:
            break
        if data:
            parts = (carry + data).split(b"\n")
            carry = parts.pop()
            yield from parts
    # `carry` is a partial line (member cut mid-line): dropped


def read_lines(path: Path):
    """Yield parsed JSON lines from a recording, every gzip member in order; a file still being written ends quietly."""
    try:
        starts = _member_starts(Path(path))
        if not starts:
            return
        size = Path(path).stat().st_size
        with open(path, "rb") as f:
            for k, s in enumerate(starts):
                e = starts[k + 1] if k + 1 < len(starts) else size
                for line in _member_text(f, s, e):
                    try:
                        yield json.loads(line)
                    except ValueError:
                        continue
    except (FileNotFoundError, OSError):
        return


def load_meta(d: Path) -> dict:
    return json.loads((Path(d) / "meta.json").read_text())


def spec_from(m: dict) -> MarketSpec:
    return MarketSpec(m["symbol"], m["market_id"], m["price_dec"], m["size_dec"], m["min_base"], m["min_quote"])


def _rh_stream(d: Path):
    for r in read_lines(d / "rh.jsonl.gz"):
        yield r["t"], 0, r["m"]


def _tx_stream(d: Path):
    for r in read_lines(d / "tx.jsonl.gz"):
        yield r["t"], 1, r["m"]


def _bn_stream(d: Path):
    for r in read_lines(d / "bn.jsonl.gz"):
        yield r[0], 2, r


def merged(d: Path):
    return heapq.merge(_rh_stream(d), _tx_stream(d), _bn_stream(d), key=lambda e: e[0])


# ------------------------------------------------------------------ flow accumulators
class Flow:
    """Append-only signed/abs USD trade flow with O(log n) window sums (as of the latest event)."""

    def __init__(self, trim: bool = False):
        self.trim = trim                    # True for multi-hour replays (memory); the grid builder keeps everything
        self.t: list[float] = []
        self.cs: list[float] = [0.0]        # cumulative signed USD
        self.ca: list[float] = [0.0]        # cumulative abs USD

    KEEP = 3000                 # long runs: keep only the newest entries (windows never exceed 60 s)

    def add(self, t: float, usd: float) -> None:
        self.t.append(t)
        self.cs.append(self.cs[-1] + usd)
        self.ca.append(self.ca[-1] + abs(usd))
        if self.trim and len(self.t) > 2 * self.KEEP and t - self.t[-self.KEEP] >= 120.0:
            cut = len(self.t) - self.KEEP
            del self.t[:cut]
            del self.cs[:cut]
            del self.ca[:cut]

    def window(self, now: float, w: float) -> tuple[float, float]:
        n = len(self.t)
        if n == 0:
            return 0.0, 0.0
        lo = bisect_right(self.t, now - w)
        return self.cs[n] - self.cs[lo], self.ca[n] - self.ca[lo]


class TopK:
    """Best-K levels of one side of a deep book, kept incrementally (the Lighter-RH books hold thousands of
    far levels, and re-sorting them per sample is what made the first version 10x too slow).
    Invariant: `keys` is a contiguous best-first prefix of the true book; it is rebuilt when removals thin it."""

    K = 64
    MIN = 20

    def __init__(self, is_bid: bool):
        self.is_bid = is_bid
        self.keys: list[int] = []          # rank keys, ascending = best first (-price for bids)
        self.sz: dict[int, int] = {}       # price_int -> size_int
        self.valid = False

    def _rk(self, p: int) -> int:
        return -p if self.is_bid else p

    def rebuild(self, full: dict) -> None:
        top = heapq.nlargest(self.K, full) if self.is_bid else heapq.nsmallest(self.K, full)
        self.keys = [self._rk(p) for p in top]
        self.sz = {p: full[p] for p in top}
        self.valid = bool(top)

    def update(self, p: int, s: int, full: dict) -> None:
        if not self.valid:
            return
        rk = self._rk(p)
        if s <= 0:
            if p in self.sz:
                del self.sz[p]
                i = bisect_left(self.keys, rk)
                del self.keys[i]
                if len(self.keys) < self.MIN:
                    self.rebuild(full)
            return
        if p in self.sz:
            self.sz[p] = s
        elif not self.keys or rk < self.keys[-1]:
            insort(self.keys, rk)
            self.sz[p] = s
            if len(self.keys) > self.K:
                worst = self.keys.pop()
                del self.sz[-worst if self.is_bid else worst]

    def top(self, n: int):
        out = []
        for k in self.keys[:n]:
            p = -k if self.is_bid else k
            out.append((p, self.sz[p]))
        return out


def feats_from_top(sp: MarketSpec, bids, asks):
    """(bid, ask, bq_usd, aq_usd, imb1, imb3, imb5, imb10, imb25, micro_bps, spread_bps) or None.
    bids/asks: [(price_int, size_int)] best first."""
    if not bids or not asks:
        return None
    bid, ask = sp.px_f(bids[0][0]), sp.px_f(asks[0][0])
    if bid >= ask:
        return None
    mid = (bid + ask) / 2
    bq, aq = sp.sz_f(bids[0][1]), sp.sz_f(asks[0][1])
    out = [bid, ask, bq * bid, aq * ask]
    for n in LEVELS:
        b = sum(x[1] for x in bids[:n])
        a = sum(x[1] for x in asks[:n])
        out.append((b - a) / (b + a) if (a + b) else 0.0)
    micro = (ask * bq + bid * aq) / (bq + aq) if (bq + aq) else mid
    out.append((micro - mid) / mid * 1e4)
    out.append((ask - bid) / mid * 1e4)
    return out


def book_feats(bk: Book):
    """Features of a small book (TxFlow polls carry 20 levels a side)."""
    if not bk.ready or bk.crossed:
        return None
    return feats_from_top(bk.spec, heapq.nlargest(25, bk.bids.items()), heapq.nsmallest(25, bk.asks.items()))


BOOK_COLS = ("bid", "ask", "bq_usd", "aq_usd", "imb1", "imb3", "imb5", "imb10", "imb25", "micro", "spread")


# ------------------------------------------------------------------ replay
class Replay:
    def __init__(self, d: Path, trim_flows: bool = False):
        self.d = Path(d)
        self.meta = load_meta(self.d)
        self.t = 0.0
        self.rh_specs = {s: spec_from(m) for s, m in self.meta["rh"].items()}
        self.tx_specs = {s: spec_from(m) for s, m in self.meta["tx"].items()}
        self.bn_syms: list[str] = list(self.meta["binance"])
        self.rh = LighterFeed(ENVS["rh"], self.rh_specs, readonly=True, clock=lambda: self.t)
        self.tx_books = {s: Book(sp) for s, sp in self.tx_specs.items()}
        self._tx_nonce = 0
        self.tx_updated = {s: 0.0 for s in self.tx_specs}
        self.tx_srv = {s: 0.0 for s in self.tx_specs}
        self.bn = {s: {"bid": NAN, "ask": NAN, "bq": NAN, "aq": NAN, "t": 0.0} for s in self.bn_syms}
        # flows
        self.top = {s: (TopK(True), TopK(False)) for s in self.rh_specs}
        self.rh_flow = {s: Flow(trim_flows) for s in self.rh_specs}
        self.tx_flow = {s: Flow(trim_flows) for s in self.tx_specs}
        self.bn_flow = {s: Flow(trim_flows) for s in self.bn_syms}
        self.last_rh = 0.0
        self.last_bn = 0.0
        self.last_tx = 0.0
        # hooks for the consumer
        self.on_rh_trades = []        # f(sym, [Trade])
        self.on_rh_book = []          # f(sym)
        self.on_bn = []               # f(sym)  after a Binance book update
        self.on_bn_trade = []         # f(sym, t, px, qty, is_buy)
        self.on_tx_book = []          # f(sym)
        self.on_tx_trades = []        # f(sym, [(tid, px, sz, is_buy, srv_ms)])
        self.rh.on_trades.append(self._rh_trades)
        self.rh.on_book.append(lambda s: [cb(s) for cb in self.on_rh_book])
        self.n_events = 0
        self.t_first = None

    # --- event handlers
    def _rh_trades(self, sym, trades):
        fl = self.rh_flow[sym]
        for tr in trades:
            fl.add(self.t, (1.0 if tr.taker_is_buy else -1.0) * tr.price * tr.size)
        for cb in self.on_rh_trades:
            cb(sym, trades)

    def apply(self, t: float, src: int, m) -> str | None:
        self.t = t
        self.n_events += 1
        if self.t_first is None:
            self.t_first = t
        if src == 0:
            self.last_rh = t
            ch = m.get("channel", "")
            sym = self.rh.by_id.get(int(ch.split(":")[1])) if ":" in ch else None
            self.rh.handle(m)
            mt = m.get("type")
            if sym is not None and mt in ("subscribed/order_book", "update/order_book"):
                bk = self.rh.books[sym]
                tb, ta = self.top[sym]
                if mt == "subscribed/order_book":
                    tb.rebuild(bk.bids)
                    ta.rebuild(bk.asks)
                elif bk.nonce is None:                  # continuity gap: wait for the resubscribed snapshot
                    tb.valid = ta.valid = False
                else:
                    sp = bk.spec
                    ob = m["order_book"]
                    for lv in ob.get("bids", []):
                        tb.update(sp.px_i(lv["price"]), sp.sz_i(lv["size"]), bk.bids)
                    for lv in ob.get("asks", []):
                        ta.update(sp.px_i(lv["price"]), sp.sz_i(lv["size"]), bk.asks)
            return sym
        if src == 2:
            self.last_bn = t
            sym = self.bn_syms[m[2]]
            if m[1] == "b":
                st = self.bn[sym]
                st["bid"], st["bq"], st["ask"], st["aq"], st["t"] = m[3], m[4], m[5], m[6], t
                for cb in self.on_bn:
                    cb(sym)
            else:
                px, q, buyer_is_maker = m[3], m[4], m[5]
                is_buy = not buyer_is_maker
                self.bn_flow[sym].add(t, (1.0 if is_buy else -1.0) * px * q)
                for cb in self.on_bn_trade:
                    cb(sym, t, px, q, is_buy)
            return sym
        # TxFlow poll records
        self.last_tx = t
        k, sym = m["k"], m["s"]
        if k == "l2":
            self._tx_nonce += 1
            bids = [{"price": p, "size": s} for p, s in m["d"][0]]
            asks = [{"price": p, "size": s} for p, s in m["d"][1]]
            self.tx_books[sym].snapshot({"bids": bids, "asks": asks, "nonce": self._tx_nonce}, t)
            self.tx_updated[sym] = t
            self.tx_srv[sym] = (m.get("srv") or 0) / 1000.0
            for cb in self.on_tx_book:
                cb(sym)
        elif k == "tr":
            fl = self.tx_flow[sym]
            rows = sorted(m["d"], key=lambda r: r[4])
            for tid, px, sz, is_buy, srv in rows:
                fl.add(srv / 1000.0, (1.0 if is_buy else -1.0) * px * sz)
            for cb in self.on_tx_trades:
                cb(sym, rows)
        return sym

    def run(self, consumer=None, t_end: float | None = None):
        for t, src, m in merged(self.d):
            if t_end is not None and t > t_end:
                break
            if consumer is not None:
                consumer.before(t)
            sym = self.apply(t, src, m)
            if consumer is not None:
                consumer.after(t, src, sym)


# ------------------------------------------------------------------ the grid
class GridBuilder:
    def __init__(self, rp: Replay, dt: float = 0.1):
        self.rp = rp
        self.dt = dt
        self.next_g: float | None = None
        self.times = array("d")
        self.rh = {s: {c: array("d") for c in ("mid",) + BOOK_COLS + tuple(f"fs{w}" for w in WIN)
                       + tuple(f"fa{w}" for w in WIN)} for s in rp.rh_specs}
        self.bn = {s: {c: array("d") for c in ("mid", "imb1", "micro") + tuple(f"fs{w}" for w in WIN)
                       + tuple(f"fa{w}" for w in WIN)} for s in rp.bn_syms}
        self.ok = array("b")
        self.tx = {s: {c: array("d") for c in ("t", "srv", "mid") + BOOK_COLS + tuple(f"fs{w}" for w in TX_WIN)
                       + tuple(f"fa{w}" for w in TX_WIN)} for s in rp.tx_specs}
        rp.on_tx_book.append(self._tx_sample)
        self.gaps = []

    def _tx_sample(self, sym):
        rp = self.rp
        bk = rp.tx_books[sym]
        f = book_feats(bk)
        c = self.tx[sym]
        t = rp.t
        c["t"].append(t)
        c["srv"].append(rp.tx_srv[sym])
        if f is None:
            c["mid"].append(NAN)
            for k in BOOK_COLS:
                c[k].append(NAN)
        else:
            c["mid"].append((f[0] + f[1]) / 2)
            for k, v in zip(BOOK_COLS, f):
                c[k].append(v)
        fl = rp.tx_flow[sym]
        for w in TX_WIN:
            s, a = fl.window(t, w)
            c[f"fs{w}"].append(s)
            c[f"fa{w}"].append(a)

    def before(self, t: float) -> None:
        rp = self.rp
        if self.next_g is None:
            self.next_g = (math.floor(t / self.dt) + 1) * self.dt
            return
        while self.next_g < t:
            self._sample(self.next_g)
            self.next_g += self.dt

    def after(self, t, src, sym) -> None:
        pass

    def _sample(self, g: float) -> None:
        rp = self.rp
        ok = (g - rp.last_rh < 5.0) and (g - rp.last_bn < 3.0)
        self.times.append(g)
        self.ok.append(1 if ok else 0)
        for s, cols in self.rh.items():
            tb, ta = rp.top[s]
            f = feats_from_top(rp.rh_specs[s], tb.top(25), ta.top(25)) if ok and tb.valid and ta.valid else None
            if f is None:
                for c in cols.values():
                    c.append(NAN)
                continue
            cols["mid"].append((f[0] + f[1]) / 2)
            for k, v in zip(BOOK_COLS, f):
                cols[k].append(v)
            fl = rp.rh_flow[s]
            for w in WIN:
                sg, ab = fl.window(g, w)
                cols[f"fs{w}"].append(sg)
                cols[f"fa{w}"].append(ab)
        for s, cols in self.bn.items():
            st = rp.bn[s]
            b, a, bq, aq = st["bid"], st["ask"], st["bq"], st["aq"]
            if not ok or b != b or a != a or g - st["t"] > 5.0:
                for c in cols.values():
                    c.append(NAN)
                continue
            mid = (a + b) / 2
            cols["mid"].append(mid)
            cols["imb1"].append((bq - aq) / (bq + aq) if bq + aq else 0.0)
            micro = (a * bq + b * aq) / (bq + aq) if bq + aq else mid
            cols["micro"].append((micro - mid) / mid * 1e4)
            fl = rp.bn_flow[s]
            for w in WIN:
                sg, ab = fl.window(g, w)
                cols[f"fs{w}"].append(sg)
                cols[f"fa{w}"].append(ab)

    def result(self) -> dict:
        return {"dt": self.dt, "times": self.times, "ok": self.ok, "rh": self.rh, "bn": self.bn, "tx": self.tx,
                "meta": self.rp.meta, "t0": self.times[0] if self.times else None,
                "t1": self.times[-1] if self.times else None}


def grid_path(d: Path, dt: float) -> Path:
    """The cache file is keyed by the recording's size, so a grid built while the recorder was still running is
    never mistaken for one of the finished file."""
    d = Path(d)
    sz = sum((d / f).stat().st_size for f in ("rh.jsonl.gz", "bn.jsonl.gz", "tx.jsonl.gz") if (d / f).exists())
    return d / f"grid-{dt}-{sz}.pkl"


def have_grid(d: Path, dt: float = 0.1) -> bool:
    return grid_path(d, dt).exists()


def build_grid(d: Path, dt: float = 0.1, t_end: float | None = None, cache: bool = True) -> dict:
    d = Path(d)
    path = grid_path(d, dt)
    rp = Replay(d)
    gb = GridBuilder(rp, dt)
    rp.run(gb, t_end=t_end)
    res = gb.result()
    res["n_events"] = rp.n_events
    res["resyncs"] = rp.rh.resyncs
    if cache and t_end is None:
        with open(path, "wb") as f:
            pickle.dump(res, f, protocol=4)
    return res


def load_grid(d: Path, dt: float = 0.1) -> dict:
    with open(grid_path(d, dt), "rb") as f:
        return pickle.load(f)


def clock_offsets(d: Path, limit: int = 200000) -> dict:
    """Receive-time minus server-time per source (seconds): median and spread. Tells how far a local-receive
    ordering can differ from the venues' own clocks."""
    out = {}
    import statistics as st
    rh, bn, tx = [], [], []
    n = 0
    for t, src, m in merged(Path(d)):
        n += 1
        if n > limit:
            break
        if src == 0 and m.get("type") == "update/order_book":
            u = m.get("last_updated_at") or m.get("order_book", {}).get("last_updated_at")
            if u:
                rh.append(t - u / 1e6)
        elif src == 2 and len(m) >= 8 and m[1] == "b" and m[7]:
            bn.append(t - m[7] / 1000.0)
        elif src == 1 and m.get("k") == "l2" and m.get("srv"):
            tx.append(t - m["srv"] / 1000.0)
    for name, v in (("rh", rh), ("bn", bn), ("tx", tx)):
        if len(v) > 20:
            v.sort()
            out[name] = {"n": len(v), "median_s": st.median(v), "p5_s": v[int(.05 * len(v))],
                         "p95_s": v[int(.95 * len(v))]}
    return out


def selfcheck(rec: Path, every: int = 5000, max_events: int = 400000) -> dict:
    """Replay and compare the incremental top-of-book cache with a brute-force scan of the full book.
    Returns {"checks": n, "bad": n, "examples": [...]}: bad must be 0."""
    rp = Replay(Path(rec))
    n = {"checks": 0, "bad": 0, "ex": []}

    class C:
        def before(self, t):
            pass

        def after(self, t, src, sym):
            if src != 0 or rp.n_events % every or rp.n_events > max_events:
                return
            for s, bk in rp.rh.books.items():
                tb, ta = rp.top[s]
                if not (tb.valid and ta.valid and bk.ready):
                    continue
                want_b = [(p, bk.bids[p]) for p in heapq.nlargest(25, bk.bids)]
                want_a = [(p, bk.asks[p]) for p in heapq.nsmallest(25, bk.asks)]
                n["checks"] += 1
                if tb.top(25) != want_b or ta.top(25) != want_a:
                    n["bad"] += 1
                    if len(n["ex"]) < 3:
                        n["ex"].append((s, rp.n_events, tb.top(3), want_b[:3]))
    rp.run(C(), t_end=None)
    return n


if __name__ == "__main__":
    import sys as _s
    if len(_s.argv) > 2 and _s.argv[1] == "selfcheck":
        print(selfcheck(Path(_s.argv[2])))
