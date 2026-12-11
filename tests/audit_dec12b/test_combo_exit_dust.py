"""Audit combo (12 Dec, second pass): on an exit, the reprice of a resting close whose remainder is under the venue's
own minimum cancels it, and nothing can place it again: the reprice itself turns a closable position into dust.

A partial fill leaves a reduce-only close with a remainder under the venue's min_base (Lighter-RH BTC: 0.0002, step
0.00001). _execute keeps that remainder while the touch stands still (12 Dec hot fix, hedge-1). When the touch
moves, the reprice block cancels it ("a modify could fill twice here": o.size + new > abs(diff) for any remainder
that is the whole diff), and the next tick's whole-position close needs venue_takes(), which a size under min_base
fails. On a turn goal_units' dust rule nets it later; on a plain exit (plan 0) or the console exit it stays for
good, though the resting order the venue had already taken would have closed it."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair, buy_through, step       # noqa: E402
from test_dn_pair_step import one_market                            # noqa: E402
from test_dn_gap import hold                                        # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, MarketPlan     # noqa: E402

RH_BTC = MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)                    # Lighter-RH: step 0.00001, min_base 0.0002
CORE = {**dn_fixtures.HL_SPECS, "BTC": MarketSpec("BTC", 0, 1, 4, 0.0001, 10.0)}


def resting(ctl, ex):
    o = ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
    return o if o is not None and o.status == "open" else None


async def ticks(ctl, clock, txf, hlf, n):
    for i in range(n):
        if i % 20 == 0:
            ctl.fb.update(TX, "BTC", -0.001)
            ctl.fb.update(HEDGE, "BTC", 0.001)
        await step(ctl, clock, txf, hlf)


@pytest.mark.parametrize("console", [False, True])
async def test_an_exit_remainder_under_the_venue_minimum_survives_a_reprice(tmp_path, monkeypatch, console):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": RH_BTC})
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=CORE)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", 0.002)
    ctl.plans["BTC"] = MarketPlan(1, 160.0, 0.002, clock() - 1e6)
    if console:
        ctl.exit_all = True                                # the console exit
    else:
        ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 1e6)       # a plain exit
    o = None
    for _ in range(40):
        await ticks(ctl, clock, txf, hlf, 1)
        o = resting(ctl, tx_ex)
        if o is not None:
            break
    assert o is not None and o.reduce_only and o.size == pytest.approx(0.002), "setup: the close rests"
    buy_through(txf, "BTC", o.price + 1.0, size=0.00187)  # a partial fill: 0.00013 (under min_base) still rests
    await ticks(ctl, clock, txf, hlf, 4)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.00013)
    assert resting(ctl, tx_ex) is not None, "setup: the remainder is kept while the touch stands still"
    # the touch moves on both venues (the basis stays): the remainder is repriced, or at least kept working
    txf.set("BTC", 79990.0, 79990.1)
    hlf.set("BTC", 80080.0, 80081.0)
    for _ in range(60):
        await ticks(ctl, clock, txf, hlf, 1)
        o = resting(ctl, tx_ex)
        if o is not None:
            buy_through(txf, "BTC", o.price + 1.0)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), \
        f"the exit left {tx_ex.pos_units('BTC'):.5f} BTC on the primary for good (no order can close it now)"
