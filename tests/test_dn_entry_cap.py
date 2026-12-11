"""An entry goes on after the price rose since its plan was written.

Found in a paper run (11 Dec 2026, SOL + XRP on the Lighter hedge-boost pair). A plan is written in units at the
price of that moment, and the primary leg's inventory cap is the plan's dollars with nothing to spare. The gate
values the position an order would leave at the ORDER's price. SOL was planned at 57.86 (6.1568 units = $356.25),
the price was 57.99 when the entry started, and after the first slice every further order was refused
("max-inventory": 6.1568 x 57.99 = $357.05): the position sat at 56% of its plan for as long as the price stayed up.
Now the entry is sized to what the cap leaves at the order's price."""
import json

import pytest

from lbot.strategies import dn_config as dncfg
from dn_fixtures import Clock, build_pair, make_cfg, sell_through, step

STEP = 0.0001                                  # the fixture's primary-leg BTC size step


@pytest.fixture
def clock():
    return Clock()


def one_market(tmp_path, **over):
    cfg = make_cfg(tmp_path, alloc={"mode": "equal", "max_weight": 1.0}, **over)
    cfg["markets"] = ["BTC"]
    dncfg.validate_dn(cfg)
    return cfg


def records(tmp_path, kind):
    out = []
    for f in sorted((tmp_path / "logs" / "dn-test").glob("dn-*.jsonl")):
        out += [r for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if r["kind"] == kind]
    return out


async def fill_slices(ctl, clock, txf, hlf, tx_ex, until_left_usd):
    for _ in range(40):
        await step(ctl, clock, txf, hlf)
        goal = ctl.goal_units("BTC")
        left = goal - tx_ex.pos_units("BTC")
        if goal and left * 80000.0 < until_left_usd:
            return goal
        o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open":
            sell_through(txf, "BTC", 79999.0)
    raise AssertionError("the plan never got that far")


async def rise(ctl, clock, txf, hlf, to, steps=5):
    """Both books move to `to` in small steps, a few seconds apart: no jump, and the basis between them stays."""
    bid0 = txf.books["BTC"].best_bid
    basis = hlf.books["BTC"].best_bid - bid0
    for i in range(1, steps + 1):
        px = bid0 + (to - bid0) * i / steps
        clock.advance(4.0)                                  # past entry.min_rest_s
        txf.set("BTC", px, px + 0.1)
        hlf.set("BTC", px + basis, px + basis + 1.0)
        await step(ctl, clock, txf, hlf, s=0.25, n=3)


async def test_an_entry_goes_on_after_the_price_rose_since_the_plan(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    cap = ctl.tx.risk.p["max_inventory_usd"]
    goal = await fill_slices(ctl, clock, txf, hlf, tx_ex, until_left_usd=450.0)
    await step(ctl, clock, txf, hlf, n=8)                   # hedged; the last slice rests
    held = tx_ex.pos_units("BTC")
    assert goal * 80000.0 == pytest.approx(cap, rel=1e-3), "the plan is the whole cap: nothing to spare"
    assert 0 < held < goal - 20 * STEP
    await rise(ctl, clock, txf, hlf, 80400.0)               # +0.5%: the plan's units are now worth more than the cap
    await step(ctl, clock, txf, hlf, n=4)                   # the order placed at the new price is resting
    px = txf.books["BTC"].best_bid
    assert goal * px > cap + 5.0
    assert not [v for v in records(tmp_path, "veto") if v["reason"] == "max-inventory"], \
        "the bot asked the gate for more than the cap leaves at this price"
    o = tx_ex.order(ctl.work["BTC"])
    assert o is not None and o.status == "open" and not o.is_ask, "the rest of the entry rests at the new price"
    assert o.price >= px and (held + o.size) * o.price <= cap + 1e-6
    assert (held + o.size + STEP) * o.price > cap, "all of the room the cap leaves, to the size step"
    left = o.size
    sell_through(txf, "BTC", px - 1.0)                      # it fills; the hedge follows
    await step(ctl, clock, txf, hlf, n=8)
    got = tx_ex.pos_units("BTC")
    assert got == pytest.approx(held + left) and got * px <= cap + 1e-6
    assert abs(got + hl_ex.pos_units("BTC")) * px <= ctl.tol("BTC")
    # what is left of the plan no longer fits: nothing more is sent, and nothing is refused
    sent = len(records(tmp_path, "order"))
    await step(ctl, clock, txf, hlf, n=20)
    assert len(records(tmp_path, "order")) == sent and ctl.work["BTC"] is None
    assert not [v for v in records(tmp_path, "veto") if v["reason"] == "max-inventory"]


async def test_the_entry_takes_the_rest_when_the_price_comes_back(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    goal = await fill_slices(ctl, clock, txf, hlf, tx_ex, until_left_usd=450.0)
    await step(ctl, clock, txf, hlf, n=8)
    await rise(ctl, clock, txf, hlf, 80400.0)
    sell_through(txf, "BTC", txf.books["BTC"].best_bid - 1.0)
    await step(ctl, clock, txf, hlf, n=8)
    short = goal - tx_ex.pos_units("BTC")
    assert short * 80000.0 > 12.0, "the cap kept more than a minimum order out"
    await rise(ctl, clock, txf, hlf, 80000.0)               # back where the plan was written
    for _ in range(6):
        await step(ctl, clock, txf, hlf, n=3)
        o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open":
            sell_through(txf, "BTC", o.price - 1.0)
    await step(ctl, clock, txf, hlf, n=8)
    assert goal - tx_ex.pos_units("BTC") < STEP
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) * 80000.0 <= ctl.tol("BTC")
