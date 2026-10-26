import pytest

from lbot import config as cfgmod
from lbot.marketdata import Trade
from lbot.orders import Cancel, CancelAll, Modify, Place, _mint
from lbot.paper import PaperExchange
from conftest import BTC, set_book


def T(price, size, taker_buy, tid=1):
    return Trade("BTC", tid, price, size, 0, taker_buy, 1, 2)


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


async def place(px, clock, is_ask, price, size, cid=1, wait=0.4):
    await px.submit([_mint(Place("BTC", is_ask, price, size, cid))])
    clock.advance(wait)
    px.advance(clock.t)


@pytest.mark.asyncio
async def test_order_rests_after_latency_not_before(px, clock):
    await px.submit([_mint(Place("BTC", True, 80050.0, 0.001, 1))])
    assert px.order(1).status == "pending"
    px.on_trades("BTC", [T(80060.0, 1.0, True)])         # arrives inside the placement latency: no fill
    assert px.pos_units("BTC") == 0
    clock.advance(0.4)
    px.advance(clock.t)
    assert px.order(1).status == "open"


@pytest.mark.asyncio
async def test_trade_through_fills_at_most_the_taker_orders_size(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80060.0, 0.0004, True)])      # buyer paid above our ask, but only bought 0.0004
    assert px.pos_units("BTC") == pytest.approx(-0.0004)
    assert px.order(1).size == pytest.approx(0.0006)
    assert px.fills[0].price == 80050.0 and px.fills[0].maker and px.fills[0].counterparty == 2
    # one taker sweeping two levels in one message: its whole size counts
    px.on_trades("BTC", [T(80055.0, 0.0003, True, tid=2), T(80070.0, 0.0005, True, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(-0.001) and px.order(1) is None


@pytest.mark.asyncio
async def test_one_taker_order_cannot_fill_more_than_its_size_across_our_orders(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    await place(px, clock, True, 80052.0, 0.001, cid=2)
    px.on_trades("BTC", [T(80060.0, 0.0012, True)])      # 0.0012 bought: fills 0.001 + 0.0002, not 0.002
    assert px.pos_units("BTC") == pytest.approx(-0.0012)


@pytest.mark.asyncio
async def test_same_price_trade_waits_for_queue(px, clock):
    set_book(px.feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t)    # 0.5 already queued at 80050
    await place(px, clock, True, 80050.0, 0.001)
    assert px.order(1).queue_ahead == pytest.approx(0.5)
    px.on_trades("BTC", [T(80050.0, 0.3, True)])
    assert px.pos_units("BTC") == 0 and px.order(1).queue_ahead == pytest.approx(0.2)
    px.on_trades("BTC", [T(80050.0, 0.2005, True)])      # queue gone, 0.0005 left for us
    assert px.pos_units("BTC") == pytest.approx(-0.0005)
    assert px.order(1).size == pytest.approx(0.0005)


@pytest.mark.asyncio
async def test_wrong_aggressor_never_fills(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80100.0, 5.0, False)])        # a SELLER at 80100 cannot hit an ask
    assert px.pos_units("BTC") == 0
    await place(px, clock, False, 79950.0, 0.001, cid=2)
    px.on_trades("BTC", [T(79900.0, 5.0, True)])         # a BUYER below our bid cannot hit a bid
    assert px.pos_units("BTC") == 0


@pytest.mark.asyncio
async def test_trade_inside_cancel_latency_still_fills(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    await px.submit([_mint(Cancel("BTC", 1))])
    clock.advance(0.1)                                   # cancel not yet effective
    px.on_trades("BTC", [T(80060.0, 1.0, True)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)
    # after the cancel lands nothing fills any more
    await place(px, clock, True, 80050.0, 0.001, cid=2)
    await px.submit([_mint(Cancel("BTC", 2))])
    clock.advance(0.5)
    px.advance(clock.t)
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2)])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


@pytest.mark.asyncio
async def test_post_only_that_would_cross_is_rejected(px, clock):
    await px.submit([_mint(Place("BTC", False, 80005.0, 0.001, 1))])   # bid above the 80001 ask
    clock.advance(0.4)
    px.advance(clock.t)
    assert px.order(1) is None and px.post_only_rejects == 1


@pytest.mark.asyncio
async def test_modify_requeues_and_old_params_trade_meanwhile(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    await px.submit([_mint(Modify("BTC", 1, 80100.0, 0.001, True))])
    clock.advance(0.1)
    px.on_trades("BTC", [T(80060.0, 1.0, True)])         # old price still resting: fills at 80050
    assert px.fills and px.fills[0].price == 80050.0


@pytest.mark.asyncio
async def test_modify_applies_new_price_after_latency(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    await px.submit([_mint(Modify("BTC", 1, 80100.0, 0.002, True))])
    clock.advance(0.5)
    px.advance(clock.t)
    o = px.order(1)
    assert o.price == 80100.0 and o.size == pytest.approx(0.002) and o.status == "open"
    px.on_trades("BTC", [T(80070.0, 1.0, True)])         # below the new price: no fill
    assert px.pos_units("BTC") == 0


@pytest.mark.asyncio
async def test_cancel_all(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    await place(px, clock, False, 79950.0, 0.001, cid=2)
    await px.submit([_mint(CancelAll(None))])
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.live_orders() == []


@pytest.mark.asyncio
async def test_pnl_and_volume_accounting(px, clock):
    await place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80060.0, 1.0, True)])
    await place(px, clock, False, 79950.0, 0.001, cid=2)
    px.on_trades("BTC", [T(79940.0, 1.0, False, tid=2)])
    assert px.pos_units("BTC") == pytest.approx(0.0)
    assert px.book.pos["BTC"].realized == pytest.approx(0.1, abs=1e-9)        # (80050-79950) * 0.001
    assert px.book.volume() == pytest.approx(80050 * 0.001 + 79950 * 0.001)
    assert px.equity() == pytest.approx(500.1, abs=1e-6)


@pytest.mark.asyncio
async def test_ioc_unwind_walks_the_real_book(px, clock):
    # long 0.002, sell it reduce-only into a book with 1.0 at 80000
    from lbot.orders import Fill
    px.book.apply(Fill("BTC", False, 79000.0, 0.002, 0.0, 0))
    await px.submit([_mint(Place("BTC", True, 79990.0, 0.002, 7, "ioc", True, "unwind"))])
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.pos_units("BTC") == pytest.approx(0.0)
    assert px.order(7) is None
    assert px.fills[-1].price == 80000.0 and not px.fills[-1].maker


@pytest.mark.asyncio
async def test_ioc_respects_its_limit_price(px, clock):
    from lbot.orders import Fill
    px.book.apply(Fill("BTC", False, 79000.0, 0.002, 0.0, 0))
    await px.submit([_mint(Place("BTC", True, 80010.0, 0.002, 7, "ioc", True, "unwind"))])   # above the bid
    clock.advance(0.5)
    px.advance(clock.t)
    assert px.pos_units("BTC") == pytest.approx(0.002)       # nothing inside the limit: unfilled, gone
    assert px.order(7) is None


def test_queue_never_longer_than_the_real_level(px, clock):
    import asyncio
    set_book(px.feed, "BTC", [(80000.0, 1.0)], [(80050.0, 5.0)], clock.t)
    asyncio.run(place(px, clock, True, 80050.0, 0.001))
    assert px.order(1).queue_ahead == pytest.approx(5.0)
    set_book(px.feed, "BTC", [(80000.0, 1.0)], [(80050.0, 1.0)], clock.t, nonce=2)
    px.on_book("BTC")
    assert px.order(1).queue_ahead == pytest.approx(1.0)
