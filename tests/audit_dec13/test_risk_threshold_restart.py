"""13 Dec audit, angle "risk": T (the deleverage threshold, "T 2.6%" in the status line) is move_k x the market's
realised 1 h move (high - low of the primary's mid over the last 60 minutes). The MoveTracker that holds those
minutes is not part of the saved state, so a restart forgets the hour: T falls back to default_move_pct for
warm_min (15 min) and then reads the range of the minutes seen SINCE the restart as "the 1 h move", although the
hour it is meant to describe still contains the move before the restart.

Real sequence: the three paper runs were restarted seven times on the night of 12 Dec (75-90 s down each, mid-hour)
and every code update restarts them again. A restart in a volatile hour, followed by 15 calm minutes, cuts T to a
fraction of its value: the trim starts later and the entry floor (T x entry_headroom) admits entries closer to
liquidation than it did a minute before the restart. Paper exchanges and a fake clock only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402


def test_risk_a_restart_forgets_the_realised_move_of_the_hour_and_lowers_T(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    # 40 minutes in which BTC swings 4 % (78,400 .. 81,600), then 10 calm minutes at 80,000
    for i in range(40):
        ctl.moves.observe("BTC", 80000.0 + (1600.0 if i % 2 else -1600.0))
        clock.advance(60)
    for i in range(10):
        ctl.moves.observe("BTC", 80000.0)
        clock.advance(60)
    t_before = ctl.threshold_pct("BTC")
    assert t_before == pytest.approx(12.0, rel=0.01)                 # 3 x 4 %
    ctl.save_state()
    # restart: a new controller on the same state file, 90 s later; the market stays calm for 16 minutes
    clock.advance(90)
    ctl2, txf, hlf, *_ = build_pair(tmp_path, clock, cfg)
    for i in range(16):
        ctl2.moves.observe("BTC", 80000.0 + (8.0 if i % 2 else 0.0))
        clock.advance(60)
    t_after = ctl2.threshold_pct("BTC")
    # 27.5 minutes after the swing ended the last 60 minutes still hold its 4 % range
    assert t_after >= 0.9 * t_before, (
        f"T was {t_before:.1f}% before the restart; 17.5 minutes later, with the 4% swing still inside the last hour, "
        f"it reads {t_after:.1f}% (the range of the 16 minutes seen since the restart)")
