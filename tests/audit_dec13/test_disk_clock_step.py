"""13 Dec audit, angle "disk" (the environment): the wall clock stepping back (Windows time sync, a manual fix of a
wrong clock, a dual-boot RTC read as local time). Paper exchanges and the fixtures' fake clock, which the controller
reads as its wall clock (time.time in the real runtime). Nothing is started, nothing goes on the network."""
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
    ctl._plan = lambda now: None


async def _safety(ctl, clock, txf, hlf, n, s=0.5):
    for _ in range(n):
        clock.advance(s)
        txf.touch()
        hlf.touch()
        await ctl.safety_tick()


async def test_clock_stepped_back_blocks_hedging_for_as_long_as_the_step(tmp_path):
    """_hedge skips a market while `now - hedge_at[sym] < retry_s and hedge_cid[sym] is not None`. hedge_cid is
    set when a hedge IOC is sent and is NOT cleared when that IOC succeeds, so after any taker hedge it stays set for
    good, and hedge_at is a wall-clock time. When the wall clock steps back by an hour, `now - hedge_at` is about
    -3600 s, below retry_s, for the next hour: every new primary fill on that market goes unhedged. The legging guard
    then cuts each one at legging.max_s (a taker cut and a fee per entry slice, for an hour), and a pair that was
    already naked at the moment of the step has naked_since in the future too, so its guard waits the hour as well
    (only an adverse move of max_gap_bps ends it). Heartbeats use the monotonic clock for exactly this reason
    ("a wall-clock jump is not a stall"); the hedge retry timer does not."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))     # taker hedges
    hold(tx, hl, "BTC", 0.006, 0.0)
    pin(ctl, 0.006)
    await _safety(ctl, clock, txf, hlf, n=4)
    assert hl.pos_units("BTC") == pytest.approx(-0.006), "setup: the first naked fill was hedged by an IOC"
    assert ctl.hedge_cid["BTC"] is not None                    # set at send, never cleared after it filled
    clock.advance(-H)                                          # time sync steps the wall clock back one hour
    await _safety(ctl, clock, txf, hlf, n=2)
    hold(tx, hl, "BTC", 0.012, -0.006)                         # the next entry slice fills: 0.006 naked
    pin(ctl, 0.012)
    await _safety(ctl, clock, txf, hlf, n=8)                   # 4 s: well past retry_s, under legging.max_s
    net = tx.pos_units("BTC") + hl.pos_units("BTC")
    assert abs(net) < 0.003, (
        f"4 s after a primary fill the pair is still naked {net:+.4f} BTC: _hedge has skipped BTC since the clock "
        f"stepped back (hedge_at {ctl.hedge_at['BTC'] - clock.t:+.0f} s from now, retry_s "
        f"{ctl.d['hedge']['retry_s']})")


async def test_clock_stepped_back_stops_the_paper_saves_for_as_long_as_the_step(tmp_path):
    """paper.resume: tick() saves the paper accounts within 2 s of a fill and at least once a minute, timed by
    `now - self._paper_saved` on the wall clock (and the 5-minute ledger record by `now - _last_ledger_write`). After
    the wall clock steps back an hour both differences are negative for that hour: no fill, no funding payment and
    no ledger is saved for an hour, and no `ledger` record is journalled. A crash, a supervisor kill or a power cut in
    that hour brings the paper run back as it stood before the step (its fills of the hour still in the journal):
    the accounts, P&L and positions roll back up to an hour, and "down_s" at the restart is off by the hour too."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    assert ctl.paper_resume
    saves = []
    real = ctl.save_state
    ctl.save_state = lambda: (saves.append(clock.t), real())[1]
    for _ in range(3):
        clock.advance(1.0)
        txf.touch()
        hlf.touch()
        await ctl.safety_tick()
        await ctl.tick()
    clock.advance(-H)                                          # time sync steps the wall clock back one hour
    saves.clear()
    for _ in range(18):                                        # three minutes, 10 s a tick
        clock.advance(10.0)
        txf.touch()
        hlf.touch()
        await ctl.safety_tick()
        await ctl.tick()
        ctl._paper_dirty = True                                # what on_fill sets for every fill
    assert saves, ("three minutes after the wall clock stepped back an hour (a fill every tick) the paper run "
                   f"was not saved once: _paper_saved is {ctl._paper_saved - clock.t:+.0f} s from now")
