"""13 Dec review of the live Lighter adapter lane (live-1..8, race-1..3): cases the fixes get wrong. Offline: the same
fake venue and fake REST as the acceptance tests; nothing signs, nothing goes on the network.

Root of the three tests below: live-3's trade path (_fill_seen) shrinks the local order by the trade and DROPS it when
the local size reaches zero. The local size is not always the venue's remaining size when the trade arrives: a Modify
in flight has already put its NEW size there, and a REST list read after the fill (reconcile) has already taken the
fill off. The trade then takes it off a second time, the order is dropped while it still rests on the venue, and the
venue's later "open" message for it is ignored (_ingest_orders skips a cid it does not know). race-2's drop record then
keeps reconcile from adopting it as an orphan for a whole reconcile_s: the order rests unseen by the adapter, the gate
(self-cross, worst-case inventory) and the controller (which places a second order for the same need)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_live_adapter as tla                                         # noqa: E402
import test_race_rest_reconcile as trr                                  # noqa: E402
from lbot.orders import Modify, _mint                                   # noqa: E402
from lbot.signer_port import SendError                                  # noqa: E402


def _trade_msg(cid, size, pos_after, clock, trade_id):
    """account_all: one sell of ours (order `cid`, maker) and the position it leaves."""
    sign = 1 if pos_after >= 0 else -1
    return {"type": "update/account_all",
            "positions": {"1": {"market_id": 1, "position": f"{abs(pos_after):.5f}", "sign": sign}},
            "trades": {"1": [{"trade_id": trade_id, "market_id": 1, "ask_account_id": 7, "bid_account_id": 99,
                              "is_maker_ask": True, "price": "80001.0", "size": f"{size:.5f}", "ask_client_id": cid,
                              "bid_client_id": 5, "timestamp": int(clock() * 1000) + 1}]}}


def _placed(ex, cid):
    """The fill record live-2's _mark_pending keeps for an order placed this run (absent before the fixes)."""
    if hasattr(ex, "_fills"):
        ex._fills[cid] = ["BTC", 0.0, 0.0, None]


def _open_msg(cid, remaining, price="80001.0"):
    return {"type": "update/account_all_orders", "orders": {"1": [
        {"market_index": 1, "client_order_index": cid, "status": "open", "price": price,
         "remaining_base_amount": f"{remaining:.5f}"}]}}


@pytest.mark.asyncio
async def test_review_live3_a_fill_during_a_refused_shrinking_modify_drops_an_order_that_still_rests(feed, cfg, clock,
                                                                                                    tmp_path):
    """A resting sell of 0.002 @ 80001 is repriced with a Modify to 0.001. While the Modify travels, 0.001 of the OLD
    order fills (account_all brings the trade). The venue then refuses the Modify (nothing executed): it still has the
    old order, 0.001 left @ 80001, and says so on account_all_orders. The adapter had already put the Modify's 0.001
    into the order, took the trade's 0.001 off THAT, reached zero and dropped the order; _unmark then finds nothing to
    restore and the venue's 'open 0.001' is ignored. Before live-3 the order stayed tracked (trades never touched
    it)."""
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    trr._resting(ex, 43, clock)                              # sell 0.002 @ 80001
    _placed(ex, 43)

    async def send(signed):
        ex.handle_account_msg(_trade_msg(43, 0.001, -0.001, clock, 9))   # the old order loses 0.001 meanwhile
        raise SendError(400, 21120, "modify refused")
    ex.signer.send = send
    rep = await ex.submit([_mint(Modify("BTC", 43, 80005.0, 0.001))])
    assert not rep.results[0].ok
    ex.handle_account_msg(_open_msg(43, 0.001))              # the venue: the old order rests, 0.001 @ 80001
    o = ex.order(43)
    assert o is not None, ("the venue still rests 0.001 @ 80001 of order 43 (its Modify was refused) and said so, but "
                           "the adapter dropped it when a trade took 0.001 off the Modify's size and ignores the "
                           "venue's 'open' message: an order on the venue that nobody counts")
    assert o.size == pytest.approx(0.001) and o.price == pytest.approx(80001.0)


@pytest.mark.asyncio
async def test_review_live3_a_rest_list_read_after_the_fill_and_then_its_trade_shrink_the_order_twice(feed, cfg, clock,
                                                                                                    tmp_path):
    """A resting sell of 0.002 @ 80001. 0.001 fills at the venue just before reconcile's accountActiveOrders read, and
    its account_all message (the trade) comes after REST's answer: REST lists remaining 0.001, which reconcile copies
    (no socket news about the order since the read began). Then the trade arrives and _fill_seen takes its 0.001 off
    again: zero, the order is dropped while 0.001 still rests, and the venue's 'open 0.001' is ignored. The REST-first
    order of these two messages is the one live-3's fix does not handle (before live-3: kept, size 0.001)."""
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    trr._resting(ex, 44, clock)
    _placed(ex, 44)
    rest.active = [trr._rest_row(44, remaining="0.00100")]   # REST already shows the fill
    await ex.reconcile()
    assert ex.order(44).size == pytest.approx(0.001)
    ex.handle_account_msg(_trade_msg(44, 0.001, -0.001, clock, 10))     # the same fill's trade, later
    ex.handle_account_msg(_open_msg(44, 0.001))
    o = ex.order(44)
    assert o is not None and o.size == pytest.approx(0.001), (
        f"0.001 of order 44 still rests on the venue (REST and the orders channel both say so); the adapter holds "
        f"{'nothing' if o is None else o.size}: REST's figure already had the fill and the trade took it off again")


async def test_review_live3_rest_ahead_of_the_trade_makes_the_controller_hedge_a_second_time(tmp_path):
    """The same double shrink on the pair: a resting maker hedge (sell 0.002) is half filled just before reconcile
    reads the active orders. REST lists 0.001 left, the trade follows. The adapter drops the hedge while its 0.001
    still rests, so the controller sees no maker hedge for the 0.001 net still naked and places another one: two
    0.001 sells resting for one 0.001 need, an over-hedge of 0.001 BTC if both fill."""
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await tla.resting_maker_hedge(tmp_path)
    for _ in range(24):                                      # 6 s: the hedge has rested past reconcile's 5 s rule
        await tla.safety(ctl, clock, txf, hlf)
    assert ctl.maker_hedge("BTC") is not None and ex.order(cid).size == pytest.approx(0.002)
    venue.orders[cid]["remaining_base_amount"] = "0.001"     # a buyer lifts 0.001 before REST reads the list
    await ex.reconcile()
    ex.handle_account_msg(venue.account_msg("BTC", True, 80091.0, 0.001, True, cid))   # its trade, after REST
    ex.handle_account_msg(venue.orders_msg(cid, "open", 0.001))                         # the venue: 0.001 rests
    n0 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)
    again = [tx for tx in venue.sent[n0:] if tx["kind"] == "create"]
    assert ex.order(cid) is not None and not again, (
        f"the maker hedge's 0.001 still rests on the venue, but the adapter dropped it (tracks {sorted(ex.orders)}) "
        f"and the controller placed {len(again)} more hedge order(s) for the same 0.001 net: {again}")
