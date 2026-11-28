"""Two Lighter accounts on ONE exchange (dn.primary_env = dn.hedge_env, a Lighter env): paper only, and the two
legs can never trade with each other: an order of one account that could match a live order of the other is
refused, and a hedge first clears what is in its way."""
from pathlib import Path

import pytest

from lbot import config as core
from lbot.envs import EnvError
from lbot.orders import Modify, Place
from lbot.strategies import dn_config as dncfg
from dn_fixtures import TX_PX, TX_SPECS, Clock, build_pair, make_cfg, sell_through, tick_all

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def clock():
    return Clock()


def two_account_cfg(tmp_path):
    return make_cfg(tmp_path, primary_env="mainnet", hedge_env="mainnet")


def build(tmp_path, clock, cfg=None):
    """Both legs on one book: the same specs and the same prices on both feeds."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg or two_account_cfg(tmp_path), hedge_specs=TX_SPECS)
    for s in TX_SPECS:
        hlf.set(s, *TX_PX[s])
    return ctl, txf, hlf, tx_ex, hl_ex


async def step(ctl, clock, txf, hlf, tx_ex, hl_ex, s=0.5, n=1):
    for _ in range(n):
        clock.advance(s)
        txf.touch()
        hlf.touch()
        tx_ex.advance(clock.t)
        hl_ex.advance(clock.t)
        await tick_all(ctl)


def crossing(op, others):
    return [o for o in others if o.symbol == op.symbol and o.is_ask != op.is_ask
            and (op.price <= o.price if op.is_ask else op.price >= o.price)]


def watch(ctl, tx_ex, hl_ex):
    """Fail the test the moment either account is sent an order that could match the other account's."""
    seen = []
    for mine, other in ((tx_ex, hl_ex), (hl_ex, tx_ex)):
        def submit(ops, _real=mine.submit, _other=other):
            for a in ops:
                if isinstance(a.op, Place):
                    seen.append(a.op)
                    assert not crossing(a.op, _other.live_orders()), f"{a.op} could match the other account"
            return _real(ops)
        mine.submit = submit
    return seen


# ------------------------------------------------------------------------------------------------ config and gate

def test_a_lighter_primary_is_a_second_account_on_the_hedge_exchange(tmp_path):
    cfg = two_account_cfg(tmp_path)
    assert dncfg.primary_venue(cfg) == "lighter" and dncfg.hedge_venue(cfg) == "lighter"
    assert dncfg.same_book(cfg)
    assert dncfg.primary_real_money(cfg) is True
    assert not dncfg.same_book(make_cfg(tmp_path))                 # the TxFlow pair: two books


def test_one_book_only_when_both_accounts_are_on_the_same_exchange(tmp_path):
    assert dncfg.same_book(make_cfg(tmp_path, primary_env="rh", hedge_env="rh"))
    two = make_cfg(tmp_path, primary_env="mainnet", hedge_env="rh")     # Core + Robinhood Chain: two exchanges,
    assert dncfg.primary_venue(two) == "lighter" and not dncfg.same_book(two)   # two books, no guard needed
    with pytest.raises(core.ConfigError, match="both be real or both"):
        make_cfg(tmp_path, primary_env="mainnet", hedge_env="testnet")   # real + test
    with pytest.raises(core.ConfigError, match="primary_env"):
        make_cfg(tmp_path, primary_env="nowhere")


def test_the_two_account_pair_is_paper_only(tmp_path):
    cfg = two_account_cfg(tmp_path)
    dncfg.check_pair_gate(cfg, "paper", False)
    for mode, flag in (("testnet", False), ("live", True)):
        with pytest.raises(EnvError, match="paper only"):
            dncfg.check_pair_gate({**cfg, "live": True}, mode, flag)


def test_the_example_config_loads_and_is_paper(tmp_path):
    cfg = dncfg.load_dn_config(str(ROOT / "config.dn-lighter2.example.yaml"))
    assert cfg["mode"] == "paper" and not cfg.get("live")
    assert dncfg.same_book(cfg) and cfg["dn"]["primary_env"] == cfg["dn"]["hedge_env"] == "mainnet"
    dncfg.check_pair_gate(cfg, "paper", False)


# ------------------------------------------------------------------------------------------------ the guard

async def test_other_pairs_are_not_touched_by_the_guard(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)      # TxFlow + hedge: two separate books
    await tick_all(ctl)
    bid = tx_ex.order(ctl.work["BTC"])
    assert bid is not None and not ctl.same_book
    sell = Place("BTC", True, bid.price - 5.0, bid.size, ctl.next_cid(), tif="ioc", tag="hedge")
    assert ctl.cross_account(ctl.hl, sell) == []


async def half_filled_bid(ctl, clock, txf, hlf, tx_ex, hl_ex):
    """Account A rests its entry bid; a stranger sells into half of it: A is long, the rest of the bid still rests."""
    await step(ctl, clock, txf, hlf, tx_ex, hl_ex)
    bid = tx_ex.order(ctl.work["BTC"])
    assert bid is not None and not bid.is_ask
    clock.advance(0.4)
    tx_ex.advance(clock.t)
    sell_through(txf, "BTC", bid.price - 1.0, size=bid.size / 2)
    filled = tx_ex.pos_units("BTC")
    assert 0 < filled < bid.orig_size and tx_ex.order(bid.cid) is not None
    return bid, filled


async def test_a_hedge_that_could_hit_the_other_accounts_bid_is_refused_and_the_bid_cancelled(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build(tmp_path, clock)
    bid, filled = await half_filled_bid(ctl, clock, txf, hlf, tx_ex, hl_ex)
    sell = Place("BTC", True, bid.price - 5.0, filled, ctl.next_cid(), tif="ioc", tag="hedge")
    assert [o.cid for o in ctl.cross_account(ctl.hl, sell)] == [bid.cid]
    res = await ctl.send(ctl.hl, [sell])
    assert res == [None] and not hl_ex.live_orders()               # never sent
    assert ctl.cross_vetoes == 1
    assert tx_ex.order(bid.cid).status == "cancelling"             # ... and A's bid is on its way out
    clock.advance(0.5)
    tx_ex.advance(clock.t)                                         # the cancel has landed
    assert tx_ex.order(bid.cid) is None
    sell2 = Place("BTC", True, bid.price - 5.0, filled, ctl.next_cid(), tif="ioc", tag="hedge")
    res = await ctl.send(ctl.hl, [sell2])
    assert res[0] is not None and res[0].ok
    assert ctl.cross_vetoes == 1


async def test_a_cancelling_order_still_blocks(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build(tmp_path, clock)
    bid, filled = await half_filled_bid(ctl, clock, txf, hlf, tx_ex, hl_ex)
    sell = lambda: Place("BTC", True, bid.price, filled, ctl.next_cid(), tif="ioc", tag="hedge")   # noqa: E731
    assert await ctl.send(ctl.hl, [sell()]) == [None]
    assert tx_ex.order(bid.cid).status == "cancelling"             # the venue may still hold it
    assert await ctl.send(ctl.hl, [sell()]) == [None]
    assert not hl_ex.live_orders()


async def test_an_entry_that_could_hit_the_other_accounts_hedge_waits_and_cancels_nothing(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build(tmp_path, clock)
    bid, filled = await half_filled_bid(ctl, clock, txf, hlf, tx_ex, hl_ex)
    bb, ba = TX_PX["BTC"]
    ask = Place("BTC", True, ba, filled, ctl.next_cid(), tif="post_only", tag="hedge")
    assert (await ctl.send(ctl.hl, [ask]))[0].ok                   # account B rests a maker hedge at the ask
    before = ctl.cross_vetoes
    up = Modify("BTC", bid.cid, ba, bid.size, is_ask=False)        # account A may not move its bid up into it
    assert await ctl.send(ctl.tx, [up]) == [None]
    assert ctl.cross_vetoes == before + 1
    o = hl_ex.order(ask.cid)
    assert o is not None and o.status != "cancelling"              # the hedge stays where it is
    assert tx_ex.order(bid.cid).price == bid.price and tx_ex.order(bid.cid).status != "cancelling"
    assert ctl.cross_account(ctl.tx, Modify("BTC", bid.cid, bb, bid.size, is_ask=False)) == []   # under it: fine


async def test_end_to_end_a_partial_fill_is_hedged_and_the_accounts_never_cross(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build(tmp_path, clock)
    seen = watch(ctl, tx_ex, hl_ex)
    await step(ctl, clock, txf, hlf, tx_ex, hl_ex)
    bid = tx_ex.order(ctl.work["BTC"])
    assert bid is not None
    clock.advance(0.4)
    tx_ex.advance(clock.t)
    sell_through(txf, "BTC", bid.price - 1.0, size=bid.size / 2)   # a stranger sells into half of A's bid
    filled = tx_ex.pos_units("BTC")
    assert 0 < filled < bid.orig_size                              # the rest of the bid still rests
    await step(ctl, clock, txf, hlf, tx_ex, hl_ex, s=0.2, n=20)    # the guard, the cancel, the hedge, re-entry
    assert hl_ex.pos_units("BTC") < 0
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) < 1e-9
    assert ctl.cross_vetoes >= 1                                   # the hedge was held back at least once
    assert any(op.tag == "hedge" and op.tif == "ioc" for op in seen)
