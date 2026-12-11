"""Audit dec12, area `paper`: the paper fill model (lbot/paper.py) must never be MORE favourable than a real
exchange. Each test asserts the correct behaviour and fails on the current code."""
import asyncio

import pytest

from lbot.marketdata import Trade
from lbot.orders import Place, _mint
from lbot.paper import PaperExchange
from conftest import set_book


def T(price, size, taker_buy, tid=1, ts_ms=0):
    # one taker account (bid account 1 for a buyer), same timestamp: one taker order across the batch
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, 1, 2)


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def place(px, clock, is_ask, price, size, cid=1, wait=0.4, tif="post_only"):
    if tif == "ioc":
        asyncio.run(px.submit([_mint(Place("BTC", is_ask, price, size, cid, "ioc", True, "unwind"))]))
    else:
        asyncio.run(px.submit([_mint(Place("BTC", is_ask, price, size, cid))]))
    clock.advance(wait)
    px.advance(clock.t)


def test_paper_through_fill_ignores_taker_size_spent_at_better_prices(px, clock):
    """MED. A trade THROUGH our price fills us up to the taker order's WHOLE batch size, including the part the
    taker already spent on better-priced makers before it reached our level.

    lbot/paper.py:270-275 sums every trade of one taker into _taker_left; _match (paper.py:304-306) caps a
    through-fill only by that sum. Trades of the same taker at prices better than ours (below our ask for a
    buyer) are skipped by _match but never subtracted. Here a buyer takes 0.0006 at 80045 (an ask in front of
    ours at 80050), then 0.0004 at 80060. On a real book it would have bought at most 0.0004 from us (the
    0.0006 went to the 80045 ask first); paper fills our whole 0.001.

    Why it matters: maker fills on the primary leg are over-counted whenever a sweep starts below our price,
    so paper fills more (and earlier) than the venue would: volume, hedge flow and maker P&L look better.
    Fix: in on_trades, subtract from _taker_left[k] the size of the taker's trades at prices better than each
    order's price (e.g. compute per order: left = sum of that taker's trade sizes at or through our price)."""
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80045.0, 0.0006, True, tid=2), T(80060.0, 0.0004, True, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(-0.0004), \
        "taker had only 0.0004 left after the better-priced ask; paper filled more"


def test_paper_level_shrink_then_trade_counts_the_same_volume_twice(px, clock):
    """MED. The same real trade can shorten our queue twice: once through on_book (the level shrank because of
    the trade) and again in _match (the trade at our price consumes queue_ahead).

    lbot/paper.py:249-256 (on_book clips queue_ahead to the new level size) and paper.py:298-301 (a same-price
    trade subtracts its size from queue_ahead again). Lighter sends the order_book and trade channels as separate
    messages; when the book update that already reflects a trade arrives before the trade itself, the trade's
    volume is subtracted twice. Here 0.5 is queued ahead of us, a 0.3 buy at our price executes: the book
    shows 0.2 left, then the trade arrives. Truth: 0.2 still ahead of us, no fill. Paper: queue goes 0.5 -> 0.2
    (book) -> 0 (trade) and we get filled 0.001.

    Why it matters: queue position is the core of the conservative fill model; this makes resting orders fill
    sooner than on the venue in every busy level (paper too kind). Fix: when a trade at our price arrives,
    subtract from the queue only what the last book update has not already removed (track the level size seen
    at the last on_book and the trade volume at that price since), or apply level shrinkage pro rata."""
    set_book(px.feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)
    place(px, clock, True, 80050.0, 0.001)
    assert px.order(1).queue_ahead == pytest.approx(0.5)
    # the 0.3 trade executes on the venue; its book update arrives first ...
    set_book(px.feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)
    px.on_book("BTC")
    # ... then the trade message itself
    px.on_trades("BTC", [T(80050.0, 0.3, True)])
    assert px.pos_units("BTC") == 0, "0.2 was still queued ahead of us: the trade was counted twice"


def test_paper_trade_that_happened_before_the_order_rested_fills_it(px, clock):
    """LOW. A trade whose venue timestamp is BEFORE our order became active still fills it, as long as its
    message is handled after active_at: on_trades (lbot/paper.py:282) compares only the wall clock at handling
    time with o.active_at and never looks at Trade.ts_ms.

    The module docstring says an order rests only from `latency_place` after it is sent. A delayed or
    backlogged trade message (a slow event loop, a burst after a stall or laptop wake) carries trades that
    executed before our order existed; on a real exchange they cannot have hit it. Here the order is sent at
    T0, rests at T0+0.3 s, and a trade stamped one second BEFORE T0 is delivered at T0+0.4 s: paper fills it.

    Fix: in on_trades/_match skip a trade when tr.ts_ms / 1000 < o.active_at (when ts_ms is known, > 0)."""
    t0 = clock.t
    place(px, clock, True, 80050.0, 0.001)
    old = T(80060.0, 1.0, True, ts_ms=int((t0 - 1.0) * 1000))
    px.on_trades("BTC", [old])
    assert px.pos_units("BTC") == 0, "a trade from before the order was placed filled it"


@pytest.mark.xfail(strict=True, reason="paper-4 is fixed where the pair bots build their paper venues (DnPaperExchange eat_s, dn_app._eat_s); the core PaperExchange this test drives is the market maker's and keeps its walk: see test_paper_fixes_dec12.py")
def test_paper_two_iocs_take_the_same_book_liquidity_twice(px, clock):
    """LOW. Two taker (IOC) orders sent before the next book update both fill against the same displayed
    levels in full: _activate_ioc (lbot/paper.py:197-228) walks the mirrored book and never removes what it
    took. The fix exists (DnPaperExchange eat_s, lbot/dn_app.py:64-118) but _lighter_paper enables it only
    when the primary is dYdX (lbot/dn_app.py:466: eat_s=PAPER_EAT_S if self.primary == "dydx" else 0.0), so
    the Lighter-RH + Lighter hedge paper runs use the core walk. Here the best bid is 1.0 @ 80000; two IOC
    sells of 0.8 each both fill entirely at 80000 (1.6 units from a 1.0 level).

    Why it matters: the hedge and unwind legs are IOCs; in thin markets (stock perps run) slices sent within
    one book refresh get a better average price than the real book allows, so the paper hedge cost and
    slippage look smaller. Fix: enable eat_s for every DnPaperExchange (or deplete levels in the core
    _activate_ioc until the next book update)."""
    from lbot.orders import Fill
    px.book.apply(Fill("BTC", False, 79000.0, 1.6, 0.0, 0))          # long 1.6 to unwind reduce-only
    place(px, clock, True, 79990.0, 0.8, cid=7, wait=0.5, tif="ioc")
    place(px, clock, True, 79990.0, 0.8, cid=8, wait=0.5, tif="ioc")
    at_best = sum(f.size for f in px.fills if abs(f.price - 80000.0) < 1e-9)
    assert at_best <= 1.0 + 1e-9, f"{at_best} units filled at 80000 from a 1.0 level"
