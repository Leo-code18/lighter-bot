"""Audit dec12, area `tools`: tools/dn_gap_backtest.py."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import dn_gap_backtest as bt  # noqa: E402


def test_evaluate_charges_a_turn_made_at_the_first_hour_of_the_test_window():
    """LOW. evaluate() slices gaps[-hours:] and dirs[-hours:] and hands the slices to dn_gap.score(), which only
    counts a change at index i > 0 of what it is given. A turn whose new direction is first held in the window's
    first hour (dirs[-hours] != dirs[-hours - 1]) is therefore never charged, although the window books that hour's
    carry in the NEW direction. The test window gets the benefit of the turn without its cost.

    Why it matters: the backtest's "turns", "cost" and "net" columns (and the docs/delta-neutral.md section 11
    tables built from them) undercount by up to one turn per market per window. Small (at most $0.70 per $1,000
    per window), but always in the rule's favour, and largest for fast rules (last sign: ~10 turns a week).

    Where: tools/dn_gap_backtest.py:193 (evaluate).
    Fix: score one extra hour of history and drop it, e.g. score gaps[-hours-1:] / dirs[-hours-1:] and subtract the
    first hour's counts and carry, or compute the boundary flip separately:
    `if len(dirs) > hours and dirs[-hours] != dirs[-hours - 1]: add one flip and its cost`.
    """
    gaps = [0.001] * 5 + [-0.001] * 5          # held short for 5 h, then long: the turn lands on hour 5
    dirs = [-1] * 5 + [1] * 5
    hours = 5                                  # the test window starts exactly at the turn
    r = bt.evaluate(gaps, dirs, hours, turn_bps=7.0)
    weeks = hours / 168.0
    assert abs(r["turns"] * weeks - 1.0) < 1e-9, f"the turn into the window's first hour was not counted: {r['turns'] * weeks}"
    assert abs(r["cost"] * weeks - 0.70) < 1e-9, f"its cost ($0.70 per $1,000) was not charged: {r['cost'] * weeks}"
