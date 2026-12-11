"""12 Dec audit 2, order paths (combo-1, combo-2, combo-3, exits-1, exits-3, exits-5): the neighbouring cases that
must keep working around each fix."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/
sys.path.insert(0, str(Path(__file__).resolve().parent))          # this folder (the audit files' helpers)

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair, buy_through              # noqa: E402
from test_dn_pair_step import COARSE, on_grid, one_market           # noqa: E402
from test_dn_gap import hold                                        # noqa: E402
from test_combo_offgrid import resting, ticks                       # noqa: E402
from test_combo_exit_dust import CORE, RH_BTC                       # noqa: E402
from lbot.orders import Cancel, Fill, Modify, Place                 # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                # noqa: E402


def spy(ctl):
    sent = []
    real = ctl.send

    async def send(leg, ops, *a, **kw):
        sent.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = send
    return sent


def tx_ops(ctl, sent, kind):
    return [op for name, op in sent if name == ctl.tx.name and isinstance(op, kind)]


# ---------------------------------------------------------------------------------------------- combo-1

async def test_combo1_an_off_grid_position_is_reduced_onto_the_grid_once_and_then_left_alone(tmp_path):
    """Nothing resting, the primary off the pair grid above a same-side goal by less than a minimum order: one
    reduce-only order lands it on the grid step at or below the goal. While nothing changes it is neither cancelled
    nor placed again (no churn); once filled, no further primary order follows."""
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.0065, hedge_units=-0.007)
    ctl.plans["BTC"] = MarketPlan(1, 500.0, 0.00625, clock() - 1e6)
    sent = spy(ctl)
    await ticks(ctl, clock, txf, hlf, 30)
    places = tx_ops(ctl, sent, Place)
    assert len(places) == 1 and places[0].reduce_only and places[0].size == pytest.approx(0.0005)
    assert not tx_ops(ctl, sent, Cancel) and not tx_ops(ctl, sent, Modify), "the order churned while nothing moved"
    o = resting(ctl, tx_ex)
    assert o is not None
    buy_through(txf, "BTC", o.price + 1.0)
    await ticks(ctl, clock, txf, hlf, 40)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.006)
    assert len(tx_ops(ctl, sent, Place)) == 1, "an order followed the landing on the grid"


async def test_combo1_a_position_on_the_grid_a_hair_above_its_goal_sends_nothing(tmp_path):
    """Plans already met on the pair grid: no extra order (the new branch needs the position off the grid)."""
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.012)
    ctl.plans["BTC"] = MarketPlan(1, 944.0, 0.0118, clock() - 1e6)
    sent = spy(ctl)
    await ticks(ctl, clock, txf, hlf, 30)
    assert not [op for _, op in sent], f"orders sent for a plan the grid already meets: {sent}"
    assert tx_ex.pos_units("BTC") == pytest.approx(0.012)


# ---------------------------------------------------------------------------------------------- combo-2

async def _exit_with_remainder(tmp_path, monkeypatch, filled):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": RH_BTC})
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=CORE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.002)
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 1e6)              # a plain exit
    o = None
    for _ in range(40):
        await ticks(ctl, clock, txf, hlf, 1)
        o = resting(ctl, tx_ex)
        if o is not None:
            break
    assert o is not None and o.reduce_only and o.size == pytest.approx(0.002)
    buy_through(txf, "BTC", o.price + 1.0, size=filled)
    await ticks(ctl, clock, txf, hlf, 4)
    return ctl, clock, txf, hlf, tx_ex, hl_ex


async def test_combo2_a_dust_remainder_rests_at_its_price_with_no_cancel_or_modify(tmp_path, monkeypatch):
    """The whole-close remainder under the venue minimum is left where it is when the touch moves: no cancel (it
    could never be placed again) and no Modify (a modify crossing a fill could sell past flat)."""
    ctl, clock, txf, hlf, tx_ex, hl_ex = await _exit_with_remainder(tmp_path, monkeypatch, 0.00187)
    o = resting(ctl, tx_ex)
    assert o is not None and o.size == pytest.approx(0.00013)
    px0 = o.price
    sent = spy(ctl)
    txf.set("BTC", 79990.0, 79990.1)
    hlf.set("BTC", 80080.0, 80081.0)
    await ticks(ctl, clock, txf, hlf, 60)
    assert not tx_ops(ctl, sent, Cancel) and not tx_ops(ctl, sent, Modify) and not tx_ops(ctl, sent, Place)
    o = resting(ctl, tx_ex)
    assert o is not None and o.price == px0 and o.size == pytest.approx(0.00013)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.00013)


async def test_combo2_a_remainder_the_venue_takes_is_still_repriced(tmp_path, monkeypatch):
    """A whole-close remainder the venue WOULD take (0.0003 >= min_base 0.0002) keeps the old double-fill rule: it is
    cancelled for the reprice and placed again at the new touch, and the exit ends flat."""
    ctl, clock, txf, hlf, tx_ex, hl_ex = await _exit_with_remainder(tmp_path, monkeypatch, 0.0017)
    o = resting(ctl, tx_ex)
    assert o is not None and o.size == pytest.approx(0.0003)
    seen = []
    orig = ctl.journal.write
    ctl.journal.write = lambda ev, **kw: (seen.append((ev, kw)), orig(ev, **kw))[1]
    txf.set("BTC", 79990.0, 79990.1)
    hlf.set("BTC", 80080.0, 80081.0)
    await ticks(ctl, clock, txf, hlf, 20)
    assert any(ev == "cancel" and "modify could fill twice" in (kw.get("why") or "") for ev, kw in seen)
    o = resting(ctl, tx_ex)
    assert o is not None and o.reduce_only and o.price == pytest.approx(79990.1) and o.size == pytest.approx(0.0003)
    buy_through(txf, "BTC", o.price + 1.0)
    await ticks(ctl, clock, txf, hlf, 10)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------------------------- combo-3

@pytest.mark.parametrize("r, want", [(0.9219, 0.034), (0.99, 0.036), (0.5, 0.018)])
def test_combo3_a_trim_keeps_whole_pair_steps_and_cuts_at_least_one_minimum(tmp_path, r, want):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    hold(tx_ex, hl_ex, "BTC", 0.037)
    ctl.plans["BTC"] = MarketPlan(1, 2960.0, 0.037, clock() - 1e6)
    assert ctl._apply_trim(r, "test", clock()) == 1
    keep = ctl.plans["BTC"].units
    assert keep == pytest.approx(want, abs=1e-12) and on_grid(keep)
    assert keep <= 0.037 * r + 1e-12, "a trim only ever lowers"
    assert (0.037 - keep) * 80000.05 >= ctl._trim_min_usd("BTC") - 1e-6, "the cut is at least one minimum order"


def test_combo3_a_plan_already_under_the_trim_is_left_alone(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    hold(tx_ex, hl_ex, "BTC", 0.037)
    p = MarketPlan(1, 2400.0, 0.030, clock() - 1e6)
    ctl.plans["BTC"] = p
    assert ctl._apply_trim(0.9219, "test", clock()) == 0
    assert ctl.plans["BTC"] is p


def test_combo3_a_remainder_under_one_minimum_is_closed_too(tmp_path):
    """0.0015 x 0.5: the minimum cut leaves 0.0005, under one pair step and under a minimum order: the plan is 0."""
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    hold(tx_ex, hl_ex, "BTC", 0.0015)
    ctl.plans["BTC"] = MarketPlan(1, 120.0, 0.0015, clock() - 1e6)
    assert ctl._apply_trim(0.5, "test", clock()) == 1
    assert ctl.plans["BTC"].units == 0.0


def test_combo3_on_a_pair_with_the_primarys_own_grid_the_trim_floors_to_its_step(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    hold(tx_ex, hl_ex, "BTC", 0.037)
    ctl.plans["BTC"] = MarketPlan(1, 2960.0, 0.037, clock() - 1e6)
    assert ctl._apply_trim(0.9219, "test", clock()) == 1
    assert ctl.plans["BTC"].units == pytest.approx(0.0341, abs=1e-12)


# ---------------------------------------------------------------------------------------------- exits-1, exits-3

def held(tx_ex, hl_ex, clock, tx_units, hl_units):
    t = clock()
    if tx_units:
        tx_ex.book.apply(Fill("BTC", tx_units < 0, 80000.0, abs(tx_units), t, 901))
    if hl_units:
        hl_ex.book.apply(Fill("BTC", hl_units < 0, 80090.0, abs(hl_units), t, 902))


@pytest.mark.parametrize("pos, ask, want", [
    (0.0003, 0.001, 0.0003),        # asked more than the position: the position, never more
    (-0.0003, 0.001, 0.0003),       # the same for a short
    (0.0003, 0.0001, 0.0002),       # under our minimum ($11): rounded UP to the step that reaches it, no further
    (-0.0003, 0.0001, 0.0002),
    (0.0001, 0.0001, 0.0001),       # a position of one venue minimum: closed whole
])
async def test_exits_unwind_sizes_on_the_primary(tmp_path, pos, ask, want):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, pos, 0.0)
    sent = spy(ctl)
    await ctl._unwind(ctl.tx, "BTC", ask, why="test")
    places = tx_ops(ctl, sent, Place)
    assert len(places) == 1
    p = places[0]
    assert p.reduce_only and p.is_ask == (pos > 0) and p.size == pytest.approx(want)
    assert p.size <= abs(pos) + 1e-12, "more than the position: it would flip the leg"
    if want < abs(pos):                                    # a bumped size is the true ceiling of our minimum
        mn = ctl.min_usd(ctl.tx, "BTC", p.price)
        assert p.size * p.price >= mn - 1e-9 and (p.size - 0.0001) * p.price < mn


@pytest.mark.parametrize("hl_units", [0.0001, -0.0001])
async def test_exits_unwind_still_skips_dust_under_the_venue_minimum(tmp_path, hl_units):
    """Hedge BTC with min_quote $10: 0.0001 ($8) is dust no venue takes, on either side; nothing is sent."""
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.0, hl_units)
    sent = spy(ctl)
    await ctl._unwind(ctl.hl, "BTC", 0.0001, why="test")
    assert not sent


# ---------------------------------------------------------------------------------------------- exits-5

def fill(ex, ctl, leg, is_ask, px, size, clock, cid, fee=0.0):
    f = Fill("BTC", is_ask, px, size, clock(), cid, fee_usd=fee, maker=True, mid=px)
    ex.book.apply(f)
    ctl.on_fill(leg, f)


def test_exits5_a_fresh_fill_stays_a_piece_until_its_hedge_fills(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    fill(tx_ex, ctl, ctl.tx, False, 80000.0, 0.001, clock, 1, fee=0.01)
    fill(tx_ex, ctl, ctl.tx, False, 80010.0, 0.001, clock, 2, fee=0.01)
    assert [(p.units, p.px) for p in ctl.pieces["BTC"]] == [(0.001, 80000.0), (0.001, 80010.0)]
    assert ctl.unhedged_vwap("BTC", 1) == pytest.approx(80005.0)
    cost0 = ctl.ledger.legging_cost
    fill(hl_ex, ctl, ctl.hl, True, 80000.0, 0.0015, clock, 3)          # a partial hedge: the oldest first
    assert ctl.ledger.legging_cost != cost0, "the hedge booked its legging cost"
    assert [(round(p.units, 9), p.px) for p in ctl.pieces["BTC"]] == [(0.0005, 80010.0)]
    assert ctl.pieces["BTC"][0].fee == pytest.approx(0.005)
    fill(hl_ex, ctl, ctl.hl, True, 80000.0, 0.0005, clock, 4)
    assert not ctl.pieces["BTC"]


def test_exits5_opposite_primary_fills_still_net(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    fill(tx_ex, ctl, ctl.tx, False, 80000.0, 0.002, clock, 1)
    fill(tx_ex, ctl, ctl.tx, True, 80020.0, 0.0005, clock, 2)
    assert [(round(p.units, 9), p.px) for p in ctl.pieces["BTC"]] == [(0.0015, 80000.0)]


def test_exits5_an_over_hedge_drops_the_pieces_and_makes_none(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    fill(tx_ex, ctl, ctl.tx, False, 80000.0, 0.001, clock, 1)
    fill(hl_ex, ctl, ctl.hl, True, 80000.0, 0.0012, clock, 2)
    assert not ctl.pieces["BTC"]


def test_exits5_a_piece_the_net_no_longer_backs_is_trimmed_oldest_first(tmp_path):
    """Two unhedged buys, then the hedge leg is reduced by a fill that matched nothing (net now 0.0015 of the 0.002 the
    pieces hold): the oldest piece is cut, the newest kept, so the reference stays on the fills still naked."""
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    hold(tx_ex, hl_ex, "BTC", 0.0, hedge_units=0.0)
    fill(tx_ex, ctl, ctl.tx, False, 80000.0, 0.001, clock, 1)
    fill(tx_ex, ctl, ctl.tx, False, 80800.0, 0.001, clock, 2)
    hl_ex.book.apply(Fill("BTC", True, 80000.0, 0.0005, clock(), 3))   # a hedge-leg position the pieces never saw
    fill(tx_ex, ctl, ctl.tx, False, 80800.0, 0.0001, clock, 4)       # the next primary fill trues the pieces up
    units = [round(p.units, 9) for p in ctl.pieces["BTC"]]
    assert sum(units) == pytest.approx(0.0016)
    assert [p.px for p in ctl.pieces["BTC"]] == [80000.0, 80800.0, 80800.0] and units[0] == pytest.approx(0.0005)
