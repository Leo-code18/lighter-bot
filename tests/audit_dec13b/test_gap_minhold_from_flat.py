"""Audit 13 Dec (b), angle gap: the min hold of the hourly Hedge-boost rule when nothing is held.

Each test asserts the CORRECT behaviour and fails on the code as it stands (branch aud6-dec13, c9979b1)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # tests/ (dn_fixtures, test_dn_gap)

from dn_fixtures import Clock, build_pair                            # noqa: E402
from test_dn_gap import HOUR0, H, feed, gap_cfg, history             # noqa: E402

from lbot.strategies.delta_neutral import MarketPlan                 # noqa: E402


def test_after_a_flatten_the_min_hold_does_not_reopen_the_direction_the_rule_left(tmp_path):
    """LOW. A pair that was flattened (console `flatten`/`exit`, the outage flatten) and is resumed within the min
    hold of its last entry, after the hourly rule turned meanwhile, OPENS the old direction again from flat, only to
    close it once the min hold has passed and then open the new one: a whole round trip, and the hours in between in
    the direction that is not boosted.

    What is wrong: Planner._decide_boost (lbot/strategies/delta_neutral.py:422-430) answers a turned direction with
    (cur.dir, "exit-min-hold") while the plan is younger than turn.min_hold_h, without looking at whether anything is
    held. The flatten left the plan as it was (plans are kept so that `resume` goes on), so goal_units returns the
    plan's units and the executor enters them. The min hold is there to stop a HELD position from being churned; with
    nothing held there is nothing to hold, and the rule's direction is the one docs/delta-neutral.md section 11 says
    the pair turns to.

    Sequence: BTC entered SHORT primary at 09:00 (the start of a run, or a turn's way back in); 10:00 a console
    `flatten` (or a venue unreachable long enough for the outage flatten) closes both legs; 11:00 the settled hour
    turns the rule to LONG primary; 11:30 `resume`: the bot sells BTC short on the primary again and holds it until
    13:00, then buys it back and goes long.

    Fix: in the turn branch of _decide_boost (or in plan()), a plan with no position behind it on the primary leg is
    left at once (no min hold to serve), e.g. by passing the held units to the planner, or by resetting the plan of
    a flattened market when the flatten ends."""
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": -1}, window_h=48, lead=6)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    # the short was planned (and entered) 1.5 h ago, then flattened: nothing is held on either leg now
    ctl.plans["BTC"] = MarketPlan(-1, 300.0, -0.00375, clock() - 1.5 * H)
    assert tx_ex.pos_units("BTC") == 0.0 and hl_ex.pos_units("BTC") == 0.0
    # the rule turns: 48 settled hours, the primary's funding the lower one in 8 of them
    feed(ctl, "BTC", history(HOUR0, [0.0] * 40 + [-0.0004] * 8))
    ctl._settle(clock())
    assert ctl.planner.boost["BTC"] == 1
    ctl._plan(clock())                                  # what `resume` leads to on the next tick
    assert ctl.plans["BTC"].dir != -1 and ctl.goal_units("BTC") >= 0.0, (
        f"nothing is held, the rule wants LONG primary, and the bot is about to open SHORT primary again "
        f"(plan {ctl.plans['BTC'].dir:+d}, goal {ctl.goal_units('BTC'):+.5f} units: {ctl.why.get('BTC')})")
