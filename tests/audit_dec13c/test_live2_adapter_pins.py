"""13 Dec audit c, angle "live2", question (c): rules of the live Lighter adapter's fill-gap path (live-2, 8c1133b) that
no test pinned. Each test PASSES on the current code and fails under the one-line mutation named in its docstring.

Offline: the fake REST and signer of tests/audit_dec13/test_race_rest_reconcile.py and the fake venue of
test_live_adapter.py; nothing signs, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec13"))

import test_live_adapter as tla                                         # noqa: E402
import test_race_rest_reconcile as trr                                  # noqa: E402
from lbot.lighter_exchange import GAP_S, POLL_RETRY_S                   # noqa: E402


def _gap(ex, clock, cid=41):
    """A resting sell 0.002 BTC of ours; the orders channel says it filled; its trade (account_all) has not come."""
    trr._resting(ex, cid, clock)
    ex._fills[cid] = ["BTC", 0.0, 0.0, None]
    ex.handle_account_msg({"type": "update/account_all_orders", "orders": {"1": [
        {"market_index": 1, "client_order_index": cid, "status": "filled", "remaining_base_amount": "0"}]}})
    assert ex.unsettled("BTC") and ex.order(cid) is None
    return clock()


async def test_live2_c1_a_rest_read_that_started_before_the_gap_aged_does_not_settle_it(feed, cfg, clock, tmp_path):
    """Mutation (the t0 stamp): reconcile() hands _ingest_account the time AFTER the REST read
    (`self._ingest_account(acct, self.clock(), v0, ...)`, or t0 taken after the await). A read that started 1 s after
    the orders channel reported the fill may predate the fill at the venue (REST still flat): it must not settle the
    gap, or the controller sees no fill, no gap, and hedges the same primary again. A read started GAP_S after the
    gap settles it (REST then has the fill)."""
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    ex._ws_connected, ex._ws_rx_at = True, clock()
    t_gap = _gap(ex, clock)
    clock.advance(1.0)
    rest.answers.append(None)                                    # REST read 1 s after: the venue's account still flat
    rest.during = lambda: clock.advance(GAP_S)                   # and its answer takes 3 s (past the gap's age)
    await ex.reconcile()
    assert ex.unsettled("BTC"), "a REST read that STARTED 1 s after the fill report settled the gap"
    assert ex.pos_units("BTC") == 0.0
    assert clock() - t_gap >= GAP_S
    rest.answers.append(-0.002)                                  # the next read, started after the gap aged
    await ex.reconcile()
    assert not ex.unsettled("BTC") and ex.pos_units("BTC") == pytest.approx(-0.002)


async def test_live2_c2_a_read_started_before_the_gap_aged_does_not_delay_the_early_read(feed, cfg, clock, tmp_path):
    """Mutation: `_gap_read_due` without `self._acct_read_at < g[3] + GAP_S or`. A read that started before the gap
    aged cannot settle it (test c1), so the early read is due as soon as the gap is GAP_S old, not POLL_RETRY_S after
    that unusable read (4 s more of hedge_busy, the primary fill naked)."""
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    ex._ws_connected, ex._ws_rx_at = True, clock()
    t_gap = _gap(ex, clock)
    clock.advance(1.0)
    rest.answers.append(None)
    await ex.reconcile()                                         # started 1 s after the gap opened: cannot settle it
    assert ex.unsettled("BTC")
    clock.advance(GAP_S - 1.0)                                   # the gap is GAP_S old; that read is 2 s old
    assert clock() - ex._acct_read_at < POLL_RETRY_S
    assert ex._gap_read_due(clock()), "the early read waits for POLL_RETRY_S after a read that could not settle"
    assert not ex._gap_read_due(t_gap + GAP_S - 0.5)


async def test_live2_c2_a_read_the_socket_overtook_is_retried_poll_retry_s_later_not_every_second(feed, cfg, clock,
                                                                                                  tmp_path):
    """Mutation: `now - self._acct_read_at >= POLL_RETRY_S` -> True (or the clause dropped). A read that started after
    the gap aged but that the socket overtook (BTC's position moved during it) does not settle the gap; the next early
    read is due POLL_RETRY_S after it: not every second (60 requests a minute is the whole budget), not never (the
    gap would wait for the 60 s reconcile, the primary fill unhedged meanwhile)."""
    rest = trr._Rest()
    ex = trr._ex(feed, cfg, clock, tmp_path, rest)
    ex._ws_connected, ex._ws_rx_at = True, clock()
    _gap(ex, clock)
    clock.advance(GAP_S + 0.5)
    assert ex._gap_read_due(clock())
    rest.answers.append(-0.003)
    rest.during = lambda: ex.handle_account_msg({"type": "update/account_all", "positions": {
        "1": {"market_id": 1, "position": "0.00100", "sign": -1}}})   # the socket moves BTC during the read
    await ex.reconcile()
    t_read = ex._acct_read_at
    assert ex.unsettled("BTC") and ex.pos_units("BTC") == pytest.approx(-0.001)
    assert not ex._gap_read_due(t_read + 1.0), "an overtaken read is retried at once, every second"
    assert not ex._gap_read_due(t_read + POLL_RETRY_S - 0.5)
    assert ex._gap_read_due(t_read + POLL_RETRY_S), "an overtaken read is never retried early"


async def test_live2_c3_an_order_missing_from_the_reconnect_snapshot_is_a_fill_to_wait_for(tmp_path):
    """Mutation: the `self._orders_fill(cid, {"status": "filled"}, lo)` line of _ingest_orders' snapshot branch
    deleted. The maker hedge filled while the account socket was down; the account_all_orders snapshot after the
    reconnect no longer lists it. Dropped without a gap, the controller reads the hedge as gone and the primary as
    naked, and sends a second hedge before the account_all snapshot brings the fill: over-hedged by a whole hedge."""
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await tla.resting_maker_hedge(tmp_path)
    venue.orders.pop(cid)                                        # filled at the venue while the socket was down
    clock.advance(16.0)
    ex.handle_account_msg({"type": "subscribed/account_all_orders", "orders": {}})
    assert ex.order(cid) is None
    assert ex.unsettled("BTC") and ctl.hedge_busy("BTC"), "an order gone from the snapshot was dropped as cancelled"
    n0 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)
    assert not [tx for tx in venue.sent[n0:] if tx["kind"] == "create"], venue.sent[n0:]
    snap = venue.account_msg("BTC", True, 80091.0, 0.002, True, cid)
    snap["type"] = "subscribed/account_all"
    snap["trades"]["1"][0]["timestamp"] = int(clock() * 1000)    # a trade while the socket was down: not history
    ex.handle_account_msg(snap)
    assert not ex.unsettled("BTC") and ex.pos_units("BTC") == pytest.approx(-0.002)
