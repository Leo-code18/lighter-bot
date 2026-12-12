"""PaperExchange: simulated resting orders filled only by REAL trades from the live tape.

Fill model (deliberately conservative, documented in docs/design.md):
  * an order starts resting `latency_place` after it is sent and stops `latency_cancel` after a
    cancel is sent (trades inside that window still fill it: this is the adverse selection a slow
    client really suffers);
  * a post-only order that would cross the book when it arrives is rejected, as on the exchange;
  * queue: we join BEHIND whatever size is already at our price (`queue_ahead`); same-price trades
    consume the queue first and only the excess fills us; the queue only shrinks when the real level
    shrinks (queue_ahead = min(queue_ahead, level size)); a cut the book made first is not taken again
    by the trade message that follows it (12 Dec audit, paper-2);
  * a trade THROUGH our price (a buyer paying above our ask, a seller below our bid) fills us
    completely, because it swept every better-priced order, but never for more than that taker spent at
    or through our price (12 Dec audit, paper-1);
  * a trade stamped by the venue clearly before our order rested does not fill it (paper-3);
  * modify = the old order keeps trading until the new price/size arrives, then re-queues at the back;
  * fills are makers at OUR price; fee = fee_bps x notional (Standard tier: 0).
Nothing is ever sent anywhere.
"""
from __future__ import annotations

import logging
import math
import time
from collections import deque
from typing import Callable

from .exchange import Exchange, OpResult, SubmitReport
from .marketdata import LighterFeed, Trade
from .markets import MarketSpec
from .orders import (Approved, Cancel, CancelAll, Fill, LiveOrder, Modify, Place)
from .positions import Pos, PositionBook

log = logging.getLogger("lbot.paper")

# 12 Dec audit, paper-2: the order_book and trade channels are separate messages. When a book update that already
# shows a trade arrives before the trade itself, on_book has cut our queue for it; the trade message must not cut it
# again. A cut waits this long for its trade message. Longer is stricter: a cut made by cancels then also absorbs
# real trades at our price for up to this long, so we fill later, never sooner.
BOOK_FIRST_S = 2.0
# 12 Dec audit, paper-3: a trade whose venue timestamp is more than this before our order rested cannot have hit it.
# A tolerance, not a bare compare, because the venue's clock and this computer's differ by up to a few hundred ms.
# 12 Dec audit 2, paper2-2: used only while no skew is learnt (_trade_clock).
TRADE_TS_TOL_S = 1.0
# 12 Dec audit, paper-3 (review): the venue's clock and this computer's can differ by more than the tolerance, and
# paper checks no skew. The offset is estimated as the smallest (arrival - venue stamp) over this window of our
# clock: that is the skew plus the fastest delivery, never less than the skew, so a correction by it never skips a
# trade that the true skew would let through. A late message has a larger lag and cannot lower it. Used only after
# the samples have run for SKEW_WARMUP_S; before that (and after a quiet window) the bare check applies, unless an
# earlier estimate is still kept (SKEW_KEEP_S).
SKEW_WINDOW_S = 300.0
SKEW_WARMUP_S = 60.0
# 12 Dec audit 2, paper2-3 (skeptic's improvement): the last learnt skew is kept through a quiet window and the
# warm-up that follows it, and expires this long after it was last learnt. Not saved: after a restart it is rebuilt
# from the trades, and until then the bare check applies, as before.
SKEW_KEEP_S = 3600.0
# 13 Dec, O3: two messages of one connection that reach the venue at the same instant are handled in the order they
# were sent, and an order is always sent before its cancel or Modify: a tie goes to the order. Arrival times closer
# than this are a tie (a cancel sent 0.1 s after its order with 0.1 s less latency lands at the same time, give or
# take the float rounding of a clock near 1.8e9 s).
SAME_INSTANT_S = 1e-6


def _synced(bk) -> bool:
    """13 Dec, O2: the venue's book is known: a snapshot came and no resync is under way (a reset or a nonce gap sets
    the nonce to None). Unlike Book.ready it holds with one side empty: an order's queue is then the size at its price
    on its own side (0 when that side is empty: the only order there), and with the other side empty a post-only
    order has nothing to cross. The venue rests such an order; paper used to leave it unmeasured until both sides
    were back, taking no trade."""
    return bk.nonce is not None


def _venue_s(ts: int) -> float:
    """A venue trade timestamp in seconds: milliseconds when it is that large (Lighter, TxFlow and Hyperliquid send
    ms), else already seconds. The same rule as tools/dn_market_scan.py."""
    return ts / 1000.0 if ts > 1e11 else float(ts)


def parse_account(d: dict) -> tuple[float, dict[str, Pos]]:
    """(collateral, positions) of a PaperExchange.snapshot(), or KeyError / TypeError / ValueError when `d` is not
    one. One reader for the check before a run continues and for the restore itself, so the two cannot disagree."""
    capital = float(d["capital"])
    pos = {str(s): Pos(**{k: (int(v) if k.startswith("n_") else float(v)) for k, v in dict(p).items()})
           for s, p in dict(d["pos"]).items()}
    if not math.isfinite(capital) or any(not math.isfinite(x) for p in pos.values()
                                         for x in (p.size, p.avg_px, p.realized, p.fees, p.volume)):
        raise ValueError("a paper account snapshot holds a value that is not a number")
    return capital, pos


class PaperExchange(Exchange):
    name = "paper"

    def __init__(self, feed: LighterFeed, specs: dict[str, MarketSpec], capital_usd: float,
                 latency_place_s: float, latency_cancel_s: float, fee_bps: float = 0.0,
                 clock: Callable[[], float] = time.time, mmr: float = 0.024,
                 latency_taker_s: float = 0.4, taker_fee_bps: float | None = None,
                 modify_keeps_queue: bool = False):
        self.feed = feed
        self.specs = specs
        self.capital = capital_usd
        self.lat_place = latency_place_s
        self.lat_cancel = latency_cancel_s
        self.lat_taker = latency_taker_s
        self.fee_bps = fee_bps                      # maker fills
        self.maker_fee_bps = fee_bps
        self.taker_fee_bps = fee_bps if taker_fee_bps is None else taker_fee_bps
        self.modify_keeps_queue = modify_keeps_queue  # TxFlow modify2 keeps the order's sequence number
        self.clock = clock
        self.mmr = mmr
        self.orders: dict[int, LiveOrder] = {}
        self._pending_mod: dict[int, tuple[float, float, float]] = {}   # cid -> (price, size, at)
        # paper-2: cid -> the book cuts not yet taken by their trade messages, oldest first, each (size, price, at).
        # 12 Dec audit 2, paper2-4: a list, so that each cut expires BOOK_FIRST_S after its own book update; a sum
        # dated by the newest update kept old cuts alive on a busy level. Pruned on every new cut, dropped with the
        # order.
        self._book_cut: dict[int, list[tuple[float, float, float]]] = {}
        # 12 Dec audit 2, paper2-1/paper2-2: cid -> the level at its price last seen while the order was on its way
        # (pending). A drop of that level is a cut like one on a resting order. Dropped when it opens or is gone.
        self._seen: dict[int, float] = {}
        # 12 Dec audit 2, review E: the same for a Modify on its way, which re-queues at the back of its new price
        # (Lighter): cid -> (new price, level there last seen, since when), and the drops of that level as cuts
        # (size, price, at). Kept apart from _book_cut because the order still rests at the old price until the
        # Modify lands; moved into _book_cut when it re-queues. Dropped wherever _pending_mod is.
        self._seen_mod: dict[int, tuple[float, float, float]] = {}
        self._mod_cut: dict[int, list[tuple[float, float, float]]] = {}
        # review E: non-IOC orders cancelled while still on their way. They rest from active_at until the cancel
        # lands, so they are activated then (post-only check, queue measured) instead of trading with queue 0.
        self._unopened: set[int] = set()
        # 12 Dec audit 3, papersim-5: orders that reached the venue while their book was not ready (a data-socket
        # reconnect resets every book). Their queue and the post-only check wait for the first ready book; until then
        # they take no trade (as if the queue ahead were endless), so they never jump to the front of the level.
        # 13 Dec, O2: "ready" is _synced (a snapshot and no resync); a book with one side empty no longer holds them.
        self._unmeasured: set[int] = set()
        # 12 Dec audit 3, review F (papersim-6): cid -> when the order last opened on the venue (_activate; a Modify
        # that re-queues opens it again). A trade the paper-3 check skips uses up only the cuts recorded before then,
        # the ones seen while the order travelled; a cut recorded since belongs to a later trade's message.
        self._rested_at: dict[int, float] = {}
        # paper-3 review: (arrival, lag) with lags rising, so the front is the window's smallest lag; and since when
        # the samples have run without a gap of SKEW_WINDOW_S
        self._lags: deque[tuple[float, float]] = deque()
        self._lags_since: float | None = None
        self._skew_warned = False
        self._last_skew: tuple[float, float] | None = None    # paper2-3: (last learnt skew, when)
        # paper-1, per batch of trades (on_trades): each taker order's trades, the size it already filled into our
        # orders, and the size it gave to the queue ahead of each of our orders
        self._taker_trades: dict = {}
        self._taker_spent: dict = {}
        self._taker_q: dict = {}
        self.book = PositionBook()
        self.fills: list[Fill] = []
        self.rejects = 0
        self.post_only_rejects = 0
        self.submitted = 0
        self.cancels = 0
        self.modifies = 0

    # ------------------------------------------------------------------ Exchange port
    async def submit(self, ops: list[Approved]) -> SubmitReport:
        self.require_approved(ops)
        now = self.clock()
        rep = SubmitReport(requests_used=1)
        for a in ops:
            op = a.op
            if isinstance(op, Place):
                self.submitted += 1
                if op.cid in self.orders:
                    rep.results.append(OpResult(False, "duplicate-cid"))
                    continue
                self.orders[op.cid] = LiveOrder(
                    cid=op.cid, symbol=op.symbol, is_ask=op.is_ask, price=op.price, size=op.size,
                    orig_size=op.size, created=now, modified=now, status="pending",
                    reduce_only=op.reduce_only, tag=op.tag, tif=op.tif,
                    active_at=now + (self.lat_taker if op.tif == "ioc" else self.lat_place))
                bk = self.feed.books.get(op.symbol)
                if op.tif != "ioc" and bk is not None and _synced(bk):   # 12 Dec audit 2, paper2-1: see on_book
                    self._seen[op.cid] = bk.size_at(op.price, op.is_ask)
                rep.results.append(OpResult(True, "accepted"))
            elif isinstance(op, Modify):
                self.modifies += 1
                o = self.orders.get(op.cid)
                if o is None or o.status == "cancelling":
                    rep.results.append(OpResult(False, "unknown-order"))
                    continue
                self._pending_mod[op.cid] = (op.price, op.size, now + max(self.lat_place, self.lat_cancel))
                bk = self.feed.books.get(o.symbol)
                if o.tif != "ioc" and bk is not None and _synced(bk):   # review E: paper2-1 for a re-queue, see on_book
                    prev = self._seen_mod.get(op.cid)
                    since = prev[2] if prev is not None and abs(prev[0] - op.price) <= 1e-12 else now
                    self._seen_mod[op.cid] = (op.price, bk.size_at(op.price, o.is_ask), since)
                o.modified = now
                rep.results.append(OpResult(True, "modify-accepted"))
            elif isinstance(op, Cancel):
                self.cancels += 1
                o = self.orders.get(op.cid)
                if o is None:
                    rep.results.append(OpResult(False, "unknown-order"))
                    continue
                if o.status == "pending" and o.tif != "ioc":
                    self._unopened.add(op.cid)               # review E: it still rests until the cancel lands
                o.status = "cancelling"
                o.cancel_at = now + self.lat_cancel
                self._drop_mod(op.cid)
                rep.results.append(OpResult(True, "cancel-accepted"))
            elif isinstance(op, CancelAll):
                for o in self.orders.values():
                    if op.symbol is None or o.symbol == op.symbol:
                        if o.status != "cancelling":
                            if o.status == "pending" and o.tif != "ioc":
                                self._unopened.add(o.cid)
                            o.status = "cancelling"
                            o.cancel_at = now + self.lat_cancel
                if op.symbol is None:
                    self._pending_mod.clear()
                    self._seen_mod.clear()
                    self._mod_cut.clear()
                rep.results.append(OpResult(True, "cancel-all-accepted"))
        self.advance(now)
        return rep

    def live_orders(self, sym: str | None = None) -> list[LiveOrder]:
        return [o for o in self.orders.values() if sym is None or o.symbol == sym]

    def order(self, cid: int) -> LiveOrder | None:
        return self.orders.get(cid)

    def pos_units(self, sym: str) -> float:
        return self.book.size(sym)

    def marks(self) -> dict[str, float]:
        return {s: b.mid for s, b in self.feed.books.items() if b.mid}

    def equity(self) -> float | None:
        return self.capital + self.book.net_pnl(self.marks())

    # ------------------------------------------------------------------ a run that continues (paper.resume)
    def snapshot(self) -> dict:
        """The simulated account as plain data: collateral and each market's position record. Resting orders are
        left out on purpose: after a restart nothing rests, as after the start-up cancel on a real venue."""
        return {"capital": self.capital,
                "pos": {s: dict(p.__dict__) for s, p in self.book.pos.items() if p.n_fills or p.size}}

    def restore(self, d: dict) -> None:
        """Put a snapshot() back. Raises (KeyError, TypeError, ValueError) on anything that is not one, BEFORE it
        changes the account, so a bad file leaves a fresh account and not half of an old one."""
        capital, pos = parse_account(d)
        self.capital = capital
        self.book = PositionBook(pos)
        self.orders.clear()
        self._pending_mod.clear()
        self._book_cut.clear()
        self._seen.clear()
        self._seen_mod.clear()
        self._mod_cut.clear()
        self._unopened.clear()
        self._unmeasured.clear()
        self._rested_at.clear()

    def _drop_mod(self, cid: int) -> None:
        """A pending Modify is gone (cancelled, filled, order removed): forget it and what was seen for it."""
        self._pending_mod.pop(cid, None)
        self._seen_mod.pop(cid, None)
        self._mod_cut.pop(cid, None)

    def _forget(self, cid: int) -> None:
        """12 Dec audit 3, papersim-4: an order the venue refused or cancelled on its own is removed with every
        per-order record, so nothing it left behind (a pending Modify above all) outlives it."""
        self.orders.pop(cid, None)
        self._drop_mod(cid)
        self._book_cut.pop(cid, None)
        self._seen.pop(cid, None)
        self._unopened.discard(cid)
        self._unmeasured.discard(cid)
        self._rested_at.pop(cid, None)

    def _ro_cap(self, o: LiveOrder, qty: float) -> float:
        """12 Dec audit 3, papersim-1: the part of a fill of `qty` that a reduce-only order may take NOW, held to the
        position at fill time as the venue does: 0 when flat or when the fill would add to the position, else at most
        the position. A close of exactly the position fills in full despite float noise (a position of
        0.014299999999999998 against 0.0143: the position then lands within 1e-12 of zero, which Pos snaps to 0)."""
        if not o.reduce_only:
            return qty
        pos = self.book.size(o.symbol)
        if abs(pos) <= 1e-12 or (pos > 0) != o.is_ask:
            return 0.0
        room = abs(pos)
        if qty <= room + 1e-12:
            return qty
        return self.specs[o.symbol].floor_sz(room) or room

    def _crosses(self, o: LiveOrder, bk) -> bool:
        """A post-only order that would cross the (synced) book is refused, as on the exchange: counted, reported,
        removed. True when it was refused. An empty other side has nothing to cross (O2)."""
        ba, bb = bk.best_ask, bk.best_bid
        if (not o.is_ask and ba is not None and o.price >= ba) or (o.is_ask and bb is not None and o.price <= bb):
            self.post_only_rejects += 1
            self.rejects += 1
            if self.on_order_event:
                self.on_order_event("rejected", o, "post-only would cross")
            self._forget(o.cid)                    # papersim-4: also its pending Modify and flight cuts
            return True
        return False

    def _measure(self, sym: str) -> None:
        """12 Dec audit 3, papersim-5: orders that arrived while the book of `sym` was not ready get the post-only
        check and their queue from the first ready book. Stricter than the venue, never looser: the level may have
        shrunk during the gap, and a crossing book refuses an order the venue may have taken. 13 Dec, O2: "ready" here
        is _synced: the first snapshot measures it even with one side empty."""
        if not self._unmeasured:
            return
        bk = self.feed.books[sym]
        if not _synced(bk):
            return
        for cid in list(self._unmeasured):
            o = self.orders.get(cid)
            if o is None:
                self._unmeasured.discard(cid)
                continue
            if o.symbol != sym:
                continue
            self._unmeasured.discard(cid)
            if not self._crosses(o, bk):
                o.queue_ahead = bk.size_at(o.price, o.is_ask)

    # 13 Dec audit, acct-2/risk-3: the funding a paper pair leg has paid (-) or received (+), handed over by the
    # strategy's Leg (Leg.funding_paid). The venue settles funding into the collateral, so its liquidation distance
    # moves with it; here it enters the distance ONLY: equity() leaves it out, as Leg.equity() adds it itself.
    funding_offset: float = 0.0

    def liq_distance_pct(self, sym: str) -> float | None:
        marks = self.marks()
        gross = sum(abs(p.size) * marks.get(s, 0.0) for s, p in self.book.pos.items())
        mark = marks.get(sym)
        pos = self.book.size(sym)
        eq = self.equity()
        if not pos or not mark or eq is None or gross <= 0:
            return None
        eq += self.funding_offset
        return max(0.0, min(100.0, (eq - self.mmr * gross) / (abs(pos) * mark) * 100.0))

    # ------------------------------------------------------------------ simulation
    def advance(self, now: float | None = None) -> None:
        """Activate arrived orders, apply arrived modifies and cancels."""
        now = self.clock() if now is None else now
        for cid in list(self.orders):
            o = self.orders[cid]
            pm = self._pending_mod.get(cid)
            if (pm and now >= pm[2] and o.status == "pending" and o.tif != "ioc"
                    and o.active_at <= pm[2] + SAME_INSTANT_S):
                # 13 Dec, O3: the order reached the venue no later than its Modify (sent after it), so the venue checks
                # it first: a post-only order that would cross is refused there, and the Modify then finds nothing.
                # Paper used to move it first and rest it at the new price. Its queue is still measured when the
                # Modify re-queues it just below.
                bk = self.feed.books[o.symbol]
                if _synced(bk) and self._crosses(o, bk):    # papersim-4: _crosses also drops the Modify
                    continue
            if pm and now >= pm[2] and o.status != "cancelling":
                del self._pending_mod[cid]
                seen_mod = self._seen_mod.pop(cid, None)
                mod_cuts = self._mod_cut.pop(cid, [])
                if self.modify_keeps_queue and o.status == "open":
                    # amended in place: no re-queue at the back. Moving to a new price, assume half the level
                    # arrived before our original time (the venue keeps our sequence, the book does not say
                    # where that puts us); a size-only change keeps the queue exactly.
                    bk = self.feed.books[o.symbol]
                    if abs(pm[0] - o.price) > 1e-12:
                        if bk.ready and ((not o.is_ask and bk.best_ask is not None and pm[0] >= bk.best_ask) or
                                         (o.is_ask and bk.best_bid is not None and pm[0] <= bk.best_bid)):
                            self.post_only_rejects += 1           # an amendment that would cross is refused:
                            continue                             # the order stays where it was
                        o.queue_ahead = 0.5 * bk.size_at(pm[0], o.is_ask)
                    o.price, o.size, o.orig_size = pm[0], pm[1], pm[1]
                    continue
                o.price, o.size = pm[0], pm[1]
                o.orig_size = pm[1]
                o.status = "pending"
                o.active_at = now
                # 12 Dec audit 2, review E (paper2-1 for a re-queue): the queue is measured below on the level as it is
                # now, so the drops of that level seen since the Modify was sent become this order's cuts, as for a
                # Place that opens late. Earlier cuts at the same price stay, but only those from before the Modify
                # (the later ones are in mod_cuts already); cuts at the old price are dropped.
                since = seen_mod[2] if seen_mod is not None else now
                cuts = [c for c in self._book_cut.get(cid, ()) if abs(c[1] - o.price) <= 1e-12 and c[2] < since]
                cuts += [c for c in mod_cuts if abs(c[1] - o.price) <= 1e-12]
                if cuts:
                    self._book_cut[cid] = cuts
                else:
                    self._book_cut.pop(cid, None)
            if o.status == "pending" and now >= o.active_at:
                self._activate(o, now)
            elif (cid in self._unopened and now >= o.active_at
                  and (o.cancel_at is None or o.active_at <= o.cancel_at + SAME_INSTANT_S)):
                # review E: cancelled on its way, but it reached the venue before the cancel did: it rests until then.
                # 13 Dec, O3: at the same instant too, as the order was sent first (SAME_INSTANT_S)
                self._unopened.discard(cid)
                self._activate(o, now)
                if cid not in self.orders:         # refused as post-only
                    continue
            elif (o.tif == "ioc" and o.status == "cancelling" and now >= o.active_at
                  and (o.cancel_at is None or o.active_at <= o.cancel_at + SAME_INSTANT_S)):
                # 12 Dec audit 3, papersim-2/papersim-3: an IOC cancelled on its way that reached the venue before
                # its cancel executes there as an IOC (Lighter runs an account's transactions in nonce order, so a
                # later cancel cannot stop it). It never rests: on_trades skips IOCs. _activate_ioc removes it.
                # 13 Dec, O3: so does one that lands at the same instant as its cancel (the hedge leg's equal
                # latencies): the IOC was sent first, and the cancel then finds nothing.
                self._activate(o, now)
                continue
            if o.status == "cancelling" and o.cancel_at is not None and now >= o.cancel_at:
                del self.orders[cid]
                self._drop_mod(cid)
                self._seen.pop(cid, None)          # paper2-1: a cancel can come before the order ever opened
                self._unopened.discard(cid)
                self._unmeasured.discard(cid)      # papersim-5
                self._rested_at.pop(cid, None)     # review F

    def _activate_ioc(self, o: LiveOrder, now: float) -> None:
        """Reduce-only taker order: walks the REAL book at arrival time, fills what is inside its
        limit, cancels the rest. Standard tier charges no taker fee; fee_bps applies if set."""
        sp = self.specs[o.symbol]
        bk = self.feed.books[o.symbol]
        left = self._ro_cap(o, o.size)              # 12 Dec audit 3, papersim-1: the venue drops the rest
        got = cost = 0.0
        if bk.ready:
            if o.is_ask:      # selling into bids, best first
                levels = sorted(bk.bids.items(), reverse=True)
                ok = lambda p: sp.px_f(p) >= o.price - 1e-12
            else:
                levels = sorted(bk.asks.items())
                ok = lambda p: sp.px_f(p) <= o.price + 1e-12
            for p, s in levels:
                if left <= sp.step / 2 or not ok(p):
                    break
                take = min(left, sp.sz_f(s))
                got += take
                cost += take * sp.px_f(p)
                left -= take
        del self.orders[o.cid]
        if got > 0:
            px = cost / got
            f = Fill(o.symbol, o.is_ask, px, sp.floor_sz(got) or got, now, o.cid,
                     fee_usd=cost * self.taker_fee_bps / 1e4, maker=False, mid=bk.mid)
            self.book.apply(f)
            self.fills.append(f)
            if self.on_fill:
                self.on_fill(f)
        if self.on_order_event:
            self.on_order_event("ioc-done", o, f"filled {got:.6f} of {o.size:.6f}")

    def _activate(self, o: LiveOrder, now: float) -> None:
        # paper2-1: from here on, on_book cuts the queue itself; the cuts seen while it was on its way stay in _book_cut
        self._seen.pop(o.cid, None)
        if o.tif == "ioc":
            self._activate_ioc(o, now)
            return
        bk = self.feed.books[o.symbol]
        self._unmeasured.discard(o.cid)            # a Modify that lands re-queues it on the book as it is now
        # review F (papersim-6): the cuts in _book_cut now are the flight cuts; any added from here on are not. The
        # time of this call, not active_at: a flight cut can be stamped after active_at while a due order waits for
        # advance(). (Removed again if it is refused just below: _forget.)
        self._rested_at[o.cid] = now
        if _synced(bk):                            # 13 Dec, O2: one side may be empty (see _synced)
            if self._crosses(o, bk):               # papersim-4: removed with its pending Modify and cuts
                return
            o.queue_ahead = bk.size_at(o.price, o.is_ask)
        else:
            # 12 Dec audit 3, papersim-5: no book to measure on (a reconnect is resyncing it). Queue 0 here would put
            # the order at the front of the level for good (on_book only lowers a queue): measure it, and run the
            # post-only check, on the first ready book instead (_measure); until then it takes no trade.
            self._unmeasured.add(o.cid)
        if o.status == "cancelling":               # review E: rests until its cancel lands; no "open" event
            return
        o.status = "open"
        if self.on_order_event:
            self.on_order_event("open", o, "")

    def on_book(self, sym: str) -> None:
        """Real level shrank: the queue ahead of us cannot be longer than the level itself."""
        bk = self.feed.books[sym]
        now = self.clock()
        self._measure(sym)                          # papersim-5: orders that arrived while this book resynced
        for o in self.orders.values():
            if (o.symbol == sym and (o.status == "pending" or o.cid in self._unopened) and o.tif != "ioc"
                    and _synced(bk)):                 # O2: tracked on a one-sided book too, as it opens on one
                # 12 Dec audit 2, paper2-1/paper2-2: the order is on its way (or due, but not yet opened: the strategy
                # advances paper only on its tick, a submit or a trade batch). It will open on the level as the book
                # shows it then, so a trade this update already shows must not shorten its queue again when its
                # message comes: record the drop as a cut. A drop by cancels is recorded too: stricter, see BOOK_FIRST_S.
                lvl = bk.size_at(o.price, o.is_ask)
                seen = self._seen.get(o.cid)
                if seen is not None and lvl < seen:
                    self._add_cut(o, seen - lvl, now)
                self._seen[o.cid] = lvl
            elif o.symbol == sym and o.status in ("open", "cancelling") and o.queue_ahead > 0:
                lvl = bk.size_at(o.price, o.is_ask)
                if lvl < o.queue_ahead:
                    # 12 Dec audit, paper-2: remember what this update removed, so that the trade message behind it
                    # (if a trade caused it) does not shorten the queue a second time in _match
                    self._add_cut(o, o.queue_ahead - lvl, now)
                    o.queue_ahead = lvl
        # 12 Dec audit 2, review E: a Modify on its way that will re-queue at its new price: a drop of that level is
        # a cut for the re-queued order, exactly as for a Place on its way (above)
        for cid, (mp, seen, since) in list(self._seen_mod.items()):
            o = self.orders.get(cid)
            if o is None or o.symbol != sym or o.status == "cancelling" or not _synced(bk):
                continue
            lvl = bk.size_at(mp, o.is_ask)
            if lvl < seen:
                self._add_cut(o, seen - lvl, now, mp, self._mod_cut)
            self._seen_mod[cid] = (mp, lvl, since)
        # 12 Dec audit 3, papersim-4: _pending_mod too, as a backstop for any removal path that skips _drop_mod
        for d in (self._book_cut, self._seen, self._seen_mod, self._mod_cut, self._pending_mod, self._rested_at):
            for cid in [c for c in d if c not in self.orders]:
                del d[cid]
        self._unmeasured.intersection_update(self.orders)

    def _add_cut(self, o: LiveOrder, size: float, now: float, price: float | None = None,
                 store: dict | None = None) -> None:
        """12 Dec audit 2, paper2-4: a new cut is kept beside the earlier ones, each with its own date, so each expires
        BOOK_FIRST_S after its own book update. Expired cuts and cuts at another price are dropped here, so the list
        holds at most the cuts of the last BOOK_FIRST_S. (review E: price/store default to the order's price and
        _book_cut; a pending Modify's cuts use its new price and _mod_cut.)"""
        price = o.price if price is None else price
        store = self._book_cut if store is None else store
        cuts = [c for c in store.get(o.cid, ())
                if abs(c[1] - price) <= 1e-12 and now - c[2] <= BOOK_FIRST_S]
        cuts.append((size, price, now))
        store[o.cid] = cuts

    def _take_cut(self, o: LiveOrder, size: float, now: float, price: float | None = None,
                  store: dict | None = None, until: float | None = None) -> float:
        """paper-2: how much of a trade at our price (size) the cuts the book already made take, oldest cut first
        (paper2-4: the trade messages behind them come in that order); the cuts are reduced by it. An expired cut
        or one at another price takes nothing and is dropped. 12 Dec audit 3, review F: with `until`, a cut recorded
        at or after it takes nothing and is kept as it is (a tie counts as after: the stricter side)."""
        price = o.price if price is None else price
        store = self._book_cut if store is None else store
        taken = 0.0
        keep = []
        for c_size, c_price, c_at in store.get(o.cid, ()):
            if abs(c_price - price) > 1e-12 or now - c_at > BOOK_FIRST_S:
                continue
            if until is not None and c_at >= until:
                keep.append((c_size, c_price, c_at))
                continue
            done = min(c_size, size - taken)
            taken += done
            if c_size - done > 1e-12:
                keep.append((c_size - done, c_price, c_at))
        if keep:
            store[o.cid] = keep
        else:
            store.pop(o.cid, None)
        return taken

    def _flight_trade(self, sym: str, tr: Trade, now: float) -> None:
        """12 Dec audit 2, review E: a trade message that arrives while our order (or its Modify) is still on its way
        takes the cut its book update made, as it would on a resting order; it touches nothing else (the order is
        not on the venue yet). Otherwise the cut outlives its trade and swallows the first real trade after the
        order rests. Never looser than the venue: a message whose book update has not come yet takes an earlier cut,
        and its own update then makes a new cut that can only absorb a later trade."""
        for o in self.orders.values():
            if o.symbol != sym or o.tif == "ioc" or tr.taker_is_buy != o.is_ask:
                continue
            if ((o.status == "pending" or o.cid in self._unopened) and o.cid in self._book_cut
                    and abs(tr.price - o.price) <= 1e-12):
                self._take_cut(o, tr.size, now)
            sm = self._seen_mod.get(o.cid)
            if sm is not None and o.cid in self._mod_cut and abs(tr.price - sm[0]) <= 1e-12:
                self._take_cut(o, tr.size, now, sm[0], self._mod_cut)

    @staticmethod
    def _taker_key(tr: Trade):
        """One taker order = the trades of one taker account at one timestamp on one side (it may sweep several
        levels). Unknown accounts: each trade on its own."""
        acct = tr.bid_account if tr.taker_is_buy else tr.ask_account
        if acct in (None, -1, ""):
            return ("trade", tr.trade_id, tr.ts_ms)
        return (acct, tr.ts_ms, tr.taker_is_buy)

    def on_trades(self, sym: str, trades: list[Trade]) -> None:
        now = self.clock()
        self.advance(now)
        # how much each real taker order can still fill of OUR orders in this batch: a trade through our price
        # would have hit us first, but never for more than the taker order's own size. 12 Dec audit, paper-1: and
        # only from its trades at or through our price (_match); what it spent at better prices went to other makers
        self._taker_trades = {}
        self._taker_spent = {}
        self._taker_q = {}
        for tr in trades:
            self._taker_trades.setdefault(self._taker_key(tr), []).append(tr)
        # 12 Dec audit, paper-1 (review): one taker order fills from the touch outward on the venue, so its trade at
        # our price used up the queue ahead of us before its trades through our price reached us. Put each known
        # taker order's trades in that order, in the places they hold in the batch: then what it gave the queue is
        # subtracted from its through-fill cap however the batch was listed. Trades of different takers keep their
        # order, and a sweep already listed from the touch outward is unchanged (the sort is stable).
        order = list(trades)
        slots: dict = {}
        for i, tr in enumerate(trades):
            slots.setdefault(self._taker_key(tr), []).append(i)
        for key, idx in slots.items():
            if len(idx) > 1 and key[0] != "trade":
                g = sorted((trades[i] for i in idx), key=lambda t: t.price if t.taker_is_buy else -t.price)
                for i, t in zip(idx, g):
                    order[i] = t
        skew, tol = self._trade_clock(now)
        self._measure(sym)                          # papersim-5: the book may be ready again before on_book ran
        for tr in order:
            self._flight_trade(sym, tr, now)
            for o in sorted(self.orders.values(), key=lambda x: (x.created, x.cid)):
                if o.symbol != sym or o.status not in ("open", "cancelling") or o.size <= 1e-12:
                    continue
                # 12 Dec audit 3, papersim-3: an IOC never rests on the book; it fills only in _activate_ioc.
                # papersim-5: an order whose queue is not measured yet takes no trade.
                if o.tif == "ioc" or o.cid in self._unmeasured:
                    continue
                if o.status == "cancelling" and o.cancel_at is not None and now >= o.cancel_at:
                    continue
                if now < o.active_at:
                    continue
                # 12 Dec audit, paper-3: a late message can carry a trade that executed before our order rested on
                # the venue; it cannot have hit us. ts_ms 0 = unknown (dYdX, tests): checked on arrival time only.
                # The stamp is moved onto our clock by the estimated skew (review; 0 until it is known)
                if tr.ts_ms > 0 and _venue_s(tr.ts_ms) + skew < o.active_at - tol:
                    # 12 Dec audit 3, papersim-6: such a trade is what a book update seen while the order travelled
                    # already cut: it still uses up that cut (never the queue, never a fill), or the stale cut would
                    # swallow the first real trade after the order rested. Review F: only a cut recorded while the
                    # order travelled; one recorded since it rested belongs to a later trade (taking it would count
                    # that later trade twice, looser than the venue)
                    if (tr.taker_is_buy == o.is_ask and o.cid in self._book_cut
                            and abs(tr.price - o.price) <= 1e-12):
                        self._take_cut(o, tr.size, now, until=self._rested_at.get(o.cid, o.active_at))
                    continue
                self._match(o, tr, now)
        self._note_lag(now, trades)

    def _skew(self, now: float) -> float:
        """12 Dec audit, paper-3 review: our clock minus the venue's (plus the fastest delivery), from earlier
        batches; 0 while unknown."""
        while self._lags and self._lags[0][0] < now - SKEW_WINDOW_S:
            self._lags.popleft()
        if not self._lags:
            self._lags_since = None
            return 0.0
        if self._lags_since is None or now - self._lags_since < SKEW_WARMUP_S:
            return 0.0
        skew = self._lags[0][1]
        if abs(skew) > TRADE_TS_TOL_S and not self._skew_warned:
            self._skew_warned = True
            log.warning("paper: this computer's clock and the venue's differ by about %.1f s (more than the %.1f s "
                        "tolerance); trade times are corrected by it", skew, TRADE_TS_TOL_S)
        self._last_skew = (skew, now)
        return skew

    def _trade_clock(self, now: float) -> tuple[float, float]:
        """(skew, tolerance) for the paper-3 check of a trade's venue stamp against our order's rest time.

        12 Dec audit 2, paper2-2: once a skew is learnt, no tolerance. The estimate is the skew plus the fastest
        delivery, so a stamp corrected by it is never earlier than the trade really was: a trade it puts before our
        order rested really was, and the 1 s tolerance only let such trades (already in the book our queue was
        measured on) hit us a second time. paper2-3: the last learnt skew stays in use through a quiet window and
        the warm-up after it, up to SKEW_KEEP_S. With none learnt (a fresh start): no correction, 1 s tolerance."""
        self._skew(now)                                     # refreshes _last_skew while the window has one
        if self._last_skew is not None and now - self._last_skew[1] <= SKEW_KEEP_S:
            return self._last_skew[0], 0.0
        return 0.0, TRADE_TS_TOL_S

    def _note_lag(self, now: float, trades: list[Trade]) -> None:
        stamps = [_venue_s(t.ts_ms) for t in trades if t.ts_ms > 0]
        if not stamps:
            return
        lag = now - max(stamps)
        if not self._lags:
            self._lags_since = now
        while self._lags and self._lags[-1][1] >= lag:
            self._lags.pop()
        self._lags.append((now, lag))

    def _match(self, o: LiveOrder, tr: Trade, now: float) -> None:
        if o.is_ask:
            if not tr.taker_is_buy:
                return
            through, at = tr.price > o.price + 1e-12, abs(tr.price - o.price) <= 1e-12
        else:
            if tr.taker_is_buy:
                return
            through, at = tr.price < o.price - 1e-12, abs(tr.price - o.price) <= 1e-12
        if not (through or at):
            return
        avail = tr.size
        key = self._taker_key(tr)
        if at:
            # 12 Dec audit, paper-2: the part of this trade that a book update already cut from our queue went to the
            # makers ahead of us; it neither shortens the queue again nor fills us
            spent = self._take_cut(o, avail, now) if o.cid in self._book_cut else 0.0
            avail -= spent
            take = min(o.queue_ahead, avail)
            o.queue_ahead -= take
            avail -= take
            spent += take
            if spent > 0:
                self._taker_q[(key, o.cid)] = self._taker_q.get((key, o.cid), 0.0) + spent
            if avail <= 1e-12:
                return
        # 12 Dec audit, paper-1: this taker order reached our price with only its trades at or through it, less what
        # it gave the queue ahead of this order and what it already filled into our orders (shared, so two of our
        # orders cannot both take the same size). Its trades at better prices went to other makers first.
        batch = self._taker_trades.get(key) or [tr]
        if o.is_ask:
            reach = sum(t.size for t in batch if t.price >= o.price - 1e-12)
        else:
            reach = sum(t.size for t in batch if t.price <= o.price + 1e-12)
        left = reach - self._taker_spent.get(key, 0.0) - self._taker_q.get((key, o.cid), 0.0)
        qty = min(o.size, avail if at else o.size, left)
        if qty <= 1e-12:
            return
        # 12 Dec audit 3, papersim-1: a reduce-only order is held to the position at fill time. With nothing left to
        # reduce (flat, or the position already turned) the venue cancels it (Lighter: canceled-reduce-only); paper
        # used to fill it and open a reversed, unhedged position.
        qty = self._ro_cap(o, qty)
        if qty <= 1e-12:
            if self.on_order_event:
                self.on_order_event("cancelled", o, "reduce-only: nothing to reduce")
            self._forget(o.cid)
            return
        qty = self.specs[o.symbol].floor_sz(qty) or qty
        if qty <= 1e-12:
            return
        self._taker_spent[key] = self._taker_spent.get(key, 0.0) + qty
        fee = qty * o.price * self.fee_bps / 1e4
        f = Fill(o.symbol, o.is_ask, o.price, qty, now, o.cid, fee_usd=fee, maker=True,
                 mid=self.feed.books[o.symbol].mid,
                 counterparty=tr.bid_account if tr.taker_is_buy else tr.ask_account)
        o.size -= qty
        self.book.apply(f)
        self.fills.append(f)
        if o.size <= self.specs[o.symbol].step / 2:
            self.orders.pop(o.cid, None)
            self._drop_mod(o.cid)
        if self.on_fill:
            self.on_fill(f)
