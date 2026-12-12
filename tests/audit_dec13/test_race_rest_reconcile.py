"""13 Dec audit, angle "race": the Lighter adapter's REST reconcile against WebSocket fills that land while the REST
read is on its way.

LighterExchange.reconcile() awaits GET /api/v1/account and then compares the REST position with self.positions, which
the account WebSocket may have moved meanwhile (a fill whose message lands during the 50-500 ms REST round trip).
_adopt_rest_position counts such a "mismatch" and lets REST win at the second one in a row, without checking that our
position stood still in between. Two polls in a row that each straddle a fill (a turn, or any busy minute of entries
and hedges) therefore overwrite the true WebSocket position with a REST value that is missing the latest fill. The
TxFlow adapter's _adopt_position has the guard this one lacks (a fill of that market restarts the wait).
"""
import asyncio
import json

import pytest

from lbot import config as cfgmod
from lbot.config import Creds
from lbot.envs import ENVS
from lbot.lighter_exchange import LighterExchange
from lbot.ratelimit import SlidingWindow
from lbot.risk import RiskManager
from lbot.signer_port import Signed

from conftest import BTC  # noqa: F401  (the feed fixture's BTC: step 0.00001)


class _Signer:
    def _s(self, kind, **kw):
        return Signed(14, json.dumps({"kind": kind, **kw}), "h")

    def check_client(self): return None
    def create_order(self, **kw): return self._s("create", **kw)
    def modify_order(self, **kw): return self._s("modify", **kw)
    def cancel_order(self, **kw): return self._s("cancel", **kw)
    def cancel_all(self, **kw): return self._s("cancel_all", **kw)
    def update_leverage(self, **kw): return self._s("leverage", **kw)
    def auth_token(self, ttl_s): return "tok"

    async def send(self, signed):
        return {"code": 200, "message": "ok"}

    async def close(self): pass


class _Rest:
    """REST whose /account read takes a round trip: `during` runs while the request is on its way (the WebSocket
    delivering a fill), and the answer is the position the venue's REST had when it read the account."""

    def __init__(self):
        self.answers: list[float] = []
        self.during = None
        self.active: list[dict] = []                     # the venue's active orders when REST read them
        self.during_orders = None

    async def get(self, path, params=None, headers=None):
        if path == "/api/v1/account":
            units = self.answers.pop(0) if self.answers else None
            await asyncio.sleep(0)                       # the round trip
            if self.during is not None:
                self.during()
                self.during = None
            pos = [] if units is None else [{"market_id": 1, "position": f"{abs(units):.5f}",
                                             "sign": 1 if units >= 0 else -1}]
            return {"accounts": [{"total_asset_value": "500.0", "collateral": "500.0", "l1_address": "0xabc",
                                  "positions": pos}]}
        if path == "/api/v1/accountActiveOrders":
            snap = [dict(o) for o in self.active]
            await asyncio.sleep(0)                       # the round trip
            if self.during_orders is not None:
                self.during_orders()
                self.during_orders = None
            return {"orders": snap}
        if path == "/api/v1/nextNonce":
            return {"code": 200, "nonce": 100}
        raise AssertionError(path)


def _ws_fill(ex, units, trade_id, size, clock):
    """One account_all update as Lighter sends it: the new position and the trade that moved it."""
    ex.handle_account_msg({"type": "update/account_all",
                           "positions": {"1": {"market_id": 1, "position": f"{abs(units):.5f}",
                                               "sign": 1 if units >= 0 else -1}},
                           "trades": {"1": [{"trade_id": trade_id, "market_id": 1, "ask_account_id": 99,
                                             "bid_account_id": 7, "is_maker_ask": True, "price": "80000.0",
                                             "size": f"{size:.5f}", "timestamp": int(clock() * 1000) + 1}]}})


@pytest.mark.asyncio
async def test_race_reconcile_adopts_a_stale_rest_position_when_two_polls_each_straddle_a_fill(feed, cfg, clock,
                                                                                               tmp_path):
    rest = _Rest()
    ex = LighterExchange(env=ENVS["testnet"], creds=Creds("testnet", 7, 5, "k" * 64), specs=feed.specs, feed=feed,
                         rest=rest, limiter=SlidingWindow(60, clock=clock), cfg=cfg, mode="testnet", signer=_Signer(),
                         clock=clock)
    ex.approver = RiskManager(cfgmod.risk_params(cfg), 500.0, feed.specs, tmp_path, clock=clock).approve
    ex._first_snapshot.set()                             # running: the WebSocket snapshot came long ago
    ex.positions["BTC"] = 0.01000                        # WebSocket truth before the first poll

    # poll 1 (t = 0): the venue's REST read the account at 0.01000; a buy of 0.00200 fills while the answer travels
    rest.answers.append(0.01000)
    rest.during = lambda: _ws_fill(ex, 0.01200, 1, 0.00200, clock)
    await ex.reconcile()
    assert ex.positions["BTC"] == pytest.approx(0.01200)      # first disagreement: WebSocket kept (REST lagging)

    # poll 2 (60 s later, reconcile_s): REST now has the first fill (0.01200); a second buy of 0.00200 lands while
    # this answer travels. The venue's true position is 0.01400 and the WebSocket said so last
    clock.advance(60.0)
    rest.answers.append(0.01200)
    rest.during = lambda: _ws_fill(ex, 0.01400, 2, 0.00200, clock)
    await ex.reconcile()

    # two different lags in a row are not one lasting disagreement: the position must stay the WebSocket's truth.
    # The code adopts REST's 0.01200, a fill short, until the next account message for BTC or two more polls
    assert ex.positions["BTC"] == pytest.approx(0.01400), \
        f"a REST answer older than the last WebSocket fill overwrote the position: {ex.positions['BTC']:.5f}"


def _ex(feed, cfg, clock, tmp_path, rest):
    ex = LighterExchange(env=ENVS["testnet"], creds=Creds("testnet", 7, 5, "k" * 64), specs=feed.specs, feed=feed,
                         rest=rest, limiter=SlidingWindow(60, clock=clock), cfg=cfg, mode="testnet", signer=_Signer(),
                         clock=clock)
    ex.approver = RiskManager(cfgmod.risk_params(cfg), 500.0, feed.specs, tmp_path, clock=clock).approve
    ex._first_snapshot.set()
    return ex


def _resting(ex, cid, clock, is_ask=True, price=80001.0, size=0.002):
    from lbot.orders import LiveOrder
    ex.orders[cid] = LiveOrder(cid, "BTC", is_ask, price, size, size, clock() - 30.0, clock() - 30.0, "open")


def _rest_row(cid, is_ask=True, price="80001.0", remaining="0.00200"):
    return {"market_index": 1, "client_order_index": cid, "order_index": 900 + cid, "is_ask": is_ask,
            "price": price, "remaining_base_amount": remaining, "initial_base_amount": "0.00200"}


@pytest.mark.asyncio
async def test_race_reconcile_resurrects_an_order_that_filled_while_the_rest_read_travelled(feed, cfg, clock, tmp_path):
    """A resting maker hedge (sell 0.002 @ 80001) fills while reconcile's GET accountActiveOrders is on its way: the
    WebSocket says "filled" (the order is dropped), then REST answers with the list it read before the fill. The
    order is now "an orphan" (on the venue's list, not in ours): it is put back as an open order and a cancel is sent
    for it. Locally it stays `cancelling` until the next reconcile drops it (60 s), and meanwhile it counts in
    live_orders(): the gate's self-cross check refuses any buy at 80001 or more (an IOC hedge the other way), stuck
    cancels are re-sent for it, and the controller's maker_hedge() sees its hedge again, "cancelling"."""
    rest = _Rest()
    ex = _ex(feed, cfg, clock, tmp_path, rest)
    _resting(ex, 41, clock)
    rest.active = [_rest_row(41)]                        # what REST read: the hedge still resting
    rest.during_orders = lambda: ex.handle_account_msg({"type": "update/account_all_orders", "orders": {"1": [
        {"market_index": 1, "client_order_index": 41, "status": "filled", "remaining_base_amount": "0"}]}})
    await ex.reconcile()
    ghost = ex.order(41)
    assert ghost is None, (f"an order the WebSocket reported filled during the REST read was put back from the stale "
                           f"REST list: status {ghost.status}, {'sell' if ghost.is_ask else 'buy'} {ghost.size} @ "
                           f"{ghost.price}; it blocks crossing orders (self-cross) until a later reconcile drops it")


@pytest.mark.asyncio
async def test_race_reconcile_puts_back_the_size_a_partial_fill_took_during_the_rest_read(feed, cfg, clock, tmp_path):
    """The same race, smaller: half of a resting order fills during the REST read (WebSocket: remaining 0.001). The
    order was last modified more than 5 s ago, so reconcile overwrites its size with REST's older 0.002. The
    controller then works with the old size (its maker hedge reads as the wrong size and is cancelled and re-placed;
    the gate's net_units counts 0.001 of hedge that no longer exists) until the next message about that order."""
    rest = _Rest()
    ex = _ex(feed, cfg, clock, tmp_path, rest)
    _resting(ex, 42, clock)
    rest.active = [_rest_row(42)]
    rest.during_orders = lambda: ex.handle_account_msg({"type": "update/account_all_orders", "orders": {"1": [
        {"market_index": 1, "client_order_index": 42, "status": "open", "price": "80001.0",
         "remaining_base_amount": "0.00100"}]}})
    await ex.reconcile()
    assert ex.order(42).size == pytest.approx(0.001), \
        f"the stale REST size {ex.order(42).size} overwrote the WebSocket's newer remaining size 0.001"
