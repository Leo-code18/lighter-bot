"""13 Dec, O2: an order that reaches a book with one side empty is measured at once. Its queue is the size resting at
its price on its own side (0 when that side is empty: it is the only order there), and the post-only check is decided
against the other side (empty: nothing to cross, it rests). Paper used to keep it unmeasured, taking no trade, until
both sides existed. During a resync (no snapshot yet) it still waits (papersim-5)."""
import pytest

from lbot.marketdata import Trade
from lbot.orders import Cancel, Place, _mint
from lbot.paper import PaperExchange
from conftest import set_book


def run_now(coro):
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value
    raise RuntimeError("submit awaited")


def submit(px, *ops):
    return run_now(px.submit([_mint(op) for op in ops]))


def sell(price, size, tid=1):
    """A taker sell (hits bids)."""
    return Trade("BTC", tid, price, size, 0, False, 11, 7)


def buy(price, size, tid=1):
    """A taker buy (lifts asks)."""
    return Trade("BTC", tid, price, size, 0, True, 7, 11)


@pytest.fixture
def px(feed, clock):
    p = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)
    p.events = []
    p.on_order_event = lambda ev, o, d: p.events.append((ev, o.cid, d))
    return p


def land(px, clock, *ops):
    submit(px, *ops)
    clock.advance(0.5)
    px.advance(clock.t)


def test_bid_on_a_book_without_asks_is_measured_and_fills_behind_its_queue(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0), (79999.0, 2.0)], [], clock.t, nonce=2)
    land(px, clock, Place("BTC", False, 80000.0, 0.001, 1))
    o = px.order(1)
    assert o.status == "open" and 1 not in px._unmeasured and o.queue_ahead == pytest.approx(1.0)
    px.on_trades("BTC", [sell(80000.0, 0.6, tid=1)])
    assert not px.fills and o.queue_ahead == pytest.approx(0.4)
    px.on_trades("BTC", [sell(80000.0, 0.6, tid=2)])
    assert [(f.size, f.price, f.maker) for f in px.fills] == [(0.001, 80000.0, True)]


def test_ask_on_a_book_without_asks_is_the_only_order_there(px, clock, feed):
    """Its own side is empty: queue 0. The bids are below it, so it does not cross."""
    set_book(feed, "BTC", [(80000.0, 1.0)], [], clock.t, nonce=2)
    land(px, clock, Place("BTC", True, 80003.0, 0.001, 1))
    o = px.order(1)
    assert o.status == "open" and 1 not in px._unmeasured and o.queue_ahead == 0.0
    px.on_trades("BTC", [buy(80003.0, 0.5)])
    assert [f.size for f in px.fills] == [0.001]


def test_ask_on_a_book_without_asks_that_crosses_the_bid_is_refused(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [], clock.t, nonce=2)
    land(px, clock, Place("BTC", True, 80000.0, 0.001, 1))
    assert px.order(1) is None and px.post_only_rejects == 1
    assert ("rejected", 1, "post-only would cross") in px.events


def test_bid_on_a_book_without_bids_is_the_only_order_there_unless_it_crosses(px, clock, feed):
    set_book(feed, "BTC", [], [(80001.0, 1.0)], clock.t, nonce=2)
    land(px, clock, Place("BTC", False, 79990.0, 0.001, 1), Place("BTC", False, 80001.0, 0.001, 2))
    assert px.order(1).status == "open" and px.order(1).queue_ahead == 0.0 and 1 not in px._unmeasured
    assert px.order(2) is None and px.post_only_rejects == 1
    px.on_trades("BTC", [sell(79990.0, 0.5)])
    assert [f.size for f in px.fills] == [0.001]


def test_order_that_waited_out_a_resync_is_measured_by_a_one_sided_snapshot(px, clock, feed):
    """papersim-5 unchanged while no snapshot has come; the first snapshot, even one-sided, measures it."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.1)
    feed.books["BTC"].reset()
    clock.advance(0.3)
    px.advance(clock.t)
    assert 1 in px._unmeasured
    px.on_trades("BTC", [sell(80000.0, 5.0, tid=1)])          # still resyncing: takes nothing
    assert not px.fills and 1 in px._unmeasured
    set_book(feed, "BTC", [(80000.0, 1.0)], [], clock.t, nonce=7)
    px.on_book("BTC")
    assert 1 not in px._unmeasured and px.order(1).queue_ahead == pytest.approx(1.0)
    px.on_trades("BTC", [sell(80000.0, 1.5, tid=2)])
    assert [f.size for f in px.fills] == [0.001]


def test_order_landing_after_a_gap_still_waits(px, clock, feed):
    """A nonce gap (the book keeps its stale levels, nonce None) is a resync too: the order is not measured on it."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    feed.books["BTC"].nonce = None
    clock.advance(0.5)
    px.advance(clock.t)
    assert 1 in px._unmeasured
    px.on_trades("BTC", [sell(80000.0, 5.0)])
    assert not px.fills


def test_flight_cut_is_recorded_on_a_one_sided_book(px, clock, feed):
    """paper2-1 on a one-sided book: a drop of our level seen while the order travels is a cut, so the trade message
    behind it does not shorten the queue a second time once the order rests (never looser than before)."""
    set_book(feed, "BTC", [(80000.0, 1.0)], [], clock.t, nonce=2)
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.1)
    feed.books["BTC"].apply({"begin_nonce": 2, "nonce": 3, "bids": [{"price": "80000.0", "size": "0.40000"}],
                             "asks": []}, clock.t)
    px.on_book("BTC")
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1).queue_ahead == pytest.approx(0.4)
    px.on_trades("BTC", [sell(80000.0, 0.6, tid=1)])          # the trade the book already showed
    assert not px.fills and px.order(1).queue_ahead == pytest.approx(0.4)


def test_cancel_of_an_order_on_a_one_sided_book_clears_it(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [], clock.t, nonce=2)
    land(px, clock, Place("BTC", False, 80000.0, 0.001, 1))
    land(px, clock, Cancel("BTC", 1))
    assert px.order(1) is None and not px._unmeasured and not px._rested_at
