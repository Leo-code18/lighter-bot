"""Review of 13 Dec, O1: a restored _loss_seen of a day that has ended becomes a clock-5 carry whose `until` is
seen + loss_confirm_s. The carry a process left running makes for the same loss has `until` = its first tick after
00:00 UTC + loss_confirm_s, which is later. Between the two, an untrusted-equity tick drops the restored carry, while
the running process keeps it and halts on the next trusted equity: the restart loses a halt (the item: a restored
value never makes the halt later).

Paper exchanges, fake clocks and tmp_path only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg             # noqa: E402

DAY = 86400.0


def midnight(t):
    return (t // DAY + 1) * DAY


def before_midnight(root: Path):
    """A pair whose day starts at 2000, 30 s before 00:00 UTC; a 15 USD loss (limit 10) seen at 23:59:50."""
    root.mkdir(parents=True, exist_ok=True)
    clock = Clock()
    m = midnight(clock())
    clock.t = m - 30.0
    cfg = make_cfg(root)
    ctl, *_ = build_pair(root, clock, cfg)
    ctl._day(clock())
    ctl.tx.exchange.capital -= 15.0
    clock.t = m - 10.0
    ctl._day(clock())
    assert ctl._loss_seen == m - 10.0
    return clock, cfg, ctl, m


def blip(ctl, clock, at):
    """One tick without a trusted equity (the hedge venue briefly down), then one with it."""
    clock.t = at
    ctl.hl.down_since = clock()
    ctl._day(clock())
    clock.t = at + 1.0
    ctl.hl.down_since = None
    ctl._day(clock())


def halted_for_the_day_before(ctl):
    return (ctl.pair_risk.paused or "").startswith("pair loss halt (the day before)") and ctl.loss_flatten


def test_review_left_running_the_carry_survives_a_blip_and_halts(tmp_path):
    clock, cfg, ctl, m = before_midnight(tmp_path / "a")
    clock.t = m + 2.0
    ctl._day(clock())                                            # clock-5 carry, until 00:00:22
    assert ctl._loss_carry is not None and not ctl.pair_risk.paused
    blip(ctl, clock, m + 11.0)
    assert halted_for_the_day_before(ctl)


def test_review_restarted_over_midnight_the_carry_survives_the_same_blip_and_halts(tmp_path):
    root = tmp_path / "b"
    clock, cfg, ctl, m = before_midnight(root)
    clock.t = m + 2.0                                            # down from 23:59:50 to 00:00:02
    ctl2, *_ = build_pair(root, clock, cfg)
    ctl2.tx.exchange.capital -= 15.0                             # the paper account holds the same loss
    ctl2._day(clock())
    assert ctl2._loss_carry is not None and not ctl2.pair_risk.paused
    blip(ctl2, clock, m + 11.0)
    assert halted_for_the_day_before(ctl2), (ctl2._loss_carry, ctl2.pair_risk.paused)
