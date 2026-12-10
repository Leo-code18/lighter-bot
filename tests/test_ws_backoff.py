"""A feed the exchange accepts and then closes at once must back off (11 Dec 2026, 07:37: Lighter Core answered every
connection with "1000 (OK) connection rejected" for 10 s and the bot tried again every second: the back-off was reset
at the handshake, so it never grew). The same loop is in every feed."""
import asyncio
import json
import time
import types

import pytest

from lbot import hyperliquid, marketdata, reference, txflow_marketdata
from lbot.envs import ENVS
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
    """Up for 4 s of the monotonic clock per message, `n` messages, then gone."""

    def __init__(self, mono, msg, n):
        self.mono, self.msg, self.n = mono, msg, n

    async def recv(self):
        self.n -= 1
        if self.n < 0:
            raise ConnectionError("gone")
        self.mono[0] += 4.0
        return json.dumps(self.msg)


def lighter(clock):
    return marketdata.LighterFeed(ENVS["rh"], {"BTC": BTC}, readonly=True, clock=clock)


def txflow(clock):
    return txflow_marketdata.TxFlowFeed(ENVS["txflow_testnet"], {"BTC": BTC}, clock=clock)


def hl(clock):
    return hyperliquid.HlFeed(hyperliquid.HL_ENVS["hl_testnet"], {"BTC": BTC}, clock=clock)


def binance(clock):
    return reference.BinanceSource(types.SimpleNamespace(connected={}), {"BTC": {"binance": "BTCUSDT"}}, clock=clock)


FEEDS = [(marketdata, lighter, {"type": "update/market_stats", "market_stats": {}}),
         (txflow_marketdata, txflow, {"method": "PONG"}),
         (hyperliquid, hl, {"channel": "pong"}),
         (reference, binance, {"stream": "none"})]
IDS = ["lighter", "txflow", "hyperliquid", "reference"]


@pytest.fixture(params=FEEDS, ids=IDS)
def harness(request, monkeypatch, clock):
    module, make, msg = request.param
    feed = make(clock)
    mono, sleeps = [1000.0], []

    async def sleep(s):
        sleeps.append(s)
        mono[0] += s

    # the module's own name only: the event loop reads the real time.monotonic
    monkeypatch.setattr(module, "time", types.SimpleNamespace(monotonic=lambda: mono[0], time=time.time))
    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    return module, feed, mono, sleeps, msg


async def test_a_feed_that_is_accepted_and_closed_at_once_backs_off(harness, monkeypatch):
    module, feed, mono, sleeps, msg = harness
    n = [0]

    def connect(*a, **k):
        n[0] += 1
        if n[0] > 7:
            feed._stop = True
        return Rejecting()
    monkeypatch.setattr(module.websockets, "connect", connect)
    await asyncio.wait_for(feed.run(), 5)
    assert sleeps[:7] == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]


async def test_a_connection_that_held_starts_the_back_off_again_from_one_second(harness, monkeypatch):
    module, feed, mono, sleeps, msg = harness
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
        return Healthy(mono, msg, 2 if kind == "short" else 4)        # up for 8 s, or for 16 s
    monkeypatch.setattr(module.websockets, "connect", connect)
    await asyncio.wait_for(feed.run(), 5)
    # two rejections (1, 2), a connection that lasted 8 s does not reset it (4), a rejection (8),
    # one that lasted 16 s does (1), and the rejection after it starts over (2)
    assert sleeps[:6] == [1.0, 2.0, 4.0, 8.0, 1.0, 2.0]
