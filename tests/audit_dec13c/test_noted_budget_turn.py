"""13 Dec audit, round 3, angle "noted": the weekly cost budget (dn.budget.weekly_cost_usd) tripping in the middle of
a turn of the hourly rule. Planner._decide_boost says what it wants when the budget is already spent at the turn:
"leaving now would end the position, and its points, with no way back in. It stays, in the direction that is not
boosted" ('turn-waits-hold-only', tests/test_dn_gap.py::test_no_turn_while_no_entry_is_allowed). A turn is an exit
plan, then (about plan_every_s later) the way back in, then minutes of maker exits and entries. Hold-only arriving
inside that (the turn's own legging and taker hedges add to the week's cost, so a week near its budget trips exactly
then) is not covered: the exit goes on and the way back in is refused until the next Monday 00:00 UTC.

13 Dec audit 6, noted-6: rewritten at controller level, as the second reviewer asked. The auditor's planner-only test
also accepted the wrong fix (letting the way back in through hold-only, a new entry after the budget is spent, which
docs/delta-neutral.md forbids). The right fix keeps what is still HELD of the old side, which only the controller
knows (PairController._plan). Paper exchanges and fake feeds only, no network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                         # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                        # noqa: E402


def cfg_auto(tmp_path):
    return make_cfg(tmp_path, profile="default", primary_env="rh", hedge_env="mainnet",
                    alloc={"mode": "equal", "max_weight": 1.0},
                    boost={"directions": {"BTC": -1}, "auto": {"window_h": 48, "lead": 6}},
                    funding={"settled": True})


def hold(tx_ex, hl_ex, sym, units, px=80000.0):
    for ex, u in ((tx_ex, units), (hl_ex, -units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def test_hold_only_inside_a_turn_leaves_the_pair_flat_for_the_rest_of_the_week(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg_auto(tmp_path))
    hold(tx, hl, "BTC", -0.006)                                 # the old short, still held on the primary (exiting)
    t0 = clock() - 60.0                                         # a minute ago the rule turned BTC: -1 -> +1
    ctl.planner.boost["BTC"] = 1
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, t0)              # the turn's exit plan (Planner.plan, why 'exit')
    ctl.planner.turned["BTC"] = t0                              # ... marked as a turn: the way back in skips the cooldown
    ctl._set_hold_only("weekly net cost $2.51 > budget $2.50", clock() + 3 * 86400)   # the budget trips now
    ctl._plan(clock())
    p = ctl.plans["BTC"]
    assert p.dir != 0, (
        f"hold-only started inside a turn (exit plan made, the old short still held and exiting): the plan stays flat "
        f"until the next epoch ({p}). Holding (either side) earns the week's base points; flat earns none. A turn that "
        f"meets an already spent budget keeps the old side instead ('turn-waits-hold-only')")
    assert p.dir == -1 and p.units == pytest.approx(-0.006), f"the old side, at what is held and never more: {p}"
