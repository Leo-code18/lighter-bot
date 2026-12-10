"""A feed the exchange accepts and then closes at once must back off (11 Dec 2026, 07:37: Lighter Core answered every
connection with "1000 (OK) connection rejected" for 10 s and the bot tried again every second: the back-off was reset
at the handshake, so it never grew)."""
import asyncio
import json
import time
import types

import pytest

from lbot import marketdata
from lbot.envs import ENVS
from lbot.marketdata import LighterFeed
from tests.conftest import BTC


class Rejecting:
    """The handshake works, the first read fails: what "connection rejected" looks like from here."""

    async def send(self, m):
        pass

    async def recv(self):
        raise ConnectionError("received 1000 (OK) connection rejected")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class Healthy(Rejecting):
    def __init__(self, mono, feed, n):
        self.mono, self.feed, self.n = mono, feed, n

    async def recv(self):
        self.mono[0] += 4.0                         # a message every 4 s of the monotonic clock
        self.n -= 1
        if self.n < 0:
            raise ConnectionError("gone")
        return json.dumps({"type": "update/market_stats", "market_stats": {}})


@pytest.fixture
def harness(monkeypatch, clock):
    feed = LighterFeed(ENVS["rh"], {"BTC": BTC}, readonly=True, clock=clock)
    mono, sleeps = [1000.0], []

    async def sleep(s):
        sleeps.append(s)
        mono[0] += s

    # the module's own names only: the event loop reads the real time.monotonic
    monkeypatch.setattr(marketdata, "time", types.SimpleNamespace(monotonic=lambda: mono[0], time=time.time))
    monkeypatch.setattr(marketdata.asyncio, "sleep", sleep)
    return feed, mono, sleeps


async def test_a_feed_that_is_accepted_and_closed_at_once_backs_off(harness, monkeypatch):
    feed, mono, sleeps = harness
    n = [0]

    def connect(*a, **k):
        n[0] += 1
        if n[0] > 7:
            feed._stop = True
        return Rejecting()
    monkeypatch.setattr(marketdata.websockets, "connect", connect)
    await asyncio.wait_for(feed.run(), 5)
    assert sleeps[:7] == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0] and not feed.connected


async def test_a_connection_that_held_starts_the_back_off_again_from_one_second(harness, monkeypatch):
    feed, mono, sleeps = harness
    plan = ["reject", "reject", "short", "reject", "held", "reject", "stop"]
    n = [0]

    def connect(*a, **k):
        kind = plan[n[0]]
        n[0] += 1
        if kind == "stop":
            feed._stop = True
            return Rejecting()
        if kind == "reject":
            return Rejecting()
        return Healthy(mono, feed, 2 if kind == "short" else 4)        # up for 8 s, or for 16 s
    monkeypatch.setattr(marketdata.websockets, "connect", connect)
    await asyncio.wait_for(feed.run(), 5)
    # two rejections (1, 2), a connection that lasted 8 s does not reset it (4), a rejection (8),
    # one that lasted 16 s does (1), and the rejection after it starts over (2)
    assert sleeps[:6] == [1.0, 2.0, 4.0, 8.0, 1.0, 2.0]
