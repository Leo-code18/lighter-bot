"""12 Dec audit 3 (ops area): _trim_off_grid, the halted branch's new trim to the pair grid. Paper exchanges, fake
clocks and tmp_path only: nothing is started, nothing goes on the network."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec12d"))

from dn_fixtures import Clock, build_pair, buy_through, step     # noqa: E402
from lbot.dn_app import handle                                    # noqa: E402
from lbot.orders import Place                                     # noqa: E402
from test_console_cmds import hold, pin                           # noqa: E402
from test_dn_pair_step import COARSE, one_market                  # noqa: E402


async def _exit_partly_filled(tmp_path):
    """A long of 0.003 (pair step 0.001: the hedge's) being exited by a maker sell; 0.0006 of it fills. The hedge
    can only trade whole steps, so it stays at -0.003: OVER-hedged by 0.0006, which is under one hedge step."""
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg, hedge_specs=COARSE)
    hold(tx, hl, "BTC", 0.003)
    pin(ctl, 0.003)
    await step(ctl, clock, txf, hlf, n=2)
    pin(ctl, 0.0)                                               # exit
    await step(ctl, clock, txf, hlf, n=3)
    o = [o for o in tx.orders.values() if o.status == "open"]
    assert o and o[0].is_ask, [vars(x) for x in tx.orders.values()]
    buy_through(txf, "BTC", o[0].price + 1.0, size=0.0006)
    await step(ctl, clock, txf, hlf, n=2)
    assert tx.pos_units("BTC") == pytest.approx(0.0024) and hl.pos_units("BTC") == pytest.approx(-0.003)
    return clock, cfg, ctl, txf, hlf, tx, hl


def _sent(ctl):
    out = []
    real = ctl.send

    async def send(leg, ops, *a, **kw):
        out.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = send
    return out


async def test_ops_trim_with_the_hedge_venue_down_grows_the_naked_leg(tmp_path):
    """`kill` while the hedge venue is down, on an exit that filled part of a slice. Before the trim the pair is
    over-hedged by 0.0006 (under one hedge step, under tol). The trim sells 0.0004 more of the primary ALONE, so the
    hedge is then larger than the primary by a whole step (0.001, $80) and the hedge venue cannot follow: the code's
    own rule for the deleverage trim is "never trim one leg alone with a venue down" (audit 5, L1)."""
    clock, cfg, ctl, txf, hlf, tx, hl = await _exit_partly_filled(tmp_path)
    hlf.connected = False                                       # the hedge venue's data socket is down
    await step(ctl, clock, txf, hlf, n=2)
    assert not ctl.venue_up(ctl.hl)
    naked0 = abs(tx.pos_units("BTC") + hl.pos_units("BTC"))
    sent = _sent(ctl)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=20)
    trims = [op for leg, op in sent if leg == "txflow" and isinstance(op, Place) and op.tif == "ioc"]
    naked1 = abs(tx.pos_units("BTC") + hl.pos_units("BTC"))
    assert not ctl.venue_up(ctl.hl) and ctl.pair_risk.paused == "killed from console"
    assert naked1 <= naked0 + 1e-12, (
        f"with the hedge venue down the halted branch trimmed the primary alone: {[(o.size, o.why if hasattr(o, 'why') else '') for o in trims]}; "
        f"primary {tx.pos_units('BTC')}, hedge {hl.pos_units('BTC')}, naked {naked0} -> {naked1} units")


async def test_ops_trim_cuts_the_primary_under_a_hedge_that_already_covers_it(tmp_path):
    """The same exit, hedge venue up. The primary (0.0024) is already fully covered by the hedge (-0.003): nothing
    is underhedged, which is the only case the trim exists for (docstring: "the pair is underhedged for the whole
    pause"). The trim still sends a taker IOC on the primary during a `kill` ("positions and hedging stay"), which
    leaves the hedge a whole step LARGER than the primary and makes the hedge leg trade too."""
    clock, cfg, ctl, txf, hlf, tx, hl = await _exit_partly_filled(tmp_path)
    sent = _sent(ctl)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=4)
    trims = [op for leg, op in sent if leg == "txflow" and isinstance(op, Place) and op.tif == "ioc"]
    assert not trims, (f"the halted branch trimmed a primary the hedge already covered: IOC sizes "
                       f"{[o.size for o in trims]}; primary now {tx.pos_units('BTC')}, hedge {hl.pos_units('BTC')}")


async def test_ops_trim_that_cannot_fill_is_resent_all_through_the_pause(tmp_path):
    """An entry partly filled (primary 0.0013, hedge -0.001: the console-4 case), then `kill`, while the primary's
    book is wide (bid and ask 1.25% from the mid, past the unwind's slippage cap). The trim's IOC cannot fill, is
    gone after its latency, and _trim_off_grid sends the next one: during a `kill` ("cancel resting orders") the bot
    sends a taker order about every tick for the whole pause, each one a request of the primary's rate budget
    (Lighter: 60 a minute, shared with cancels). The trim has no back-off and no give-up."""
    from test_super_console_fixes import _partly_filled
    clock, cfg, ctl, txf, hlf, tx, hl = await _partly_filled(tmp_path)
    sent = _sent(ctl)
    txf.set("BTC", 79000.0, 81000.0)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=120)                      # one minute
    trims = [op for leg, op in sent if leg == "txflow" and isinstance(op, Place) and op.tif == "ioc"]
    assert tx.pos_units("BTC") == pytest.approx(0.0013)          # nothing could fill
    assert len(trims) <= 5, f"{len(trims)} trim IOCs in one minute of `kill`, none of them able to fill"
