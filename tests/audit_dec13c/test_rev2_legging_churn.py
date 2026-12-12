"""rev2 (13 Dec, review of 4ac595b), angle a: what the legging guard does once the bound trim has left a hedge naked.

After outage.flatten_after_min the urgent deleverage cuts the primary of a market whose hedge book is one-sided, and
that market's hedge stays naked until the book is whole again (by design: "the hedge follows once that book is whole").
The same lasting naked follows any fill that lands as a hedge book loses a side (an IOC already on its way, a resting
order filled in the move that empties the book). The hedge venue is up all that time (since c9979b1).

_legging_guard cannot cut that excess (_unwind on the hedge leg returns without a mid), but past legging.max_s it runs
its cut path on EVERY safety tick: cooldown re-armed, and _cancel_work("legging") cancels every market's resting
primary order. _execute places the other markets' exits again on the next main tick (exits are not held by
"legging-cooldown"), so an exit of another market (a turn of the hourly rule, a carry exit, a trim remainder) is placed
and cancelled twice a second for as long as the book stays one-sided: 60 places and 60 cancels a minute on the primary
account, twice Lighter Standard's 60 requests a minute. The cancels are urgent and take the reserve kept for IOCs, so
the primary's budget stays spent while a leg is naked; and that exit can never rest long enough to fill.

Paper exchanges and a fake clock only."""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step                   # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0


def _one_sided(feed, sym, bid, size=50.0):
    sp = feed.specs[sym]
    feed._n += 1
    feed.books[sym].snapshot({"bids": [{"price": f"{bid:.{sp.price_dec}f}", "size": f"{size:.{sp.size_dec}f}"}],
                              "asks": [], "nonce": feed._n}, feed.clock())
    feed.last_msg = feed.clock()


async def test_rev2_a_naked_hedge_on_a_one_sided_book_does_not_churn_another_markets_exit(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    # BTC as the bound trim leaves it: primary cut to 0.0385, hedge short still 0.08 on a book with no asks
    tx.restore({"capital": 1000.0, "pos": {"BTC": {"size": 0.0385, "avg_px": 80000.0, "n_fills": 1},
                                           "ETH": {"size": 0.1, "avg_px": 2400.0, "n_fills": 1}}})
    hl.restore({"capital": 1000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1},
                                           "ETH": {"size": -0.1, "avg_px": 2400.0, "n_fills": 1}}})
    ctl.plans["BTC"] = MarketPlan(1, 0.0385 * 80000.0, 0.0385, clock() - 10 * H)
    ctl.plans["ETH"] = MarketPlan(0, 0.0, 0.0, clock() - 1 * H)              # ETH is being exited (its book is whole)
    for s in ctl.markets:
        if s not in ("BTC", "ETH"):
            ctl.plans[s] = MarketPlan(0, 0.0, 0.0, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "BTC", 80090.0)
    sent = Counter()
    orig = ctl.send

    async def counting(leg, ops, *a, **k):
        for op in ops:
            sent[(leg.name, type(op).__name__, getattr(op, "symbol", None))] += 1
        return await orig(leg, ops, *a, **k)

    ctl.send = counting
    await step(ctl, clock, txf, hlf, s=0.5, n=40)       # 20 s: past legging.max_s (10 s here)
    assert ctl.naked_usd("BTC") > ctl.tol("BTC")        # the naked the one-sided book keeps
    sent.clear()
    await step(ctl, clock, txf, hlf, s=0.5, n=120)      # the next minute
    places, cancels = sent[("txflow", "Place", "ETH")], sent[("txflow", "Cancel", "ETH")]
    assert cancels <= 2, (
        f"in one minute ETH's exit was placed {places} and cancelled {cancels} times on the primary ({places + cancels} "
        f"requests against a 60/min account budget) because BTC's hedge is naked on a one-sided book the legging guard "
        f"cannot trade (forced_flattens {ctl.ledger.forced_flattens})")
