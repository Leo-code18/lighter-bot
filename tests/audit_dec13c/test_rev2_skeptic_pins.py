"""rev2 skeptic (13 Dec, review of 4ac595b): pins that must KEEP passing once rev2-1 and rev2-2 are fixed. Each passes
today; each fails if the fix goes too far.

rev2-1 (the legging guard churns other markets' exits while a hedge is naked on a one-sided book): the fix must stop the
place/cancel loop, but must not (a) stop keeping every market's entries blocked while that leg stays naked, or (b) stop
the naked from closing once the hedge book is whole again.

rev2-2 (the one-sided bound cuts the primary when the primary is not the leg at risk): the fix must still cut when the
PRIMARY account is at risk through its joint reading (two markets held, cross margined), even though the cut market's
own reading is far above T. A fix that looks only at the cut market's own distance would hold that cut back.

Paper exchanges and a fake clock only."""
import sys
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


async def test_rev2_skeptic_pin_a_naked_hedge_keeps_entries_blocked_and_closes_once_its_book_is_whole(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    tx.restore({"capital": 1000.0, "pos": {"BTC": {"size": 0.0385, "avg_px": 80000.0, "n_fills": 1},
                                           "ETH": {"size": 0.1, "avg_px": 2400.0, "n_fills": 1}}})
    hl.restore({"capital": 1000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1},
                                           "ETH": {"size": -0.1, "avg_px": 2400.0, "n_fills": 1}}})
    ctl.plans["BTC"] = MarketPlan(1, 0.0385 * 80000.0, 0.0385, clock() - 10 * H)
    ctl.plans["ETH"] = MarketPlan(0, 0.0, 0.0, clock() - 1 * H)
    for s in ctl.markets:
        if s not in ("BTC", "ETH"):
            ctl.plans[s] = MarketPlan(0, 0.0, 0.0, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "BTC", 80090.0)
    await step(ctl, clock, txf, hlf, s=0.5, n=40)                  # past legging.max_s (10 s here)
    assert ctl.naked_usd("BTC") > ctl.tol("BTC")
    for _ in range(4):                                             # 10 minutes later, still naked, still one-sided:
        await step(ctl, clock, txf, hlf, s=0.5, n=300)             # every market's entries stay blocked (no new risk
        assert "legging-cooldown" in ctl.entry_blockers("SOL", 0.1)   # while a leg is naked and cannot be cut)
    hlf.set("BTC", 80090.0, 80091.0)                               # the asks are back
    await step(ctl, clock, txf, hlf, s=0.5, n=20)
    assert ctl.naked_usd("BTC") <= ctl.tol("BTC"), "the hedge's excess must close once its book is whole"


async def test_rev2_skeptic_pin_the_bound_still_cuts_when_the_primary_is_at_risk_through_its_joint_reading(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, deleverage={"min_pct": 25.0, "max_pct": 25.0, "entry_headroom": 1.25})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    # the primary holds BTC and ETH, $6,400 each: BTC alone reads ~40% (far above T 25%), the account as a whole ~20%
    eth = 6400.0 / 2400.0
    tx.restore({"capital": 2713.6, "pos": {"BTC": {"size": 0.08, "avg_px": 80000.0, "n_fills": 1},
                                           "ETH": {"size": round(eth, 3), "avg_px": 2400.0, "n_fills": 1}}})
    hl.restore({"capital": 20000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1},
                                            "ETH": {"size": -round(eth, 3), "avg_px": 2400.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = {"BTC": 0.0385, "ETH": round(eth, 3)}.get(s, 0.0)    # BTC trimmed x0.48; ETH left as it is
        px = {"BTC": 80000.0, "ETH": 2400.0}.get(s, 1.0)
        ctl.plans[s] = MarketPlan(1 if u else 0, u * px, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "BTC", 80090.0)
    txf.touch()
    hlf.touch()
    own, joint = tx.liq_distance_pct("BTC"), ctl.leg_liq_pct(ctl.tx)
    assert own > 25.0 and joint is not None and joint < 25.0, (own, joint)
    lim = cfg["dn"]["outage"]["flatten_after_min"] * 60.0
    now = clock()
    ctl._one_sided_since["BTC"] = now - lim - 60.0
    ctl.delever = {"t": now, "r": 0.48, "urgent": True, "cost0": 0.0, "usd0": 12800.0}
    await ctl._trade(now)
    sent = [o for o in tx.live_orders("BTC") if o.tif == "ioc"]
    assert sent, (f"the primary account is {joint:.1f}% from liquidation as a whole (BTC alone {own:.1f}%), T 25%: "
                  f"after the bound the BTC primary must still be cut (it lowers the cross-margined account's maintenance)")
