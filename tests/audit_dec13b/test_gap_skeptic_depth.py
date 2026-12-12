"""Second reviewer of gap-1: the same sequence as test_gap_restart_depth, for several down times, with the depth the
code reads now and with the depth the finding proposes (owed + window_h). Expected: the current depth matches a
process that never stopped while down <= ~170 h and misses above it; the proposed depth matches at every down time
the 750 h read cap allows."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dn_fixtures import Clock, build_pair                            # noqa: E402
from test_dn_gap import HOUR0                                        # noqa: E402
from test_gap_restart_depth import H, _cfg, _rows                    # noqa: E402

from lbot.dn_app import DnApp                                        # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX                  # noqa: E402


def _run(tmp_path, down_h: int, fixed: bool) -> tuple[int, int]:
    t0 = HOUR0
    gaps = {t0 - k * H: 0.0004 for k in range(25, 31)}
    gaps[t0 + H] = 0.0004
    t1 = t0 + down_h * H
    span = range(t0 - 400 * H, t1 + H, H)
    tx, hl = _rows(gaps, span)
    cfg = _cfg(tmp_path / "a")
    ca = Clock(float(span[0]) + 60.0)
    a, *_ = build_pair(tmp_path / "a", ca, cfg, carry=0.0)
    for h in span:
        ca.t = float(h) + 60.0
        a.note_settled(TX, "BTC", {h: tx[h]})
        a.note_settled(HEDGE, "BTC", {h: hl[h]})
        a._settle(ca())
    cfg_b = _cfg(tmp_path / "b")
    cb = Clock(float(span[0]) + 60.0)
    b, *_ = build_pair(tmp_path / "b", cb, cfg_b, carry=0.0)
    for h in range(span[0], t0 + H, H):
        cb.t = float(h) + 60.0
        b.note_settled(TX, "BTC", {h: tx[h]})
        b.note_settled(HEDGE, "BTC", {h: hl[h]})
        b._settle(cb())
    b._funding_hour = t0 // H
    b.save_state()
    cb.t = float(t1) + 20.0
    again, *_ = build_pair(tmp_path / "b", cb, cfg_b, carry=0.0)
    if fixed:
        owed = t1 // H - again._funding_hour
        depth = min(750, max(48 + 168, owed + 48) + 2)
    else:
        depth = DnApp._settled_depth(types.SimpleNamespace(ctl=again, cfg=cfg_b), t1)
    since = t1 - depth * H
    got = [h for h in span if since <= h <= t1]
    again.note_settled(TX, "BTC", {h: tx[h] for h in got})
    again.note_settled(HEDGE, "BTC", {h: hl[h] for h in got})
    again._settle(cb())
    return a.planner.boost["BTC"], again.planner.boost["BTC"]


@pytest.mark.parametrize("down_h", [100, 170])
def test_current_depth_is_enough_up_to_about_170_hours(tmp_path, down_h):
    a, b = _run(tmp_path, down_h, fixed=False)
    assert a == b == -1


@pytest.mark.parametrize("down_h", [173, 200, 300])
def test_proposed_depth_matches_a_process_that_never_stopped(tmp_path, down_h):
    a, b = _run(tmp_path, down_h, fixed=True)
    assert a == b == -1
