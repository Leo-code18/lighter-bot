"""rev2 (13 Dec, review of 4ac595b), angle a: the csafe-3 bound of the urgent deleverage on a one-sided hedge book.

After outage.flatten_after_min the urgent branch of PairController._trade cuts the PRIMARY of a market whose hedge book
is still one-sided ("the primary near liquidation is the bigger risk; the hedge follows once that book is whole"). It
does so whichever leg the deleverage is for. When the primary's own distance is far from liquidation, that cut cannot
help: the hedge leg cannot trade on that book (its distance is not even readable there: both the paper venues and
LighterExchange compute it from the book mid), and the cut leaves the hedge leg's whole excess naked until the book is
whole again, in the direction of the move that brought the hedge leg near liquidation.

How the state is reached: an urgent deleverage started by the HEDGE leg (or by the joint reading of a two-market leg)
lives across its stall restarts (every 4 x deleverage.maker_wait_s) while any reading stays under T. With the
one-sided market's own hedge reading gone, that needs another market of the hedge leg still under T (two-market runs:
SOL+XRP, GOOGL+NVDA), e.g. a squeeze that keeps moving against the hedge leg while one of its books has no asks.
The test sets that moment up directly and runs one _trade: the controller's own rule is what is checked.

Paper exchanges and a fake clock only.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                         # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0


def _one_sided(feed, sym, bid, size=50.0):
    """A book update that leaves `sym` with bids and no asks: connected, fresh, nonce in sequence."""
    sp = feed.specs[sym]
    feed._n += 1
    feed.books[sym].snapshot({"bids": [{"price": f"{bid:.{sp.price_dec}f}", "size": f"{size:.{sp.size_dec}f}"}],
                              "asks": [], "nonce": feed._n}, feed.clock())
    feed.last_msg = feed.clock()


async def _at_the_bound(tmp_path, tx_capital):
    clock = Clock()
    cfg = make_cfg(tmp_path, deleverage={"min_pct": 25.0, "max_pct": 25.0, "entry_headroom": 1.25})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    tx.restore({"capital": tx_capital, "pos": {"BTC": {"size": 0.08, "avg_px": 80000.0, "n_fills": 1}}})
    hl.restore({"capital": 1000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.0385 if s == "BTC" else 0.0                # the plan as the deleverage trim left it (x0.48)
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "BTC", 80090.0)                       # the hedge venue's BTC asks pulled
    lim = cfg["dn"]["outage"]["flatten_after_min"] * 60.0
    now = clock()
    ctl._one_sided_since["BTC"] = now - lim - 60.0        # one-sided for longer than the bound
    ctl.delever = {"t": now, "r": 0.48, "urgent": True, "cost0": 0.0, "usd0": 6400.0}
    txf.touch()
    hlf.touch()
    await ctl._trade(now)
    sent = [o for o in tx.live_orders("BTC") if o.tif == "ioc"]
    return ctl, tx, hl, sent


async def test_rev2_after_the_bound_the_primary_is_cut_only_when_it_is_the_leg_at_risk(tmp_path):
    # contrast (passes today): the PRIMARY is near liquidation (about 14% < 0.6 x T): the cut goes out after the bound
    ctl, tx, hl, sent = await _at_the_bound(tmp_path / "a", 1000.0)
    assert tx.liq_distance_pct("BTC") < 0.6 * 25.0 and sent, "the harness must be able to send the bound's trim"
    # the fault: the primary has $3,000 behind it (about 46% to liquidation, far above T); the deleverage is the
    # hedge leg's. Cutting the primary here only leaves the hedge's short naked, which the one-sided book keeps
    ctl, tx, hl, sent = await _at_the_bound(tmp_path / "b", 3000.0)
    ld = tx.liq_distance_pct("BTC")
    assert ld > 25.0
    assert not sent, (
        f"after the one-sided bound the primary BTC was cut ({sum(o.size for o in sent):.4f} BTC IOC) although its own "
        f"distance is {ld:.1f}% (T 25%): the hedge leg cannot follow on its one-sided book (hedge distance reads "
        f"{hl.liq_distance_pct('BTC')}), so the cut helps no leg and leaves ${0.0415 * 80000:.0f} of the hedge naked")
