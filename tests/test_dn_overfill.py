"""A resting entry order must never fill past the plan, and a hedge the gate refuses for good is cut at once.

Found in a paper run of the Lighter hedge-boost pair (11 Dec 2026). The last slice of an entry (0.00238 BTC) filled
0.00026; the bot re-priced the rest with a Modify; the old order filled 0.00208 more while that Modify was on its
way; the Modify then rested its full 0.00212 again, and that filled too: 0.00446 against a plan of 0.00238. The
hedge of the excess would have taken the hedge leg past its inventory cap, so the gate refused it 116 times in 30 s
while the price ran 13 bps, until the legging guard cut the excess (a forced cut, $0.22 on a $200 slice)."""
import json
import random

import pytest

from lbot.orders import Cancel, Modify
from lbot.strategies import dn_config as dncfg
from dn_fixtures import Clock, build_pair, buy_through, make_cfg, sell_through, step

STEP = 0.0001                                  # the fixture's primary-leg BTC size step
SEEDS = (8, 21, 28, 39, 0, 1, 2, 3)            # the first four filled past the plan before the fix (of range(60))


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


def spy(ex):
    """Every op the exchange is sent, in order."""
    sent = []
    real = ex.submit

    async def submit(ops):
        sent.extend(a.op for a in ops)
        return await real(ops)
    ex.submit = submit
    return sent


async def fill_slices(ctl, clock, txf, hlf, tx_ex, until_left_usd):
    """Let a seller fill the resting bid, slice after slice, until less than `until_left_usd` of the plan is left."""
    for _ in range(40):
        await step(ctl, clock, txf, hlf)
        goal = ctl.goal_units("BTC")
        left = goal - tx_ex.pos_units("BTC")
        if goal and left * 80000.0 < until_left_usd:
            return goal
        o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open":
            sell_through(txf, "BTC", 79999.0)           # the whole slice fills; the hedge follows on the next ticks
    raise AssertionError("the plan never got that far")


async def test_a_reprice_that_meets_a_fill_cannot_fill_the_last_slice_twice(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    goal = await fill_slices(ctl, clock, txf, hlf, tx_ex, until_left_usd=450.0)
    await step(ctl, clock, txf, hlf, n=8)                       # hedged; the last slice rests
    o = tx_ex.order(ctl.work["BTC"])
    assert o is not None and o.status == "open" and not o.is_ask
    held, left = tx_ex.pos_units("BTC"), o.size
    assert held + left <= goal < held + left + STEP, "the resting order is the whole rest of the plan"
    sent = spy(tx_ex)
    # the touch falls away under our bid; the bot follows it down ...
    clock.advance(4.0)                                          # past entry.min_rest_s
    txf.set("BTC", 79990.0, 79990.1)
    hlf.set("BTC", 80080.0, 80081.0)
    await step(ctl, clock, txf, hlf, s=0.1)
    assert any(isinstance(op, (Modify, Cancel)) and op.cid == o.cid for op in sent), "the bot follows the touch"
    # ... and while that message is on its way, a seller hits the OLD order for nearly all of it
    clock.advance(0.1)
    sell_through(txf, "BTC", 79995.0, size=left - STEP)
    assert tx_ex.pos_units("BTC") == pytest.approx(held + left - STEP)
    # the message lands; the market trades down through the new price too
    for _ in range(6):
        await step(ctl, clock, txf, hlf, s=0.25)
        sell_through(txf, "BTC", 79980.0)
        assert tx_ex.pos_units("BTC") <= goal + STEP / 2, "the primary leg filled past the plan"
    await step(ctl, clock, txf, hlf, n=6)
    assert tx_ex.pos_units("BTC") <= goal + STEP / 2
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) * 80000.0 <= ctl.tol("BTC")
    assert ctl.ledger.forced_flattens == 0
    assert not [v for v in records(tmp_path, "veto") if v["reason"] == "hedge-max-inventory"]


async def test_a_modify_is_still_used_while_two_slices_fit_in_the_plan(tmp_path, clock):
    """Away from the end of the plan a double fill stays inside it, so the cheaper Modify (one request) is kept."""
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock, one_market(tmp_path))
    await step(ctl, clock, txf, hlf, n=2)                       # placed, then resting
    o = tx_ex.order(ctl.work["BTC"])
    assert o is not None and o.status == "open" and 2 * o.size <= ctl.goal_units("BTC")
    sent = spy(tx_ex)
    clock.advance(4.0)
    txf.set("BTC", 79990.0, 79990.1)
    hlf.set("BTC", 80080.0, 80081.0)
    await step(ctl, clock, txf, hlf, s=0.1)
    assert [type(op) for op in sent if getattr(op, "cid", None) == o.cid] == [Modify]


# ------------------------------------------------------------------------------------------------ the fail-safe

async def full_plan_plus(ctl, clock, txf, hlf, tx_ex, hl_ex, extra):
    """The plan filled and hedged, then `extra` units more on the primary leg than the plan (an overfill, or a
    position read wrong): more than the hedge leg may mirror."""
    await fill_slices(ctl, clock, txf, hlf, tx_ex, until_left_usd=20.0)
    await step(ctl, clock, txf, hlf, n=6)
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) < 1e-9 and ctl.ledger.forced_flattens == 0
    held = tx_ex.pos_units("BTC")
    tx_ex.book.get("BTC").size += extra
    return held


async def test_a_hedge_the_hedge_leg_cannot_take_is_cut_at_once(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    held = await full_plan_plus(ctl, clock, txf, hlf, tx_ex, hl_ex, extra=0.005)      # $400 past the plan
    assert ctl.d["legging"]["max_s"] == 10.0
    t0 = clock.t
    await step(ctl, clock, txf, hlf, s=0.25, n=2)
    assert ctl.hl.risk.last_veto == "hedge-max-inventory"
    assert ctl.ledger.forced_flattens == 1, "cut on the second tick, not after legging.max_s"
    assert clock.t - t0 < 1.0
    await step(ctl, clock, txf, hlf, s=0.25, n=4)                                     # the reduce-only IOC lands
    assert tx_ex.pos_units("BTC") == pytest.approx(held)
    assert hl_ex.pos_units("BTC") == pytest.approx(-held), "the hedge leg was never taken past its cap"
    cut = [f for f in tx_ex.fills if not f.maker][-1]
    assert cut.is_ask and cut.size == pytest.approx(0.005)
    flat = records(tmp_path, "leg_flatten")
    assert len(flat) == 1 and "hedge-max-inventory" in flat[0]["why"] and flat[0]["age_s"] < 1.0
    assert "legging-cooldown" in ctl.entry_blockers("BTC", 0.001)
    await step(ctl, clock, txf, hlf, s=0.25, n=8)
    assert ctl.ledger.forced_flattens == 1 and "BTC" not in ctl.hedge_refused


async def test_a_refused_hedge_is_journalled_once_not_four_times_a_second(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    await full_plan_plus(ctl, clock, txf, hlf, tx_ex, hl_ex, extra=0.005)

    async def no_unwind(*a, **kw):                             # the cut is switched off here: the refusals go on
        return None
    ctl._unwind = no_unwind
    await step(ctl, clock, txf, hlf, s=0.25, n=36)             # 9 s of refusals, one every tick
    unsent = [h for h in records(tmp_path, "hedge") if h["ok"] is None]
    assert 1 <= len(unsent) <= 2 and unsent[0]["refused"] == "hedge-max-inventory"
    assert len([v for v in records(tmp_path, "veto") if v["reason"] == "hedge-max-inventory"]) == 1


async def test_a_refusal_that_can_pass_still_waits_for_the_timer(tmp_path, clock):
    """Slippage, a missing book, our own order in the way: those pass, so the legging timer decides as before."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    await full_plan_plus(ctl, clock, txf, hlf, tx_ex, hl_ex, extra=0.005)

    def refuse(op, batch=None):
        raise ctl.hl.risk._veto("hedge-slippage")
    ctl.hl.risk._approve_hedge = refuse
    await step(ctl, clock, txf, hlf, s=0.5, n=16)              # 8 s < legging.max_s (10 s)
    assert ctl.ledger.forced_flattens == 0 and "BTC" not in ctl.hedge_refused
    await step(ctl, clock, txf, hlf, s=0.5, n=6)
    assert ctl.ledger.forced_flattens == 1
    assert records(tmp_path, "leg_flatten")[0]["why"] == "naked too long"


@pytest.mark.parametrize("reason", ["hedge:leverage", "hedge:liq-distance", "hedge:no-equity"])
async def test_the_hedge_legs_other_limits_cut_at_once_too(tmp_path, clock, reason):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    await full_plan_plus(ctl, clock, txf, hlf, tx_ex, hl_ex, extra=0.005)

    def refuse(op, batch=None):
        raise ctl.hl.risk._veto(reason)
    ctl.hl.risk._approve_hedge = refuse
    await step(ctl, clock, txf, hlf, s=0.25, n=2)
    assert ctl.ledger.forced_flattens == 1 and reason in records(tmp_path, "leg_flatten")[0]["why"]


async def test_an_old_refusal_does_not_cut_a_new_naked_leg(tmp_path, clock):
    """The refusal must be of the last ticks: a flag left from an earlier net never shortens the timer."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    await full_plan_plus(ctl, clock, txf, hlf, tx_ex, hl_ex, extra=0.005)
    ctl.hedge_refused["BTC"] = ("hedge-max-inventory", clock.t - 60.0)

    def refuse(op, batch=None):
        raise ctl.hl.risk._veto("hedge-slippage")
    ctl.hl.risk._approve_hedge = refuse
    await step(ctl, clock, txf, hlf, s=0.5, n=10)
    assert ctl.ledger.forced_flattens == 0


@pytest.mark.parametrize("seed", SEEDS)
async def test_random_fills_and_reprices_never_fill_past_the_plan(tmp_path, clock, seed):
    """A touch that walks down while sellers of random size hit whatever bid of ours is in the way, until the plan
    is full (a modify travels 0.3 s; min_rest_s is 1 s here so that there are many reprices): the primary leg never
    holds more than the plan, the gate never has to refuse a hedge at the hedge leg's cap, and nothing is cut by
    force. SEEDS: four walks that filled past the plan before the fix, and four that did not."""
    rnd = random.Random(seed)
    cfg = one_market(tmp_path, entry={"min_rest_s": 1.0})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    bid, top = 80000.0, 0.0
    sent = spy(tx_ex)
    for i in range(900):
        if rnd.random() < 0.4:                                  # the touch moves 2-5 ticks: a reprice is due
            bid = round(bid - rnd.choice((0.2, 0.3, 0.5)), 1)
            txf.set("BTC", bid, bid + 0.1)
            hlf.set("BTC", bid + 90.0, bid + 91.0)
        await step(ctl, clock, txf, hlf, s=0.25)
        top = max(top, abs(ctl.goal_units("BTC")))
        if rnd.random() < 0.3:                                  # a seller trades down through our bid, a little
            clock.advance(0.1)
            sell_through(txf, "BTC", bid - 1.0, size=rnd.choice((0.0003, 0.0007, 0.0012, 0.0021, 0.0035)))
        assert abs(tx_ex.pos_units("BTC")) <= top + STEP / 2, f"tick {i}: filled past the plan"
    await step(ctl, clock, txf, hlf, n=8)
    assert top - tx_ex.pos_units("BTC") < 0.0003, "the walk filled the plan"
    assert any(isinstance(op, Modify) for op in sent), "away from the end of the plan the touch is followed by modify"
    assert not [v for v in records(tmp_path, "veto") if v["reason"] == "hedge-max-inventory"]
    assert ctl.ledger.forced_flattens == 0
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) * 80000.0 <= ctl.tol("BTC")
