"""Reviewer D, 12 Dec audit 2 fixes: probes of the order-path and state/clock changes in delta_neutral.py.
A failing test here is evidence of a problem; a passing one is a case checked and found to hold."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/
sys.path.insert(0, str(Path(__file__).resolve().parent))          # this folder

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import LIGHTER_SPECS, Clock, build_pair, buy_through, tick_all   # noqa: E402
from test_dn_pair_step import COARSE, one_market                    # noqa: E402
from test_dn_gap import hold                                        # noqa: E402
from test_combo_offgrid import resting, ticks                       # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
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


def ops(ctl, sent, leg, kind):
    return [op for name, op in sent if name == leg.name and isinstance(op, kind)]


def held(ex, units, px):
    if units:
        ex.book.apply(Fill("BTC", units < 0, px, abs(units), 0.0, 901))


# ------------------------------------------------------------------------------------- clock-5: the carried halt

def _midnight(t):
    return float((int(t) // 86400 + 1) * 86400)


async def _loss_at(tmp_path, at):
    """A hedged pair (0.002 BTC) whose trusted equity drops 1.5x the daily limit 15 s before `at` and stays there."""
    clock = Clock(at - 20.0)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.002)
    ctl.plans["BTC"] = MarketPlan(1, 160.0, 0.002, clock() - 1e6)      # held as planned: no order of its own
    ctl.d["loss_confirm_s"] = 20.0
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    eq = [1000.0]
    ctl.trusted_equity = lambda: eq[0]
    await tick_all(ctl)
    eq[0] = 1000.0 - 1.5 * limit
    for t in range(int(at) - 15, int(at) + 31, 5):
        clock.t = float(t)
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
    for _ in range(30):                                   # 30 s more; nobody trades through a resting order
        clock.advance(1.0)
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
    return ctl, tx_ex, hl_ex


async def test_reviewd_clock5_control_a_same_day_loss_halt_flattens_the_pair(tmp_path):
    """Control (passes): risk.flatten_on_loss_halt is true by default, so a confirmed loss flattens both legs with
    reduce-only IOCs at once, and exit_all keeps the pair flat until `resume`."""
    noon = _midnight(dn_fixtures.Clock()()) + 12 * 3600
    ctl, tx_ex, hl_ex = await _loss_at(tmp_path, noon)
    assert ctl.pair_risk.loss_halt and ctl.exit_all
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12)
    assert hl_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12)


async def test_reviewd_clock5_a_loss_confirmed_over_midnight_is_flattened_like_a_same_day_halt(tmp_path):
    """The same loss, 15 s before 00:00 UTC. The fix confirms it 20 s later (good), but only sets exit_all: no
    pair_risk.loss_halt, so _trade's `flattening` stays False and the pair is exited with POST-ONLY maker orders
    that wait for a counterparty, instead of the taker flatten the same-day halt (and risk.flatten_on_loss_halt:
    true) does. 30 s after the halt nothing has been closed."""
    ctl, tx_ex, hl_ex = await _loss_at(tmp_path, _midnight(dn_fixtures.Clock()()))
    assert ctl.exit_all, "setup: the carried loss was confirmed"
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), (
        f"the carried loss halt left the primary at {tx_ex.pos_units('BTC'):+.4f} (exit_all only, maker exit), "
        "where a same-day halt flattens at once")


# --------------------------------------------------------------------------- exits-1: where min_quote binds

@pytest.mark.xfail(strict=False, reason=(
    "the probe's position is not a legal size: 0.000126 BTC on a spec with 5 size decimals (step 0.00001). _unwind "
    "floors it to 0.00012 = $9.60 at the limit, under the $10 min_quote, which the venue refuses; no correct fix can "
    "send it. The fault it points at (1% slack counted twice) is fixed and tested on a 6-decimal spec in "
    "test_review_fixes_neighbours.py::test_exits1_review_unwind_where_min_quote_binds"))
async def test_reviewd_exits1_unwind_sends_a_close_the_venue_takes_where_min_quote_binds(tmp_path):
    """Hedge spec with min_base 0.00001 and min_quote $10 (the binding minimum, as on Lighter's stock and XRP
    markets). A long worth $10.07 at the sell's own limit price is an order the venue takes ($10 minimum at that
    price). The old dust test (0.999 x the venue minimum) sent it; venue_takes adds 1% to min_quote for callers
    that value at the MID, but _unwind already passes the order's own price, so the slack is counted twice: the
    close is refused, and _flatten_step (dust filter at the mid, 0.999) calls _unwind in vain every tick."""
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path))
    ctl._plan = lambda now: None
    held(hl_ex, 0.000126, 80090.0)
    mid = ctl.hl.mid("BTC")
    assert 0.000126 * mid * (1 - 0.0014) >= 10.0, "setup: the venue takes this close at its own limit"
    sent = spy(ctl)
    await ctl._unwind(ctl.hl, "BTC", 0.000126, why="test")
    assert len(ops(ctl, sent, ctl.hl, Place)) == 1, "a close the venue takes was held back as dust"


# ------------------------------------------------------------------- exits-1/3: at the minimum, both sides

@pytest.mark.parametrize("pos, want", [
    (0.0002, 0.0002), (-0.0002, 0.0002),          # exactly min_base: closed whole, long and short
    (0.00021, 0.00021), (-0.00021, 0.00021),      # one step above
    (0.00019, None), (-0.00019, None),            # one step below: dust, nothing sent
])
async def test_reviewd_unwind_at_the_venue_minimum_on_both_sides(tmp_path, pos, want):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=LIGHTER_SPECS)
    ctl._plan = lambda now: None
    held(hl_ex, pos, 80090.0)
    sent = spy(ctl)
    await ctl._unwind(ctl.hl, "BTC", abs(pos), why="test")
    places = ops(ctl, sent, ctl.hl, Place)
    if want is None:
        assert not places
    else:
        assert len(places) == 1 and places[0].size == pytest.approx(want) and places[0].reduce_only
        assert places[0].is_ask == (pos > 0)


async def test_reviewd_unwind_a_cut_under_the_minimum_is_one_minimum_never_past_the_position(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=LIGHTER_SPECS)
    ctl._plan = lambda now: None
    held(hl_ex, -0.0005, 80090.0)
    sent = spy(ctl)
    await ctl._unwind(ctl.hl, "BTC", 0.00005, why="test")
    places = ops(ctl, sent, ctl.hl, Place)
    assert len(places) == 1 and places[0].size == pytest.approx(0.0002)


# ------------------------------------------------------------------------- combo-1: no churn over 200 ticks

async def test_reviewd_combo1_200_quiet_ticks_send_one_order(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.0065, hedge_units=-0.007)
    ctl.plans["BTC"] = MarketPlan(1, 500.0, 0.00625, clock() - 1e6)
    sent = spy(ctl)
    await ticks(ctl, clock, txf, hlf, 200)
    assert len(ops(ctl, sent, ctl.tx, Place)) == 1
    assert not ops(ctl, sent, ctl.tx, Cancel) and not ops(ctl, sent, ctl.tx, Modify)
    o = resting(ctl, tx_ex)
    buy_through(txf, "BTC", o.price + 1.0)
    await ticks(ctl, clock, txf, hlf, 200)
    assert len(ops(ctl, sent, ctl.tx, Place)) == 1
    assert tx_ex.pos_units("BTC") == pytest.approx(0.006) and hl_ex.pos_units("BTC") == pytest.approx(-0.006)


async def test_reviewd_combo1_a_short_off_the_grid_is_landed_on_it_too(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", -0.0065, hedge_units=0.007)
    ctl.plans["BTC"] = MarketPlan(-1, 500.0, -0.00625, clock() - 1e6)
    sent = spy(ctl)
    for _ in range(100):
        await ticks(ctl, clock, txf, hlf, 1)
        o = resting(ctl, tx_ex)
        if o is not None:
            from dn_fixtures import sell_through
            sell_through(txf, "BTC", o.price - 1.0)
    await ticks(ctl, clock, txf, hlf, 20)
    places = ops(ctl, sent, ctl.tx, Place)
    assert len(places) == 1 and places[0].reduce_only and not places[0].is_ask
    assert places[0].size == pytest.approx(0.0005)
    assert tx_ex.pos_units("BTC") == pytest.approx(-0.006) and hl_ex.pos_units("BTC") == pytest.approx(0.006)
