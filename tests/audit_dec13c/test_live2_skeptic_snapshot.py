"""13 Dec audit c, skeptic of angle "live2": what a fix of live2-3 (a market the resubscribe snapshot leaves out keeps
its old position) must NOT break. Both tests PASS on the current code and must keep passing after any fix.

The proposed fix reads every market a `subscribed/account_all` message does not list as flat. The snapshot's real
shape is unverified (whether it lists flat markets, whether its positions come in the same message). A snapshot that
carries no `positions` object at all says nothing about positions: read as "everything flat", the controller would see
every hedge gone and send a whole second hedge. An `update/account_all` lists only the markets that changed.

Offline: the fake venue of tests/audit_dec13/test_live_adapter.py; nothing signs, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec13"))

import test_live_adapter as tla                                         # noqa: E402


def _held(ex, clock):
    ms = int(clock() * 1000) + 10
    ex.handle_account_msg({"type": "update/account_all", "positions": {
        "1": {"market_id": 1, "position": "0.002", "sign": -1},
        "0": {"market_id": 0, "position": "0.01", "sign": -1}}, "trades": {}})
    assert ex.pos_units("BTC") == pytest.approx(-0.002) and ex.pos_units("ETH") == pytest.approx(-0.01)
    return ms


async def test_live2_skeptic_a_snapshot_without_a_positions_object_keeps_the_held_positions(tmp_path):
    clock, ctl, ex, venue = await tla._hedge_only(tmp_path)
    _held(ex, clock)
    ex.handle_account_msg({"type": "subscribed/account_all", "trades": {}})
    assert ex.pos_units("BTC") == pytest.approx(-0.002), "a snapshot with no positions object zeroed a held hedge"
    assert ex.pos_units("ETH") == pytest.approx(-0.01), "a snapshot with no positions object zeroed a held hedge"


async def test_live2_skeptic_an_update_that_lists_one_market_keeps_the_other(tmp_path):
    clock, ctl, ex, venue = await tla._hedge_only(tmp_path)
    _held(ex, clock)
    ex.handle_account_msg({"type": "update/account_all", "positions": {
        "1": {"market_id": 1, "position": "0.001", "sign": -1}}, "trades": {}})
    assert ex.pos_units("BTC") == pytest.approx(-0.001)
    assert ex.pos_units("ETH") == pytest.approx(-0.01), "an update listing only BTC zeroed ETH"
