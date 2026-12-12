"""13 Dec audit, round 3, angle "noted": does a paper IOC (the taker hedge, an unwind, a flatten) fill at the far
side of the real book with the real size limit, never better? It walks the mirrored levels at their prices, within
its limit, capped by each level's size less what our own IOCs took in the last paper.eat_s (DnPaperExchange), and
by the position (reduce-only). One case is better than the venue: PaperExchange.on_trades calls advance(now) FIRST,
so an IOC that became due while a trade message was on its way is activated on the book as it stood BEFORE that
message's trades. The feed is print-first (the 13 Dec recording: the trade arrives before the book update that shows
it, 99.6% on Core, median 27 ms), and paper advances only on a tick, a submit or a trade batch (never on a book
update), so the trade batch is often what activates a due IOC: the IOC then takes size that a trade stamped before
its arrival had already taken. Offline, no network."""
import asyncio

import pytest

from lbot.dn_app import DnPaperExchange
from lbot.marketdata import Trade
from lbot.orders import Fill, Place, _mint


@pytest.mark.xfail(strict=False, reason="the paper fill model is not changed while the week-long runs are in progress; "
                                        "13 Dec audit 6, noted-8: open until after 18 Dec")
def test_a_due_ioc_does_not_take_the_size_a_trade_before_it_already_took(feed, clock):
    """Bids 1.0 @ 80000, 2.0 @ 79999 (conftest's book). Our hedge leg is long 1.0 and sends a reduce-only IOC sell of
    1.0 (limit 79990); it reaches the venue 0.1 s later. Before it does, another taker sells 1.0 into the 80000 bid
    (the print stamped 0.05 s before our arrival; its message reaches us 0.05 s after it). On the venue our IOC finds
    80000 empty and fills at 79999. Paper fills it at 80000."""
    ex = DnPaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.1,
                         mmr_by_sym={s: 0.012 for s in feed.specs}, eat_s=30.0)
    ex.book.apply(Fill("BTC", False, 79000.0, 1.0, 0.0, 0))              # long 1.0 on the hedge leg
    asyncio.run(ex.submit([_mint(Place("BTC", True, 79990.0, 1.0, 7, "ioc", True, "hedge"))]))
    arrive = clock.t + 0.1
    clock.advance(0.15)                                                  # due; no tick or submit since
    ts_ms = int((arrive - 0.05) * 1000)                                  # executed before our IOC arrived
    ex.on_trades("BTC", [Trade("BTC", 1, 80000.0, 1.0, ts_ms, False, 2, 5)])
    fills = [f for f in ex.fills if f.cid == 7]
    assert fills and fills[0].size == pytest.approx(1.0), "setup: the IOC filled in full"
    assert fills[0].price <= 79999.0 + 1e-9, (
        f"paper filled the IOC at {fills[0].price:.1f}: the 1.0 bid at 80000 had been taken by a trade printed before "
        f"the IOC arrived (in the very message that activated it); the venue gives 79999")
