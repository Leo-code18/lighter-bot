"""risk-5 fix (13 Dec audit): the MoveTracker's last hour is saved with the state and restored; minutes older than an
hour at the restart's clock (or from its future) are dropped; restored minutes count toward the warm-up; a state file
without the key loads with an empty tracker, as before. Paper exchanges and a fake clock only."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402

H = 3600.0


def _swing(ctl, clock, minutes=20):
    for i in range(minutes):
        ctl.moves.observe("BTC", 80000.0 + (1600.0 if i % 2 else -1600.0))
        clock.advance(60)


def test_restored_minutes_count_toward_the_warm_up(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    _swing(ctl, clock)
    t = ctl.threshold_pct("BTC")
    ctl.save_state()
    clock.advance(90)
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert again.moves.warm_min("BTC") >= 20.0
    assert again.threshold_pct("BTC") == pytest.approx(t)            # at once, not default_move_pct for 15 min


def test_an_hours_old_file_sets_nothing_and_an_old_file_without_the_key_loads(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    _swing(ctl, clock)
    ctl.save_state()
    clock.advance(2 * H)                                              # down two hours
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert "BTC" not in again.moves.bars and again.moves.warm_min("BTC") == 0.0
    path = Path(cfg["_root"]) / "state" / "dn.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    d.pop("moves")                                                    # a file written before this fix
    path.write_text(json.dumps(d), encoding="utf-8")
    old, *_ = build_pair(tmp_path, clock, cfg)
    assert not old.moves.bars and not old.load_error and old.pair_risk.paused is None


def test_a_clock_stepped_back_keeps_no_minute_from_the_future(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    _swing(ctl, clock)
    ctl.save_state()
    clock.advance(-15 * 60)                                           # the clock steps back 15 minutes
    again, *_ = build_pair(tmp_path, clock, cfg)
    now_m = int(clock() // 60)
    assert all(m <= now_m for m, _, _ in again.moves.bars["BTC"])
    assert len(again.moves.bars["BTC"]) == 6                          # minutes 0..5 of the swing, not 6..19
