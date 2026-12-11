"""Audit combo (12 Dec, second pass): an urgent deleverage cuts the primary to |position| x r with a reduce-only IOC
(_delever_guard -> _unwind(tx, s, u - goal)) and leaves it off the pair grid for good.

_apply_trim writes the plan as |TxFlow position| x r, not a whole number of pair steps. The maker trim goes through
_execute, whose grid_slice lands on the pair step at or below the plan; the urgent trim does not: _unwind sends
exactly u - goal (floored to the PRIMARY's step). On a market whose hedge step is coarser than the primary's (BTC
here: 0.001 on the hedge, 0.0001 on the primary; XRP, NVDA, HYPE... on Lighter Core vs Robinhood Chain) the primary
is left between two pair steps. The hedge floors the net to its own step, so it ends a fraction LARGER than the
primary, and _execute never trades again: the plan equals the position (diff 0)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, step                     # noqa: E402
from test_dn_pair_step import COARSE, on_grid, one_market           # noqa: E402
from test_dn_gap import hold                                        # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, MarketPlan     # noqa: E402


async def ticks(ctl, clock, txf, hlf, n):
    for i in range(n):
        if i % 20 == 0:
            ctl.fb.update(TX, "BTC", -0.001)
            ctl.fb.update(HEDGE, "BTC", 0.001)
        await step(ctl, clock, txf, hlf)


async def test_an_urgent_deleverage_leaves_both_legs_on_the_pair_grid(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.037)                       # long 0.037, hedged: both on the 0.001 pair grid
    ctl.plans["BTC"] = MarketPlan(1, 2960.0, 0.037, clock() - 1e6)
    t = ctl.threshold_pct("BTC")
    hl_ex.liq_distance_pct = lambda s: 0.3 * t if s == "BTC" and hl_ex.pos_units(s) else None   # urgent at once
    for _ in range(80):
        await ticks(ctl, clock, txf, hlf, 1)
        if tx_ex.pos_units("BTC") < 0.037 - 1e-9:
            break
    assert tx_ex.pos_units("BTC") < 0.037 - 1e-9, "setup: the urgent deleverage cut the primary"
    hl_ex.liq_distance_pct = lambda s: None                # the danger is over
    await ticks(ctl, clock, txf, hlf, 200)
    tx_u, hl_u = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert tx_u > 0
    assert on_grid(tx_u), (f"the primary is left at {tx_u:.4f} (plan {ctl.plans['BTC'].units:.4f}), between two "
                           f"pair steps; the hedge is {hl_u:+.4f}")
    assert hl_u == pytest.approx(-tx_u, abs=1e-9)
