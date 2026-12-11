"""Fix of the 12 Dec audit, feeds-2: LighterFeed reconnects when no DATA frame came for 15 s. The neighbouring cases:
a socket that keeps sending data (with pings in between) is left alone, and pongs are not data."""
import asyncio
import json
import types

from lbot import marketdata
from lbot.envs import ENVS
from lbot.marketdata import LighterFeed
from tests.conftest import BTC


class _Script:
    """A socket that plays `frames` (dicts), one per `step` seconds of the fake monotonic clock, then stops the feed."""

    def __init__(self, mono, feed, frames, step=1.0):
        self.mono, self.feed, self.frames, self.step = mono, feed, list(frames), step
        self.sent = []

    async def send(self, m):
        self.sent.append(json.loads(m))

    async def recv(self):
        if not self.frames:
            self.feed._stop = True
            return json.dumps({"type": "ping"})
        self.mono[0] += self.step
        return json.dumps(self.frames.pop(0))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _book(nonce):
    return {"type": "subscribed/order_book", "channel": "order_book:1",
            "order_book": {"bids": [{"price": "80000.0", "size": "1.00000"}],
                           "asks": [{"price": "80001.0", "size": "1.00000"}], "nonce": nonce}}


def _run(monkeypatch, frames, step=1.0):
    mono = [1000.0]
    feed = LighterFeed(ENVS["rh"], {"BTC": BTC}, readonly=True, clock=lambda: mono[0])
    monkeypatch.setattr(marketdata, "time", types.SimpleNamespace(monotonic=lambda: mono[0], time=lambda: mono[0]))

    async def sleep(s):
        mono[0] += s
    monkeypatch.setattr(marketdata.asyncio, "sleep", sleep)
    socks = []

    def connect(*a, **k):
        if socks:                       # a second connection: the first one was dropped; stop here
            feed._stop = True
        socks.append(_Script(mono, feed, frames if not socks else [], step))
        return socks[-1]
    monkeypatch.setattr(marketdata.websockets, "connect", connect)
    asyncio.run(asyncio.wait_for(feed.run(), 5))
    return feed, socks


def test_feeds2_data_with_pings_in_between_keeps_the_socket(monkeypatch):
    stats = {"type": "update/market_stats", "channel": "market_stats:1", "market_stats": {"market_id": 1}}
    frames = [_book(1)] + [stats if i % 10 == 9 else {"type": "ping"} for i in range(120)]   # data every 10 s
    feed, socks = _run(monkeypatch, frames)
    assert len(socks) == 1 and feed.reconnects == 0
    pings = sum(f == {"type": "ping"} for f in frames)
    assert sum(m == {"type": "pong"} for m in socks[0].sent) >= pings   # every server ping still answered


def test_feeds2_pongs_are_not_data(monkeypatch):
    frames = [_book(1)] + [{"type": "pong"}] * 30
    feed, socks = _run(monkeypatch, frames)
    assert len(socks) == 2                                               # reconnected after 15 s of pongs only
    assert feed.last_msg == 1001.0                                       # set by the book, not by a pong
