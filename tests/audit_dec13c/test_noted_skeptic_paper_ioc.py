"""13 Dec audit, round 3, skeptic of angle "noted", finding noted-8 (a due paper IOC activated by a trade batch walks the
book as it stood before that batch's trades). This test PASSES now and must KEEP passing after the fix: whatever
the fix takes off the mirror for a third-party trade printed before our IOC arrived must not outlive the book update
that shows that trade. If it were kept in DnPaperExchange._eaten (eat_s, 30 s), the venue's own update would remove
the same size a second time and every IOC on that level for 30 s would be filled worse than the venue fills it.
Offline, no network."""
import asyncio

import pytest

from lbot.dn_app import DnPaperExchange
from lbot.marketdata import Trade
from lbot.orders import Fill, Place, _mint

from conftest import set_book


def _ex(feed, clock):
    return DnPaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.1,
                           mmr_by_sym={s: 0.012 for s in feed.specs}, eat_s=30.0)


def test_a_third_party_trade_is_not_taken_off_the_mirror_twice(feed, clock):
    """Bids 3.0 @ 80000, 2.0 @ 79999. The hedge leg is long 2.0. IOC #1 sells 0.5; before it arrives another taker
    sells 1.0 into 80000 (its message is what activates our IOC). On the venue: 3.0 - 1.0 - 0.5 = 1.5 left at 80000.
    The book update then shows 80000 at 2.0 (the mirror never shows our own 0.5; _eaten covers that). IOC #2 sells 1.5
    a second later: the venue fills all of it at 80000."""
    set_book(feed, "BTC", [(80000.0, 3.0), (79999.0, 2.0)], [(80001.0, 1.0), (80002.0, 2.0)], clock.t, nonce=2)
    ex = _ex(feed, clock)
    ex.book.apply(Fill("BTC", False, 79000.0, 2.0, 0.0, 0))
    asyncio.run(ex.submit([_mint(Place("BTC", True, 79990.0, 0.5, 7, "ioc", True, "hedge"))]))
    arrive = clock.t + 0.1
    clock.advance(0.15)
    ex.on_trades("BTC", [Trade("BTC", 1, 80000.0, 1.0, int((arrive - 0.05) * 1000), False, 2, 5)])
    f1 = [f for f in ex.fills if f.cid == 7]
    assert f1 and f1[0].size == pytest.approx(0.5) and f1[0].price == pytest.approx(80000.0), "setup: IOC #1 at 80000"
    clock.advance(0.03)                                                  # the update behind that print
    set_book(feed, "BTC", [(80000.0, 2.0), (79999.0, 2.0)], [(80001.0, 1.0), (80002.0, 2.0)], clock.t, nonce=3)
    clock.advance(1.0)
    asyncio.run(ex.submit([_mint(Place("BTC", True, 79990.0, 1.5, 8, "ioc", True, "hedge"))]))
    clock.advance(0.15)
    ex.advance(clock.t)
    f2 = [f for f in ex.fills if f.cid == 8]
    assert f2 and f2[0].size == pytest.approx(1.5), "IOC #2 filled in full"
    assert f2[0].price == pytest.approx(80000.0), (
        f"IOC #2 filled at {f2[0].price:.2f}: 1.5 was left at 80000 on the venue (3.0 - the print's 1.0 - our 0.5), "
        f"but paper took the print off the level a second time after the book update had already shown it")
