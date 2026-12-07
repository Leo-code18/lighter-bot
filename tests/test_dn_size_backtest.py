"""tools/dn_size_backtest.py: the size rules, pinned to what the 72 h paper run of 3-6 Dec 2026 showed."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, MarketPlan, Planner
from dn_fixtures import Clock, make_cfg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import dn_size_backtest as sb  # noqa: E402

T0 = 20_790 * 86_400_000            # 00:00 UTC of a Thursday (day number mod 7 == 0)


def bars(prices):
    ts = [T0 + i * 60_000 for i in range(len(prices))]
    p = [float(x) for x in prices]
    return ts, p, p, p, p


def calm(n):
    return [1.5] * n                # T at its floor: the auto-deleverage rule stays out of the way


def test_flat_price_holds_the_starting_size():
    data = bars([50_000.0] * 4320)
    st = sb.simulate(data, calm(4320), 3.0, "never", -1)
    r = sb.fin(st)
    assert st["cut"] == st["regrow"] == st["delev"] == st["liq"] == 0
    assert abs(st["traded"] - 712.5) < 1e-6 and abs(st["cost"] - 712.5 * 3e-4) < 1e-9
    assert abs(r["end_pos"] - 712.5) < 1e-6
    assert 33.8 < r["minD"] < 33.95          # the run's ledger: worst_liq 33.88 % right after the entry


def test_first_cut_matches_the_paper_run():
    """Entered at 55,899 with 0.012746 units; the run's first cut left 0.01212 units at 54,883."""
    data = bars([55_899.0 - 10.0 * i for i in range(400)])
    trace: list = []
    sb.simulate(data, calm(400), 3.0, "never", -1, trace=trace)
    assert trace[0][1] == "grow" and abs(trace[0][2] - 712.5 / 55_899.0) < 1e-9
    _, kind, units, px, eq_short, eq_long, plan_usd = trace[1]
    assert kind == "cut" and 54_850.0 < px < 55_000.0
    assert abs(units - 0.01213) < 0.00003
    # the plan is 95% of 3x the poorer account (the trace shows equity after the cut's own cost, about a cent)
    assert abs(plan_usd - 0.95 * 3.0 * eq_long) < 0.05 and eq_short > 250.0 > eq_long


def test_a_daily_transfer_evens_the_accounts_and_the_position_grows_back():
    fall = [50_000.0 - 2_500.0 * i / 1439 for i in range(1440)]
    data = bars(fall + [47_500.0] * 1440)
    never = sb.simulate(data, calm(2880), 3.0, "never", -1)
    daily = sb.simulate(data, calm(2880), 3.0, "daily", -1)
    assert never["cut"] >= 2 and never["end_eq"][0] - never["end_eq"][1] > 50.0
    assert len(daily["moves"]) == 1 and daily["moves"][0] > 25.0
    assert abs(daily["end_eq"][0] - daily["end_eq"][1]) < 1e-6
    assert daily["regrow"] == 1
    assert daily["end_units"] > never["end_units"] * 1.1


def test_remark_prices_the_plan_at_the_current_price():
    data = bars([55_899.0 - 10.0 * i for i in range(1400)])
    bot = sb.simulate(data, calm(1400), 3.0, "never", -1)
    what_if = sb.simulate(data, calm(1400), 3.0, "never", -1, remark=True)
    assert what_if["cut"] < bot["cut"]
    assert what_if["end_units"] > bot["end_units"]
    # the bot's rule never lets the long leg's real leverage pass the cap in a fall; the what-if holds it there
    assert bot["end_units"] * bot["end_px"] / bot["end_eq"][1] < 3.0
    assert what_if["end_units"] * what_if["end_px"] / what_if["end_eq"][1] < 3.0 * 1.05 + 1e-6


def test_the_alert_habit_moves_money_only_after_the_delay():
    fall = [50_000.0 - 9_000.0 * i / 1439 for i in range(1440)]
    data = bars(fall + [41_000.0] * 1440)
    st = sb.simulate(data, calm(2880), 3.0, "alert:12", -1, remark=True)
    assert st["alert_bars"] >= 12 * 60 and len(st["moves"]) >= 1


# ------------------------------------------------------------------------------------------------ the bot's own planner

def planner_path(tmp_path, prices, lev: float, mark: bool):
    """The bot's Planner on the same bars under the backtest's fill model: one plan call per bar at its close,
    orders filled there at once for LEG_BPS. Returns (units, equity short, equity long, cuts, regrows)."""
    cfg = make_cfg(tmp_path, profile="default", leverage={"txflow": lev, "hedge": lev},
                   alloc={"mode": "equal", "max_weight": 1.0, "mark_to_market": mark},
                   boost={"directions": {"BTC": -1}})
    cfg["markets"] = ["BTC"]
    dncfg.validate_dn(cfg)
    pl = Planner(cfg)
    clock = Clock(T0 / 1000.0)
    fb = FundingBook(cfg["dn"]["carry"]["tau_h"], clock)
    fb.update(TX, "BTC", 0.0)                      # no funding either way: the given direction is free to hold
    fb.update(HEDGE, "BTC", 0.0)
    eq_s = eq_l = sb.C0
    plan, u, pm = MarketPlan(), 0.0, prices[0]
    last_reb = T0 / 1000.0                         # the backtest counts the first bar's open as the first plan call
    cuts = regrows = 0
    for i, px in enumerate(prices):
        now = clock.t = T0 / 1000.0 + 60.0 * (i + 1)
        eq_l, eq_s, pm = eq_l + u * (px - pm), eq_s - u * (px - pm), px
        total = max(0.0, min(dncfg.pair_notional(cfg), 0.95 * lev * eq_s, 0.95 * lev * eq_l))   # total_target_usd
        new, reasons, rebalanced = pl.plan({"BTC": plan}, fb, total, now, last_reb, {"BTC": px})
        plan = new["BTC"]
        cuts += any(r.startswith("scaled") for r in reasons)
        regrows += any(r.startswith("BTC:resize") for r in reasons)
        if rebalanced:
            last_reb = now
        cost = abs(abs(plan.units) - u) * px * sb.LEG_BPS / 1e4
        eq_s, eq_l, u = eq_s - cost / 2.0, eq_l - cost / 2.0, abs(plan.units)
    return u, eq_s, eq_l, cuts, regrows


@pytest.mark.parametrize("mark", [False, True])
def test_the_backtest_and_the_bots_planner_size_the_pair_alike(tmp_path, mark):
    """The backtest restates the sizing rules; this runs the bot's own Planner over the same prices. --remark is
    the bot with dn.alloc.mark_to_market on, the default is the bot without it."""
    fall = [50_000.0 - 8_000.0 * i / 1439 for i in range(1440)]             # day 1: down 16%
    drift = [42_000.0 + 3_000.0 * i / 1439 for i in range(1440)]            # day 2: back up 7%
    rally = [45_000.0 + 11_000.0 * i / 1439 for i in range(1440)]           # day 3: up 24%
    prices = fall + drift + rally
    st = sb.simulate(bars(prices), calm(len(prices)), 3.0, "never", -1, remark=mark)
    u, eq_s, eq_l, cuts, regrows = planner_path(tmp_path, prices, 3.0, mark)
    assert st["blocked_bars"] == st["delev"] == st["hold_bars"] == 0        # nothing but the planner acted
    assert (st["cut"], st["regrow"]) == (cuts, regrows) and cuts >= 3 and regrows >= 1
    assert st["end_units"] == pytest.approx(u, rel=1e-9)
    assert st["end_eq"] == (pytest.approx(eq_s, rel=1e-9), pytest.approx(eq_l, rel=1e-9))


def test_marking_to_market_keeps_the_poorer_leg_at_its_leverage(tmp_path):
    """What the option is for, on the bot's own Planner: over a fall and a rally the poorer account's real leverage
    stays near 0.95 x 3. Without it the fall leaves the pair under-sized and the rally lets it run past 3x."""
    prices = ([50_000.0 - 8_000.0 * i / 1439 for i in range(1440)]
              + [42_000.0 + 14_000.0 * i / 2879 for i in range(2880)])
    lev_of = {}
    for mark in (False, True):
        seen = []
        for end in (1440, len(prices)):                                     # after the fall, after the rally
            u, eq_s, eq_l, _, _ = planner_path(tmp_path, prices[:end], 3.0, mark)
            seen.append(u * prices[end - 1] / min(eq_s, eq_l))
        lev_of[mark] = seen
    assert lev_of[False][0] < 2.6 and lev_of[False][1] > 3.1                # 2.4x-ish, then past the 3x setting
    assert all(2.85 * 0.95 < x <= 2.85 * 1.05 + 1e-9 for x in lev_of[True])   # within the 5% band of 2.85x

