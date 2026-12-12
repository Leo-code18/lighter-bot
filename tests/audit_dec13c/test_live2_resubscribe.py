"""13 Dec audit c, angle "live2", question (e): fills around an account-socket reconnect on the live Lighter adapter.

handle_account_msg treats a trade of a (re)subscribe snapshot as history when its timestamp is AT OR BEFORE the last
fill it processed (`<= self._last_fill_ms`). A trade's timestamp is its block's time, so two trades of ours in one
block share it. Trades are already de-duplicated by trade_id (_seen_trades); the timestamp rule only decides about
trades the adapter has never seen, and one of those in the same block as the last processed fill is dropped: no
on_fill (the controller's ledger, fees and legging cost never see it; PositionBook misses it), although the position
itself is right (the snapshot's figure). The first two tests are controls (passing): every fill id is counted once.

Offline: the fake venue of tests/audit_dec13/test_live_adapter.py; nothing signs, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec13"))

import test_live_adapter as tla                                         # noqa: E402


def _trade(tid, market_id, size, ts):
    """A sell of ours (the hedge account) as a taker."""
    return {"trade_id": tid, "market_id": market_id, "price": "80000", "size": str(size),
            "ask_account_id": tla.ACCT, "bid_account_id": 99, "is_maker_ask": False, "maker_fee": 0, "taker_fee": 0,
            "ask_client_id": 5, "bid_client_id": 6, "timestamp": ts}


def _msg(kind, positions, trades):
    return {"type": kind,
            "positions": {str(m): {"market_id": m, "position": str(abs(q)), "sign": 1 if q >= 0 else -1}
                          for m, q in positions},
            "trades": {str(m): ts for m, ts in trades.items()}}


async def _fills(tmp_path):
    clock, ctl, ex, venue = await tla._hedge_only(tmp_path)
    seen = []
    ex.on_fill = lambda f: seen.append((f.symbol, f.size))
    return clock, ex, seen


async def test_live2_control_a_fill_repeated_by_the_resubscribe_snapshot_is_counted_once(tmp_path):
    clock, ex, seen = await _fills(tmp_path)
    ms = int(clock() * 1000) + 10
    ex.handle_account_msg(_msg("update/account_all", [(1, -0.001)], {1: [_trade(1, 1, 0.001, ms)]}))
    ex.handle_account_msg(_msg("subscribed/account_all", [(1, -0.001)], {1: [_trade(1, 1, 0.001, ms)]}))
    assert seen == [("BTC", 0.001)] and ex.pos_units("BTC") == pytest.approx(-0.001)


async def test_live2_control_a_fill_first_seen_in_the_snapshot_is_not_counted_again_by_its_update(tmp_path):
    clock, ex, seen = await _fills(tmp_path)
    ms = int(clock() * 1000) + 10
    ex.handle_account_msg(_msg("subscribed/account_all", [(1, -0.001)], {1: [_trade(2, 1, 0.001, ms)]}))
    ex.handle_account_msg(_msg("update/account_all", [(1, -0.001)], {1: [_trade(2, 1, 0.001, ms)]}))
    assert seen == [("BTC", 0.001)] and ex.pos_units("BTC") == pytest.approx(-0.001)


@pytest.mark.xfail(strict=False, reason="13 Dec audit 6, live2-3: needs the venue's account_all snapshot format "
                                        "confirmed before live")
async def test_live2_3_a_position_closed_while_the_socket_was_down_stays_open_if_the_snapshot_omits_it(tmp_path):
    """The hedge's BTC short (0.002) closed while the account socket was down (its reduce-only hedge filled). The
    resubscribe snapshot brings that closing trade (new, booked by on_fill) and lists only the markets still held:
    BTC is not in its `positions`. The adapter keeps -0.002 (a trade moves a position only when the message lists
    that market), although _ingest_account reads exactly such an omission as flat ("REST lists every held market").
    The controller then sees a hedge that no longer exists, until two REST polls disagree (60 to 180 s)."""
    clock, ex, seen = await _fills(tmp_path)
    ms = int(clock() * 1000) + 10
    ex.handle_account_msg(_msg("update/account_all", [(1, -0.002)], {1: [_trade(5, 1, 0.002, ms)]}))
    assert ex.pos_units("BTC") == pytest.approx(-0.002)
    close = {**_trade(6, 1, 0.002, ms + 5000), "ask_account_id": 99, "bid_account_id": tla.ACCT,
             "is_maker_ask": True}                                   # our buy, the maker hedge: BTC back to flat
    ex.handle_account_msg(_msg("subscribed/account_all", [(0, -0.01)], {1: [close]}))
    assert ("BTC", 0.002) in seen[1:]                                # the closing fill was booked ...
    assert ex.pos_units("BTC") == pytest.approx(0.0), (
        f"... but the position still reads {ex.pos_units('BTC')} after a snapshot that no longer lists BTC")


async def test_live2_2_a_new_fill_in_the_same_block_as_the_last_one_is_dropped_by_the_snapshot(tmp_path):
    """BTC and ETH hedges of ours execute in one block (same timestamp). The BTC trade's message arrives; the socket
    drops before the ETH one. The resubscribe snapshot carries the ETH trade, never seen: it must be booked."""
    clock, ex, seen = await _fills(tmp_path)
    ms = int(clock() * 1000) + 10
    ex.handle_account_msg(_msg("update/account_all", [(1, -0.001)], {1: [_trade(3, 1, 0.001, ms)]}))
    ex.handle_account_msg(_msg("subscribed/account_all", [(1, -0.001), (0, -0.01)], {0: [_trade(4, 0, 0.01, ms)]}))
    assert ex.pos_units("ETH") == pytest.approx(-0.01)              # the position is the snapshot's
    assert ("ETH", 0.01) in seen, f"the ETH fill (trade 4, never seen) was taken for history: fills booked {seen}"
