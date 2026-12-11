"""Audit dec12b, area "exits": the paths that close positions (_unwind, the flatten, the legging guard)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step)

from dn_fixtures import Clock, build_pair, step                     # noqa: E402
from test_dn_pair_step import COARSE, one_market                     # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
from lbot.orders import Fill, Place                                 # noqa: E402


@pytest.fixture
def clock():
    return Clock()


def spy(ctl):
    sent = []
    real = ctl.send

    async def send(leg, ops, *a, **kw):
        sent.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = send
    return sent


def held(tx_ex, hl_ex, clock, tx_units, hl_units):
    t = clock()
    if tx_units:
        tx_ex.book.apply(Fill("BTC", tx_units < 0, 80000.0, abs(tx_units), t, 901))
    if hl_units:
        hl_ex.book.apply(Fill("BTC", hl_units < 0, 80090.0, abs(hl_units), t, 902))


@pytest.mark.parametrize("hl_units", [0.001, -0.001])
async def test_exits1_unwind_closes_a_position_of_exactly_the_venue_minimum_on_either_side(tmp_path, clock, hl_units):
    """A hedge-leg position of exactly min_base (0.001 on COARSE, which the venue takes at any price) must be closable
    by _unwind whichever side it is on. A LONG is refused by _unwind's own dust check: it values the size at its sell
    limit (14 bps under the mid) and compares that with min_base valued at the mid, with only 0.1% slack."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.0, hl_units)
    assert ctl.venue_takes(ctl.hl, "BTC", 0.001), "setup: the venue takes an order of exactly this size"
    sent = spy(ctl)
    await ctl._unwind(ctl.hl, "BTC", 0.001, why="test")
    places = [op for name, op in sent if name == ctl.hl.name and isinstance(op, Place)]
    assert len(places) == 1 and places[0].reduce_only and places[0].size == pytest.approx(0.001), \
        f"no unwind sent for a {'long' if hl_units > 0 else 'short'} of exactly the venue minimum"


FINE = {**COARSE, "BTC": MarketSpec("BTC", 0, 1, 4, 0.0001, 1.0)}    # a hedge venue with the primary's own grid


async def test_exits1_console_flatten_leaves_a_primary_long_of_one_minimum_order_open(tmp_path, clock):
    """Console `flatten` with the pair at exactly one minimum order (primary LONG 0.0001, hedge short 0.0001; both
    venues take 0.0001): the hedge short is bought back, the primary long is never sold (its _unwind is refused by the
    bot's own dust check), so the flatten ends with the primary leg open alone, unhedged, the bot paused."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=FINE)
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.0001, -0.0001)
    assert ctl.venue_takes(ctl.tx, "BTC", 0.0001), "setup: the primary venue takes one order of this size"
    pr = ctl.pair_risk
    pr.paused, pr.flatten = "flatten from console", True
    ctl._sync_halts()
    await step(ctl, clock, txf, hlf, n=40)
    assert ctl.flattening
    assert hl_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), "setup: the hedge short was closed"
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), \
        "the flatten left the primary long of one (tradable) minimum order open and unhedged"


async def test_exits3_unwind_of_exactly_one_minimum_order_sends_exactly_that(tmp_path, clock):
    """_unwind's minimum round-up mn = floor_sz(min_usd / px) + step adds a whole step even when min_usd / px is
    already on the grid (min_base binding: COARSE 0.001 = one step). Asked to cut 0.001 (a size the venue takes) from
    a hedge short of 0.004, it sends 0.002: twice the units asked, which leaves the pair off by a minimum order the
    other way."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.0, -0.004)
    assert ctl.venue_takes(ctl.hl, "BTC", 0.001) and 0.001 * 80091.0 >= ctl.min_usd(ctl.hl, "BTC", 80091.0) - 1e-9
    sent = spy(ctl)
    await ctl._unwind(ctl.hl, "BTC", 0.001, why="test")
    places = [op for name, op in sent if name == ctl.hl.name and isinstance(op, Place)]
    assert len(places) == 1
    assert places[0].size == pytest.approx(0.001), f"asked 0.001, sent {places[0].size}"
