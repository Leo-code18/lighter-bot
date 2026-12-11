"""Audit combo (12 Dec, second pass): a reduction toward a plan that is not on the pair grid, partly filled, is
cancelled and never finished: the primary stays off the pair grid for good.

grid_slice sizes a reduction so it lands on the pair step AT OR BELOW its target (up to one pair step more than
asked). Once a partial fill leaves less than the minimum order between the position and the target, _execute's
"small" branch keeps a resting order only while `o.size <= abs(diff) + sp.step / 2` (the PRIMARY's step). The
remainder of a grid reduction is by design up to one PAIR step larger than abs(diff), so it is cancelled; no new
order follows (a reduction toward a non-zero goal on the same side has neither the whole-close nor the top-up
branch). The primary is left between two pair steps, a size the hedge leg cannot match.

Plans off the pair grid are the normal case: every plan is dollars / mid, and _apply_trim writes |pos| x r."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, buy_through, step       # noqa: E402
from test_dn_pair_step import COARSE, on_grid, one_market           # noqa: E402
from test_dn_gap import hold                                        # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, MarketPlan     # noqa: E402


def resting(ctl, ex):
    o = ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
    return o if o is not None and o.status == "open" else None


async def ticks(ctl, clock, txf, hlf, n):
    for i in range(n):
        if i % 20 == 0:                                   # keep the funding fresh (entry gate "funding-stale")
            ctl.fb.update(TX, "BTC", -0.001)
            ctl.fb.update(HEDGE, "BTC", 0.001)
        await step(ctl, clock, txf, hlf)


async def test_a_partly_filled_grid_reduction_is_finished_on_the_pair_grid(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.012)                       # long 0.012, hedged: both on the 0.001 pair grid
    ctl.plans["BTC"] = MarketPlan(1, 500.0, 0.00625, clock() - 1e6)   # resized to $500: 0.00625, off the grid
    o = None
    for _ in range(40):
        await ticks(ctl, clock, txf, hlf, 1)
        o = resting(ctl, tx_ex)
        if o is not None:
            break
    assert o is not None and o.reduce_only and o.size == pytest.approx(0.006), "setup: a reduction to 0.006 rests"
    buy_through(txf, "BTC", o.price + 1.0, size=0.0055)    # a partial fill: 0.0005 of it still rests
    await ticks(ctl, clock, txf, hlf, 4)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0065)
    # from here every resting primary order is filled whole
    for _ in range(100):
        await ticks(ctl, clock, txf, hlf, 1)
        o = resting(ctl, tx_ex)
        if o is not None:
            buy_through(txf, "BTC", o.price + 1.0)
    await ticks(ctl, clock, txf, hlf, 10)
    tx_u, hl_u = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert on_grid(tx_u), f"the primary is left at {tx_u:.4f}, between two pair steps (hedge {hl_u:+.4f})"
    assert hl_u == pytest.approx(-tx_u, abs=1e-9), "the hedge cannot match the primary"
