"""Audit dec13b, angle sim: the real pair replayed through 10 minutes of recorded public Lighter messages (BTC on
Robinhood Chain = primary, BTC on Core = hedge), see _sim_harness.py. Skipped when the recording is not on this
machine (LBOT_REC_DIR, else research/recordings/lighter-20261212).

sim-1 (LOW): the COLLATERAL-IMBALANCE alert is raised by a legging moment, not by collateral. A console `flatten` of
the full-size pair: the primary's reduce-only IOC fills first and the hedge follows half a second later. The main
tick in between reads the primary's free margin at 44% and the hedge's at 5% (both accounts hold the same collateral,
the legs only differ in size for that half second) and alerts "move about $65 from primary (rh) to hedge (mainnet)",
in the log (WARNING), the journal (collateral_alert) and `status`; it clears on the next tick. The same happens
whenever a primary fill large enough lands before its hedge: measured in the same replay, the FIRST $200 maker slice
of an ordinary exit from full size (a turn of the direction) put the primary at 31.6% free and the hedge at 5.2%:
"move about $40 from primary to hedge"; a full $200 entry slice completing the position does it the other way. The alert exists for slow drift between
the two accounts (one leg's P&L against the other's): one computed from the hedged size, or held while a leg is naked
or a hedge is in flight, would not fire here.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _sim_harness as H  # noqa: E402

pytestmark = pytest.mark.skipif(not H.have_rec(), reason=f"the recording is not in {H.REC} (set LBOT_REC_DIR)")


def _crash(down_s):
    def f(sim):
        sim.crash(down_s)
    return f


def test_sim_2_restart_forgets_the_basis_average(tmp_path):
    """sim-2 (LOW): the basis average (BasisEMA, tau 1 h) is not in the state file, so every restart starts it again
    from the first price it sees and holds every entry for entry.basis_warm_s (300 s) as "basis-cold". Replay: the
    pair is warm and entering (first order at 300.5 s); a crash at 320 s, back 5 s later from the saved state (the
    1 h moves, the plan and both paper accounts come back: risk-5 saved the moves for the same reason). The restarted
    controller has no basis average: no entry until 625 s (the recording ends at 600 s; the run without the crash
    reaches full size at 427 s), and when it warms, the band is centred on a 5-minute average seeded from the basis at
    the restart, not on the hour's (a restart during a basis excursion anchors the band on the excursion)."""
    sim = H.Sim(tmp_path)
    asyncio.run(sim.run([(320.0, _crash(5.0))], until=340.0))
    old = sim.dead["ctl"].basis
    new = sim.ctl.basis
    assert old.warm("BTC")                               # the dead process traded on a warm average
    assert sim.ctl.resumed                               # the run continued from the saved state
    assert new.warm("BTC"), "the restarted pair's basis average is cold: entries wait basis_warm_s again"
    assert abs(new.ema["BTC"] - old.ema["BTC"]) < 0.5


def _cons(line):
    async def f(sim):
        await sim.console(line)
    return f


def test_sim_1_collateral_alert_from_a_flatten_legging_moment(tmp_path):
    sim = H.Sim(tmp_path)
    seen = []

    def on_tick(s):
        c = s.ctl
        if c is not None and c.collateral is not None:
            seen.append((round(s.clock() - s.events[0][0], 2), s.tx.pos_units("BTC"), s.hl.pos_units("BTC"),
                         dict(c.collateral)))

    # the pair is full size (0.01493 BTC a leg) at 427.5 s into the recording; `flatten` at 427.0, `resume` later
    asyncio.run(sim.run([(427.0, _cons("flatten")), (480.0, _cons("resume"))], until=440.0, on_tick=on_tick))
    c = sim.ctl
    # the run itself is sound: no failed stage, the flatten took both legs to flat together
    assert not sim.fails
    assert abs(sim.tx.pos_units("BTC")) < 1e-9 and abs(sim.hl.pos_units("BTC")) < 1e-9
    assert sim.max_abs["tx"] == pytest.approx(0.01493) and sim.max_abs["hl"] == pytest.approx(0.01493)
    # the two accounts hold the same collateral all along (no transfer, P&L of cents): nothing to move
    assert abs(c.tx.equity() - c.hl.equity()) < 2.0
    alerts = [r for r in sim.journal_recs("collateral_alert")]
    assert not seen and not alerts, (
        f"a collateral alert was raised while only the legs' sizes differed for a moment: {seen[:2]} {alerts[:1]}")
