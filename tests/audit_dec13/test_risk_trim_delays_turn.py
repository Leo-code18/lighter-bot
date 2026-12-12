"""13 Dec audit, angle "risk": a deleverage trim re-dates the market's plan (_apply_trim writes MarketPlan(...,
changed_at=now)), and the fixed-direction rule lets a held direction turn only past the min hold counted from
changed_at (Planner._decide_boost: "exit-min-hold"). So a trim delays the next turn by up to turnover.min_hold_h
(4 h for the default "daily"): the pair keeps the direction the hourly gap rule has just left, on the side that pays.

The planner's own cut back to the cap keeps changed_at on purpose ("min hold keeps running", Planner.plan), and the
12 Dec gaprule-1 fix removed the same 4-hour delay after a restart; a risk trim is no decision about the direction
either. Real sequence: a deleverage trim (any distance under T) in the 4 hours before dn_gap's majority turns
(the stock run turned NVDA at 04:00 on 12 Dec; boost.auto turns are hourly decisions). Fake clock, paper exchanges."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                   # noqa: E402

H = 3600.0


def test_risk_a_deleverage_trim_holds_back_the_next_direction_turn_for_the_min_hold(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, alloc={"mode": "equal"}, boost={"directions": {"BTC": 1}})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    u, mid = 0.01, txf.books["BTC"].mid
    tx.restore({"capital": tx.capital, "pos": {"BTC": {"size": u, "avg_px": mid, "n_fills": 1}}})
    hl.restore({"capital": hl.capital, "pos": {"BTC": {"size": -u, "avg_px": hlf.books["BTC"].mid, "n_fills": 1}}})
    for s in ctl.markets:
        q = u if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if q else 0, q * mid, q, clock() - 10 * H)   # long held for 10 h
    hold_h = ctl.planner.turn["min_hold_h"]
    assert hold_h >= 1.0
    # control: with no trim, the turn the gap rule announces is taken at once (the long is past its min hold)
    ctl.planner.boost["BTC"] = -1
    assert ctl.planner.decide("BTC", ctl.plans["BTC"], ctl.fb, clock(), None, 0.0)[0] == 0
    ctl.planner.boost["BTC"] = 1
    # a deleverage trim to x0.5, then the gap rule turns BTC one minute later
    n = ctl._apply_trim(0.5, "delever x0.50: test", clock())
    assert n == 1 and abs(ctl.plans["BTC"].units) < u
    clock.advance(60)
    ctl.planner.boost["BTC"] = -1
    d, why = ctl.planner.decide("BTC", ctl.plans["BTC"], ctl.fb, clock(), None, 0.0)
    assert d == 0, (f"the gap rule turned BTC to short one minute after a deleverage trim, but the planner keeps the "
                    f"long ({why}) for another {hold_h:g} h: the trim re-dated a plan held for 10 h")
