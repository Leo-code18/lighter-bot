"""Fixes of the 12 Dec audit (second pass), area paper2 (paper2-1, paper2-2, paper2-4, and the skeptic's improvement
under paper2-3): the neighbouring cases that must keep working. The audit's own tests are test_paper2_fill_model.py
and test_skeptic_paper2_checks.py in this folder."""
import asyncio

import pytest

from lbot.marketdata import Trade
from lbot.orders import Cancel, Place, _mint
from lbot.paper import (BOOK_FIRST_S, SKEW_KEEP_S, SKEW_WARMUP_S, SKEW_WINDOW_S, TRADE_TS_TOL_S, PaperExchange)
from conftest import set_book


def T(price, size, taker_buy, tid=1, ts_ms=0, acct=1):
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, acct if taker_buy else 2, 2 if taker_buy else acct)


def ms(t):
    return int(round(t * 1000))


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def submit(px, *ops):
    return asyncio.run(px.submit([_mint(op) for op in ops]))


def ask_book(feed, clock, size, nonce):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, size)], clock.t, nonce=nonce)


def warm(px, clock, lag, secs=SKEW_WARMUP_S + 20, step=5.0, tid=1000):
    """Trade batches far from our orders, each delivered `lag` s after its venue stamp."""
    for i in range(int(secs / step)):
        px.on_trades("BTC", [T(80001.0, 0.0002, True, tid=tid + i, ts_ms=ms(clock.t - lag), acct=9)])
        clock.advance(step)


# ---------------------------------------------------------------- paper2-1 / paper2-2: cuts seen while on the way

def test_pending_order_is_not_opened_by_on_book(px, clock, feed):
    """on_book only records the drop; the order still opens on the strategy's own advance (no 'open' event fired
    from inside the feed callback)."""
    events = []
    px.on_order_event = lambda kind, o, msg: events.append(kind)
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    assert px.order(1).status == "pending" and events == []
    assert [c[0] for c in px._book_cut[1]] == pytest.approx([0.3])
    px.advance(clock.t)
    assert px.order(1).status == "open" and px.order(1).queue_ahead == pytest.approx(0.2) and events == ["open"]
    assert 1 not in px._seen


def test_cancels_seen_while_on_the_way_expire_and_the_order_fills_later(px, clock, feed):
    """A drop by cancels while the order is on its way is a cut too, but only for BOOK_FIRST_S: a trade after that
    takes the 0.2 queue and fills us."""
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    clock.advance(0.3)
    px.advance(clock.t)
    clock.advance(BOOK_FIRST_S)
    px.on_trades("BTC", [T(80050.0, 0.25, True)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)
    assert not px._book_cut


def test_trade_first_while_due_keeps_todays_result(px, clock, feed):
    """The trade message before the book update: the batch opens the order on the pre-trade level (0.5), the trade
    takes 0.3 of the queue, the book update then agrees (0.2) and cuts nothing. The next trade fills us."""
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    px.on_trades("BTC", [T(80050.0, 0.3, True)])
    assert px.order(1).queue_ahead == pytest.approx(0.2) and px.pos_units("BTC") == 0
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    assert not px._book_cut
    px.on_trades("BTC", [T(80050.0, 0.25, True, tid=2)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_level_that_grows_while_on_the_way_is_cut_from_its_new_size(px, clock, feed):
    """Others join ahead of us before we arrive (0.5 -> 0.8); a trade then takes 0.3 (0.8 -> 0.5), shown in the
    book first. We open behind 0.5 with a 0.3 cut; the trade message takes the cut, not the queue."""
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    ask_book(feed, clock, 0.8, 2)
    px.on_book("BTC")
    assert 1 not in px._book_cut
    clock.advance(0.1)
    ask_book(feed, clock, 0.5, 3)
    px.on_book("BTC")
    clock.advance(0.2)
    px.on_trades("BTC", [T(80050.0, 0.3, True, ts_ms=ms(clock.t))])
    assert px.order(1).queue_ahead == pytest.approx(0.5) and px.pos_units("BTC") == 0
    px.on_trades("BTC", [T(80050.0, 0.55, True, tid=2, ts_ms=ms(clock.t))])     # 0.05 past the queue
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_book_not_ready_at_submit_starts_from_the_first_update(px, clock, feed):
    feed.books["BTC"].nonce = None                       # not ready
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    assert 1 not in px._seen
    ask_book(feed, clock, 0.5, 2)
    px.on_book("BTC")
    assert px._seen[1] == pytest.approx(0.5) and 1 not in px._book_cut


def test_post_only_reject_on_opening_still_happens_and_leaves_no_state(px, clock, feed):
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    set_book(feed, "BTC", [(80050.0, 1.0)], [(80060.0, 0.5)], clock.t, nonce=2)   # the bid moved up to our ask
    px.on_book("BTC")
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1) is None and px.post_only_rejects == 1
    px.on_book("BTC")
    assert not px._seen and not px._book_cut


def test_ioc_keeps_no_seen_level_and_still_walks_the_book(px, clock, feed):
    from lbot.orders import Fill
    px.book.apply(Fill("BTC", False, 79000.0, 0.5, 0.0, 0))
    submit(px, Place("BTC", True, 79990.0, 0.3, 7, "ioc", True, "unwind"))
    assert 7 not in px._seen
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.pos_units("BTC") == pytest.approx(0.2) and not px._seen


def test_a_pending_order_cancelled_before_it_opens_leaves_no_state(px, clock, feed):
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    submit(px, Cancel("BTC", 1))
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.order(1) is None and not px._seen
    px.on_book("BTC")
    assert not px._book_cut


def test_restore_starts_with_no_cut_or_seen_level(px, clock, feed):
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    snap = px.snapshot()
    assert set(snap) == {"capital", "pos"}                # nothing new is saved
    px.restore(snap)
    assert not px.orders and not px._seen and not px._book_cut


def test_paper2_2_scenario_is_closed_by_the_cut_alone_without_a_skew(px, clock, feed):
    """The audit's paper2-2 case with no skew learnt (1 s tolerance, so the stamp check lets the trade through):
    the cut recorded while the order was on its way takes it. A later real trade still fills us."""
    ask_book(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    t_trade = clock.t - 0.2
    clock.advance(0.1)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    clock.advance(0.25)
    px.advance(clock.t)
    assert px._trade_clock(clock.t) == (0.0, TRADE_TS_TOL_S)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=7, ts_ms=ms(t_trade))])
    assert px.pos_units("BTC") == 0 and px.order(1).queue_ahead == pytest.approx(0.2)
    clock.advance(0.5)
    px.on_trades("BTC", [T(80050.0, 0.25, True, tid=8, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


# ---------------------------------------------------------------- paper2-2: no tolerance once the skew is learnt

def test_learnt_skew_a_trade_just_after_rest_fills(px, clock):
    warm(px, clock, 0.05)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    act = px.order(1).active_at
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(act - 0.05 + 0.02), acct=5)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_learnt_skew_a_trade_just_before_rest_is_skipped(px, clock):
    """Inside the old 1 s tolerance, but the learnt skew puts it before our order rested: it cannot have hit us."""
    warm(px, clock, 0.05)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    act = px.order(1).active_at
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(act - 0.05 - 0.3), acct=5)])
    assert px.pos_units("BTC") == 0


def test_no_skew_learnt_the_tolerance_still_applies(px, clock):
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    act = px.order(1).active_at
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(act - TRADE_TS_TOL_S + 0.2), acct=5)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_learnt_skew_unstamped_trades_are_matched_on_arrival(px, clock):
    warm(px, clock, 0.05)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=0, acct=5)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


# ---------------------------------------------------------------- paper2-3: the last skew kept through a quiet spell

def test_kept_skew_still_lets_a_trade_after_rest_fill_after_a_quiet_spell(px, clock):
    """Laptop 1.5 s ahead: the venue stamp of a trade 0.1 s after rest reads 1.4 s before it. After a quiet spell
    the kept skew still moves it to after rest, so it fills (the bare check would have skipped it)."""
    warm(px, clock, 1.55)
    clock.advance(SKEW_WINDOW_S + 5)
    assert px._skew(clock.t) == 0.0                       # the window itself is empty, as before
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    act = px.order(1).active_at
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(act - 1.5 + 0.1), acct=5)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_kept_skew_expires_after_SKEW_KEEP_S(px, clock):
    """After more than SKEW_KEEP_S without a learnt skew the bare check with its tolerance applies again: a trade
    stamped 0.5 s (venue clock) before rest fills, as on a fresh start."""
    warm(px, clock, -1.05)
    clock.advance(SKEW_KEEP_S + 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    act = px.order(1).active_at
    assert px._trade_clock(clock.t) == (0.0, TRADE_TS_TOL_S)
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(act - 0.5), acct=5)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_a_new_window_replaces_the_kept_skew(px, clock):
    warm(px, clock, -1.05)
    clock.advance(SKEW_WINDOW_S + 5)
    warm(px, clock, 0.2)
    assert px._trade_clock(clock.t)[0] == pytest.approx(0.2)


# ---------------------------------------------------------------- paper2-4: each cut expires on its own

def _open_behind(px, clock, feed, size=0.5):
    ask_book(feed, clock, size, 1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.4)
    px.advance(clock.t)
    assert px.order(1).queue_ahead == pytest.approx(size)


def test_two_fresh_cuts_both_absorb_their_trade_messages(px, clock, feed):
    """Two trades shown by the book 0.5 s apart (0.3 then 0.1), their messages after: both are taken by the cuts,
    nothing shortens the 0.1 queue a second time and nothing fills us. The paper-2 protection is unchanged."""
    _open_behind(px, clock, feed)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    clock.advance(0.5)
    ask_book(feed, clock, 0.1, 3)
    px.on_book("BTC")
    clock.advance(0.2)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=2), T(80050.0, 0.1, True, tid=3, acct=4)])
    assert px.pos_units("BTC") == 0 and px.order(1).queue_ahead == pytest.approx(0.1)
    assert not px._book_cut


def test_cuts_are_taken_oldest_first(px, clock, feed):
    _open_behind(px, clock, feed)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    t1 = clock.t
    clock.advance(1.5)
    ask_book(feed, clock, 0.1, 3)
    px.on_book("BTC")
    t2 = clock.t
    clock.advance(0.1)
    px.on_trades("BTC", [T(80050.0, 0.1, True)])
    assert px._book_cut[1] == [pytest.approx((0.2, 80050.0, t1)), pytest.approx((0.1, 80050.0, t2))]


def test_the_newer_cut_still_absorbs_its_own_trade_after_the_older_expired(px, clock, feed):
    """A cancel cut (0.3) and then a trade shown by the book (0.1, 1.5 s later). 2.5 s after the first, the trade's
    own message (0.1) is still taken by its cut; the cancel cut has expired and takes nothing."""
    _open_behind(px, clock, feed)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    clock.advance(1.5)
    ask_book(feed, clock, 0.1, 3)
    px.on_book("BTC")
    clock.advance(1.0)
    px.on_trades("BTC", [T(80050.0, 0.1, True)])
    assert px.order(1).queue_ahead == pytest.approx(0.1) and px.pos_units("BTC") == 0


def test_the_cut_list_never_holds_more_than_the_last_BOOK_FIRST_S(px, clock, feed):
    """A busy level: one small cancel every 0.1 s for 60 s and no trade at our price. Only the cuts of the last
    BOOK_FIRST_S are kept."""
    _open_behind(px, clock, feed, size=10.0)
    size = 10.0
    for i in range(600):
        size -= 0.01
        clock.advance(0.1)
        ask_book(feed, clock, size, 2 + i)
        px.on_book("BTC")
    assert len(px._book_cut[1]) <= int(BOOK_FIRST_S / 0.1) + 1
    assert all(clock.t - c[2] <= BOOK_FIRST_S for c in px._book_cut[1])


def test_cut_memory_is_dropped_with_the_order(px, clock, feed):
    _open_behind(px, clock, feed)
    ask_book(feed, clock, 0.2, 2)
    px.on_book("BTC")
    submit(px, Cancel("BTC", 1))
    clock.advance(0.5)
    px.advance(clock.t)
    px.on_book("BTC")
    assert not px._book_cut and not px._seen
