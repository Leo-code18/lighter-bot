"""Audit 12 Dec (b), area "clock": UTC midnight and the daily loss limit; time the process slept through."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_gap)

from dn_fixtures import Clock, build_pair, tick_all                 # noqa: E402
from test_dn_gap import HOUR0, H, feed, gap_cfg, hold, records      # noqa: E402
from lbot.strategies.delta_neutral import epoch_start               # noqa: E402

MIDNIGHT = int(epoch_start(HOUR0) + 7 * 86400)    # a Monday 00:00 UTC, also a UTC midnight


async def test_clock_5_a_loss_past_the_limit_that_persists_over_midnight_still_halts(tmp_path):
    """The pair loses 1.5x the daily limit at 23:59:45 UTC and stays there. dn.loss_confirm_s (20 s) is meant to
    filter a mark glitch, not a real loss: by 00:00:05 the loss has held 20 s on trusted marks. HEAD's _day drops
    the pending confirmation as soon as the UTC day differs from pair_risk.day_key, and tick_day then starts the
    new day from the equity AFTER the loss: no halt, no exit_all, and the new day allows a full limit more (a
    laptop asleep over midnight drops a loss seen just before the lid closed the same way)."""
    clock = Clock(float(MIDNIGHT - 20))
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    ctl.d["loss_confirm_s"] = 20.0
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    eq = [1000.0]
    ctl.trusted_equity = lambda: eq[0]                                     # trusted marks throughout
    await tick_all(ctl)
    assert ctl.pair_risk.start_equity == 1000.0
    eq[0] = 1000.0 - 1.5 * limit                                           # a real loss at 23:59:45
    halted = False
    for t in range(MIDNIGHT - 15, MIDNIGHT + 31, 5):
        clock.t = float(t)
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
        halted |= bool(ctl.pair_risk.loss_halt) or ctl.exit_all
    assert halted, (f"no halt; the new day starts from {ctl.pair_risk.start_equity} (the equity after the loss), "
                    f"loss_seen={ctl._loss_seen}")


async def test_clock_5_control_the_same_loss_at_noon_halts(tmp_path):
    """Control for clock_5 (passes on HEAD): the same loss, the same ticks, twelve hours away from midnight."""
    clock = Clock(float(MIDNIGHT + 12 * 3600 - 20))
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    ctl.d["loss_confirm_s"] = 20.0
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    eq = [1000.0]
    ctl.trusted_equity = lambda: eq[0]
    await tick_all(ctl)
    eq[0] = 1000.0 - 1.5 * limit
    halted = False
    for t in range(MIDNIGHT + 12 * 3600 - 15, MIDNIGHT + 12 * 3600 + 31, 5):
        clock.t = float(t)
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
        halted |= bool(ctl.pair_risk.loss_halt) or ctl.exit_all
    assert halted


@pytest.mark.xfail(strict=False, reason="open: clock-6, not in this lane (judged not a fault)")
async def test_clock_6_hours_slept_through_are_in_the_ledger_hours_as_in_its_funding_and_boost_hours(tmp_path):
    """The paper pair holds through a 4-hour laptop sleep. The bot books funding for the four hours and scores
    four boosted hours ("a paper account's positions stood still meanwhile"), but _accrue caps the time step at
    60 s, so the same ledger's hours / hours_in_market / oi_usd_h (the open-interest points input) leave the four
    hours out: boosted_h 4 against hours_in_market of about a minute."""
    clock = Clock(float(HOUR0 + 60))
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    clock.advance(4 * H)                                                   # asleep from 00:01 to 04:01
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    hours = [HOUR0 + k * 3600 for k in (1, 2, 3, 4)]
    feed(ctl, "BTC", {h: (0.0010, 0.0004) for h in hours})
    clock.advance(5.0)
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    L = ctl.ledger
    assert L.boosted_h == 4 and len(records(ctl, "funding")) == 8          # four hours held, booked and scored
    assert L.hours_in_market >= 3.9, f"hours_in_market={L.hours_in_market:.4f} h for 4 hours held and booked"
