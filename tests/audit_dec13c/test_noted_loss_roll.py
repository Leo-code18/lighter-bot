"""13 Dec audit, round 3, angle "noted": a same-day pair loss halt shortly before 00:00 UTC. With
risk.flatten_on_loss_halt (default true) the halt flattens both legs with reduce-only IOCs (`flattening` reads
pair_risk.loss_halt). At the day roll RiskManager.tick_day clears loss_halt, so the IOC flatten stops there while
positions are still open; only exit_all's post-only maker exit is left. The halt carried over midnight (clock-5,
_carried_loss) sets its own saved flag `loss_flatten` for exactly this reason (12 Dec audit 3, console-1: "a same-day
halt keeps flattening"), so the two halts end differently. Paper exchanges and fake feeds only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan               # noqa: E402

H = 3600.0
MIDNIGHT = (1_800_000_000 // 86400 + 1) * 86400.0                  # a 00:00 UTC


def hold(tx_ex, hl_ex, sym, units, hedge_units, px=80000.0):
    for ex, u in ((tx_ex, units), (hl_ex, hedge_units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def fresh(clock, txf, hlf, s):
    clock.advance(s)
    txf.touch()
    hlf.touch()


async def test_a_same_day_loss_halt_keeps_flattening_over_the_day_roll(tmp_path):
    """The pair loses past dn daily_loss_usd 40 s before 00:00 UTC; the halt comes after loss_confirm_s and the IOC
    flatten starts. Its IOCs have not filled by 00:00 (a fast market, a book wider than unwind.max_slippage_bps: the
    flatten re-sends every tick until they do). At the roll loss_halt is cleared, `flattening` turns False, and the
    remaining positions are left to exit_all's post-only maker exits (the primary rests at the touch, the hedge follows):
    a halted pair in a fast market is no longer taken out at once. The carried halt (clock-5) keeps flattening until
    `resume` through loss_flatten; the same-day halt should too."""
    clock = Clock(MIDNIGHT - 60.0)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    txf.set("BTC", 79800.0, 80200.0)                           # 50 bps wide on both venues: a reduce-only IOC within
    hlf.set("BTC", 79800.0, 80200.0)                           # unwind.max_slippage_bps (15) of the mid cannot fill
    hold(tx, hl, "BTC", 0.006, -0.006)
    for s in ctl.markets:
        u = 0.006 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    fresh(clock, txf, hlf, 1.0)
    ctl._day(clock())
    pr = ctl.pair_risk
    pr.start_equity += float(pr.p["daily_loss_usd"]) + 5.0    # 5 USD past the daily loss limit
    for _ in range(6):                                         # 23:59:01 .. 23:59:31: the 20 s confirm wait
        fresh(clock, txf, hlf, 5.0)
        ctl._day(clock())
    assert pr.loss_halt is not None and ctl.exit_all, "setup: the same-day loss halt is on"
    await ctl._trade(clock())
    assert ctl.flattening, "setup: the halt flattens with reduce-only IOCs"
    assert tx.pos_units("BTC") and hl.pos_units("BTC"), "setup: the flatten's IOCs have not filled yet"
    fresh(clock, txf, hlf, 40.0)                               # 00:00:11 UTC: the day rolls
    ctl._day(clock())
    await ctl._trade(clock())
    assert tx.pos_units("BTC"), "setup: positions still open at the roll"
    assert ctl.exit_all, "the pair stays flat until `resume` (exit_all is kept)"
    assert ctl.flattening, (
        f"00:00:11 UTC, positions still open ({tx.pos_units('BTC'):+.4f} / {hl.pos_units('BTC'):+.4f} BTC), and the "
        f"loss halt's IOC flatten has stopped: loss_halt {pr.loss_halt!r}, loss_flatten {ctl.loss_flatten}")
