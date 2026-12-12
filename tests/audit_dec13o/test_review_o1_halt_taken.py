"""Review of 13 Dec, O1: a restored loss check must never make a halt that the process, left running, would not make.

While the pair is loss-halted, _loss_seen stays set (the loss is still there on every tick), so every save_state
writes it as a pending check. A process left running clears it at 00:00 UTC (_day: the day key no longer matches, and
clock-5 makes no carry while loss_halt is on), and the new day trades. A process that is down over 00:00 UTC reads it
back as a check from a day that has ended, turns it into a clock-5 carry and halts "the day before" a second time for
the loss that was already halted (and, here, already acknowledged with `resume`): paused, loss_flatten, exit_all.

Paper exchanges, fake clocks and tmp_path only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg             # noqa: E402

DAY = 86400.0


def midnight(clock):
    return (clock() // DAY + 1) * DAY


def test_review_a_loss_halt_already_taken_is_not_taken_again_after_a_restart_over_midnight(tmp_path):
    clock = Clock()
    clock.t = midnight(clock) - 30.0
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl._day(clock())                                            # the day starts at 2000
    ctl.tx.exchange.capital -= 15.0                              # a pair loss past the 10 USD limit
    clock.t += 1.0
    ctl._day(clock())
    clock.t += 21.0
    ctl._day(clock())                                            # confirmed: the day's loss halt
    assert ctl.pair_risk.loss_halt
    ctl.resume()                                                 # a human checked; the halt itself stays to 00:00 UTC
    clock.t += 1.0
    ctl._day(clock())
    assert not ctl.pair_risk.paused and not ctl.exit_all and not ctl.loss_flatten

    assert (ctl.save_state() or True) and ctl._loss_seen is not None   # as on disk when the process ends
    clock.t = midnight(clock) + 60.0
    # the same bot, down over 00:00 UTC (built first: it reads the file the process above left)
    ctl2, *_ = build_pair(tmp_path, clock, cfg)
    ctl2.tx.exchange.capital -= 15.0                             # the paper account holds the same loss
    # the process left running instead: the new day trades
    ctl._day(clock())
    assert not ctl.pair_risk.paused and not ctl.loss_flatten and not ctl.exit_all
    # restarted: must not halt again for the loss that was already halted
    ctl2._day(clock())
    assert not ctl2.pair_risk.paused, ctl2.pair_risk.paused
    assert not ctl2.loss_flatten and not ctl2.exit_all
