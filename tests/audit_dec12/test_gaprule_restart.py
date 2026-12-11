"""Audit 12 Dec, area gaprule: the hourly Hedge-boost rule (dn.boost.auto) across a restart.

Each test asserts the CORRECT behaviour and fails on the code as it stands (branch aud-dec12)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # tests/ (dn_fixtures, test_dn_gap)

from dn_fixtures import Clock, build_pair                            # noqa: E402
from test_dn_gap import HOUR0, H, feed, gap_cfg, hold, history       # noqa: E402

from lbot.strategies.delta_neutral import MarketPlan                 # noqa: E402

import pytest                                                        # noqa: E402


@pytest.fixture
def clock():
    return Clock(float(HOUR0) + 60.0)


def _turned_to_long(tmp_path, clock, **over):
    """A pair that started SHORT primary (config -1) and that the hourly rule has turned to LONG primary: a day of
    settled hours with the primary's funding lower than the hedge's."""
    cfg = gap_cfg(tmp_path, {"BTC": -1}, **over)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    feed(ctl, "BTC", history(HOUR0, [-0.0004] * 24))
    ctl._settle(clock())
    assert ctl.planner.boost["BTC"] == 1 and ctl.gap_hour["BTC"] == HOUR0      # the rule turned it, and saved it
    return cfg, ctl, tx_ex, hl_ex


def test_a_restart_in_the_middle_of_a_turn_does_not_readopt_the_old_direction(tmp_path, clock):
    """MED. A restart while the pair is turning round re-adopts the OLD direction and holds it for another
    min_hold_h, in the direction the hourly rule has just left.

    What is wrong: the rule turned BTC from SHORT to LONG primary; the planner exited the short (plan dir 0, past
    its min hold) and the remaining short is being closed by maker orders (in paper they wait in the real queue,
    which can take hours). If the bot restarts now (a crash, a lid close, a Windows restart),
    PairController.sync_plans_to_positions (lbot/strategies/delta_neutral.py:1032-1042) sees a primary position
    whose sign differs from the saved plan and adopts it as a fresh plan, MarketPlan(-1, ..., changed_at=now).
    Planner._decide_boost (delta_neutral.py:396-404) then answers (-1, "exit-min-hold") because the adopted plan is
    "younger" than min_hold_h, and goal_units returns the remnant's units: the bot stops closing the short.

    Why it matters: the old direction already served its min hold before the turn; the restart restarts that
    clock, so the pair sits min_hold_h (4 h) more in the direction the rule says is NOT boosted (wrong hours, and
    the funding gap paid instead of earned), and the turn's exit/entry cost is still paid afterwards. Paper runs
    restart by themselves (paper.resume exists because lid closes restarted week-long runs).

    Fix: in sync_plans_to_positions, when the held sign is one the fixed-direction / hourly rule no longer wants
    (planner.boost[s] != sgn(u)) keep the saved flat (or opposite) plan, or adopt it with a changed_at old enough
    that the min hold does not hold it (e.g. changed_at = now - min_hold_h), so the remnant keeps being closed."""
    cfg, ctl, tx_ex, hl_ex = _turned_to_long(tmp_path, clock)
    # the turn is under way: the short's exit was planned a minute ago, a part of the short is still open
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 60.0)
    hold(tx_ex, hl_ex, "BTC", -0.002)
    assert ctl.goal_units("BTC") == 0.0                    # the running bot keeps closing the old short
    ctl.save_state()

    again, _, _, tx2, hl2 = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx2, hl2, "BTC", -0.002)                          # the venues still hold the remnant
    again.sync_plans_to_positions()                        # dn_app does this at every start
    assert again.planner.boost["BTC"] == 1                 # the rule's direction came back from the state file
    d, why = again.planner.decide("BTC", again.plans["BTC"], again.fb, clock())
    assert d != -1, f"after a restart the pair holds the direction the rule left ({why}) for another min hold"
    assert again.goal_units("BTC") == 0.0, "after a restart the remnant of the old direction is no longer closed"


def test_a_restart_keeps_the_way_back_in_after_a_turn(tmp_path, clock):
    """LOW. Planner.turned (the exit made by a turn of the hourly rule, delta_neutral.py:351, 392-393, 505-507) is
    not saved, so after a restart the entry in the new direction waits for carry.reentry_cooldown_h.

    What is wrong: the docstring says the way back in after a turn "is the other half of that one decision, so it
    does not wait for carry.reentry_cooldown_h". Planner.turned lives only in memory; save_state/_load_state
    (delta_neutral.py:990-1008, 878-893) do not keep it. A restart between the turn's exit and its re-entry (the
    re-entry can be held back by carry-below-min or the rebalance minimum for a while) makes
    _decide_boost return (0, "reentry-cooldown").

    Why it matters: the pair stays flat for up to reentry_cooldown_h (1 h in the example config, 12 h by default)
    in hours the rule wants held: boosted hours lost, and the run behaves differently from one that did not
    restart.

    Fix: save Planner.turned with the state (sym -> the exit's changed_at) and restore it in _load_state."""
    cfg, ctl, tx_ex, hl_ex = _turned_to_long(tmp_path, clock, carry={"reentry_cooldown_h": 12.0})
    ctl.plans["BTC"] = MarketPlan(-1, 300.0, -0.00375, clock() - 10 * H)     # the short, past its min hold
    hold(tx_ex, hl_ex, "BTC", -0.00375)
    ctl._plan(clock())
    assert ctl.plans["BTC"].dir == 0                        # the turn's exit
    clock.advance(60.0)
    assert ctl.planner.decide("BTC", ctl.plans["BTC"], ctl.fb, clock()) == (1, "enter")   # running: straight back in
    ctl.save_state()

    again, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)  # restarted, the short already closed
    assert again.plans["BTC"].dir == 0 and again.planner.boost["BTC"] == 1
    assert again.planner.decide("BTC", again.plans["BTC"], again.fb, clock()) == (1, "enter")
