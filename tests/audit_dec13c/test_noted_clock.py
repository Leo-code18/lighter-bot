"""13 Dec audit, round 3, angle "noted": the wall-clock comparisons that the clock-step fix (due() in delta_neutral.py,
disk-4 / disk-5) did not convert. The controller's `now` is time.time in the real runtime (the fixtures' fake clock
here). A backward step of the PC clock (a manual resync of a clock that runs ahead, Windows time sync switched back on,
a dual-boot RTC read as local time) makes `now - <a time stamped before the step>` negative for as long as the step,
so every timer below stands still for that long. Paper exchanges and fake feeds only; nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan               # noqa: E402

H = 3600.0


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


def test_a_backward_step_delays_the_pair_loss_halt_for_as_long_as_the_step(tmp_path):
    """_day: a pair loss past dn daily_loss_usd must hold loss_confirm_s (20 s) before the halt:
    `if now - self._loss_seen < loss_confirm_s: eq = None`. _loss_seen is a wall-clock time. When the clock steps back
    an hour inside that wait, `now - _loss_seen` is about -3600 s for the next hour, so the loss (still past the limit
    on every trusted tick) does not halt the pair for an hour and twenty seconds: the daily loss limit is passed for
    that long, and the pair keeps trading (entries, resizes, turns) while it loses."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    hold(tx, hl, "BTC", 0.006, -0.006)
    pin(ctl, 0.006)
    fresh(clock, txf, hlf, 1.0)
    ctl._day(clock())                                          # the day starts: start equity = equity now
    pr = ctl.pair_risk
    assert pr.start_equity is not None and pr.loss_halt is None
    pr.start_equity += float(pr.p["daily_loss_usd"]) + 5.0    # the pair is now 5 USD past its daily loss limit
    fresh(clock, txf, hlf, 1.0)
    ctl._day(clock())
    assert ctl._loss_seen is not None and pr.loss_halt is None, "setup: the 20 s confirm wait has started"
    clock.advance(-H)                                          # the PC clock steps back one hour
    for _ in range(12):                                        # one minute, 5 s a tick, the loss held throughout
        fresh(clock, txf, hlf, 5.0)
        ctl._day(clock())
    assert pr.loss_halt is not None, (
        f"a pair loss past the limit held for 60 s (3 x loss_confirm_s) after the clock stepped back an hour, and no "
        f"halt: _loss_seen is {ctl._loss_seen - clock():+.0f} s from now, so the confirm wait lasts the whole step")


def test_a_backward_step_delays_a_deleverage_for_as_long_as_the_step(tmp_path):
    """_delever_guard: a new breach of T is acted on only `if not (now - self._delever_at < recheck_s and (worst >=
    urgent_frac or worst >= _delever_last_ratio))`. _delever_at is a wall-clock time (set when the last deleverage
    finished or stalled, and every 10 min by the 'nothing to trim' line). After a backward step of an hour, every
    breach between T and urgent_frac x T is ignored for that hour: the trims that should start at T wait until the leg
    is at 0.6 T (the urgent taker path), or the hour is over."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    hold(tx, hl, "BTC", 0.006, -0.006)
    pin(ctl, 0.006)
    ctl._plan = lambda now: None
    fresh(clock, txf, hlf, 1.0)
    ctl._delever_at = clock()                                  # a deleverage finished just now; the leg recovered
    ctl._delever_last_ratio = 1e9
    clock.advance(-H)                                          # the PC clock steps back one hour
    t = ctl.threshold_pct("BTC")
    tx.liq_distance_pct = lambda s: 0.8 * t if s == "BTC" else None    # 0.8 T: under T, above the urgent 0.6 T
    for _ in range(12):                                        # two minutes, 10 s a tick (recheck_s is 30 s)
        fresh(clock, txf, hlf, 10.0)
        ctl._delever_guard(clock())
        if ctl.delever is not None:
            break
    assert ctl.delever is not None, (
        f"the primary leg read {0.8 * t:.2f}% to liquidation (T {t:.2f}%) for two minutes, four times recheck_s, and "
        f"no deleverage started: _delever_at is {ctl._delever_at - clock():+.0f} s from now")


async def test_a_backward_step_stops_the_planner_for_as_long_as_the_step(tmp_path):
    """_trade: `if now - self.last_plan >= plan_every_s: self._plan(now)`. last_plan is a wall-clock time. After a
    backward step of an hour no plan is made for that hour: a turn of the hourly rule, a carry exit, a resize or a cut
    back to the cap (equity fell) all wait the hour."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    calls = []
    ctl._plan = lambda now: (calls.append(now), setattr(ctl, "last_plan", now))
    fresh(clock, txf, hlf, 1.0)
    await ctl._trade(clock())
    assert calls, "setup: a plan is made on the first tick"
    calls.clear()
    clock.advance(-H)                                          # the PC clock steps back one hour
    for _ in range(10):                                        # 10 minutes, a minute a tick (plan_every_s is 1 s here,
        fresh(clock, txf, hlf, 60.0)                           # 60 s in the shipped config)
        await ctl._trade(clock())
    assert calls, (f"no plan in the 10 minutes after the clock stepped back an hour: last_plan is "
                   f"{ctl.last_plan - clock():+.0f} s from now")


async def test_a_backward_step_lengthens_the_one_sided_wait_of_an_urgent_trim(tmp_path):
    """_trade, urgent deleverage (csafe-3 review D): a market whose hedge book is one-sided waits, and is trimmed anyway
    after outage.flatten_after_min: `waited = now - self._one_sided_since.setdefault(s, now)`. _one_sided_since is a
    wall-clock time: a backward step of an hour inside the wait adds the hour to it, so the primary near liquidation
    is trimmed an hour late. (The same pattern, not tested separately: _trim_wait's `now < last[2]` (a halted pair's
    off-grid trim) and hedge_fail's `now < hedge_fail[sym][1]` (maker-first hedges only) each wait for the step.)"""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    hold(tx, hl, "BTC", 0.006, -0.006)
    pin(ctl, 0.003)                                            # the trim's goal: half the position
    # 13 Dec audit 6, rev2-2: the bound cuts the primary only when the primary is the leg at risk, so it reads under T
    # here (0.006 BTC on $1,000 read 100%, and the cut was rightly held back whatever the clock did)
    tx.liq_distance_pct = lambda s: 0.5 * ctl.threshold_pct(s) if tx.pos_units(s) else None
    ctl._plan = lambda now: None
    sent = []

    async def unwind(leg, sym, units, why=""):
        sent.append((leg.name, sym, units))
    ctl._unwind = unwind
    fresh(clock, txf, hlf, 1.0)
    ctl.delever = {"t": clock(), "r": 0.5, "urgent": True, "cost0": 0.0, "usd0": 480.0}
    bk = hlf.books["BTC"]
    sp = hlf.specs["BTC"]
    bk.snapshot({"bids": [], "asks": [{"price": f"{80091.0:.{sp.price_dec}f}", "size": "1.00000"}], "nonce": 999},
                clock())                                       # the hedge book of BTC has no bids
    assert bk.best_bid is None and ctl.venue_up(ctl.hl), "setup: one-sided, the venue stays up (jrnl-1)"
    await ctl._trade(clock())
    assert not sent and "BTC" in ctl._one_sided_since, "setup: the trim waits for the hedge book"
    clock.advance(-H)                                          # the PC clock steps back one hour
    lim = ctl.d["outage"]["flatten_after_min"] * 60.0
    for _ in range(int(lim / 60.0) + 2):                       # flatten_after_min + 2 min, a tick a minute
        clock.advance(60.0)
        bk.updated = clock()
        ctl.tx.feed.touch()
        ctl.hl.feed.last_msg = clock()
        await ctl._trade(clock())
        if sent:
            break
    assert sent, (f"the urgent trim of BTC still waits after {lim / 60 + 2:.0f} min of a one-sided hedge book (the "
                  f"limit is {lim / 60:.0f} min): _one_sided_since is {ctl._one_sided_since['BTC'] - clock():+.0f} s "
                  f"from now")
