"""13 Dec audit, angle jrnl: one market's one-sided book takes the WHOLE venue down, and after
dn.outage.flatten_after_min (60) the outage guard flattens the other venue's leg in EVERY market.

Evidence from the stocks run (GOOGL + NVDA, Lighter-RH primary), Saturday 12 Dec 2026 11:22:42 UTC:
    journal  venue_down {"leg": "txflow"}  /  venue_up {"leg": "txflow", "down_s": 0.3}
    log      "txflow down (stale book or account data): no new orders there" / "txflow is back after 0 s"
with no "market-data ws down" and no "order_book ... gap" line anywhere after 07:05 local. In paper,
_update_health (delta_neutral.py:2225) calls a venue down for exactly three things: the socket not connected (that
logs "ws down"), no data frame for feed_silent_s, or `any(not leg.book(s).ready for s in self.markets)`. Book.ready
(markets.py:97) is False when EITHER side of one book is empty. A weekend stock perp on the young RH chain whose
only quote on one side is pulled and re-posted gives exactly a 0.3 s outage of the whole venue with no log line.

The docstring of _update_health promises the opposite for a market-level problem: "A quiet market (no book change)
is not an outage: its own book age only blocks that market (book_problems)". book_problems already blocks the one
market whose book is not ready ("book-not-ready"). Taking the venue down instead:
  * blocks every hedge on that venue (_hedge returns at once while not venue_up), cancels resting primary orders of
    every market (txflow-down / hedge-down are HARD_BLOCKERS) and blanks trusted_equity (no loss check);
  * if the one-sided book lasts flatten_after_min (a market paused or quoted on one side only through a quiet
    weekend hour), _outage_guard flattens the OTHER venue's leg of every market and leaves this venue's legs naked,
    although this venue is connected and every other market on it trades. The "when it returns the hedger closes
    it" path never runs, because the venue "returns" only when that one book has both sides again.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step     # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan            # noqa: E402

H = 3600.0


def _hold(tx_ex, hl_ex, sym, units, px):
    for ex, u in ((tx_ex, units), (hl_ex, -units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}}})


def _pin(ctl, sym, units, px):
    """A plan that wants what is held (and nothing elsewhere), so only the outage logic moves the legs."""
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


async def _world(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    assert {"BTC", "SOL"} <= set(ctl.markets)
    _hold(tx, hl, "BTC", 0.003, 80000.0)
    _pin(ctl, "BTC", 0.003, 80000.0)
    await step(ctl, clock, txf, hlf, n=3)
    assert ctl.venue_up(ctl.tx) and ctl.venue_up(ctl.hl)
    assert tx.pos_units("BTC") == pytest.approx(0.003) and hl.pos_units("BTC") == pytest.approx(-0.003)
    return clock, cfg, ctl, txf, hlf, tx, hl


async def test_jrnl_one_sided_book_of_an_unheld_market_is_not_a_venue_outage(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await _world(tmp_path)
    _one_sided(txf, "SOL", 100.00)          # SOL: not held, its asks pulled; BTC's book and the socket are fine
    await step(ctl, clock, txf, hlf, n=2)
    assert ctl.book_problems(ctl.tx, "SOL"), "SOL itself is blocked by book_problems, as it should be"
    assert ctl.venue_up(ctl.tx), ("one market's one-sided book took the whole primary venue down (BTC, held, "
                                  "fully quoted, connected and fresh, can no longer be traded or hedged)")


async def test_jrnl_one_sided_book_for_an_hour_leaves_the_held_market_naked(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await _world(tmp_path)
    assert float(cfg["dn"]["outage"]["flatten_after_min"]) == 60.0
    _one_sided(txf, "SOL", 100.00)
    await step(ctl, clock, txf, hlf, s=10.0, n=375)     # 62.5 minutes; BTC's book and the feed stay live throughout
    naked = abs(tx.pos_units("BTC") + hl.pos_units("BTC"))
    assert naked < 1e-9, (f"after an hour of SOL's one-sided book the outage guard flattened the hedge leg: BTC "
                          f"primary {tx.pos_units('BTC'):+.4f}, hedge {hl.pos_units('BTC'):+.4f} (naked {naked:.4f} BTC, "
                          f"about ${naked * 80000:.0f}); urgent_flatten={ctl.urgent_flatten}, "
                          f"paused={ctl.pair_risk.paused!r}")
