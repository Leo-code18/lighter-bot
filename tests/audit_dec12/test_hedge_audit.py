"""Audit dec12, area "hedge": the primary's entry/exit sizing and the hedge that follows it.

Each test asserts the CORRECT behaviour and fails on the code as audited (branch aud-dec12)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step)

from dn_fixtures import Clock, build_pair, sell_through, step     # noqa: E402
from test_dn_pair_step import COARSE, G, on_grid, one_market        # noqa: E402


@pytest.fixture
def clock():
    return Clock()


async def _enter_with_partial_fills(ctl, clock, txf, hlf, tx_ex, part, rounds=200):
    """Every resting entry bid is hit by a public sell of `part` BTC only (a partial fill, as real trades do)."""
    quiet = 0
    for _ in range(rounds):
        await step(ctl, clock, txf, hlf, n=2)
        o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open":
            sell_through(txf, "BTC", o.price - 1.0, size=part)
            quiet = 0
        else:
            quiet += 1
            if quiet >= 6 and tx_ex.pos_units("BTC"):
                break
    await step(ctl, clock, txf, hlf, n=8)


async def test_hedge_1_a_partial_fill_at_the_end_of_an_entry_leaves_the_pair_off_grid_for_good(tmp_path, clock):
    """MED. A partial fill near the end of an entry leaves the primary OFF the pair grid, and nothing repairs it:
    the hedge stays a fraction short for as long as the position is held.

    What is wrong: grid_slice (delta_neutral.py:2408) only keeps a position on the pair grid while the plan still
    has more than one minimum order to go. _execute (delta_neutral.py:2450-2454 and 2461) refuses any primary order
    worth less than max(min_usd(primary), min_usd(hedge)), measured on the ORDER's size. Here (BTC, primary step
    0.0001, hedge step 0.001, hedge minimum ~$84) public sells of 0.0047 BTC partially fill the entry slices; the
    entry ends at 0.0347 BTC with 0.00092 BTC ($74) of plan left, which is under the $84 minimum, so no more orders
    go out. _hedge (delta_neutral.py:2601) floors the hedge to its own step: 0.034. The 0.0007 BTC ($56) left over
    is below tol() (the hedge minimum), so the legging guard ignores it too. The top-up that would fix it, 0.0003
    BTC on the primary, makes the NET a full hedge step (0.001 BTC), a size the hedge leg can trade; but it is
    refused because the hedge-minimum check is applied to the primary order instead of to the net it leaves.

    Why it matters: Lighter's rule gives the full boost only to a hedge "the same or larger" than the position.
    This pair is under-hedged for every boosted hour of the hold (and carries ~$56 of naked delta per market). The
    grid sizing of 11 Dec (test_dn_pair_step.py) was added exactly to stop this, but only covers fills that land
    whole. Partial fills are the common case for resting maker entries (paper fills them from real trade sizes).
    XRP (0.01 vs 1), NVDA, AAPL, HYPE ... on the running pair bots have this grid mismatch.

    Fix: at the end of an entry (or exit), when the primary is off the pair grid, send the top-up to the next grid
    step (inside entry_room) even when it is below the hedge's minimum, as long as the NET it leaves is hedgeable
    (or let _hedge round its size UP to its step when the net is off its grid: a hedge "the same or larger")."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    await _enter_with_partial_fills(ctl, clock, txf, hlf, tx_ex, part=0.0047)
    held, hedge = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert held > 0
    assert on_grid(held) or abs(hedge) >= held - 1e-9, (
        f"primary {held:.6f} BTC (off the {G} grid), hedge {hedge:.6f}: under-hedged by "
        f"{held - abs(hedge):.6f} BTC (${ctl.naked_usd('BTC'):.0f}) with nothing left to repair it")


async def _drive(ctl, clock, txf, hlf, tx_ex, part, rounds=300):
    """Hit every resting primary order with a public trade of `part` BTC (partial fills) until none is sent."""
    from dn_fixtures import buy_through
    quiet = 0
    for _ in range(rounds):
        await step(ctl, clock, txf, hlf, n=2)
        o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open":
            if o.is_ask:
                buy_through(txf, "BTC", o.price + 1.0, size=part)
            else:
                sell_through(txf, "BTC", o.price - 1.0, size=part)
            quiet = 0
        else:
            quiet += 1
            if quiet >= 10:
                break
    await step(ctl, clock, txf, hlf, n=8)


async def _entered(tmp_path, clock):
    from test_dn_pair_step import enter
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    await enter(ctl, clock, txf, hlf, tx_ex)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.035) and hl_ex.pos_units("BTC") == pytest.approx(-0.035)
    return ctl, txf, hlf, tx_ex, hl_ex


async def test_hedge_2_a_direction_flip_sticks_on_a_dust_remainder_and_never_enters_the_new_side(tmp_path, clock):
    """HIGH. When the exit of the old direction is partially filled down to a remainder worth less than the
    minimum order, the flip stops there for good: the market keeps a dust position in the OLD direction and never
    enters the new one.

    What is wrong: goal_units (delta_neutral.py:2362-2370) returns 0 ("close first") for as long as ANY units of the
    old sign are held. _execute (delta_neutral.py:2450-2454) then refuses to close the remainder because it is worth
    less than max(min_usd(primary), min_usd(hedge)) (~$84 here). Nothing else closes it: the legging guard ignores a
    net below tol(), and _unwind only acts for the guards. Here the long 0.035 BTC is exited by public buys of
    0.0013 BTC each (partial fills); the exit stops at +0.0005 BTC ($40) with the hedge flat, goal 0, forever.

    Why it matters: with dn.boost.auto the bot flips each market whenever the gap count turns. One flip whose last
    exit slice is partially filled (the normal case for a resting maker exit) disables that market for the rest of
    the run: no boosted hours, a dust position counted as held in the wrong direction (on_hour: held when >= $1),
    and ~$40 naked. After a restart sync_plans_to_positions (line 1032) adopts the dust direction as the plan.

    Fix: in goal_units treat a primary position worth less than venue_min_usd/min_usd as flat (enter the new
    direction, letting the first entry slice net the dust), or let the final reduce-only order close the whole
    remainder even below the padded minimum (and size reduce slices so they never leave a remainder below it)."""
    from lbot.strategies.delta_neutral import MarketPlan
    ctl, txf, hlf, tx_ex, hl_ex = await _entered(tmp_path, clock)
    p = ctl.plans["BTC"]
    ctl._plan = lambda now: None                     # hold the flipped plan in place (the planner is not under test)
    ctl.plans["BTC"] = MarketPlan(-p.dir, p.usd, -p.units, clock() - 1e6)
    await _drive(ctl, clock, txf, hlf, tx_ex, part=0.0013)
    held = tx_ex.pos_units("BTC")
    assert held < 0, (f"the plan is short {-p.units:.4f} BTC but the primary still holds {held:+.6f} BTC of the old "
                      f"long (goal now {ctl.goal_units('BTC')}, hedge {hl_ex.pos_units('BTC'):+.6f}): the flip is stuck")


async def test_hedge_3_exit_all_leaves_both_legs_open_after_partial_fills(tmp_path, clock):
    """MED. exit_all ("console exit or loss halt") does not close the pair when the exit slices fill partially:
    it ends with a remainder on the primary below the minimum order and an unequal hedge, and stays there.

    What is wrong: the same rule as hedge_2: _execute (delta_neutral.py:2450-2454) never sends a primary order worth
    less than max(min_usd(primary), min_usd(hedge)), even the reduce-only order that would close the position;
    _hedge (2601-2602) floors to its own step and also refuses under its minimum. Exiting a 0.035 BTC pair with public
    buys of 0.0033 BTC ends at primary +0.0004 BTC and hedge -0.001 BTC: neither leg flat, legs unequal ($48 net).

    Why it matters: exit_all is the loss-halt / console "close everything" path; the operator reads it as flat.
    Margin stays tied up, funding keeps accruing on two open dust positions, and the pair is not delta neutral.

    Fix: allow the final reduce-only close of a whole remaining position on either leg below the padded minimum
    (down to the venue's own minimum, venue_min_usd), and size the last exit slices so they never leave a remainder
    under it."""
    ctl, txf, hlf, tx_ex, hl_ex = await _entered(tmp_path, clock)
    ctl.exit_all = True
    await _drive(ctl, clock, txf, hlf, tx_ex, part=0.0033)
    tx_u, hl_u = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert abs(tx_u) < 1e-9 and abs(hl_u) < 1e-9, (
        f"exit_all ended at primary {tx_u:+.6f} BTC, hedge {hl_u:+.6f} BTC (net ${ctl.naked_usd('BTC'):.0f})")


@pytest.mark.xfail(strict=True, reason="open finding hedge-4: fixed separately")
async def test_hedge_4_a_net_of_one_hedge_step_is_naked_but_the_hedge_refuses_to_trade_it(tmp_path, clock):
    """MED. A net between 1.05 and 2 hedge steps is above tol() (so the legging guard calls it naked) but _hedge
    refuses to trade it, so it always ends in a forced legging flatten (a taker unwind) instead of a hedge.

    What is wrong: _hedge (delta_neutral.py:2601-2602) floors the net to the hedge step and refuses the order when
    size x mid < min_usd(hl), and min_usd (line 1125-1130) pads the venue's min BASE size by 5% in dollars
    (1.05 x min_base x mid). When a market's min_base equals its step (Lighter Core: one step is the minimum; here
    BTC step = min_base = 0.001), an order of exactly min_base units, which the venue accepts, is "too small" for
    the bot. tol() (line 1137) uses the same padded minimum, so a net of 0.0015 BTC ($120 > tol $84) is naked, the
    hedge would be 0.001 BTC ($80 < $84): refused on every tick. After legging.max_s the guard fires "naked too
    long" and unwinds with an IOC (seen in this audit's exit simulations: "LEGGING: BTC naked -0.001500 units").

    Why it matters: every such residual costs a taker unwind, a forced_flattens count, a legging cooldown (entries
    cancelled) and its spread, where a hedge of one step (or two, rounding up) would have closed it. Units-based
    minimums should not be padded: the 5% only protects a USD minimum against the price moving.

    Fix: compare the hedge size with the venue's min_base in UNITS (size >= min_base) and pad only the USD min
    quote; or let _hedge round up to the next step when the floored size is under the minimum and the net is
    above tol (the result stays within one step of neutral)."""
    from lbot.orders import Fill
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    ctl.exit_all = False
    t = clock()
    tx_ex.book.apply(Fill("BTC", False, 80000.0, 0.0335, t, 1))
    hl_ex.book.apply(Fill("BTC", True, 80090.0, 0.032, t, 2))
    net_usd = ctl.naked_usd("BTC")
    assert net_usd > ctl.tol("BTC"), "setup: the net is above the naked tolerance"
    for _ in range(6):                                   # 3 s: well inside legging.max_s (10 s)
        clock.advance(0.5)
        txf.touch()
        hlf.touch()
        await ctl._hedge("BTC", clock())
    assert ctl.hedge_cid["BTC"] is not None, (
        f"net {tx_ex.pos_units('BTC') + hl_ex.pos_units('BTC'):+.4f} BTC (${net_usd:.0f} > tol ${ctl.tol('BTC'):.0f}) "
        f"is naked, yet _hedge sent no hedge: one step (0.001 BTC, the venue's min_base) is below the padded "
        f"min_usd ${ctl.min_usd(ctl.hl, 'BTC'):.2f}")
