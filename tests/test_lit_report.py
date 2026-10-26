"""tools/lit_report.py: LPP share, spot holding and exposure, block interval, period split, counterparties."""
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import lit_report as lr  # noqa: E402


def snap(t, bids, asks, ours):
    return {"t": t, "kind": "lpp_snap", "sym": "LIT/USDC", "bids": bids, "asks": asks, "ours": ours}


def test_lpp_share_uses_our_order_as_the_touch_when_it_improves_it():
    s = snap(0, [[3.0, 100.0]], [[3.01, 100.0]], [[False, 3.005, 10.0]])      # our bid improves the touch
    out = lr.lpp_shares([s])
    k = 0.05
    ours = 3.005 * 10                                                        # at the touch: multiplier 1
    book = 3.0 * 100 * math.exp(-k * (3.005 - 3.0) / 3.005 * 1e4)            # the real bid is now behind us
    assert out["share"][k][0] == pytest.approx(ours / (ours + book))
    assert out["share"][k][1] == 0.0 and out["up_bid"] == 1.0 and out["up_ask"] == 0.0
    assert out["dist_med"] == 0.0


def test_lpp_share_averages_over_snapshots_with_zero_when_absent():
    a = snap(0, [[3.0, 10.0]], [[3.01, 10.0]], [[True, 3.01, 10.0]])
    b = snap(60, [[3.0, 10.0]], [[3.01, 10.0]], [])
    out = lr.lpp_shares([a, b])
    for k in lr.KS:
        assert out["share"][k][1] == pytest.approx(0.25)                       # 50% at one snapshot, 0 at the other
    assert out["up_ask"] == 0.5


def test_spot_holding_needs_the_most_negative_position_and_counts_long_exposure():
    ev = [snap(0, [[3.0, 1]], [[3.02, 1]], []),
          {"t": 1, "kind": "fill", "sym": "LIT/USDC", "pos": -40.0, "px": 3.0, "fair": 3.0},
          {"t": 2, "kind": "fill", "sym": "LIT/USDC", "pos": 25.0, "px": 3.0, "fair": 3.0},
          snap(9, [[3.3, 1]], [[3.32, 1]], [])]
    h = lr.spot_holding(ev)
    assert h["need_lit"] == 40.0 and h["p0"] == pytest.approx(3.01) and h["p1"] == pytest.approx(3.31)
    assert h["holding_pnl"] == pytest.approx(40 * 0.3)
    assert h["max_exposure_usd"] == pytest.approx(65 * 3.01)                  # holding 40 + long 25


def test_block_interval_and_period_split():
    st = [{"t": i * 600.0, "kind": "status", "pnl_net": float(i)} for i in range(13)]   # +$1 per 10 min = $144/day
    m, half, n = lr.pnl_blocks(st, block_s=1200.0)
    assert m == pytest.approx(144.0) and half == pytest.approx(0.0) and n == 6
    a, b = lr.pnl_by_period(st, split_h=1.0)
    assert a == pytest.approx(144.0) and b == pytest.approx(144.0)


def test_counterparty_concentration_from_logged_fills():
    ev = [{"t": 1, "kind": "fill", "sym": "X", "usd": 100.0, "cp": 7},
          {"t": 2, "kind": "fill", "sym": "X", "usd": 100.0, "cp": 8},
          {"t": 6, "kind": "markout", "sym": "X", "h": 5, "bps": 3.0},
          {"t": 7, "kind": "markout", "sym": "X", "h": 5, "bps": 1.0}]
    share, n = lr.counterparties(ev, top=1)
    assert share == pytest.approx(0.75) and n == 2
    assert lr.counterparties([{"t": 1, "kind": "fill", "sym": "X", "usd": 1.0}]) is None
