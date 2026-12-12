"""Skeptic check of jrnl-1 (13 Dec): the short-moment harm on the HEDGE venue.

A one-sided book in a market that is NOT held (SOL) on the hedge venue should only block SOL. Here it blocks the
hedge of a held, fully quoted market (BTC). Control: the same naked BTC net with SOL's hedge book two-sided is
hedged on the next ticks.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step     # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan            # noqa: E402

H = 3600.0


def _pin(ctl, sym, units, px):
    for s in ctl.markets:
        u = units if s == sym else 0.0
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * px, u, ctl.clock() - 10 * H)
    ctl._plan = lambda now: None


def _one_sided(feed, sym, bid, size=50.0):
    sp = feed.specs[sym]
    feed._n += 1
    feed.books[sym].snapshot({"bids": [{"price": f"{bid:.{sp.price_dec}f}", "size": f"{size:.{sp.size_dec}f}"}],
                              "asks": [], "nonce": feed._n}, feed.clock())
    feed.last_msg = feed.clock()


async def _run(tmp_path, one_sided: bool):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    tx.restore({"capital": tx.capital, "pos": {"BTC": {"size": 0.003, "avg_px": 80000.0, "n_fills": 1}}})
    hl.restore({"capital": hl.capital, "pos": {"BTC": {"size": -0.003, "avg_px": 80090.0, "n_fills": 1}}})
    _pin(ctl, "BTC", 0.004, 80000.0)
    await step(ctl, clock, txf, hlf, n=3)
    assert ctl.venue_up(ctl.tx) and ctl.venue_up(ctl.hl)
    if one_sided:
        _one_sided(hlf, "SOL", 100.11)                  # hedge venue, SOL unheld, asks pulled
    # a primary fill arrives: BTC primary now 0.004 against a 0.003 hedge (0.001 BTC, $80 naked)
    tx.restore({"capital": tx.capital, "pos": {"BTC": {"size": 0.004, "avg_px": 80000.0, "n_fills": 2}}})
    await step(ctl, clock, txf, hlf, s=0.5, n=8)       # 4 s: well inside legging.max_s (10 s)
    return ctl, tx, hl


async def test_jrnl_skeptic_control_two_sided_hedges_btc(tmp_path):
    ctl, tx, hl = await _run(tmp_path, one_sided=False)
    assert tx.pos_units("BTC") + hl.pos_units("BTC") == pytest.approx(0.0, abs=1e-9)


async def test_jrnl_skeptic_unheld_one_sided_hedge_book_blocks_btc_hedge(tmp_path):
    ctl, tx, hl = await _run(tmp_path, one_sided=True)
    assert tx.pos_units("BTC") + hl.pos_units("BTC") == pytest.approx(0.0, abs=1e-9), (
        f"SOL's one-sided hedge book (SOL not held) blocked BTC's hedge: hedge venue up={ctl.venue_up(ctl.hl)}, "
        f"BTC net {tx.pos_units('BTC') + hl.pos_units('BTC'):+.4f}")
