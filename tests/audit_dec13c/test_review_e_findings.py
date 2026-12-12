"""Review E of the 13 Dec audit 6 fixes: failing reproductions of what the fixes leave open. Paper exchanges, fake
feeds and the fixtures' fake clock; nothing is started, nothing goes on the network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                          # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0
MIDNIGHT = (1_800_000_000 // 86400 + 1) * 86400.0


def hold(tx_ex, hl_ex, sym, units, hedge_units, px=80000.0):
    for ex, u in ((tx_ex, units), (hl_ex, hedge_units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def pin(ctl, units, px=80000.0):
    for s in ctl.markets:
        u = units if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * px, u, ctl.clock() - 10 * H)


def fresh(clock, txf, hlf, s):
    clock.advance(s)
    txf.touch()
    hlf.touch()


async def test_review_e_noted5_a_restart_after_midnight_keeps_the_same_day_halts_flatten(tmp_path):
    """noted-5 sets loss_flatten at a same-day halt and saves it, "only `resume` clears it". But the load path reads
    loss_flatten back only together with a pause (_load_state), and a same-day halt sets no pause. A restart that
    comes after 00:00 UTC (the app restarts the bots often: 12 resumed restarts in two days of the BTC run) therefore
    drops the IOC flatten that is still under way: the halt's positions go out by exit_all's maker exit, which is the
    noted-5 fault itself, now through a restart instead of a process left running."""
    clock = Clock(MIDNIGHT - 60.0)
    cfg = make_cfg(tmp_path)
    cfg.setdefault("paper", {})["resume"] = True
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    for f in (txf, hlf):
        f.set("BTC", 79800.0, 80200.0)                                   # too wide for the flatten's IOCs to fill
    hold(tx, hl, "BTC", 0.006, -0.006)
    pin(ctl, 0.006)
    ctl._plan = lambda now: None
    fresh(clock, txf, hlf, 1.0)
    ctl._day(clock())
    ctl.pair_risk.start_equity += float(ctl.pair_risk.p["daily_loss_usd"]) + 5.0
    for _ in range(6):
        fresh(clock, txf, hlf, 5.0)
        ctl._day(clock())
    assert ctl.pair_risk.loss_halt and ctl.exit_all and ctl.loss_flatten, "setup: the same-day halt and its flatten"
    await ctl._trade(clock())
    assert ctl.flattening and tx.pos_units("BTC") == 0.006, "setup: the IOC flatten runs and has not filled yet"
    ctl.save_state()
    # 23:59:31 UTC: the process stops (an app restart) and is back at 00:00:30 UTC
    clock2 = Clock(MIDNIGHT + 30.0)
    again, txf2, hlf2, tx2, hl2 = build_pair(tmp_path, clock2, cfg)
    for f in (txf2, hlf2):
        f.set("BTC", 79800.0, 80200.0)
    if not tx2.pos_units("BTC"):
        hold(tx2, hl2, "BTC", 0.006, -0.006)                             # what paper.resume brings back
    again._plan = lambda now: None
    fresh(clock2, txf2, hlf2, 1.0)
    again._day(clock2())
    await again._trade(clock2())
    assert again.exit_all, "setup: exit_all is restored (it is read back without a pause)"
    assert again.loss_flatten and again.flattening, (
        f"a same-day halt's IOC flatten, saved as loss_flatten (\"only `resume` clears it\"), was dropped by a restart "
        f"after 00:00 UTC: loss_flatten {again.loss_flatten}, flattening {again.flattening}; the positions "
        f"({tx2.pos_units('BTC'):+.4f} / {hl2.pos_units('BTC'):+.4f}) now go out by maker exits")


def cfg_auto(tmp_path):
    return make_cfg(tmp_path, profile="default", primary_env="rh", hedge_env="mainnet",
                    alloc={"mode": "equal", "max_weight": 1.0},
                    boost={"directions": {"BTC": -1}, "auto": {"window_h": 48, "lead": 6}},
                    funding={"settled": True})


def test_review_e_noted6_an_exit_planned_in_the_tick_hold_only_starts_is_not_undone(tmp_path):
    """noted-6 tells a turn's exit made before hold-only from one made under it by `changed_at < since`. But `since`
    is stamped with self.clock() inside _set_hold_only, which _budget calls in the middle of a tick, while _plan stamps
    the plan with the tick's `now`, read at the start of that tick (tick(): _day, _guards, then _budget, then _trade
    -> _plan). On a real clock since > now. So an exit that the planner makes UNDER hold-only in the very tick
    hold-only starts (the hourly rule turned, and holding the old side has cost more than leaving for
    flip_confirm_h: Planner._boost_level's exit, which marks turned[s]) reads as made before it and is undone: the old
    side is held again, and the next plans keep it ('exit-min-hold' from the exit's own time) for min_hold_h more."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg_auto(tmp_path), carry=0.05)
    hold(tx, hl, "BTC", -0.006, 0.006)                                   # the short, held (boost -1)
    ctl.plans["BTC"] = MarketPlan(-1, 480.0, -0.006, clock() - 10 * H)  # past its min hold
    ctl.planner.boost["BTC"] = 1                                         # the hourly rule turned BTC
    ctl._below_since["BTC"] = clock() - 48 * H                           # the short's carry under the exit level
    fast = ctl.fb.carry_exit("BTC")
    assert fast is not None and fast * -1 < ctl.planner.boost_exit_level(), "setup: holding costs more than leaving"
    ctl.ledger.tx_fees = 10.0                                            # the week's cost past its $2.50 budget
    now = clock()                                                        # tick(): now = self.clock()
    clock.advance(0.002)                                                 # _observe, _day, _guards take a moment
    ctl._budget(now)
    assert ctl.hold_only, "setup: hold-only starts in this tick"
    ctl._plan(now)                                                       # _trade(now) -> _plan(now), same tick
    p = ctl.plans["BTC"]
    assert ctl.planner.turned.get("BTC") == now, "setup: the planner made the turn's exit under hold-only"
    assert p.dir == 0, (
        f"the planner exited BTC under hold-only (holding cost more than leaving), in the tick hold-only started; "
        f"the noted-6 revert took it for a turn made before hold-only (changed_at {now:.3f} < since "
        f"{ctl.hold_only['since']:.3f}) and put the old side back: {p}")
