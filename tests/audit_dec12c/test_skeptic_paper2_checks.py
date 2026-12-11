"""Skeptic checks for the paper2 findings (12 Dec, second pass). These document facts the verdicts rely on; they
pass on HEAD.

- paper2-1: the finding's first suggested fix (advance() at the top of on_book) does NOT remove the double count,
  because the feed applies the book update before it calls on_book, so the late activation still measures the
  post-trade level. A fix must use the level as it was before the update.
- paper2-1: a fix that remembers the pre-update level of a due 'pending' order and records the drop as a book cut
  does remove it.

Copied from tests/audit_dec12b for the fix lane (12 Dec audit 2). Only change: paper2-4 made _book_cut a list of cuts
per order, so the two sketches below store their cut as a one-item list; their logic and every assertion are as
the skeptic wrote them.
"""
import asyncio

import pytest

from lbot.marketdata import Trade
from lbot.orders import Place, _mint
from lbot.paper import PaperExchange
from conftest import set_book


def T(price, size, taker_buy, tid=1, ts_ms=0, acct=1):
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, acct if taker_buy else 2, 2 if taker_buy else acct)


def ms(t):
    return int(round(t * 1000))


class AdvanceFirst(PaperExchange):
    """The finding's first suggested fix."""
    def on_book(self, sym):
        self.advance(self.clock())
        super().on_book(sym)


class SeenLevel(PaperExchange):
    """A sketch of a fix: remember the level each pending order last saw; when a book update finds a due order
    still pending, activate it on that level and record the drop as a paper-2 book cut."""
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._seen = {}

    async def submit(self, ops):
        rep = await super().submit(ops)
        for o in self.orders.values():
            if o.status == "pending" and o.cid not in self._seen and self.feed.books[o.symbol].ready:
                self._seen[o.cid] = self.feed.books[o.symbol].size_at(o.price, o.is_ask)
        return rep

    def on_book(self, sym):
        now = self.clock()
        bk = self.feed.books[sym]
        for o in list(self.orders.values()):
            if o.symbol == sym and o.status == "pending" and o.tif != "ioc" and now >= o.active_at:
                seen = self._seen.pop(o.cid, None)
                self._activate(o, now)
                if o.cid in self.orders and o.status == "open" and seen is not None and seen > o.queue_ahead:
                    self._book_cut[o.cid] = [(seen - o.queue_ahead, o.price, now)]
        super().on_book(sym)
        for o in self.orders.values():
            if o.symbol == sym and o.status == "pending":
                self._seen[o.cid] = bk.size_at(o.price, o.is_ask)


def _scenario(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    asyncio.run(px.submit([_mint(Place("BTC", True, 80050.0, 0.001, 1))]))
    clock.advance(0.4)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)
    px.on_book("BTC")
    clock.advance(0.05)
    px.on_trades("BTC", [T(80050.0, 0.3, True, ts_ms=ms(clock.t - 0.1))])


def test_skeptic_paper2_advance_in_on_book_does_not_fix_paper2_1(clock, feed):
    px = AdvanceFirst(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)
    _scenario(px, clock, feed)
    assert px.pos_units("BTC") == pytest.approx(-0.001)      # still filled: the suggested fix alone is not enough


def test_skeptic_paper2_seen_level_fix_removes_paper2_1(clock, feed):
    px = SeenLevel(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)
    _scenario(px, clock, feed)
    assert px.pos_units("BTC") == 0
    assert px.order(1).queue_ahead == pytest.approx(0.2)


class PendingCut(PaperExchange):
    """A second sketch, covering paper2-1 and paper2-2 together: while an order is pending, drops of the level at
    its price (seen from submit on) are kept as a provisional paper-2 cut and become its book cut when it opens,
    whichever path opens it (on_book, a tick or a trade batch)."""
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._pend = {}                                   # cid -> [seen level, provisional cut, at]

    async def submit(self, ops):
        for a in ops:
            op = a.op
            if isinstance(op, Place) and op.tif != "ioc" and self.feed.books[op.symbol].ready:
                self._pend[op.cid] = [self.feed.books[op.symbol].size_at(op.price, op.is_ask), 0.0, None]
        return await super().submit(ops)

    def _activate(self, o, now):
        p = self._pend.pop(o.cid, None)
        super()._activate(o, now)
        if p and p[1] > 0 and o.cid in self.orders and o.status == "open" and now - p[2] <= 2.0:
            self._book_cut[o.cid] = [(p[1], o.price, p[2])]

    def on_book(self, sym):
        now = self.clock()
        bk = self.feed.books[sym]
        for o in list(self.orders.values()):
            p = self._pend.get(o.cid)
            if o.symbol == sym and o.status == "pending" and p is not None:
                lvl = bk.size_at(o.price, o.is_ask)
                if lvl < p[0]:
                    p[1] += p[0] - lvl
                    p[2] = now
                p[0] = lvl
                if now >= o.active_at:
                    self._activate(o, now)
        super().on_book(sym)


def test_skeptic_paper2_pending_cut_fixes_paper2_1(clock, feed):
    px = PendingCut(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)
    _scenario(px, clock, feed)
    assert px.pos_units("BTC") == 0 and px.order(1).queue_ahead == pytest.approx(0.2)


def test_skeptic_paper2_pending_cut_fixes_paper2_2(clock, feed):
    px = PendingCut(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    asyncio.run(px.submit([_mint(Place("BTC", True, 80050.0, 0.001, 1))]))
    t_trade = clock.t - 0.2
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t + 0.1, nonce=2)
    clock.advance(0.1)
    px.on_book("BTC")
    clock.advance(0.25)
    px.advance(clock.t)
    assert px.order(1).status == "open" and px.order(1).queue_ahead == pytest.approx(0.2)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=7, ts_ms=ms(t_trade))])
    assert px.pos_units("BTC") == 0
    # and a later real trade at our price still reaches us once the queue is used up
    clock.advance(0.5)
    px.on_trades("BTC", [T(80050.0, 0.25, True, tid=8, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)
