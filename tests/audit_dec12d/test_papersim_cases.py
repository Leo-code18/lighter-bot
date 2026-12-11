"""Audit 12 Dec (round 3), area papersim: the broken invariants found by the seeded random simulation in
test_papersim_fuzz.py, each shrunk to a small deterministic case. Every test here FAILS on HEAD (aud3-dec12)."""
import pytest

from lbot.marketdata import Trade
from lbot.orders import Cancel, CancelAll, Modify, Place, _mint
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


def T(price, size, taker_buy, tid=1, acct=11):
    return Trade("BTC", tid, price, size, 0, taker_buy, 7 if taker_buy else acct, acct if taker_buy else 7)


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def go_long(px, clock, size=0.001):
    """A long of `size` BTC from a filled post-only bid at 80000 (queue 1.0 ahead of it, then a 1.0 + size sell)."""
    submit(px, Place("BTC", False, 80000.0, size, 900))
    clock.advance(0.5)
    px.advance(clock.t)
    px.on_trades("BTC", [T(80000.0, 1.0 + size, False, tid=900)])
    assert px.pos_units("BTC") == pytest.approx(size)


# ------------------------------------------------------------------ papersim-1: reduce-only is not held to the position

def test_resting_reduce_only_close_never_takes_the_position_through_zero(px, clock, feed):
    """Long 0.001. A reduce-only post-only close of 0.001 rests at 80001 (behind 1.0). The long is then closed by a
    reduce-only IOC (an unwind or the taker escalation). A buyer later lifts 80001 for 1.002: on the venue the
    resting reduce-only order can no longer trade (nothing is left to reduce; Lighter cancels or clamps it); paper
    sells another 0.001 and leaves the account SHORT 0.001, an unhedged position that no real exchange would open."""
    go_long(px, clock)
    submit(px, Place("BTC", True, 80001.0, 0.001, 1, tif="post_only", reduce_only=True, tag="exit"))
    clock.advance(0.5)
    px.advance(clock.t)
    submit(px, Place("BTC", True, 79990.0, 0.001, 2, tif="ioc", reduce_only=True, tag="unwind"))
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.pos_units("BTC") == pytest.approx(0.0)          # the IOC closed the long
    px.on_trades("BTC", [T(80001.0, 1.002, True, tid=2)])
    assert px.pos_units("BTC") == pytest.approx(0.0), "a reduce-only order took the position through zero"


def test_reduce_only_ioc_from_flat_opens_nothing(px, clock, feed):
    """Long 0.001; a resting reduce-only close fills first, then the reduce-only IOC sent for the same long arrives.
    The venue rejects or clamps it to zero; paper fills it and opens a short of 0.001."""
    go_long(px, clock)
    submit(px, Place("BTC", True, 80001.0, 0.001, 1, tif="post_only", reduce_only=True, tag="exit"))
    clock.advance(0.5)
    px.advance(clock.t)
    submit(px, Place("BTC", True, 79990.0, 0.001, 2, tif="ioc", reduce_only=True, tag="exit"))
    px.on_trades("BTC", [T(80001.0, 1.002, True, tid=2)])     # the resting close fills while the IOC travels
    assert px.pos_units("BTC") == pytest.approx(0.0)
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.pos_units("BTC") == pytest.approx(0.0), "a reduce-only IOC opened a position from flat"


# ------------------------------------------------------------------ papersim-2: an IOC on its way is dropped by a cancel

def test_ioc_that_reaches_the_venue_before_the_cancel_still_executes(px, clock, feed):
    """A taker IOC buy of 0.001 at 80002 (asks 1.0 at 80001) is sent at t; it reaches the venue at t + 0.4. A
    CancelAll (STOP file, fatal, cancel_all) is sent at t + 0.2 and lands at t + 0.5, after the IOC executed. By paper's
    own latencies the IOC fills (and on Lighter, whose transactions run in nonce order, it always fills: a cancel
    cannot stop an IOC sent before it). Review E made a post-only order in this position rest until its cancel lands;
    the IOC is left out, so paper drops it: the hedge (or unwind) never happens in paper."""
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc", tag="hedge"))
    clock.advance(0.2)
    submit(px, CancelAll(None))
    for _ in range(5):
        clock.advance(0.1)
        px.advance(clock.t)
    assert px.order(1) is None
    assert px.pos_units("BTC") == pytest.approx(0.001), "an IOC that reached the venue before its cancel never filled"


def test_ioc_cancelled_by_cid_after_it_arrived_still_executes(px, clock, feed):
    """The same with a single Cancel of the IOC's cid sent at t + 0.2 (it lands at t + 0.5, after the IOC's t + 0.4)."""
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc", tag="hedge"))
    clock.advance(0.2)
    submit(px, Cancel("BTC", 1))
    for _ in range(5):
        clock.advance(0.1)
        px.advance(clock.t)
    assert px.pos_units("BTC") == pytest.approx(0.001)


# ------------------------------------------------------------------ papersim-3: _pending_mod leaks

def test_pending_modify_of_an_order_refused_as_post_only_is_forgotten(px, clock, feed):
    """An order still on its way gets a Modify; when it arrives the ask has come down to its price, so it is refused
    as post-only and deleted. Its _pending_mod entry is never removed (on_book prunes the other per-order dicts, not
    this one; _drop_mod is not called on the post-only refusal), so it stays for the life of the process."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.1)
    submit(px, Modify("BTC", 1, 79999.0, 0.001, False))
    clock.advance(0.1)
    set_book(feed, "BTC", [(79999.0, 1.0)], [(80000.0, 1.0)], clock.t, nonce=2)   # the ask comes to our bid
    px.on_book("BTC")
    clock.advance(0.15)
    px.advance(clock.t)                                       # arrives at t + 0.3 and is refused (crosses)
    assert px.order(1) is None and px.post_only_rejects == 1
    clock.advance(5.0)
    px.advance(clock.t)
    px.on_book("BTC")
    assert not px.orders
    assert 1 not in px._pending_mod, "the Modify of a refused order is kept forever"


# ------------------------------------------------------------------ papersim-3: a cancelled IOC rests as a maker order

def test_ioc_cancelled_on_its_way_never_fills_as_a_resting_maker(px, clock, feed):
    """Found by the fuzz (seed 30, SOL): an IOC buy at 80002 (it crosses the 80001 ask) is cancelled while on its
    way (Cancel at t + 0.2 lands at t + 0.5; the IOC arrives at t + 0.4). An IOC never rests on the book. Paper never
    runs it as a taker (papersim-2) but, from t + 0.4 until the cancel lands, matches it in on_trades as a RESTING
    order with no queue: a seller hitting the 80000 bid is 'through' our 80002 bid and fills it in full, as a maker,
    at 80002 (2 ticks above the market's best bid), ignoring reduce-only and the post-only rule."""
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc", reduce_only=True, tag="hedge"))
    clock.advance(0.2)
    submit(px, Cancel("BTC", 1))
    clock.advance(0.25)                                       # t + 0.45: arrived, cancel not landed yet
    px.on_trades("BTC", [T(80000.0, 0.5, False, tid=5)])
    makers = [f for f in px.fills if f.cid == 1 and f.maker]
    assert not makers, f"an IOC filled as a resting maker order: {makers}"


# ------------------------------------------------------------------ papersim-5: an order that lands during a book resync

def test_order_arriving_while_the_book_resyncs_joins_behind_the_level(px, clock, feed):
    """A post-only bid at 80000 (1.0 already queued there) is on its way when the data socket reconnects
    (LighterFeed.run resets every book; ready is False until the new snapshot). The order arrives in that gap:
    _activate measures no queue (queue_ahead stays 0, its default) and skips the post-only check. When the snapshot
    comes back showing the same 1.0 at 80000, on_book only ever LOWERS a queue, so the order stays at the front:
    the next 0.5 sell at 80000 fills it, where on the venue 1.0 was still ahead of it. Looser than the exchange."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.1)
    feed.books["BTC"].reset()                                 # reconnect: books cleared, not ready
    clock.advance(0.3)
    px.advance(clock.t)                                       # the order arrives while the book is empty
    clock.advance(0.5)
    set_book(feed, "BTC", [(80000.0, 1.0), (79999.0, 2.0)], [(80001.0, 1.0), (80002.0, 2.0)], clock.t, nonce=5)
    px.on_book("BTC")                                         # the new snapshot: 1.0 still ahead of us
    px.on_trades("BTC", [T(80000.0, 0.5, False, tid=7)])
    assert px.pos_units("BTC") == pytest.approx(0.0), "a 0.5 sell filled us behind 1.0 of queue"


# ------------------------------------------------------------------ papersim-6: a cut outlives a trade paper-3 skips

def TS(price, size, taker_buy, tid, ts_s, acct=11):
    return Trade("BTC", tid, price, size, int(round(ts_s * 1000)), taker_buy, 7 if taker_buy else acct,
                 acct if taker_buy else 7)


def test_cut_of_a_trade_that_executed_before_we_rested_does_not_swallow_the_next_trade(px, clock, feed):
    """Skew learnt (0.2 s, so no tolerance). An ask at 80050 is sent at t (0.5 queued there); at t + 0.1 the book
    shows the level at 0.2: trade X (0.3) executed at venue time t - 0.15 (t + 0.05 on our clock), and the drop is
    recorded as a cut for the order on its way. The order rests at t + 0.3, queue measured as 0.2 (X already gone).
    X's own trade message comes late, at t + 0.35: paper-3 rightly skips it (it executed before we rested), but
    nothing then takes its cut. At t + 1.0 trade Y (0.25 at 80050, executed after we rested) arrives: on the venue
    it takes the 0.2 ahead of us and fills our 0.001. Paper lets X's stale cut swallow Y whole (no fill, queue
    still 0.2). The 05:13 change made a trade message that arrives while the order travels use up its own cut "so
    it no longer swallows the first real fill"; one that arrives just after the order rested still does."""
    for i in range(20):                                       # learn the skew: 0.2 s lag, trades far from us
        px.on_trades("BTC", [TS(80001.0, 0.0002, True, 1000 + i, clock.t - 0.2, acct=9)])
        clock.advance(5.0)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t, nonce=10)
    px.on_book("BTC")
    t = clock.t
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=11)
    px.on_book("BTC")
    clock.advance(0.2)
    px.advance(clock.t)
    assert px.order(1).status == "open" and px.order(1).queue_ahead == pytest.approx(0.2)
    clock.advance(0.05)
    px.on_trades("BTC", [TS(80050.0, 0.3, True, 1, t - 0.15)])      # X, late; executed before we rested
    assert px.pos_units("BTC") == 0
    clock.t = t + 1.0
    px.on_trades("BTC", [TS(80050.0, 0.25, True, 2, t + 0.8)])      # Y, executed after we rested
    assert px.pos_units("BTC") == pytest.approx(-0.001), \
        f"Y was swallowed by X's stale cut; queue still {px.order(1).queue_ahead if px.order(1) else None}"
