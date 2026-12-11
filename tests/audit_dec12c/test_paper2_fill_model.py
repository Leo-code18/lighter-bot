"""Audit of 12 Dec (second pass), area paper2: the paper fill model after aa4a085.

The owner's rule: paper must never fill MORE generously than a real exchange could, and must not stop filling
altogether. Each test below fails on HEAD and would pass on a fill model that keeps that rule.

Copied from tests/audit_dec12b for the fix lane (12 Dec audit 2); assertions unchanged. paper2-5 is judged not a
fault for the running bots and is marked xfail.
"""
import asyncio

import pytest

from lbot.marketdata import Trade
from lbot.orders import Cancel, Place, _mint
from lbot.paper import SKEW_WARMUP_S, SKEW_WINDOW_S, PaperExchange
from conftest import set_book


def T(price, size, taker_buy, tid=1, ts_ms=0, acct=1):
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, acct if taker_buy else 2, 2 if taker_buy else acct)


def ms(t):
    return int(round(t * 1000))


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


# ---------------------------------------------------------------- paper2-1
def test_paper2_book_first_trade_while_the_order_waits_for_lazy_activation_is_counted_twice(px, clock, feed):
    """Our ask rests at 80050 behind 0.5 (active_at = submit + 0.3 s). After it rested a buyer takes 0.3 at 80050.
    The order_book message shows it first (level 0.5 -> 0.2), then the trade message arrives. The DN strategy
    advances the paper exchange only on its safety tick, a submit or a trade batch, and on_book does not advance:
    the order is still 'pending' when the book update lands, so no book cut is recorded; it is activated by the
    trade batch itself with its queue measured on the post-trade level (0.2), and the same 0.3 trade then takes
    the 0.2 and fills us with the rest. On the venue we were behind 0.5: the 0.3 leaves 0.2 ahead and no fill."""
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    asyncio.run(px.submit([_mint(Place("BTC", True, 80050.0, 0.001, 1))]))
    clock.advance(0.4)                                   # the order rested 0.1 s ago (active_at = +0.3)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)   # the trade, seen in the book
    px.on_book("BTC")
    clock.advance(0.05)
    px.on_trades("BTC", [T(80050.0, 0.3, True, ts_ms=ms(clock.t - 0.1))])           # stamped after we rested
    assert px.pos_units("BTC") == 0, "paper filled us from a trade that only used up queue ahead of us"
    assert px.order(1) is not None and px.order(1).queue_ahead == pytest.approx(0.2)


# ---------------------------------------------------------------- paper2-2
def _warm_skew(px, clock, lag_s, secs=SKEW_WARMUP_S + 20, step=5.0):
    """Trade batches at a price no order of ours touches, each arriving lag_s after its venue stamp."""
    for i in range(int(secs / step)):
        px.on_trades("BTC", [T(80001.0, 0.0002, True, tid=1000 + i, ts_ms=ms(clock.t - lag_s), acct=9)])
        clock.advance(step)


def test_paper2_a_trade_the_book_showed_before_our_order_rested_still_shortens_its_queue(px, clock, feed):
    """The clock skew is known (about 0.05 s). A buyer takes 0.3 at 80050 0.5 s BEFORE our ask rests there; the
    book already shows it (0.5 -> 0.2) when our order is activated, so the order joins behind 0.2. The trade message
    lands after that and, inside the 1 s tolerance, is matched again: 0.3 against a queue of 0.2 fills us 0.1. On the
    venue the trade was over before our order existed: nothing ahead was taken and nothing filled us. The book-cut
    memory (paper-2) is only written for orders already open when the book update arrives."""
    _warm_skew(px, clock, 0.05)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    asyncio.run(px.submit([_mint(Place("BTC", True, 80050.0, 0.001, 1))]))
    t_trade = clock.t - 0.2                                # 0.5 s before the order rests (active_at = +0.3)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t + 0.1, nonce=2)
    clock.advance(0.1)
    px.on_book("BTC")                                    # our order is still on its way: no cut for it
    clock.advance(0.25)
    px.advance(clock.t)                                  # rests behind the 0.2 the book shows
    assert px.order(1).status == "open" and px.order(1).queue_ahead == pytest.approx(0.2)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=7, ts_ms=ms(t_trade))])
    assert px.pos_units("BTC") == 0, "a trade from before our order rested, already in the book, filled it"


# ---------------------------------------------------------------- paper2-3
def test_paper2_a_quiet_market_throws_away_a_known_negative_skew_and_late_trades_fill_again(px, clock):
    """This laptop's clock is about 1.1 s behind the venue (logged 'differ by about -1.1 s'). Once that is learnt,
    a through trade that executed 1.1 s before our order rested is skipped. After 300 s without a stamped trade
    (normal on a stock market, or an hour of a quiet book) the estimate is dropped and for the next 60 s the bare
    check applies: the same trade, 1.1 s before our order rested, now fills the order. Nothing about the clocks
    changed; the earlier estimate was still right."""
    _warm_skew(px, clock, -1.05)                         # arrival - venue stamp = -1.05 s
    # control: with the skew known, a trade from 1.1 s before our order rested does not fill it
    asyncio.run(px.submit([_mint(Place("BTC", True, 80050.0, 0.001, 1))]))
    clock.advance(0.3)
    px.advance(clock.t)
    rest = px.order(1).active_at
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(rest + 1.05 - 1.1), acct=5)])
    assert px.pos_units("BTC") == 0
    asyncio.run(px.submit([_mint(Cancel("BTC", 1))]))
    # a quiet market: nothing stamped for longer than the window
    clock.advance(SKEW_WINDOW_S + 5)
    px.on_trades("BTC", [T(80001.0, 0.0002, True, tid=3, ts_ms=ms(clock.t + 1.05), acct=9)])   # first trade back
    clock.advance(1.0)
    asyncio.run(px.submit([_mint(Place("BTC", True, 80055.0, 0.001, 2))]))
    clock.advance(0.3)
    px.advance(clock.t)
    rest2 = px.order(2).active_at
    # the same trade as the control, relative to this order: executed 1.1 s (our clock) before it rested
    px.on_trades("BTC", [T(80070.0, 1.0, True, tid=4, ts_ms=ms(rest2 + 1.05 - 1.1), acct=6)])
    assert px.order(2) is not None and px.order(2).size == pytest.approx(0.001), \
        "after a quiet spell the known clock skew is discarded and a trade from before the order rested fills it"


# ---------------------------------------------------------------- paper2-4
def test_paper2_a_new_book_cut_keeps_an_old_cancel_cut_alive_past_BOOK_FIRST_S(px, clock, feed):
    """Cancels take 0.3 from the 0.5 ahead of our ask (cut 0.3); 1.5 s later another cancel takes 0.1 (the cut is
    now 0.4, stamped with the SECOND time). 3 s after the first cancel a buyer takes 0.25 at our price. The first
    cut is older than BOOK_FIRST_S (2 s) and cannot be waiting for this trade; at most the second (0.1) can. The
    venue had 0.1 ahead of us: the 0.25 fills our 0.001. Paper lets the whole 0.4 absorb the trade and fills
    nothing: every new cut re-dates all earlier ones, so on a busy level with cancels every second the memory never
    expires and trades at our price stop reaching us."""
    from lbot.paper import BOOK_FIRST_S
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    asyncio.run(px.submit([_mint(Place("BTC", True, 80050.0, 0.001, 1))]))
    clock.advance(0.4)
    px.advance(clock.t)
    assert px.order(1).queue_ahead == pytest.approx(0.5)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)     # 0.3 cancelled
    px.on_book("BTC")
    clock.advance(1.5)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.1)], clock.t, nonce=3)     # 0.1 more cancelled
    px.on_book("BTC")
    clock.advance(1.5)                                   # 3.0 s after the first cut, 1.5 s after the second
    assert 3.0 > BOOK_FIRST_S
    px.on_trades("BTC", [T(80050.0, 0.25, True, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001), "a cut older than BOOK_FIRST_S absorbed a new trade"


# ---------------------------------------------------------------- paper2-5
@pytest.mark.xfail(strict=False, reason="open: paper2-5, judged not a fault for the running bots (TxFlow-primary "
                                        "paper only); not in this lane")
def test_paper2_a_late_trade_from_before_a_queue_keeping_reprice_fills_the_new_price(feed, clock):
    """TxFlow primary paper (modify_keeps_queue=True). Our ask rests at 80060; 5 s later we reprice it to 80050
    (amended in place, so active_at stays the original rest time). A late trade message then delivers a buyer at
    80055 that the venue stamped 2.5 s BEFORE the reprice took effect, when our ask was still at 80060 and out of
    its reach. paper-3 skips a trade stamped clearly before the order rested, but compares with active_at only, so
    the late trade is matched against the NEW price as a trade through it and fills the order."""
    from lbot.orders import Modify
    px = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4,
                       modify_keeps_queue=True)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80060.0, 0.5)], clock.t)
    t0 = clock.t
    asyncio.run(px.submit([_mint(Place("BTC", True, 80060.0, 0.001, 1))]))
    clock.advance(5.0)
    asyncio.run(px.submit([_mint(Modify("BTC", 1, 80050.0, 0.001))]))
    clock.advance(0.35)
    px.advance(clock.t)
    o = px.order(1)
    assert o.price == 80050.0 and o.status == "open"
    reprice_at = clock.t - 0.05
    clock.advance(0.2)
    px.on_trades("BTC", [T(80055.0, 1.0, True, tid=9, ts_ms=ms(reprice_at - 2.5), acct=5)])
    assert ms(reprice_at - 2.5) / 1000 > t0 + 0.3 + 1.0     # after the first rest: active_at alone lets it through
    assert px.pos_units("BTC") == 0, "a trade from before the reprice, at a price the old order never reached, filled it"
