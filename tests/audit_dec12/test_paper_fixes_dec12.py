"""Fixes of the 12 Dec audit, area paper (paper-1..4) and feeds-2: the neighbouring cases that must keep working.
The audit's own failing tests are in test_paper_fill_model.py and test_feeds_audit.py."""
import asyncio

import pytest

from lbot.dn_app import PAPER_EAT_S, DnApp, DnPaperExchange
from lbot.marketdata import Trade
from lbot.orders import Fill, Place, _mint
from lbot.paper import BOOK_FIRST_S, TRADE_TS_TOL_S, PaperExchange
from lbot.strategies import dn_config as dncfg
from conftest import set_book
from dn_fixtures import make_cfg


def T(price, size, taker_buy, tid=1, ts_ms=0, acct=1):
    """A trade; `acct` is the taker's account (bid account for a buyer, ask account for a seller)."""
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, acct if taker_buy else 2, 2 if taker_buy else acct)


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def place(px, clock, is_ask, price, size, cid=1, wait=0.4):
    asyncio.run(px.submit([_mint(Place("BTC", is_ask, price, size, cid))]))
    clock.advance(wait)
    px.advance(clock.t)


# ---------------------------------------------------------------- paper-1: through-fill capped by what reached us

def test_paper1_a_sweep_entirely_through_our_price_still_fills_us_in_full(px, clock):
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80055.0, 0.0006, True, tid=2), T(80060.0, 0.0006, True, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_paper1_better_priced_size_then_a_trade_at_our_price(px, clock):
    place(px, clock, True, 80050.0, 0.001)                  # nothing queued at 80050
    px.on_trades("BTC", [T(80045.0, 0.0006, True, tid=2), T(80050.0, 0.0004, True, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(-0.0004)


def test_paper1_another_takers_better_priced_trade_does_not_cut_this_taker(px, clock):
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80045.0, 0.0006, True, tid=2, acct=5), T(80060.0, 0.002, True, tid=3, acct=6)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_paper1_two_of_our_orders_share_what_the_taker_had_left(px, clock):
    place(px, clock, True, 80050.0, 0.001, cid=1, wait=0.0)
    place(px, clock, True, 80055.0, 0.001, cid=2)
    px.on_trades("BTC", [T(80045.0, 0.0006, True, tid=2), T(80060.0, 0.0012, True, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(-0.0012)    # 0.0012 reached our prices, not 0.0018, not 0.002


def test_paper1_size_given_to_the_queue_ahead_of_us_does_not_fill_us(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80001.0, 1.0), (80050.0, 0.3)], clock.t)
    place(px, clock, True, 80050.0, 0.5)
    assert px.order(1).queue_ahead == pytest.approx(0.3)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=2), T(80060.0, 0.4, True, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(-0.4)       # 0.7 bought at or through 80050, 0.3 of it ahead of us


def test_paper1_seller_side_mirror(px, clock):
    place(px, clock, False, 79950.0, 0.001)
    px.on_trades("BTC", [T(79955.0, 0.0006, False, tid=2), T(79940.0, 0.0004, False, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(0.0004)


# ---------------------------------------------------------------- paper-2: a book cut is not taken twice

def test_paper2_trade_first_then_book_keeps_todays_result(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80050.0, 0.3, True)])
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)
    px.on_book("BTC")
    assert px.order(1).queue_ahead == pytest.approx(0.2) and px.pos_units("BTC") == 0
    px.on_trades("BTC", [T(80050.0, 0.25, True, tid=2)])     # 0.05 past the queue fills us
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_paper2_book_first_then_the_next_trade_still_reaches_us(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    place(px, clock, True, 80050.0, 0.001)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)
    px.on_book("BTC")
    px.on_trades("BTC", [T(80050.0, 0.3, True)])             # the trade the book already showed
    assert px.order(1).queue_ahead == pytest.approx(0.2) and px.pos_units("BTC") == 0
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=2)])      # a new one: 0.2 ahead, then us
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_paper2_part_of_the_trade_already_in_the_book(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    place(px, clock, True, 80050.0, 0.001)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.4)], clock.t, nonce=2)
    px.on_book("BTC")
    px.on_trades("BTC", [T(80050.0, 0.3, True)])
    assert px.order(1).queue_ahead == pytest.approx(0.2) and px.pos_units("BTC") == 0


def test_paper2_a_cut_by_cancels_expires(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    place(px, clock, True, 80050.0, 0.001)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)   # 0.3 cancelled, no trade
    px.on_book("BTC")
    clock.advance(BOOK_FIRST_S + 0.5)
    px.on_trades("BTC", [T(80050.0, 0.3, True)])             # long after: an ordinary trade, 0.1 past the queue
    assert px.pos_units("BTC") == pytest.approx(-0.001)
    assert not px._book_cut


# ---------------------------------------------------------------- paper-3: venue timestamps, with a tolerance

def ms(t):
    return int(t * 1000)


def test_paper3_a_trade_after_the_order_rested_fills_it(px, clock):
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80060.0, 1.0, True, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_paper3_clock_skew_inside_the_tolerance_still_fills(px, clock):
    place(px, clock, True, 80050.0, 0.001)
    active = px.order(1).active_at
    px.on_trades("BTC", [T(80060.0, 1.0, True, ts_ms=ms(active - TRADE_TS_TOL_S + 0.2))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_paper3_timestamps_in_seconds_are_read_as_seconds(px, clock):
    t0 = clock.t
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80060.0, 1.0, True, ts_ms=int(t0 - 5))])    # seconds, 5 s before the order: skipped
    assert px.pos_units("BTC") == 0
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=int(clock.t) + 1)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


# ---------------------------------------------------------------- paper-4: eat_s on every pair venue

def two_iocs(ex, clock):
    """Two 0.8 IOC sells into bids 1.0 @ 80000, 2.0 @ 79999: the size the two took at 80000 (one fill per IOC, at
    its average price)."""
    ex.book.apply(Fill("BTC", False, 79000.0, 1.6, 0.0, 0))            # long 1.6 to unwind reduce-only
    for cid in (7, 8):
        asyncio.run(ex.submit([_mint(Place("BTC", True, 79990.0, 0.8, cid, "ioc", True, "unwind"))]))
        clock.advance(1.0)
        ex.advance(clock.t)
    assert [f.size for f in ex.fills[-2:]] == pytest.approx([0.8, 0.8])
    return sum(f.size * (f.price - 79999.0) for f in ex.fills[-2:])     # each unit at 80000 adds 1


def app(primary, eat_s=None, venue="lighter"):
    a = DnApp.__new__(DnApp)
    a.cfg, a.primary, a.venue = dncfg.default_config(), primary, venue
    if eat_s is not None:
        a.cfg["paper"]["eat_s"] = eat_s
    return a


@pytest.mark.parametrize("primary", ["lighter", "txflow", "dydx"])
def test_paper4_lighter_paper_venues_eat_what_an_ioc_took(feed, clock, primary):
    ex = app(primary)._lighter_paper("rh", feed, feed.specs, 500.0, {"BTC": 0.012, "ETH": 0.012, "SOL": 0.024},
                                     (0.0, 0.0))
    ex.clock = clock
    assert isinstance(ex, DnPaperExchange) and ex.eat_s == PAPER_EAT_S == 30.0
    assert two_iocs(ex, clock) == pytest.approx(1.0)        # the 1.0 at 80000 once; the rest from 79999


def test_paper4_hyperliquid_hedge_paper_eats_too(feed, clock):
    a = app("txflow", venue="hyperliquid")
    a.hl_feed = feed
    ex = a._hedge_paper(feed.specs, 500.0, {"BTC": 0.012, "ETH": 0.012, "SOL": 0.024})
    assert ex.eat_s == PAPER_EAT_S


def test_paper4_eat_s_comes_from_the_config_and_0_turns_it_off(feed, clock):
    assert app("lighter", eat_s=5.0)._eat_s() == 5.0
    ex = app("lighter", eat_s=0)._lighter_paper("rh", feed, feed.specs, 500.0, {"BTC": 0.012}, (0.0, 0.0))
    ex.clock = clock
    assert two_iocs(ex, clock) == pytest.approx(1.6)        # the core walk, as before the fix


@pytest.mark.parametrize("bad", [-1.0, "30", True, float("nan"), float("inf")])
def test_paper4_eat_s_must_be_seconds(tmp_path, bad):
    cfg = make_cfg(tmp_path)
    cfg["paper"]["eat_s"] = bad
    with pytest.raises(Exception, match="paper.eat_s"):
        dncfg.validate_dn(cfg)
    cfg["paper"]["eat_s"] = 12.5
    dncfg.validate_dn(cfg)


def test_paper4_txflow_primary_paper_keeps_its_liquidation_distance(feed, clock):
    """The TxFlow primary leg is now a DnPaperExchange (for eat_s): one mmr for every market must give the same
    liquidation distance as the core PaperExchange with that mmr."""
    core = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, mmr=0.024)
    dn = DnPaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock,
                         mmr_by_sym={s: 0.024 for s in feed.specs})
    for ex in (core, dn):
        ex.book.apply(Fill("BTC", False, 80000.0, 0.01, 0.0, 0))
        ex.book.apply(Fill("ETH", True, 2400.0, 0.2, 0.0, 0))
    assert dn.liq_distance_pct("BTC") == pytest.approx(core.liq_distance_pct("BTC"))
    assert dn.liq_distance_pct("ETH") == pytest.approx(core.liq_distance_pct("ETH"))
    assert dn.mmr == core.mmr
