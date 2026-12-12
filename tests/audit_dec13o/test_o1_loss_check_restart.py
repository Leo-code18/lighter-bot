"""13 Dec, O1: the pending daily-loss check survives a restart.

_loss_seen (a pair loss past the limit, waiting dn.loss_confirm_s) and _loss_carry (clock-5: such a loss still
waiting at 00:00 UTC, judged against the old day's start) were not saved. On the same UTC day that cost nothing: the
first trusted equity after any restart is judged by pair_risk.tick_day at once (the day's start is loaded on that
tick, without the confirm wait). Over midnight the old day's loss was forgotten: the new day starts at the equity
then, so the loss that was past the old day's limit was never halted. Both are now saved and restored; the clock is
wall time (PairController.clock, time.time), so they are restored as saved. A restored value is judged on the first
trusted equity after the restart: still past the limit, it halts as early as it would have without the restart
(seen + loss_confirm_s, or at once when that is over); recovered, it is dropped. Never on its own.

Paper exchanges, fake clocks and tmp_path only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg             # noqa: E402

DAY = 86400.0


def midnight(clock):
    return (clock() // DAY + 1) * DAY


def lose(ctl, usd=15.0):
    """A pair loss of `usd` (the daily limit is 10): the primary paper account loses it."""
    ctl.tx.exchange.capital -= usd


def saved(tmp_path):
    return json.loads((tmp_path / "state" / "dn.json").read_text(encoding="utf-8"))


@pytest.fixture
def world(tmp_path):
    """A pair running from 30 s before 00:00 UTC; its day starts at the equity then (2000)."""
    clock = Clock()
    clock.t = midnight(clock) - 30.0
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl._day(clock())
    assert ctl.pair_risk.start_equity == pytest.approx(2000.0)
    return tmp_path, clock, cfg, ctl


def restart(tmp_path, clock, cfg, loss=15.0):
    """A new process on the same state folder; the paper accounts hold the same loss."""
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    lose(ctl, loss)
    return ctl


def halted_for_the_day_before(ctl):
    return (ctl.pair_risk.paused or "").startswith("pair loss halt (the day before)") and ctl.loss_flatten


# ------------------------------------------------------------------ what is saved


def test_a_pending_loss_is_saved_when_first_seen(world):
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t += 5.0
    ctl._day(clock())
    assert ctl._loss_seen == clock() and ctl.pair_risk.loss_halt is None
    d = saved(tmp_path)                                          # no save_state() call by the test
    assert d["loss_seen"] == [clock(), ctl.pair_risk.day_key, 2000.0]


def test_the_midnight_carry_is_saved_when_made(world):
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t = midnight(clock) - 10.0
    ctl._day(clock())
    seen = clock()
    clock.t += 12.0                                              # 00:00:02
    ctl._day(clock())
    assert ctl._loss_carry is not None
    assert saved(tmp_path)["loss_carry"] == [seen, 2000.0, clock() + 20.0]


# ------------------------------------------------------------------ restored over midnight


def test_a_carry_pending_at_the_restart_still_halts(world):
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t = midnight(clock) - 10.0
    ctl._day(clock())
    clock.t += 12.0
    ctl._day(clock())                                            # carry made, waiting
    assert ctl._loss_carry is not None and not ctl.pair_risk.paused
    clock.t += 20.0                                              # down 20 s over the end of the wait
    ctl2 = restart(tmp_path, clock, cfg)
    ctl2._day(clock())
    assert halted_for_the_day_before(ctl2) and ctl2.exit_all and ctl2._loss_carry is None


def test_a_loss_seen_before_midnight_and_a_restart_over_it_halts_at_seen_plus_confirm(world):
    """The process ends at 23:59:55 with the loss pending since 23:59:50 and is back at 00:00:02: the old day's
    loss is judged against the old day's start, and halts at 00:00:10 (seen + 20 s), as without the restart."""
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t = midnight(clock) - 10.0
    ctl._day(clock())
    seen = clock()
    clock.t = midnight(clock) + 2.0
    ctl2 = restart(tmp_path, clock, cfg)
    ctl2._day(clock())
    assert not ctl2.pair_risk.paused and ctl2._loss_carry is not None and ctl2._loss_carry[0] == seen
    clock.t = seen + 19.0
    ctl2._day(clock())
    assert not ctl2.pair_risk.paused
    clock.t = seen + 20.5
    ctl2._day(clock())
    assert halted_for_the_day_before(ctl2)


def test_a_stale_carry_waits_for_the_first_trusted_equity_then_halts_if_the_loss_is_there(world):
    """Back long after the wait was over, and the first ticks have no trusted equity (the hedge venue still
    down): the carry is neither dropped nor halted on its own; the first trusted equity shows the loss: halt."""
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t = midnight(clock) - 10.0
    ctl._day(clock())
    clock.t += 12.0
    ctl._day(clock())
    clock.t += 600.0
    ctl2 = restart(tmp_path, clock, cfg)
    ctl2.hl.down_since = clock()
    for _ in range(5):
        clock.t += 1.0
        ctl2._day(clock())
    assert ctl2._loss_carry is not None and not ctl2.pair_risk.paused
    ctl2.hl.down_since = None
    ctl2._day(clock())
    assert halted_for_the_day_before(ctl2)


def test_a_restored_carry_is_dropped_when_the_first_trusted_equity_has_recovered(world):
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t = midnight(clock) - 10.0
    ctl._day(clock())
    clock.t += 12.0
    ctl._day(clock())
    clock.t += 30.0
    ctl2 = restart(tmp_path, clock, cfg, loss=5.0)               # 1995 against the old day's 2000: inside the limit
    ctl2._day(clock())
    assert ctl2._loss_carry is None and not ctl2.pair_risk.paused and not ctl2.loss_flatten
    clock.t += 60.0
    ctl2._day(clock())
    assert not ctl2.pair_risk.paused


def test_a_restored_loss_seen_over_midnight_is_dropped_when_recovered(world):
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t = midnight(clock) - 10.0
    ctl._day(clock())
    clock.t = midnight(clock) + 30.0
    ctl2 = restart(tmp_path, clock, cfg, loss=0.0)
    ctl2._day(clock())
    assert ctl2._loss_carry is None and ctl2._loss_seen is None and not ctl2.pair_risk.paused


# ------------------------------------------------------------------ the same day (neighbours)


def test_same_day_restart_with_the_loss_still_there_halts_no_later_than_before(world):
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t += 5.0
    ctl._day(clock())
    clock.t += 3.0
    ctl2 = restart(tmp_path, clock, cfg)
    ctl2._day(clock())
    assert ctl2.pair_risk.loss_halt is not None                  # the first trusted equity, as before


def test_same_day_restart_with_the_loss_gone_forgets_it(world):
    tmp_path, clock, cfg, ctl = world
    lose(ctl)
    clock.t += 5.0
    ctl._day(clock())
    clock.t += 3.0
    ctl2 = restart(tmp_path, clock, cfg, loss=0.0)
    ctl2._day(clock())
    assert ctl2.pair_risk.loss_halt is None and ctl2._loss_seen is None and ctl2._loss_carry is None
    lose(ctl2)                                                   # a new loss starts a new wait
    clock.t += 1.0
    ctl2._day(clock())
    assert ctl2._loss_seen == clock() and ctl2.pair_risk.loss_halt is None


# ------------------------------------------------------------------ old and bad files


def test_a_state_file_without_the_keys_loads(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state" / "dn.json").write_text(json.dumps({"plans": {}, "exit_all": False}), encoding="utf-8")
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    assert not ctl.pair_risk.paused and ctl._loss_seen is None and ctl._loss_carry is None
    ctl._day(clock())
    assert not ctl.pair_risk.paused


@pytest.mark.parametrize("bad", [{"loss_seen": "x"}, {"loss_carry": [1, 2]}, {"loss_seen": [1.0, None, "y"]},
                                 {"loss_carry": ["a", 1, 2]}, {"loss_seen": [float("1e400"), "2027-01-15", 1.0]}])
def test_unreadable_saved_loss_values_are_dropped_not_a_paused_bot(tmp_path, bad):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state" / "dn.json").write_text(json.dumps({"plans": {}, **bad}), encoding="utf-8")
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl._day(clock())
    assert not ctl.pair_risk.paused and ctl._loss_carry is None and not ctl.load_error
