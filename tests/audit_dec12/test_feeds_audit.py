"""Audit 12 Dec 2026, area: feeds (websocket loops, reconnect, staleness, paper fills around a reconnect).

Each test asserts the CORRECT behaviour and fails on the audited code (branch aud-dec12)."""
import asyncio
import json
import types

import pytest

from lbot import marketdata
from lbot.envs import ENVS
from lbot.marketdata import LighterFeed
from lbot.orders import LiveOrder
from lbot.paper import PaperExchange
from tests.conftest import BTC


def _levels(pairs):
    return [{"price": f"{p:.1f}", "size": f"{s:.5f}"} for p, s in pairs]


def _ob(kind, bids, asks, nonce, begin=None):
    ob = {"bids": _levels(bids), "asks": _levels(asks), "nonce": nonce}
    if begin is not None:
        ob["begin_nonce"] = begin
    return {"type": kind, "channel": "order_book:1", "order_book": ob}


def _tr(tid, px, sz, taker_sell, ts_ms):
    return {"trade_id": tid, "price": f"{px:.1f}", "size": f"{sz:.5f}", "timestamp": ts_ms,
            "is_maker_ask": not taker_sell, "ask_account_id": 7, "bid_account_id": 8}


@pytest.mark.xfail(strict=False, reason="feeds-1: the test does not prove the fault; left open")
def test_feeds_trades_missed_during_a_reconnect_still_reach_the_paper_fill_model(clock):
    """MED. LighterFeed.handle (lbot/marketdata.py:198) never forwards the trades of a `subscribed/trade` message
    ("the snapshot is history, not news"), not even after a RE-connect, when that snapshot holds the real trades that
    printed while the socket was down. The dedupe set `_seen_trade_ids` survives the reconnect, so the unseen ones
    are exactly the missed trades, but they are dropped. A paper resting order that such a trade went through is then
    never filled (or filled late, by some later trade), and it sits on the book above the best ask: on the real
    venue it would have been filled at its price.

    Why it matters: all three running paper bots lose their Lighter market-data socket about once an hour
    (1012 service restart, "no data for 15 s", "no close frame"); every trade-through in that window is a maker fill
    the paper model skips. The skipped fills are the adverse ones (price ran through the quote), so paper PnL and
    mark-outs look better than a real exchange's, and the position/boost bookkeeping drifts from what a live bot
    would have held.

    Fix: in LighterFeed.handle, for a `subscribed/trade` that arrives after a reconnect (the dedupe set is not
    empty), forward the trades not already seen (optionally only those newer than the last seen trade's timestamp)
    to on_trades; keep dropping the snapshot on the very first subscribe. TxFlowFeed has the same gap (`_warm` drops
    the whole first push after a resubscribe, txflow_marketdata.py:202)."""
    feed = LighterFeed(ENVS["rh"], {"BTC": BTC}, readonly=True, clock=clock)
    ex = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, clock=clock)
    feed.on_trades.append(ex.on_trades)
    feed.on_book.append(ex.on_book)
    ms = lambda: int(clock.t * 1000)                                                     # noqa: E731

    # first connection: book and the trade history (history: correctly not forwarded)
    feed.handle(_ob("subscribed/order_book", [(80000.0, 1.0), (79999.0, 2.0)], [(80001.0, 1.0)], 10))
    feed.handle({"type": "subscribed/trade", "channel": "trade:1",
                 "trades": [_tr(1, 80000.0, 0.1, True, ms() - 5000), _tr(2, 80001.0, 0.1, False, ms() - 4000)]})
    # our paper bid rests at 79999, behind 2.0 of real queue
    ex.orders[1] = LiveOrder(cid=1, symbol="BTC", is_ask=False, price=79999.0, size=0.01, orig_size=0.01,
                             created=clock.t, modified=clock.t, status="open", active_at=clock.t, queue_ahead=2.0)
    clock.t += 1.0
    feed.handle({"type": "update/trade", "channel": "trade:1", "trades": [_tr(3, 80001.0, 0.2, False, ms())]})
    assert not ex.fills                                         # a buy at the ask does not touch our bid

    # the socket drops (what LighterFeed.run's finally does)
    feed.connected = False
    for b in feed.books.values():
        b.reset()
    clock.t += 1.0
    swept = [_tr(4, 79999.0, 2.0, True, ms()), _tr(5, 79990.0, 1.0, True, ms())]   # a seller sweeps through 79999
    clock.t += 1.0

    # reconnect: fresh book, and the trade snapshot that includes the two trades printed while we were away
    feed.connected = True
    feed.handle(_ob("subscribed/order_book", [(79989.0, 1.0)], [(79990.0, 1.0)], 50))
    feed.handle({"type": "subscribed/trade", "channel": "trade:1",
                 "trades": [_tr(1, 80000.0, 0.1, True, ms() - 8000), _tr(2, 80001.0, 0.1, False, ms() - 7000),
                            _tr(3, 80001.0, 0.2, False, ms() - 2000)] + swept})

    assert feed.books["BTC"].best_ask == 79990.0
    assert [(f.price, round(f.size, 5)) for f in ex.fills] == [(79999.0, 0.01)], (
        f"the real trade at 79990 went through our 79999 bid while the socket was down; paper fills: {ex.fills}, "
        f"order still resting: {ex.orders.get(1)}")


class _PingOnly:
    """A socket that delivers one book snapshot and then only the server's keep-alive pings, one per second."""

    def __init__(self, mono, feed, n=120):
        self.mono, self.feed, self.n, self.first = mono, feed, n, True

    async def send(self, m):
        pass

    async def recv(self):
        if self.first:
            self.first = False
            return json.dumps(_ob("subscribed/order_book", [(80000.0, 1.0)], [(80001.0, 1.0)], 1))
        self.mono[0] += 1.0
        self.n -= 1
        if self.n <= 0:
            self.feed._stop = True
        return json.dumps({"type": "ping"})

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


async def test_feeds_lighter_feed_that_only_receives_pings_is_reconnected(monkeypatch):
    """MED. LighterFeed.run (lbot/marketdata.py:248-260) treats ANY frame as proof of life: its 15 s idle timeout
    is on `ws.recv()`, and the server's own {"type": "ping"} frames satisfy it. A socket whose subscriptions died
    (no book, trade or market_stats frames) but whose keep-alive still runs is never closed and resubscribed. The
    controller does mark the venue down (feed.last_msg is only set by data frames; _update_health,
    delta_neutral.py:2001), but nothing ever repairs it: the leg stays down with a frozen book until
    outage.flatten_after_min (60 min) flattens the other leg. The sibling feeds get this right: TxFlowFeed and HlFeed
    reconnect when no DATA frame came for 20 s (txflow_marketdata.py:263, hyperliquid.py:257), pongs excluded.

    Why it matters: a silent-but-pinging socket costs an hour of no quoting plus an urgent flatten of the healthy
    leg, where a reconnect would have fixed it in seconds. Hits the running paper bots if it happens.

    Fix: keep the time of the last DATA frame (not ping/pong) and raise ConnectionError("no data for 15 s") when it
    is older than the idle limit, as the TxFlow/HL loops do."""
    mono = [1000.0]
    feed = LighterFeed(ENVS["rh"], {"BTC": BTC}, readonly=True, clock=lambda: mono[0])
    monkeypatch.setattr(marketdata, "time", types.SimpleNamespace(monotonic=lambda: mono[0], time=lambda: mono[0]))

    async def sleep(s):
        mono[0] += s
    monkeypatch.setattr(marketdata.asyncio, "sleep", sleep)
    connects = []

    def connect(*a, **k):
        connects.append(mono[0])
        if len(connects) >= 2:
            feed._stop = True
        return _PingOnly(mono, feed)
    monkeypatch.setattr(marketdata.websockets, "connect", connect)
    await asyncio.wait_for(feed.run(), 5)
    assert len(connects) >= 2 and connects[1] - connects[0] <= 30.0, (
        f"{mono[0] - 1000:.0f} s of pings only, no data frame, and the feed never reconnected "
        f"(connects at {[c - 1000 for c in connects]}; last data frame at {feed.last_msg - 1000:.0f} s)")
