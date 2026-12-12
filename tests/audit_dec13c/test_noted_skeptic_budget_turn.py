"""13 Dec audit, round 3, skeptic of angle "noted", finding noted-6 (hold-only arriving inside a turn of the hourly rule).
This test PASSES now and must KEEP passing after the fix. docs/delta-neutral.md (Turning): "No turn while the weekly
cost budget is spent (hold-only): the position stays in the old direction". So the fix may keep what is still held of
the old side, but it must not open the NEW side through hold-only: once the old side is gone (nothing held behind the
plan), the way back in is a new entry and waits for the next epoch. Pure planner, no network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, make_cfg                                       # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, MarketPlan, Planner   # noqa: E402

MIDS = {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0}


def test_hold_only_never_opens_the_new_side_of_a_turn(tmp_path):
    cfg = make_cfg(tmp_path, profile="default", primary_env="rh", hedge_env="mainnet",
                   alloc={"mode": "equal", "max_weight": 1.0},
                   boost={"directions": {"BTC": -1}, "auto": {"window_h": 48, "lead": 6}},
                   funding={"settled": True})
    clock = Clock()
    fb = FundingBook(2.0, clock)
    for s in cfg["markets"]:
        fb.update(TX, s, 0.0)
        fb.update(HEDGE, s, 0.0)
    now = clock()
    t0 = now - 60.0                                            # the rule turned BTC -1 -> +1 a minute ago
    plans = {s: MarketPlan() for s in cfg["markets"]}
    plans["BTC"] = MarketPlan(0, 0.0, 0.0, t0)                 # the turn's exit plan; the old short is already gone
    pl = Planner(cfg)
    pl.turned["BTC"] = t0
    pl.boost["BTC"] = 1
    flat = {s: True for s in cfg["markets"]}                   # nothing held behind any plan
    out, reasons, _ = pl.plan(plans, fb, 900.0, now, now, MIDS, hold_only=True, flat=flat)
    assert out["BTC"].dir == 0, (
        f"hold-only (the weekly budget is spent) opened the new side of a turn whose old side was already closed: "
        f"{out['BTC']} ({reasons}); a new entry must wait for the next epoch")
