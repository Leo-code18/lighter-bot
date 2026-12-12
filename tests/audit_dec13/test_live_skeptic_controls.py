"""Second reviewer's controls for tests/audit_dec13/test_live_adapter.py: the same steps with the two account
channels handled back to back (no safety tick in between) must send nothing extra, so that the auditor's failures
come from the message order and not from the fixture. Plus the reverse order of live-3 (remaining size first)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_live_adapter as tla                                         # noqa: E402
from dn_fixtures import LIGHTER_SPECS, Clock, build_pair, make_cfg      # noqa: E402
from lbot.orders import Fill                                            # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                    # noqa: E402


async def test_control_live2_both_messages_before_the_tick_send_no_second_hedge(tmp_path):
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await tla.resting_maker_hedge(tmp_path)
    ctl.naked_since["BTC"] = clock() - cfg["dn"]["hedge"]["maker_wait_s"] - 0.5
    n0 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)
    assert [tx["kind"] for tx in venue.sent[n0:]] == ["cancel"]
    ex.handle_account_msg(venue.orders_msg(cid, "filled", 0))
    ex.handle_account_msg(venue.account_msg("BTC", True, 80091.0, 0.002, True, cid))
    n1 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)
    assert not [tx for tx in venue.sent[n1:] if tx["kind"] == "create"], venue.sent[n1:]


async def test_control_live3_both_messages_before_the_tick_keep_the_rest(tmp_path):
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await tla.resting_maker_hedge(tmp_path)
    venue.orders[cid]["remaining_base_amount"] = "0.001"
    ex.handle_account_msg(venue.account_msg("BTC", True, 80091.0, 0.001, True, cid))
    ex.handle_account_msg(venue.orders_msg(cid, "open", 0.001))
    n0 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)
    assert not [tx for tx in venue.sent[n0:] if tx["kind"] == "cancel"], venue.sent[n0:]


async def test_live3_reverse_order_remaining_size_first_also_cancels(tmp_path):
    """The auditor's 'reverse order': account_all_orders (remaining 0.001) handled, then a periodic tick, then
    account_all. Recorded as a fact either way (no assertion of fault): returns the cancels seen."""
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await tla.resting_maker_hedge(tmp_path)
    ex.handle_account_msg(venue.orders_msg(cid, "open", 0.001))
    n0 = len(venue.sent)
    await tla.safety(ctl, clock, txf, hlf)
    cancels = [tx for tx in venue.sent[n0:] if tx["kind"] == "cancel" and tx["cid"] == cid]
    ex.handle_account_msg(venue.account_msg("BTC", True, 80091.0, 0.001, True, cid))
    assert not cancels, "remaining size first, then a tick: the correct 0.001 remainder was cancelled too"


async def test_control_live1_without_fatal_the_naked_hedge_is_reduced(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, profile="default")
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock, cfg, hedge_specs=LIGHTER_SPECS)
    ex, venue = await tla.lighter_hedge(ctl, hlf, clock, cfg)
    ctl.hl.paper = False
    tx_ex.book.apply(Fill("BTC", False, 80000.0, 0.002, clock(), 1, fee_usd=0.0, maker=True, mid=80000.05))
    venue.positions["BTC"] = -0.002
    ex.handle_account_msg({"type": "update/account_all", "positions": {"1": {
        "market_id": 1, "position": "0.002", "sign": -1, "liquidation_price": "95000"}}})
    ctl.plans["BTC"] = MarketPlan(1, 160.0, 0.002, clock())
    await tla.safety(ctl, clock, txf, hlf)
    tx_ex.book.apply(Fill("BTC", True, 80000.0, 0.002, clock(), 2, fee_usd=0.0, maker=True, mid=80000.05))
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock())
    n0 = len(venue.sent)
    for _ in range(8):
        await tla.safety(ctl, clock, txf, hlf)
    buys = [tx for tx in venue.sent[n0:] if tx["kind"] == "create" and not tx["is_ask"] and tx["reduce_only"]]
    assert buys and ctl.venue_up(ctl.hl), venue.sent[n0:]
