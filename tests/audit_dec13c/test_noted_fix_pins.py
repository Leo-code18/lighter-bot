"""13 Dec audit 6, the fixes of noted-1 to noted-7: pins for what the acceptance tests do not cover (the other timers
of each clock item, the edges named in the second reviewer's "must not break", and the limits of each fix). Paper
exchanges, fake feeds and the fixtures' fake clock; nothing is started, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec13"))

from dn_fixtures import Clock, build_pair, make_cfg                          # noqa: E402
from lbot.strategies.delta_neutral import HARD_BLOCKERS, TX, MarketPlan      # noqa: E402
from test_dn_pair_step import COARSE, one_market                             # noqa: E402
from test_durability_fixes import hold as hold_pair                          # noqa: E402

H = 3600.0
MIDNIGHT = (1_800_000_000 // 86400 + 1) * 86400.0


def hold(tx_ex, hl_ex, sym, units, hedge_units, px=80000.0):
    for ex, u in ((tx_ex, units), (hl_ex, hedge_units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def put(ex, positions):
    ex.restore({"capital": ex.capital, "pos": {s: {"size": u, "avg_px": px, "n_fills": 1}
                                                for s, (u, px) in positions.items()}})


def pin(ctl, units, px=80000.0):
    for s in ctl.markets:
        u = units if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * px, u, ctl.clock() - 10 * H)


def fresh(clock, txf, hlf, s):
    clock.advance(s)
    txf.touch()
    hlf.touch()


# ---------------------------------------------------------------------------------------------- noted-1 to noted-4

def test_noted1_a_loss_carried_over_midnight_is_judged_after_the_confirm_wait_not_after_a_backward_step(tmp_path):
    """_carried_loss: `now - seen >= loss_confirm_s` stood still for a backward step past `seen`. The carry is re-dated
    to now: still past the old day's limit, the halt comes loss_confirm_s after the step, not an hour later."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    hold(tx, hl, "BTC", 0.006, -0.006)
    pin(ctl, 0.006)
    fresh(clock, txf, hlf, 1.0)
    ctl._day(clock())
    eq = ctl.trusted_equity()
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    confirm = float(ctl.d["loss_confirm_s"])
    ctl._loss_carry = (clock(), eq + limit + 5.0, clock() + confirm)   # the old day's loss, 5 USD past its limit
    clock.advance(-H)                                                    # the PC clock steps back one hour
    for _ in range(12):
        fresh(clock, txf, hlf, 5.0)
        ctl._day(clock())
    assert ctl.exit_all and ctl._loss_carry is None, (
        f"a loss carried over midnight, still past the old day's limit 60 s after a backward step of an hour, and no "
        f"halt: carry {ctl._loss_carry}")


def test_noted2_a_deleverage_in_progress_goes_taker_after_maker_wait_s_not_after_a_backward_step(tmp_path):
    """_delever_guard: dv['t'] stamped before a backward step held the maker wait (and the stall rule) for the step.
    Re-dated to now: still under T after maker_wait_s, the deleverage goes taker; it is not cleared as stalled."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    hold(tx, hl, "BTC", 0.006, -0.006)
    pin(ctl, 0.003)                                                      # the trim's goal: half the position
    ctl._plan = lambda now: None
    fresh(clock, txf, hlf, 1.0)
    t = ctl.threshold_pct("BTC")
    tx.liq_distance_pct = lambda s: 0.8 * t if s == "BTC" else None     # under T, above the urgent 0.6 T
    ctl.delever = {"t": clock(), "r": 0.5, "urgent": False, "cost0": 0.0, "usd0": 480.0}
    clock.advance(-H)
    wait = float(ctl.d["deleverage"]["maker_wait_s"])
    for _ in range(int(wait / 10.0) + 3):
        fresh(clock, txf, hlf, 10.0)
        ctl._delever_guard(clock())
    assert ctl.delever is not None and ctl.delever["urgent"], (
        f"still under T {wait + 30:.0f} s after a backward step of an hour, maker_wait_s {wait:.0f}: {ctl.delever}")


async def test_noted4_the_off_grid_trim_back_off_does_not_wait_out_a_backward_step(tmp_path):
    """_trim_off_grid: a not-before beyond the 30 s cap is a backward clock step, not a back-off: the trim goes. A
    back-off within the cap still holds (ops-3)."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    hold_pair(tx, hl, 0.0013, hedge_units=-0.001)
    txf.touch()
    hlf.touch()
    sent = []

    async def unwind(leg, sym, size, why=None):
        sent.append((leg.name, sym, round(size, 6)))
    ctl._unwind = unwind
    ctl._trim_wait["BTC"] = (0.0013, 4, clock() + 30.0)               # four tries at this position: the next in 30 s
    await ctl._trim_off_grid()
    assert sent == [], "the back-off holds while the clock does not step"
    clock.advance(-H)                                                    # the PC clock steps back one hour
    txf.touch()
    hlf.touch()
    await ctl._trim_off_grid()
    assert sent == [(TX, "BTC", 0.0003)], f"the trim waited out a backward step of an hour: {sent}"


async def test_noted4_a_maker_hedge_back_off_does_not_wait_out_a_backward_step(tmp_path):
    """_hedge: `now < hedge_fail[sym][1]` held maker hedges for a backward step. A retry time beyond the 30 s cap is
    over; one within it still holds."""
    from lbot.exchange import OpResult
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path, profile="default"), carry=0.004)
    tx.pos_units = lambda s: 0.003 if s == "BTC" else 0.0              # a primary fill to hedge
    calls = []
    orig = ctl.send

    async def venue(leg, ops, why=None, urgent=None):
        if leg is ctl.hl and any(getattr(o, "tag", None) == "hedge" for o in ops):
            calls.append(ops[0].tif)
            return [OpResult(False, "rejected:21700:margin")] * len(ops)
        return await orig(leg, ops, why, urgent)
    ctl.send = venue

    async def run(seconds):
        for _ in range(int(seconds / 0.25)):
            clock.advance(0.25)
            txf.touch()
            hlf.touch()
            await ctl.safety_tick()
    ctl.hedge_fail["BTC"] = (1, clock() + 20.0)                         # a back-off within the cap: holds
    await run(1.0)
    assert "post_only" not in calls, f"a maker hedge went out inside its back-off: {calls}"
    ctl.hedge_fail["BTC"] = (1, clock() + H)                            # stamped before a backward step of an hour
    await run(1.0)
    assert "post_only" in calls, f"the maker hedge waited out a backward step of an hour: {calls}"


# ---------------------------------------------------------------------------------------------- noted-5

async def same_day_halt(tmp_path, flatten_on: bool):
    clock = Clock(MIDNIGHT - 60.0)
    cfg = make_cfg(tmp_path)
    cfg["risk"]["flatten_on_loss_halt"] = flatten_on
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    txf.set("BTC", 79800.0, 80200.0)                                     # too wide for the flatten's IOCs to fill
    hlf.set("BTC", 79800.0, 80200.0)
    hold(tx, hl, "BTC", 0.006, -0.006)
    pin(ctl, 0.006)
    ctl._plan = lambda now: None
    fresh(clock, txf, hlf, 1.0)
    ctl._day(clock())
    ctl.pair_risk.start_equity += float(ctl.pair_risk.p["daily_loss_usd"]) + 5.0
    for _ in range(6):
        fresh(clock, txf, hlf, 5.0)
        ctl._day(clock())
    assert ctl.pair_risk.loss_halt is not None and ctl.exit_all, "setup: the same-day loss halt is on"
    await ctl._trade(clock())
    fresh(clock, txf, hlf, 40.0)                                         # 00:00:11 UTC: the day rolls
    ctl._day(clock())
    await ctl._trade(clock())
    assert ctl.pair_risk.loss_halt is None, "setup: the roll cleared the day's halt"
    return ctl, tx


async def test_noted5_with_flatten_on_loss_halt_off_the_halt_only_exits(tmp_path):
    """risk.flatten_on_loss_halt false: no IOC flatten, before or after the roll; exit_all alone, as L4 decided."""
    ctl, tx = await same_day_halt(tmp_path, False)
    assert not ctl.loss_flatten and not ctl.flattening and ctl.exit_all


async def test_noted5_resume_ends_the_same_day_halts_flatten_after_the_roll(tmp_path):
    """The flag is saved, and `resume` (only) clears it, with exit_all."""
    ctl, tx = await same_day_halt(tmp_path, True)
    assert ctl.loss_flatten and ctl.flattening
    import json
    assert json.loads(ctl.state_path.read_text())["loss_flatten"] is True, "the flag is in the state file"
    ctl.resume()
    await ctl._trade(ctl.clock())
    assert not ctl.loss_flatten and not ctl.flattening and not ctl.exit_all


# ---------------------------------------------------------------------------------------------- noted-6

def cfg_auto(tmp_path):
    return make_cfg(tmp_path, profile="default", primary_env="rh", hedge_env="mainnet",
                    alloc={"mode": "equal", "max_weight": 1.0},
                    boost={"directions": {"BTC": -1}, "auto": {"window_h": 48, "lead": 6}},
                    funding={"settled": True})


def turn_world(tmp_path, held, plan):
    """The hourly rule turned BTC -1 -> +1 a minute ago; `held` is what is left of the old short on the primary."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg_auto(tmp_path))
    hold(tx, hl, "BTC", held, -held)
    ctl.planner.boost["BTC"] = 1
    ctl.plans["BTC"] = plan(clock() - 60.0)
    return ctl, clock


def test_noted6_case_b_the_way_back_in_made_before_hold_only_keeps_the_old_side_while_it_closes(tmp_path):
    """The way back in was planned (turned popped) and the old short is still closing when hold-only starts: the new
    side can never be entered under hold-only, so the old side is kept at what is held. Later plans leave it there."""
    ctl, clock = turn_world(tmp_path, -0.004, lambda t: MarketPlan(1, 480.0, 0.006, t))
    ctl._set_hold_only("weekly net cost $2.51 > budget $2.50", clock() + 3 * 86400)
    ctl._plan(clock())
    p = ctl.plans["BTC"]
    assert (p.dir, p.units) == (-1, pytest.approx(-0.004)), p
    assert "turn-waits-hold-only" in ctl.why["BTC"]
    clock.advance(60.0)
    ctl._plan(clock())
    assert ctl.plans["BTC"] == p, f"the next plan moved it: {ctl.plans['BTC']}"


def test_noted6_never_more_than_what_is_held_and_never_from_flat(tmp_path):
    """The old side is kept at what is held (a part already closed stays closed); with nothing left of it the turn's
    exit plan stays flat (the skeptic's rule, at controller level)."""
    ctl, clock = turn_world(tmp_path, -0.002, lambda t: MarketPlan(0, 0.0, 0.0, t))
    ctl.planner.turned["BTC"] = ctl.plans["BTC"].changed_at
    ctl._set_hold_only("weekly net cost $2.51 > budget $2.50", clock() + 3 * 86400)
    ctl._plan(clock())
    assert ctl.plans["BTC"].units == pytest.approx(-0.002), ctl.plans["BTC"]
    ctl2, clock2 = turn_world(tmp_path / "b", 0.0, lambda t: MarketPlan(0, 0.0, 0.0, t))
    ctl2.planner.turned["BTC"] = ctl2.plans["BTC"].changed_at
    ctl2._set_hold_only("weekly net cost $2.51 > budget $2.50", clock2() + 3 * 86400)
    ctl2._plan(clock2())
    assert ctl2.plans["BTC"].dir == 0, ctl2.plans["BTC"]


def test_noted6_an_exit_made_under_hold_only_is_not_undone(tmp_path):
    """A turn's exit planned while hold-only was already on (holding the old side cost more than leaving) stays an
    exit, and a hold-only read from a file written before this fix (no "since") changes nothing."""
    ctl, clock = turn_world(tmp_path, -0.006, lambda t: MarketPlan(0, 0.0, 0.0, t))
    t0 = ctl.plans["BTC"].changed_at
    ctl.planner.turned["BTC"] = t0
    ctl.hold_only = {"reason": "weekly net cost $2.51 > budget $2.50", "until": clock() + 86400, "since": t0 - 1.0}
    ctl._plan(clock())
    assert ctl.plans["BTC"].dir == 0, ctl.plans["BTC"]
    ctl.hold_only = {"reason": "weekly net cost $2.51 > budget $2.50", "until": clock() + 86400}
    ctl._plan(clock())
    assert ctl.plans["BTC"].dir == 0, ctl.plans["BTC"]


def test_noted6_since_is_kept_when_only_the_reason_changes(tmp_path):
    clock = Clock()
    ctl, *_ = build_pair(tmp_path, clock, make_cfg(tmp_path))
    ctl._set_hold_only("weekly net cost $2.51 > budget $2.50", clock() + 86400)
    since = ctl.hold_only["since"]
    clock.advance(600.0)
    ctl._set_hold_only("taker hedges $900 today > cap $800", clock() + 3600)
    assert ctl.hold_only["since"] == since and "taker" in ctl.hold_only["reason"]


# ---------------------------------------------------------------------------------------------- noted-7

def test_noted7_only_a_held_market_without_a_mark_blocks_new_risk_and_exits_go_on(tmp_path):
    """A one-sided book of a market held on either leg blocks entries on every market ('held-no-mark', hard); one of
    a market NOT held blocks nothing on the others (jrnl-1); exit_blockers never read it."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    assert "held-no-mark" in HARD_BLOCKERS
    sp = hlf.specs["SOL"]
    hlf.books["SOL"].snapshot({"bids": [], "asks": [{"price": f"{100.12:.{sp.price_dec}f}", "size": "50.00"}],
                               "nonce": 10_000}, clock())
    assert "held-no-mark" not in ctl.entry_blockers("BTC", 0.003), "SOL is not held: nothing to misread"
    put(tx, {"SOL": (5.0, 100.0)})
    put(hl, {"SOL": (-5.0, 100.1)})
    assert "held-no-mark" in ctl.entry_blockers("BTC", 0.003), "SOL held, its hedge book one-sided"
    assert "held-no-mark" not in ctl.exit_blockers("BTC") and "held-no-mark" not in ctl.exit_blockers("SOL")
    hlf.set("SOL", 100.0, 100.1)                                         # the hedge book whole again
    tsp = txf.specs["SOL"]
    txf.books["SOL"].snapshot({"bids": [{"price": f"{99.9:.{tsp.price_dec}f}", "size": "50.00"}], "asks": [],
                               "nonce": 10_001}, clock())
    assert "held-no-mark" in ctl.entry_blockers("BTC", 0.003), "SOL held, its PRIMARY book one-sided"
