"""13 Dec, O3: two messages of one connection that reach the venue at the same instant are handled in the order they
were sent. An order is always sent before its cancel or Modify, so a tie goes to the order: an IOC executes and its
cancel then finds nothing; a post-only order is checked against the book, and the cancel or Modify finds what is
left. (Paper used to settle an IOC and its cancel with equal latencies for the cancel: the hedge leg's IOC was
dropped unexecuted.)"""
import pytest

from lbot.paper import PaperExchange
from lbot.marketdata import Trade
from lbot.orders import Cancel, Modify, Place, _mint
from conftest import set_book


def run_now(coro):
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value
    raise RuntimeError("submit awaited")


def submit(px, *ops):
    return run_now(px.submit([_mint(op) for op in ops]))


def make(feed, clock, lat_place=0.3, lat_cancel=0.3, lat_taker=0.3):
    p = PaperExchange(feed, feed.specs, 500.0, lat_place, lat_cancel, 0.0, clock=clock, latency_taker_s=lat_taker)
    p.events = []
    p.on_order_event = lambda ev, o, d: p.events.append((ev, o.cid, d))
    return p


# ------------------------------------------------------------------ IOC and cancel


def test_ioc_and_its_cancel_in_one_request_with_equal_latencies_execute_the_ioc(feed, clock):
    """The hedge leg: IOC and cancel both take 0.3 s. The IOC was sent first, so it executes; the cancel finds
    nothing."""
    px = make(feed, clock)
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc", tag="hedge"), Cancel("BTC", 1))
    clock.advance(0.3)
    px.advance(clock.t)
    assert [(f.size, f.price, f.maker) for f in px.fills] == [(0.001, 80001.0, False)]
    assert px.order(1) is None and px.pos_units("BTC") == pytest.approx(0.001)
    assert [e for e in px.events if e[0] == "ioc-done"] == [("ioc-done", 1, "filled 0.001000 of 0.001000")]


def test_ioc_and_a_later_cancel_that_land_together_execute_the_ioc(feed, clock):
    """IOC 0.4 s, cancel sent 0.1 s later with 0.3 s: both land at +0.4. Also when advance runs only later."""
    px = make(feed, clock, lat_taker=0.4)
    submit(px, Place("BTC", True, 79999.0, 0.001, 1, tif="ioc"))
    clock.advance(0.1)
    submit(px, Cancel("BTC", 1))
    clock.advance(1.0)
    px.advance(clock.t)
    assert [(f.size, f.price) for f in px.fills] == [(0.001, 80000.0)]
    assert not px.orders


def test_cancel_that_lands_first_still_stops_the_ioc(feed, clock):
    """Unchanged: a cancel that arrives strictly earlier (0.3 s against the IOC's 0.4 s) drops it."""
    px = make(feed, clock, lat_taker=0.4)
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc"), Cancel("BTC", 1))
    clock.advance(1.0)
    px.advance(clock.t)
    assert not px.fills and not px.orders


# ------------------------------------------------------------------ post-only order and cancel


def test_post_only_and_its_cancel_landing_together_are_checked_first(feed, clock):
    """A bid at 80001 crosses the 80001 ask. Placed and cancelled in one request with equal latencies, the venue
    refuses it as post-only (the order came first); paper used to drop it silently at the cancel."""
    px = make(feed, clock)
    submit(px, Place("BTC", False, 80001.0, 0.001, 1), Cancel("BTC", 1))
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1) is None and px.post_only_rejects == 1
    assert ("rejected", 1, "post-only would cross") in px.events
    assert not px._unopened and not px._seen


def test_post_only_and_its_cancel_landing_together_never_fill(feed, clock):
    """It opens and is cancelled at the same instant: nothing can trade in between."""
    px = make(feed, clock)
    submit(px, Place("BTC", False, 80000.0, 0.001, 1), Cancel("BTC", 1))
    clock.advance(0.3)
    px.on_trades("BTC", [Trade("BTC", 1, 80000.0, 5.0, 0, False, 11, 7)])
    assert not px.fills and not px.orders and px.post_only_rejects == 0
    assert not [e for e in px.events if e[0] == "open"]


# ------------------------------------------------------------------ order and its Modify


def test_place_and_modify_landing_together_check_the_place_first(feed, clock):
    """Place at 80001 (crosses the ask) and a Modify to 80000 in one request: both land at +0.3. The venue refuses
    the Place as post-only and the Modify finds nothing; paper used to move it first and rest it at 80000."""
    px = make(feed, clock)
    submit(px, Place("BTC", False, 80001.0, 0.001, 1), Modify("BTC", 1, 80000.0, 0.001, False))
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1) is None and px.post_only_rejects == 1
    assert not px._pending_mod and not px._seen_mod


def test_place_and_modify_that_do_not_cross_end_where_the_modify_puts_them(feed, clock):
    """Unchanged: a Place at 79999 and a Modify to 80000 landing together rest at 80000 behind the 1.0 there."""
    px = make(feed, clock)
    submit(px, Place("BTC", False, 79999.0, 0.001, 1), Modify("BTC", 1, 80000.0, 0.001, False))
    clock.advance(0.3)
    px.advance(clock.t)
    o = px.order(1)
    assert o is not None and o.status == "open" and o.price == 80000.0
    assert o.queue_ahead == pytest.approx(1.0) and px.post_only_rejects == 0


def test_modify_that_lands_after_the_place_still_checks_its_new_price(feed, clock):
    """Unchanged: a Modify into the ask is refused when it re-queues (the Place itself was fine)."""
    px = make(feed, clock, lat_place=0.3, lat_cancel=0.5)
    submit(px, Place("BTC", False, 80000.0, 0.001, 1), Modify("BTC", 1, 80001.0, 0.001, False))
    clock.advance(1.0)
    px.advance(clock.t)
    assert px.order(1) is None and px.post_only_rejects == 1
