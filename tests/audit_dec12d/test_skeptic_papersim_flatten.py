"""Skeptic check of papersim-1 on the path the pair strategy really takes: _flatten_step (and the urgent delever)
call _cancel_work, which cancels the resting reduce-only exit, and then at once _unwind the WHOLE position with a
reduce-only IOC. The exit can still fill while its cancel travels; the IOC, sized on the old position, then takes
the leg through zero in paper. Latencies as the Lighter-RH primary (place 0.3, cancel 0.3, taker 0.4)."""
import pytest

from lbot.marketdata import Trade
from lbot.orders import Cancel, Place, _mint
from lbot.paper import PaperExchange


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


def test_flatten_cancel_then_unwind_never_reverses_the_leg(px, clock, feed):
    submit(px, Place("BTC", False, 80000.0, 0.001, 900))
    clock.advance(0.5)
    px.advance(clock.t)
    px.on_trades("BTC", [T(80000.0, 1.001, False, tid=900)])
    assert px.pos_units("BTC") == pytest.approx(0.001)
    # the exit (reduce-only post-only sell at 80001, behind 1.0) rests
    submit(px, Place("BTC", True, 80001.0, 0.001, 1, tif="post_only", reduce_only=True, tag="exit"))
    clock.advance(0.5)
    px.advance(clock.t)
    # flatten: _cancel_work, then _unwind of the whole long in the same step
    submit(px, Cancel("BTC", 1), Place("BTC", True, 79990.0, 0.001, 2, tif="ioc", reduce_only=True, tag="unwind"))
    clock.advance(0.1)
    px.on_trades("BTC", [T(80001.0, 1.002, True, tid=2)])        # the exit fills while its cancel travels
    assert px.pos_units("BTC") == pytest.approx(0.0)
    clock.advance(0.4)
    px.advance(clock.t)                                          # the reduce-only IOC arrives with nothing to reduce
    assert px.pos_units("BTC") == pytest.approx(0.0), "flatten's reduce-only unwind reversed the leg"
