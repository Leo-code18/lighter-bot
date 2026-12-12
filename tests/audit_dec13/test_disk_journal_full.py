"""13 Dec audit, angle "disk": the journal on a full disk (OSError ENOSPC). The laptop's disk has run full before.
Journal.write has no error handling, and the controller writes the journal in the middle of its order plumbing, AFTER
the venue has taken an order and BEFORE it records the order as its own. Paper exchanges, a fake clock, tmp_path:
nothing is started, nothing goes on the network."""
import errno
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, buy_through, make_cfg   # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan               # noqa: E402

H = 3600.0


class FullDisk:
    """The journal's open file once the disk is full: every write raises ENOSPC (what a line-buffered text file
    does on Windows when the flush finds no free cluster)."""
    def __init__(self):
        self.tries = 0

    def write(self, s):
        self.tries += 1
        raise OSError(errno.ENOSPC, "No space left on device")

    def close(self):
        pass


def disk_full(journal):
    """Make the REAL Journal.write meet a full disk: its open file for today fails every write."""
    journal._day = datetime.now(timezone.utc).strftime("%Y%m%d")
    journal._fh = FullDisk()
    return journal._fh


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
        await ctl.safety_tick()                      # its stages catch and log; a failed stage is not fatal


def _hedges(hl_ex, sym="BTC"):
    return [o for o in hl_ex.live_orders(sym) if o.tag == "hedge" and o.status != "cancelling"]


async def test_disk_full_maker_hedges_pile_up_on_the_hedge_leg(tmp_path):
    """The primary holds 0.006 BTC long with no hedge (an entry slice just filled). Maker-first hedging posts ONE
    post-only sell of 0.006 on the hedge leg. With the disk full, _send_locked's journal "order" record raises after
    the venue took the order, so _hedge never records it in mhedge. The next safety tick does not see a resting
    hedge, the gate's projected net (hedge_net_units) does not count it either, and a SECOND full-size hedge is
    posted; and so on every tick. If they fill, the hedge leg is short a multiple of the primary: the pair is
    mis-hedged the other way, past what the hedge-overshoot rule allows (one step)."""
    clock = Clock()
    cfg = make_cfg(tmp_path, hedge={"mode": "maker_first"}, legging={"max_s": 60.0, "max_gap_bps": 25.0})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.006, 0.0)
    pin(ctl, 0.006)
    full = disk_full(ctl.journal)
    # four safety ticks (2 s): under the 5 failed ticks in a row after which _loop stops the bot (each of these
    # ticks fails: the hedge stage raised), so this is what the real loop does before its emergency stop
    await _safety(ctl, clock, txf, hlf, n=4)
    assert full.tries > 0                              # the disk-full path was exercised
    hs = _hedges(hl)
    resting = [o.size for o in hs]
    tracked = ctl.mhedge["BTC"]
    for _ in hs:                                       # takers buy through them on the hedge venue's tape
        try:
            buy_through(hlf, "BTC", max(o.price for o in hs) + 5.0, size=1.0)
        except OSError:                                # on_fill's own journal write: the real feed catches it
            pass                                       # and reconnects (marketdata.LighterFeed.run)
    net = tx.pos_units("BTC") + hl.pos_units("BTC")
    assert abs(net) <= 0.006 / 2, (
        f"{len(resting)} maker hedges rested for a naked 0.006 BTC (sizes {resting}; the controller tracked "
        f"mhedge={tracked}); once the tape traded through them the primary is {tx.pos_units('BTC')} and the hedge "
        f"{hl.pos_units('BTC')}: the pair is naked {net:+.4f} BTC the other way (~${abs(net) * 80000:.0f})")


async def test_disk_full_entry_orders_pile_up_on_the_primary(tmp_path):
    """The same root cause on the primary's entry: _execute records work[sym] only after send() returns. On a full
    disk send() raises after the venue took the post-only entry, work stays None, and every main tick posts another
    entry slice next to the untracked ones until the inventory cap's worst case stops the gate. The untracked orders
    are never repriced or cancelled by _execute (only a cancel_all reaches them) and can all fill at once."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    pin(ctl, 0.03)                                     # the plan wants 0.03 BTC long; nothing held yet
    full = disk_full(ctl.journal)
    ctl._last_ledger_write = clock.t                   # the disk filled between two 5-minute ledger records
    for _ in range(4):                                 # under the loop's 5 failed ticks in a row
        clock.advance(0.5)
        txf.touch()
        hlf.touch()
        await ctl.safety_tick()
        await ctl.tick()
    assert full.tries > 0
    entries = [o for o in tx.live_orders("BTC") if o.tag == "entry" and o.status != "cancelling"]
    assert len(entries) <= 1, (
        f"{len(entries)} entry orders rest on the primary (sizes {[o.size for o in entries]}); the controller "
        f"tracks work={ctl.work['BTC']}: all but one are invisible to the reprice/cancel logic")
