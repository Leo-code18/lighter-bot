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
TRADE_TS_TOL_S = 1.0
# 12 Dec audit, paper-3 (review): the venue's clock and this computer's can differ by more than the tolerance, and
# paper checks no skew. The offset is estimated as the smallest (arrival - venue stamp) over this window of our
# clock: that is the skew plus the fastest delivery, never less than the skew, so a correction by it never skips a
# trade that the true skew would let through. A late message has a larger lag and cannot lower it. Used only after
# the samples have run for SKEW_WARMUP_S; before that (and after a quiet window) the bare check applies.
SKEW_WINDOW_S = 300.0
SKEW_WARMUP_S = 60.0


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
        self._book_cut: dict[int, tuple[float, float, float]] = {}      # paper-2: cid -> (cut size, price, at)
        # paper-3 review: (arrival, lag) with lags rising, so the front is the window's smallest lag; and since when
        # the samples have run without a gap of SKEW_WINDOW_S
        self._lags: deque[tuple[float, float]] = deque()
        self._lags_since: float | None = None
        self._skew_warned = False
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
                rep.results.append(OpResult(True, "accepted"))
            elif isinstance(op, Modify):
                self.modifies += 1
                o = self.orders.get(op.cid)
                if o is None or o.status == "cancelling":
                    rep.results.append(OpResult(False, "unknown-order"))
                    continue
                self._pending_mod[op.cid] = (op.price, op.size, now + max(self.lat_place, self.lat_cancel))
                o.modified = now
                rep.results.append(OpResult(True, "modify-accepted"))
            elif isinstance(op, Cancel):
                self.cancels += 1
                o = self.orders.get(op.cid)
                if o is None:
                    rep.results.append(OpResult(False, "unknown-order"))
                    continue
                o.status = "cancelling"
                o.cancel_at = now + self.lat_cancel
                self._pending_mod.pop(op.cid, None)
                rep.results.append(OpResult(True, "cancel-accepted"))
            elif isinstance(op, CancelAll):
                for o in self.orders.values():
                    if op.symbol is None or o.symbol == op.symbol:
                        if o.status != "cancelling":
                            o.status = "cancelling"
                            o.cancel_at = now + self.lat_cancel
                if op.symbol is None:
                    self._pending_mod.clear()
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

    def liq_distance_pct(self, sym: str) -> float | None:
        marks = self.marks()
        gross = sum(abs(p.size) * marks.get(s, 0.0) for s, p in self.book.pos.items())
        mark = marks.get(sym)
        pos = self.book.size(sym)
        eq = self.equity()
        if not pos or not mark or eq is None or gross <= 0:
            return None
        return max(0.0, min(100.0, (eq - self.mmr * gross) / (abs(pos) * mark) * 100.0))

    # ------------------------------------------------------------------ simulation
    def advance(self, now: float | None = None) -> None:
        """Activate arrived orders, apply arrived modifies and cancels."""
        now = self.clock() if now is None else now
        for cid in list(self.orders):
            o = self.orders[cid]
            pm = self._pending_mod.get(cid)
            if pm and now >= pm[2] and o.status != "cancelling":
                del self._pending_mod[cid]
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
            if o.status == "pending" and now >= o.active_at:
                self._activate(o, now)
            if o.status == "cancelling" and o.cancel_at is not None and now >= o.cancel_at:
                del self.orders[cid]
                self._pending_mod.pop(cid, None)

    def _activate_ioc(self, o: LiveOrder, now: float) -> None:
        """Reduce-only taker order: walks the REAL book at arrival time, fills what is inside its
        limit, cancels the rest. Standard tier charges no taker fee; fee_bps applies if set."""
        sp = self.specs[o.symbol]
        bk = self.feed.books[o.symbol]
        left = o.size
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
        if o.tif == "ioc":
            self._activate_ioc(o, now)
            return
        bk = self.feed.books[o.symbol]
        if bk.ready:
            ba, bb = bk.best_ask, bk.best_bid
            if (not o.is_ask and ba is not None and o.price >= ba) or (o.is_ask and bb is not None and o.price <= bb):
                self.post_only_rejects += 1
                self.rejects += 1
                if self.on_order_event:
                    self.on_order_event("rejected", o, "post-only would cross")
                del self.orders[o.cid]
                return
            o.queue_ahead = bk.size_at(o.price, o.is_ask)
        o.status = "open"
        if self.on_order_event:
            self.on_order_event("open", o, "")

    def on_book(self, sym: str) -> None:
        """Real level shrank: the queue ahead of us cannot be longer than the level itself."""
        bk = self.feed.books[sym]
        now = self.clock()
        for o in self.orders.values():
            if o.symbol == sym and o.status in ("open", "cancelling") and o.queue_ahead > 0:
                lvl = bk.size_at(o.price, o.is_ask)
                if lvl < o.queue_ahead:
                    # 12 Dec audit, paper-2: remember what this update removed, so that the trade message behind it
                    # (if a trade caused it) does not shorten the queue a second time in _match
                    c = self._book_cut.get(o.cid)
                    prev = c[0] if c and c[1] == o.price and now - c[2] <= BOOK_FIRST_S else 0.0
                    self._book_cut[o.cid] = (prev + o.queue_ahead - lvl, o.price, now)
                    o.queue_ahead = lvl
        for cid in [c for c in self._book_cut if c not in self.orders]:
            del self._book_cut[cid]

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
        skew = self._skew(now)
        for tr in order:
            for o in sorted(self.orders.values(), key=lambda x: (x.created, x.cid)):
                if o.symbol != sym or o.status not in ("open", "cancelling") or o.size <= 1e-12:
                    continue
                if o.status == "cancelling" and o.cancel_at is not None and now >= o.cancel_at:
                    continue
                if now < o.active_at:
                    continue
                # 12 Dec audit, paper-3: a late message can carry a trade that executed before our order rested on
                # the venue; it cannot have hit us. ts_ms 0 = unknown (dYdX, tests): checked on arrival time only.
                # The stamp is moved onto our clock by the estimated skew (review; 0 until it is known)
                if tr.ts_ms > 0 and _venue_s(tr.ts_ms) + skew < o.active_at - TRADE_TS_TOL_S:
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
        return skew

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
            spent = 0.0
            c = self._book_cut.get(o.cid)
            if c is not None:
                # 12 Dec audit, paper-2: the part of this trade that a book update already cut from our queue went
                # to the makers ahead of us; it neither shortens the queue again nor fills us
                if abs(c[1] - o.price) > 1e-12 or now - c[2] > BOOK_FIRST_S:
                    del self._book_cut[o.cid]
                else:
                    done = min(c[0], avail)
                    avail -= done
                    spent += done
                    if c[0] - done > 1e-12:
                        self._book_cut[o.cid] = (c[0] - done, c[1], c[2])
                    else:
                        del self._book_cut[o.cid]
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
            self._pending_mod.pop(o.cid, None)
        if self.on_fill:
            self.on_fill(f)
