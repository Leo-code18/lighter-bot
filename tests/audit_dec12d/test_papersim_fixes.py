"""12 Dec audit 3, papersim-1..6: the neighbouring cases of each fix, which must keep working (the failing cases
themselves are in test_papersim_cases.py and test_skeptic_papersim_flatten.py)."""
import pytest

from lbot.dn_app import DnPaperExchange
from lbot.marketdata import Trade
from lbot.orders import Cancel, Modify, Place, _mint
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


def T(price, size, taker_buy, tid=1, acct=11, ts_s=None):
    ts = 0 if ts_s is None else int(round(ts_s * 1000))
    return Trade("BTC", tid, price, size, ts, taker_buy, 7 if taker_buy else acct, acct if taker_buy else 7)


@pytest.fixture
def px(feed, clock):
    p = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)
    p.events = []
    p.on_order_event = lambda ev, o, d: p.events.append((ev, o.cid, d))
    return p


@pytest.fixture
def dpx(feed, clock):
    return DnPaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4,
                           mmr_by_sym={s: 0.012 for s in feed.specs}, eat_s=30.0)


def hold(px, size, avg=80000.0):
    """Put a position straight into the paper book (as a resumed run does)."""
    p = px.book.get("BTC")
    p.size, p.avg_px = size, avg


def rest_exit(px, clock, size, cid=1, price=80001.0, ro=True):
    """A post-only sell at 80001 (1.0 queued there) that has opened."""
    submit(px, Place("BTC", True, price, size, cid, tif="post_only", reduce_only=ro, tag="exit"))
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.order(cid).status == "open"


def per_order_records(px):
    return {k: v for k, v in {"_pending_mod": px._pending_mod, "_book_cut": px._book_cut, "_seen": px._seen,
                              "_seen_mod": px._seen_mod, "_mod_cut": px._mod_cut, "_unopened": px._unopened,
                              "_unmeasured": px._unmeasured}.items() if v}


# ------------------------------------------------------------------ papersim-1: what must still fill in full

def test_resting_reduce_only_close_of_exactly_the_position_fills_in_full(px, clock):
    hold(px, 0.001)
    rest_exit(px, clock, 0.001)
    px.on_trades("BTC", [T(80001.0, 1.5, True)])
    assert px.pos_units("BTC") == 0.0 and px.order(1) is None
    assert [f.size for f in px.fills] == [0.001]


@pytest.mark.parametrize("noisy", [0.014299999999999998, 0.014300000000000002])
def test_reduce_only_close_against_float_noise_fills_the_whole_order_and_leaves_no_dust(px, clock, noisy):
    """A position summed from fills carries float noise; a close of the nominal size fills in full (size on the
    grid), the position ends at exactly 0 and the order leaves no 1e-18 remainder resting."""
    hold(px, noisy)
    rest_exit(px, clock, 0.0143)
    px.on_trades("BTC", [T(80001.0, 1.5, True)])
    assert [f.size for f in px.fills] == [0.0143]
    assert px.pos_units("BTC") == 0.0 and px.order(1) is None and not px.orders


@pytest.mark.parametrize("noisy", [0.014299999999999998, 0.014300000000000002])
def test_reduce_only_ioc_against_float_noise_fills_in_full(px, clock, noisy):
    hold(px, noisy)
    submit(px, Place("BTC", True, 79990.0, 0.0143, 2, tif="ioc", reduce_only=True, tag="unwind"))
    clock.advance(0.5)
    px.advance(clock.t)
    assert [f.size for f in px.fills] == [0.0143] and px.pos_units("BTC") == 0.0


def test_hedge_leg_reduce_only_close_after_hedge_fills_closes_completely(dpx, clock):
    """The hedge leg (DnPaperExchange, mirror on): two hedge IOCs build the position, then a reduce-only IOC of the
    summed size closes it, in full and to exactly 0."""
    for cid, sz in ((1, 0.0042), (2, 0.0101)):
        submit(dpx, Place("BTC", False, 80002.0, sz, cid, tif="ioc", tag="hedge"))
        clock.advance(0.5)
        dpx.advance(clock.t)
    assert dpx.pos_units("BTC") == pytest.approx(0.0143)
    submit(dpx, Place("BTC", True, 79990.0, 0.0143, 3, tif="ioc", reduce_only=True, tag="hedge"))
    clock.advance(0.5)
    dpx.advance(clock.t)
    assert dpx.fills[-1].size == 0.0143 and dpx.pos_units("BTC") == 0.0


def test_reduce_only_ioc_larger_than_the_position_takes_only_the_position(px, dpx, clock):
    for ex in (px, dpx):
        hold(ex, 0.001)
        submit(ex, Place("BTC", True, 79990.0, 0.005, 2, tif="ioc", reduce_only=True, tag="unwind"))
    clock.advance(0.5)
    for ex in (px, dpx):
        ex.advance(clock.t)
        assert [f.size for f in ex.fills] == [0.001] and ex.pos_units("BTC") == 0.0
    # the mirror eats only what was taken: the 80000 bid (1.0) is short by 0.001, not 0.005
    eaten = dpx._eaten["BTC"]
    assert sum(u for u, _ in eaten.values()) == pytest.approx(0.001)


def test_reduce_only_ioc_on_the_side_that_adds_to_the_position_fills_nothing(px, clock):
    hold(px, 0.001)
    submit(px, Place("BTC", False, 80002.0, 0.001, 2, tif="ioc", reduce_only=True, tag="unwind"))
    clock.advance(0.5)
    px.advance(clock.t)
    assert not px.fills and px.pos_units("BTC") == pytest.approx(0.001)
    assert ("ioc-done", 2, "filled 0.000000 of 0.001000") in px.events


def test_resting_reduce_only_larger_than_the_position_fills_the_position_then_is_cancelled(px, clock):
    hold(px, 0.001)
    rest_exit(px, clock, 0.002)
    px.on_trades("BTC", [T(80001.0, 1.01, True, tid=1)])
    assert [f.size for f in px.fills] == [0.001] and px.pos_units("BTC") == 0.0
    assert px.order(1) is not None and px.order(1).size == pytest.approx(0.001)
    px.on_trades("BTC", [T(80001.0, 0.5, True, tid=2)])       # the next buyer: nothing left to reduce
    assert px.order(1) is None and px.pos_units("BTC") == 0.0
    assert ("cancelled", 1, "reduce-only: nothing to reduce") in px.events
    assert not per_order_records(px)


def test_resting_reduce_only_is_not_cancelled_by_a_trade_that_cannot_reach_it(px, clock):
    """A trade that only eats the queue ahead of a reduce-only order with nothing to reduce leaves it resting: the
    venue cancels it only when it would trade."""
    rest_exit(px, clock, 0.001)                               # flat: nothing to reduce
    px.on_trades("BTC", [T(80001.0, 0.4, True)])
    assert px.order(1) is not None and px.order(1).queue_ahead == pytest.approx(0.6)


def test_plain_orders_still_open_and_cross_a_position(px, clock):
    """reduce_only False (entries, cross entries that net old dust) is untouched: from flat an IOC opens, and a
    resting sell larger than a long takes it through zero."""
    submit(px, Place("BTC", False, 80002.0, 0.001, 2, tif="ioc", tag="entry"))
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.pos_units("BTC") == pytest.approx(0.001)
    rest_exit(px, clock, 0.003, cid=3, ro=False)
    px.on_trades("BTC", [T(80001.0, 1.5, True)])
    assert px.pos_units("BTC") == pytest.approx(-0.002)


# ------------------------------------------------------------------ papersim-2/3: an IOC and its cancel

def test_ioc_whose_cancel_lands_first_never_executes(px, clock):
    """Cancel in the same request (0.3 s) beats the IOC (0.4 s) by paper's latencies: dropped at cancel_at."""
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc"), Cancel("BTC", 1))
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1) is None
    clock.advance(0.5)
    px.advance(clock.t)
    assert not px.fills and px.pos_units("BTC") == 0.0


def test_cancelled_ioc_runs_once_as_a_taker(px, clock):
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc"))
    clock.advance(0.2)
    submit(px, Cancel("BTC", 1))
    clock.advance(0.25)
    px.on_trades("BTC", [T(80000.0, 0.5, False, tid=5)])     # a batch arrives: the IOC runs, as a taker
    clock.advance(1.0)
    px.advance(clock.t)
    assert [(f.size, f.maker, f.price) for f in px.fills] == [(0.001, False, 80001.0)]
    assert [e for e in px.events if e[0] == "ioc-done"] == [("ioc-done", 1, "filled 0.001000 of 0.001000")]
    assert not px.orders and not per_order_records(px)


def test_cancelled_post_only_still_rests_until_its_cancel_lands(px, clock):
    """review E unchanged: a post-only order cancelled on its way rests (behind the queue) until the cancel lands."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.1)
    submit(px, Cancel("BTC", 1))                              # lands at t + 0.4; the order rests from t + 0.3
    clock.advance(0.25)
    px.on_trades("BTC", [T(80000.0, 1.5, False)])
    assert [(f.size, f.maker) for f in px.fills] == [(0.001, True)]


# ------------------------------------------------------------------ papersim-4

def test_refused_order_forgets_its_modify_at_once(px, clock, feed):
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.1)
    submit(px, Modify("BTC", 1, 79999.0, 0.001, False))
    set_book(feed, "BTC", [(79999.0, 1.0)], [(80000.0, 1.0)], clock.t, nonce=2)
    clock.advance(0.25)
    px.advance(clock.t)
    assert px.order(1) is None and px.post_only_rejects == 1
    assert not per_order_records(px)                          # without waiting for an on_book prune


# ------------------------------------------------------------------ papersim-5: orders that land during a resync

def resync(px, clock, feed):
    """A bid at 80000 (1.0 queued) sent at t; the data socket resets the books at t + 0.1; it lands at t + 0.3."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.1)
    feed.books["BTC"].reset()
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1).status == "open" and 1 in px._unmeasured


def test_unmeasured_order_takes_no_trade_while_the_book_is_down(px, clock, feed):
    resync(px, clock, feed)
    px.on_trades("BTC", [T(80000.0, 1.5, False)])
    assert not px.fills


def test_unmeasured_order_is_measured_by_a_trade_batch_when_the_book_is_back(px, clock, feed):
    """No on_book in between: the trade batch measures it first (queue 1.0), then matches."""
    resync(px, clock, feed)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80001.0, 1.0)], clock.t, nonce=5)
    px.on_trades("BTC", [T(80000.0, 0.5, False, tid=1)])
    assert not px.fills and px.order(1).queue_ahead == pytest.approx(0.5)
    px.on_trades("BTC", [T(80000.0, 0.6, False, tid=2)])
    assert [f.size for f in px.fills] == [0.001]


def test_unmeasured_order_refused_when_the_new_book_crosses_it(px, clock, feed):
    resync(px, clock, feed)
    set_book(feed, "BTC", [(79999.0, 1.0)], [(80000.0, 1.0)], clock.t, nonce=5)
    px.on_book("BTC")
    assert px.order(1) is None and px.post_only_rejects == 1
    assert ("rejected", 1, "post-only would cross") in px.events
    assert not per_order_records(px)


def test_unmeasured_order_cancel_and_modify_clear_the_mark(px, clock, feed):
    resync(px, clock, feed)
    set_book(feed, "BTC", [(80000.0, 1.0), (79999.0, 2.0)], [(80001.0, 1.0)], clock.t, nonce=5)
    submit(px, Modify("BTC", 1, 79999.0, 0.001, False))      # lands on a ready book: re-queued behind 2.0
    clock.advance(0.5)
    px.advance(clock.t)
    assert 1 not in px._unmeasured and px.order(1).queue_ahead == pytest.approx(2.0)
    feed.books["BTC"].reset()
    submit(px, Modify("BTC", 1, 79998.0, 0.001, False))      # lands while the book is down again
    clock.advance(0.5)
    px.advance(clock.t)
    assert 1 in px._unmeasured
    submit(px, Cancel("BTC", 1))
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.order(1) is None and not px._unmeasured
    px.restore(px.snapshot())
    assert not px._unmeasured


def test_order_landing_on_a_ready_book_is_measured_as_before(px, clock):
    submit(px, Place("BTC", False, 80000.0, 0.001, 1))
    clock.advance(0.5)
    px.advance(clock.t)
    assert not px._unmeasured and px.order(1).queue_ahead == pytest.approx(1.0)


# ------------------------------------------------------------------ papersim-6: a skipped trade uses only the cut

def skew_and_rest(px, clock, feed):
    """As in test_papersim_cases: skew learnt (0.2 s); an ask at 80050 travels while trade X (0.3) empties the level
    from 0.5 to 0.2 (a cut of 0.3); it rests at t + 0.3 behind 0.2. Returns t."""
    for i in range(20):
        px.on_trades("BTC", [T(80001.0, 0.0002, True, 1000 + i, acct=9, ts_s=clock.t - 0.2)])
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
    assert px.order(1).queue_ahead == pytest.approx(0.2)
    clock.advance(0.05)
    return t


def test_skipped_trade_larger_than_the_cut_never_shortens_the_queue(px, clock, feed):
    t = skew_and_rest(px, clock, feed)
    px.on_trades("BTC", [T(80050.0, 0.5, True, 1, ts_s=t - 0.15)])
    assert px.order(1).queue_ahead == pytest.approx(0.2) and 1 not in px._book_cut and not px.fills
    clock.t = t + 1.0
    px.on_trades("BTC", [T(80050.0, 0.15, True, 2, ts_s=t + 0.8)])
    assert px.order(1).queue_ahead == pytest.approx(0.05) and not px.fills


@pytest.mark.parametrize("dn", [False, True])
@pytest.mark.parametrize("seed", range(100, 104))
def test_fuzz_with_book_resyncs_keeps_every_invariant(seed, dn):
    """The audit's random simulation (all its invariants, the reduce-only one included), with a data-socket
    reconnect now and then: a book is reset and stays down until its next update, so orders land unmeasured."""
    from test_papersim_fuzz import SPECS, Sim, summarize

    class ResyncSim(Sim):
        def place(self):
            if self.r.random() < 0.15:
                self.feed.books[self.r.choice(list(SPECS))].reset()
            super().place()

        def check(self):
            # a queue cannot be compared with a book that is down (empty): queue-above-level is judged only on a
            # ready book (LighterFeed calls on_book only after a snapshot or update has applied, so ready)
            n = len(self.v)
            super().check()
            self.v[n:] = [x for x in self.v[n:] if not (
                x[0] == "queue-above-level" and not self.feed.books[self.meta[x[2][0]][0]].ready)]

    sim = ResyncSim(seed, dn=dn)
    v = sim.run(3000)
    assert not {k: str(d)[:300] for k, (_, d) in summarize(v).items()}
    assert sim.px.post_only_rejects > 0


def test_skipped_trade_on_the_other_side_or_price_keeps_the_cut(px, clock, feed):
    t = skew_and_rest(px, clock, feed)
    px.on_trades("BTC", [T(80000.0, 0.3, False, 1, ts_s=t - 0.15),       # a seller hitting bids
                         T(80051.0, 0.3, True, 2, ts_s=t - 0.15)])       # a buyer above our price
    assert sum(c[0] for c in px._book_cut[1]) == pytest.approx(0.3)
    assert px.order(1).queue_ahead == pytest.approx(0.2) and not px.fills
