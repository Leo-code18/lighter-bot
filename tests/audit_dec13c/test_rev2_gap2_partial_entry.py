"""rev2 (13 Dec, review of 4ac595b), angle d: gap-2's "flat" rule at a turn of the hourly rule.

4ac595b leaves a turned direction at once when nothing is held behind the plan (flat), and keeps the min hold for "a
held position, or a partly filled entry". For a partly filled entry the min hold keeps the WHOLE plan: Planner.plan
answers "exit-min-hold" with the plan unchanged, goal_units returns its full units, and _execute goes on entering the
direction the rule has just left, up to the plan's size, only to close all of it once the min hold is over. That is the
round trip gap-2 removed from flat, now on the unfilled remainder (and that much more notional held in the hours the
rule counts as "wrong").

Sequence: a turn's way back in (or a run's first entry) starts a $300 SHORT primary entry; its slices fill slowly
(thin weekend book, basis-wait, the inventory cap at a moved price); one slice is in when the next settled hour turns
the rule to LONG primary, inside min_hold_h of the entry's start.

The second test is a pin, passing today: a position that is fully held keeps its min hold at a turn. No test failed when
_plan's dust test was replaced by True (every market without a working order read "flat"), which would turn held
positions at once.

Paper exchanges and a fake clock only."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # tests/ (dn_fixtures, test_dn_gap)

from dn_fixtures import Clock, build_pair                                     # noqa: E402
from test_dn_gap import HOUR0, H, feed, gap_cfg, history, hold                # noqa: E402

from lbot.strategies.delta_neutral import MarketPlan                          # noqa: E402


def _turned(tmp_path, held_units):
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": -1}, window_h=48, lead=6)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    ctl.plans["BTC"] = MarketPlan(-1, 300.0, -0.00375, clock() - 1.5 * H)    # the SHORT entry planned 1.5 h ago
    hold(tx_ex, hl_ex, "BTC", held_units)                                     # what of it is in, hedged
    feed(ctl, "BTC", history(HOUR0, [0.0] * 40 + [-0.0004] * 8))              # the rule turns to LONG primary
    ctl._settle(clock())
    assert ctl.planner.boost["BTC"] == 1
    ctl._plan(clock())
    return ctl, tx_ex


def test_rev2_a_turn_inside_the_min_hold_stops_a_partly_filled_entry_where_it_is(tmp_path):
    ctl, tx_ex = _turned(tmp_path, -0.001)                                    # one slice of 0.00375 is in ($80)
    held, goal = tx_ex.pos_units("BTC"), ctl.goal_units("BTC")
    assert ctl.plans["BTC"].dir == -1                                         # the min hold keeps what is held
    assert goal >= held - 1e-9, (
        f"the rule has turned to LONG primary, yet the plan still asks for {goal:+.5f} BTC SHORT with {held:+.5f} "
        f"held: the entry goes on in the direction the rule left ({abs(goal - held) * 80000:.0f} USD more), to be "
        f"closed again when the min hold ends ({ctl.why.get('BTC')})")


def test_rev2_pin_a_fully_held_position_keeps_its_min_hold_at_a_turn(tmp_path):
    ctl, tx_ex = _turned(tmp_path, -0.00375)
    assert ctl.plans["BTC"].dir == -1 and abs(ctl.goal_units("BTC") - tx_ex.pos_units("BTC")) < 1e-9, (
        "a held position turned inside its min hold: _plan read it as flat")
