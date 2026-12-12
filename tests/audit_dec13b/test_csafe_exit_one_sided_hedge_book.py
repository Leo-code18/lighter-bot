"""13 Dec audit b, angle csafe: since c9979b1 (jrnl-1) a one-sided book no longer takes its venue down. The entry side
kept its own guard for the hedge book of the market ("hedge-no-book" / "hedge-book" in entry_blockers), but
exit_blockers (delta_neutral.py:1594) had none: it relied on "hedge-down", which a one-sided hedge book used to raise
(and which is a HARD blocker, so a resting exit was cancelled too). Now a primary EXIT of a market whose hedge book has
one side empty is placed and rests; when it fills, the hedge cannot follow (_hedge returns on a missing side,
delta_neutral.py:3224) and the legging guard cannot cut the excess either (_unwind returns without a mid,
delta_neutral.py:3409). The hedge leg stays over-hedged, a naked position, until the hedge book has both sides again.

Real sequence: GOOGL+NVDA (or SOL+XRP) paper run, a held market's hedge-venue book loses its asks (a weekend stock
perp's only quote pulled; the jrnl-1 evidence shows that on these books); in that window the hourly rule turns the
market, the carry exit fires, a deleverage maker trim or a console `exit` runs: the primary's maker exit rests and a
taker hits it. Before c9979b1 the hedge venue read "down": no exit was placed and a resting one was cancelled.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, buy_through, make_cfg, step     # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0


def _hold(tx_ex, hl_ex, sym, units, px):
    for ex, u in ((tx_ex, units), (hl_ex, -units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}}})


def _pin(ctl, sym, units, px):
    for s in ctl.markets:
        u = units if s == sym else 0.0
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * px, u, ctl.clock() - 10 * H)
    ctl._plan = lambda now: None


def _one_sided(feed, sym, bid, size=50.0):
    """A book update that leaves `sym` with bids and no asks: connected, fresh, nonce in sequence."""
    sp = feed.specs[sym]
    feed._n += 1
    feed.books[sym].snapshot({"bids": [{"price": f"{bid:.{sp.price_dec}f}", "size": f"{size:.{sp.size_dec}f}"}],
                              "asks": [], "nonce": feed._n}, feed.clock())
    feed.last_msg = feed.clock()


async def test_csafe_primary_exit_fills_while_the_hedge_book_is_one_sided_and_leaves_it_naked(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    _hold(tx, hl, "BTC", 0.003, 80000.0)
    _pin(ctl, "BTC", 0.003, 80000.0)
    await step(ctl, clock, txf, hlf, n=3)
    assert abs(tx.pos_units("BTC") + hl.pos_units("BTC")) < 1e-9

    _one_sided(hlf, "BTC", 80090.0)                 # the HEDGE venue's BTC book: asks pulled, socket and nonce fine
    _pin(ctl, "BTC", 0.0, 80000.0)                  # the plan now exits BTC (a turn, a carry exit, a trim ...)
    filled = False
    for _ in range(20):
        await step(ctl, clock, txf, hlf, n=2)
        o = tx.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open" and o.is_ask and not filled:
            buy_through(txf, "BTC", o.price + 1.0, size=1.0)
            filled = True
    await step(ctl, clock, txf, hlf, s=1.0, n=40)    # 40 s: four times legging.max_s
    naked = abs(tx.pos_units("BTC") + hl.pos_units("BTC"))
    assert naked * 80000.0 < ctl.tol("BTC"), (
        f"a primary exit was placed and filled while the hedge book of BTC had no asks: primary "
        f"{tx.pos_units('BTC'):+.4f}, hedge {hl.pos_units('BTC'):+.4f}, naked ${naked * 80000:.0f} after 40 s "
        f"(the hedge and the legging guard both need both sides of that book); hedge venue up="
        f"{ctl.venue_up(ctl.hl)}, exit_blockers={ctl.exit_blockers('BTC')}")


async def test_csafe_urgent_deleverage_cuts_the_primary_while_the_hedge_book_is_one_sided(tmp_path):
    """The urgent (taker) deleverage branch of _trade waits while a venue is down ("never trim one leg alone",
    audit 5 L1). A one-sided hedge book of the trimmed market no longer reads as down: the primary IOC goes, the
    hedge cannot follow."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    _hold(tx, hl, "BTC", 0.08, 80000.0)              # 6400 USD on 1000: ~14.4% to liquidation
    _pin(ctl, "BTC", 0.08, 80000.0)
    m1 = int(clock() // 60)                          # a fast hour: T = 25% (max_pct), so 14.4% < 0.6 T: urgent
    ctl.moves.restore({"BTC": [[m, 76000.0, 84000.0] for m in range(m1 - 59, m1 + 1)]})
    await step(ctl, clock, txf, hlf, n=1)
    # (fix-d, 13 Dec audit 5: this tick's first IOC went out while the hedge book still had both sides; the paper
    # venue fills it 0.4 s later, after the asks are gone. No check at the send can hold an order already on its way,
    # and the code before c9979b1 left the same slice naked here ($736, run against 8c1133b). What the fix must stop is
    # every trim AFTER the book went one-sided: the test allowed none and so failed on the old code too)
    inflight = sum(o.size for o in tx.live_orders("BTC") if o.tif == "ioc")
    _one_sided(hlf, "BTC", 80090.0)                  # then the hedge venue's BTC asks are pulled
    await step(ctl, clock, txf, hlf, s=0.5, n=6)
    await step(ctl, clock, txf, hlf, s=1.0, n=30)
    naked = abs(tx.pos_units("BTC") + hl.pos_units("BTC"))
    assert naked * 80000.0 < ctl.tol("BTC") + inflight * 80000.0, (
        f"an urgent deleverage IOC cut the primary while the hedge book had no asks: primary "
        f"{tx.pos_units('BTC'):+.4f}, hedge {hl.pos_units('BTC'):+.4f}, naked ${naked * 80000:.0f}; "
        f"delever={ctl.delever and {k: ctl.delever[k] for k in ('r', 'urgent')}}, hedge venue up={ctl.venue_up(ctl.hl)}")
