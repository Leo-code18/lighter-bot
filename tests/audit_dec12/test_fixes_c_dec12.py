"""Fixes for the 12 Dec audit findings hedge-4, gaprule-1, gaprule-2 and the dust adoption at a restart (review of
ba8dcc4). The audit's own reproductions are test_hedge_audit.py::test_hedge_4_..., test_review_dec12.py and
test_gaprule_restart.py; these pin down the neighbouring cases that must keep working:

- hedge-4: min_base is compared in units (no 5% in dollars), the 5% stays on the USD minimum, nothing we accept is
  refused by the venue, and tol() is exactly the smallest hedge _hedge sends (naked == tradable);
- gaprule-1: a saved plan is kept at a restart only when the rule no longer wants the held direction; with no saved
  plan, with the rule wanting the held direction, or without the hourly / fixed-direction rule, the position is
  adopted as before;
- gaprule-2: Planner.turned survives save_state / _load_state; symbols no longer traded are dropped; a state file
  written before the fix loads as before;
- dust: a primary position the venue would not take as one order is not adopted at a restart."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step, ...)
sys.path.insert(0, str(Path(__file__).resolve().parent))          # tests/audit_dec12 (the audit's helpers)

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair                           # noqa: E402
from test_dn_gap import HOUR0, H, gap_cfg, hold                     # noqa: E402
from test_dn_pair_step import COARSE, one_market                    # noqa: E402
from test_gaprule_restart import _turned_to_long                    # noqa: E402
from test_hot_fix_dec12 import held_by_hand, spy                    # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
from lbot.orders import Place                                       # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                # noqa: E402

DUST_SPEC = MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)    # min_base 0.0002 ($16) over a step of 0.00001


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def hour_clock():
    return Clock(float(HOUR0) + 60.0)


# ---------------------------------------------------------------------------------------------- hedge-4

def test_min_usd_takes_min_base_unpadded_and_pads_only_the_usd_minimum(tmp_path, clock, monkeypatch):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs={**COARSE})
    assert ctl.min_usd(ctl.hl, "BTC", 80000.0) == 0.001 * 80000.0          # min_base binds: exactly one step
    ctl.hl.specs["BTC"] = MarketSpec("BTC", 0, 1, 3, 0.001, 100.0)         # the venue's USD minimum binds
    assert ctl.min_usd(ctl.hl, "BTC", 80000.0) == pytest.approx(105.0)    # with 5% to spare
    monkeypatch.setitem(ctl.d["hedge"], "min_usd", 200.0)                  # our own minimum binds
    assert ctl.min_usd(ctl.hl, "BTC", 80000.0) == 200.0


HEDGE_SPECS = [COARSE["BTC"],                                  # step = min_base = 0.001 (the audit's case)
               MarketSpec("BTC", 0, 1, 5, 0.00001, 10.0),     # fine step: hedge.min_usd binds
               DUST_SPEC,                                     # min_base 20 steps
               MarketSpec("BTC", 0, 1, 4, 0.0001, 50.0)]      # the venue's USD minimum binds


@pytest.mark.parametrize("hedge_min_usd", [11.0, 100.0])      # 100: our USD minimum binds on a coarse step
@pytest.mark.parametrize("spec", HEDGE_SPECS)
def test_tol_is_the_smallest_hedge_the_hedge_leg_sends_and_the_venue_takes_it(tmp_path, clock, monkeypatch, spec,
                                                                              hedge_min_usd):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs={**COARSE, "BTC": spec})
    monkeypatch.setitem(ctl.d["hedge"], "min_usd", hedge_min_usd)
    mid, tol = ctl.hl.mid("BTC"), ctl.tol("BTC")
    tolerance = float(ctl.d["legging"]["tolerance_usd"])
    for k in range(1, 4000):
        net = k * spec.step / 4                                # quarter steps: nets on and off the hedge's grid
        size = spec.floor_sz(net)                              # what _hedge would send for it
        tradable = size > 0 and size * mid >= ctl.min_usd(ctl.hl, "BTC", mid)
        if net * mid > tol:
            assert tradable, f"net {net} (${net * mid:.2f}) is naked (tol ${tol:.2f}) but no hedge is sent for it"
        if tradable:
            assert ctl.venue_takes(ctl.hl, "BTC", size, mid), f"{size} is sent but the venue refuses it"
            if tolerance < tol - 1e-9:
                assert net * mid >= tol - 1e-9, f"net {net} is hedgeable, under tol ${tol:.2f}"


async def test_a_net_under_one_tradable_hedge_is_neither_hedged_nor_naked(tmp_path, clock, monkeypatch):
    """hedge.min_usd $100 on a 0.001 step: the smallest hedge is 0.002 ($160). A net of 0.0015 ($120) used to be
    naked (over a $100 tol) with no hedge possible; now it is under tol, and a net of 0.0025 is hedged by 0.002."""
    from test_hot_fix_dec12 import _hedge_ticks
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    monkeypatch.setitem(ctl.d["hedge"], "min_usd", 100.0)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0335, -0.032)
    assert ctl.naked_usd("BTC") <= ctl.tol("BTC")
    sent = spy(ctl)
    await _hedge_ticks(ctl, clock, txf, hlf)
    assert not [op for name, op in sent if name == ctl.hl.name and isinstance(op, Place)]
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.001)                  # net 0.0025
    assert ctl.naked_usd("BTC") > ctl.tol("BTC")
    await _hedge_ticks(ctl, clock, txf, hlf)
    hp = [op for name, op in sent if name == ctl.hl.name and isinstance(op, Place)]
    assert hp and hp[0].is_ask and hp[0].size == pytest.approx(0.002)


def test_the_hedge_minimum_is_counted_in_units_at_the_primarys_price(tmp_path, clock):
    """A primary priced 20% over the hedge: a trim's minimum cut is still at least the hedge's min_base in units
    (valued at the hedge's own mid, a cut of 0.0009 BTC passed a 0.001 BTC minimum before)."""
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    txf.set("BTC", 96000.0, 96000.1)
    mid = ctl.tx.mid("BTC")
    assert ctl._trim_min_usd("BTC") / mid >= COARSE["BTC"].min_base * (1 - 1e-9)


# ---------------------------------------------------------------------------------------------- gaprule-1

def test_a_restart_keeps_a_turn_that_has_already_re_entered_the_new_side(tmp_path, hour_clock):
    clock = hour_clock
    cfg, ctl, tx_ex, hl_ex = _turned_to_long(tmp_path, clock)
    ctl.plans["BTC"] = MarketPlan(1, 300.0, 0.00375, clock() - 30.0)      # back in, LONG; the short still closing
    hold(tx_ex, hl_ex, "BTC", -0.002)
    ctl.save_state()
    again, _, _, tx2, hl2 = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx2, hl2, "BTC", -0.002)
    again.sync_plans_to_positions()
    p = again.plans["BTC"]
    assert (p.dir, p.units, p.changed_at) == (1, 0.00375, clock() - 30.0), "the saved plan is kept as it was"
    assert again.goal_units("BTC") == 0.0, "the remainder of the short is still closed first"


def test_a_restart_adopts_a_held_direction_the_rule_wants(tmp_path, hour_clock):
    clock = hour_clock
    cfg, ctl, tx_ex, hl_ex = _turned_to_long(tmp_path, clock)
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 60.0)            # flat in the plan, long on the venue
    ctl.save_state()
    again, _, _, tx2, hl2 = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx2, hl2, "BTC", 0.002)
    again.sync_plans_to_positions()
    p = again.plans["BTC"]
    assert (p.dir, p.units, p.changed_at) == (1, 0.002, clock()), "adopted as before, min hold from now"


def test_a_restart_with_no_saved_plan_adopts_the_position_whatever_the_rule_wants(tmp_path, hour_clock):
    clock = hour_clock
    ctl, _, _, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": 1}), carry=0.0)
    assert not ctl.state_path.exists() and ctl.planner.boost["BTC"] == 1
    hold(tx_ex, hl_ex, "BTC", -0.002)
    ctl.sync_plans_to_positions()
    p = ctl.plans["BTC"]
    assert (p.dir, p.units, p.changed_at) == (-1, -0.002, clock())


def test_without_the_boost_rule_a_restart_adopts_the_position_as_before(tmp_path, clock):
    ctl, _, _, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    assert not ctl.planner.boost_on
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 60.0)
    hold(tx_ex, hl_ex, "BTC", -0.002)
    ctl.sync_plans_to_positions()
    p = ctl.plans["BTC"]
    assert (p.dir, p.units, p.changed_at) == (-1, -0.002, clock())


# ---------------------------------------------------------------------------------------------- gaprule-2

def test_save_and_load_keep_the_turn_and_the_plans(tmp_path, hour_clock):
    clock = hour_clock
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    t = clock() - 0.123456789 * H                              # an awkward float: compared exactly after the load
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, t)
    ctl.planner.turned = {"BTC": t}
    ctl.save_state()
    again, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert again.planner.turned == {"BTC": t}
    assert again.plans["BTC"].__dict__ == ctl.plans["BTC"].__dict__
    assert again.planner.decide("BTC", again.plans["BTC"], again.fb, clock())[1] != "reentry-cooldown"
    assert not again.pair_risk.paused and not getattr(again, "load_error", False)


def test_a_turn_of_a_market_no_longer_traded_is_dropped_and_an_old_state_file_loads(tmp_path, hour_clock):
    clock = hour_clock
    cfg = gap_cfg(tmp_path, {"BTC": 1}, carry={"reentry_cooldown_h": 12.0})
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    t = clock() - 600.0
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, t)
    ctl.planner.turned = {"BTC": t}
    ctl.save_state()
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    d["turned"]["DOGE"] = t                                    # a market dropped from the config since
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    again, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert again.planner.turned == {"BTC": t}

    del d["turned"]                                            # a file written before the fix
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    old, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert old.planner.turned == {} and not old.pair_risk.paused and not getattr(old, "load_error", False)
    assert old.plans["BTC"].__dict__ == ctl.plans["BTC"].__dict__
    assert old.planner.decide("BTC", old.plans["BTC"], old.fb, clock()) == (0, "reentry-cooldown"), \
        "with no turn on record, the cooldown applies as it did before the fix"


def test_an_adopted_position_clears_a_pending_turn(tmp_path, hour_clock):
    clock = hour_clock
    ctl, _, _, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": 1}), carry=0.0)
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 60.0)
    ctl.planner.turned = {"BTC": clock() - 60.0}
    hold(tx_ex, hl_ex, "BTC", 0.002)                           # the rule wants long: adopted
    ctl.sync_plans_to_positions()
    assert ctl.plans["BTC"].dir == 1 and "BTC" not in ctl.planner.turned


# ---------------------------------------------------------------------------------------------- dust at a restart

@pytest.mark.parametrize("saved", [MarketPlan(-1, 1600.0, -0.02, 1.0), MarketPlan(0, 0.0, 0.0, 1.0), MarketPlan()])
def test_dust_under_the_venue_minimum_is_not_adopted(tmp_path, clock, monkeypatch, saved):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": DUST_SPEC})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl.plans["BTC"] = MarketPlan(saved.dir, saved.usd, saved.units, saved.changed_at)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.00015)            # $12: under min_base 0.0002
    ctl.sync_plans_to_positions()
    assert ctl.plans["BTC"].__dict__ == saved.__dict__
    if saved.units:
        assert ctl.goal_units("BTC") == pytest.approx(-0.02), "the dust rule nets it with the first entry"


def test_dust_under_the_venues_usd_minimum_is_not_adopted(tmp_path, clock, monkeypatch):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS,
                                                  "BTC": MarketSpec("BTC", 1, 1, 5, 0.00001, 10.0)})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0001)             # $8: over min_base, under the $10 min quote
    ctl.sync_plans_to_positions()
    assert ctl.plans["BTC"].dir == 0


@pytest.mark.parametrize("units", [0.0002, 0.0005])            # exactly the venue's minimum, and over it
def test_a_position_the_venue_would_trade_is_adopted(tmp_path, clock, monkeypatch, units):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": DUST_SPEC})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    held_by_hand(ctl, tx_ex, hl_ex, clock, units)
    ctl.sync_plans_to_positions()
    p = ctl.plans["BTC"]
    assert (p.dir, p.units, p.changed_at) == (1, pytest.approx(units), clock())


def test_without_a_mid_only_the_size_minimum_decides(tmp_path, clock, monkeypatch):
    """No price at the start: a real position is never skipped for want of one (only min_base can be checked)."""
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": DUST_SPEC})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl.tx.mid = lambda s: None
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.00015)
    ctl.sync_plans_to_positions()
    assert ctl.plans["BTC"].dir == 0
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.00015)            # 0.0003 now
    ctl.sync_plans_to_positions()
    assert ctl.plans["BTC"].dir == 1 and ctl.plans["BTC"].units == pytest.approx(0.0003)


# ---------------------------------------------------------------------------------------------- review C (hedge-4)
# The reviewer's own reproductions are test_reviewc_trim_minimum.py. These pin the neighbours: the floored checks
# must not let a cut that is really under one minimum order through, and "naked" is judged at the hedge's price.
from dn_fixtures import LIGHTER_SPECS                                # noqa: E402


async def test_reviewc_a_cut_under_one_minimum_order_is_still_not_sent(tmp_path, clock):
    """One TxFlow step (0.0001, $6) is under the hedge's 0.0002 minimum: flooring diff must not send it."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=LIGHTER_SPECS)
    txf.set("BTC", 60000.0, 60000.1)
    hlf.set("BTC", 60090.0, 60091.0)
    ctl._plan = lambda now: None
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0007, -0.0007)
    ctl.plans["BTC"] = MarketPlan(1, 0.0006 * 60000.0, 0.0007 - 0.0001, clock())
    sent = spy(ctl)
    await ctl._execute("BTC", clock())
    assert not [op for name, op in sent if name == ctl.tx.name and isinstance(op, Place)]


def test_reviewc_trim_left_counts_one_minimum_order_and_not_a_sub_step_rest(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=LIGHTER_SPECS)
    txf.set("BTC", 60000.0, 60000.1)
    hlf.set("BTC", 60090.0, 60091.0)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0007, -0.0007)
    ctl.plans["BTC"] = MarketPlan(1, 30.0, 0.0007 - 0.0002, clock())        # exactly one minimum order still to cut
    assert ctl._trim_left_usd("BTC") >= ctl._trim_min_usd("BTC")            # not done
    ctl.plans["BTC"] = MarketPlan(1, 40.0, 0.0007 - 0.00005, clock())       # half a step: no order can carry it
    assert ctl._trim_left_usd("BTC") == 0.0


def test_reviewc_a_trim_that_keeps_exactly_one_minimum_order_keeps_it(tmp_path, clock):
    """0.0004 trimmed: the cut is one minimum order and so is what is left, which stays (not closed)."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=LIGHTER_SPECS)
    txf.set("BTC", 60000.0, 60000.1)
    hlf.set("BTC", 60090.0, 60091.0)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0003, -0.0003)
    held_by_hand(ctl, tx_ex, hl_ex, clock, 0.0001, -0.0001)                 # 0.0004 as a float sum
    ctl.plans["BTC"] = MarketPlan(1, 24.0, tx_ex.pos_units("BTC"), clock() - 1e6)
    assert ctl._apply_trim(0.95, "review: delever x0.95", clock()) == 1
    assert ctl.plans["BTC"].units == pytest.approx(0.0002)


@pytest.mark.parametrize("tx_bid, net, naked", [
    (90000.0, 0.0009, False),   # 12% premium: 0.9 of a hedge step reads $81 at the primary mid, over the $80 line,
                                # but _hedge can never trade it: not naked (was naked, then a forced flatten)
    (72900.0, 0.00105, True),   # 9% discount: 1.05 steps, which _hedge trades, read $76.5 at the primary mid, under
                                # the line, so it never escalated: naked now
    (80000.0, 0.0009, False),   # no premium: unchanged either side of one step
    (80000.0, 0.0011, True),
])
async def test_reviewc_naked_is_judged_at_the_hedge_price(tmp_path, clock, tx_bid, net, naked):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    txf.set("BTC", tx_bid, tx_bid + 0.1)
    held_by_hand(ctl, tx_ex, hl_ex, clock, net)
    assert ctl.tol("BTC") == pytest.approx(0.001 * ctl.hl.mid("BTC"))      # one hedge step, at the hedge mid
    await ctl._legging_guard("BTC", clock())
    assert (ctl.naked_since["BTC"] is not None) == naked
