"""13 Dec, second reviewer of the "risk" findings. risk-5 adds a side claim: "if the primary's prices stop for 60
minutes or more, range_pct returns None, which is read as 0 and gives T = min_pct instead of the default". This test
checks that claim against threshold_pct (delta_neutral.py: a None range while warm falls back to default_move_pct).
It is expected to PASS: the side claim is wrong; only a range of exactly 0 (flat prices) gives min_pct.
Paper exchanges and a fake clock only."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402


def test_skeptic_a_feed_silent_for_an_hour_gives_the_default_T_not_the_floor(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    dl = cfg["dn"]["deleverage"]
    ctl.moves.observe("BTC", 80000.0)
    clock.advance(61 * 60)                                            # warm (first price 61 min ago), no bar in window
    assert ctl.moves.warm_min("BTC") >= dl["warm_min"]
    assert ctl.moves.range_pct("BTC") is None
    assert ctl.threshold_pct("BTC") == pytest.approx(
        min(max(dl["move_k"] * dl["default_move_pct"], dl["min_pct"]), dl["max_pct"]))


def test_skeptic_only_flat_prices_give_the_floor(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    dl = cfg["dn"]["deleverage"]
    for _ in range(20):
        ctl.moves.observe("BTC", 80000.0)
        clock.advance(60)
    assert ctl.moves.range_pct("BTC") == 0.0
    assert ctl.threshold_pct("BTC") == pytest.approx(dl["min_pct"])
