"""Review B of the 12 Dec audit fixes (fixes-b): cases the fixes still get wrong. Each test FAILS on purpose: it is
the evidence for one review problem. Paper only; no network."""
import asyncio
from types import SimpleNamespace

import pytest

from conftest import set_book
from lbot.marketdata import Trade
from lbot.orders import Place, _mint
from lbot.paper import PaperExchange


def T(price, size, taker_buy, tid=1, ts_ms=0, acct=1):
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, acct if taker_buy else 2, 2 if taker_buy else acct)


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def place(px, clock, is_ask, price, size, cid=1, wait=0.4):
    asyncio.run(px.submit([_mint(Place("BTC", is_ask, price, size, cid))]))
    clock.advance(wait)
    px.advance(clock.t)


def test_reviewb_paper1_queue_part_of_the_cap_depends_on_the_order_of_the_takers_trades(px, clock, feed):
    """paper-1 subtracts what a taker gave the queue ahead of us only once its at-our-price trade has been matched.
    The same sweep listed newest first (through trade before the at-price trade) fills us 0.5 instead of 0.4: the
    batch's order decides the fill. The engineers' own test (chronological order) gives 0.4."""
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80001.0, 1.0), (80050.0, 0.3)], clock.t)
    place(px, clock, True, 80050.0, 0.5)
    assert px.order(1).queue_ahead == pytest.approx(0.3)
    px.on_trades("BTC", [T(80060.0, 0.4, True, tid=3), T(80050.0, 0.3, True, tid=2)])
    assert px.pos_units("BTC") == pytest.approx(-0.4)       # 0.7 at or through 80050, 0.3 of it ahead of us


@pytest.mark.xfail(strict=True, reason="paper-3 review: the skew here is never observable. One trade, stamped 1.4 s "
                   "before active_at and delivered 1.7 s after its stamp, is exactly the late message of the audit's "
                   "own paper-3 test (stamped 1.3 s before active_at, delivered 1.4 s late), which must be skipped; "
                   "no rule can fill one and skip the other. The skew is now estimated from earlier trades "
                   "(PaperExchange._skew): see test_reviewb_fixes_dec12.py, where a 1.5 s skew seen before the order "
                   "lets the same trade fill")
def test_reviewb_paper3_a_laptop_clock_1_5_s_ahead_drops_a_trade_that_hit_the_resting_order(px, clock):
    """paper-3 compares the venue's stamp with this computer's clock with a fixed 1 s tolerance. Paper checks no
    clock skew (the live Lighter adapter allows 20 s, Hyperliquid 2.5 s). With the laptop 1.5 s ahead, a trade that
    executed 0.1 s AFTER the order rested on the venue (stamped 1.4 s before active_at on our clock) is skipped.
    Every modify re-sets active_at, so an order re-priced more often than (skew - 1 s) never fills."""
    place(px, clock, True, 80050.0, 0.001)                  # active now (laptop clock); on the venue 1.5 s earlier
    act = px.order(1).active_at
    clock.advance(0.3)
    venue_exec = act - 1.5 + 0.1                            # 0.1 s after the order rested, on the venue's clock
    px.on_trades("BTC", [T(80060.0, 0.002, True, tid=2, ts_ms=int(venue_exec * 1000))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_reviewb_tools2_a_book_side_that_is_mostly_empty_still_prints_a_clean_taker_cost(monkeypatch, capsys):
    """tools-2 marks samples walk_book() could not fill, but a sample with an empty side still hits the earlier
    `if not bids or not asks: continue` and is dropped. A book with no asks in 4 of 5 samples prints the one deep
    sample's cost with no '*' and no n/a, the same as an always-deep book."""
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "tools"))
    import dn_market_scan as scan
    import lbot.envs
    import lbot.marketdata

    deep = {"bids": [{"price": "99.99", "remaining_base_amount": "100"}],
            "asks": [{"price": "100.01", "remaining_base_amount": "100"}]}
    one_sided = {"bids": [{"price": "99.99", "remaining_base_amount": "100"}], "asks": []}
    calls = {}

    class FakeRest:
        def __init__(self, url):
            self.env = url

        async def __aenter__(self):
            return self

        async def close(self):
            pass

        async def get(self, path, params=None):
            if path == "/api/v1/orderBookDetails":
                return {"order_book_details": [{"symbol": "AAA", "market_id": 1, "size_decimals": 2,
                                                "market_type": "perp"}]}
            if path == "/api/v1/orderBookOrders":
                n = calls[self.env] = calls.get(self.env, 0) + 1
                return one_sided if self.env == "rh" and n > 1 else deep
            if path == "/api/v1/recentTrades":
                return {"trades": [{"timestamp": 1000, "usd_amount": "10"}, {"timestamp": 2000, "usd_amount": "10"}]}
            raise AssertionError(path)

    monkeypatch.setattr(lbot.marketdata, "Rest", FakeRest)
    monkeypatch.setattr(lbot.envs, "get_env", lambda env: SimpleNamespace(rest=env))

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    asyncio.run(scan.books(["AAA"], samples=5, gap_s=0.0))
    out = capsys.readouterr().out.splitlines()
    rh = next(line for line in out if line.startswith("AAA") and line.split()[1] == "RH")
    cell = rh.split()[6]
    assert cell.lower() == "n/a" or cell.endswith("*"), f"no asks in 4 of 5 samples, yet the $1,000 cell is {cell}: {rh}"
