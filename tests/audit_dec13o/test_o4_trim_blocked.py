"""13 Dec, O4: the halted branch's trim to the pair grid (console-4, _trim_off_grid) sends nothing under a rate halt
(the point of that halt is to send nothing) or while the primary venue or its book is down or stale (an order cannot
be judged there). It still runs under `kill` and the other pauses, never under STOP, and it runs as soon as the rate
halt or the outage ends while the pause is still on. Paper exchanges, fake clocks, tmp_path only."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec12d"))

from dn_fixtures import step                                     # noqa: E402
from lbot.dn_app import handle                                   # noqa: E402
from test_super_console_fixes import _partly_filled              # noqa: E402

RATE = "5 rate-limit answers in 10 min"


async def killed(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await _partly_filled(tmp_path)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    return clock, cfg, ctl, txf, hlf, tx, hl


async def test_no_trim_under_a_rate_halt_on_the_primary(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await killed(tmp_path)
    ctl.tx.risk.rate_halt = RATE
    n0 = tx.submitted
    await step(ctl, clock, txf, hlf, n=60)
    assert tx.submitted == n0                                    # not one order on the halted venue
    assert tx.pos_units("BTC") == pytest.approx(0.0013) and hl.pos_units("BTC") == pytest.approx(-0.001)


async def test_no_trim_under_a_pair_rate_halt(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await killed(tmp_path)
    ctl.pair_risk.rate_halt = RATE
    n0 = tx.submitted
    await step(ctl, clock, txf, hlf, n=60)
    assert tx.submitted == n0
    assert tx.pos_units("BTC") == pytest.approx(0.0013)


async def test_trim_runs_when_the_rate_halt_ends_while_the_kill_stays(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await killed(tmp_path)
    ctl.tx.risk.rate_halt = RATE
    await step(ctl, clock, txf, hlf, n=60)
    ctl.tx.risk.rate_halt = None
    await step(ctl, clock, txf, hlf, n=3)
    assert tx.pos_units("BTC") == pytest.approx(0.001) and hl.pos_units("BTC") == pytest.approx(-0.001)
    assert ctl.pair_risk.paused == "killed from console"


async def test_trim_runs_at_once_when_the_primary_is_back_while_the_kill_stays(tmp_path):
    """Down for 20 s: no trim, and no back-off piled up for it either (ops-3's wait is for IOCs that went out and
    did not fill): the first ticks after the venue is back send it."""
    clock, cfg, ctl, txf, hlf, tx, hl = await killed(tmp_path)
    txf.connected = False
    n0 = tx.submitted
    await step(ctl, clock, txf, hlf, n=40)
    assert not ctl.venue_up(ctl.tx) and tx.submitted == n0
    assert tx.pos_units("BTC") == pytest.approx(0.0013)
    txf.connected = True
    await step(ctl, clock, txf, hlf, n=3)
    assert ctl.venue_up(ctl.tx)
    assert tx.pos_units("BTC") == pytest.approx(0.001) and hl.pos_units("BTC") == pytest.approx(-0.001)


async def test_no_trim_on_a_stale_primary_book(tmp_path):
    """The venue is up but this market's primary book has not changed for longer than outage.book_stale_s: the
    trim waits for a fresh book, then runs."""
    clock, cfg, ctl, txf, hlf, tx, hl = await _partly_filled(tmp_path)
    stale = float(ctl.d["outage"]["book_stale_s"])
    txf.books["BTC"].updated = clock() - stale - 5.0
    await handle(SimpleNamespace(ctl=ctl), "kill")
    n0 = tx.submitted
    for _ in range(20):
        clock.advance(0.5)
        txf.last_msg = clock()                                   # the feed talks, the BTC book stands still
        hlf.touch()
        await ctl.safety_tick()
        await ctl.tick()
    assert ctl.venue_up(ctl.tx) and tx.submitted == n0
    assert tx.pos_units("BTC") == pytest.approx(0.0013)
    await step(ctl, clock, txf, hlf, n=3)                        # step() re-stamps the book
    assert tx.pos_units("BTC") == pytest.approx(0.001)


async def test_trim_still_runs_under_kill_alone(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await killed(tmp_path)
    await step(ctl, clock, txf, hlf, n=4)
    assert tx.pos_units("BTC") == pytest.approx(0.001) and hl.pos_units("BTC") == pytest.approx(-0.001)


async def test_never_under_stop_even_once_the_rate_halt_is_gone(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await killed(tmp_path)
    (Path(cfg["_root"]) / "STOP").write_text("")
    await step(ctl, clock, txf, hlf, n=40)
    assert tx.pos_units("BTC") == pytest.approx(0.0013)
