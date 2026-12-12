"""13 Dec audit, fixes of the live Lighter adapter lane (live-1..8, race-1..3): the "must not break" side of each fix,
next to the auditor's own tests in test_live_adapter.py and test_race_rest_reconcile.py. Offline: the same fake venue
and fake REST; nothing signs, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_live_adapter as tla                                         # noqa: E402
import test_race_rest_reconcile as trr                                  # noqa: E402
from dn_fixtures import LIGHTER_SPECS, Clock, build_pair, make_cfg      # noqa: E402
from lbot.lighter_exchange import GAP_S                                 # noqa: E402
from lbot.orders import Fill, Modify, _mint                             # noqa: E402
from lbot.signer_port import SendError                                  # noqa: E402
from lbot.strategies.delta_neutral import HARD_BLOCKERS, MarketPlan     # noqa: E402


async def test_live1_fatal_blocks_entries_and_opening_hedges_but_the_venue_stays_up(tmp_path):
    """After 52002 the account is reduce-only: no primary entry may invite a fill the hedge cannot open against (a
    hard blocker, so a resting entry is cancelled too), and an opening hedge is refused before it is signed (no doomed
    request), while the leg stays up for reduce-only hedges and unwinds."""
    clock = Clock()
    cfg = make_cfg(tmp_path, profile="default")
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock, cfg, hedge_specs=LIGHTER_SPECS)
    ex, venue = await tla.lighter_hedge(ctl, hlf, clock, cfg)
    ctl.hl.paper = False
    assert "reduce-only" not in ctl.entry_blockers("BTC", 0.002)
    ex.fatal = "Standard trading limit reached (52002)"
    assert "reduce-only" in ctl.entry_blockers("BTC", 0.002) and "reduce-only" in HARD_BLOCKERS
    tx_ex.book.apply(Fill("BTC", False, 80000.0, 0.002, clock(), 1, fee_usd=0.0, maker=True, mid=80000.05))
    ctl.plans["BTC"] = MarketPlan(1, 160.0, 0.002, clock())
    n0 = len(venue.sent)
    for _ in range(8):
        await tla.safety(ctl, clock, txf, hlf)
    assert not [tx for tx in venue.sent[n0:] if tx["kind"] == "create"], venue.sent[n0:]
    assert ctl.venue_up(ctl.hl)


async def test_live6_reads_that_keep_failing_still_mark_the_venue_down_at_120_s(tmp_path):
    clock, ctl, ex, venue = await tla._hedge_only(tmp_path)
    real, reads = venue.get, []

    async def fails(path, *a, **kw):
        if path == "/api/v1/account":
            reads.append(clock())
            raise TimeoutError("REST read timed out")
        return await real(path, *a, **kw)
    venue.get = fails
    t0, down = ex._rest_at, []

    async def sleep(s):
        clock.advance(s)
        if not ex.healthy():
            down.append(clock() - t0)
            ex._stop = True
        if clock() - t0 > 300:
            ex._stop = True
    ex._sleep = sleep
    await ex._poll_loop()
    assert down and 120.0 <= down[0] <= 121.0, down          # as before the fix: 120 s after the last good read
    assert len([t for t in reads if t - t0 < 120]) <= 4, reads   # a few quick retries, then reconcile_s again


async def test_live2_a_fill_whose_trade_never_comes_is_settled_by_a_rest_read_after_gap_s(tmp_path):
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await tla.resting_maker_hedge(tmp_path)
    ex.handle_account_msg(venue.orders_msg(cid, "filled", 0))     # its account_all message (trade + position) is lost
    venue.positions["BTC"] = -0.002                               # the venue's account has the fill
    assert ex.unsettled("BTC") and ctl.hedge_busy("BTC")
    n0 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)
    assert not [tx for tx in venue.sent[n0:] if tx["kind"] == "create"]    # never hedged twice
    clock.advance(GAP_S - 0.5)
    assert not ex._gap_read_due(clock()) and ex.unsettled("BTC")           # no guess: it waits for a read
    clock.advance(0.5)
    assert ex._gap_read_due(clock())                                         # the poll loop reads early now
    await ex.reconcile()                                                     # ONE read settles it (no second poll)
    assert not ex.unsettled("BTC") and ex.pos_units("BTC") == pytest.approx(-0.002)
    assert not ex._gap_read_due(clock()) and cid not in ex._fills
    late = venue.account_msg("BTC", True, 80091.0, 0.002, True, cid)       # the lost message turns up after all
    late["positions"]["1"].update(position="0.002", sign=-1)                # (the venue's position after that fill)
    ex.handle_account_msg(late)
    assert ex.pos_units("BTC") == pytest.approx(-0.002) and not ex.unsettled("BTC")


async def test_live3_a_maker_hedge_whose_net_really_changed_is_still_cancelled(tmp_path):
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await tla.resting_maker_hedge(tmp_path)
    tx_ex.book.apply(Fill("BTC", True, 80000.0, 0.001, clock(), 2, fee_usd=0.0, maker=True, mid=80000.05))
    n0 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)                  # the primary's net is now 0.001: the 0.002 hedge is wrong
    assert [tx for tx in venue.sent[n0:] if tx["kind"] == "cancel" and tx["cid"] == cid], venue.sent[n0:]


async def test_live5_a_fill_just_before_the_socket_drops_is_not_reverted_by_one_lagging_read(tmp_path):
    clock, ctl, ex, venue = await tla._hedge_only(tmp_path)
    ex.handle_account_msg({"type": "update/account_all",
                           "positions": {"1": {"market_id": 1, "position": "0.002", "sign": -1}}})
    clock.advance(1.0)
    ex._ws_connected = False                                 # drops a second after that fill
    clock.advance(1.0)
    await ex.reconcile()                                     # REST lags the fill (venue.positions still flat)
    assert ex.pos_units("BTC") == pytest.approx(-0.002)


async def test_race1_a_lasting_disagreement_still_ends_with_rest_whatever_the_fills(feed, cfg, clock, tmp_path):
    """The socket moves the position between every two polls, but its view stays 0.005 off the venue's: REST wins
    after 3 x reconcile_s, not never."""
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    ex._ws_connected = True                                  # running: the account socket is up
    ex.positions["BTC"] = 0.010
    for k in range(4):
        rest.answers.append(ex.positions["BTC"] - 0.005)
        await ex.reconcile()
        if k < 3:
            assert ex.positions["BTC"] == pytest.approx(0.010 + 0.001 * k), k
            trr._ws_fill(ex, 0.011 + 0.001 * k, 100 + k, 0.001, clock)   # a fill between the polls
            clock.advance(60.0)
    assert ex.positions["BTC"] == pytest.approx(0.008)


async def test_race1_two_quiet_disagreeing_polls_still_adopt_rest(feed, cfg, clock, tmp_path):
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    ex._ws_connected = True                                  # running: the account socket is up
    ex.positions["BTC"] = 0.010
    rest.answers += [0.012, 0.012]
    await ex.reconcile()
    assert ex.positions["BTC"] == pytest.approx(0.010)
    clock.advance(60.0)
    await ex.reconcile()
    assert ex.positions["BTC"] == pytest.approx(0.012)


async def test_race2_an_order_still_listed_a_reconcile_later_is_an_orphan_again(feed, cfg, clock, tmp_path):
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    trr._resting(ex, 41, clock)
    rest.active = [trr._rest_row(41)]
    ex.handle_account_msg({"type": "update/account_all_orders", "orders": {"1": [
        {"market_index": 1, "client_order_index": 41, "status": "canceled", "remaining_base_amount": "0.00200"}]}})
    await ex.reconcile()
    assert ex.order(41) is None                              # just ended: REST lagging, not an orphan
    clock.advance(60.0)
    await ex.reconcile()                                     # still listed a whole reconcile_s later: cancel it
    assert ex.order(41) is not None and ex.order(41).status == "cancelling"


async def test_live7_the_order_index_orphan_is_dropped_once_the_venue_no_longer_lists_it(tmp_path):
    clock, ctl, ex, venue = await tla._hedge_only(tmp_path)
    venue.active_extra.append({"market_index": 1, "client_order_index": 0, "order_index": 4242, "is_ask": False,
                               "price": "70000.0", "remaining_base_amount": "0.001", "initial_base_amount": "0.001",
                               "status": "open"})
    await ex.reconcile()
    assert ex.order(4242) is not None and 0 not in ex.orders
    venue.active_extra.clear()                               # the cancel worked
    clock.advance(16.0)
    await ex.reconcile()
    assert ex.order(4242) is None and not ex.orders


@pytest.mark.parametrize("during", ["orders", "trade", None])
async def test_race3_a_rejected_modify_keeps_what_the_socket_said_during_the_send(feed, cfg, clock, tmp_path,
                                                                                 during):
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    trr._resting(ex, 43, clock)                              # sell 0.002 @ 80001

    async def send(signed):
        if during == "orders":                               # the venue's word: the old order, half filled
            ex.handle_account_msg({"type": "update/account_all_orders", "orders": {"1": [
                {"market_index": 1, "client_order_index": 43, "status": "open", "price": "80001.0",
                 "remaining_base_amount": "0.00100"}]}})
        elif during == "trade":                              # only its trade: the old order lost 0.001
            ex.handle_account_msg({"type": "update/account_all", "positions": {"1": {
                "market_id": 1, "position": "0.00100", "sign": -1}}, "trades": {"1": [{
                    "trade_id": 9, "market_id": 1, "ask_account_id": 7, "bid_account_id": 99, "is_maker_ask": True,
                    "price": "80001.0", "size": "0.00100", "ask_client_id": 43, "bid_client_id": 5,
                    "timestamp": int(clock() * 1000) + 1}]}})
        raise SendError(400, 21120, "modify refused")
    ex.signer.send = send
    rep = await ex.submit([_mint(Modify("BTC", 43, 80005.0, 0.003))])
    assert not rep.results[0].ok
    o = ex.order(43)
    assert o.price == pytest.approx(80001.0)
    assert o.size == pytest.approx(0.002 if during is None else 0.001)


async def test_live3_a_fill_during_a_nonce_refused_shrinking_modify_keeps_the_order_for_the_resend(feed, cfg, clock,
                                                                                                  tmp_path):
    """13 Dec review: the old order fills down to the Modify's size while the first send travels; the nonce is refused,
    so the Modify is re-signed. The order must still be tracked then (no drop on the trade path while the Modify is
    unconfirmed), or the resend fails on a missing order and the old order rests untracked."""
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    trr._resting(ex, 43, clock)                              # sell 0.002 @ 80001
    ex._fills[43] = ["BTC", 0.0, 0.0, None]
    sends = []

    async def send(signed):
        sends.append(signed)
        if len(sends) == 1:
            ex.handle_account_msg({"type": "update/account_all", "positions": {"1": {
                "market_id": 1, "position": "0.00100", "sign": -1}}, "trades": {"1": [{
                    "trade_id": 9, "market_id": 1, "ask_account_id": 7, "bid_account_id": 99, "is_maker_ask": True,
                    "price": "80001.0", "size": "0.00100", "ask_client_id": 43, "bid_client_id": 5,
                    "timestamp": int(clock() * 1000) + 1}]}})
            raise SendError(400, 21104, "invalid nonce")
        return {"code": 200, "message": "ok"}
    ex.signer.send = send
    rep = await ex.submit([_mint(Modify("BTC", 43, 80005.0, 0.001))])
    assert len(sends) == 2 and rep.results[0].ok, rep.results
    assert ex.order(43) is not None
