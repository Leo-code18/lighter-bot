"""The 12 Dec hot fix for the audit findings hedge-1/2/3 and risk-1/2 (tests/audit_dec12/test_hedge_audit.py and
test_risk_trim.py hold the audit's own reproductions). These pin down the rules the fix is made of:

- a resting primary order whose remainder is under the minimum order is kept (and repriced) while it can only move
  the position toward its goal, and cancelled as before in every other case;
- a reduce-only close of the WHOLE primary position may go below the padded minimum, down to the venue's own;
- old-side dust under the venue's own minimum does not hold a turn back: the first entry nets it;
- the hedge leg's whole remainder is closed below its padded minimum, and that rule never fires on a large hedge;
- a deleverage trim only ever lowers a target on the position's own side."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step)

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair, buy_through, make_cfg, sell_through, step   # noqa: E402
from test_dn_pair_step import COARSE, enter, on_grid, one_market     # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
from lbot.orders import Cancel, Fill, Modify, Place                 # noqa: E402
from lbot.strategies import dn_config as dncfg                      # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                # noqa: E402


@pytest.fixture
def clock():
    return Clock()


def spy(ctl):
    """Record every op the controller sends, per leg: [(leg name, op), ...]."""
    sent = []
    real = ctl.send

    async def send(leg, ops, *a, **kw):
        sent.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = send
    return sent


def tx_places(ctl, sent):
    return [op for name, op in sent if name == ctl.tx.name and isinstance(op, Place)]


def resting(ctl, tx_ex):
    o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
    return o if o is not None and o.status == "open" else None


async def fill_all(ctl, clock, txf, hlf, tx_ex, rounds=200):
    """Fill every resting primary order whole until the bot sends no more."""
    quiet = 0
    for _ in range(rounds):
        await step(ctl, clock, txf, hlf, n=2)
        o = resting(ctl, tx_ex)
        if o is not None:
            (buy_through if o.is_ask else sell_through)(txf, "BTC", o.price + (1.0 if o.is_ask else -1.0))
            quiet = 0
        else:
            quiet += 1
            if quiet >= 10:
                break
    await step(ctl, clock, txf, hlf, n=8)


def held_by_hand(ctl, tx_ex, hl_ex, clock, tx_units, hl_units=0.0):
    t = clock()
    if tx_units:
        tx_ex.book.apply(Fill("BTC", tx_units < 0, 80000.0, abs(tx_units), t, 901))
    if hl_units:
        hl_ex.book.apply(Fill("BTC", hl_units < 0, 80090.0, abs(hl_units), t, 902))


# ---------------------------------------------------------------------------------------------- turns (hedge-2)

async def test_a_turn_closes_old_side_dust_above_the_venue_minimum_with_one_reduce_only_order(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0005)                 # $40: over the venue's $8, under the $84 minimum
    ctl.plans["BTC"] = MarketPlan(-1, 1600.0, -0.02, clock() - 1e6)
    sent = spy(ctl)
    await fill_all(ctl, clock, txf, hlf, tx_ex)
    places = tx_places(ctl, sent)
    assert places and places[0].reduce_only and places[0].is_ask and places[0].size == pytest.approx(0.0005)
    assert all(not p.reduce_only for p in places[1:]), "after the close, only entries of the new side"
    tx_u, hl_u = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert tx_u < 0 and on_grid(tx_u) and abs(tx_u) <= 0.02 + 1e-9
    assert hl_u == pytest.approx(-tx_u, abs=1e-9), "both legs end equal in units"


async def test_a_turn_keeps_a_partly_filled_exit_order_reprices_it_and_enters_the_new_side(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    await enter(ctl, clock, txf, hlf, tx_ex)
    p = ctl.plans["BTC"]
    ctl._plan = lambda now: None
    ctl.plans["BTC"] = MarketPlan(-p.dir, p.usd, -p.units, clock() - 1e6)
    mn = ctl.min_usd(ctl.hl, "BTC")
    o = None
    for _ in range(300):                       # partial fills until the exit order's remainder is all that is left
        await step(ctl, clock, txf, hlf, n=2)
        o = resting(ctl, tx_ex)
        if o is None:
            continue
        if abs(o.size - tx_ex.pos_units("BTC")) < 1e-9 and o.size * 80000.0 < mn:
            break
        # fills of one hedge step: the hedge follows each one exactly (a net of 1.5 steps would be hedge-4, which
        # is fixed separately and ends in a legging flatten and its cooldown)
        buy_through(txf, "BTC", o.price + 1.0, size=0.001)
    assert o is not None and o.reduce_only and o.size * 80000.0 < mn, "setup: a remainder under the minimum rests"
    cid, left = o.cid, o.size
    await step(ctl, clock, txf, hlf, n=4)
    assert resting(ctl, tx_ex) is not None and resting(ctl, tx_ex).cid == cid, "the partly filled exit is kept"
    # the touch moves (both venues, so the basis stays where it was): the exit follows it
    txf.set("BTC", 79990.0, 79990.1)
    hlf.set("BTC", 80080.0, 80081.0)
    new_px = ctl._touch_price("BTC", False)
    o = None
    for _ in range(40):
        await step(ctl, clock, txf, hlf)
        o = resting(ctl, tx_ex)
        if o is not None and abs(o.price - new_px) < 1e-6:
            break
    assert o is not None and abs(o.price - new_px) < 1e-6, "the remainder's order is repriced to the new touch"
    assert o.reduce_only and o.size == pytest.approx(left) and o.size == pytest.approx(tx_ex.pos_units("BTC"))
    buy_through(txf, "BTC", o.price + 1.0)
    await step(ctl, clock, txf, hlf, n=2)
    assert tx_ex.pos_units("BTC") <= 1e-12, "the old side is closed"
    await fill_all(ctl, clock, txf, hlf, tx_ex)
    tx_u, hl_u = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert tx_u < 0 and on_grid(tx_u), "the new side is entered"
    assert hl_u == pytest.approx(-tx_u, abs=1e-9)


async def test_a_turn_nets_old_side_dust_below_the_venue_minimum_with_its_first_entry(tmp_path, clock, monkeypatch):
    # a primary whose own minimum (0.0002 BTC, $16) is larger than its step (0.00001): 0.00015 BTC can never trade
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS,
                                                  "BTC": MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    dust = 0.00015
    held_by_hand(ctl, tx_ex, hl_ex, clock, dust)
    assert dust * 80000.0 < ctl.venue_min_usd(ctl.tx, "BTC"), "setup: dust under the venue's own minimum"
    ctl.plans["BTC"] = MarketPlan(-1, 1600.0, -0.02, clock() - 1e6)
    assert ctl.goal_units("BTC") == pytest.approx(-0.02), "the dust does not hold the turn back"
    sent = spy(ctl)
    await fill_all(ctl, clock, txf, hlf, tx_ex)
    places = tx_places(ctl, sent)
    assert places
    first = places[0]
    assert first.is_ask and not first.reduce_only and first.tag == "entry"
    assert on_grid(first.size - dust), "the first entry nets the dust and lands on the pair grid"
    assert all(p.size <= 0.02 + dust + 1e-12 for p in places), "no order is larger than the plan plus the dust"
    tx_u, hl_u = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert tx_u < 0 and on_grid(tx_u) and abs(tx_u) <= 0.02 + 1e-9
    assert hl_u == pytest.approx(-tx_u, abs=1e-9)


@pytest.mark.parametrize("dust,spec", [(0.0005, None),                                    # over the venue minimum
                                       (0.00015, MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0))])   # under it
async def test_a_turn_with_dust_in_taker_mode(tmp_path, clock, monkeypatch, dust, spec):
    """entry.mode taker (the dYdX leg) sizes its IOCs again in _take: the same two rules hold there."""
    if spec is not None:
        monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": spec})
    cfg = one_market(tmp_path, primary_env="dydx",           # as tests/test_dn_dydx.py taker_cfg
                     entry={"mode": "taker", "taker_slip_bps": 40.0, "taker_depth_frac": 0.5})
    cfg["risk"]["max_dev_bps"], cfg["risk"]["max_spread_bps"] = 150.0, 60.0
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, hedge_specs=COARSE)
    ctl._plan = lambda now: None
    held_by_hand(ctl, tx_ex, hl_ex, clock, dust)
    ctl.plans["BTC"] = MarketPlan(-1, 1600.0, -0.02, clock() - 1e6)
    sent = spy(ctl)
    await step(ctl, clock, txf, hlf, n=200)
    places = tx_places(ctl, sent)
    assert places and all(p.tif == "ioc" for p in places)
    first = places[0]
    if spec is None:
        assert first.reduce_only and first.size == pytest.approx(dust), "one reduce-only close of the whole dust"
    else:
        assert not first.reduce_only and on_grid(first.size - dust), "the first entry nets the dust, on the grid"
    assert all(p.size <= 0.02 + dust + 1e-12 for p in places)
    tx_u, hl_u = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert tx_u < 0 and on_grid(tx_u) and abs(tx_u) <= 0.02 + 1e-9
    assert hl_u == pytest.approx(-tx_u, abs=1e-9)


def test_a_plain_exit_leaves_dust_below_the_venue_minimum_alone(tmp_path, clock, monkeypatch):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS,
                                                  "BTC": MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.00015)
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 1e6)
    assert ctl.goal_units("BTC") == 0.0


# ---------------------------------------------------------------------------------------------- stale orders

async def _resting_entry(tmp_path, clock, units):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    ctl.plans["BTC"] = MarketPlan(1, units * 80000.0, units, clock() - 1e6)
    for _ in range(20):
        await step(ctl, clock, txf, hlf)
        if resting(ctl, tx_ex) is not None:
            break
    o = resting(ctl, tx_ex)
    assert o is not None and not o.is_ask and o.size == pytest.approx(units), "setup: an entry bid rests"
    return ctl, txf, hlf, tx_ex, hl_ex, o


async def test_a_resting_order_is_still_cancelled_when_the_goal_is_reached(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex, o = await _resting_entry(tmp_path, clock, 0.006)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.006)                  # the goal is reached some other way: diff == 0
    sent = spy(ctl)
    await step(ctl, clock, txf, hlf, n=2)
    assert any(isinstance(op, Cancel) and op.cid == o.cid for _, op in sent)
    assert not tx_places(ctl, sent)


async def test_a_resting_order_bigger_than_a_small_remainder_is_still_cancelled(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex, o = await _resting_entry(tmp_path, clock, 0.006)
    ctl.plans["BTC"] = MarketPlan(1, 40.0, 0.0005, clock() - 1e6)  # what is left ($40) is under the minimum
    sent = spy(ctl)
    await step(ctl, clock, txf, hlf, n=2)
    assert any(isinstance(op, Cancel) and op.cid == o.cid for _, op in sent)
    assert not tx_places(ctl, sent) and not any(isinstance(op, Modify) for _, op in sent)


async def test_a_resting_order_bigger_than_a_tradable_remainder_is_still_cancelled(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex, o = await _resting_entry(tmp_path, clock, 0.006)
    ctl.plans["BTC"] = MarketPlan(1, 240.0, 0.003, clock() - 1e6)  # the plan shrinks, still a tradable remainder
    sent = spy(ctl)
    for _ in range(20):
        await step(ctl, clock, txf, hlf)
        if any(isinstance(op, Cancel) and op.cid == o.cid for _, op in sent):
            break
    assert any(isinstance(op, Cancel) and op.cid == o.cid for _, op in sent), "a modify could fill twice: cancelled"
    await step(ctl, clock, txf, hlf, n=6)
    assert all(p.size <= 0.003 + 1e-12 for p in tx_places(ctl, sent))


# ---------------------------------------------------------------------------------------------- the hedge leg

async def _hedge_ticks(ctl, clock, txf, hlf, n=4):
    for _ in range(n):
        clock.advance(0.5)
        txf.touch()
        hlf.touch()
        await ctl._hedge("BTC", clock())


async def test_a_hedge_remainder_under_its_padded_minimum_is_closed_whole(tmp_path, clock, monkeypatch):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0, -0.001)            # $80: the venue's minimum
    # hedge-4 took the 5% off min_base, so one step is no longer under our minimum by itself: a hedge.min_usd above
    # it keeps this the case the whole-remainder close is for (under our minimum, not under the venue's)
    monkeypatch.setitem(ctl.d["hedge"], "min_usd", 100.0)
    assert 0.001 * 80091.0 < ctl.min_usd(ctl.hl, "BTC") and 0.001 * 80090.5 >= ctl.venue_min_usd(ctl.hl, "BTC")
    sent = spy(ctl)
    await _hedge_ticks(ctl, clock, txf, hlf)
    hp = [op for name, op in sent if name == ctl.hl.name and isinstance(op, Place)]
    assert len(hp) == 1 and hp[0].reduce_only and not hp[0].is_ask and hp[0].size == pytest.approx(0.001)
    await step(ctl, clock, txf, hlf, n=4)
    assert hl_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize("tx_units,hl_units", [(0.0345, -0.035),    # a large hedge, a small net: not its business
                                                (0.0005, 0.0)])      # no hedge at all: never opened from here
async def test_the_whole_hedge_close_never_fires_on_a_large_hedge_or_opens_one(tmp_path, clock, tx_units, hl_units):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    held_by_hand(ctl, tx_ex, hl_ex, clock, tx_units, hl_units)
    sent = spy(ctl)
    await _hedge_ticks(ctl, clock, txf, hlf)
    assert not [op for name, op in sent if name == ctl.hl.name and isinstance(op, Place)]
    assert hl_ex.pos_units("BTC") == pytest.approx(hl_units, abs=1e-12)


# ---------------------------------------------------------------------------------------------- the trim (risk-1/2)

def _trim_pair(tmp_path, units):
    clock = Clock()
    cfg = make_cfg(tmp_path, alloc={"mode": "equal", "max_weight": 1.0})
    cfg["markets"] = ["BTC"]
    dncfg.validate_dn(cfg)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    tx_ex.pos_units = lambda s: units if s == "BTC" else 0.0
    return ctl, clock


@pytest.mark.parametrize("plan", [MarketPlan(0, 0.0, 0.0, 1.0),           # exiting
                                  MarketPlan(1, 800.0, 0.01, 1.0),         # turning to the other side
                                  MarketPlan(-1, 2000.0, -0.025, 1.0)])    # already under the trimmed size
def test_a_trim_leaves_an_exiting_turning_or_smaller_plan_untouched(tmp_path, plan):
    ctl, clock = _trim_pair(tmp_path, -0.05)
    ctl.plans["BTC"] = plan
    ctl.why["BTC"] = "before"
    assert ctl._apply_trim(0.9, "delever x0.90: test", clock()) == 0
    assert ctl.plans["BTC"] == plan and ctl.why["BTC"] == "before"


def test_an_ordinary_trim_still_lowers_the_plan(tmp_path):
    ctl, clock = _trim_pair(tmp_path, -0.05)
    ctl.plans["BTC"] = MarketPlan(-1, 4000.0, -0.05, 1.0)
    assert ctl._apply_trim(0.9, "delever x0.90: test", clock()) == 1
    p = ctl.plans["BTC"]
    # 13 Dec audit, risk-6: the trim keeps changed_at (re-dated, it held back the next turn for the min hold); its
    # date goes to trimmed_at, which holds back only the planner's resize up
    assert p.dir == -1 and p.units == pytest.approx(-0.045) and p.changed_at == 1.0
    assert ctl.trimmed_at["BTC"] == clock()
    assert ctl.why["BTC"] == "delever x0.90: test"


def test_a_turning_plan_keeps_none_of_the_old_side_in_the_trim_progress(tmp_path):
    ctl, clock = _trim_pair(tmp_path, -0.05)
    ctl.plans["BTC"] = MarketPlan(1, 4000.0, 0.05, 1.0)       # the same size on the other side: nothing is "done"
    assert ctl._trim_left_usd("BTC") == pytest.approx(0.05 * ctl.tx.mid("BTC"))
    ctl.plans["BTC"] = MarketPlan(-1, 2000.0, -0.025, 1.0)
    assert ctl._trim_left_usd("BTC") == pytest.approx(0.025 * ctl.tx.mid("BTC"))


# ------------------------------------------------------------------------------- 12 Dec review: min_quote at the line

async def test_a_turn_keeps_its_dust_netting_entry_when_the_price_rises_a_little(tmp_path, clock, monkeypatch):
    """Where min_quote binds, the dust's worth moves with the mid. Once an entry netting the dust rests, a small rise
    must not flip the market back to "close first" (a cancel and a place on every crossing of the line)."""
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS,
                                                  "BTC": MarketSpec("BTC", 1, 1, 5, 0.00001, 40.0)})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    dust = 0.0005                                                  # $40 at 80000: under min_quote with its 1% spare
    held_by_hand(ctl, tx_ex, hl_ex, clock, dust)
    ctl.plans["BTC"] = MarketPlan(-1, 1600.0, -0.02, clock() - 1e6)
    assert ctl.goal_units("BTC") == pytest.approx(-0.02)
    for _ in range(20):
        await step(ctl, clock, txf, hlf)
        if resting(ctl, tx_ex) is not None:
            break
    o = resting(ctl, tx_ex)
    assert o is not None and o.is_ask and not o.reduce_only, "setup: the entry netting the dust rests"
    txf.set("BTC", 81000.0, 81000.1)                              # +1.25%: the dust alone would now be tradable
    assert ctl.venue_takes(ctl.tx, "BTC", dust)
    assert ctl.goal_units("BTC") == pytest.approx(-0.02), "the resting entry stays the choice"
    txf.set("BTC", 85000.0, 85000.1)                              # +6%: past the 5% band, close first again
    assert ctl.goal_units("BTC") == 0.0


def test_the_venue_minimum_keeps_a_margin_for_the_orders_own_price(tmp_path, clock, monkeypatch):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS,
                                                  "BTC": MarketSpec("BTC", 1, 1, 5, 0.0002, 40.0)})
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    assert not ctl.venue_takes(ctl.tx, "BTC", 0.0005, 80000.0)    # exactly min_quote at the mid: a bid is under it
    assert ctl.venue_takes(ctl.tx, "BTC", 0.000506, 80000.0)      # 1.2% over
    assert not ctl.venue_takes(ctl.tx, "BTC", 0.00015, 1e6)        # under min_base: price does not matter

