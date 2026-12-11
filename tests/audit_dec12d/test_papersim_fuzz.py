"""Audit 12 Dec (round 3), area papersim: random simulation of the paper exchange (PaperExchange and
DnPaperExchange) with invariants checked after every step. The seeded fuzz here is the explorer; each broken
invariant it found is pinned by a small deterministic test in test_papersim_cases.py. On HEAD it reports
reduce-only-overshoot (papersim-1), ioc-as-maker (papersim-3) and leak of _pending_mod (papersim-4); every other
invariant (queue never negative or above the level, no overfill, taker cap, post-only never a taker, maker fills at
our price, IOC inside its limit and the visible depth, nothing fills before it rests or after its cancel landed,
position equals the sum of fills, paper resume keeps every position and the capital exactly) held over 90 runs of
4,000 steps."""
import asyncio
import random

import pytest

from lbot.dn_app import DnPaperExchange
from lbot.marketdata import LighterFeed, Trade
from lbot.markets import MarketSpec
from lbot.orders import Cancel, CancelAll, Modify, Place, _mint
from lbot.paper import PaperExchange
from lbot.config import ENVS


def run_now(coro):
    """PaperExchange.submit never awaits: drive it without an event loop (asyncio.run per call exhausts sockets on
    Windows over thousands of steps)."""
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value
    raise RuntimeError("submit awaited")


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


BTC = MarketSpec("BTC", 1, 1, 4, 0.0002, 10.0)
SOL = MarketSpec("SOL", 3, 3, 2, 0.1, 10.0)
SPECS = {"BTC": BTC, "SOL": SOL}
TICK = {"BTC": 1.0, "SOL": 0.01}
MID0 = {"BTC": 80000.0, "SOL": 100.0}


def set_book(feed, sym, bids, asks, now, nonce=1):
    bk = feed.books[sym]
    sp = bk.spec
    bk.snapshot({"bids": [{"price": f"{p:.{sp.price_dec}f}", "size": f"{s:.{sp.size_dec}f}"} for p, s in bids],
                 "asks": [{"price": f"{p:.{sp.price_dec}f}", "size": f"{s:.{sp.size_dec}f}"} for p, s in asks],
                 "nonce": nonce}, now)


class Sim:
    def __init__(self, seed, dn=False, keeps_queue=False):
        self.r = random.Random(seed)
        self.clock = Clock()
        self.feed = LighterFeed(ENVS["rh"], SPECS, readonly=True, clock=self.clock)
        self.mid = dict(MID0)
        self.nonce = 1
        for s in SPECS:
            self.book(s)
        kw = dict(clock=self.clock, latency_taker_s=0.4, modify_keeps_queue=keeps_queue)
        if dn:
            self.px = DnPaperExchange(self.feed, SPECS, 1000.0, 0.3, 0.3, 0.0, mmr_by_sym={s: 0.02 for s in SPECS},
                                      eat_s=30.0, **kw)
        else:
            self.px = PaperExchange(self.feed, SPECS, 1000.0, 0.3, 0.3, 0.0, **kw)
        self.px.on_fill = self.on_fill
        self.pos = {s: 0.0 for s in SPECS}
        self.meta = {}           # cid -> (sym, is_ask, tif, reduce_only)
        self.filled = {}         # cid -> total filled
        self.sizes = {}          # cid -> largest size it was ever given
        self.gone = set()
        self.modified = set()
        self.limits = {}
        self.cid = 0
        self.tid = 0
        self.acct = 100
        self.taker = {}          # acct -> (side buy, [(price, size)]) for the current batch
        self.taker_got = {}      # acct -> [(our price, qty)]
        self.v = []              # violations: (kind, step, detail)
        self.step_no = 0

    def bad(self, kind, detail):
        self.v.append((kind, self.step_no, detail))

    # ------------------------------------------------------------------ feed
    def book(self, s):
        t = TICK[s]
        m = round(self.mid[s] / t) * t
        sp = SPECS[s]
        r = getattr(self, "r", random.Random(0))
        bids = [(m - t * (i + 1), sp.step * r.randint(1, 40)) for i in range(5)]
        asks = [(m + t * i, sp.step * r.randint(1, 40)) for i in range(5)]
        self.nonce += 1
        set_book(self.feed, s, bids, asks, self.clock.t, nonce=self.nonce)

    def on_fill(self, f):
        cid = f.cid
        before = self.pos[f.symbol]
        signed = -f.size if f.is_ask else f.size
        after = before + signed
        meta = self.meta.get(cid)
        if cid in self.gone:
            self.bad("fill-after-gone", (cid, f.size))
        o = self.px.orders.get(cid)
        if o is not None and o.active_at > self.clock.t + 1e-9:
            self.bad("fill-before-rest", (cid, o.active_at, self.clock.t))
        if meta is not None:
            sym, is_ask, tif, ro = meta
            lim = self.limits.get(cid)
            if lim is not None and (f.price > lim + 1e-9 if not is_ask else f.price < lim - 1e-9):
                self.bad("price-outside-limit", (cid, f.price, lim, f.maker))
            if f.maker and lim is not None and o is not None and abs(f.price - o.price) > 1e-9:
                self.bad("maker-price", (cid, f.price, o.price))
            if tif == "ioc":
                bk = self.feed.books[sym]
                sp = SPECS[sym]
                lv = bk.asks.items() if not is_ask else bk.bids.items()
                depth = sum(sp.sz_f(q) for pp, q in lv if (sp.px_f(pp) <= lim + 1e-9 if not is_ask
                                                           else sp.px_f(pp) >= lim - 1e-9))
                if f.size > depth + 1e-9:
                    self.bad("ioc-over-depth", (cid, f.size, depth))
            if tif != "ioc" and not f.maker:
                self.bad("post-only-taker", cid)
            if tif == "ioc" and f.maker:
                self.bad("ioc-as-maker", (cid, f.price, f.size))      # an IOC never rests (papersim-3)
            if ro and (before == 0 or (before > 0) == (signed > 0) or abs(signed) > abs(before) + 1e-9):
                self.bad("reduce-only-overshoot", (cid, before, signed, after))
        self.filled[cid] = self.filled.get(cid, 0.0) + f.size
        if cid not in self.modified and self.filled[cid] > self.sizes.get(cid, 0.0) + 1e-9:
            self.bad("overfill", (cid, self.filled[cid], self.sizes.get(cid)))
        if f.maker and f.counterparty in self.taker:
            self.taker_got.setdefault(f.counterparty, []).append((f.price, f.size, f.is_ask))
            buy, tr = self.taker[f.counterparty]
            got = self.taker_got[f.counterparty]
            worst = min(p for p, _, _ in got) if buy else max(p for p, _, _ in got)
            reach = sum(sz for p, sz in tr if (p >= worst - 1e-9 if buy else p <= worst + 1e-9))
            if sum(q for _, q, _ in got) > reach + 1e-9:
                self.bad("taker-cap", (f.counterparty, got, tr))
        self.pos[f.symbol] = after

    def trades(self, s):
        bk = self.feed.books[s]
        sp = SPECS[s]
        out = []
        self.taker, self.taker_got = {}, {}
        for _ in range(self.r.randint(1, 3)):
            buy = self.r.random() < 0.5
            self.acct += 1
            lv = sorted(bk.asks.items()) if buy else sorted(bk.bids.items(), reverse=True)
            n = self.r.randint(1, 3)
            lag = self.r.uniform(0.2, 1.5)
            ts = int((self.clock.t - lag) * 1000)
            tr = []
            for p, sz in lv[:n]:
                take = sp.step * self.r.randint(1, max(1, sp.sz_i(sp.sz_f(sz)) + 3))
                self.tid += 1
                out.append(Trade(s, self.tid, sp.px_f(p), take, ts, buy, 7 if buy else self.acct,
                                 self.acct if buy else 7))
                tr.append((sp.px_f(p), take))
            self.taker[self.acct] = (buy, tr)
        self.r.shuffle(out)
        self.px.on_trades(s, out)

    # ------------------------------------------------------------------ orders
    def submit(self, *ops):
        return run_now(self.px.submit([_mint(op) for op in ops]))

    def place(self):
        s = self.r.choice(list(SPECS))
        sp = SPECS[s]
        ioc = self.r.random() < 0.25
        ro = self.pos[s] != 0 and self.r.random() < 0.5
        if ro:
            is_ask = self.pos[s] > 0
            size = sp.floor_sz(abs(self.pos[s]) * self.r.choice([1.0, 1.0, 0.5]))
            if size <= 0:
                return
        else:
            is_ask = self.r.random() < 0.5
            size = sp.step * self.r.randint(1, 10)
        off = self.r.randint(-2, 3) * TICK[s]
        m = round(self.mid[s] / TICK[s]) * TICK[s]
        price = (m + off) if is_ask else (m - TICK[s] - off)
        if ioc:
            price = price - 3 * TICK[s] if is_ask else price + 3 * TICK[s]
        self.cid += 1
        self.meta[self.cid] = (s, is_ask, "ioc" if ioc else "post_only", ro)
        self.sizes[self.cid] = size
        self.limits[self.cid] = round(price, sp.price_dec)
        self.submit(Place(s, is_ask, round(price, sp.price_dec), size, self.cid,
                          tif="ioc" if ioc else "post_only", reduce_only=ro))

    def modify(self):
        live = [o for o in self.px.orders.values() if o.tif != "ioc"]
        if not live:
            return
        o = self.r.choice(live)
        sp = SPECS[o.symbol]
        size = sp.step * self.r.randint(1, 10)
        if o.reduce_only:
            size = max(sp.step, sp.floor_sz(abs(self.pos[o.symbol]))) if self.pos[o.symbol] else o.size
        p = o.price + self.r.randint(-1, 1) * TICK[o.symbol]
        rep = self.submit(Modify(o.symbol, o.cid, round(p, sp.price_dec), size, o.is_ask))
        if rep.results[0].ok:
            self.modified.add(o.cid)
            self.limits.pop(o.cid, None)     # the limit moves when the Modify lands       # a modify sets a fresh remaining size: overfill not checked after it

    # ------------------------------------------------------------------ invariants
    def check(self):
        px = self.px
        for o in px.orders.values():
            if o.queue_ahead < -1e-12:
                self.bad("queue-negative", (o.cid, o.queue_ahead))
            if o.size < -1e-12:
                self.bad("size-negative", (o.cid, o.size))
            if o.status == "cancelling" and o.cancel_at is not None and self.clock.t >= o.cancel_at + 1e-9 \
                    and self._advanced:
                self.bad("cancel-not-gone", o.cid)
        for o in px.orders.values():
            if o.status in ("open", "cancelling") and o.cid not in px._unopened and not px.modify_keeps_queue:
                lvl = self.feed.books[o.symbol].size_at(o.price, o.is_ask)
                if o.queue_ahead > lvl + 1e-9 and self._booked:
                    self.bad("queue-above-level", (o.cid, o.queue_ahead, lvl))
            for c in px._book_cut.get(o.cid, ()):
                if c[0] <= 0:
                    self.bad("cut-nonpositive", (o.cid, c))
        for s in SPECS:
            if abs(px.book.size(s) - self.pos[s]) > 1e-9:
                self.bad("pos-mismatch", (s, px.book.size(s), self.pos[s]))
        for cid in self.meta:
            if cid not in px.orders and cid not in self.gone and cid <= self.cid:
                self.gone.add(cid)

    def leaks(self):
        px = self.px
        d = {k: getattr(px, k) for k in ("_pending_mod", "_book_cut", "_seen", "_seen_mod", "_mod_cut",
                                          "_unopened")}
        return {k: (dict(v) if isinstance(v, dict) else set(v)) for k, v in d.items() if v}

    def run(self, n):
        for i in range(n):
            self.step_no = i
            self._advanced = False
            self._booked = False
            k = self.r.random()
            s = self.r.choice(list(SPECS))
            if k < 0.25:
                self.mid[s] += self.r.choice([-1, 0, 0, 1]) * TICK[s]
                self.book(s)
                self.px.on_book(s)
                self._booked = True
            elif k < 0.45:
                self.trades(s)
            elif k < 0.62:
                self.place()
            elif k < 0.70:
                self.modify()
            elif k < 0.78:
                live = list(self.px.orders)
                if live:
                    o = self.px.orders[self.r.choice(live)]
                    self.submit(Cancel(o.symbol, o.cid))
            elif k < 0.80:
                self.submit(CancelAll(self.r.choice([None, s])))
            else:
                self.clock.t += self.r.choice([0.05, 0.1, 0.2, 0.35, 1.0, 2.5])
                self.px.advance(self.clock.t)
                self._advanced = True
            self.check()
            if not self.px.orders:
                for sym in SPECS:
                    self.px.on_book(sym)          # on_book prunes the per-order dicts
                lk = self.leaks()
                if lk:
                    self.bad("leak", lk)
            if i % 97 == 0:
                self.resume()
        return self.v

    def resume(self):
        snap = self.px.snapshot()
        import json
        snap = json.loads(json.dumps(snap))
        kw = dict(clock=self.clock, latency_taker_s=0.4)
        new = PaperExchange(self.feed, SPECS, 0.0, 0.3, 0.3, 0.0, **kw)
        new.restore(snap)
        for s in SPECS:
            a, b = self.px.book.pos.get(s), new.book.pos.get(s)
            if (a is not None and (a.n_fills or a.size)) and a != b:
                self.bad("resume", (s, a, b))
        if new.capital != self.px.capital:
            self.bad("resume-capital", (new.capital, self.px.capital))


def summarize(v):
    out = {}
    for kind, step, det in v:
        out.setdefault(kind, (step, det))
    return out


@pytest.mark.parametrize("dn", [False, True])
@pytest.mark.parametrize("seed", range(6))
def test_fuzz_invariants(seed, dn):
    sim = Sim(seed, dn=dn)
    v = sim.run(3000)
    got = {k: str(d)[:300] for k, (_, d) in summarize(v).items()}
    assert not got, got
