"""Review D of fix-d (13 Dec audit 5), csafe-3: the urgent (taker) deleverage now skips a market whose hedge book is
missing a side. Nothing ends that wait. Under 8c1133b a one-sided book took the hedge venue down: the urgent branch
waited too, but the outage guard flattened the reachable (primary) leg after outage.flatten_after_min (60 min).
Since c9979b1 the venue stays up, so the outage guard never fires; the delever stall clear (4 x maker_wait_s) only
starts the same skipped deleverage again. When the PRIMARY is the leg near liquidation, the one trim that helps it is
held for as long as the hedge book stays one-sided (a closed stock market's quote can stay pulled for hours), and
the venue's liquidation of the primary would leave the whole hedge leg naked anyway.

Paper exchanges and a fake clock only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step                   # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0


def _one_sided(feed, sym, bid, size=50.0):
    """A book update that leaves `sym` with bids and no asks: connected, fresh, nonce in sequence."""
    sp = feed.specs[sym]
    feed._n += 1
    feed.books[sym].snapshot({"bids": [{"price": f"{bid:.{sp.price_dec}f}", "size": f"{size:.{sp.size_dec}f}"}],
                              "asks": [], "nonce": feed._n}, feed.clock())
    feed.last_msg = feed.clock()


async def test_review_d_urgent_trim_of_the_primary_at_risk_waits_with_no_end_on_a_one_sided_hedge_book(tmp_path):
    clock = Clock()
    # T fixed at 25% (min = max), so the breach does not fade with the 1 h move while the test runs
    cfg = make_cfg(tmp_path, deleverage={"min_pct": 25.0, "max_pct": 25.0, "entry_headroom": 1.25})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    # the PRIMARY is the leg near liquidation: $6,400 long on $1,000 (about 14.4%, under 0.6 x T); the hedge leg has
    # $3,000 behind its short (about 45%)
    tx.restore({"capital": 1000.0, "pos": {"BTC": {"size": 0.08, "avg_px": 80000.0, "n_fills": 1}}})
    hl.restore({"capital": 3000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.08 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "BTC", 80090.0)                  # the hedge venue's BTC asks are pulled before any trim
    await step(ctl, clock, txf, hlf, n=4)
    assert ctl.delever is not None and ctl.delever["urgent"], ctl.delever
    assert ctl.venue_up(ctl.hl)                      # since c9979b1: not down, so the outage guard never counts
    lim = cfg["dn"]["outage"]["flatten_after_min"] * 60.0
    await step(ctl, clock, txf, hlf, s=10.0, n=int(lim / 10) + 30)      # 65 minutes of a one-sided hedge book
    pos = tx.pos_units("BTC")
    assert abs(pos) < 0.08 - 1e-9 or ctl.urgent_flatten or ctl.flattening, (
        f"after {lim / 60 + 5:.0f} min the primary leg near liquidation (distance "
        f"{tx.liq_distance_pct('BTC'):.1f}% < 0.6 x T) is still {pos:+.4f} BTC: the urgent trim skips it while the "
        f"hedge book is one-sided, nothing escalates (venue up={ctl.venue_up(ctl.hl)}, urgent_flatten="
        f"{ctl.urgent_flatten}), and 8c1133b flattened it after flatten_after_min")


async def test_review_d_the_one_sided_trim_log_names_only_a_market_that_needs_a_trim(tmp_path, caplog):
    """The CRITICAL line is said before the market's trim is sized: a market that holds nothing (an exited market of a
    two-market run) whose hedge book is one-sided reads 'needs a taker trim', and the one shared throttle then hides
    for a minute the market that really waits."""
    clock = Clock()
    cfg = make_cfg(tmp_path, deleverage={"min_pct": 25.0, "max_pct": 25.0, "entry_headroom": 1.25})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    tx.restore({"capital": 1000.0, "pos": {"BTC": {"size": 0.08, "avg_px": 80000.0, "n_fills": 1}}})
    hl.restore({"capital": 1000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.08 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "ETH", 2402.6)                   # ETH holds nothing; its hedge book has no asks
    caplog.set_level("CRITICAL", logger="lbot.dn")
    await step(ctl, clock, txf, hlf, n=4)
    assert ctl.delever is not None and ctl.delever["urgent"], ctl.delever
    said = [r.getMessage() for r in caplog.records if "one-sided" in r.getMessage()]
    assert not any("trim of ETH" in m for m in said), (
        f"ETH holds nothing (primary {tx.pos_units('ETH')}, hedge {hl.pos_units('ETH')}) yet the log says {said}")
