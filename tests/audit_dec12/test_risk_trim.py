"""Audit 12 Dec, area `risk`: the deleverage trim (PairController._apply_trim, lbot/strategies/delta_neutral.py).

Each test asserts the CORRECT behaviour and fails on the code as it stands.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))          # tests/ (dn_fixtures)

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402
from lbot.strategies import dn_config as dncfg                         # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                   # noqa: E402


def _pair(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, alloc={"mode": "equal", "max_weight": 1.0})
    cfg["markets"] = ["BTC"]
    dncfg.validate_dn(cfg)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    return ctl, clock, tx_ex


def _held(tx_ex, units):
    tx_ex.pos_units = lambda s: units if s == "BTC" else 0.0


def test_risk_1_a_deleverage_trim_must_not_resurrect_a_position_the_planner_is_exiting(tmp_path):
    """MED. _apply_trim (delta_neutral.py:2915-2932) sets every held market's plan to
    MarketPlan(p.dir or sgn(u), |u| x r, sgn(u) x |u| x r, now), built from the TxFlow POSITION and ignoring the
    plan it replaces. When the planner has already decided to EXIT the market (plan dir 0, units 0) and the maker
    exits are still working, a deleverage breach in that window turns the exit back into a held position of
    |u| x r in the old direction, with changed_at = now: the planner then sees a fresh hold and the min hold
    (turnover.min_hold_h, 4 h) keeps the position the bot had decided to close. Under the hourly boost rule
    the exit is usually a TURN, so the bot holds the non-boosted direction for 4 h more (no boost, possibly
    paying funding) and the new direction is entered 4 h late.
    The same happens mid-turn (plan already +1 for the new direction, TxFlow still short): the plan becomes
    dir +1 with NEGATIVE units, so the executor stops closing the short and keeps it while the plan says long.
    Why it matters: a guard meant to CUT risk keeps (and re-dates) risk the strategy was removing.
    Fix: a trim may only lower the existing target: keep = min(|u| x r, |p.units|) when sgn(p.units) == sgn(u),
    else 0, and keep p.dir / p.changed_at when the plan is already at or under the trimmed size."""
    ctl, clock, tx_ex = _pair(tmp_path)
    _held(tx_ex, -0.05)                                         # still short 0.05 BTC on the primary leg
    t0 = clock() - 600
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, t0)               # the planner decided to exit 10 min ago
    ctl._apply_trim(0.9, "delever x0.90: test", clock())
    p = ctl.plans["BTC"]
    assert p.units == 0.0 and p.dir == 0, (
        f"a deleverage trim re-opened an exiting market: plan is now dir {p.dir}, units {p.units}")

    # mid-turn: the plan already says LONG (new boosted direction) while the old short is being closed
    ctl.plans["BTC"] = MarketPlan(1, 1000.0, 0.01, t0)
    ctl._apply_trim(0.9, "delever x0.90: test", clock())
    p = ctl.plans["BTC"]
    assert p.units >= 0.0, (
        f"a deleverage trim during a turn made the plan dir {p.dir} with units {p.units}: the old (non-boosted) "
        f"short is kept while the plan says long")


def test_risk_2_a_deleverage_trim_must_not_raise_the_target_above_the_plan_it_replaces(tmp_path):
    """LOW. Same line (delta_neutral.py:2925-2931): keep = |u| x r is taken from the POSITION, so when the plan is
    already below the position (a "scaled to cap" cut whose maker exits have not filled yet, as on 11 Dec
    22:43-22:53 in the BTC and SOL+XRP paper runs) a deleverage trim with r above plan/position RAISES the target
    back up: the bot stops reducing earlier than the planner wanted and the min hold restarts (changed_at = now).
    The deeper-cut branch (2840) compares with the plan, but the first trim (2871) does not.
    Why it matters: a crash fires both the cap cut and the deleverage; the deleverage then undoes part of the cut
    and the pair stays above its cap until the next plan tick (or, inside the 5% band, for good).
    Fix: keep = min(|u| x r, |p.units|) for a plan on the same side as the position."""
    ctl, clock, tx_ex = _pair(tmp_path)
    _held(tx_ex, -0.05)
    t0 = clock() - 600
    ctl.plans["BTC"] = MarketPlan(-1, 1000.0, -0.025, t0)        # planner already cut to half the position
    ctl._apply_trim(0.9, "delever x0.90: test", clock())
    p = ctl.plans["BTC"]
    assert abs(p.units) <= 0.025 + 1e-12, (
        f"the deleverage trim raised the target from 0.025 to {abs(p.units):.4f} BTC")
