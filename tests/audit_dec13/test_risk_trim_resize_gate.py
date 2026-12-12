"""risk-6 fix (13 Dec audit): a deleverage trim keeps the plan's changed_at, so it no longer holds back the next
direction turn. What the re-date did on purpose stays: the planner does not size a trimmed market back up within
min_hold_h of the trim (trimmed_at, saved with the plan state). Paper exchanges and a fake clock only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402
from lbot.strategies import dn_config as dncfg                         # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                   # noqa: E402

H = 3600.0


def test_a_trimmed_plan_is_not_sized_back_up_within_the_min_hold_and_the_date_survives_a_restart(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, alloc={"mode": "equal", "max_weight": 1.0})
    cfg["markets"] = ["BTC"]
    dncfg.validate_dn(cfg)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    mid = txf.books["BTC"].mid
    tx.pos_units = lambda s: 0.01 if s == "BTC" else 0.0
    t0 = clock() - 10 * H
    ctl.plans["BTC"] = MarketPlan(1, 0.01 * mid, 0.01, t0)            # long held for 10 h
    assert ctl._apply_trim(0.5, "delever x0.50: test", clock()) == 1
    p = ctl.plans["BTC"]
    assert p.changed_at == t0 and p.units == pytest.approx(0.005)      # the min hold is not restarted
    hold_h = ctl.planner.turn["min_hold_h"]

    def resized(now, trimmed_at):
        new, _, _ = ctl.planner.plan(ctl.plans, ctl.fb, 3000.0, now, None, {"BTC": mid}, trimmed_at=trimmed_at)
        return new["BTC"].units > p.units + 1e-9

    assert resized(clock() + 60, {}), "control: with no trim date the planner sizes the market back up"
    assert not resized(clock() + 60, ctl.trimmed_at), "sized back up a minute after a deleverage trim"
    assert resized(clock() + hold_h * H + 60, ctl.trimmed_at), "still held back after the min hold"
    ctl.save_state()
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert again.trimmed_at == {"BTC": clock()}
    assert again.plans["BTC"].changed_at == t0
